SPLIT: GIR_selfhost_worklist-part7-part2-part1, GIR_selfhost_worklist-part7-part2-part2
# GIR self-host worklist part 7 part 2: statement-level `print(..., file=sys.stderr)` has no corpus case

Split from `bugs/hard/GIR_selfhost_worklist-part7.md` (hard). Part 7's item 4 (round part7-4)
normalised each keyword NAME in `_gen_print` (`mojo/backend_gimple/emit_infra.py:13324`, inside the
`for kw_name, kw_val in kwargs` loop of `_gen_print` at 13304) with `ggc._ggc_as_str` before the
`'file'` / `'end'` / `'sep'` comparisons — the same erased-word defect as the call path, but for
`print`. That round recorded the fix as "not covered by a fail-before quick test", and nothing has
covered it since: `sep`/`end` are exercised by corpus programs that are already in
`tools/pydiff_ok.txt` (`strings/21_print_args_sep_end.py`, `min/print_end.py`,
`min/print_sep_end.py`), but no corpus program passes `file=` to `print`
(`grep -rn "file=" tools/pydiff_corpus/` finds nothing), so the
`if kw_name == 'file' and gen._is_sys_stderr(kw_val)` arm has no probe case at all.

## Goal

Put the `file=sys.stderr` arm of `_gen_print` under the self-host probe, so a keyword name that does
not survive the self-hosted compiler's type erasure becomes a `DIFFERENT` `.ci` instead of silently
sending a statement-level `print` to stdout.

## Acceptance

- New `tools/pydiff_corpus/funcs/42_print_file_stderr.py` writes to stdout AND makes a
  statement-level `print("...", file=sys.stderr)` call, plus one `sep`/`end` line as the control;
  it is listed in `tools/pydiff_ok.txt` and `python3` (CPython) runs it cleanly.
- The reference's `.ci` for it contains `mojo_print_stderr` for the `file=sys.stderr` statement
  (and `mojo_print` for the stdout ones), so the verdict word distinguishes the two arms.
- The built self-hosted binary's `.ci` for it is `identical` to the reference's.
- The doc records, from the reference's `.ci`, which runtime helper each print statement emitted.

## Done when

`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py` (new test, added by this part)
probes `tools/pydiff_corpus/funcs/42_print_file_stderr.py` and requires the verdict `identical`; it
fails when `SELFHOST_OUT` is unset (an unset variable must not read as a pass). The cheap,
always-runnable reference half is
`python3 tools/pydiff.py tools/pydiff_corpus/funcs/42_print_file_stderr.py` → `1 programs: OK 1`.
The build the probe needs is the integrator's:
`python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`; run the
probe test under `python3 tools/memcap.py --limit-gb 8 -- ...`.

## Measured 2026-12-11 (this worktree)

- `python3 fire.py --dump-full` on the candidate program writes a 28,022-line `.ci` in which the
  `file=sys.stderr` statement emits `mojo_print_stderr` (two calls, message + newline) while the
  stdout statements emit `mojo_print`, so a missed `'file'` comparison is a `.ci` difference, which
  is exactly what `tools/selfhost_probe.py` classifies as `DIFFERENT`.
- `python3 tools/pydiff.py` on the candidate program: `1 programs: OK 1`, peak 0.2 GB (run under
  `tools/memslot.py --gb 8`).
- The landed normalisation is the one line at `emit_infra.py:13324`
  (`kw_name = ggc._ggc_as_str(kw_name)`); `ggc` is already a module-level import of `emit_calls` in
  `emit_infra.py`, so no import cycle is involved.

## Notes

- Do not add the fixed-parameter call shapes here; part 1 owns those
  (`tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py`).
- A stdout-only program would be a vacuous corpus entry (the pydiff runner compares stdout), which
  is why the program prints to both streams.
- If only the corpus program and its reference half can land here (the probe needs the integrator's
  binary), commit that and finish `CONTROL-STATUS: PARTIAL` naming the probe command above.
