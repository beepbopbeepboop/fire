# GATE: `dangling_doc_refs.py --ratchet` fails on master (4 files over baseline)

Found 2026-12-11 while closing the ELF exit-status bug (fixed in 7170607f5; its doc was removed in that commit).

## What was run

    python3 tools/dangling_doc_refs.py --ratchet

## What was seen

    ratchet: 4 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
      bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md: 2 (baseline 0)
      bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2.md: 1 (baseline 0)
      bugs/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md: 1 (baseline 0)
      test_formal_elf_needed_roundtrip.py: 1 (baseline 0)

The four files are byte-identical to HEAD. The citations they carry name docs that do not exist
(e.g. `FORMAL_elf_runtime_not_built-part4-part1-part1.md`, `hard/...-part2-part2-part1.md`), so the
failure predates the deletion that exposed it. Deleting a doc in this change did not add to any of
these counts.

## Expected

The ratchet is green on master. Either the baseline is stale for these four, or the citations
should name the bug (symptom or fixing commit) instead of the deleted doc path.

## Exact next step

1. For each of the four citations, rewrite it to name the bug, per the ratchet's own message, or
   delete the sentence if the path was all it said.
2. Re-run `python3 tools/dangling_doc_refs.py --ratchet` until it is green. Only if a citation is
   deliberate, say so on the same line, or re-bank with `--write-baseline` after reading the diff.
3. Do not raise the ceilings to hide the four: the ratchet exists so the corpus only shrinks.

The two `FORMAL_eval_eq_*` files belong to another lane's bug, so that edit should go with that lane.
