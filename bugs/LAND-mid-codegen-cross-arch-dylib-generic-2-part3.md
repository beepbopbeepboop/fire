# LAND part3: record the branch decision and delete the LAND doc (cross-arch dylib LAND branch, part3)

## Goal

Close `bugs/hard/LAND-mid-codegen-cross-arch-dylib-generic-2.md` by its own
definition of done: a commit that records the decision (LAND / ADAPT / DROP)
for branch `work/bug-mid-codegen-cross-arch-dylib-generic-2`, with the doc
deleted in that commit. This part makes no code change.

Prerequisites: LAND part1 and part2 of this split have landed. Verify both on
master before deleting anything (the candidate search in `gimple_driver_for`'s
default path; measured + verified foreign objects and `compile_fn(arch=)` in
`monomorphize`). If either has not landed, do not delete the LAND doc — record
what is missing in this doc's Status instead and stop.

## What the replan established (do not re-investigate; re-verify the shas)

The branch is 3 commits on base `b6ca42098`: `dc3343fca` (refuse a wrong-arch
module object), `3e2d708e4` (build generic instances for the target arch),
`18b0224a8` (doc-only verification note). Its fate, piece by piece:

- `dc3343fca` — on master as `64500831d`; `_arch_or_die` and its call sites are
  in `build_stdlib_dylib.py` today. Nothing to port.
- `3e2d708e4`, arch threading (`compile_module_to_c(arch=)` → `GimpleGen` →
  `Elaborator` → `monomorphize.instantiate`) — on master as `aaf302e3e` and
  `25f574c6f`; pinned by `test_monomorph_arch_key.py` and
  `test_elaborate_arch_plumb.py`.
- `3e2d708e4`, the `-fgimple` driver probe — ported by `f712fa79d` (case 8 of
  `test_dylib_generic_instances.py`).
- `3e2d708e4`, the driver candidate search — LAND part1 of this split.
- `3e2d708e4`, measured driver + read-back verification for instance objects
  and `compile_fn` arch threading — LAND part2 of this split.
- `3e2d708e4`, dropping `build()`'s `_inst_ok`/`_inst_cross` gate — NOT part of
  this split and not done here. It is tracked by
  `bugs/CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1.md`;
  do not remove the gate in this part.
- `3e2d708e4`, folding `arch` into `stdlib_codegen_key` — deliberately NOT
  ported, and this part records why: on master the `.ci` text that key caches
  is arch-independent, `compile_module_to_c_cached`'s key
  (`build_stdlib_dylib.py:887-897,947`) carries no arch and no caller passes
  one (the stdlib sweep passes `linkable` only), and the arch-specific
  instance-object sidecar is keyed by `_compile_module_job`'s module key,
  which already includes the `-arch` objflags (see its docstring,
  `build_stdlib_dylib.py:1683-1687`). Re-verify each clause before signing
  the DROP; if any no longer holds, stop, write the finding into this doc's
  Status, and do not delete the LAND doc on a stale premise.
- `18b0224a8` — doc-only; superseded by the current Status of
  `bugs/hard/CODEGEN_cross_arch_dylib_generic_instances_unlinked.md` and its
  part3 docs. Nothing to port.

Decision this part records: **DROP** the branch as-is; the still-wanted pieces
landed as ADAPT (`f712fa79d`, LAND part1, LAND part2) or stay tracked
(`CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1`). The
branch ref itself is the controller's to clean up (its tip is also under
`refs/archive/...`); this part does not merge, delete or rewrite the branch.

## Acceptance

- One commit that `git rm`s `bugs/hard/LAND-mid-codegen-cross-arch-dylib-generic-2.md`
  and this part doc, whose message carries the DROP decision and the
  piece-by-piece evidence table above (with each master sha re-verified as an
  ancestor of the tree the commit lands on).
- No citation is left dangling by the deletion: remove or rewrite the
  `LAND-mid-codegen-cross-arch-dylib-generic-2.md` row in
  `bugs/hard/README.md`, then run
  `python3 tools/dangling_doc_refs.py --ratchet` in the same commit and fix
  anything it names that this deletion caused.
- No code files change in this part.

## Done when

    python3 tools/memslot.py --gb 8 --label land-closeout -- python3 test_dylib_generic_instances.py

passes with 0 failed on the tree the commit lands on (18 passed, 0 failed on
2026-12-11 before LAND part1's new case; record the actual count in the
commit message). Do not run `make gate` or `compile_stdlib.py`.
