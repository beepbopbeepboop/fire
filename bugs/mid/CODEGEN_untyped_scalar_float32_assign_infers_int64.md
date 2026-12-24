# CODEGEN: untyped `x = Scalar[DType.float32](...)` is inferred as int64_t

Found 2026-12-23 while fixing the float32 `*args` packer bug
(a float32 `*args` element truncated to an int outside the ctor pack; fixed
in the shared appender, which now has a float32 arm). That fix is correct for every spelling that
types the variable; this doc is the one spelling it cannot reach.

## Measured

    def f(*args):
        print(args)
    def main():
        x = Scalar[DType.float32](1.5)
        f(x)
    main()

- CPython oracle (`Scalar` shimmed to `float`): `(1.5,)`, exit 0.
- Compiled, with the packer fix: `(1,)`, exit 0.
- Instrumenting `_append_vararg_element` shows the element arrives as
  `ctype='int64_t' cvalue='x'`, so the truncation happens before the packer.

Same program with `var x = Scalar[DType.float32](1.5)` gives `(1.5,)` (the
packer sees `ctype='float'`). `x: Scalar[DType.float32] = ...` also gives
`float`. A bare `x = Scalar[DType.float64](1.5)` gives `double` and is correct.

Also `x = Scalar[DType.float32](1.5); print(x)` prints `1` (compiled) where
CPython prints `1.5`, so this is not only a packing problem: the local's C type
is wrong from the assignment on, and `print(x + 1.0)` gives `2.0` where CPython
gives `2.5`.

## Next step

The bare-assignment type inference for a `Scalar[DType.<fp32>](...)` call
result: find where an untyped `NAME = <call>` picks its local C type (the
call-result ctype for a subscripted-constructor callee appears to fall back
to `int64_t` (not yet traced), while the `var` path and the annotated path get `float`). Make the
bare form take the same result type as `var`. Regression: the program above,
plus `print(x)` and `print(x + 1.0)`, beside the float32 cases in
test_gir_call_arity_binding.py (`free_varargs_float32_var` currently uses
`var` so it covers the packer only).
