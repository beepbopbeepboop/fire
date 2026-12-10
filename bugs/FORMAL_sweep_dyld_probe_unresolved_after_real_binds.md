# FORMAL sweep: the dyld probe cannot resolve the names the bind reader now returns

Found 2026-12-09 while fixing the `formal-dylib` bind-reader rows
(`bugs/` doc deleted in the same commit). `tools/formal_sweep.py::_binds` used to read
only the classic `LC_DYLD_INFO_ONLY` stream, which the emitter no longer writes, so every
chained-fixups image reported **no binds**. The probe built on it (`_unresolved_imports`)
therefore had nothing to check, and five of its `test_formal_sweep.py` assertions were
green for that reason alone. `_binds` now reads the chained imports table
(`formal/macho_linker.chained_imports`), so the probe runs against the real names for the
first time, and these gaps show.

## What was run

```
python3 tools/memslot.py --gb 8 --label sweep-bind -- python3 -m pytest -q test_formal_sweep.py -k "bind or import or underscore"
```

Before the `_binds` change: `4 failed, 16 passed` (the four below except
`test_a_real_imported_helper…`). After: `5 failed, 15 passed`.

Re-measured at the LAND of this fix onto master (2026-12-09, same command):
`6 failed, 15 passed, 116 deselected`. The sixth entry is the arm64 subtest of
`TestLibSystemBindSpelling::test_both_arms_resolve_every_bind_they_record`
(counted separately from its x86_64 subtest, which passes) — same cause as the
libSystem bullet below: the probe reports 142 unresolved arm64 binds starting
with `__DefaultRuneLocale is not exported by /usr/lib/libSystem.B.dylib`.

## What was seen

- `TestDyldProbe::test_a_real_imported_helper_resolves_and_the_image_runs` (**newly red**,
  was green on empty binds):
  `Missing(name='_helper_add_2dbb98', why='cannot read a Mach-O header at @rpath/helper.<hash>.arm64.dylib; nothing in it binds')`
- `TestDyldProbe::test_a_bind_name_that_itself_begins_with_an_underscore_resolves`:
  `FileNotFoundError: '@rpath/__pkg__helper.<hash>.arm64.dylib'`
- `TestDyldProbe::test_a_relative_imports_underscored_symbol_resolves_and_the_image_runs`:
  same `@rpath` shape.
- `TestLibSystemBindSpelling::test_the_probe_and_the_build_audit_agree_about_libsystem`,
  `…::test_the_two_arms_bind_different_spellings_of_the_same_functions` and
  `…::test_both_arms_resolve_every_bind_they_record` (arm64 subtest): the
  libSystem arm reports data imports as absent, e.g.
  `__DefaultRuneLocale is not exported by /usr/lib/libSystem.B.dylib` (the clang-linked
  runtime's imports include data symbols: `__DefaultRuneLocale`, `__stdoutp`,
  `__stderrp`, `___stack_chk_guard`), and the `set()` precondition in the second.

## Why these are the probe's, not the reader's

1. **`@rpath`**: `_load_dylib_names` returns install names verbatim and `_loadable_for` /
   `_exports` open them literally. Nothing expands `@rpath/<name>` through the image's
   `LC_RPATH` entries, so every rpath-linked library is "unloadable". Before the reader
   fix this path was unreachable.
2. **libSystem data symbols**: `_libsystem_provides` answers for functions; a data import
   (an address, not a code entry) is reported not-exported. Whether `dlsym` finds the
   data symbol in the shared-cache libSystem is not yet measured.

## Expected

`test_formal_sweep.py` at least as green as before this change: every name above
pass, with each `@rpath` resolved through the image's own LC_RPATH and each data import
found in libSystem. No test is skipped or loosened.

## Exact next step

1. Measure (quick, no gate): for one of the rpath images, dump `LC_RPATH` with `otool -l`
   and confirm the library sits under one of those paths. Then add the expansion in one
   place (the path the probe uses for `_loadable_for` / `_exports`), keeping `_binds`
   and `_load_dylib_names` as the raw reader.
2. For `__DefaultRuneLocale` and friends: `dlsym` on the libSystem handle
   (`_libsystem_handle`) for each data name, and decide whether `_libsystem_provides`
   should accept data symbols. Do not special-case the four names.
3. Re-run `test_formal_sweep.py -k "bind or import or underscore"` and get it back to
   zero red before deleting this doc.
