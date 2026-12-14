# Unparking a parked doc leaves its citers pointing at `bugs/xhard/`

**Filed:** 2026-12-14, by `fix-gate-doc-refs` (the `doc-refs` gate job was red on master at `b11f1eed69`). Landed here adapted from that branch's commit `815140fd9`, whose retarget half landed on master instead as `feb15b854` (landed by `75a901ff7`, a20n271); this filing was the one part of `815140fd9` master did not take.
**Status:** open. The job itself is green again (its 38 gains were retargeted in `feb15b854`); the root cause below is not.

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
