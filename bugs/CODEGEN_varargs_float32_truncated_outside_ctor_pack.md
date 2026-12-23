# CODEGEN: a float32 element in a non-ctor `*args` pack truncates to an int

Found 2026-12-22 while fixing the ctor varargs pack bug (that doc is deleted;
its fix routed the ctor packer `_lower_varargs_pack` through the shared
`_append_vararg_element` and kept the float widening local to it).

## Measured (reference GIMPLE backend, `test_gimple_runner.compile_mojo_to_gimple_exe`, CPython is the oracle)

    def f(*args):
        print(args)
    def main():
        var x = Scalar[DType.float32](1.5)
        f(x)
    main()

- CPython: `(1.5,)`, exit 0.
- Compiled: `(1,)`, exit 0.

The value is fine outside a pack: `print(x)` says `1.5` and `xs = [x]; print(xs)`
says `[1.5]`. The gap is the packer. `_emit_call`'s trailing-`'...'` arm boxes
elements through `_append_vararg_element` (mojo/backend_gimple/emit_calls.py),
which dispatches on `is_double` — exactly `double`, not `float`
(`TypeLattice.is_c_float`). A float32 element falls to the else branch and is
coerced to `int64_t`: 1.5 truncates to 1. The mid-list-`'...'` arm and the
appender's other callers (`_pack_vararg_trailing_params`,
`_pack_kwargs_slot_call`, `_pack_generator_star_args`) share the gap.

The ctor packer already carried the right rule — a float32 widens to double
exactly, the slot holds the double's bit pattern, and the consumer's
double->float coercion narrows it back (measured for `LinkedList[Float64](1.5)`
hashing as the lane 1; see the 2026-12-12 entry in
bugs/focus/CODEGEN_linked_list_reflection_and_struct_elements.md). After the
ctor fix it lives as a local pre-widening in `_lower_varargs_pack` with a
pointer to this doc.

## Next step

Give the shared appender the float arm so every packing site agrees:
`_append_vararg_element` gains a `elif is_c_float(ctype)` branch (coerce to
double, `mojo_list_append_double`), and `_vararg_elem_kind` returns `'d'` for a
c_float ctype (the slot holds the double's bit pattern, so the row must say
`d` or the repr reads the bits as an int). The local widening in
`_lower_varargs_pack` then becomes redundant — a double stays a double — and
can be dropped or kept. Regression shape: the free-function and method
spellings of the program above (a float32 variable AND a
`Scalar[DType.float32](...)` literal argument) beside the ctor spellings in
test_gir_call_arity_binding.py, plus a re-run of
test_linked_list_hash_values.py (the ctor-side bit-pattern oracle).