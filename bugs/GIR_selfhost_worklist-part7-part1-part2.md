# GIR self-host worklist part 7 part 1 part 2: the by-name padding loop's DEFAULT lookup still uses the imported `_as_str`

Split from `bugs/hard/GIR_selfhost_worklist-part7-part1.md`. Part 1 of that split moved the padding
loop's LOOKUP name to `ggc._ggc_as_str`. Three more `_as_str` reads in the same loop are untouched, and
nothing has measured whether they need the same view:

- `mojo/backend_gimple/emit_stmts.py` ~7679: `_dflt_by_pos_s = {_as_str(_dp[0]): _dp[1] for _dp in _dflts}`
  (the defaults dict's KEYS)
- `mojo/backend_gimple/emit_stmts.py` ~7709: `_dv = _dflt_by_pos_s.get(_as_str(_slot_names_s[_pos]))`
  (the defaults dict's LOOKUP)
- `mojo/backend_gimple/emit_stmts.py` 7688: `if _as_str(expected_params[_pos]) == '...':` (the
  vararg-sentinel test; the value twin keeps `_as_str` here too)

The keys and the lookup in the dict at 7679/7709 are both `_as_str`, so they agree with each other
today. The open question is whether the imported `_as_str` quick-types its result as an erased word in
the self-hosted binary, which would make a lookup miss for a default whose slot name is a `str`. The
reference cannot show it: its names are already plain `str`, so `_as_str` is the identity there.
Only the self-hosted binary can observe it.

## Goal

Decide, from a self-hosted measurement, whether the default-name dict's key and lookup need
`ggc._ggc_as_str` like part 1's LOOKUP did. If they do, make them use it. If they do not, record the
verdict and leave the code alone, so the two views are not changed for no measured reason.

## Acceptance

- A corpus case `tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py` is added (43 is the next
  free number; 42 is `42_print_file_stderr.py`), listed in
  `tools/pydiff_ok.txt`, that binds a keyword at statement level to a declared parameter whose
  DEFAULT is a `str` and is omitted (the default must be the value printed), in both a by-name padded
  slot and a trailing slot.
- Reference output (CPython and `tools/pydiff.py`) for funcs/43 is recorded in this doc.
- The self-hosted `.ci` for funcs/43 is `identical` to the reference's, OR the measured mismatch is
  recorded and the defaults-dict key/lookup are changed to `ggc._ggc_as_str` (one view, matching part
  1), after which it is `identical`.

## Done when

`test_gir_selfhost_worklist_part7_part1_part2.py` (NEW; written by this part) runs the self-hosted
probe on funcs/43 and exits 0 only when the verdict is `identical`. It follows the pattern of
`test_gir_selfhost_worklist_part7.py`: it takes the binary from `SELFHOST_OUT`, fails when that is unset,
and calls `tools/selfhost_probe.py probe <dir> <program>`. Command:

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py

Caveat, as for part 1: the binary is the integrator's (`python3 tools/memcap.py --limit-gb 30 -- python3
tools/selfhost_probe.py build <dir>`, ~15 min, ~10 GB). The reference half, which a light worker can run,
is `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py` → `1 programs: OK 1`.
That reference check alone does NOT prove the part; it only proves the corpus case is well formed.

## Notes

- Do not change `_as_str` in the value twin (`emit_calls.py`) as part of this. If the measurement says
  the value twin has the same defect, file that as its own bug doc under `bugs/`, not here.
- Do not register `test_kwargs_stmt.py` or add it to `pydiff_ok.txt`; it has no observable.
- The `_as_str` vararg-sentinel test at line 7688 is out of scope for this part; leave it unless the
  measurement names it.
- Part 1 (`GIR_selfhost_worklist-part7-part1-part1`) is the proof of the landed LOOKUP fix. Both parts
  use the same built binary, so the integrator should build once and run both probes.
