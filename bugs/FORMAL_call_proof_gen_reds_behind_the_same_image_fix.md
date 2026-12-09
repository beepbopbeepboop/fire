# FORMAL: `test_formal_call_proof_gen.py` has 23 reds that are not svc-exit defects

Status (2026-12-08, rescue of `FORMAL_svc_exit_handling_incomplete`): the svc-exit work is on master; this
branch ports the x16 census test and two generator fixes. After them, `test_formal_call_proof_gen.py` is
293 passed / 23 failed, down from 244 passed / 70 failed / 7 errors at master with the same worktree
(measured with the pre-change `formal/arm64_proof_gen.py` swapped in for one run). None of the 23 is a
regression: every one of them also fails at base. Each one needs its own triage; they are listed here so
they are not mistaken for svc-exit reds.

## The 23 (all fail at base too)

- `TestGuardedValueIdentity::test_triple_normal_path_value_checks_with_no_sorry`
- `TestCallProofs::test_a_callee_that_calls_out_of_the_image_is_not_called_recursion`
- `TestFunctionValueCallIsRefusedNotCertified::test_refused_with_proof_and_one_blr_without`
- `TestAModelRefusalIsABuildRefusalNotATraceback` (3 tests: the message carries the generator's sentence; says
  the image is not what refused; is a build error, not a bare exception)
- `TestCfgLeafCensus::test_the_registry_is_exactly_the_pinned_seventeen`
- `TestTheZeroDivisorGuardIsAFalseGoal` (3 tests: `test_a_literal_divisor_RESTORES_the_classs_subject`,
  `test_literal_divisor_proof_produces_correct_proof`, `test_the_symbolic_divisor_fixture_still_has_its_subject`)
- `TestTheZeroDivisorGuardAgainstLean::test_the_residual_is_the_same_with_and_without_the_branch_fact`
- `TestTheDiv0FixtureHaltsAtTheCompilerTrap::test_the_fixture_emits_the_universal_with_the_trap_closure`
- `TestTheDivisionExamplesHaveNoProofToCheck::test_both_now_reach_the_universal_theorem`

The Div0 row is the one with a measured failure point. With the same-image fix in place the fixture now emits
the universal theorem, has no reachability substitution, and carries the `hnone_` halt fact. Its last
assertion, `all_goals (first | done | sorry)` in the tail, is absent: "0 not greater than or equal to 1: no
terminal value flow for the class above to trace". Next step: inspect the generated `symdiv_proof.lean` tail
for the trap closure and find where the terminal admit used to be emitted.

## Next step for the rest

Run `python3 -m pytest -q test_formal_call_proof_gen.py` in a worktree at master, take the failure lines
(`E ` prefixed), group them by cause, and open one bug doc per cause. Do not pin these as `expect=` without a
reason per test.
