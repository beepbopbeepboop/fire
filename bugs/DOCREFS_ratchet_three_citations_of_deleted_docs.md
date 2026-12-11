# doc-refs ratchet is red: three files cite docs that no longer exist

Found 2026-12-11 while deleting `bugs/GATE_run_wall_budget_still_load_reachable-part8.md`
in `work/bug-gate-run-wall-budget-still-load-reac-22`. The ratchet was already red
at the branch's base, before that deletion: the deletion adds no citation.

## What I ran

    python3 tools/dangling_doc_refs.py --ratchet

Output (exit 1):

    ratchet: 3 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
      bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md: 2 (baseline 0)
      bugs/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md: 1 (baseline 0)
      test_formal_elf_needed_roundtrip.py: 1 (baseline 0)

## Expected

`--ratchet` fails only when a file GAINS a citation. None of these three files
was changed by the branch that found this, and each cited doc is absent at HEAD:

- `test_formal_elf_needed_roundtrip.py:4` cites `bugs/FORMAL_elf_runtime_not_built-part4-part1-part1.md`
- `bugs/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md:60` cites `bugs/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part4.md`
- `bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md:13` cites `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`

So the baseline (`tools/dangling_refs_baseline.py`) is out of date with the
citations already in the tree, or the citations were added without a ratchet
run after the docs were deleted.

## Next step

For each of the three citations, rewrite it to name the BUG (its symptom or the
commit that fixed it), or delete the sentence if the path was all it said. Then
run `python3 tools/dangling_doc_refs.py --ratchet` and confirm exit 0. Do not
raise the ceiling with `--write-baseline` without reading the diff first.
