# FORMAL arm64: Lean-close the scalar-double FP step-result lemmas

Part 1 of bugs/hard/FORMAL_arm64_instruction_coverage.md (see its SPLIT line).
Independent of parts 2-4.

## Goal

The scalar-double FP step-table entries 70-79 (fcmp, fadd, fsub, fmul, fdiv and
the scvtf / fcvtzs conversions) have right-hand sides in
`formal/arm64_proof_gen.py::_step_rhs`, landed on master in `aca4f2bbf`. The
right-hand sides are pinned by text, but the proof closer has never been run
against them in Lean. This part runs one FP word through the real pipeline and
makes its step-result lemma close. If it does not close, fix the spelling in
`_step_rhs` (or the helper it uses), not the test.

## Acceptance

- A one-word FP block (`fadd d0, d1, d2` followed by the block's return) run
  through the formal pipeline emits a Lean file whose step-result lemma for
  that word is stated and closes under `lean` against ProofLib: no `sorry`,
  no `admit`, no Lean error.
- If it does not close, the failure is a Lean error naming the step lemma for
  `fadd`, not a generic refusal, and the fix is in `_step_rhs` or the helper.

## Done when

New test `test_formal_call_proof_gen.py::TestRegister31::test_fp_scalar_block_closes_in_lean`
(added by this part), run with:

    python3 tools/memslot.py --gb 8 --label formal-fp-lean -- python3 -m pytest -q test_formal_call_proof_gen.py -k test_fp_scalar_block_closes_in_lean

Cost: this runs `lean` and needs ProofLib (`formal/lean.py::ensure_library`,
about 80 s cold, 27 MB olean). If the cold build makes it too slow for the fast
tier, keep the Lean run and reduce the block to the one word; do not replace the
Lean run with a text check, because the text check is what already exists
(`test_the_fp_scalar_class_is_spelled_as_the_model_is`).

Pointers: `formal/arm64_proof_gen.py::_step_result_plan`, `_gen_run_cert`,
`_step_rhs`; `formal/lean.py::ensure_library`.
