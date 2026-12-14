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

## Status

- 2026-12-13 (lane a20n117, branch
  `work/a20n117-codegen-ss-variadic-eligibilit`): checkpointed and finished
  the dead session's uncommitted slice. Fix in `_async_awaits_ok`
  (`mojo/middle/coro.py`): the shadow/call-bound/double name sets are computed
  before the first loop, and that loop now defers an own-scope call-bound
  callee to `_dyn_value_call_ok` instead of refusing it outright; awaits
  inside nested defs keep the refusal (own-scope guard), and every other
  refusal (parameter/non-call-bound callee, star spread, double argument)
  stands. Generation pin `test_ss_call_bound_await_eligibility_generation`
  added to `test_regress_codegen_contextlib_inner_default_backend.py`
  (SS dyn-value arm + MojoVarargFn wrap, no stub; star-spread stays loud).
- Evidence (generation-level A/B vs the pre-fix tree): the variadic shape
  and the capturing-int call-bound shape refused at baseline and generate
  now; the nested-capture shape's generation is unchanged; the star-spread
  shape refuses on both. Named file full run: 8 passed / 21 failed, every
  failure a run-leg dyld crash in the libmojostdlib dylib initializer
  (colorize `Theme` `__dataclass_fields__`) that kills every fire-built
  program on this host including untouched shapes — baseline-identical
  host breakage, not this locus; the SS variadic shape itself builds
  (build_rc=0). Neighbours: loud-refusal pins pass,
  `test_coro_paramflow_cycle.py` passes, `tools/suite.py stdlib-syntax`
  exits 0 (also under `MEMLIMIT_GB=8`).
- Remaining: the run leg of the verify step (build+run == CPython) on a
  host whose libmojostdlib initializer works, then delete this doc;
  `test_gimple.py` failure-set comparison was out of this lane's scope
  (no full gate run).
