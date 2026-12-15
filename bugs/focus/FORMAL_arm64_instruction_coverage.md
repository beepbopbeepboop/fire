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

## PARKED 2026-12-13 (owner directive) — cold-resume state

This round was parked mid-flight by owner directive 2026-12-13. The work
below is committed on the worker branch and will be landed to master
as-is; the task resumes later from this section. Nothing here is verified
beyond what the evidence list states.

**Identity.** Claim `a20ba-formal-arm64-instructi` (registered by the
parent via `tools/control.py` for 24h; NOT released by this worker).
Branch `work/a20ba-formal-arm64-instructi` (the claim's private worktree),
based on master `b6bfa319f`.

**Commits on the branch.**

- `b6bfa319f` — master base (merge of master into integ) as branched.
- `24a119ba0` — CHECKPOINT: "FORMAL arm64 extended-register: model
  32-bit forms (rows 95-103) + work_step lemmas 86-103". The entire
  implementation round in four files (see "What landed").
- The park commit carrying this move/amendment (bugs/hard -> bugs/xhard);
  its hash is the commit that adds this section.

**What landed (commit `24a119ba0`).**

- `lib/ProofLib.lean`: `arm64_subs_flags32` (32-bit NZCV at bit 31,
  inputs masked internally); nine 32-bit extended-register `arm64_step`
  branches appended after row 94 — UXTX rows 95-97 (mask `0xffe0e000`,
  unguarded imm3, mirroring 86-88), unsigned rows 98-100 and signed rows
  101-103 (mask `0xffe08000`, `if imm3 > 4 then none` guard); coverage
  note rewritten (all options modelled at both widths; only imm3>4
  non-UXTX refused).
- `lib/ProofLibSteps8.lean` (+1937 lines): `work_step_*_ext_*` lemmas for
  ALL extended rows 86-103 (18 lemmas; the class previously had none and
  took the discriminator fallback). Guarded rows carry
  `(himm : imm3 ≤ 4)`; proofs follow the shard pattern
  (`hne_*` facts by `bv_decide`, `rw [if_neg ..., if_pos h]`, then for
  guarded rows `dsimp only; rw [if_neg (by omega ...)]`).
- `formal/arm64_proof_gen.py`: `_STEP_CONDS` rows 95-103;
  `_EXT_UNSIGNED_ROWS`/`_EXT_SIGNED_ROWS` extended, `_EXT_GUARDED_ROWS`
  added; `_step_rhs` arms for 95-103 (32-bit truncation `&&& 0xffffffff`,
  `arm64_subs_flags32`) and unsigned 89-91 unified on the model's
  `arm64_ext_unsigned` spelling (was inline masks — a duplicate decoder);
  `_step_rhs_generic` arms 86-103 (statement-shaped `(if rd = 31 then
  some {s with sp} else some (arm64_set_reg ...))`); `_WORK_STEP` rows
  86-103; run-cert closer discharges `himm` with `(by decide)` on graded
  rows; `_regs_written` sets gained 95-103 rows (97/100/103 flags set,
  95/96/98/99/101/102 write Rd); `_unmodelled_instruction` census arm
  rewritten (both widths modelled; refusal now only for imm3>4 non-UXTX,
  naming width/option/imm3).
- `test_formal_call_proof_gen.py`: deleted the shadowed duplicate
  `test_sp_in_rn_refusals_decode_the_words_own_fields` (second copy in
  the same class shadowed the first; the surviving copy was rewritten as
  `test_32bit_extended_words_decode_and_name_their_fields`);
  `test_the_sp_encodings_are_named_rather_than_left_unnamed` tail updated
  (32-bit words modelled, row 101); unsigned pin updated to
  `arm64_ext_unsigned` spelling; census test rewritten (all 16
  (sf,option) pairs claimed at imm3=0; imm3=5 refused by name except
  UXTX); new `test_extend_32bit_options_are_modelled`; new
  `test_the_extended_register_class_is_modelled_not_merely_claimed`
  (rows 86-103 StepOk pin, mirroring the FP one); new
  `test_extended_register_block_closes_in_lean` (19-word probe incl.
  ret, mirrors `test_fp_scalar_block_closes_in_lean`).

**Measured evidence.**

- BASELINE (pre-edit, master HEAD): named quick test GREEN —
  `python3 -m pytest -q test_formal_call_proof_gen.py -k "Register31 or
  StepOkDerivesFromStepResult or fp_scalar_class"` under
  `tools/memslot.py --gb 8`: `24 passed, 1 skipped, 538 subtests passed`,
  exit 0. This includes the FP Lean probe, so Remaining-1's FP half is
  verified (the `svc` entry-35 pin landed upstream in `0a94a8f6b`).
- HARDWARE PROBE (Apple Silicon, native asm execution, 2026-12-12; probe
  sources were ephemeral scratch files, not committed — the measured
  outcomes are recorded in the `ProofLib.lean` branch comments):
  32-bit extended ADD/SUB/SUBS read `Rn=31` as SP (sp=0x… sentinel
  appeared in results/flags), write `Rd=31` to SP with the
  32-bit-truncated zero-extended result (0xFFFFFFFF+1 -> sp=0), SUBS
  flag outcomes match `arm64_subs_flags32` (0x80000000-1 => C|V; 0-1 =>
  N; equal => Z|C; 0-(sxtb 0xff) => res 1, no flags), extend-then-shift-
  then-truncate confirmed for sxtb#4/sxtw#2/sxtx#1 cases. clang's
  assembler refuses `w31` spellings of these forms (words built by hand
  for the probes, and in the new tests).
- PYTHON SIDE (post-edit, ad-hoc script, not committed): all 18 rows
  decode to themselves, `_step_rhs`/`_step_rhs_generic` non-None,
  imm3=5 non-UXTX refused naming width/option/imm3 at both widths,
  16/16 (sf,option) modelled at imm3=0, generated lemma text contains
  `exact work_step_<lemma> ... (by decide)` for guarded rows,
  `check_step_conds` silent (model/table sets equal at 104 entries).
- LEAN: `lib/ProofLib.olean` in the worktree IS current with the edited
  `ProofLib.lean` (`#check arm64_subs_flags32` passes against it;
  olean is gitignored build output, not committed).
  `lib/ProofLibSteps8.lean` does NOT compile yet — see Blockers.

**Blockers / unverified caveats.**

1. **Shard-8 elaboration errors (the main blocker).** Direct compile
   `LEAN_PATH=$PWD/lib lean -o lib/ProofLibSteps8.olean
   lib/ProofLibSteps8.lean` under memslot-8g exited 1 (memcap peak
   4.0 GB — a genuine elaboration failure, not RESOURCE). Only the tail
   of the output was captured; it showed an unsolved-goal mismatch in a
   SUBS32 lemma (goal RHS involving
   `arm64_ext_signed ... <<< ... &&& 4294967295` structure-unfolded vs
   `some (sorry ())` error term). Exact locus unknown. Prime suspects:
   the `dsimp only; rw [if_neg (by omega ...)]` guard handling (zeta may
   not fire as assumed), or statement parenthesization for the
   truncated SUBS32 forms. RESUME STEP 1: recompile shard 8 capturing
   the FIRST errors (head, not tail), fix lemma statements/proofs only
   (statements are generated; the generator script was ephemeral scratch,
   not committed — rewrite/adapt one rather than hand-editing 18 lemmas
   piecemeal, or hand-fix with the statement templates in the commit diff).
2. **Suite `prooflib` impractical while the gate lane runs.** The bare
   `tools/suite.py prooflib` run sat 13.7h in the memslot FIFO queue
   behind the integrator's `suite.py gate` (no lean child ever spawned);
   killed by exact pid (96829/96822/96830, this worker's own tree).
   Wrapping suite in an outer memslot-8g memcap kills the parallel
   shard build (RESOURCE at 8.0 GB / 13 procs). Use direct `lean`
   compiles for iteration; let the integrator's gate build the library.
3. **Censuses not re-pinned.** Adding 18 theorems and ~1800 `bv_decide`
   sites to shard 8 moves the pinned tables in `test_formal_admitted.py`
   (`ProofLibSteps8` decide-site row `(0,0,247,247)` and
   `AXIOM_CLOSURE` row `(6,5,0,0,1,0)`) and
   `test_formal_axiom_closure_pinned.py` (same rows). Re-measure by
   running those tests after the library builds and update the numbers
   with a dated note (the tables' own comments describe the protocol);
   check `test_formal_axioms.py` group census too.
4. **New tests never run.** `test_extend_32bit_options_are_modelled`
   (incl. assembler spellings `add w0, w1, w2, sxtx/uxtx` and the
   built-word imm3=5..7 UXTX path), the rewritten census test, and
   `test_extended_register_block_closes_in_lean` are unexecuted. Also
   confirm nothing referenced the deleted shadowed test by name.
5. **Remaining-1 formal half.** `formal-call-proofgen` (cheap) not run
   post-edit; heavy `formal` job remains the integrator's per the
   original Done-when.

**Exact remaining steps on resume (in order).**

1. Recompile `lib/ProofLibSteps8.lean`, capture first errors, fix the
   lemma proofs/statements (commit `24a119ba0` has the full text).
2. Run the named quick test (command above) — must be green incl. the
   new extended Lean probe (needs library built; `suite.py
   formal-call-proofgen` builds deps itself when the machine is free).
3. Re-pin axiom/decide censuses (item 3 above) from measured runs.
4. Run `tools/suite.py formal-call-proofgen` to exit 0.
5. On green: delete this doc, run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean, and
   regenerate the index (`python3 tools/formal_doc_index.py --write`)
   in the same commit. (Park directive forbade touching those now.)
6. Integrator: heavy `formal` suite job.

## Status 2026-12-13 (xhard resume, a20n78) — REAL PARTIAL, Lean side not fully closed

Branch `work/a20n78-formal-arm64-instruction-cover` on master `0577602f8`
(the checkpoint `24a119ba0` is already an ancestor via the landall-xhard2
merge `7fffa8e1e`, so the broken shard-8 text is on master). Move commit
`cdf00545d` (this doc xhard->hard, alone). Fix commit: this commit.

**First errors captured (head of log, not tail).** A scratch file with five
representative ext lemmas compiled under `tools/memslot.py --gb 8`
(peak 2.4 GB, exit 1) produced exactly three errors, all `bv_decide`
counterexamples at opt=3, imm3=7, on the same-op UXTX `hne_*` fact of
`work_step_subs_ext_uxt` (hne_88), `work_step_add_ext_uxt32` (hne_95) and
`work_step_subs_ext_uxt32` (hne_97). Root cause, verified by the
counterexample words: the unsigned rows' mask (`0xffe08000`, bit 15 clear,
option bits 13-14 free) also matches option=011 words, which the model
claims at the same-op UXTX branch (86-88/95-97) *before* reaching them —
so those six lemmas (89-91, 98-100) were **false as stated**, not merely
unproven. No other errors: the SUBS32 parenthesization (below) and the
guarded `dsimp only; rw [if_neg (by omega ...)]` pattern both elaborated.

**What landed in this commit.**

- `lib/ProofLibSteps8.lean`: (a) the three SUBS32 statements (97/100/103)
  had `&&& 0xffffffff` binding to the whole `arm64_set_reg` application
  (masking an `Arm64State` — application binds tighter than `&&&`); the
  mask now sits inside the value's parens, matching the model.
  (b) The six unsigned lemmas (89-91, 98-100) gain a `huxtx` hypothesis
  excluding the same-op UXTX predecessor; the corresponding `have` is
  deleted and the rw chain uses `if_neg huxtx`.
- `formal/arm64_proof_gen.py`: `_step_rhs_generic._ext_rhs` had the same
  misplaced truncation for all 95-103 rows (mask appended after the
  value's closing paren); now spelled `((a op b) &&& 0xffffffff)` as
  `_step_rhs` already did. The step-result closer discharges `huxtx`
  with a second `(by decide)` on unsigned rows (`_EXT_UNSIGNED_ROWS`);
  `_WORK_STEP` comment updated.
- `test_formal_call_proof_gen.py`: depth pin (in
  `test_the_extended_register_class_is_modelled_not_merely_claimed`) that
  every `0xffffffff` mask in the generic RHS sits at paren depth >= 2,
  and closer pins (`hw (by decide) (by decide)` on unsigned rows,
  exactly one on signed rows, none on UXTX rows).
- Text census re-pinned from measurement: `ProofLibSteps8` bv_decide
  sites 247 -> **1924** in `test_formal_admitted.py::LIBRARY_TRUST`
  (the checkpoint landed without re-pinning; +1677 net arrivals, six
  former facts now hypotheses), and `FORMAL.md` §7 row 10 total
  2650 -> **4327**, remaining 2583 -> **4260**, replaced stays 67
  (arrivals-in-total protocol, cf. the +833 precedent in that file).

**Measured evidence.**

- SCRATCH LEAN (memslot gb8, `LEAN_PATH=lib`, direct `lean -o`):
  round 1 (86, 91, 98, 97, 100): exit 1, exactly the three opt=3
  counterexamples above, peak 2.4 GB. Round 2 (89, 91, 92, 95, 98, 100 —
  every shape class, incl. all three formerly failing): **exit 0**,
  peak 2.9 GB. Round 1 also passed 86 and 97. Untested by Lean so far:
  87, 88, 90, 93, 94, 96, 99, 101-103 (10 lemmas, each an exact template
  twin of a tested class; hne lists statically verified against the
  model's branch order and rw chains complete in all 18).
- PYTHON named quick test (probes excluded — they need the full library,
  which does not build in this worktree yet):
  `pytest -q test_formal_call_proof_gen.py -k "(Register31 or
  StepOkDerivesFromStepResult or fp_scalar_class) and not closes_in_lean"`
  -> **26 passed, 758 subtests passed**. (Baseline in PARKED was 24
  passed/1 skipped with the FP probe running; here both `closes_in_lean`
  probes are excluded, not passed.)
- CENSUS text tests: `test_the_library_trust_counts_are_pinned`,
  `test_the_replaced_native_decide_count_is_what_it_claims`,
  `test_the_census_is_attributed_to_theorems_not_only_to_lines`,
  `test_the_formal_md_inventory_agrees` -> **4 passed**.
  `test_formal_axiom_closure_pinned` -> 1 passed (pin-equality only;
  `AXIOM_CLOSURE` itself deliberately NOT re-pinned — see below).
- Static: every ext lemma's `hne_*` list equals the model's preceding
  branch conditions in order (modulo numeral spelling); the deleted
  shadowed test name is referenced nowhere.

**Remaining (exact steps, in order).**

1. Full shard compile: `tools/suite.py prooflib` (gb24/module class) or
   direct `lean -o lib/ProofLibSteps8.olean lib/ProofLibSteps8.lean`
   under memslot gb8-24 — must exit 0 over all 18 ext lemmas plus the
   pre-existing shard lemmas. (This worktree's `lib/*.olean` are copies
   of the a20ba worker's, same source hashes; gitignored, not committed.)
2. Named quick test WITH probes: the PARKED command without the
   `closes_in_lean` exclusion must be green incl.
   `test_extended_register_block_closes_in_lean` and the FP probe.
3. `AXIOM_CLOSURE["ProofLibSteps8"]` re-pin from a `#print axioms`
   measurement over the built olean (`test_formal_axiom_closure_pinned`
   mirrors it). Prediction to verify, NOT pinned: asked 6->24,
   reaches 5->23 (18 new bv_decide-proved theorems), rest unchanged.
   `test_formal_axioms.py` group census likewise.
4. `python3 tools/suite.py formal-call-proofgen` to exit 0.
5. On green: delete this doc, `python3 tools/dangling_doc_refs.py
   --ratchet` clean, regenerate index — same commit.
6. Integrator: heavy `formal` suite job.

Formal-only touches: no stdlib compile owed.

## Status 2026-12-14 (a20n405) — REAL PARTIAL: steps 1-3 green, step 4 blocked

Branch `work/a20n405-formal-arm64-instruction-cover` on master `5a8d60459`;
this commit is the fix commit. SPLIT children part2/part3/part4 named in the
header do not exist as files (checked `ls bugs/focus`); work stayed inside
this doc's scope.

**Step 1 green (fresh elaboration).** Direct
`lean -o lib/ProofLibSteps8.olean lib/ProofLibSteps8.lean` under
`tools/memslot.py --gb 24` exited 0 over the full shard (the 18
`work_step_*_ext_*` lemmas included), memcap peak 7.1 GB; the only diagnostics
were two pre-existing unused-simp-arg warnings in the cbz/cbnz lemmas. (An
earlier attempt wrapped `tools/suite.py prooflib` in an outer memslot: the
suite then queued for its own 24 GB admission behind the outer reservation
and was killed at the outer 60 min limit with peak 0.0 GB — do not wrap
suite jobs in an outer memslot; the suite admits internally. The unwrapped
`tools/suite.py prooflib` then PASSED: CAS copies for every module, the
freshly elaborated Steps8 olean retained by pre-stamp acceptance, 19 oleans.)

**Step 2 green.** Named quick test WITH probes under memslot gb8:
`28 passed, 758 subtests passed`; both probes by name
(`-k closes_in_lean`): `2 passed` —
`test_extended_register_block_closes_in_lean` and
`test_fp_scalar_block_closes_in_lean`, no exclusion, no skips.

**Step 3 green (measured, not guessed).** `theorem_axiom_census` over
ProofLibSteps8: asked 24/24 answered, tuple `(24, 23, 0, 0, 1, 0)` —
reaches are the 18 ext lemmas plus the 5 pre-existing, `closure_only` is
still `cbnz_not_taken`. `AXIOM_CLOSURE["ProofLibSteps8"]` re-pinned from
`(6, 5, 0, 0, 1, 0)` in `test_formal_admitted.py` (prose totals corrected:
817 asked summed, 122 reaches) and `test_formal_axiom_closure_pinned.py`.
`test_formal_axioms.py` full census PASS (1110 declarations asked, 4259
generated axioms for 4260 counted sites).

**Ext-census tests fixed (this commit).** Seven failures in
`TestExtendOptionCensus` / `TestExtendRefusalNamesTheOption` were stale
expectations from before checkpoint `24a119ba0`: they demanded refusal for
spellings rows 95-103 now model. Updated to the modelled rows (32-bit UXTX
95-97, 32-bit signed 101-103 at imm3=1, hand-built imm3=5 refusals since
clang rejects those spellings), refusal cases moved to the still-unmodelled
ADDS extended class, width pinned by the message's field suffix, and the
then-unused `_assert_refused` helper removed. The three classes pass
(8 passed); combined with the step-2 set: 34 passed, 763 subtests.

**Step 4 blocked.** `tools/suite.py formal-call-proofgen` timed out at its
1200 s job limit under machine saturation (holders ~90/96 GB): when killed
it was still progressing (180+ tests ok, deps passed in 1 s), so this is a
load/timeout verdict, not a hang finding. The partial transcript's 9 FAILs
were the 7 ext-census failures fixed above plus 2 pre-existing
`TestACallOnAnUntakenPathIsARefusalNotALeanError` failures: the generator
now emits a proof instead of refusing a call behind an untaken condition
(reproduced standalone in ~1 s; locus `_reached_without_a_condition` in
`formal/arm64_proof_gen.py`). That refusal bug is outside this doc's scope
and needs its own lane; step 4 exit 0 needs it fixed and a machine with
headroom for the 1200 s job.

**Remaining, in order.** (1) Fix the untaken-path refusal (own bug).
(2) Re-run `tools/suite.py formal-call-proofgen` to exit 0. (3) On green:
delete this doc, ratchet clean, regenerate the index in the same commit —
repairing the citers: the OPEN_WORK generated row and its hand-written
arm64-work stem list, the `bugs/hard/README.md` row, and the
`test_doc_refs_ratchet_regress.py` pins that still read this doc at its old
`bugs/hard/` path. (4) Integrator heavy `formal` job (step 6, not this
lane's).
