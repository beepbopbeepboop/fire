# formal-value-model: an arm64 module-level store prints its value TWICE

## Symptom, measured 2026-12-10 on master (4d275fc37)

    python3 tools/memslot.py --gb 8 --label x -- python3 test_formal_value_model.py
      FAIL  a_module_level_store_of_a_conditional_expression_is_the_arm_it_took:
            --backend=arm64 answered 'v=9v=9' exit=0 where CPython answers 'v=9' exit=0
      FAIL  a_module_level_store_of_arithmetic_over_a_conditional_expression:
            --backend=arm64 answered 'v=10v=10' exit=0 where CPython answers 'v=10' exit=0
      FAIL  a_module_level_store_of_an_extremum_is_the_select_it_is:
            --backend=arm64 answered 'v=9v=9' exit=0 where CPython answers 'v=9' exit=0
      FAIL  a_module_level_store_of_a_call_needs_the_slot_rather_than_a_fold:
            --backend=arm64 answered 'v=21v=21' exit=0 where CPython answers 'v=21' exit=0
    formal value model: PASS=142 FAIL=9

The x86-64 image for the same four programs prints the value ONCE; only the
arm64 image prints it twice. Exit status is 0 and nothing is on stderr, so the
only visible difference is the duplicated text.

`formal-value-model` is a registered, UNMARKED test (`tools/suite.py`), so this
is an undeclared red in a gated job.

## Not caused by

Measured identically against a pristine `git archive master` tree extracted to
a scratch directory (142 PASS / 9 FAIL, the same nine rows), so it is NOT
caused by the 2026-12-10 landing of
`bug-formal-builtin-refusal-wording-drift-2`; that landing adds two rows and
moves the total to 144 PASS without changing these four. The other five reds
in the same run are two separate filings (call-result field access, and a
comprehension whose element builds a container).

## Next step

1. Build the smallest of the four by hand:
   `var v = 9 if 1 else 0` at module level followed by `print("v=", v)` and
   diff the arm64 image's output against x86-64's. The store is emitted once
   but printed twice, so look for the module-init stub emitting the
   `print`/`printf` call AND the main function doing it again — or the store
   lowering emitting the print along with the store.
2. Compare `formal/arm64_codegen.py`'s module-level store path with
   `formal/x86_64_codegen.py`'s for the conditional-expression RHS: the x86-64
   twin is the control (it prints once).
3. Quick test: `python3 test_formal_value_model.py` → these four rows green.
   The row's expectation is CPython's own answer (`v=9`, `v=10`, `v=9`,
   `v=21`), computed in the harness, so a fix cannot pass by changing the
   constant.
