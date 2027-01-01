# Suite: the bugs/hard/README.md index is stale — HardIndexIsTrue is red

**Job:** `doc-refs-stale-verdicts` (runs `test_dangling_doc_refs.py`, which
holds `HardIndexIsTrue`); that job is `disabled=` against its own doc, so
the red is hidden today. Found 2027-01-01 by the gate-mojoc re-enable
landing, which made its own README row clean and left the rest.

## What was run

    python3 -m unittest test_dangling_doc_refs.HardIndexIsTrue

## What was seen

`test_every_doc_the_index_names_exists` FAILS: the index names 13 documents
that are in none of the three homes the test scans (`bugs/hard/`, the
`bugs/` top level, the repo root). Their true state, measured with a
whole-tree find:

- GONE from the tree entirely (closed and deleted, rows never dropped) —
  10: the `FORMAL_elf_runtime_not_built` part4 family (the part4 doc plus
  its six part1/part2 derivation names) and the `GIR_selfhost_worklist`
  family (part4, part2-part2, part2-part4-part3).
- MOVED to `bugs/focus/` (no longer hard-queue docs; the rows stayed) — 2:
  `CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md` and
  `GATE_red_recover-land_2026-11-02-part5-part2.md`.
- A workflow pointer, not a bugs/ doc — 1: `SELFHOST_DIVERGENCE_WORKFLOW.md`
  lives at `doc/SELFHOST_DIVERGENCE_WORKFLOW.md` (the row itself spells the
  doc/ path); the test's home list does not scan `doc/`, so it reports the
  row missing.

The other direction (`test_every_hard_doc_is_indexed`) passes: every doc on
disk in `bugs/hard/` is indexed.

## What was expected

Index and tree agree: every row names a live hard-queue doc, and every doc
in `bugs/hard/` is indexed.

## Exact next step

1. Drop the 10 dead rows. For each, `git log --oneline -- bugs/hard/<name>`
   finds the commit that deleted the doc; the index's own closed-row
   convention wants that commit named in a parenthetical note. The note must
   carry NO `.md` token — `DOC_NAME` in test_dangling_doc_refs.py reads ANY
   `.md`-shaped token in the file as an indexed name, so a note spelling a
   deleted doc re-creates the failure it documents.
2. Decide the two moved rows: `bugs/focus/` docs are out of the hard queue,
   so their rows leave the hard index too (or the index grows a pointer to
   where they went — the row for `SELFHOST_DIVERGENCE_WORKFLOW.md` is the
   file's precedent for a pointer, but see item 3 for whether the pointer
   rows should survive at all).
3. Decide the test side: either widen `HardIndexIsTrue`'s `homes` to scan
   `bugs/` recursively (the moved docs are real docs, just not in the three
   scanned homes), or keep the narrow scan and treat the `doc/` pointer row
   as index prose the test must not read as a bugs/ doc. Whichever lands,
   index and test must agree — the test is the guard.
4. Prove: `python3 -m unittest test_dangling_doc_refs.HardIndexIsTrue`
   green, and `python3 tools/dangling_doc_refs.py --ratchet` stays green.
   This doc lists the dead names by FAMILY and the moved ones BARE, never
   `bugs/`-prefixed, so it adds no dangling citation — keep that spelling
   if this doc is edited.

## Notes

- The rows belong to other lanes' docs (the FORMAL/GIR families were closed
  and deleted by their own work; the CODEGEN and recover-land docs moved to
  `bugs/focus/`), which is why the landing that found it did not fix them:
  each row's fate is known to its own lane.
- Not the same red as the stale formal-doc-index block in OPEN_WORK.md that
  bugs/gate-suite-self-test.md's Status records; this is the hard queue's
  own index, and `HardIndexIsTrue` is the guard that says so.