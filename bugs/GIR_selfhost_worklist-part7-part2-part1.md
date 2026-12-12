# GIR self-host worklist part 7 part 2 part 1: the `print(..., file=sys.stderr)` corpus program and its CPython reference

Split from `bugs/hard/GIR_selfhost_worklist-part7-part2.md` (hard). Part 2's `file=sys.stderr` arm
of `_gen_print` has no corpus case: `grep -rn "file=" tools/pydiff_corpus/` finds nothing, so the
self-hosted probe has no program that reaches the `if kw_name == 'file' and gen._is_sys_stderr(kw_val)`
branch. This part lands the program and its reference half. It does not touch the generator.

## Goal

Add `tools/pydiff_corpus/funcs/42_print_file_stderr.py` and register it in `tools/pydiff_ok.txt`, so
the program exists in the corpus and CPython-vs-gimple agrees on it. The self-hosted verdict is
part 2's, not this part's.

## Acceptance

- `tools/pydiff_corpus/funcs/42_print_file_stderr.py` exists. It is deterministic, reads no input and
  no files, and writes to stdout AND makes at least one statement-level
  `print("...", file=sys.stderr)` call.
- It also contains one `print(..., sep=..., end=...)` statement to stdout as the control, so the
  keyword-name normalisation for `sep`/`end` is exercised alongside `file`.
- `tools/pydiff_ok.txt` lists `funcs/42_print_file_stderr.py` on its own line, next to the existing
  `funcs/41_kwargs_statement_fixed_param.py` entry.
- The program imports `sys` (the `file=` value must be the real `sys.stderr` expression, since
  `_is_sys_stderr` matches on it).
- Do not add a stdout-only program: the pydiff runner compares stdout only, so a program that prints
  only to stdout cannot observe a misrouted `file=` at all.
- Do not modify `mojo/backend_gimple/emit_infra.py`. The normalisation there (`kw_name =
  ggc._ggc_as_str(kw_name)`, currently at line 13370 inside `_gen_print`, not 13324 as the parent doc
  says) has already landed.

## Done when

`python3 tools/memslot.py --gb 8 --label pydiff42 -- python3 tools/pydiff.py tools/pydiff_corpus/funcs/42_print_file_stderr.py`
prints `1 programs: OK 1` and exits 0. File under test: `tools/pydiff.py` (the runner) on
`tools/pydiff_corpus/funcs/42_print_file_stderr.py` (the program). Peak measured by the parent doc at
0.2 GB, so the 8 GB reservation is well above it.

## Notes

- The stderr output of the program is not compared by pydiff; that is intended. The stdout line for
  each print is what makes the program non-vacuous.
- Part 2 (`bugs/GIR_selfhost_worklist-part7-part2-part2.md`) depends on this program existing and
  adds the probe test that needs the integrator's self-hosted binary.
