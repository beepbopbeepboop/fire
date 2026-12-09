# FORMAL: `TestStepOkDerivesFromStepResult.test_the_step_result_of_every_covered_word_is_still_emitted` is red on master — its `svc` row pins the old binder name

**Status: OPEN (measured 2026-12-09 at master `b4d917bd6`).** This is a
regression on master, not one of the pre-existing reds that the
call-proof-gen triage fixed (the unlinked-relocation slice, the unlinked-`BL`
recursion classification, and the narrow-parameter range binder on the
per-block condition fact).

## What I ran

    python3 tools/memslot.py --gb 8 --label verdict-current-master -- \
        python3 -m pytest -q test_formal_call_proof_gen.py \
        -k "Register31 or StepOkDerivesFromStepResult or fp_scalar_class"

Result on master: `1 failed, 19 passed, 287 deselected, 320 subtests passed`,
the one failure being

    SUBFAILED(entry=35)
    TestStepOkDerivesFromStepResult::test_the_step_result_of_every_covered_word_is_still_emitted
    AssertionError: 'hx : ¬ arm64_reg 16 s = 1' not found in
    'theorem syn_sr_0 (s : Arm64State) (h : s.pc = 4096)
        (svc_write_assumed : ¬ arm64_reg 16 s = 1) : ...'

The same test passes at `2d4d7aed6^` (`5d7bf71c1`), run the same way:
`1 passed, 305 deselected, 87 subtests passed`.

## Cause

Commit `2d4d7aed6` ("formal: port the svc x16 census; fix unlinked BL and
dynamic svc binder") changed `formal/arm64_proof_gen.py::_gen_step_result_lemmas`
so the hypothesis binder is named by provenance:

    _hyp = "hx" if x16 is not None else "svc_write_assumed"

A synthetic one-word `svc` has no preceding `movz`, so `x16 is None` and the
lemma is emitted with `(svc_write_assumed : ¬ arm64_reg 16 s = 1)`. The test's
entry-35 row still asserts the old unconditional `(hx : …)` binder and was not
updated in the same commit. Nothing about the step RHS or the model is wrong;
the pin is stale.

This matters beyond the one row: `formal-call-proofgen` is a registered suite
job (`tools/suite.py`) with no `expect=`, so master's gate is red on it.

## Exact next step

Update the entry-35 branch of `test_the_step_result_of_every_covered_word_is_still_emitted`
(`test_formal_call_proof_gen.py`, the `self.assertIn("hx : ¬ arm64_reg 16 s = 1", sr)`
assertion) to accept the binder the generator now names — the hypothesis TYPE is
what the row actually cares about, so assert

    "svc_write_assumed : ¬ arm64_reg 16 s = 1" in sr

(or assert the type alone, `"¬ arm64_reg 16 s = 1" in sr`, and separately that
the closer passes that same binder). Keep the existing `assertNotIn("step_ok",
...)` half. Add the static-x16 case (`x16` known, binder stays `hx`) if the row
is to cover both sides of the new branch. Re-run the command above; the whole
selection should be green, then run the `formal-call-proofgen` job.
