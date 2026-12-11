# CODEGEN: `print()` of a `__bf16` scalar shows its bit pattern

## Repro

    def main():
        var y = SIMD[DType.bfloat16, 2](1.5)
        print(y[0])
        print(Float32(y[0]))

`python3 fire.py build -o out repro.mojo && ./out` (cold scratch `GMOJO_HOME`):

- `print(y[0])` prints `16320` (the bf16 bit pattern of 1.5, 0x3FC0).
- `print(Float32(y[0]))` prints `1.5` (correct).

The same program with `SIMD[DType.float16, 2]` prints `1.5` for `print(h[0])`, so
the gap is specific to `__bf16`.

## Expected

`print(y[0])` prints `1.5`, as it does for a float16 lane and for a float32 lane.

## Where it is

`__bf16` is the scalar C type of `DType.bfloat16` (`types._DTYPE_CTYPE`), and it is
in `types._SCALAR_FLOAT_TYPES`. The `print()` dispatch (`emit_infra._gen_print`,
starting near line 13348) decides float formatting from the static type. `__bf16`
does not reach the float branch there, so the value is printed as the integer word
holding its bits. `types._FLOAT_TYPES` (`{'double', 'float', '__fp16'}`, types.py
~1392) omits `__bf16` too; check whether that table is the one `_gen_print` reads
before changing anything.

## Next step

1. Read `_gen_print`'s per-argument float decision and find the table or predicate
   it uses (the `__fp16` case is the working model).
2. Add `__bf16` with the same treatment (format via a widening to `double`, as the
   float16 path does). Regression: a `fire.py build` of the repro under a scratch
   `GMOJO_HOME` must print `1.5` on the first line. Pin it next to
   `test_simd_narrow_float_floor_build.py`.

Found while fixing `CODEGEN_casesgen_sibling_build_error_line_flaky.md` (round 4):
scalar-erasing `SIMD[DType.bfloat16, N]` made this path reachable.
