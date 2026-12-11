# formal-value-model: a 3-element comprehension of container elements is refused for the frame budget

## Symptom, measured 2026-12-10 on master (4d275fc37)

    python3 tools/memslot.py --gb 8 --label x -- python3 test_formal_value_model.py
      FAIL  a_comprehension_whose_element_is_a_list_display_gives_each_one:
            --backend=x86_64 refused: ... at most 1850 element(s) fit in what
            is left here — and the budget is shared with every other list,
            dict, string and receiver frame in the same body. ...
      FAIL  a_comprehension_whose_element_is_a_tuple_display_gives_each_one:
            --backend=x86_64 refused: ... at most 1786 element(s) fit ...
    formal value model: PASS=142 FAIL=9

Both programs are three iterations over `[10, 20, 30]` building one small
container per element (`[[y] for y in ys]`, `[(y, y + 1) for y in ys]`); the
expectation is CPython's own `n=3 s=60`. arm64 builds both; only x86-64
refuses, through `formal/model/values.py:302`'s container-budget sentence,
which claims the function has room for 1850/1786 elements while refusing a
blob of a few.

`formal-value-model` is a registered, UNMARKED test (`tools/suite.py`), so this
is an undeclared red in a gated job.

## Not caused by

Measured identically against a pristine `git archive master` tree extracted to
a scratch directory (142 PASS / 9 FAIL, the same nine rows), so it is NOT
caused by the 2026-12-10 landing of
`bug-formal-builtin-refusal-wording-drift-2`. The other seven reds in the same
run are two separate filings (module-level store printing twice, and
call-result field access refused).

## Next step

1. The two numbers are the shape of the bug: `values.py:302` prints how many
   elements fit (`blob_ceiling(available)` = 1850, so `available` is positive)
   while `wanted` exceeds it. Instrument `container_budget_refusal`'s two
   callers in `formal/x86_64_codegen.py` for this case and print `wanted`,
   `available` and the blob the reservation is charged to: the element site is
   reserved per comprehension, and the comment above these rows says the
   element used to be reserved ONCE, so a fix that moved the reservation
   without dividing the charge can put the whole comprehension's total on one
   element.
2. Compare with the arm64 twin's reservation for the same program (it builds),
   which is the control: the two backends must charge the same program the
   same way even though their budgets differ.
3. Quick test: `python3 test_formal_value_model.py` → the two rows green.
