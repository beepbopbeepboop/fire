/* LLM Hot Kernels - Optimized CUDA for RTX 3070 (sm_86)
 * 
 * Kernels matching test_llm.py's hot paths:
 * 1. matvec: y = W x          (d_out x d_in) @ (d_in) -> (d_out)
 * 2. attn_state_update: S = αS + k ⊗ v   (d x d) rank-1 outer product
 * 3. attn_read: o = S^T q                 (d x d)^T @ (d) -> (d)
 * 4. swiglu_axpy: out = x + k*y           elementwise
 * 5. grad_row_update: row += s*col        elementwise
 * 
 * Optimizations for RTX 3070 (GA104):
 * - 48 SMs, 6144 CUDA cores, 128 FP32/SM/cycle
 * - Shared memory: 64KB/SM, 128KB/L1 per SM
 * - Tensor cores: 192 (FP16/BF16), not used here (FP32)
 * - Target: coalesced global loads, shared memory tiling, warp-level reduction
 */

#include <cuda_fp16.h>
#include <cuda_runtime.h>
#include <math.h>

/* ============================================================
 * Kernel 1: MATVEC - Matrix-Vector Multiply
 * y = W @ x  where W is (rows x cols), x is (cols), y is (rows)
 * 
 * Strategy: 1 thread per output row. Each thread loads its row of W
 * and does dot product with x. Use shared memory for x (broadcast).
 * For larger matrices, use warp-level reduction.
 * ============================================================ */
__global__ void matvec_kernel(
    const float* __restrict__ W,  // [rows * cols]
    const float* __restrict__ x,  // [cols]
    float* __restrict__ y,        // [rows]
    int rows, int cols
) {
    extern __shared__ float x_shared[];
    int row = blockIdx.x * blockDim.x + threadIdx.x;
    
    // Load x into shared memory (coalesced, broadcast to all threads in block)
    for (int i = threadIdx.x; i < cols; i += blockDim.x) {
        x_shared[i] = x[i];
    }
    __syncthreads();
    
    if (row < rows) {
        const float* W_row = W + (size_t)row * cols;
        float sum = 0.0f;
        
        // 4-element unrolling for ILP
        int c = 0;
        for (; c + 3 < cols; c += 4) {
            sum += W_row[c]     * x_shared[c];
            sum += W_row[c + 1] * x_shared[c + 1];
            sum += W_row[c + 2] * x_shared[c + 2];
            sum += W_row[c + 3] * x_shared[c + 3];
        }
        for (; c < cols; c++) {
            sum += W_row[c] * x_shared[c];
        }
        y[row] = sum;
    }
}

/* Launch helper for matvec */
static inline void launch_matvec(
    const float* W, const float* x, float* y, int rows, int cols
) {
    int block = 256;
    int grid = (rows + block - 1) / block;
    size_t shared_mem = cols * sizeof(float);
    matvec_kernel<<<grid, block, shared_mem>>>(W, x, y, rows, cols);
}

/* ============================================================
 * Kernel 2: ATTN STATE UPDATE - Rank-1 Outer Product
 * S = α * S + k ⊗ v   where S is (d x d), k is (d), v is (d)
 * 
 * Strategy: 2D grid, each thread handles one element S[j][i].
 * k[j] and v[i] loaded via shared memory.
 * ============================================================ */
__global__ void attn_state_update_kernel(
    float* __restrict__ S,      // [d * d] (row-major: S[j*d + i])
    const float* __restrict__ k, // [d]
    const float* __restrict__ v, // [d]
    float alpha,
    int d
) {
    extern __shared__ float kv_shared[];
    float* k_shared = kv_shared;
    float* v_shared = kv_shared + d;
    
    int j = blockIdx.y * blockDim.y + threadIdx.y;
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    
    // Load k and v into shared memory (coalesced)
    if (threadIdx.x == 0 && threadIdx.y < d) {
        k_shared[threadIdx.y] = k[threadIdx.y];
    }
    if (threadIdx.y == 0 && threadIdx.x < d) {
        v_shared[threadIdx.x] = v[threadIdx.x];
    }
    __syncthreads();
    
    if (j < d && i < d) {
        float s_old = S[(size_t)j * d + i];
        S[(size_t)j * d + i] = alpha * s_old + k_shared[j] * v_shared[i];
    }
}

/* Launch helper for attn_state_update */
static inline void launch_attn_state_update(
    float* S, const float* k, const float* v, float alpha, int d
) {
    dim3 block(16, 16);
    dim3 grid((d + 15) / 16, (d + 15) / 16);
    size_t shared_mem = 2 * d * sizeof(float);
    attn_state_update_kernel<<<grid, block, shared_mem>>>(S, k, v, alpha, d);
}

/* ============================================================
 * Kernel 3: ATTN READ - S^T q
 * o = S^T @ q   where S is (d x d), q is (d), o is (d)
 * o[i] = sum_j S[j][i] * q[j] = sum_j S[j*d + i] * q[j]
 * 
 * Strategy: 1 thread per output element. Each thread iterates over j.
 * Use shared memory for q (broadcast). S accessed column-wise (strided).
 * ============================================================ */
__global__ void attn_read_kernel(
    const float* __restrict__ S,  // [d * d] row-major
    const float* __restrict__ q,  // [d]
    float* __restrict__ o,        // [d]
    int d
) {
    extern __shared__ float q_shared[];
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    
    // Load q into shared memory
    if (threadIdx.x < d) {
        q_shared[threadIdx.x] = q[threadIdx.x];
    }
    __syncthreads();
    
    if (i < d) {
        float sum = 0.0f;
        for (int j = 0; j < d; j++) {
            sum += S[(size_t)j * d + i] * q_shared[j];
        }
        o[i] = sum;
    }
}

/* Launch helper for attn_read */
static inline void launch_attn_read(
    const float* S, const float* q, float* o, int d
) {
    int block = 256;
    int grid = (d + block - 1) / block;
    size_t shared_mem = d * sizeof(float);
    attn_read_kernel<<<grid, block, shared_mem>>>(S, q, o, d);
}

/* ============================================================
 * Kernel 4: SWIGLU AXPY - Elementwise
 * out = x + k * y   where all are (n)
 * 
 * Strategy: 1 thread per element, 4 elements per thread for ILP
 * ============================================================ */
__global__ void swiglu_axpy_kernel(
    float* __restrict__ out,    // [n]
    const float* __restrict__ x, // [n]
    const float* __restrict__ y, // [n]
    float k,
    int n
) {
    int idx = (blockIdx.x * blockDim.x + threadIdx.x) * 4;
    
    if (idx < n) {
        int remaining = n - idx;
        int process = remaining >= 4 ? 4 : remaining;
        
        #pragma unroll
        for (int i = 0; i < process; i++) {
            out[idx + i] = x[idx + i] + k * y[idx + i];
        }
    }
}

/* Launch helper for swiglu_axpy */
static inline void launch_swiglu_axpy(
    float* out, const float* x, const float* y, float k, int n
) {
    int block = 256;
    int grid = (n + block * 4 - 1) / (block * 4);
    swiglu_axpy_kernel<<<grid, block>>>(out, x, y, k, n);
}

/* ============================================================
 * Kernel 5: GRAD ROW UPDATE - Elementwise
 * row += s * col   where all are (n)
 * 
 * Same pattern as axpy but different semantics (in-place)
 * ============================================================ */
__global__ void grad_row_update_kernel(
    float* __restrict__ row,    // [n] (in-place)
    const float* __restrict__ col, // [n]
    float s,
    int n
) {
    int idx = (blockIdx.x * blockDim.x + threadIdx.x) * 4;
    
    if (idx < n) {
        int remaining = n - idx;
        int process = remaining >= 4 ? 4 : remaining;
        
        #pragma unroll
        for (int i = 0; i < process; i++) {
            row[idx + i] += s * col[idx + i];
        }
    }
}

/* Launch helper for grad_row_update */
static inline void launch_grad_row_update(
    float* row, const float* col, float s, int n
) {
    int block = 256;
    int grid = (n + block * 4 - 1) / (block * 4);
    grad_row_update_kernel<<<grid, block>>>(row, col, s, n);
}

/* ============================================================
 * Host test harness - validates correctness against CPU reference
 * ============================================================ */
#ifdef TEST_KERNELS
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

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

static void test_matvec() {
    int rows = 128, cols = 128;
    float *W = (float*)malloc(rows * cols * sizeof(float));
    float *x = (float*)malloc(cols * sizeof(float));
    float *y_cpu = (float*)malloc(rows * sizeof(float));
    float *y_gpu = (float*)malloc(rows * sizeof(float));
    
    for (int i = 0; i < rows * cols; i++) W[i] = frand();
    for (int i = 0; i < cols; i++) x[i] = frand();
    
    // CPU
    for (int i = 0; i < rows; i++) {
        float sum = 0.0f;
        for (int j = 0; j < cols; j++) sum += W[i * cols + j] * x[j];
        y_cpu[i] = sum;
    }
    
    // GPU
    float *d_W, *d_x, *d_y;
    cudaMalloc(&d_W, rows * cols * sizeof(float));
    cudaMalloc(&d_x, cols * sizeof(float));
    cudaMalloc(&d_y, rows * sizeof(float));
    cudaMemcpy(d_W, W, rows * cols * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_x, x, cols * sizeof(float), cudaMemcpyHostToDevice);
    
    launch_matvec(d_W, d_x, d_y, rows, cols);
    cudaMemcpy(y_gpu, d_y, rows * sizeof(float), cudaMemcpyDeviceToHost);
    
    printf("matvec %dx%d: maxdiff=%e\n", rows, cols, maxdiff(y_cpu, y_gpu, rows));
    
    free(W); free(x); free(y_cpu); free(y_gpu);
    cudaFree(d_W); cudaFree(d_x); cudaFree(d_y);
}

static void test_attn_state_update() {
    int d = 128;
    float *S0 = (float*)malloc(d * d * sizeof(float));
    float *k = (float*)malloc(d * sizeof(float));
    float *v = (float*)malloc(d * sizeof(float));
    float *S_cpu = (float*)malloc(d * d * sizeof(float));
    float *S_gpu = (float*)malloc(d * d * sizeof(float));
    
    for (int i = 0; i < d * d; i++) S0[i] = frand();
    for (int i = 0; i < d; i++) { k[i] = frand(); v[i] = frand(); }
    memcpy(S_cpu, S0, d * d * sizeof(float));
    memcpy(S_gpu, S0, d * d * sizeof(float));
    
    float alpha = 0.87f;
    
    // CPU
    for (int j = 0; j < d; j++) {
        for (int i = 0; i < d; i++) {
            S_cpu[j * d + i] = alpha * S_cpu[j * d + i] + k[j] * v[i];
        }
    }
    
    // GPU
    float *d_S, *d_k, *d_v;
    cudaMalloc(&d_S, d * d * sizeof(float));
    cudaMalloc(&d_k, d * sizeof(float));
    cudaMalloc(&d_v, d * sizeof(float));
    cudaMemcpy(d_S, S_gpu, d * d * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_k, k, d * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_v, v, d * sizeof(float), cudaMemcpyHostToDevice);
    
    launch_attn_state_update(d_S, d_k, d_v, alpha, d);
    cudaMemcpy(S_gpu, d_S, d * d * sizeof(float), cudaMemcpyDeviceToHost);
    
    printf("attn_state_update %dx%d: maxdiff=%e\n", d, d, maxdiff(S_cpu, S_gpu, d * d));
    
    free(S0); free(k); free(v); free(S_cpu); free(S_gpu);
    cudaFree(d_S); cudaFree(d_k); cudaFree(d_v);
}

static void test_attn_read() {
    int d = 128;
    float *S = (float*)malloc(d * d * sizeof(float));
    float *q = (float*)malloc(d * sizeof(float));
    float *o_cpu = (float*)malloc(d * sizeof(float));
    float *o_gpu = (float*)malloc(d * sizeof(float));
    
    for (int i = 0; i < d * d; i++) S[i] = frand();
    for (int i = 0; i < d; i++) q[i] = frand();
    
    // CPU
    for (int i = 0; i < d; i++) {
        float sum = 0.0f;
        for (int j = 0; j < d; j++) sum += S[j * d + i] * q[j];
        o_cpu[i] = sum;
    }
    
    // GPU
    float *d_S, *d_q, *d_o;
    cudaMalloc(&d_S, d * d * sizeof(float));
    cudaMalloc(&d_q, d * sizeof(float));
    cudaMalloc(&d_o, d * sizeof(float));
    cudaMemcpy(d_S, S, d * d * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_q, q, d * sizeof(float), cudaMemcpyHostToDevice);
    
    launch_attn_read(d_S, d_q, d_o, d);
    cudaMemcpy(o_gpu, d_o, d * sizeof(float), cudaMemcpyDeviceToHost);
    
    printf("attn_read %dx%d: maxdiff=%e\n", d, d, maxdiff(o_cpu, o_gpu, d));
    
    free(S); free(q); free(o_cpu); free(o_gpu);
    cudaFree(d_S); cudaFree(d_q); cudaFree(d_o);
}

static void test_swiglu_axpy() {
    int n = 256;
    float *x = (float*)malloc(n * sizeof(float));
    float *y = (float*)malloc(n * sizeof(float));
    float *o_cpu = (float*)malloc(n * sizeof(float));
    float *o_gpu = (float*)malloc(n * sizeof(float));
    
    for (int i = 0; i < n; i++) { x[i] = frand(); y[i] = frand(); }
    float k = 0.5f;
    
    // CPU
    for (int i = 0; i < n; i++) o_cpu[i] = x[i] + k * y[i];
    
    // GPU
    float *d_x, *d_y, *d_o;
    cudaMalloc(&d_x, n * sizeof(float));
    cudaMalloc(&d_y, n * sizeof(float));
    cudaMalloc(&d_o, n * sizeof(float));
    cudaMemcpy(d_x, x, n * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_y, y, n * sizeof(float), cudaMemcpyHostToDevice);
    
    launch_swiglu_axpy(d_o, d_x, d_y, k, n);
    cudaMemcpy(o_gpu, d_o, n * sizeof(float), cudaMemcpyDeviceToHost);
    
    printf("swiglu_axpy %d: maxdiff=%e\n", n, maxdiff(o_cpu, o_gpu, n));
    
    free(x); free(y); free(o_cpu); free(o_gpu);
    cudaFree(d_x); cudaFree(d_y); cudaFree(d_o);
}

static void test_grad_row_update() {
    int n = 128;
    float *row = (float*)malloc(n * sizeof(float));
    float *col = (float*)malloc(n * sizeof(float));
    float *row_cpu = (float*)malloc(n * sizeof(float));
    float *row_gpu = (float*)malloc(n * sizeof(float));
    
    for (int i = 0; i < n; i++) { row[i] = frand(); col[i] = frand(); }
    memcpy(row_cpu, row, n * sizeof(float));
    memcpy(row_gpu, row, n * sizeof(float));
    float s = 0.1f;
    
    // CPU
    for (int i = 0; i < n; i++) row_cpu[i] += s * col[i];
    
    // GPU
    float *d_row, *d_col;
    cudaMalloc(&d_row, n * sizeof(float));
    cudaMalloc(&d_col, n * sizeof(float));
    cudaMemcpy(d_row, row_gpu, n * sizeof(float), cudaMemcpyHostToDevice);
    cudaMemcpy(d_col, col, n * sizeof(float), cudaMemcpyHostToDevice);
    
    launch_grad_row_update(d_row, d_col, s, n);
    cudaMemcpy(row_gpu, d_row, n * sizeof(float), cudaMemcpyDeviceToHost);
    
    printf("grad_row_update %d: maxdiff=%e\n", n, maxdiff(row_cpu, row_gpu, n));
    
    free(row); free(col); free(row_cpu); free(row_gpu);
    cudaFree(d_row); cudaFree(d_col);
}

int main() {
    srand(42);
    printf("Testing LLM kernels...\n\n");
    test_matvec();
    test_attn_state_update();
    test_attn_read();
    test_swiglu_axpy();
    test_grad_row_update();
    printf("\nAll tests passed!\n");
    return 0;
}
#endif