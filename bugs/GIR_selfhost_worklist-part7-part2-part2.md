# GIR self-host worklist part 7 part 2 part 2: pin the `file=sys.stderr` arm with a structural guard and the self-hosted probe test

Split from `bugs/hard/GIR_selfhost_worklist-part7-part2.md` (hard). Depends on the
part 2 part 1 corpus work (the `print(..., file=sys.stderr)` program, landed as
`tools/pydiff_corpus/funcs/42_print_file_stderr.py` with its `tools/pydiff_ok.txt` line). This part
adds the test that pins the normalisation in `_gen_print` and wires the self-hosted probe for funcs/42.

## Goal

Create `test_gir_selfhost_worklist_part7_part2.py`, in the same shape as
`test_gir_selfhost_worklist_part7_part1.py`, with two halves:

1. A structural guard (cheap, always runnable): parse `mojo/backend_gimple/emit_infra.py`, find
   `_gen_print`, and require that the keyword-name loop assigns `kw_name = ggc._ggc_as_str(...)`
   before the `'file'` comparison. Also require that `funcs/42_print_file_stderr.py` is registered in
   `tools/pydiff_ok.txt`.
2. The self-hosted probe (needs the integrator's binary): when `SELFHOST_OUT=<dir>` is set, run
   `tools/selfhost_probe.py` on funcs/42 and require verdict `identical`. When `SELFHOST_OUT` is unset,
   the probe half must FAIL (an unset variable must not read as a pass).

## Acceptance

- The structural guard PASSES on the current tree (the normalisation has landed at
  `emit_infra.py:13370`) and FAILS if that assignment is changed back to a bare `_as_str(...)` or
  removed. Check this by reading the guard's logic against the source, not by editing the source.
- With `SELFHOST_OUT` unset, the probe half prints a FAIL line naming the variable; the test does not
  exit 0 on the probe half alone.
- With `SELFHOST_OUT=<dir>` set to the integrator's build, funcs/42 reports `identical`. The verdict
  is recorded in this doc's Status when that run happens; this part does not run it.
- The test's docstring carries the provenance the parent doc had: the `file=sys.stderr` arm,
  `mojo_print_stderr` for the stderr statement and `mojo_print` for the stdout ones.

## Done when

`python3 test_gir_selfhost_worklist_part7_part2.py` exits 0 for the structural half, with the probe
half reporting FAIL when `SELFHOST_OUT` is unset. File under test: `test_gir_selfhost_worklist_part7_part2.py`
(new). Command: run as given above; this is the cheap half and needs no build. The full proof, the
`identical` verdict, is run by the integrator with:
`python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>` followed by
`SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7_part2.py`.

## Notes

- Do not register the test in `tools/suite.py`; the other self-host probe tests are not registered
  either.
- `bugs/GIR_selfhost_worklist-part7-part3.md` is the closing bookkeeping step and depends on this
  part's `identical` verdict being recorded.
- Part 2 of the parent did not record a `.ci` diff against the reference in the parent doc. The
  measured `mojo_print_stderr` / `mojo_print` split is from `python3 fire.py --dump-full` on the
  candidate program (28,022-line `.ci`). Re-measure it only with the integrator's binary, not here.

## Status (2026-12-11)

Landed: `test_gir_selfhost_worklist_part7_part2.py` (the structural guard and the
`SELFHOST_OUT` probe half, as specified above). Verified: the structural `_gen_print`
check PASSES on the current `emit_infra.py` and FAILS when the normalisation is reverted
to `_as_str(kw_name)`; with `SELFHOST_OUT` unset the probe half prints the FAIL naming the
variable; the test exits 1 overall.

Still missing, so this doc stays open: `tools/pydiff_corpus/funcs/42_print_file_stderr.py`
and its `tools/pydiff_ok.txt` line, which are part 1's artifacts
(`bugs/GIR_selfhost_worklist-part7-part2-part1.md`, claimed by another worker). The
structural half therefore FAILS on this branch until part 1 lands. The `identical`
verdict for funcs/42 is for the integrator to run and record here.
