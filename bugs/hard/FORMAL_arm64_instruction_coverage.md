SPLIT: FORMAL_arm64_instruction_coverage-part2, FORMAL_arm64_instruction_coverage-part3, FORMAL_arm64_instruction_coverage-part4 (part1, the Lean closure of the scalar-FP step-result lemmas, is fixed: the generated proof headers now `open IEEE754`, pinned by `TestRegister31::test_fp_scalar_block_closes_in_lean`)

# FORMAL: the scalar-FP step-table entries (70-79) had no right-hand side, so every block containing one was refused with a message that did not name it

**Status: Python side FIXED ON MASTER (`aca4f2bbf`); the regression pin is landed by the LAND/ADAPT decision on `work/fix-rescue-formal-arm64-instruction-coverage` (2026-12-09, cherry-pick `8cfafccf4` onto master `1a805c4d0`, extended to all ten entries). OPEN for the Lean closure check and the extend-option census.**

Measured 2026-12-09 on master `1a805c4d0` (before the pin) and on the landed branch (after), `tools/memslot.py --gb 8`:

- Named quick test, `python3 -m pytest -q test_formal_call_proof_gen.py -k "Register31 or StepOkDerivesFromStepResult or fp_scalar_class"`:
  before `1 failed, 19 passed, 287 deselected, 320 subtests passed`; after
  `1 failed, 20 passed, 287 deselected, 330 subtests passed`. The one failure in
  both runs is `TestStepOkDerivesFromStepResult` entry 35 (`svc`), which pins the
  old binder name `hx`. It is NOT this bug: the generator deliberately names the
  binder `svc_write_assumed`. Owned by the stale svc entry-35 pin, fixed in commit `0a94a8f6b`.
- The FP pin `TestRegister31.test_the_fp_scalar_class_is_spelled_as_the_model_is`
  passes (10 subtests, one per entry 70-79), and is non-vacuous: with the
  `SCVTF` (78) arm of `formal/arm64_proof_gen.py::_step_rhs` mutated from
  `scvtfBits` to `fcvtzsBits` it fails on the `scvtf d0, x1` subtest (re-verified
  2026-12-09; mutation reverted). `TestRegister31` as a whole: `12 passed,
  68 subtests passed`.

## What landed, and where

- `formal/arm64_proof_gen.py::_step_rhs` arms for entries 70-79 (the scalar-double
  FP class): master commit `aca4f2bbf` ("model step RHS for the scalar-double FP
  class"). Each arm is spelled with the model's own helpers (`arm64_reg_d`,
  `arm64_set_reg_d`, `faddBits`, ..., `fcmp_nzcv`, `scvtfBits`, `fcvtzsBits`).
  Before these arms, `_step_result_plan` dropped each word and `_gen_run_cert`
  refused the block with an `rhs is None` the refusal did not name.
- `test_formal_call_proof_gen.py::TestRegister31::test_the_fp_scalar_class_is_spelled_as_the_model_is`
  (this branch): assembles each of the ten FP words (entries 70-79, including
  `fsub`/`fmul`/`fdiv` added by the landing round), requires it to decode to its
  named entry, requires the full right-hand side, and requires every helper the
  generator emits to appear in the model's branch for that word. It is a
  regression pin on the landed arms, not a fail-before/pass-after pair: the
  fix it pins was already on master when it was written. It complements, and
  does not duplicate, `TestStepOkDerivesFromStepResult`'s scalar-double pin
  from `aca4f2bbf` (helper substring in the RHS plus the `exact` lemma name):
  this one pins the exact RHS spelling against the model's own branch text.

## Superseded from the earlier rescue branch (not carried over)

The branch `work/bug-formal-arm64-instruction-coverage-3` (tip `30f60e1a0`)
carried a copy of the FP arms, the SP-in-Rn expectation fixes, and the
shifted-register per-branch check. Master already has equivalent or newer
versions of all of them, so only the pin above was kept. The parser fix
(`2c0a49b0c`, bracket-default sub-stream EOF) and the memcap `phys_footprint`
change (`30f60e1a0`) on that branch are also already on master
(`Token("EOF", ...)` in `_parse_bracket_param_default`; `342c6c93c`).

## Remaining

1. **Lean closure of the FP step-RESULT lemmas is unverified.** The arms state
   `arm64_step s code = some (...)` for FP words in the model's spelling, but the
   proof closer has not been run against Lean for these words. Verify with the
   suite jobs `formal-call-proofgen` (cheap) and `formal` (the `formal/examples`
   corpus through Lean, `program` class, integrator's to run). A FP program that
   previously refused now produces a Lean file; if its step lemma does not close,
   that fails loudly in Lean.
2. **Other extend options of the extended-register class** (`uxtw`, `sxtw`,
   `sxtx`, `lsl` with option != 011, ...) are not modelled. Only UXTX is
   (`arm64_step` branches 86-88). `_unmodelled_instruction` names the rest, so the
   refusal is honest. Coverage gap, not a wrong answer. `lib/ProofLib.lean`'s
   `arm64_reg_or_sp` docstring points here for that census.
3. The 22 red tests recorded in the earlier round's measurement were not re-measured
   on master in this round; they are outside this bug's named test.

## Done when

- The named quick test above is green, which needs the `svc` pin fixed by
  the stale svc entry-35 pin fix, commit `0a94a8f6b`.
- Remaining 1 is closed by the integrator's `formal-call-proofgen` and `formal` runs.
- Remaining 2 is either modelled or written up as its own census.
