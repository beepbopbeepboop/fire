# FORMAL: `test_formal_call_proof_gen.py` reds — triaged 2026-12-09; the stale-pin half is fixed, 4 entries remain behind 3 causes

Status (2026-12-09, this claim): the triage the previous Status asked for is DONE.
Measured on this tree (code-identical to master) with `lib/ProofLib.olean` built
— the olean matters: several Lean rows here SKIP without it and were invisible in
runs that predate `prooflib`'s first build. Baseline measured: **24 failed / 292
passed** (`python3 tools/memslot.py --gb 8 --label x -- python3 -m pytest -q
test_formal_call_proof_gen.py`).

Status (2026-12-09, round 2, planning): the three causes were measured one
more time and the mechanism of the arity-2 one is now pinned down, so the next
round can start on the fix instead of re-investigating.

- The two-parameter `omega` failure (`twoparams_proof.lean:3966`) is the
  overflow trap's `BL` in the arm64 walk. The `BL` is UNLINKED: its target is
  its own address (`entry == bl_pc`), so `_unfollowable_calls` classifies it
  opaque. `formal/arm64_proof_gen.py`'s `bl` arm (~line 12577) emits the
  `hgbl_N := go_exit_step … tgt=entry b_pc=bl_pc … (by omega)` step BEFORE the
  `ret in _trap` arm, so for `entry == bl_pc` it applies a lemma whose
  hypothesis `hne : tgt ≠ b_pc` is the literal `4294969272 ≠ 4294969272`.
  Only the unlinked case has this shape; the trap-stop arm's own `hnone` leaf
  comment ("the `BL`'s target decodes to a real instruction in the code slice")
  is describing this exact case.
- It is the SAME defect as `FORMAL_proof_code_slice_unlinked_relocations.md`
  (the slice carries pre-link bytes), not a separate omega problem. The doc
  `FORMAL_twoparams_frame_bound_omega.md` is updated to say so.
- The arity-1 premise is wrong: `def main(n: Int) -> Int: return n + 1`
  (`prove=True`) emits the same self-target `hgbl_5` (line 3909) and FAILS
  Lean at the same `omega` (measured with `test_formal_call_proof_gen._check_proof`,
  0 sorries, `FAIL`). The one-parameter corpus is not "carrying it by accident";
  it has the defect too, and the corpus tests that pass do so for another reason.
- The x86_64 twin of the arity-2 program has NO call step at all (its proof has
  no `hgbl`/`go_exit_step`, no `BL`-shaped walk), so the asymmetry is that x86
  never walks the trap call, not that it proves the same obligation.

Decision (for the next round): **Option A** from the proof-slice doc — feed the
generator the relocation-APPLIED code bytes. Reason: with the slice linked, an
external `BL`'s target is outside the slice and decodes to no word, so
`hne : tgt ≠ b_pc` is TRUE (the `entry != bl_pc` branch the walk already
assumes), and the existing trap-stop `hnone` argument is the one that was
meant to apply. Option B (suppress the theorem) would turn the arity-2 red into
a sorry-carrying file, which `TestEntryArity` forbids (it pins 0 sorries on
arm64), so it is not a fix for this test.

Implementation plan (for the next round; not yet done):
1. `formal/build.py` (`compile_formal`): find where the proof generator gets
   `code` and where the link layout (image base, `info["str_addrs"]`, the
   runtime symbol addresses) is decided; the relocation values must come from
   the SAME layout the linker is given (`-Wl,0x100400000` for `__DATA`, the
   text base), not re-derived. Measure first: dump the pre-link slice bytes of
   `main` in `twoparams` and the linked image's bytes at the same offsets, and
   check that the `BL` displacement and the `ADRP`/`ADD` pairs agree after
   applying the relocations to the pre-link bytes.
2. `formal/arm64_proof_gen.py`: the `bl` arm (~12577) must still be able to
   refuse a self-target `BL` by name if one survives relocation (an
   unresolved external the layout cannot name); keep the `entry != bl_pc`
   guard as the one rule, and state it in the `_unfollowable_calls` comment.
3. Re-measure `print1` (arm64), `return_literal` (both backends), the
   two-parameter and one-parameter `n+1` programs through `_check_proof`.
   Expected: the one-parameter and two-parameter files typecheck with the
   trap-stop `hnone` leaves as the only holes that the existing test contract
   already allows; if a `hnone` leaf now shows up as a `sorry` on arm64, that
   is the trust boundary the design names and the test must be updated to
   say so (not silently widened).
4. Quick tests to run on the change: `test_formal_call_proof_gen.py::TestEntryArity`,
   `TestStringValueInTheModel`, `TestExternCallTheRunDoesNotReach`,
   and the `ProofLib`-free unit pins in the same file (they must stay green).

Still open and NOT attempted this round: the narrow-cond `bv_decide` doc
(`FORMAL_narrow_cond_lemma_bv_decide_abstraction.md`) is a separate ProofLib
closer problem; nothing measured here changes its next step.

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