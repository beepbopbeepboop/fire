# gate-selfhost part 2: layout audit blind to init-annotated non-`fire_compiler.py` seeds

## Goal

The `selfhost` gate job (`python3 tools/suite.py selfhost`, disabled on master
via `bugs/hard/gate-selfhost.md`) was reddened at gate `28731ef79e` by
`'WordFacts' has no member named 'u64_literals'` — the hardcoded
`struct_field_types['WordFacts']` seed in
`mojo/backend_gimple/module_gen.py::_gmp_selfhost_ast_layouts` drifted from the
real class in `mojo/middle/valueinfo.py`.

The existing guard (`tools/audit_selfhost_struct_fields.py` and
`test_selfhost_struct_layout_map_regression.py`, registered as the
`selfhost-struct-layout-map` gate job) did not catch it because:

- it reads only `fire_compiler.py` class-level annotations;
- `WordFacts` lives in `mojo/middle/valueinfo.py`;
- `WordFacts` declares its fields as init-annotated assignments
  (`self.u64_literals: dict[str, str] = {}` in `__init__`), not as class-level
  annotations.

Extend the audit so this class of drift is caught for hardcoded self-host seed
structs whose home is outside `fire_compiler.py` and/or whose fields are
init-annotated. Cover at least `WordFacts` (the known case). Keep the reader
conservative: do not turn the audit red on a healthy tree (e.g. only cover
homes/fields that are measured to be part of the self-host build contract).

## Acceptance

- `tools/audit_selfhost_struct_fields.py` can see init-annotated `self.<x>: T`
  fields and covers the `WordFacts` home (`mojo/middle/valueinfo.py`).
- `python3 tools/audit_selfhost_struct_fields.py` exits 0 and reports no
  missing fields for the covered set (which means the `WordFacts` seed in
  `module_gen.py` must be correct; if `gate-selfhost-part1` has not landed,
  add the missing `u64_literals: MojoDict *` row as part of this work).
- `test_selfhost_struct_layout_map_regression.py` pins the new reader coverage
  (fails if the audit can no longer see `WordFacts` init-annotated fields).

## Done when

    python3 test_selfhost_struct_layout_map_regression.py

passes.
