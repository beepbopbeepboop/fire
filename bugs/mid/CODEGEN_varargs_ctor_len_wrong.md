# CODEGEN: a `*args` constructor receives only the first positional argument

Found 2026-12-22 while closing the constructor-arity TypeError bug (fixed in
a20d8c630; that doc was deleted with the fix).

## Measured (HEAD, reference GIMPLE backend, CPython is the oracle)

    class V:
        def __init__(self, *args):
            print(len(args))
    def main():
        V(1, 2, 3)
    main()

- CPython: `3`, exit 0.
- Compiled: `1`, exit 0.

The surplus positionals are dropped from the `*args` pack, so `len(args)` is
the count of the first argument only. The constructor arity judgement added
in `_ctor_binding_message` deliberately does not judge a `*args` callee, so
this is not caused by it.

## Next step

Find the constructor path that packs trailing positionals into a `*args`
pack for `__init__` (the `_pack_vararg_trailing_params` family, reached from
the `_struct_has_init` / `__init__`-call path in `_lower_struct_constructor`),
and confirm the pack receives every trailing argument. Regression shape: add
to `test_gir_call_arity_binding.py` with `V(1, 2, 3)` and a too-few/`V()` case.
