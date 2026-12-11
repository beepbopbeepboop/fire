# GIR self-host worklist part 4, part 2, part 1: pin strings/20's tuple repr routing on the reference path (buildless)

Split from `GIR_selfhost_worklist-part4-part2` (hard). The reference-path fixes for the
tuple-literal runtime-kinded tag already landed (2924d6b45, 0dba1670f) and are pinned by
cases (e), (f), (g) of `test_gimple_list_repr_precedence.py`. What is still missing is a
corpus-level check of the same routing on `tools/pydiff_corpus/strings/20_tuple_repr.py`,
which needs no self-host build.

## Goal

Make the reference compile of `strings/20_tuple_repr.py` a fast regression check: the
`repr` call sites for `repr((None,))`, `repr((True, 2.5))` and `str(make_pair(3, "x"))` in
`main` route through `mojo_repr_list_kinds`, not `_mojo_repr_list`. This is the buildless
half of the self-host acceptance in the parent doc; the self-host probe itself stays with
the parent doc and the integrator's build.

## Measured (2026-12-11, `gimple_codegen._run_pipeline(src, do_imports=False, filename='', auto_gpu=False)`)

- The module's C contains 4 `mojo_repr_list_kinds (` call sites and 4 `_mojo_repr_list (`
  call sites (grep over the whole module; the helper definitions are included).
- The mapping from each `print` in `main` to its call site has NOT been recorded yet. That
  mapping is the first step of this part, and it must be established by reading the emitted
  C for `main`, not by counting.

## Acceptance

- `test_gimple_list_repr_precedence.py` has a new case (h),
  `test_strings20_tuple_reprs_route_to_kinds`, that compiles the strings/20 corpus file
  through `G._run_pipeline` and asserts that the three named prints route through
  `mojo_repr_list_kinds`. The three call sites are identified in `main`'s emitted C by
  print order, and the case states the print it is checking in its assertion message.
- The case is RED if any of the three routes through `_mojo_repr_list`. It must not be
  made green by special-casing the corpus file name or the literal text; if a route is
  wrong, the fix belongs in `mojo/backend_gimple/` per the parent doc's Status, and this
  part stops and reports it.
- No change to codegen is needed to land this part; if one turns out to be needed, the
  part is not this part and is filed separately.

## Done when

`python3 -c "import test_gimple_list_repr_precedence as t; t.test_strings20_tuple_reprs_route_to_kinds()"`
run from the worktree root exits 0 (the case is added by this part; it does not exist yet).
The file's full run, `python3 test_gimple_list_repr_precedence.py`, must also still print
`PASS: list repr precedence`. Both take about 2 seconds and need no self-host build.

## Notes

- The case must be added to the file's `__main__` block next to (e), (f), (g).
- The parent doc `GIR_selfhost_worklist-part4-part2` keeps the self-host acceptance
  (`test_gir_selfhost_worklist_part4_part2.py` with `SELFHOST_OUT`). This part does not
  close it; the integrator runs that build.

## Status

Filed 2026-12-11 by the replan. Nothing landed yet.
