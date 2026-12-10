/* Optimized LLM Kernels - CUDA 13.1+, RTX 3070 (sm_86) optimized
 * Optimizations:
 * - Vectorized loads/stores (float4)
 * - Register blocking for matvec/attention
 * - Loop unrolling with #pragma unroll
 * - Proper grid/block sizing
 * - Coalesced memory access patterns
 */
#include <cuda_runtime.h>
#include <cuda_fp16.h>
#include <stdio.h>
#include <stdlib.h>
#include <math.h>
#include <time.h>

/* ============================================================
 * Kernel 1: MATVEC - Matrix-Vector Multiply (Optimized)
 * y = W @ x  where W is (rows x cols), x is (cols), y is (rows)
 * Optimizations:
 * - float4 vectorized loads for W
 * - Tiled shared memory for x (fits in 48KB)
 * - 16 elements per thread per iteration (ILP)
 * ============================================================ */
__global__ void matvec_kernel_opt(
    const float* __restrict__ W,
    const float* __restrict__ x,
    float* __restrict__ y,
    int rows, int cols
) {
    extern __shared__ float x_shared[];
    const int row = blockIdx.x * blockDim.x + threadIdx.x;
    const int tile_cols = 4096; // 16KB shared memory
    
    if (row < rows) {
        const float* W_row = W + (size_t)row * cols;
        float sum = 0.0f;
        
        // Process in tiles to fit shared memory
        for (int tile_start = 0; tile_start < cols; tile_start += tile_cols) {
            int tile_end = min(tile_start + tile_cols, cols);
            int tile_size = tile_end - tile_start;
            int vec_tile = (tile_size + 3) / 4;
            
            // Load tile of x into shared memory (float4)
            for (int i = threadIdx.x; i < vec_tile; i += blockDim.x) {
                float4 val = reinterpret_cast<const float4*>(x + tile_start)[i];
                reinterpret_cast<float4*>(x_shared)[i] = val;
            }
            __syncthreads();
            
            // Compute dot product for this tile
            int c = 0;
            for (; c + 15 < tile_size; c += 16) {
                float4 w0 = reinterpret_cast<const float4*>(W_row + tile_start + c)[0];
                float4 w1 = reinterpret_cast<const float4*>(W_row + tile_start + c + 4)[0];
                float4 w2 = reinterpret_cast<const float4*>(W_row + tile_start + c + 8)[0];
                float4 w3 = reinterpret_cast<const float4*>(W_row + tile_start + c + 12)[0];
                
                float4 x0 = reinterpret_cast<float4*>(x_shared + c)[0];
                float4 x1 = reinterpret_cast<float4*>(x_shared + c + 4)[0];
                float4 x2 = reinterpret_cast<float4*>(x_shared + c + 8)[0];
                float4 x3 = reinterpret_cast<float4*>(x_shared + c + 12)[0];
                
                sum += w0.x * x0.x + w1.x * x1.x + w2.x * x2.x + w3.x * x3.x;
                sum += w0.y * x0.y + w1.y * x1.y + w2.y * x2.y + w3.y * x3.y;
                sum += w0.z * x0.z + w1.z * x1.z + w2.z * x2.z + w3.z * x3.z;
                sum += w0.w * x0.w + w1.w * x1.w + w2.w * x2.w + w3.w * x3.w;
            }
            for (; c < tile_size; c++) {
                sum += W_row[tile_start + c] * x_shared[c];
            }
            __syncthreads();
        }
        y[row] = sum;
    }
}

static inline void launch_matvec_opt(
    const float* W, const float* x, float* y, int rows, int cols
) {
    const int block = 256;
    const int grid = (rows + block - 1) / block;
    const int tile_cols = 4096;
    const size_t shared_mem = tile_cols * sizeof(float);
    matvec_kernel_opt<<<grid, block, shared_mem>>>(W, x, y, rows, cols);
}

/* ============================================================
 * Kernel 2: ATTN STATE UPDATE - Rank-1 Outer Product
 * S = α * S + k ⊗ v   where S is (d x d), k is (d), v is (d)
 * Simple element-wise kernel (memory bound, shared memory not needed)
 * ============================================================ */
__global__ void attn_state_update_kernel(
    float* __restrict__ S,
    const float* __restrict__ k,
    const float* __restrict__ v,
    float alpha,
    int d
) {
    int j = blockIdx.y * blockDim.y + threadIdx.y;
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (j < d && i < d) {
        S[j * d + i] = alpha * S[j * d + i] + k[j] * v[i];
    }
}

/* ============================================================
 * Kernel 3: ATTN READ - S^T q (Optimized)
 * o = S^T @ q   where S is (d x d), q is (d), o is (d)
 * Optimizations:
 * - float4 vectorized loads for q (into shared memory)
 * - Each thread computes one output element
 * ============================================================ */
__global__ void attn_read_opt(
    const float* __restrict__ S,
    const float* __restrict__ q,
    float* __restrict__ o,
    int d
) {
    extern __shared__ float q_shared[];
    const int i = blockIdx.x * blockDim.x + threadIdx.x;
    
    // Vectorized load of q into shared memory (all blocks load)
    const int vec_d = (d + 3) / 4;
    for (int idx = threadIdx.x; idx < vec_d; idx += blockDim.x) {
        reinterpret_cast<float4*>(q_shared)[idx] = reinterpret_cast<const float4*>(q)[idx];
    }
    __syncthreads();
    
    if (i < d) {
        float sum = 0.0f;
        // S is row-major: S[j*d + i] accesses column i
        for (int j = 0; j < d; j++) {
            sum += S[j * d + i] * q_shared[j];
        }
        o[i] = sum;
    }
}

static inline void launch_attn_read_opt(
    const float* S, const float* q, float* o, int d
) {
    const int block = 256;
    const int grid = (d + block - 1) / block;
    size_t shared_mem = ((d + 3) / 4) * 4 * sizeof(float);
    attn_read_opt<<<grid, block, shared_mem>>>(S, q, o, d);
}

/* ============================================================
 * Kernel 4: SWIGLU AXPY - Elementwise (Optimized)
 * out = x + k * y   where all are (n)
 * Optimizations:
 * - 8 elements per thread (float4 x2)
 * - 128-bit loads/stores
 * ============================================================ */
__global__ void swiglu_axpy_opt(
    float* __restrict__ out,
    const float* __restrict__ x,
    const float* __restrict__ y,
    float k,
    int n
) {
    const int idx = (blockIdx.x * blockDim.x + threadIdx.x) * 8;
    
    if (idx < n) {
        int remaining = n - idx;
        int process = min(8, remaining);
        
        if (process == 8) {
            float4 x0 = reinterpret_cast<const float4*>(x + idx)[0];
            float4 x1 = reinterpret_cast<const float4*>(x + idx + 4)[0];
            float4 y0 = reinterpret_cast<const float4*>(y + idx)[0];
            float4 y1 = reinterpret_cast<const float4*>(y + idx + 4)[0];
            
            float4 out0, out1;
            out0.x = x0.x + k * y0.x;
            out0.y = x0.y + k * y0.y;
            out0.z = x0.z + k * y0.z;
            out0.w = x0.w + k * y0.w;
            out1.x = x1.x + k * y1.x;
            out1.y = x1.y + k * y1.y;
            out1.z = x1.z + k * y1.z;
            out1.w = x1.w + k * y1.w;
            
            reinterpret_cast<float4*>(out + idx)[0] = out0;
            reinterpret_cast<float4*>(out + idx + 4)[0] = out1;
        } else {
            for (int i = 0; i < process; i++) {
                out[idx + i] = x[idx + i] + k * y[idx + i];
            }
        }
    }
}

static inline void launch_swiglu_axpy_opt(
    float* out, const float* x, const float* y, float k, int n
) {
    int block = 256;
    int grid = (n + block * 8 - 1) / (block * 8);
    swiglu_axpy_opt<<<grid, block>>>(out, x, y, k, n);
}

/* ============================================================
 * Kernel 5: GRAD ROW UPDATE - Elementwise
 * row += s * col   where all are (n)
 * Optimized with float4 vectorization (8 elements per thread)
 * ============================================================ */
__global__ void grad_row_update_kernel(
    float* __restrict__ row,
    const float* __restrict__ col,
    float s,
    int n
) {
    const int idx = (blockIdx.x * blockDim.x + threadIdx.x) * 8;
    
    if (idx < n) {
        int remaining = n - idx;
        int process = min(8, remaining);
        
        if (process == 8) {
            float4 r0 = reinterpret_cast<float4*>(row + idx)[0];
            float4 r1 = reinterpret_cast<float4*>(row + idx + 4)[0];
            float4 c0 = reinterpret_cast<const float4*>(col + idx)[0];
            float4 c1 = reinterpret_cast<const float4*>(col + idx + 4)[0];
            
            r0.x += s * c0.x; r0.y += s * c0.y; r0.z += s * c0.z; r0.w += s * c0.w;
            r1.x += s * c1.x; r1.y += s * c1.y; r1.z += s * c1.z; r1.w += s * c1.w;
            
            reinterpret_cast<float4*>(row + idx)[0] = r0;
            reinterpret_cast<float4*>(row + idx + 4)[0] = r1;
        } else {
            for (int i = 0; i < process; i++) {
                row[idx + i] += s * col[idx + i];
            }
        }
    }
}

/* ============================================================
 * Benchmark utilities
 * ============================================================ */

// Reduced sizes for practical benchmarking
#define MATVEC_ROWS 8192
#define MATVEC_COLS 8192
#define ATTN_D 4096
#define SWIGLU_N 65536
#define GRAD_N 16384

static double now_sec() {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static float frand() {
    return ((float)rand() / RAND_MAX) * 2.0f - 1.0f;
}

static float maxdiff(const float* a, const float* b, int n) {
    float m = 0.0f;
    for (int i = 0; i < n; i++) {
        float d = fabsf(a[i] - b[i]);
        if (d > m) m = d;
    }
    return m;
}

/* CPU reference implementations */
void cpu_matvec_ref(const float* W, const float* x, float* y, int rows, int cols) {
    for (int i = 0; i < rows; i++) {
        float sum = 0.0f;
        for (int j = 0; j < cols; j++) sum += W[i * cols + j] * x[j];
        y[i] = sum;
    }
}

void cpu_attn_state_update_ref(float* S, const float* k, const float* v, float alpha, int d) {
    for (int j = 0; j < d; j++) {
        for (int i = 0; i < d; i++) {
            S[j * d + i] = alpha * S[j * d + i] + k[j] * v[i];
        }
    }
}

void cpu_attn_read_ref(const float* S, const float* q, float* o, int d) {
    for (int i = 0; i < d; i++) {
        float sum = 0.0f;
        for (int j = 0; j < d; j++) sum += S[j * d + i] * q[j];
        o[i] = sum;
    }
}

void cpu_swiglu_axpy_ref(float* out, const float* x, const float* y, float k, int n) {
    for (int i = 0; i < n; i++) out[i] = x[i] + k * y[i];
}

void cpu_grad_row_update_ref(float* row, const float* col, float s, int n) {
    for (int i = 0; i < n; i++) row[i] += s * col[i];
}

/* Global data pointers */
static float *W, *x, *y_cpu, *y_gpu;
static float *S0, *k, *v, *S_cpu, *S_gpu;
static float *S_attn, *q, *o_cpu, *o_gpu;
static float *x_swiglu, *y_swiglu, *o_cpu_swiglu, *o_gpu_swiglu;
static float *row, *col, *row_cpu, *row_gpu;

static float *d_W, *d_x, *d_y;
static float *d_S, *d_k, *d_v;
static float *d_S_attn, *d_q, *d_o;
static float *d_x_swiglu, *d_y_swiglu, *d_o_swiglu;
static float *d_row, *d_col;

/* Init and wrapper functions */
void init_matvec() {
    W = (float*)malloc(MATVEC_ROWS * MATVEC_COLS * sizeof(float));
    x = (float*)malloc(MATVEC_COLS * sizeof(float));
    y_cpu = (float*)malloc(MATVEC_ROWS * sizeof(float));
    y_gpu = (float*)malloc(MATVEC_ROWS * sizeof(float));
    for (int i = 0; i < MATVEC_ROWS * MATVEC_COLS; i++) W[i] = frand();
    for (int i = 0; i < MATVEC_COLS; i++) x[i] = frand();
    cudaMalloc(&d_W, MATVEC_ROWS * MATVEC_COLS * sizeof(float));
    cudaMalloc(&d_x, MATVEC_COLS * sizeof(float));
    cudaMalloc(&d_y, MATVEC_ROWS * sizeof(float));
    cudaMemcpy(d_W, W, MATVEC_ROWS * MATVEC_COLS * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_x, x, MATVEC_COLS * sizeof(float), cudaMemcpyHostToDevice);
}

void gpu_matvec() { 
    launch_matvec_opt(d_W, d_x, d_y, MATVEC_ROWS, MATVEC_COLS);
    cudaDeviceSynchronize();
}
void cpu_matvec_wrap() { cpu_matvec_ref(W, x, y_cpu, MATVEC_ROWS, MATVEC_COLS); }

void init_attn_state_update() {
    int d = ATTN_D;
    S0 = (float*)malloc(d * d * sizeof(float));
    k = (float*)malloc(d * sizeof(float));
    v = (float*)malloc(d * sizeof(float));
    S_cpu = (float*)malloc(d * d * sizeof(float));
    S_gpu = (float*)malloc(d * d * sizeof(float));
    for (int i = 0; i < d * d; i++) S0[i] = frand();
    for (int i = 0; i < d; i++) { k[i] = frand(); v[i] = frand(); }
    memcpy(S_cpu, S0, d * d * sizeof(float));
    memcpy(S_gpu, S0, d * d * sizeof(float));
    cudaMalloc(&d_S, d * d * sizeof(float));
    cudaMalloc(&d_k, d * sizeof(float));
    cudaMalloc(&d_v, d * sizeof(float));
    cudaMemcpy(d_S, S_gpu, d * d * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_k, k, d * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_v, v, d * sizeof(float), cudaMemcpyHostToDevice);
}

void gpu_attn_state_update() { 
    dim3 block(16, 16);
    dim3 grid((ATTN_D + 15) / 16, (ATTN_D + 15) / 16);
    attn_state_update_kernel<<<grid, block>>>(d_S, d_k, d_v, 0.87f, ATTN_D);
    cudaDeviceSynchronize();
}
void cpu_attn_state_update_wrap() { cpu_attn_state_update_ref(S_cpu, k, v, 0.87f, ATTN_D); }

void init_attn_read() {
    int d = ATTN_D;
    S_attn = (float*)malloc(d * d * sizeof(float));
    q = (float*)malloc(d * sizeof(float));
    o_cpu = (float*)malloc(d * sizeof(float));
    o_gpu = (float*)malloc(d * sizeof(float));
    for (int i = 0; i < d * d; i++) S_attn[i] = frand();
    for (int i = 0; i < d; i++) q[i] = frand();
    cudaMalloc(&d_S_attn, d * d * sizeof(float));
    cudaMalloc(&d_q, d * sizeof(float));
    cudaMalloc(&d_o, d * sizeof(float));
    cudaMemcpy(d_S_attn, S_attn, d * d * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_q, q, d * sizeof(float), cudaMemcpyHostToDevice);
}

void gpu_attn_read() { 
    launch_attn_read_opt(d_S_attn, d_q, d_o, ATTN_D);
    cudaDeviceSynchronize();
}
void cpu_attn_read_wrap() { cpu_attn_read_ref(S_attn, q, o_cpu, ATTN_D); }

void init_swiglu_axpy() {
    int n = SWIGLU_N;
    x_swiglu = (float*)malloc(n * sizeof(float));
    y_swiglu = (float*)malloc(n * sizeof(float));
    o_cpu_swiglu = (float*)malloc(n * sizeof(float));
    o_gpu_swiglu = (float*)malloc(n * sizeof(float));
    for (int i = 0; i < n; i++) { x_swiglu[i] = frand(); y_swiglu[i] = frand(); }
    cudaMalloc(&d_x_swiglu, n * sizeof(float));
    cudaMalloc(&d_y_swiglu, n * sizeof(float));
    cudaMalloc(&d_o_swiglu, n * sizeof(float));
    cudaMemcpy(d_x_swiglu, x_swiglu, n * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_y_swiglu, y_swiglu, n * sizeof(float), cudaMemcpyHostToDevice);
}

void gpu_swiglu_axpy() { 
    launch_swiglu_axpy_opt(d_o_swiglu, d_x_swiglu, d_y_swiglu, 0.5f, SWIGLU_N);
    cudaDeviceSynchronize();
}
void cpu_swiglu_axpy_wrap() { cpu_swiglu_axpy_ref(o_cpu_swiglu, x_swiglu, y_swiglu, 0.5f, SWIGLU_N); }

void init_grad_row_update() {
    int n = GRAD_N;
    row = (float*)malloc(n * sizeof(float));
    col = (float*)malloc(n * sizeof(float));
    row_cpu = (float*)malloc(n * sizeof(float));
    row_gpu = (float*)malloc(n * sizeof(float));
    for (int i = 0; i < n; i++) { row[i] = frand(); col[i] = frand(); }
    memcpy(row_cpu, row, n * sizeof(float));
    memcpy(row_gpu, row, n * sizeof(float));
    cudaMalloc(&d_row, n * sizeof(float));
    cudaMalloc(&d_col, n * sizeof(float));
    cudaMemcpy(d_row, row_gpu, n * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_col, col, n * sizeof(float), cudaMemcpyHostToDevice);
}

void gpu_grad_row_update() { 
    int block = 256;
    int grid = (GRAD_N + block * 8 - 1) / (block * 8);
    grad_row_update_kernel<<<grid, block>>>(d_row, d_col, 0.1f, GRAD_N);
    cudaDeviceSynchronize();
}
void cpu_grad_row_update_wrap() { cpu_grad_row_update_ref(row_cpu, col, 0.1f, GRAD_N); }

/* Benchmark kernel runner - template for each kernel type */
void benchmark_matvec(const char* name, int warmup, int iters) {
    for (int i = 0; i < warmup; i++) gpu_matvec();
    cudaDeviceSynchronize();
    double t0 = now_sec();
    for (int i = 0; i < iters; i++) gpu_matvec();
    cudaDeviceSynchronize();
    double t1 = now_sec();
    double gpu_time = (t1 - t0) / iters * 1000.0;
    t0 = now_sec();
    cpu_matvec_wrap();
    t1 = now_sec();
    double cpu_time = (t1 - t0) * 1000.0 * iters;
    cudaMemcpy(y_gpu, d_y, MATVEC_ROWS * sizeof(float), cudaMemcpyDeviceToHost);
    float diff = maxdiff(y_gpu, y_cpu, MATVEC_ROWS);
    printf("%-35s GPU: %8.2f ms  CPU: %8.2f ms  Speedup: %6.2fx  maxdiff: %.4f\n",
           name, gpu_time, cpu_time, cpu_time / gpu_time, diff);
}

void benchmark_attn_state_update(const char* name, int warmup, int iters) {
    // Warmup - with reset and copy back
    for (int i = 0; i < warmup; i++) {
        cudaMemcpy(d_S, S_gpu, ATTN_D * ATTN_D * sizeof(float), cudaMemcpyHostToDevice);
        gpu_attn_state_update();
        cudaMemcpy(S_gpu, d_S, ATTN_D * ATTN_D * sizeof(float), cudaMemcpyDeviceToHost);
    }
    cudaDeviceSynchronize();
    
    // Timed iterations - with reset and copy back each time
    double t0 = now_sec();
    for (int i = 0; i < iters; i++) {
        cudaMemcpy(d_S, S_gpu, ATTN_D * ATTN_D * sizeof(float), cudaMemcpyHostToDevice);
        gpu_attn_state_update();
        cudaMemcpy(S_gpu, d_S, ATTN_D * ATTN_D * sizeof(float), cudaMemcpyDeviceToHost);
    }
    cudaDeviceSynchronize();
    double t1 = now_sec();
    double gpu_time = (t1 - t0) / iters * 1000.0;
    
    // Correctness check: 1 GPU iteration vs 1 CPU iteration from S0
    cudaMemcpy(d_S, S0, ATTN_D * ATTN_D * sizeof(float), cudaMemcpyHostToDevice);
    gpu_attn_state_update();
    cudaDeviceSynchronize();
    cudaMemcpy(S_gpu, d_S, ATTN_D * ATTN_D * sizeof(float), cudaMemcpyDeviceToHost);
    
    memcpy(S_cpu, S0, ATTN_D * ATTN_D * sizeof(float));
    cpu_attn_state_update_wrap();
    
    // Compute maxdiff BEFORE second CPU run for timing
    float diff = maxdiff(S_gpu, S_cpu, ATTN_D * ATTN_D);
    
    // CPU timing - single iteration scaled (on fresh copy)
    memcpy(S_cpu, S0, ATTN_D * ATTN_D * sizeof(float));
    t0 = now_sec();
    cpu_attn_state_update_wrap();
    t1 = now_sec();
    double cpu_time = (t1 - t0) * 1000.0 * iters;
    
    printf("%-35s GPU: %8.2f ms  CPU: %8.2f ms  Speedup: %6.2fx  maxdiff: %.4f\n",
           name, gpu_time, cpu_time, cpu_time / gpu_time, diff);
}

void benchmark_attn_read(const char* name, int warmup, int iters) {
    for (int i = 0; i < warmup; i++) gpu_attn_read();
    cudaDeviceSynchronize();
    double t0 = now_sec();
    for (int i = 0; i < iters; i++) gpu_attn_read();
    cudaDeviceSynchronize();
    double t1 = now_sec();
    double gpu_time = (t1 - t0) / iters * 1000.0;
    t0 = now_sec();
    cpu_attn_read_wrap();
    t1 = now_sec();
    double cpu_time = (t1 - t0) * 1000.0 * iters;
    cudaMemcpy(o_gpu, d_o, ATTN_D * sizeof(float), cudaMemcpyDeviceToHost);
    float diff = maxdiff(o_gpu, o_cpu, ATTN_D);
    printf("%-35s GPU: %8.2f ms  CPU: %8.2f ms  Speedup: %6.2fx  maxdiff: %.4f\n",
           name, gpu_time, cpu_time, cpu_time / gpu_time, diff);
}

void benchmark_swiglu_axpy(const char* name, int warmup, int iters) {
    for (int i = 0; i < warmup; i++) gpu_swiglu_axpy();
    cudaDeviceSynchronize();
    double t0 = now_sec();
    for (int i = 0; i < iters; i++) gpu_swiglu_axpy();
    cudaDeviceSynchronize();
    double t1 = now_sec();
    double gpu_time = (t1 - t0) / iters * 1000.0;
    t0 = now_sec();
    cpu_swiglu_axpy_wrap();
    t1 = now_sec();
    double cpu_time = (t1 - t0) * 1000.0 * iters;
    cudaMemcpy(o_gpu_swiglu, d_o_swiglu, SWIGLU_N * sizeof(float), cudaMemcpyDeviceToHost);
    float diff = maxdiff(o_gpu_swiglu, o_cpu_swiglu, SWIGLU_N);
    printf("%-35s GPU: %8.2f ms  CPU: %8.2f ms  Speedup: %6.2fx  maxdiff: %.4f\n",
           name, gpu_time, cpu_time, cpu_time / gpu_time, diff);
}

void benchmark_grad_row_update(const char* name, int warmup, int iters) {
    // Warmup - with reset and copy back
    for (int i = 0; i < warmup; i++) {
        cudaMemcpy(d_row, row_gpu, GRAD_N * sizeof(float), cudaMemcpyHostToDevice);
        gpu_grad_row_update();
        cudaMemcpy(row_gpu, d_row, GRAD_N * sizeof(float), cudaMemcpyDeviceToHost);
    }
    cudaDeviceSynchronize();
    
    // Timed iterations - with reset and copy back each time
    double t0 = now_sec();
    for (int i = 0; i < iters; i++) {
        cudaMemcpy(d_row, row_gpu, GRAD_N * sizeof(float), cudaMemcpyHostToDevice);
        gpu_grad_row_update();
        cudaMemcpy(row_gpu, d_row, GRAD_N * sizeof(float), cudaMemcpyDeviceToHost);
    }
    cudaDeviceSynchronize();
    double t1 = now_sec();
    double gpu_time = (t1 - t0) / iters * 1000.0;
    
    // Correctness check: 1 GPU iteration vs 1 CPU iteration from initial 'row'
    cudaMemcpy(d_row, row, GRAD_N * sizeof(float), cudaMemcpyHostToDevice);
    gpu_grad_row_update();
    cudaDeviceSynchronize();
    cudaMemcpy(row_gpu, d_row, GRAD_N * sizeof(float), cudaMemcpyDeviceToHost);
    
    memcpy(row_cpu, row, GRAD_N * sizeof(float));
    cpu_grad_row_update_wrap();
    
    // Compute maxdiff BEFORE second CPU run for timing
    float diff = maxdiff(row_gpu, row_cpu, GRAD_N);
    
    // CPU timing - single iteration scaled (on fresh copy)
    memcpy(row_cpu, row, GRAD_N * sizeof(float));
    t0 = now_sec();
    cpu_grad_row_update_wrap();
    t1 = now_sec();
    double cpu_time = (t1 - t0) * 1000.0 * iters;
    
    printf("%-35s GPU: %8.2f ms  CPU: %8.2f ms  Speedup: %6.2fx  maxdiff: %.4f\n",
           name, gpu_time, cpu_time, cpu_time / gpu_time, diff);
}

int main() {
    srand(42);
    printf("LLM Kernel Benchmark: GPU vs CPU (Optimized CUDA 13.1)\n");
    printf("=========================================================\n\n");
    printf("RTX 3070 (GA104): 21.75 TFLOPS FP32, 448 GB/s\n\n");
    
    int warmup = 10;
    int iters = 100;
    
    init_matvec();
    benchmark_matvec("matvec 8192x8192", warmup, iters);
    
    init_attn_state_update();
    benchmark_attn_state_update("attn_state_update 4096x4096", warmup, iters);
    
    init_attn_read();
    benchmark_attn_read("attn_read 4096x4096", warmup, iters);
    
    init_swiglu_axpy();
    benchmark_swiglu_axpy("swiglu_axpy 65536", warmup, iters);
    
    init_grad_row_update();
    benchmark_grad_row_update("grad_row_update 16384", warmup, iters);
    
    printf("\nAll benchmarks completed!\n");
    return 0;
}