# FORMAL arm64 coverage doc cites a deleted bug doc; `doc-refs` ratchet is red on master

Found while deleting `bugs/LAND-fix-rescue-land-compile-fail-tools-cases-generator-a-3.md`
(worktree work-8583, 2026-12-09) and running the prescribed
`python3 tools/dangling_doc_refs.py --ratchet`. It is NOT caused by that
deletion: `bugs/FORMAL_arm64_instruction_coverage.md` and
`tools/dangling_refs_baseline.py` are byte-identical between this branch's
base and master for the lines in question, and both commits involved are
already on master (`fa9dc26a0` landed the arm64 coverage doc;
`0a94a8f6b` deleted the svc entry-35 pin doc it cites).

## What was run

    python3 tools/dangling_doc_refs.py --ratchet

## What was seen

Exit 1, one file over its ceiling:

    bugs/FORMAL_arm64_instruction_coverage.md: 1 (baseline 0) — <the deleted
    FORMAL svc entry-35 pin doc, deleted by 0a94a8f6b>

The two citations are its line 12 ("Owned by `bugs/<deleted doc>`") and its
"Done when" bullet ("needs the `svc` pin fixed by `<deleted doc stem>`").
This makes the registered `doc-refs` suite job red on master; per
`tools/suite.py`'s own comments a red here is fixed by the prose rewrite,
never by re-adding a marker.

## What is expected

No file cites a deleted bug doc more than its baseline ceiling. The fix the
ratchet prescribes: name the BUG (the stale svc entry-35 pin / binder name)
and its fix commit `0a94a8f6b` instead of the deleted doc path, in both
places. Do not raise the baseline ceiling to absorb it.

## Exact next step

Edit the two citations in `bugs/FORMAL_arm64_instruction_coverage.md`
(lines 12 and 69 at time of writing) to name the svc entry-35 stale-pin bug
and commit `0a94a8f6b`, then re-run `python3 tools/dangling_doc_refs.py
--ratchet` (expect exit 0) and commit. Not done in the finding round
because the formal area is claimed by another worker
(`bug-formal-call-proof-gen-reds-behind-the-same-image-fix` per
`tools/control.py claims`).

## Done when

`python3 tools/dangling_doc_refs.py --ratchet` exits 0.
