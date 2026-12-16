# SUITE: the dangling-doc ratchet is blind to `.mojo` citations — two have dangled in `formal/examples/` since 2026-11-03

**Area:** tools/dangling_doc_refs.py
**Filed:** 2026-12-15, by the worker fixing the `formal-link-accounting` gate
job. That job went red (first seen in the full gate at `3ab1f88319`) because
`formal/hostmods/ctypes.mojo` cited a bug doc that had been deleted as fixed;
the retargeting pass that should have caught the deletion cannot see `.mojo`
files. Its gate doc was deleted with the fix at `069d915b5`.

## What was run

1. `python3 test_formal_link_accounting.py` under `tools/memslot.py --gb 8`:
   395 passed, 1 failed before the fix — `test_hostmod_cross_references`
   flagged `formal/hostmods/ctypes.mojo:52` pointing at the Lib/contextlib
   compile-fail doc under `bugs/focus/`, deleted as fixed by `92ec79836`
   ("a20n490 CLOSE ... citations retargeted"). That commit retargeted its
   `.md`/`.py` citations (imports.py, docs/contextlib-plan.md,
   mojo/backend_gimple/emit_resolve.py, bugs/hard/README.md, two test files);
   the `.mojo` one was invisible to it because the dangling walk covers
   `SUFFIXES = ('.md', '.py')` (tools/dangling_doc_refs.py:98, and the
   docstring's "The walk is over `.md` and `.py`"). The fix (`069d915b5`)
   retargeted the citation in prose; the job is 396/396 after it.
2. A scan of EVERY tracked `.mojo` file (251) with
   `test_formal_link_accounting.py`'s `_CROSS_REF_RE` and its resolution
   rules (repo root, then the citing file's own directory): 618
   cross-references, **9 dangling**.
3. A separate sweep for bare-stem doc citations in `.mojo` files whose
   basename exists nowhere in the tree: **0**.
4. Per-citation git archaeology (exact-path `git log --all`, `-S`).

## What was seen

The 9 dangling cross-references fall into three classes. Class 1 is the
ratchet's own class:

**1. `bugs/`-prefixed citations — 2, both in `formal/examples/`, both alive
with no job red:**

- `formal/examples/twoparams.mojo:10`, the AST-bridge two-or-more-arguments
  doc. **Born dangling:** `a812d15f7` (2026-11-03) wrote the citation at the
  doc's PRE-move path — the exact path never existed, because `21d3363c5`
  (2026-10-31, "move every FORMAL_ doc to bugs/formal/") had moved the doc;
  the doc lived at the post-move path until `faeee1008` (same day, "Fix
  FORMAL AST bridge: add arity-2 callee branches") deleted it as fixed. The
  citation was never retargeted, because nothing scans `.mojo`.
- `formal/examples/bittest.mojo:23`, the three-branch-certificate doc.
  **Re-dangling:** the citation was written at the pre-move path on
  2026-10-03 (`c18fe3a2a`); the move (`21d3363c5`) rewrote the line to the
  post-move path — the move DID rewrite `.mojo` citations (it touched 37
  `.mojo` files), so `.mojo` citers are rewritable at scale; the doc was
  deleted (the `169cdc825` lineage, 2026-11-03); then `21ebe3bde`
  (2026-11-04) restored the PRE-move path and appended "(bug fixed, doc
  deleted)" — the annotator knew the doc was gone, but the path stayed, and
  nothing scans `.mojo`.

**2. Line-wrap artifacts — 2:** `formal/examples/main_calls_helper.mojo:20`
(bare fragment `image.md`) and `formal/examples/neg.mojo:10` (bare fragment
`register_arm.md`). The real citations — the universal-theorem-cannot-follow-
a-call doc and the neg-is-shadowed-by-sub-register doc — are each split over
two lines with the first line ending mid-stem (`..._same_` / `..._sub_`), so
the prefixed regex never sees a whole path (the first line carries no `.md`)
and the bare-stem regex matches the orphaned tail. Neither underlying doc
exists in the tree today. This class matters for any widened walk: a wrapped
citation of a doc that DOES exist would still be flagged, because the bare
check asks for a basename match (`image.md` is not `..._same_image.md`). A
widened walk must join continuation lines before matching, or skip bare
fragments whose previous line ends mid-path.

**3. Stale `formal/model.py` paths — 4** (the test's cross-ref class, not
the ratchet's doc class): `formal/examples/twoparams.mojo:18`,
`formal/memcheck/local_uninitialised.mojo:7`,
`formal/memcheck/stack_deep_recursion.mojo:2` and `:9`. `formal/model` is a
package directory; the cited functions (`_cfg_block_defs`,
`_definitely_stored`) live in `formal/model/cfg.py` now.

**The coverage map, what sees `.mojo` citations today:**

- `tools/dangling_doc_refs.py` census/ratchet: `.md` and `.py` only.
- `test_dangling_doc_refs.StaleParkedPathCitations`: scans `.mojo`/`.lean`
  citers, but only for citations of PARKED docs (via
  `candidates(suffixes=...)`).
- `test_formal_link_accounting.test_hostmod_cross_references`: scans `.mojo`
  files, but only under `formal/hostmods/`.
- Nothing scans `formal/examples/` or any other `.mojo` directory for
  dangling doc citations.

## What was expected

CLAUDE.md holds the ratchet so that "the corpus of dangling citations can
only shrink from here". That is true inside the walk's scope and false
outside it: a doc deletion or move can leave `.mojo` citations dangling
silently, and the only guard that notices is the one confined to
`formal/hostmods/`. The two class-1 citations have dangled for over a month
with no job red — the exact failure mode the ratchet exists to prevent, in
the one file class it does not scan. The scope is deliberate (the tool's
docstring states the walk is over `.md` and `.py`, and
`candidates(suffixes=...)` exists precisely so a caller can widen it — the
parked-path guard is that caller), so what this doc leaves open is a DECISION,
not an oversight.

## The exact next step

1. **Owner decision** — widen the walk (`SUFFIXES` / `candidates()`) to
   `.mojo`, or keep `.md`/`.py` and accept the hole. Widening changes what
   the `doc-refs` gate job (in `check`) measures: gate semantics, not a
   worker lane.
2. **Before widening** (otherwise the walk is red on arrival at the
   artifacts): retarget the dangling citations in `formal/examples/` — the
   two class-1 lines and the two class-2 wrapped lines — in the prose style
   `92ec79836` established (name the bug, say fixed/doc deleted, name the
   closer), and settle class 2's wrap handling (join continuation lines
   before matching, or skip bare fragments whose previous line ends
   mid-path).
3. Then `python3 tools/dangling_doc_refs.py --write-baseline` — the `.mojo`
   citers gain entries (bittest.mojo 1, twoparams.mojo 1, plus however class
   2 classifies under step 2's decision) — and commit the regenerated
   ledger.
4. **Separate and smaller:** the four class-3 citations are stale-path prose
   — retarget them to `formal/model/cfg.py`, checking each citation's
   intent. A widened ratchet would not catch them (they are not doc
   citations); catching them means widening
   `test_hostmod_cross_references`' walk beyond `formal/hostmods/`, which is
   gated on step 2's wrap decision (same regex and resolution rules).