# GIR self-host worklist part 9 part 2 part 2: funcs/32 probe reports identical on the self-hosted binary, and the hard doc is retired

Split from `bugs/hard/GIR_selfhost_worklist-part9-part2.md` (hard). The `digits:acc` parameter chain
is already measured identical on the self-hosted binary (no step differs), so no compiler change is
expected here. What remains is the binary-level verdict, and then deleting the parent part doc.

## Goal

`tools/selfhost_probe.py probe <dir> tools/pydiff_corpus/funcs/32_recursion_accumulator.py` reports
`identical` on the self-hosted binary built from master, with the chain still identical. Once that
holds, the parent part doc and its parent test are removed in the same commit.

## Acceptance

- `probe` on funcs/32 reports `identical` (no `DIFFERENT` line, no stderr error).
- `chain <dir> digits:acc` shows all four steps equal on both sides.
- The reference output for funcs/32 is byte-identical before and after (`cmp` of `fire.py --dump-full`
  output), so the reference path is untouched.
- The original hard doc `bugs/hard/GIR_selfhost_worklist-part9-part2.md` is deleted when this part
  lands, with `python3 tools/dangling_doc_refs.py --ratchet` clean in the same commit.

## Done when

`SELFHOST_OUT=<absolute dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32` passes
(this is the existing test that names the variable when it is unset).

The binary comes from part 1's build step, so this part runs after part 1 has passed. The probe
itself is seconds once the binary exists.

## Notes

- Depends on `GIR_selfhost_worklist-part9-part2-part1` (the ladder must pass first; a crash in the
  ladder is a crash here).
- If `probe` still reports `DIFFERENT` after part 1 passes, read the diff lines before changing
  anything. The chain is the first place to look, and the parameter steps are not the suspects.
- The parent `test_gir_selfhost_worklist_part9.py` covers `params/21` too. It stays until
  `bugs/GIR_selfhost_worklist-part9-part3.md` also lands.
