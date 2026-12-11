SPLIT: GIR_selfhost_worklist-part4-part5-part1

# GIR self-host worklist part 4, part 5: integration — all three corpus programs identical and the tag-loss sites on record

Split from `GIR_selfhost_worklist-part4` (hard). This is the closer part: it lands the
hard doc's own Done-when test over all three affected programs and writes down where the
`_RuntimeKinded` tag is set in the reference and where it was dropped in the compiled
path. It assumes parts 1–4 (`GIR_selfhost_worklist-part4-part1` … `-part4`) have landed;
if one has not, this part reports exactly which program/shape still differs instead of
re-fixing it.

## Goal

Prove, in one place, that the self-hosted compiler selects `mojo_repr_list_kinds` for a
container whose element kinds include `None` or `bool`, so `strings/17`, `strings/19`
and `strings/20` print what CPython prints — and record the tag-loss sites (file and
function) in the hard doc.

## Acceptance

- `strings/17`, `strings/19` and `strings/20` are all `identical` under
  `tools/selfhost_probe.py probe <SELFHOST_OUT>` (self-hosted `.ci` == reference `.ci`
  for each, exit 0).
- The generated `.ci` for a list holding `None`/`bool` calls `mojo_repr_list_kinds`, not
  `_mojo_repr_list` (asserted from the probe output for all three programs, the hard
  doc's second bullet).
- `bugs/hard/GIR_selfhost_worklist-part4.md` carries a dated Status entry recording the
  tag-loss sites: where `_RuntimeKinded` is set in the reference (per producer site
  fixed by parts 1, 2 and 4) and where it was dropped compiled (the sentinel lowering
  read by `emit_infra.py::_list_repr_fn`'s `isinstance` branch, and any `b`/`n` byte
  detection fixed by part 3) — file and function for each. The hard doc itself stays;
  deleting it is the owner's once every part is closed.
- The hard doc's pinned tests still pass:
  `python3 test_ptr_registry.py --group kinds_table`,
  `python3 test_mixed_kind_name_representation.py`,
  `python3 test_rowless_list_repr.py`, `python3 test_gimple_list_repr_precedence.py`.

## Done when

New test `test_gir_selfhost_worklist_part4.py` (added by this part — the name the hard
doc's Done-when section specifies). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/17_str_repr_bool_none.py tools/pydiff_corpus/strings/19_repr_containers.py tools/pydiff_corpus/strings/20_tuple_repr.py`
and asserts all three verdicts are `identical`/`OK` (probe exit 0). Run:
`SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4.py`.
It fails (not skips) when `SELFHOST_OUT` is unset.

## Notes

- This part adds no codegen change of its own unless the probe reveals a residual shape
  the four fix parts missed — then file it back onto the owning part's doc (one doc per
  bug) rather than patching here under a fifth heading.
- Keep to the one tag-loss class: do not add a second repr dispatch path beside the
  existing one (the hard doc's standing instruction).

## Status (2026-12-11, replan)

Replanned into `GIR_selfhost_worklist-part4-part5-part1`. The rest of this doc is owned elsewhere: the three-program fix is in the part4 fix docs (`GIR_selfhost_worklist-part4-part1`, `-part2`, `-part3`), and the Done-when test `test_gir_selfhost_worklist_part4.py` already exists. Its built-binary run is the integrator's `tools/selfhost_probe.py build` and `probe`, not a fast-tier test, so no part of it is filed here.
