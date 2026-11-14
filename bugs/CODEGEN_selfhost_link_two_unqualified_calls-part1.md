# CODEGEN part 1: relative imports must not write the empty inline-module qualifier key

Part 1 of `bugs/hard/CODEGEN_selfhost_link_two_unqualified_calls.md`.
Class: easy (two guarded writes in `mojo/middle/funcs_shared.py`, plus one repro test).

## Goal

A relative import (`from . import x`) must never add the empty-string key to
`gen._inline_module_qualifiers`. That key is what remaps the root compile's
empty `module_name` (`''`), and it is the root cause of the
`_build_executable_d8f39a` half of the self-host link failure: the root
module's own `build_executable` was emitted as
`mojo_middle_build_executable_d8f39a` while its importers' call sites stayed
bare.

Two writers synthesize a key with
`module.lstrip('.').replace('.', '_').replace('-', '_')`, which turns the
relative module spelling `.` into `''`:

- `_local_sibling_module_exports` (`mojo/middle/funcs_shared.py:1324-1326`)
  writes `module_key -> _inline_module_qualifiers[path_key]`;
- `_resolve_import_module_qualifier` (`mojo/middle/funcs_shared.py:590-593`)
  writes `mod_key -> _inline_module_qualifiers[inline_key]`.

The `_sanitize_qualifier('')` guard added in `mojo/backend_gimple/emit_funcs.py`
only makes an empty module name immune to the remap; it does not stop either
writer from planting the key, and any future reader of the map still sees the
importing package's qualifier there (`'' -> 'pkg'` in the measured repro
below). Skip the write when the synthesized key is empty. Keep both changes in
the one shared writer pair, not in a caller.

## Acceptance

- Compiling a root module that does `import pkg`, where `pkg/__init__.py` does
  `from . import jit` and `pkg/jit.py` does a function-body
  `from app import build_executable` and calls it, must leave no `''` key in
  `gen._inline_module_qualifiers` at any point during the compile (observe the
  map after every `_local_sibling_module_exports` /
  `_resolve_import_module_qualifier` call: the map is cleaned at the end of the
  pipeline, so a post-compile inspection alone cannot see it).
- The root-defined `build_executable` has exactly one spelling in the output,
  unqualified with its hash suffix (`build_executable_<hash>`), at its
  definition, at its `/* from app */` extern, and at its call site. No
  `pkg_build_executable_<hash>` / `mojo_middle_build_executable_<hash>`
  spelling appears.
- The existing synthetic lifted-alias pin
  (`test_codegen_selfhost_link_two_unqualified_calls_part1.py`) still passes.

## Done when

File: `test_inline_module_qualifier_empty_key.py` (repo root).

Command: `python3 test_inline_module_qualifier_empty_key.py`

The test builds the fixture above with
`gimple_codegen._run_pipeline(..., do_imports=True)`, wraps the two writer
methods on `GimpleGen` to snapshot `_inline_module_qualifiers` after each call,
and fails while any snapshot contains the `''` key. It also asserts the single
unqualified spelling of `build_executable`. It fails on the current tree
(measured: the first `from . import jit` leaves `'' -> 'pkg'`, and 8 of 9
writer snapshots carry it) and must pass after the guards.

## Notes

Measured with `python3 tools/memslot.py --gb 8 --label probe-root-import -- ...`:
the fixture's emitted C currently has the right spelling, because the
`_sanitize_qualifier('')` guard protects it; removing that guard alone would
make the definition `pkg_build_executable_9f63a2` against bare call sites. The
empty key is still written, so the protection is only at the one reader, not
at the source. This part moves the invariant to the writers. The later reader
that would have seen `mojo.middle` is exactly the class of bug the parent doc
left open; do not delete the `_sanitize_qualifier('')` guard in this part, it
is defence in depth.
