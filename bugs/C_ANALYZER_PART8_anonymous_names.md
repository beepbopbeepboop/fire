# PART 8 — `anonymous_names` undefined in cpp units (Issue 3) — verify & close

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`
(**Issue 3**).
**Scope:** small; verify + close, or small fix.

## Objective

`anonymous_names` (from `c_parser/parser/__init__.py`; unique names used
in cpp units) is reported. Goal: confirm it's a **non-issue** on current
builds, or fix the undefined `_anonymous_names` reference. **Issue 3 is
recorded stale/not applicable; NOT re-opened.**

## Verified facts

- `anonymous_names` defined in `c_parser/parser/__init__.py`. 
- Original doc: no undefined `anonymous_names` symbol in current clean
  builds; "resolved or not applicable." 
- On my latest clean fresh-cache builds (Parts `fc35a24` etc.), **no
  `_anonymous_names` / `anonymous_names_*` undefined symbol** appears; the
  only previously-listed remaining link symbols were
  `_c_common_tables_parse_table_57bf70` + `_match_filter_forward_2dbb98`
  (now cleared). 
- `unknown type name 'MojoGenerator'` family and `did you mean 'Generator'`
  are **separate** pre-existing issues, not `anonymous_names`.
- `anonymous_names` usage in cpp units: it's referenced by generated
  `__GIMPLE`/coroutine units; no measured undefined reference on current
  HEAD.

## Implementation plan

1. `grep` `_anonymous_names\|anonymous_names` generated C + `nm` built
   objects on a clean c-analyzer build. 
2. If no undefined symbol → **close**: add a line to
   `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`
   marking Issue 3 verified-stale; nothing to implement. 
3. If `_anonymous_names` undefined appears → check `_func_csym`/
   qualifier for `anonymous_names`, `_home_private_struct_pts`, and
   `_unsupported_generator_names`; reuse Part 1/7 machinery; minimal fix.

## Files / functions

- `c_parser/parser/__init__.py::anonymous_names`.
- `_func_csym`, `_func_qualifier`, `_home_private_struct_pts`.
- `mojo/backend_gimple/module_gen.py` cpp-unit emission.

## Tests

clean build + `nm` no `anonymous_names` undefined; `test_gimple_
generator_runner`; shared gate. 

## Honest unknowns

Already stale on evidence; verify-and-close. No fix needed claimed.
