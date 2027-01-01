# gate-selfhost part 1: WordFacts hardcoded layout missing `u64_literals`

## Goal

The `selfhost` gate job (`python3 tools/suite.py selfhost`, disabled on master
via `bugs/hard/gate-selfhost.md`) was reddened at gate `28731ef79e` by a gcc
error in the whole-closure self-host compile:

    error: 'WordFacts' has no member named 'u64_literals'

`mojo/middle/valueinfo.py::WordFacts.__init__` declares two instance fields:

- `self._values: dict[str, ValueInfo] = {}`
- `self.u64_literals: dict[str, str] = {}`

but the hardcoded self-host struct seed in
`mojo/backend_gimple/module_gen.py::_gmp_selfhost_ast_layouts` only registers
`_values`:

```py
self.struct_field_types['WordFacts'] = {
    '_values': 'MojoDict *',
}
```

The emitted C struct therefore has no `u64_literals` member, so every compiled
reader/writer of `gen._words.u64_literals[...]` fails to compile. This is the
same class as the Parser seed drift that the `selfhost-struct-layout-map` guard
was added to catch (missing Parser/AST fields), except `WordFacts` lives outside
`fire_compiler.py` and declares its fields as init-annotated assignments rather
than class-level annotations.

Fix the seed so it matches the real class.

## Acceptance

- `mojo/backend_gimple/module_gen.py`'s `WordFacts` hardcoded row contains
  `u64_literals` with C type `MojoDict *` (and keeps `_values`).
- A cheap source-level pin test exists that compares the hardcoded `WordFacts`
  row against the real `WordFacts` class's init-annotated fields and fails when
  a field is missing.

## Done when

    python3 test_codegen_selfhost_wordfacts_layout.py

passes. The worker creates this test as part of the fix. It must be a pure
source/AST check (no compiler build, no self-host compile) so it runs in the
fast tier.
