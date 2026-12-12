# TEST budget-census regression: the link-accounting count test is stale since 002feda40

## What ran

While working the part23-part2 pin consolidation (every per-file CPU-bound
pin moving onto `exec_budget.wall_run_lines`), the regression file for that
area was run:

    python3 tools/memslot.py --gb 8 --label post-fix-regression -- \
      python3 -m pytest test_budget_census_regression.py -v

## What was seen

`test_formal_link_accounting_census_matches_walk` fails:

    AssertionError: walk found 0 timeout literals, expected 4 (census 4)

The other tests in the file pass. The failure is pre-existing on HEAD and
unrelated to the pin consolidation: that change is append-only in
`test_budget_census_regression.py` (55 insertions, 0 deletions) and never
touches `test_formal_link_accounting.py`.

## Cause

The test counts int-literal `timeout=<int>` kwargs in
`test_formal_link_accounting.py` and pins the count at 4 ("three compile-time
600s + one run 120s") — the state when the original census-disagreement bug
(TEST_budget_census_disagrees_on_formal_link_accounting, doc since deleted)
was fixed, 2026-10-27 (6907ba195).

Commit 002feda40 (2026-12-11, "gate: seven formal test files run their
children CPU-bounded") converted that file: the run site moved to
`run_captured` (no `timeout=` kwarg) and the three compile sites now spell
their budget by name (`timeout=COMPILE_TIMEOUT_S`, at the time of writing
lines 1283, 1296, 1609). The int-literal count is legitimately 0 now; the
test's expectation was never updated. The file itself is healthy:
`python3 exec_budget.py --check test_formal_link_accounting.py` exits 0, and
the file's own part16 pin (`test_every_run_is_cpu_bounded`) passes.

The test is not registered in `tools/suite.py`, so no gate sees the red: it
has been failing silently since 2026-12-11.

## What was expected

A pin that stays green across the run-budget campaign, or that is updated
when the campaign legitimately changes the subject's budget spelling.

## Exact next step

Update `test_formal_link_accounting_census_matches_walk` to pin the
post-conversion reality instead of the pre-conversion count. Two candidate
shapes; pick one or improve on both:

1. Minimal: change the expectation to `n == 0` int literals and update the
   comment to say the file now spells its budgets by name (three
   `COMPILE_TIMEOUT_S` compile sites) and runs through `run_captured`.
2. Stronger: replace the int-literal count with the file's actual budget
   shape — three `timeout=COMPILE_TIMEOUT_S` sites (AST: match
   `ast.unparse(kw.value)` against the name) and zero RUN-budget sites —
   mirroring what the file's own part16 pin asserts, so the regression file
   and the subject pin cannot disagree.

Before landing, check the state of the
`bug:GATE_run_wall_budget_still_load_reachable-part23-part10` lane (the
census-drift reconciliation in `test_suite.py`): if that lane redefines the
census counting rule, reconcile with that rule rather than with the stale
one.

Filed 2026-12-12 while working part23-part2; not fixed there: outside that
part's scope (its acceptance is the pin-walk grep) and the fix belongs with
whoever owns the census-ratchet reconciliation.