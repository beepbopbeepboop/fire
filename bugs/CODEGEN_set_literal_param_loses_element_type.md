# CODEGEN: a set of str passed as a parameter loses its element kind

Found 2026-12-11 while running the full `test_gimple_runner.py` for
`CODEGEN_struct_union_str_ignores_user_dunder`. Both cases fail identically on
clean `master` (checked on a detached worktree), so this predates that change.

Failing cases (inline in `main()` of `test_gimple_runner.py`):

- `gimple_set_literal_param_keeps_its_element_type` (~line 14736)
  Expected `['q', 'r']` for the set's elements; compiled prints `['', '']`.
- `gimple_set_param_container_kind_from_its_call_sites` (~line 14794)
  Expected `['aa', 'bb', 'cc']` / `['q', 'r']`; compiled prints
  `['\x02', ...` (a bad element read, exit 138).

Both are a set whose element type is only known from a literal or call site,
then read as a parameter. The element kind is lost across the call.

Next step: reduce the first case to a standalone program, compare the generated
C for the parameter's element-kind recording against the call site's literal
(the set-literal arm in `emit_*` that records `_elem_types`), and fix the
parameter path so it inherits the call site's element kind.

Done when: both cases pass in `test_gimple_runner.py` and the delete of this doc
happens in the same commit.
