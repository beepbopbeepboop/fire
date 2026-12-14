# CODEGEN: stack-switch variadic nested closure build-refuses (eligibility regression)

Found by lane a20n99 (contextlib member resume, round 6, 2026-12-13) while
landing the cpp-side variadic registration fix (`a6c7df6fd`).

## Symptom

The round-5 SS variadic shape (capture-free variadic nested closure returned
as a value, awaited on the stack-switch backend; previously composed and
CPython-correct, `42`) now **build-refuses on master** on both the fixed tree
and an unedited baseline (`e3f2b1ee1`, verified baseline-identical — this is
pre-existing on master, not introduced by the cpp fix).

## Locus (traced by a20n99)

`coro._async_awaits_ok` first loop (`mojo/middle/coro.py:5111`) refuses the
call-bound callee `f` before `_dyn_value_call_ok` can admit it. The dyn-value
admission path exists; the eligibility pre-pass short-circuits it for this
shape.

## Next step

1. Reproduce minimally: capture-free variadic nested closure returned as a
   value, awaited under `MOJO_CORO=stackswitch` (shape in the round-5 pins of
   `test_regress_codegen_contextlib_inner_default_backend.py`).
2. Fix sketch (recorded by a20n99, not applied — broad blast radius, needs
   its own careful pass): let the `_async_awaits_ok` first loop defer
   call-bound callees to `_dyn_value_call_ok` instead of refusing outright,
   keeping every other refusal in the loop intact.
3. Verify: the SS variadic pins pass build+\\run vs CPython (`42`), the
   sibling part-tests stay green, `compile_stdlib.py` still 610/0, and
   `test_gimple.py` failure set unchanged vs baseline.

Related: the cpp variadic crash is fixed (`a6c7df6fd`); capturing reads from
C++ bodies remain loud refusals tracked in
`bugs/hard/COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_something_not_a_structure_or_union.md`.
