# FORMAL: `test_formal_call_proof_gen.py` reds — triaged 2026-12-09; the stale-pin half is fixed, 4 entries remain behind 3 causes

Status (2026-12-09, this claim): the triage the previous Status asked for is DONE.
Measured on this tree (code-identical to master) with `lib/ProofLib.olean` built
— the olean matters: several Lean rows here SKIP without it and were invisible in
runs that predate `prooflib`'s first build. Baseline measured: **24 failed / 292
passed** (`python3 tools/memslot.py --gb 8 --label x -- python3 -m pytest -q
test_formal_call_proof_gen.py`).

## What landed this round (each named test was RED before, GREEN after)

Grouped by cause; the generator fixes are in `formal/arm64_proof_gen.py`, the
rest are test-side pins that had gone stale under deliberate generator changes:

1. **`_same_image_call_plan` called an UNLINKED `BL` a call back into the
   image** (the real generator bug): `_unfollowable_calls` has classified a
   `BL` whose target is its own address as `opaque` (the emitter leaves the
   relocation for the linker), but the plan's again/outside split re-derived
   the condition and missed the `tgt == pc` case — so a callee containing a
   `printf` was refused with "RECURSION", the false sentence the test exists
   to forbid. The rule is now ONE function, `_bl_is_same_image_call`, read by
   both sites. Tests:
   `TestCallProofs::test_a_callee_that_calls_out_of_the_image_is_not_called_recursion`
   and the new unit pin
   `TestCallProofs::test_an_unlinked_bl_in_the_callee_is_out_of_the_image_not_recursion`.
2. **`_overflow_normal_path` could not read the emitter's trap arm**: the
   overflow guard's taken edge is the HEAD of a linear diagnostic block falling
   through to the `BL` block and the `svc` tail, and `_trap_terminating` marks
   the tail and the `BL` block but not a linear fall-through head (widening it
   there would change what the universal walk EXPANDS — a different question).
   `_taken_edge_leads_to_a_trap` now asks the arm's own question. Test:
   `TestGuardedValueIdentity::test_triple_normal_path_value_checks_with_no_sorry`
   (its Lean value-identity probe passes with 0 sorries).  The same fix turns
   `test_formal_dylib.py::test_an_overflow_trapping_export_makes_no_termination_claim`
   green (measured: the `traps` export's guard taken edge was NOT in the old
   trap set, so that row's premise check — `path is not None and path[1]` —
   was failing on master too; the file runs as a script with its own `shared`
   setup, not under pytest).
3. **Stale pins under deliberate generator changes** (the generator moved; the
   test pinned the old spelling):
   - `hx` → `svc_write_assumed` (2d4d7aed6's dynamic-x16 rename):
     `TestStepOkDerivesFromStepResult::test_the_step_result_of_every_covered_word_is_still_emitted`.
   - CFG-leaf registry grew to 18 (`wp-walk-terminal`, 06b35f103's compositional
     walk): `TestCfgLeafCensus::test_the_registry_is_exactly_the_pinned_set`
     (renamed from `…_pinned_seventeen`; the generator's registry comment said
     "fifteen" and is corrected).
   - the walk-terminal leaf's tactic chain evolved (f69a4a9c2 gave it two
     `intro` alternatives), so the bare-string pin
     `all_goals (first | done | sorry)` went blind: the div0 classes now read
     the leaf by its REGISTRY TAG (the generator's own `cfg_leaf_census`), and
     the measurement class patches by site (`_with_traced_walk_terminal`).
     Tests: `TestTheZeroDivisorGuardIsAFalseGoal` (3),
     `TestTheZeroDivisorGuardAgainstLean` (3),
     `TestTheDiv0FixtureHaltsAtTheCompilerTrap::test_the_fixture_emits_the_universal_with_the_trap_closure`,
     `TestTheDivisionExamplesHaveNoProofToCheck::test_both_now_reach_the_universal_theorem`.
   - the BLR count scanned the LINKED image, which carries the runtime's own
     indirect calls (67 measured): the pin is now the program's own bytes
     (`r["code"]`, exactly one BLR — the function-value call).
     `TestFunctionValueCallIsRefusedNotCertified::test_refused_with_proof_and_one_blr_without`.
   - the float-model-gap reproducer is PROVED now (the model grew the float
     domain): `TestAModelRefusalIsABuildRefusalNotATraceback`'s fixture is a
     float local inside a `while`, measured to still refuse with the
     generator's own sentence and the `--no-prove` fact (3 tests).

## What remains (4 entries, 3 causes — each its own doc now)

- `bugs/FORMAL_proof_code_slice_unlinked_relocations.md` — the proof's code
  slice carries pre-link bytes, so every theorem comparing a machine-computed
  address against a published layout address is FALSE.
  `TestStringValueInTheModel::test_the_generated_proofs_typecheck_on_both_machines`
  (3 subtests) and
  `TestExternCallTheRunDoesNotReach::test_lean_accepts_both_probes_with_no_sorries`
  (print1).
- `bugs/FORMAL_narrow_cond_lemma_bv_decide_abstraction.md` — the B.cond
  condition lemma for a narrow typed parameter is not decidable as emitted
  (`bv_decide` abstracts `[3, t8s n]`, kernel rejects).
  `TestANarrowTypedParameterGetsItsRange::test_lean_accepts_the_three_examples`.
- `bugs/FORMAL_twoparams_frame_bound_omega.md` — the arm64 two-parameter
  proof's frame-bound obligation is false as emitted (`omega`, x86_64 passes).
  `TestEntryArity::test_lean_accepts_the_two_parameter_proof_on_both_backends`
  (arch='arm64').

None of the four is pinned as `expect=` — the previous Status's rule stands:
a reason per test, or a fix. The suite's own memory-table comment
(`tools/suite.py`, `formal-call-proofgen` row) quotes one of the fixed failure
strings ("the fixture generates no `q_compiles_correctly_universal` carrying
`all_goals (first | done | sorry)`"); that row's red count is stale for the
same reason this doc's was.

## Done when

- **This round's fixes** — the named tests above are the proof, and they are
  GREEN: measured with the whole file under memslot, 24 failed / 292 passed
  before → 6 failed / 306 passed after, and the 6 are exactly the three
  causes below (none of them a pin). The generator fixes carry a new
  regression pin,
  `TestCallProofs::test_an_unlinked_bl_in_the_callee_is_out_of_the_image_not_recursion`,
  measured RED under the pre-fix classification (monkeypatched back) and GREEN
  under the consolidated rule.
- **The remaining four entries** — the three docs' own tests green:
  `TestStringValueInTheModel::test_the_generated_proofs_typecheck_on_both_machines`,
  `TestExternCallTheRunDoesNotReach::test_lean_accepts_both_probes_with_no_sorries`,
  `TestANarrowTypedParameterGetsItsRange::test_lean_accepts_the_three_examples`,
  `TestEntryArity::test_lean_accepts_the_two_parameter_proof_on_both_backends`
  — and this doc deleted in the commit where the last of them passes.

## Next step

The three docs above own the remaining reds; each carries its measurement and
exact next step. This doc's triage mission is complete — delete it when the
last of the three causes lands, or when the swarm prefers the per-cause docs
as the only index (they are self-contained).