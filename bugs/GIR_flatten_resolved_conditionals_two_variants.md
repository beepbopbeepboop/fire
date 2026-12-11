# GIR: `gen_module_impl` defines `_flatten_resolved_conditionals` twice, with two different evaluators

Found 2026-12-11 while lifting closures out of `gen_module_impl` for the pass ratchet
(`test_gimple_module_passes.py`). Not fixed in that change: it is a behaviour question, not a move.

## What is there (`mojo/backend_gimple/module_gen.py`)

Two nested `def _flatten_resolved_conditionals(_root_list: list) -> list:` inside `gen_module_impl`
(at 36f61e6b2 they were at lines 20357 and 25284; now about 21131 and 25817). They are the same
walk except for the condition evaluator:

- first (the one that runs first): `self._eval_const_bool(...)`, tested with `is True` / `is False` /
  `is None`. An unknown condition is `None`, so it falls to "keep the statement".
- second: `self._eval_const_bool_state(...)`, tested with `== 1` / `== 0` / `< 0` (the int spelling).

The name is rebound by the second `def`, so every call after line ~25284 gets the second variant.
The first variant's only callers are the two parent lines right after it (`_own_struct_stmts = ...`
and the `imported_stmts` line), which run before the rebinding, so both variants are live at once.

The evaluators also exist as module-level duplicates in `gimple_codegen.py` (lines ~6814-6816) and
`mojo/backend_gimple/emit_infra.py` (~14236-14244).

## Why it matters

`mojo/backend_gimple/emit_infra.py`'s `_eval_const_bool_state` docstring says the `bool | None` spelling
of `_eval_const_bool` "collapses None into False once compiled (see comptime.CONST_UNKNOWN)". So on the
self-hosted path the first variant can read an UNKNOWN condition as False and take the `else` body
(a wrong fold), while the interpreted path keeps the statement. The python-run output cannot show this
(both paths agree there), which is why it was not caught by `c_oracle`.

## Expected

One evaluator, one `_flatten_resolved_conditionals`: the int-state form (`_eval_const_bool_state`), with
the first nested `def` deleted and its two call sites pointing at the surviving one. Then the module-level
`_eval_const_bool` in `gimple_codegen.py` / `emit_infra.py` should be checked for remaining callers.

## Next step

1. Confirm the mapping: `_eval_const_bool_state` returns 1 for True, 0 for False, a negative value for
   UNKNOWN, and `_eval_const_bool` returns True/False/None for the same node. Read `comptime_eval.py`
   (`eval_const_bool` and `eval_const_bool_state`).
2. Delete the first nested `_flatten_resolved_conditionals`, and point `_own_struct_stmts` and the
   `imported_stmts` line at the surviving one. Byte-identity check: `python3 tools/c_oracle.py check`.
3. Self-host check (integrator gate): `_eval_const_bool` on the compiled path is the case to confirm, with a
   `bootstrap` run. Quick test: add a `test_gimple_module_passes.py` pin that `_flatten_resolved_conditionals`
   is defined once in `gen_module_impl`.
