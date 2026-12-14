# LAND mid-formal-x86-endtoend-memory-ceili-6: correct the stale `formal-x86-cost-baseline` registration comment and peak row in `tools/suite.py`

Part 2 of `bugs/hard/LAND-mid-formal-x86-endtoend-memory-ceili-6.md`
(see its SPLIT line). Independent of part 1 (different files); part 3
depends on both. NOT repeated here: the `wide_expr` peak measurement and
`PROOF_MEMORY_MB` entry (owned by
`bugs/mid/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1.md`
and `bugs/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1-part1.md`),
and `suite-self-test` (disabled in the registry, owned by
`bugs/gate-suite-self-test.md` — do not run or re-enable it in this part).

## Goal

Make `tools/suite.py` tell the truth about the `formal-x86-cost-baseline`
job it registers. Two statements there are stale present-tense claims about
the tree, both left over from before the pins were corrected:

1. The comment block above the registration (`tools/suite.py:3971-3982`)
   says the job is "`expect=`-marked while the `list_literal_index` pin is
   stale (pinned 308161, measured 308162)", that "the `wide_expr` half was
   corrected by the landed per-path simp-macro hoist (525226 -> 423108
   measured)", and that the marker should be dropped "in the commit that
   lands the list correction". In fact the registration at line 3983
   carries **no** `expect=` marker, the list pin already reads 308162, and
   the wide pin reads 408831 chars / 194 `x86_eff_addr` (the landed hsimp
   hoist `e9c9f0b47`, pins restored by `4054a59d8`) — 423108 was the
   dimension of the now-dead macro hoist (part 1 of this SPLIT).
2. The `MEASURED_PEAK_GB` row (`tools/suite.py:617`) carries the comment
   "red while master's pins are stale" and a 0.10 GB registered peak. The
   pins are no longer stale (the driver is green), and the LAND doc's
   suite run measured 0.3 GB and reported PEAK DRIFT against the row.

## Acceptance

- Rewrite the line-3971 comment block to state only what is true now: a
  text-only pin job (no Lean), no `expect=` marker and why (both pins are
  current: wide 408831, list 308162), the `tiny` measured basis. Delete the
  308161/423108/a20s2-superseded-marker sentences. Do **not** add an
  `expect=` marker: a green job under a marker reports as a FAILURE, and
  the driver is green (see Done when).
- Refresh the row at line 617 from a fresh measurement, not by hand-waving
  the old number: run the suite job once under memslot
  (`python3 tools/memslot.py --gb 8 --label cost-baseline-peaks --
  python3 tools/suite.py --no-cache -j1 formal-x86-cost-baseline`),
  read the measured peak from `build/suite.log`, and set the row to that
  peak with a comment naming the date, the peak and that the job is green
  with current pins (delete "red while master's pins are stale"). Preview
  scope first with `python3 tools/suite.py --apply-peaks --dry-run
  build/suite.log` and hand-apply **only this row**: a plain
  `--apply-peaks` rewrites every drifted row in the table, which is the
  integrator's scope, not this part's.
- Change nothing else in the registration (argv, `cache=`, `mem=`,
  `extra=`, `desc=` unchanged), no `PINNED` change in
  `test_formal_x86_endtoend_hval_cost_baseline.py`, and no other row of
  `MEASURED_PEAK_GB`.
- After: `grep -n "423108\|308161\|expect=\`-marked while" tools/suite.py`
  prints nothing for this job's comment, and the registration still has no
  `expect=` argument.

## Done when

Test: `test_formal_x86_endtoend_hval_cost_baseline.py`
(text-only emission, no Lean; 2 tests, ~2 s — verified green at filing:
2 OK in 1.809 s, peak 0.2 GB under memslot 8).
Command: `python3 tools/memslot.py --gb 8 --label cost-baseline-comment -- python3 test_formal_x86_endtoend_hval_cost_baseline.py`

Green here proves the pins the corrected comment names (408831 / 308162)
are the measured ones; the comment/peak grep checks in Acceptance prove
the registry text now agrees with that green result. A green run with the
stale comment still in place is not done.

## Status

- Filed 2026-12-13 by the replan of
  `bugs/hard/LAND-mid-formal-x86-endtoend-memory-ceili-6.md`. Not started.
- Verified at filing (2026-12-13, this tree): registration at
  `tools/suite.py:3983-3987` has no marker; comment at 3971-3982 still
  claims `expect=`-marked / 308161 / 423108; row at line 617 still reads
  0.10 GB with "red while master's pins are stale". `PINNED` in the driver
  reads wide 408831 chars / 194 `x86_eff_addr` and list 308162 chars, and
  the driver passes (see Done when). The LAND doc's earlier suite-job run
  recorded the same drift from the other side (pass, 8.313 s, peak 0.3 GB,
  PEAK DRIFT vs the registered 0.10 GB).
- Exact next step: rerun the suite job under memslot 8 for its log peak,
  then rewrite the comment block and this one peak row.
