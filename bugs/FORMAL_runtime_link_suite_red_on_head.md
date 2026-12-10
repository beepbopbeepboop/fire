# FORMAL: `test_formal_runtime_link.py` is red on head for census/word-rule drift (18 checks)

Found 2026-12-10 while landing FORMAL_elf_runtime_not_built-part3 (which fixed
its own `linked_dylibs` crash — see below — and whose ELF section passes).
Re-measured the same day when parts 2+3 landed on then-current master (the
`LAND-formal-elf-runtime-not-built-part3` adaption): **212 passed, 18 failed,
230 checks** — the word-shaped total check passes now (the census rung moved
the published figures to the live 564), so 18 not the 20 below.

## What was run

    python3 tools/memslot.py --gb 8 --label part3-full-test2 -- python3 test_formal_runtime_link.py

Result on this tree (macOS arm64 host): **210 passed, 20 failed, 230 checks**,
exit 1. No failure is in the ELF section
(`test_elf_runtime_library_offered_in_the_host_container`, 12 checks, passes).
Re-measured at the parts 2+3 landing (label `landp3-full-runtime-link`):
212 passed, 18 failed, 230 checks; the ELF section's 12 checks still pass and
`test_word_shaped_call_links_and_runs` now passes outright (8 checks).

## What fails (measured, this tree)

1. **Published phase-2 census is stale** (`test_link_line_is_the_dylibs_exports`,
   both arches): live `runtime_abi()` has 561 word-shaped entry points vs
   FORMAL.md §6's published 558; 482 exported vs 427 published; 416 reachable
   with no heap handle vs 370 published. The exported-but-undeclared set has
   also grown from the pinned 8 names to 33 (`heap_malloc*`, `mojo_gc_*`,
   `mojo_file_register`, `mojo_coro_outer_sp`, …) — the runtime gained entry
   points (or the header scan gained them) without the pinned set or
   FORMAL.md being re-measured. (`formal/build.py::_runtime_library_for`'s
   docstring still cites the same stale 1146/558 figures.)
   Re-measured at the parts 2+3 landing: the word-shaped total is now 564 live
   (and published — that check passes; the docstring cites 1161/564), but the
   exported/reachable rows are 485 vs 427 published and 418 vs 370, and the
   exported-but-undeclared set is 32 names vs the pinned 8 — 6 census checks.
2. **The word rule now admits shapes this file expects refused**:
   `mojo_open` (a `void *`/`MojoFileHandle` RETURN) now reports `word: True`,
   and the sqlite box-shaped program (`mojo_sqlite3_open` + a word call) now
   builds instead of refusing — 6 checks across
   `test_box_surface_still_refused`, `test_optional_unit_box_call_is_still_refused`
   and the word-rule rows. Either the model change was deliberate (then this
   file's refusal pins and FORMAL.md must move with it, with the measured
   reason recorded) or it is a regression in the word rule (then the model
   must move back). This doc does not decide which; it records that the two
   sides now disagree.
   Re-measured at the parts 2+3 landing: 10 checks in this class (the sqlite
   box refusal and its message on both arches, the `void *`-return refusal
   pair, and the two `mojo_open` word-rule rows).
3. **otool on-disk checks fail on `@rpath` names** (2 checks:
   `test_image_carries_the_load_command`,
   `test_module_dylib_carries_the_load_command`): `otool -L` names
   `@rpath/libmojostdlib.<arch>.<digest>.dylib`, and `os.path.exists` on that
   literal spelling is False. The check needs the rpath resolved (the runpath
   the image carries, or the CAS path `runtime_library(...)[path]`), not the
   loader spelling.

## Pre-existing, measured

Reverting the part3 patch (`git diff > patch; git apply -R`) and running
`test_word_shaped_call_links_and_runs` alone on the unmodified tree fails
identically at its first check (`linked_dylibs == []`, then IndexError) — that
one crash IS fixed by the part3 commit (`compile_formal` now merges the
runtime libraries `_codegen_and_link` returned into `linked`). The 20 above
remain after it and in none of them does the ELF section participate.
(Re-measured at the parts 2+3 landing: 18 remain, none in the ELF section;
`test_word_shaped_call_links_and_runs`, which crashes on unmodified master at
`linked_dylibs == []`, passes 8/8 after.)

## Next step

Owner of the runtime-census/word-rule surface: re-measure the phase-2 triple
and the exported-but-undeclared set, decide the `void *`-return word question
(`mojo_open` row above), update FORMAL.md §6 + this file's pins in one commit,
and fix the two otool checks to resolve `@rpath`. Suite job:
`formal-runtime-link` (`tools/suite.py`), proofs bucket.
