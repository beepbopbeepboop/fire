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

## Status

- 2026-12-11 (`work/bug-land-mid-codegen-cross-arch-dylib-ge-4`, base
  `06265300e` "integrate bug-land-mid-codegen-cross-arch-dylib-ge-2"):
  **prerequisite Part 2 has not landed, so the LAND doc is NOT deleted this
  round** — per this doc's own rule above ("If either has not landed, do not
  delete the LAND doc — record what is missing in this doc's Status instead
  and stop"). Everything else in the DROP case was re-verified today; the
  deletion round after Part 2 integrates needs no re-investigation.

  Prerequisites, measured with `git merge-base --is-ancestor <sha> HEAD`:
  - Part 1 LANDED: `4438387c7` (candidate search in `gimple_driver_for`'s
    default path) and `a3ec8971d` (part1 doc deleted) are both ancestors of
    HEAD; the search is present at `build_stdlib_dylib.py:327` ff. (when
    `gcc=None`, `find_gcc()` then `gcc`/`cc`/`clang` on PATH are measured;
    an explicit `gcc=` stays exclusive).
  - Part 2 NOT LANDED: `552791bf0` ("codegen: verify instance objects' arch,
    thread arch into compile_fn") exists only on
    `work/bug-land-mid-codegen-cross-arch-dylib-ge-3` (its claim is held by
    that worker; not cherry-picked here) and is not an ancestor of HEAD.
    On this tree the Part 2 doc still exists, `monomorphize.py:1222`
    `compile_fn(fn_src, gcc=None, prelude_text='')` has no `arch` parameter,
    `grep` finds no `arches_of`/`_arch_or_die`/`gimple_driver_for` in
    `monomorphize.py`, and `elaborate.py:4322` passes only
    `gcc=`/`prelude_text=`. That branch's commit deletes the Part 2 doc and
    rewrites `test_monomorph_arch_key.py` (21 passed there per its message;
    the old "foreign object compile carries `-arch`" pin is replaced by the
    refuse-or-foreign-object contract).

  Every other DROP clause re-verified on HEAD (line numbers shifted since
  the replan; substance unchanged):
  - `dc3343fca` → on master as `64500831d` (ancestor: yes);
    `_arch_or_die` is defined at `build_stdlib_dylib.py:182` with call sites
    at e.g. `:1677,1815,2395,2442`.
  - `3e2d708e4` arch threading → `aaf302e3e` + `25f574c6f` (ancestors: yes);
    pins `test_monomorph_arch_key.py` and `test_elaborate_arch_plumb.py`
    exist (the former's foreign pin is the one Part 2 replaces — do not rely
    on its old wording after Part 2 lands).
  - `-fgimple` probe → `f712fa79d` (ancestor: yes), case 8 of
    `test_dylib_generic_instances.py:243` ff.
  - `stdlib_codegen_key` deliberately-not-ported clause still holds:
    `stdlib_codegen_key` (`build_stdlib_dylib.py:928-939`) builds
    `cas.stdlib_compile_key(..., extra='' if linkable else '|nolink')` — no
    arch. `compile_module_to_c_cached` (`:941`) now accepts `arch=None` but
    its key at `:988` still ignores it (arch is forwarded only to
    `compile_module_to_c` at `:1007-1008`), and no caller passes `arch=`
    (the stdlib sweep at `compile_stdlib.py:838-839` passes `linkable=False`
    only; every other caller passes neither). The `.ci` text is
    arch-independent by `compile_module_to_c`'s own docstring (`:619-624`:
    "`arch` is compile-side only — it never changes the C"), and
    `_compile_module_job` (`:1683`, docstring ~`:1719-1723`) states
    `objflags` already carries `-arch` and is part of the module CAS key
    (`cas.module_key`), so the instance-object sidecar is keyed per arch.
    If a future caller starts passing `arch=` to the cached entry point,
    re-open this clause before signing DROP.
  - `18b0224a8` is doc-only and superseded; the branch tip is preserved at
    both `work/bug-mid-codegen-cross-arch-dylib-generic-2` and
    `refs/archive/work/bug-mid-codegen-cross-arch-dylib-generic-2`
    (`18b0224a8`). The `_inst_ok`/`_inst_cross` gate removal remains tracked
    separately by
    `bugs/CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1.md`
    (exists; not touched here).

  Named quick test run today:
  `python3 tools/memslot.py --gb 8 --label land-closeout -- python3 test_dylib_generic_instances.py`
  → **20 passed, 0 failed** (18 pre-Part-1 + Part 1's two new cases), peak
  0.4 GB. Passing is necessary but not sufficient — the Part 2 prerequisite
  above is what blocks deletion.

  Exact next round, once Part 2's `552791bf0` (or its integrator sha) is an
  ancestor of HEAD:
  1. Re-run the ancestor check and confirm `compile_fn` carries `arch=` and
     `monomorphize` verifies objects (Part 2's own quick test,
     `test_monomorph_arch_key.py`, should be green on that tree).
  2. Re-run the named test above and record the actual count.
  3. `git rm bugs/hard/LAND-mid-codegen-cross-arch-dylib-generic-2.md
     bugs/LAND-mid-codegen-cross-arch-dylib-generic-2-part3.md` (the Part 2
     doc should already be gone via Part 2's commit — verify, don't
     double-delete), and remove the row at `bugs/hard/README.md:55`.
  4. `python3 tools/dangling_doc_refs.py --ratchet`; fix anything it names.
  5. Commit with the DROP decision and the piece-by-piece evidence table
     above (master shas `64500831d`, `aaf302e3e`, `25f574c6f`, `f712fa79d`,
     `4438387c7`, plus Part 2's landed sha). No code files change.
