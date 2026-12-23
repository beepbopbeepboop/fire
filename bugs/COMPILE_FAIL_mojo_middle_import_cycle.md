# COMPILE_FAIL: importing `mojo.middle.infra_infer` (or `funcs_shared`) first raises ImportError

Found 2026-12-23 while landing the zero-arg-`.get()` fix
(branch `work/bug-mid-codegen-get-without-arguments-ty`): its regression test
`test_dict_get_no_args.py` imports `_infer_param_types` from
`mojo.middle.infra_infer`, and on current master that import raises before any
assertion can run. The test works around it (imports
`mojo.middle.cross_module` first, the pattern `test_ownership_destruct.py`
uses with `gimple_codegen`); the cycle itself is this bug.

## Measured

```
$ python3 -c "import mojo.middle.infra_infer"
ImportError: cannot import name 'expand_static_star_call_args' from
partially initialized module 'mojo.middle.calls_shared' (most likely due to
a circular import) (.../mojo/middle/calls_shared.py)
```

Same for `from mojo.middle import funcs_shared` first (fails one edge earlier:
`cannot import name 'register_module_member_value' from partially initialized
module 'mojo.middle.funcs_shared'`), and for the two test files whose documented
run is `python3 <file>`:

- `test_erased_param_annotation_gates.py` — imports `funcs_shared` first; its
  docstring's own run line fails. Referenced by `bugs/hard/gate-ab-native.md`
  ("PASS" entries there predate the regression).
- `test_foreign_callable_table_step2_regression.py` — imports
  `fire_compiler` then `infra_infer`; same ImportError.

Expected: both imports succeed, as they did before the regression.

## Cause

The cycle, with the three module-level edges:

1. `mojo/middle/calls_shared.py:38` — `from mojo.middle.funcs_shared import register_module_member_value`
2. `mojo/middle/funcs_shared.py:22` — `import mojo.middle.cross_module as _cross_module`
3. `mojo/middle/cross_module.py:48` — `from mojo.middle.calls_shared import expand_static_star_call_args`  ← added by eb0772bb1 (2026-12-22, "static *spread: call-site evidence readers..."), the commit that closed the cycle.

Entering through `infra_infer` (or `calls_shared`): edge 3 re-enters
`calls_shared` while it is still at line 38, and `expand_static_star_call_args`
(calls_shared.py:55) is not defined yet — the from-import fails. Entering
through `funcs_shared`: edge 3 re-enters `funcs_shared` at line 22, and
`register_module_member_value` is defined further down — same failure, one
edge earlier. Entering through `cross_module` or `gimple_codegen` works: the
`import a.b as c` forms survive a partial module (CPython ≥3.7 sys.modules
fallback) and nothing dereferences the partial module at import time.

The gate does not see this: every registered entry point that loads the
compiler happens to import a cycle-breaking module first (`test_gimple.py`
loads `gimple_codegen` at line 10, before `infra_infer` at line 15), and the
two files that do import `infra_infer`/`funcs_shared` first are unregistered
(`test_erased_param_annotation_gates.py` is in test_suite.py's UNREGISTERED
table; `test_foreign_callable_table_step2_regression.py` matches the estate
check's `*regress*` family rule).

## Next step

Make edge 3 lazy: `expand_static_star_call_args` has exactly one use in
cross_module.py, inside a function (line 333, `for i, a in
enumerate(expand_static_star_call_args(call.args or []))`), so move
`from mojo.middle.calls_shared import expand_static_star_call_args` from line
48 into that function. (Alternative: break edge 1 or 2 instead — but edge 3 is
the newest and the one with a function-local use site.) These modules are in
the self-host compile closure, so verify beyond the imports:

1. `python3 -c "import mojo.middle.infra_infer"` and
   `python3 -c "from mojo.middle import funcs_shared"` succeed as first imports.
2. `python3 test_erased_param_annotation_gates.py` and
   `python3 test_foreign_callable_table_step2_regression.py` pass (both under
   `python3 tools/memslot.py --gb 8 --label x --`).
3. `python3 test_dict_get_no_args.py` still passes with its workaround import
   in place (it must not depend on the cycle remaining).
4. stdlib-syntax compile (the touched files are closure members; the
   `compiler_fingerprint`/closure hash moves, which is expected for an import
   change).
