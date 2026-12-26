/* CUDA device runtime: a C API over NVIDIA's CUDA driver API.
 * See fire_cuda.h for the contract and for WHY this file exists (the
 * generated .ci is gimple C, and gimple has no CUDA driver API).
 *
 * Everything device-touching is reached through a lazily-initialised
 * module compiled from a source STRING handed in by the compiler's
 * sidecar, not from a precompiled .cubin.
 */
#include "fire_cuda.h"

#include <cuda.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

/* Device-side singletons. `g_ready` guards init so a dispatch from any
 * thread, or a second dispatch, is a no-op check rather than a second
 * module compile. */
static CUdevice       g_device = 0;
static CUcontext      g_context = NULL;
static CUmodule       g_module = NULL;
static int            g_have_device = 0;
static int64_t        g_dispatches = 0;
/* Failed dispatches since load, process-wide, alongside g_dispatches.
 * The generated sidecar used to keep its own per-translation-unit
 * `_mg_failures`, which meant a query from a different unit than the
 * dispatch read that unit's zero. The counters belong HERE, next to the
 * device state they describe, so there is one answer per process. */
static int64_t        g_failures = 0;
static char           g_error[512] = "";

static void _set_error(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_error, sizeof g_error, fmt, ap);
    va_end(ap);
}

const char *mojo_cuda_last_error(void) { return g_error; }

static int mojo_cuda_dispatch_impl(const char *, int64_t, void *const *,
                           const int64_t *, int64_t, void *const *,
                           const uint8_t *, const uint8_t *, int64_t,
                           int64_t);
int64_t mojo_cuda_dispatch_count(void) { return g_dispatches; }
int64_t mojo_cuda_failure_count(void) { return g_failures; }
int64_t mojo_cuda_have_device(void) { return g_have_device; }

/* Device buffers, reused across calls, keyed by ARGUMENT SLOT.
 *
 * `cuMemAlloc` + `cuMemcpyHtoD` was called once per buffer per call -- at
 * large problem sizes that is two large allocations and copies every
 * iteration, for data that is usually the SAME data every iteration.
 * Allocating and freeing that repeatedly is most of why the offload path
 * moved bytes at ~1 GB/s while a plain memcpy on the same machine manages
 * ~10.
 *
 * Keyed by slot, not by size. The buffer at index `bi` is the same ROLE on
 * every call (A is A, C is C), and the generated wrapper always passes them
 * in the same order, so a role-keyed cache hits where a size-keyed one
 * would thrash between two shapes. Grow-only: a smaller request reuses the
 * larger buffer and uses a prefix of it.
 *
 * CORRECTNESS does not depend on the host data being unchanged, because the
 * host bytes are memcpy'd in on EVERY call. The cache only removes the
 * allocation, never the upload. That distinction is the whole safety
 * argument: a cache that skipped the upload would need to know the host
 * buffer had not been written, and nothing here can know that.
 *
 * A stale-but-correct buffer is still a hazard in one direction: a previous
 * call may have left MORE live elements than this one uploads, so a kernel
 * that read past `sizes[bi]` would see old data instead of nothing. Bounds
 * are checked against the m/k/n scalars, which are re-uploaded every call,
 * so that cannot happen -- but it is why the sizes are not cached alongside.
 *
 * Retention is bounded two ways: _MG_BUF_MAX slots, and _MG_BUF_TOTAL bytes.
 * Past the byte cap we stop caching and allocate per call, which is no worse
 * than the behaviour this replaced.
 *
 * Not thread-safe. Neither is the rest of this file: g_dispatches and the
 * function cache below are plain statics mutated without a lock, and this
 * runtime has always been called from the one thread that owns the device.
 */
#define _MG_BUF_MAX 16
#define _MG_BUF_TOTAL (256u << 20)
#define _MG_SCAL_OFF _MG_BUF_MAX
#define _MG_BUF_SLOTS (_MG_BUF_MAX * 2)
static CUdeviceptr g_buf[_MG_BUF_SLOTS] = {0};
static size_t      g_buf_len[_MG_BUF_SLOTS] = {0};
static size_t      g_buf_total = 0;
static int64_t     g_buf_hits = 0, g_buf_misses = 0;

/* Kernel functions, cached by kernel name.
 *
 * Creating one is NOT free: `cuModuleGetFunction` asks the driver to
 * resolve the function, and it was being called ONCE PER DISPATCH. That was
 * a significant cost in the offload path.
 *
 * It is safe to cache because a function is a function of (module, name)
 * and the device, all three of which are fixed for the process -- g_module
 * is built once by mojo_cuda_init and never replaced, and g_device/g_context
 * are the system default. Nothing in this file can produce a second module,
 * so there is no way for a cache hit to return a function built from a stale
 * source.
 *
 * Bounded and linear: a module has a handful of kernels, and this only runs
 * on a miss. A miss past the bound simply stops caching rather than evicting,
 * because a workload that needs more than this many DISTINCT kernels is not
 * one where a linear scan is the bottleneck.
 */
#define _MG_FN_MAX 64
static CUfunction g_fn[_MG_FN_MAX] = {0};
static char *g_fn_name[_MG_FN_MAX] = {0};
static int64_t g_fn_hits = 0, g_fn_misses = 0;

static CUdeviceptr _mg_upload(CUcontext ctx, const void *host,
                              size_t nbytes, int slot) {
    if (slot >= 0 && slot < _MG_BUF_MAX) {
        if (g_buf[slot] && g_buf_len[slot] >= nbytes) {
            g_buf_hits++;
            /* The upload happens whether or not the buffer was reused -- that
             * is what makes a hit safe. */
            if (nbytes) cuMemcpyHtoD(g_buf[slot], host, nbytes);
            return g_buf[slot];
        }
        g_buf_misses++;
        if (g_buf[slot]) {
            g_buf_total -= g_buf_len[slot];
            cuMemFree(g_buf[slot]);
            g_buf[slot] = 0;
            g_buf_len[slot] = 0;
        }
        /* Only adopt the new one if the cache is not already over its cap. */
        if (g_buf_total + nbytes <= _MG_BUF_TOTAL) {
            CUdeviceptr b;
            CUresult err = cuMemAlloc(&b, nbytes);
            if (err == CUDA_SUCCESS) {
                if (nbytes) cuMemcpyHtoD(b, host, nbytes);
                g_buf[slot] = b;
                g_buf_len[slot] = nbytes;
                g_buf_total += nbytes;
                return b;
            }
            g_buf[slot] = 0;
            g_buf_len[slot] = 0;
        }
    }
    /* Uncached path, and the fallback when the cap is hit. */
    CUdeviceptr b;
    cuMemAlloc(&b, nbytes);
    if (nbytes) cuMemcpyHtoD(b, host, nbytes);
    return b;
}

static CUfunction _mg_function(CUmodule mod, const char *name) {
    for (int i = 0; i < _MG_FN_MAX; i++) {
        if (g_fn_name[i] && strcmp(g_fn_name[i], name) == 0) {
            g_fn_hits++;
            return g_fn[i];
        }
    }
    g_fn_misses++;
    CUfunction fn;
    CUresult err = cuModuleGetFunction(&fn, mod, name);
    if (err != CUDA_SUCCESS) {
        _set_error("no kernel named '%s' in the compiled module", name);
        return NULL;
    }
    for (int i = 0; i < _MG_FN_MAX; i++) {
        if (!g_fn_name[i]) {
            g_fn_name[i] = strdup(name);
            g_fn[i] = fn;
            break;
        }
    }
    return fn;
}

static int mojo_cuda_dispatch_impl(const char *kernel_name,
                        int64_t n_bufs, void *const *bufs,
                        const int64_t *sizes,
                        int64_t n_scalars, void *const *scalars,
                        const uint8_t *widths,
                        const uint8_t *writable,
                        int64_t block_size, int64_t grid_size) {
    if (!g_have_device || !g_module) {
        _set_error("no CUDA device");
        return 0;
    }
    CUfunction fn = _mg_function(g_module, kernel_name);
    if (!fn) return 0;

    CUdeviceptr *devbufs = NULL;
    if (n_bufs > 0) {
        devbufs = (CUdeviceptr *)calloc((size_t)n_bufs, sizeof(CUdeviceptr));
        if (!devbufs) { _set_error("out of memory"); return 0; }
    }

    /* Upload buffers and scalars as kernel parameters.
     * PTX kernels expect parameters in a specific layout:
     * - Buffers first (as .param .global pointers)
     * - Scalars second (as .param .b32/.b64 values)
     * We use cuLaunchKernel with explicit parameter layout.
     */
    void **kernel_params = (void **)calloc((size_t)(n_bufs + n_scalars), sizeof(void *));
    if (!kernel_params) { free(devbufs); _set_error("out of memory"); return 0; }

    for (int64_t bi = 0; bi < n_bufs + n_scalars; bi++) {
        if (bi < n_bufs) {
            /* Buffer parameter */
            int64_t n = sizes ? sizes[bi] : 0;
            size_t nbytes = (size_t)(n * sizeof(float));
            CUdeviceptr db = _mg_upload(g_context, bufs[bi], nbytes, (int)bi);
            if (!db && nbytes > 0) {
                _set_error("buffer %lld allocation failed", (long long)bi);
                free(devbufs); free(kernel_params); return 0;
            }
            kernel_params[bi] = &devbufs[bi];
            if (devbufs) devbufs[bi] = db;
        } else {
            /* Scalar parameter */
            int64_t si = bi - n_bufs;
            uint8_t w = widths ? widths[si] : (uint8_t)sizeof(int64_t);
            if (w == 0) w = (uint8_t)sizeof(int64_t);
            /* Scalars are passed by value in PTX, so we just pass the pointer
             * to the already-narrowed value. The PTX parameter is .param .bXX
             * and the driver will copy the value. */
            kernel_params[bi] = scalars ? scalars[si] : NULL;
        }
    }

    /* Grid/block sizing.
     * Kernels in this tree guard with `if tid >= len { return; }`, so
     * over-dispatching is safe and under-dispatching silently leaves the
     * tail uninitialised. Take the element count from the largest buffer
     * and cover it exactly.
     */
    int block = block_size > 0 ? (int)block_size : 256;
    int grid;
    if (grid_size > 0) {
        grid = (int)grid_size;
    } else {
        int64_t need = 0;
        for (int64_t i = 0; i < n_bufs; i++)
            if (sizes && sizes[i] > need) need = sizes[i];
        grid = need > 0 ? (int)((need + block - 1) / block) : 1;
        if (grid > 0x7FFFFFFF) {
            _set_error("output of %lld elements needs more blocks than CUDA can dispatch",
                       (long long)need);
            free(devbufs); free(kernel_params); return 0;
        }
    }
    if (grid == 0) grid = 1;

    CUresult err = cuLaunchKernel(fn, grid, 1, 1, block, 1, 1, 0, NULL,
                                  kernel_params, NULL);
    if (err != CUDA_SUCCESS) {
        const char *err_str;
        cuGetErrorString(err, &err_str);
        _set_error("dispatch of '%s' failed: %s", kernel_name, err_str);
        free(devbufs); free(kernel_params); return 0;
    }

    /* Synchronize */
    cuCtxSynchronize();

    /* Copy back only the buffers the kernel could have WRITTEN. */
    for (int64_t i = 0; i < n_bufs; i++) {
        int64_t n = sizes ? sizes[i] : 0;
        if (devbufs[i] && (!writable || writable[i])) {
            cuMemcpyDtoH(bufs[i], devbufs[i], (size_t)(n * sizeof(float)));
        }
    }

    free(devbufs);
    free(kernel_params);
    return 1;
}

int mojo_cuda_init(const char *ptx_source) {
    if (g_have_device) return 1;
    if (g_context != NULL) return g_have_device;   /* already tried, no device */

    CUresult err = cuInit(0);
    if (err != CUDA_SUCCESS) {
        _set_error("cuInit failed");
        return 0;
    }

    int count = 0;
    err = cuDeviceGetCount(&count);
    if (err != CUDA_SUCCESS || count == 0) {
        _set_error("no CUDA device on this machine");
        return 0;
    }

    err = cuDeviceGet(&g_device, 0);  // Use device 0
    if (err != CUDA_SUCCESS) {
        _set_error("cuDeviceGet failed");
        return 0;
    }

    err = cuCtxCreate(&g_context, 0, g_device);
    if (err != CUDA_SUCCESS) {
        _set_error("cuCtxCreate failed");
        return 0;
    }

    /* Compile PTX source to a module */
    err = cuModuleLoadData(&g_module, ptx_source ? ptx_source : "");
    if (err != CUDA_SUCCESS) {
        const char *err_str;
        cuGetErrorString(err, &err_str);
        _set_error("PTX compile failed: %s", err_str);
        return 0;
    }

    g_have_device = 1;
    return 1;
}

int mojo_cuda_dispatch(const char *kernel_name,
                        int64_t n_bufs, void *const *bufs,
                        const int64_t *sizes,
                        int64_t n_scalars, void *const *scalars,
                        const uint8_t *widths,
                        const uint8_t *writable,
                        int64_t block_size, int64_t grid_size) {
    int rc = mojo_cuda_dispatch_impl(kernel_name, n_bufs, bufs, sizes,
                                      n_scalars, scalars, widths, writable,
                                      block_size, grid_size);
    if (rc) g_dispatches++; else g_failures++;
    return rc;
}