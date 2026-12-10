# GATE: `dangling_doc_refs.py --ratchet` is red on master

## What I ran

    python3 tools/dangling_doc_refs.py --ratchet

Run in a clean worktree of `master` (2026-12-10) and in the LAND merge of the
PEP 750 part-2 branch: both exit 1. The red is pre-existing on master, not
introduced by the merge.

## What I saw

Six files cite more deleted docs than `tools/dangling_refs_baseline.py` allows:

    bugs/FORMAL_elf_runtime_not_built-part4.md          1 over (baseline 0)
    bugs/LAND-formal-macho-load-routines-64-cmd-si.md   1 over (baseline 0)
    bugs/LAND-formal-pep750-tstring-proof-mod.md        1 over (baseline 0)
    bugs/LAND-formal-receiver-position.md               1 over (baseline 0)
    test_elf_arches.py                                  1 over (baseline 0)
    bugs/GATE_dangling_doc_refs_ratchet_over_baseline.md  2 over (bare baseline 0)

The last row is this file: it is the one that cites a deleted document, which
is why it is worded without the document names below.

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
