# Unparking a parked doc leaves its citers pointing at `bugs/xhard/`

**Filed:** 2026-12-14, by `fix-gate-doc-refs` (the `doc-refs` gate job was red on master at `b11f1eed69`). Landed here adapted from that branch's commit `815140fd9`, whose retarget half landed on master instead as `feb15b854` (landed by `75a901ff7`, a20n271); this filing was the one part of `815140fd9` master did not take.
**Status:** open, partial fix landed 2026-12-14 (see Status below). The job itself is green again (its 38 gains were retargeted in `feb15b854`); the root cause below is not.

## What happens

A doc is parked by moving it into `bugs/xhard/` and rewriting its citers to the xhard path (commits such as `bda25cebd`, `d96e97c16`, `069c71766`). When the doc is resumed it is moved back to `bugs/hard/`, `bugs/mid/` or `bugs/` (commits such as `0dfaa3a94`, `ed2df77e5`, `d8f203b66`). Nothing rewrites the citers on the way back, so every `bugs/xhard/<name>.md` citation dangles. `tools/dangling_doc_refs.py --ratchet` counts those as gains, and `doc-refs` goes red.

Measured on the b11f1eed tree: 38 files gained citations. Most gains were `bugs/xhard/<name>.md` citations of resumed docs; the fix commit retargets each to the live directory from `git ls-files`. The rest were citations of docs deleted by their own fixes, which now name the fix commit.

## Second symptom: index drift

`test_dangling_doc_refs.py::HardIndexIsTrue::test_every_hard_doc_is_indexed` fails: 23 docs in `bugs/hard/` are missing from `bugs/hard/README.md` (for example `CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`). Unpark commits move the file without adding the index row. This job is in `doc-refs-stale-verdicts`, not `doc-refs`, and is disabled.

## Expected

Parking and resuming a doc keeps every citer resolvable: a resume that moves a doc rewrites `bugs/xhard/<name>` citations to the new class directory in the same commit, and adds the index row.

## Next step

1. Make the resume path (the convention is a hand `git mv`, with `tools/control.py` as the sanctioned tool if it has one) rewrite citers of the moved doc. A minimal version: `grep -rl 'bugs/xhard/<name>' --exclude-dir=bugs/xhard` then replace, in the same commit as the `git mv`.
2. Regenerate or hand-add the `bugs/hard/README.md` rows for the 23 unindexed docs (`HardIndexIsTrue` lists them).
3. Add a `doc-refs` check, or extend `test_regress_*`, that fails when a resume leaves a `bugs/xhard/<name>` citation to a doc that is no longer parked.

The ratchet-regress half of the b11f1eed69 red (the pins that read a doc at its parked path, and the parked-record pin) landed separately in `feb15b854`; it is not part of this filing.

## Status

- 2026-12-14, branch `work/a20n278-gate-xhard-unpark-leaves-citer`, fix commit `222ae87bc`: **index symptom closed, systemic cause open (real partial).** Measured census first: 58 docs in `bugs/hard/`, 35 indexed, 23 missing from `bugs/hard/README.md`, every one of the 23 with parked-directory history. Regenerated the 23 rows via the owning tool (`tools/swarm.py::_sync_hard_index`, driven with the measured parked->hard moves; pure appends in the existing row form, no existing line changed). `test_dangling_doc_refs.py` passes in full, including both `HardIndexIsTrue` checks; the stale-verdict gate doc was deleted per its own rule and its job re-enabled (the `disabled=` marker removed in `tools/suite.py`). The ratchet stayed at exit 0 with no baseline writes. Owner-tool tests for the index sync pass.
- What remains, and why this doc stays open: a hand resume (`git mv` out of the parked directory) still bypasses the tool. Swarm reclass moves already rewrite citers and sync the index in the same commit (`apply_moves`), but that path excludes parked docs from its candidates, so a hand unpark rewrites neither citers nor the index row. One live pre-existing citation of a resumed doc at its parked path remains (in `formal/hostmods/ctypes.mojo`, at its ratchet baseline). Next step is steps 1 and 3 above: a resume path that rewrites citers when a doc leaves the parked directory, plus a check that fails when a parked-path citation survives a resume.
- 2026-12-14, branch `work/a20n282-gate-xhard-unpark-leaves-citer`, fix commit `5ca3d6a6a`: **step 3 landed (real partial; step 1 remains).** Added `stale_parked_citations` to `tools/dangling_doc_refs.py` plus `StaleParkedPathCitations` in `test_dangling_doc_refs.py`: a planted corpus pins the classification (a `.mojo` citer of a resumed doc at its parked path is flagged with the live path; still-parked, gone-doc and frozen-parked-record controls are not), and the live tree is asserted clean. `candidates()` gained a `suffixes` parameter (default unchanged) so the guard scans `.mojo`/`.lean` citers the dangling walk's `.md`/`.py` set never sees — measured before the fix, exactly one stale parked-path citation existed in the tracked tree (the `formal/hostmods/ctypes.mojo` one above); retargeted to `bugs/hard/<stem>.md` in the fix commit. The `doc-refs-stale-verdicts` registration's `extraglob` now covers the scanned corpus, so a cached PASS cannot hide a new stale citation. Also removed the `bugs/hard/README.md` row for `QA_formal_postcheckin.md` (doc deleted at `dd58e76b4` with its row left behind; a pre-existing `HardIndexIsTrue` red at this branch's base). Targeted verification under memslot gb8: `test_dangling_doc_refs.py` 21 tests OK, `--ratchet` exit 0 with no baseline writes, `test_doc_refs_ratchet_regress.py` PASS.
- What remains: step 1 only. A hand unpark still rewrites no citer at move time (`apply_moves` excludes parked docs from its candidates; `tools/control.py` has no unpark command); the guard now makes the next gate name the citer and the live path instead of the drift surfacing as an unexplained ratchet-gain class. Next step: a sanctioned unpark path in `tools/control.py` doing the move, the citer rewrite and the hard-index sync in one commit — or explicitly adopting hand-move plus guard-driven retarget as the convention, closing step 1 through the guard.
