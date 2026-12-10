# GATE: `dangling_doc_refs.py --ratchet` is red on master

## What I ran

    python3 tools/dangling_doc_refs.py --ratchet

Run in a clean worktree of `master` (2026-12-10) and in the LAND merge of the
PEP 750 part-2 branch: both exit 1. The red is pre-existing on master, not
introduced by the merge.

## What I saw

Three files cite more deleted docs than `tools/dangling_refs_baseline.py` allows
(measured 2026-12-10 on the tree this doc rides in on, after the PEP 750 part-2
landing's own citations were rewritten to name the bug):

    bugs/FORMAL_elf_runtime_not_built-part4.md          2 over (baseline 0)
    bugs/LAND-formal-macho-load-routines-64-cmd-si.md   1 over (baseline 0)
    bugs/LAND-formal-receiver-position.md               1 over (baseline 0)

This file is worded without the deleted documents' names, so it is not itself
one of the citing files.

## What I expected

The ratchet is green on the tree it is run against: every citation of a
deleted doc is rewritten to name the bug (symptom or fixing commit), or the
per-file ceiling was raised on purpose with `--write-baseline` after reading
the diff.

## Next step

1. Rewrite each citation above to name the bug (its symptom or the commit that
   fixed it). Delete the sentence if the path was all it said.
2. Re-run `python3 tools/dangling_doc_refs.py --ratchet`; it must exit 0.
3. Do NOT run `--write-baseline` to make it green: that banks a new citation of
   a deleted doc, which is what the ratchet exists to stop.
