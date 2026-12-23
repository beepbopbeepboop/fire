# CODEGEN: a method call with an unexpected keyword runs instead of raising TypeError

Found 2026-12-22 while closing the method/constructor arity TypeError bug (the
ordinary constructor and method count/required judgements are now shared by
`_cpython_call_binding_message` in `mojo/backend_gimple/emit_calls.py`; this
keyword shape is not judged on the method path).

## Measured (HEAD, reference GIMPLE backend, CPython is the oracle)

    class A:
        def m(self, a, b):
            print(a, b)
    def main():
        try:
            o = A()
            o.m(1, 2, z=3)
        except TypeError:
            print("caught")
    main()

- CPython: `caught`, exit 0 (`A.m() got an unexpected keyword argument 'z'`).
- Compiled: `1 2`, exit 0. The misspelled/unknown keyword is dropped and the
  call runs, so the program never reaches its `except TypeError` arm.

## Expected

Raise the CPython TypeError through `mojo_raise_type_error`, as the free
function and constructor paths already do.

## Next step

The count and required-parameter judgements for a method call already raise
(probe: `o.m(1, 2, 3)` and `o.m(1)` match CPython), through a binder that
does not go through `_direct_call_binding_message` (its keys are free
functions only). Locate the method-call lowering that performs that check,
and add the unexpected-keyword judgement there, or route the method call
through `_cpython_call_binding_message` with `disp='A.m'`, `self_slots=1`,
`names`/`kwonly` from `_method_param_names['A_m']` / `_func_kwonly['A_m']`,
`has_kwargs` from `_func_kwargs_slot`. Regression shape: add it to
`test_gir_call_arity_binding.py`.
