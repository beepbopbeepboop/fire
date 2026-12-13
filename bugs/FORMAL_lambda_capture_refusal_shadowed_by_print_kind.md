# Lambda-capture refusals are shadowed: two cases build wrong, two refuse about print()

## Symptom, measured 2026-12-10

    python3 test_formal_closures.py
    formal closures: PASS=50 FAIL=4 (29 answered, 25 refused)

Identical at `cc4c01acf` (before the builtin-refusal batch on
`work/bug-formal-builtin-refusal-wording-drift-2`) and after it; pre-existing,
not introduced by that batch. The four:

- `a_lambda_passed_as_an_argument_captures_a_local` and
  `a_lambda_handed_back_from_a_function`: arm64 BUILDS the program and runs a
  binary that answers something else ("BUILT a construct that has no
  representation on this path; ... it is not the program in the file").
- `a_lambda_closing_over_a_loop_variable_binds_late` and
  `a_lambda_default_argument_binds_early`: refused, but with the print-kind
  sentence (`print() cannot tell whether CallExpr is a string or a number`),
  not the expected lambda-environment sentence
  (`` `i` `` / `a lambda has no environment to be given them`).

`test_formal_closures.py` is registered nowhere in `tools/suite.py` (covered
by `test_suite.py`'s formal-suite family rule), so this red is invisible to
every gate.

## Next step

1. Find why the lambda-capture refusal does not fire for a lambda passed as an
   argument / returned: the capture check runs after, or not at all on, the
   path those shapes take, so codegen emits a capturing call with no
   environment. The refusal should name the captured name and the missing
   environment, as the two loop/default rows already expect.
2. Order that refusal ahead of the print-kind classification for a call whose
   callee is such a lambda, so the sentence a reader gets is about the lambda.
3. Quick test: `python3 test_formal_closures.py` → `FAIL=0`.
