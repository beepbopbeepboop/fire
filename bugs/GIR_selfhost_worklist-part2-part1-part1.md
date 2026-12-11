# GIR self-host worklist part 2 part 1 part 1: pin the reference behaviour of `add3(*args)` (list variable)

Split from `GIR_selfhost_worklist-part2-part1` (hard). That doc's arm is the unknown-arity `*x`
spread in `lower_call_args` (`mojo/backend_gimple/emit_calls.py:13197`, the pass-through pair
`out.append((_st, _sv))`). The defect is only observable in the self-hosted binary, so before any
fix this part pins the ORACLE for the arm: the reference path must keep printing CPython's output
for the exact shape the self-hosted path is meant to compile.

## Goal

Record and guard the arm's expected behaviour on the reference path (`python3 fire.py run`), so
that a later fix to the pair at `emit_calls.py:13197` or its consumer cannot change the program's
output without a test failing.

## Acceptance

- `fire.py run` on `def add3(a, b, c)` / `args = [1, 2, 3]` / `print(add3(*args))` prints exactly
  what `python3` prints for the same file (with a trailing `main()` call on the CPython copy), and
  exits 0.
- The same holds for a list variable whose elements come from variables (`args = [n, n + 1, n + 2]`).
- The test covers no other arm: no list literal spread (part2-part2), no tuple-slot spread
  (part2-part3), no `**` (part2-part4).

## Done when

New test `test_gir_selfhost_worklist_part2_part1_part1.py` (added by this part) writes the two
programs above into a scratch directory, runs `python3 fire.py run` on each, and asserts stdout
and exit code equal CPython's. It needs no self-hosted binary and runs in seconds.

    python3 test_gir_selfhost_worklist_part2_part1_part1.py

## Notes

- This part changes no compiler code. Its value is a regression guard for parts 2 and 3.
- The reference path is already correct (measured 2026-12-10 on the parent doc), so this test is
  expected to pass on first run; a failure here means the reference path, not the arm, regressed.
