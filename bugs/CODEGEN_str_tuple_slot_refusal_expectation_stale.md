# CODEGEN: the str-tuple-slot refusal test is stale — the program now compiles CORRECT

Found 2026-12-24 in the `CODEGEN_float_results_of_a_key` round, running the
existing test files that cover the touched code. NOT caused by that round's
change: the failure is identical on a clean tree at 9f58f1295 (the round's
patch was reverse-applied and the test re-run).

`test_codegen_tuple_slot_scalar_beside_list.py` is registered in
`tools/suite.py` as `reg-codegen-tuple-slot-scalar-beside-list` (line 5828)
with NO `expect=` marker, so the gate carries it as a test that must pass —
and it is red on master:

    python3 test_codegen_tuple_slot_scalar_beside_list.py
    -> AssertionError: a_str_in_a_tuple_slot_beside_a_list_refuses [single-TU]:
       compiled, so the binary would read the scalar slot as a list (SIGSEGV)

Per-function (`.tmp` probe, same tree):

- `test_a_str_in_a_tuple_slot_beside_a_list_refuses` FAILS — the program
  compiles instead of raising the mixed-parameter RuntimeError.
- `test_a_number_in_a_tuple_slot_beside_a_list_refuses` PASSES (refuses).
- `test_a_container_in_a_tuple_slot_is_still_exempt` PASSES (compiles).

## The str case is no longer a hazard — the test's expectation is stale

The test pins the 2026-era fix for `bug:CODEGEN_str_in_tuple_slot_refusal_beside_list`
(doc deleted with its fix): `s, n = pair()` with `pair` returning `("de", 1)`,
then `each(s)` beside `each([4, 5])` — the str slot used to be read as a list
header and SIGSEGV, so the compile REFUSED the module (source fallback).

Measured now: the same program compiles in single-TU and the binary is
CORRECT — built through `run_per_file` (the `test_codegen_imported_method_none_return`
harness), it prints `d\ne\n4\n5\n`, byte-identical to CPython on the same
text (a valid program: `for x in "de"` yields the characters). The runtime's
kind-neutral iteration dispatch (`_gmh_demote_unproven_iteration_lists`'
"every other iteration-only parameter becomes the kind-neutral word, which
the loop lowers to the runtime dispatch") covers the str shape, so the
refusal is no longer what makes the program right — compiling it is.

The number case still refuses, and it SHOULD: `each(7)` is a TypeError in
CPython too (measured — the CPython oracle itself exits 1 with
`TypeError: 'int' object is not iterable`), so the conservative refusal is
the honest answer there. The two cases are not a consistency pair; only the
str one changed status.

## Next step

Decide the test's str case, then land it in one commit:

1. Preferred (matches the measured truth): move `STR_SLOT_BESIDE_LIST` out of
   `_assert_refused_for_the_mixed_parameter` into a compiles-and-matches-CPython
   assertion — build+run it through `run_per_file` (as
   `test_codegen_float_function_value.py` does) instead of the pipeline-only
   `_run_pipeline`, for BOTH modes in `MODES` (link-mode was not measured
   here; the failure aborts at single-TU first). Keep the number case as the
   refusal pin and the container case as the exemption control.
2. Alternative (only if the owner wants refusal consistency over a correct
   binary): find where the str observation stopped reaching
   `_gmh_refuse_mixed_container_params` — `_gmh_element_is_scalar`
   (module_gen.py:16803) still accepts `StringLiteral`, so the gap is
   downstream of it (`_gmh_is_noncontainer_arg` :16481, the
   `_gmh_demote_unproven_iteration_lists` kind-neutral demotion :16842) —
   and restore the refusal. This trades a correct compiled binary for a
   source fallback; it is the worse outcome unless the demotion is itself
   unsound somewhere the str case exposes.

Either way the registered test must stop being red: it has no `expect=`
marker, so today the gate reports it as a failure on every run.