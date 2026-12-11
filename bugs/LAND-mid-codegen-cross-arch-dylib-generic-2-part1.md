# LAND part1: decide and record the fate of branch bug-mid-codegen-cross-arch-dylib-generic-2

## Goal

Settle the branch `work/bug-mid-codegen-cross-arch-dylib-generic-2` (3 commits on base `b6ca42098`, 372 behind master)
as DROP or ADAPT, and land that decision. The likely outcome is DROP: the branch's work is superseded on master by
three commits, so nothing needs porting. The commit that deletes the original doc
`bugs/hard/LAND-mid-codegen-cross-arch-dylib-generic-2.md` carries the reason.

## What the replan established (do not re-investigate)

The branch has three commits:

- `dc3343fca` build: refuse a wrong-arch module object (adds `_arch_or_die` checks in `build()`, plus case 5 of
  `test_dylib_generic_instances.py`).
- `3e2d708e4` codegen: build generic instances for the TARGET arch (adds `gimple_toolchain_for(arch)` with a
  `_gimple_targets` probe, threads `arch=` through `compile_module_to_c` -> `GimpleGen` -> `elaborate.Elaborator` ->
  `monomorphize.instantiate`, and drops `_inst_ok`/`_inst_cross`).
- `18b0224a8` bugs: verification-round doc note on `CODEGEN_cross_arch_dylib_generic_instances_unlinked`.

Master already carries the same ground:

- `aaf302e3e` monomorphize.instantiate takes `arch` (branch part1 of the CODEGEN bug).
- `25f574c6f` threads the dylib target arch into every generic instantiation (`elaborate.py` has `arch`;
  `test_elaborate_arch_plumb.py` exists on master).
- `64500831d` refuses a foreign-arch dylib no gimple driver can target: `gimple_driver_for(arch)` with
  `_driver_targets`, `ArchError`, and case 5 in `test_dylib_generic_instances.py`. This covers the same problem as the
  branch's `dc3343fca` and `gimple_toolchain_for`, by a different name.

So the only thing left that the branch has and master lacks is the removal of the `_inst_ok` / `_inst_cross` gate in
`build()` (`build_stdlib_dylib.py`, ~lines 2145-2210 on master). That removal is the subject of
`CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3`, which another worker holds. This part does NOT remove the
gate. Do not edit `build()`'s gate logic here.

## Acceptance

- Written evidence, in the commit message, of which branch pieces master already has (by commit sha) and whether
  the branch's `gimple_toolchain_for` probe or its case-7 foreign-success path adds behaviour master lacks.
- If nothing is missing: DROP. One commit that `git rm`s `bugs/hard/LAND-mid-codegen-cross-arch-dylib-generic-2.md`
  with the reason in its message, and also `git rm`s this doc. Then `python3 tools/dangling_doc_refs.py --ratchet`
  in the same commit, and fix the citation in `bugs/hard/README.md` (line 56 names the LAND doc) so it no longer
  points at the deleted file.
- If something is missing: ADAPT. Port only that piece onto master as a commit with a test, and record in the
  commit what was left out and why.
- The branch itself is not deleted or merged by this part; the controller owns branch cleanup.

## Done when

    python3 test_dylib_generic_instances.py

passes on the tree this commit lands on. It is registered in `tools/suite.py` as `dylib-generic-instances` (tier
`tiny`) and compiles two small fixture modules, so it is cheap enough for the fast tier. Run it under
`python3 tools/memslot.py --gb 8 --label dylib-generic-instances -- python3 test_dylib_generic_instances.py`.
Record the pass/fail count in the commit message. Do not run `make gate` or `compile_stdlib.py`.
