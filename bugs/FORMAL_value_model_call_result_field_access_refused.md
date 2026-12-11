# formal-value-model: `make(41).n` refused as a constructor whose declaration the image cannot see

## Symptom, measured 2026-12-10 on master (4d275fc37)

    python3 tools/memslot.py --gb 8 --label x -- python3 test_formal_value_model.py
      FAIL  a_call_result_field_access_direct:
            --backend=arm64 refused: constructor whose declaration THIS IMAGE
            can see (`x = S()`): an `import` brings the declaration with it, ...
      FAIL  a_call_result_field_access_direct_chained: (same refusal)
      FAIL  a_call_result_field_access_from_module_func:  (same refusal)
    formal value model: PASS=142 FAIL=9

The three programs are one shape: a struct declared in the same file, a module
function that returns `Box(k)`, and a field read straight off the call result
(`printf("d=%d", make(41).n)`). CPython answers `d=41`; arm64 refuses because
it cannot see the `Box` declaration for the constructor inside `make`.

The control beside them, `a_call_result_bound_to_a_local_reads_its_sole_field`,
which calls the SAME `make`, PASSES — so the declaration is visible on the
binding path and lost on the direct field-read path.

`formal-value-model` is a registered, UNMARKED test (`tools/suite.py`), so this
is an undeclared red in a gated job.

## Not caused by

Measured identically against a pristine `git archive master` tree extracted to
a scratch directory (142 PASS / 9 FAIL, the same nine rows), so it is NOT
caused by the 2026-12-10 landing of
`bug-formal-builtin-refusal-wording-drift-2`. The other six reds in the same
run are two separate filings (module-level store printing twice, and a
comprehension whose element builds a container).

## Next step

1. Reproduce with the minimal program from
   `a_call_result_field_access_direct`; the refusal sentence is generated at
   `formal/model/module.py:6298` ("constructor whose declaration THIS IMAGE
   can see").
2. Instrument the `structs_by_name` passed to the `make` body's constructor
   call: the field-read path (`MemberExpr` over `CallExpr`) is what differs
   from the passing local-binding control, so compare the two callers of the
   constructor classification rather than the struct table itself.
3. Quick test: `python3 test_formal_value_model.py` → the three rows green.
