# `@inline(.always)` generic functions not monomorphized — declared `extern` without definition

## Symptom

`@inline(.always)` generic functions with `comptime` parameters are emitted as `extern` declarations without function bodies, causing linker failures when other modules call them.

**Affected function**: `polynomial_evaluate[dtype, width, coefficients](x)` in `stdlib/math/polynomial.mojo`

**Linker error**:
```
undefined reference to `polynomial_evaluate_12_coefficients_7_coeffs0_5_dtype_7_Float32_5_width_1_1'
undefined reference to `polynomial_evaluate_12_coefficients_7_coeffs1_5_dtype_7_Float32_5_width_1_1'
undefined reference to `polynomial_evaluate_12_coefficients_7_coeffs2_5_dtype_7_Float32_5_width_1_1'
undefined reference to `polynomial_evaluate_12_coefficients_7_coeffs3_5_dtype_7_Float32_5_width_1_1'
```

## Root Cause

The monomorphizer (`monomorphize.py`) does not instantiate `@inline(.always)` generic functions when they are called from other modules. Instead of generating a specialized definition, the emitter produces an `extern` declaration without a body.

The function signature:
```mojo
@inline(.always)
def polynomial_evaluate[
    dtype: DType,
    width: SIMDLength,
    //,
    coefficients: Span[Scalar[dtype], _],
](x: SIMD[dtype, width]) -> SIMD[dtype, width]:
    return _horner_evaluate[coefficients](x)
```

The call sites in `stdlib/math/math.mojo` (e.g., line 447, 597, 755, etc.) all use `polynomial_evaluate[...]` with concrete `comptime` arguments, but the generated C only has:
```c
extern float polynomial_evaluate_12_coefficients_7_coeffs0_5_dtype_7_Float32_5_width_1_1 (float);
```

No function definition is emitted.

## Expected Behavior

`@inline(.always)` should guarantee monomorphization at every call site with concrete `comptime` arguments, emitting a full function definition (or inlining directly into the caller). The `extern` declaration without a body is a codegen bug.

## Scope

This affects ALL `@inline(.always)` generic functions called across module boundaries. The stdlib is the first victim because it heavily uses this pattern for math functions.

## Quick Test

```bash
python3 test_gpu_offload_validation_nvidia_part1.py
# or any test that links against libmojostdlib
```

Fails with multiple `undefined reference to polynomial_evaluate_...` errors.

## Workaround

None currently. Removing `@inline(.always)` might trigger different codegen but defeats the purpose.

## Acceptance

- `polynomial_evaluate` and all `@inline(.always)` generic functions emit full definitions when called with concrete `comptime` arguments
- `build_stdlib_dylib.py` completes without undefined references
- All stdlib modules that use `polynomial_evaluate` link and run correctly