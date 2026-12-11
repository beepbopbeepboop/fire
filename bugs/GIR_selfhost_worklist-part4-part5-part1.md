# GIR self-host worklist part 4, part 5, part 1: buildless reference-path check that strings/17, 19 and 20 route None/bool containers through `mojo_repr_list_kinds`

Split from `GIR_selfhost_worklist-part4-part5` (hard). Part 5's acceptance has two halves: the
self-hosted probe (needs a built binary, so it stays with the integrator and with
`test_gir_selfhost_worklist_part4.py`), and the reference-side routing that the self-hosted `.ci`
is compared against. This part owns only the second half, which needs no self-host build.

## Goal

Make the reference compile of `strings/17_str_repr_bool_none.py`, `strings/19_repr_containers.py`
and `strings/20_tuple_repr.py` a fast regression check. In each program, every `repr`/`str` call
on a container whose element kinds include `None` or `bool` must route through
`mojo_repr_list_kinds`, not `_mojo_repr_list`. This is the buildless counterpart of the self-host
`.ci` assertion in `test_gir_selfhost_worklist_part4.py`.

This is the corpus-level generalisation of `GIR_selfhost_worklist-part4-part2-part1`, which covers
strings/20 only.

## Acceptance

- A new case in `test_gimple_list_repr_precedence.py`, `test_corpus_none_bool_containers_route_to_kinds`,
  compiles each of the three corpus files through `G._run_pipeline(src, do_imports=False,
  filename='', auto_gpu=False)` (the same entry point the sibling case (h) uses).
- For each file, the case identifies the call site of each `print`/`str`/`repr` in `main` whose
  argument is a container holding `None` or `bool`, by print order in the emitted C, and asserts that
  call site is `mojo_repr_list_kinds (`. The assertion message names the source line of the print.
- The case is RED if any such call routes through `_mojo_repr_list`. It must not pass by matching
  the corpus file name or literal text; a wrong route is a codegen defect and belongs in
  `mojo/backend_gimple/` under the owning part (`GIR_selfhost_worklist-part4-part1`,
  `-part2`, or `-part3`), so this part stops and reports it rather than patching.
- No codegen change is part of this part. If a route is wrong, the part is not done and the
  owning part's doc is the place for the fix.

## Done when

`python3 -c "import test_gimple_list_repr_precedence as t; t.test_corpus_none_bool_containers_route_to_kinds()"`
run from the worktree root exits 0. The case is added by this part and does not exist yet. The
full file run, `python3 test_gimple_list_repr_precedence.py`, must also stay green (the existing
cases (a)-(h) are pinned). The case must run in a few seconds and must not build the self-hosted
binary or compile the whole closure.

## Notes

- Measure the mapping before asserting it: the call-site-to-print mapping for each `main` must be
  read from the emitted C, not counted. `GIR_selfhost_worklist-part4-part2-part1` records the same
  caveat for strings/20.
- Do not change `_list_repr_fn`, `_STRUCT_KIND_BYTE` or `_LITERAL_SLOT_KIND_LONG` here; those belong
  to parts 1-3.
- Scope is the three corpus files only. Do not generalise to other corpus programs in this part.
