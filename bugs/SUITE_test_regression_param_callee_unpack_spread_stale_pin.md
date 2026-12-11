# SUITE: test_regression_param_callee_unpack_spread.py pins a branch removed on purpose (red at HEAD, unregistered)

## Measured (2026-12-10, on master 98ac35f5d and again on the capt-2 landing tree)

    python3 tools/memslot.py --gb 8 --label x -- python3 test_regression_param_callee_unpack_spread.py

fails:

    AssertionError: _cpp_try_unpack_call refused a parameter-callee spread

(line 36; `_cpp_try_unpack_call(gen, e)` returns `None` for the test's
parameter-callee shape). Reproduced identically on a pristine `master`
archive extract, so this is not a regression from the capt-2 landing
(93f4a7527), whose diff does not touch `_cpp_try_unpack_call`.

## Why it is stale, not a code bug

`307bacb04` ("CODEGEN: ADAPT await-through-callable-word ... onto master",
2026-12-08) deliberately removed the parameter-callee branch of
`_cpp_try_unpack_call` in `mojo/backend_gimple/cpp_core.py`: it read
`_cpp_param_ctype` (never assigned) and `func_param_types[fname]` (a list,
so the str arm never fired), and a call through a callable-valued
*parameter* is owned by `_cpp_dyn_call_expr` instead. The code comment at
that site (cpp_core.py, `_cpp_try_unpack_call`) says so. The pin
(added 2026-10-28 in `0caded0e2`) predates that removal and was not
updated by it.

Nothing runs it: the file name appears nowhere in `tools/suite.py` or the
`Makefile`, so this red has been unobserved since `307bacb04` — the same
coverage hole class as the unregistered `test_gimple_cpp_core_arms.py` (fixed 2026-12-11:
registered as `gimple-cpp-core-arms` in the `check` bucket, after its stub went red on 2026-12-09).

## Expected

Either the pin asserts the current mechanism (a pure `*`/`**` spread
through a callable-valued parameter lowers through `_cpp_dyn_call_expr`'s
packing — `test_await_callable_param.py`'s star-args case already covers
the awaited form), or it is deleted as pinning removed dead code. What it
must not do is stay red and unregistered asserting the old branch.

## Next step

Rewrite the pin against `_cpp_dyn_call_expr` (declare `f` a word
parameter in the fake gen's declared/param sets, as the real async unit
records it) and assert the spread packs rather than returning `None` from
`_cpp_try_unpack_call`; or delete the file with that reasoning in the
commit message. Then register whichever test remains in `tools/suite.py`
so it cannot go red unobserved again.
