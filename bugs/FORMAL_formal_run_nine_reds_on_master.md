# formal-run: 9 reds on master, in five unrelated clusters

## Symptom, measured 2026-12-10 on master (4d275fc37)

    python3 tools/memslot.py --gb 8 --label x -- python3 test_formal_run.py
    formal run: PASS=1375 FAIL=9

`formal-run` is a registered, UNMARKED test and is in the `check` bucket, so
this is an undeclared red in the everyday gate. Every case below was re-run
individually against a pristine `git archive master` tree in a scratch
directory and fails there with the identical message, so none of it is caused
by any one worker's branch.

## The nine, by cluster

1. `float(<integer literal>)` refused (3 cases):
   `float_of_the_first_unrepresentable_integer`,
   `float_of_a_rounding_tie_rounds_up`, `float_of_a_negative_large_integer`.
   The build says `float(...) is not lowered on this path: a double, and every
   value on this path is one 64-bit INTEGER word.` These are the SCVTF/
   CVTSI2SD rounding cases; the emitter used to fold a literal operand.
2. `str_concat_refused`: arm64 BUILT `a[0] += "x"` where the test requires the
   identical-both-backends refusal `'+=' on two strings is refused`; the
   binary runs, so the refusal arm is not reached.
3. `gimple_runtime_sqlite_refused`: arm64 BUILT the call the test requires
   refused as "is an entry point of the gimple backend's C runtime".
4. Comprehension container refusals, wrong sentence (2 cases):
   `a_comprehension_whose_element_opens_a_container_is_refused`,
   `a_nested_comprehension_over_a_container_element_is_refused`. The needle is
   `the element \`[…]\` opens a container`; the actual sentence is the
   container-frame-budget one ("Build the containers in an explicit loop …").
   This is the SAME refusal family as the x86-64 frame-budget refusal of a
   3-element comprehension of container elements (`[[y] for y in ys]`), which
   `model.comprehension_element_is_relocatable` fixed by no longer relocating
   flat displays (the budget sentence refuses a program that should build).
5. Call-result / callee wording (2 cases):
   `constr_allow_a_callee_that_is_not_a_container` and
   `field_refuse_a_store_through_a_call_result`. The needles are about a
   `CallExpr` callee; the actual sentence is the struct-declaration one
   ("constructor whose declaration THIS IMAGE can see"), the same refusal
   family as the `make(41).n` field read off a call result (fixed in
   `formal/build.py::_rewrite_self_fields`, which read the call's field path
   as `...n` and never matched it).

## Next step

1. Treat these as five separate fixes; a fix for one does not move the others.
   Clusters 4 and 5 are wording/behaviour drift around the container-budget and
   struct-visibility refusals and should be taken with the two value-model
   filings named above, since both files assert on the same messages.
2. For each, run the single case first:
   `python3 test_formal_run.py <case-name>` (the harness takes case names as
   positional arguments), then the whole file.
3. Quick test: `python3 test_formal_run.py` → `FAIL=0`.
