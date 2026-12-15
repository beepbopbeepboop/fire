SPLIT: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part1, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3 (part3 landed: part1 `2cd60b206` declared the per-arm `{S}_arm<k>_frame` lemmas, part2 `b1c903927` made the cont arm carries cite them, part3 `29925024b` removed the uncited `{S}_mem_frame` emission; the part3 doc is deleted with its verification on this tree)

# FORMAL: nested-walk frame carries are inline frame-step simps; name them per block (part 1 of 3)

Part of the split of the eval-eq bridge part2 doc (step 4's remainder after
rounds 11-15 landed the walk in 896c5aea9; that doc is deleted with its fix).
Part 2 (peak measurement + ceiling registration) depends on this part.

## Goal

Replace the inline frame-step simps in the nested walk with named per-block
carry lemmas declared once, so the kernel checks small lemma applications at
each arm instead of re-proving memory address disequalities inside every
continuation. Measured on this tree (generation only): the generated
`bigbody_proof.lean` (1 275 244 bytes, 17 468 lines) contains 11 copies of

    simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add,
      mem_read_after_write_u64, mem_read_after_write_u64_ne,
      mem_read_two_writes_same, ...]

all inside the `bigbody_cont_1`..`bigbody_cont_6` declarations and the
universal theorem. Round 13 measured Lean's 6144 MB ceiling firing at
`cont_1` + the theorem (peak 6.1 GB): the elaboration cost is these frame
steps, not the declaration sizes (`cont_1` is the smallest cont at
13 299 bytes). Round 14 names this frame-step simp as the shrink candidate.

## Acceptance

- Generated `bigbody_proof.lean` contains zero inline frame-step simps of the
  form above in the `*_cont_*` declarations and the universal theorem; each
  former site cites a top-level lemma declared once per block.
- Generated `bigbody_proof.lean` bytes do not grow past the baseline the
  worker re-measures on its base tree (1 275 244 bytes today).
- The other fixtures (`ifonly`, `elif3`, `condassign`) still generate, and
  the landed Done-when pin
  `TestBridgeSimpset.test_the_universal_proof_walks_blocks_once_not_per_leaf`
  still passes.
- Out of scope, by the landed design: shapes the walk planners decline
  (loops, calls, contracts, short-circuit branches, range-loop heads, svc
  assumptions, multi-arg entries) keep the DFS; `lib/Refine.lean`'s
  `walk_sound`/`block_refines` stubs are not needed (round 11: the walk emits
  `rec1_glue_gen`/`go_exit_step` applications) and must not be implemented
  here.

## Done when

New pin `TestBridgeSimpset.test_the_frame_carries_are_named_not_inline_simps`
in `test_formal_eval_eq_mojo_bridge.py` (added in this part). Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_frame_carries_are_named_not_inline_simps

Generation only (measured 0.3 GB / ~5 s for the bridge fixtures). It asserts
no `simp (disch := omega)` frame-step text remains in the `bigbody_cont_*`
or universal declarations and that each carry cites a declared lemma. Red on
today's generator (11 sites), green after.

## Notes

- Emitter sites: `_emit_nested_conts` and the nested theorem body in
  `formal/arm64_proof_gen.py` (find by name; line numbers drift). The x30
  carry is over the ret block's exit state under an opaque entry state, with
  `sp` (register 31) a per-merge literal making every address closed
  (round 11 design); the existing `{S}_frame_x{R}` facts cover condition
  registers only and do not cover the epilogue's x30-from-memory restore.
- Secondary verification for the worker's report (not the Done-when): the
  `seq2` nested-walk Lean witness
  `TestTheNestedMergeWalkTypechecks` under `tools/memslot.py --gb 8`.
  `bigbody`'s own Lean verdict stays the integrator's heavy run (part 2).
- If a site provably cannot be named, stop at PARTIAL with the measurement
  recorded; do not weaken the pin to match the inline simp.

## Status

### 2026-12-10 -- planning round (no generator change landed)

**Measurement (current tree, generation only, `formal/arm64_proof_gen.py`).**
`python3 tools/memslot.py --gb 8 -- python3` over `test_formal_eval_eq_mojo_bridge.PROGRAMS`
(0.2 GB peak, 4 files): `bigbody_proof.lean` = 1 275 244 bytes (baseline
confirmed), `ifonly`/`condassign`/`elif3` generate. The inline frame-step simp
(`simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add, ...]`) occurs
**11** times, all in the cont lemmas, **0** in `eval_eq_mojo` / its per-leaf
siblings:

- `bigbody_cont_6` (L16153): 1, the ret block's `hfr_{R_bi}` in
  `_ret_and_terminal` (`hfr` over the state `st`; emitter `_ret_and_terminal`,
  ~L16256-16261).
- `bigbody_cont_5..cont_1` (L16645, L16789, L16932, L17068, L17197): 2 each,
  one per arm, the `hfr` inside the `hx30_c` block of `_emit_cont_arm`
  (~L16429-16437).

**What each site actually proves.** The ret block's epilogue reads x30 as a
single memory word: `bigbody_b40_qT5` is `mem_read_u64 (qS5 st).mem
((qS5 st).sp + 8)` (the `ldp x29, x30` restore), and `qS6`/`qT6` only set pc.
So each site's `(S_qS6 E).x30 = (S_qS6 st).x30` reduces to: `E.sp = st.sp`
(no arm writes sp) and `E.mem` read at `sp+8` equals `st.mem` read at `sp+8`.
The `E` of an arm is a chain of per-block states (`{S}_b{bi}_qT{k}` over `st`,
or the `{ s_N with pc := ... }` form in the unfolded text), each block
contributing at most one store at an sp-relative literal address. The
disequalities `addr_store ≠ sp+8` are linear in the opaque sp, which is why
omega discharges them. The inline simp therefore re-derives, at every arm,
the same per-block mem-frame facts.

**Decision.** Name them per block. Land a top-level per-block lemma and cite
it, instead of re-simping at each site.

**Implementation plan.**

1. In `formal/arm64_proof_gen.py`, emit once per block `bi` of the walk
   (next to the existing per-block `{S}_b{bi}_eq` / `_adv` emitters) a lemma
   `{S}_b{bi}_mem_frame`: for an entry state `s` with `s.pc = <start_bi>` and
   the block's single store (if any) at address `A_bi`, and a read address
   `A` with `A ≠ A_bi` (omega-checkable over sp), `((post_bi s).mem read A) =
   (s.mem read A)`, and `(post_bi s).sp = s.sp`. Proof: the block's own
   `_eq`/`_adv` lemma plus `mem_read_after_write_u64_ne`. The statement is
   stated once per block, not once per arm.
2. Compose: replace the 11 inline sites with a chain of `rw`/`exact` of the
   per-block lemmas, in order along the arm chain (`_emit_chain_steps` already
   yields the block sequence). Sites to change: `_ret_and_terminal` `hfr_`
   (~L16256) and `_emit_cont_arm` `hx30_c`/`hfr` (~L16429-16437).
3. Keep the `x30` side condition and `hjump_` derivation unchanged; only the
   frame equality's proof changes.
4. Verify byte growth: `bigbody_proof.lean` should stay at or under
   1 275 244 bytes (per-block lemmas are emitted once each; the 11 simps go).
5. Secondary check: `TestTheNestedMergeWalkTypechecks` under
   `python3 tools/memslot.py --gb 8 -- python3 test_formal_eval_eq_mojo_bridge.py
   TestTheNestedMergeWalkTypechecks` (Lean, seq2 fixture). `bigbody`'s own
   Lean run stays the integrator's heavy job (part 2).

**Pin test (not committed in this round, to avoid a red test in the tree).**
Add to `TestBridgeSimpset` in `test_formal_eval_eq_mojo_bridge.py`:

    def test_the_frame_carries_are_named_not_inline_simps(self):
        text = _read(self.proofs["bigbody"])
        # For every `bigbody_cont_*` and the universal theorem (via
        # `_lemmas(text, "bigbody")` and `_theorem_block`): assert no
        # "simp (disch := omega) [UInt64.toNat_sub" remains, and that each
        # frame carry cites a declared `bigbody_b{bi}_mem_frame` lemma.

The pin currently fails with 11 occurrences; it is the red that step 2 must
turn green. Do not weaken it.

**Open decision for the next round (not a blocker).** Whether the per-block
lemma's read address is `sp+8` only, or the general `mem_read` for any
arm-written address. The walk's frame reads are `sp+8` and `sp+0` (x29/x30
restore). Recommended: state it for the two frame offsets the ret block
reads, since those are the only reads the carries need.

### 2026-12-10 -- second planning round (no generator change landed)

Step 1 of the plan was not started: the per-block carry needs each block's
store address, and that is not yet extracted anywhere. Located the exact
emitter sites so the next round starts here instead of re-searching.

- **Inline simp templates (2 literal sites, expanded 11 times in output):**
  `formal/arm64_proof_gen.py` `_ret_and_terminal` (`have hfr_{R_bi}`, the
  `simp (disch := omega)` at ~L16259) and `_emit_cont_arm` (`have hfr`, the
  `simp (disch := omega)` at ~L16434). Count of the literal in the source: 2.
- **Where the new lemma goes:** `_gen_block_walk_lemmas` (~L8190) already
  emits the per-block `{S}_adv` / `{S}_eq` pair; the planned `{S}_mem_frame`
  belongs there, called from the per-block loop at ~L12690.
- **Where the block's store addresses come from:** `exit_expr` is the block
  run's exit state term over `st`, built by `_gen_run_cert` (`cert_exit`,
  ~L7763). Its `mem` component is the chain of `mem_write`s the block made;
  the carry's disequality `store_addr ≠ sp + 8` must be read off that term
  (or from the block's `words`, which `_gen_run_cert` already decodes). That
  extraction is the first thing to write in the next round.
- **Next round, concretely:** (1) add a helper that returns the block's
  literal store offsets from `words`; (2) emit `{S}_mem_frame` in
  `_gen_block_walk_lemmas`; (3) replace the two `hfr` simps with a `rw`
  chain of those lemmas in chain order; (4) add the pin from the plan above
  and run it (generation only), then the secondary Lean check.

### 2026-12-10 -- partial: per-block `{S}_mem_frame` lemma landed (step 1; sites not yet changed)

**Landed (formal/arm64_proof_gen.py).** `_gen_block_walk_lemmas` now takes
`frame_defs` and, when the block's net `sp` shift is zero
(`_reduced_sp_num(run_pcs, words) == 0`), emits beside `_adv`/`_eq`:

    theorem {S}_mem_frame (st : Arm64State) :
        (exit).sp = st.sp ∧
        mem_read_u64 (exit).mem st.sp.toNat = mem_read_u64 st.mem st.sp.toNat ∧
        mem_read_u64 (exit).mem (st.sp + 8).toNat = mem_read_u64 st.mem (st.sp + 8).toNat

proved by `simp only` on the block's defs then `refine ⟨?_,?_,?_⟩ <;> simp
(disch := omega)` with the same memory-frame simp set the sites use. It is
generic in `st`, so it is declared once per block, not once per arm. The
`svc` binder is threaded as for `_adv`.

**Measured.**
- `seq2` (`TestTheNestedMergeWalkTypechecks`, Lean, 8 GB cap): PASSES with
  the lemmas present (85 s, peak 4.0 GB, 0 sorry). `ProofLib.olean` was built
  first with `python3 tools/suite.py -j1 prooflib`.
- `bigbody` generation: 1 275 244 -> 1 299 879 bytes (+24.6 KB, 27 new
  lemmas). **Byte acceptance is NOT met yet**: the sites are not changed, so
  the lemmas are unused overhead until step 2 lands. The bigbody Lean verdict
  for the new lemmas is NOT checked here (integrator's heavy run).
- The inline frame-step simp is still at all 11 cont/universal sites (no
  site changed).
- Pin added: `TestBridgeSimpset.test_every_sp_preserving_block_declares_a_frame_lemma`
  (generation only; passes; the baseline has zero `_mem_frame` so it fails there).
- `TestBridgeSimpset` 20/20 pass.

**Design finding that changes step 2 (read before writing it).** The plan's
premise "no arm writes sp" is false. Prologue, epilogue and pre/post-index
blocks move `sp` (for example `seq2_b8_qT1` does `sp := sp - 16` and
`seq2_b8_qT4` does `sp := sp + 16`; `seq2_b12_qT3` adds 16). A frame fact
stated as `exit.sp = st.sp` is false for those, so the first attempt failed in
Lean with `st.sp - 16 - 16 - 16 = st.sp`. The gate above (net zero) is the
correct boundary for this lemma. The ret block itself (`seq2_b12`, net +16) is
NOT covered, and it is the block whose `x30` read the carries are about.

**Next step (step 2, not started).** The carries compare `(qS_{m-1} E).x30`
with `(qS_{m-1} st).x30` where the walk's chain E includes the ret block's
predecessors. Since the ret block itself moves `sp`, the carry cannot be
composed from `_mem_frame` alone. Two options for the next round:
1. A second lemma per sp-moving block of the form
   `exit.sp = st.sp + UInt64.ofNat d` (d from `_reduced_sp_num`) with the
   frame reads stated at `st.sp + d + 8`, then composed along the chain. The
   ret block's read address is then `st.sp + d_chain + 8`, and the carry
   statement must be stated at that address (or the chain must be shown to
   have net-zero `d`, which `seq2`'s prefix does: b8 is -16 +16).
2. Compose only the net-zero prefix. In `seq2` the chain before the ret block
   is net zero and each block in it has `_mem_frame`, so the arm's `hfr`
   becomes a `rw` chain of those lemmas. Whether that prefix is always net
   zero in the `bigbody` shapes is the first thing to measure.
Either way the sites to change are `_ret_and_terminal` `hfr_{R_bi}` and
`_emit_cont_arm` `hfr` (the two literals; 11 expansions).

**Still open for this doc:** step 2 (site replacement), the Done-when pin
(`test_the_frame_carries_are_named_not_inline_simps`, to be added together
with step 2 so it is green when committed), byte acceptance, and the bigbody
Lean verdict.

### 2026-12-10 -- third planning round (no generator change; corrects the read window)

Step 2 was not started. Reading the generated seq2 text (`TestTheNestedMergeWalkTypechecks`
fixture, generation only, 0.1 GB) shows the frame the carries need is wider than the
`sp`/`sp+8` pair that `{S}_mem_frame` states, and the ret block is not net-zero.

**Measured ret-block shape (`seq2_b12`, the block the carry reads).**
- `seq2_b12_qT0` is `{ qS0 with sp := sp + UInt64.ofNat 131072 }`: the block opens
  with a `+0x20000` sp move before any load.
- `qT1` loads x21 at `qS1.sp`, x22 at `+8`, then `sp := +16`; `qT2` loads x19 and x20
  at `qS2.sp` and `+8`, then `sp := +16`; `qT3` loads x29 at `qS3.sp` and **x30 at
  `qS3.sp + 8` = `E.sp + 131112`**, then `sp := +16`.
- Net sp shift of the block is `+131120`, not zero, so `_reduced_sp_num == 0` is False
  and `seq2_b12_mem_frame` is correctly NOT emitted. The landed gate is right.

**What that changes.** The carry `hfr_{R_bi}` is
`(seq2_b12_qS4 E).x30 = (seq2_b12_qS4 st).x30`. Its two sides read the frame words at
`E.sp + 131072 + {0, 8, 16, 24, 32, 40}`, not at `E.sp + {0, 8}`. The landed
`{S}_mem_frame` states only `sp` and the `st.sp`/`st.sp + 8` reads, so it does NOT cover
the address the carry reads (`st.sp + 131112`). Its shape is wrong for the two sites, and
step 2 cannot simply cite it. The x30 address is also a SUM of the `+0x20000` and three
`+16` steps, so a rewrite that matches `st.sp + c` syntactically will not fire on the
unnormalised goal.

**Corrected design for the next round.**
1. Replace the frame statement with a WINDOW over the ret block's read offsets:
   `{S}_mem_frame (st s' : Arm64State) (h : s' = <exit>)` concluding `s'.sp = st.sp`
   and the mem-read equality at each read offset the ret block makes (the carry needs
   `131072 + {0..40}`). Taking `s'` as a variable with `h` avoids repeating the exit term
   per conjunct, which also keeps the byte cost of the lemmas down.
2. Chain composition: at each `_advance`, emit the cumulative fact for the block against
   its predecessor (the base is `st` or `s_<k>`; `{ s_k with pc := .. }` shares its sp and
   mem), e.g. `have hc_<bi> := {S}_mem_frame (<prev>) s_<bi> hsid_<bi>`, combined with the
   predecessor's cumulative fact by `Eq.trans`. Keep a per-body memo like `wpf`, keyed by
   the base state name, and reset per theorem (the cont lemmas share one
   `_walk_helpers()` bundle).
3. The site rewrite: `simp only [ret defs, arm64_reg, arm64_set_reg, arm64_set_reg_reg_eq]`
   over E, then normalise the address sums (`u64_ofNat_add` is used by the terminal's simp
   set, so it is available), then rewrite with the cumulative window fact. Fall back to the
   old inline simp only where no cumulative fact exists, and count those.
4. Verify: seq2 Lean (`TestTheNestedMergeWalkTypechecks`, 8 GB) must still pass. Then
   generate `bigbody` and count inline frame-step simps (target 0) and bytes. The lemmas
   may cost more than the 11 sites they replace, so measure before deciding how to meet
   the byte acceptance.

**Why not done this round.** Step 1 changes the statement the landed lemma already
carries, and step 3 needs the address normalisation found in Lean (several 85 s seq2
runs). That is the next round's work, not a quick fix.

### 2026-12-10 -- fourth planning round: the open net-zero question is answered (no site changed)

Measured on the branch tree (generation only, `test_formal_eval_eq_mojo_bridge.py`
`PROGRAMS["bigbody"]`, dumped to `.tmp/bigbody_proof.lean`; `TestBridgeSimpset` 20/20 pass,
5.4 s, 0.2 GB). Bytes: 1 292 588 (this dump; the earlier 1 299 879 figure is from the
round-2 tree, so re-measure before comparing).

**Arm chains are net-zero (answers round 3's open question).** Every block the five conts
cite (`cont_1` = blocks 5-7, `cont_2` = 8-10, `cont_3` = 11-13, `cont_4` = 14-16,
`cont_5` = 17-19, `cont_6` = 20-38 in even steps) has `{S}_mem_frame`; the only walk
blocks without one are 0, 2 (entry/prologue-side, not in any arm) and **40, the ret block**.
The arm blocks' `sp` moves are paired (`sp := -16` in one qT, `+16` in another within the
block), so each arm chain is net-zero: over any arm, `E.sp = st.sp`.

**The ret block's frame window is exactly ten words.** `bigbody_b40_qT0` is
`sp := qS0.sp + 131072`; `qT1..qT5` each load a pair at `qS{k}.sp` and `+8`, then
`sp := qS{k}.sp + 16`, so the pairs sit at base+{0,16,32,48,64} (x25/26, x23/24, x21/22,
x19/20, x29/30). The ret block therefore reads `st.sp + 131072 + {0, 8, ..., 72}` (ten
words); x30 is at base+72, i.e. `st.sp + 131144`. (An earlier draft of this paragraph said
six words ending at +40 / x30 at 131112; that was wrong, checked against the dump.)
Its `qT0..qT6` make NO memory writes, so `(qS6 E).x30` is a function of `E.sp` and the ten
words of `E.mem` only.

**Design for the next round (replaces the single-address `_mem_frame` statement).**

1. `_gen_block_walk_lemmas` (`formal/arm64_proof_gen.py`, the `frame_defs` branch): change
   the `{S}_mem_frame` statement from `{sp, sp+0, sp+8}` to a fixed window `W` passed in
   by the caller: `W = [131072 + 8*i for i in range(10)]`, i.e. the ret block's own read
   offsets (`_gen_universal_e2e_cfg` knows the ret block's `run_pcs`/`words`; take the
   offsets from the same `_reduced_sp_num`-style evaluator, not a literal). Statement:
   `(exit).sp = st.sp ∧ ∀ w ∈ W, mem_read_u64 (exit).mem (st.sp + w).toNat = mem_read_u64
   st.mem (st.sp + w).toNat` as ten conjuncts (no `∀`, so the proof stays the same
   `simp (disch := omega)` set). Applies to the net-zero blocks only (unchanged gate).
2. Composition: the nested walk already keeps a per-arm chain of `{ s_k with pc := ... }`
   states (`_emit_chain_steps`, `hsid_{bi}` for each block). For each arm, emit the
   net-zero cumulative fact by `Eq.trans` down the chain: `hc_{bi} := {S}_b{bi}_mem_frame
   (prev) hsid...` where `prev` is the predecessor state, keeping `(sp, W-words)` equal to
   the predecessor's, memoised by base name like `wpf` (per theorem, the `_walk_helpers()`
   bundle is shared across conts, so reset the memo per cont).
3. Sites (the two literals): `_ret_and_terminal` `have hfr_{R_bi}` (~L16288) and
   `_emit_cont_arm` `have hfr` (~L16463). Replace the `simp (disch := omega)` with
   `simp only [arm64_reg, arm64_set_reg, arm64_set_reg_reg_eq]` over E (to expose the
   ten reads and the `E.sp`), then `rw` with the cumulative fact, then `rfl`/`omega` for the
   address normalisation (the x30 address is `E.sp + 131072 + 40` in the sum form the
   unfold produces; `u64_ofNat_add` is in the terminal's simp set). Fall back to the old
   inline simp, and COUNT the fallbacks; the done state is zero.
4. Byte acceptance: the ten-conjunct lemma is per net-zero block (27 blocks), so it costs
   roughly what the current single-address lemma costs (+24.6 KB measured on the branch), and
   the sites shrink from 11 unfolded simps. Measure before deciding; if the lemmas still cost
   more than the sites save, the acceptance fails and the doc must say so, not weaken the pin.
5. Verify: `TestBridgeSimpset` (generation, 20 pass today) and seq2 Lean
   (`python3 tools/memslot.py --gb 8 --label seq2 -- python3 test_formal_eval_eq_mojo_bridge.py
   TestTheNestedMergeWalkTypechecks`, ~85 s, 4.0 GB, `ProofLib` built first). The
   bigbody Lean verdict stays the integrator's (part 2).

**Why not done this round.** Steps 1-3 are a change to three emitters plus Lean iteration on
the address normalisation (each seq2 run 85 s). Given this round's effort budget it is recorded
here as the complete plan, with the measurements above, so the next round starts at step 1.

### 2026-12-15 -- a20n475 census + re-measure on base 95fcf54a0 (commit before code)

**Ancestry.** Base `95fcf54a0` (`work/a20n475-formal-eval-eq-mojo-bridge-red`) is
identical to local `master` (0 ahead / 0 behind) and 11694 ahead / 0 behind
`origin/master`. Every load-bearing commit is an ancestor: `2cd60b206` (part 1,
per-arm `{S}_arm<k>_frame`), `b1c903927` (part 2, cont carries cite them),
`29925024b` (part 3, uncited `{S}_mem_frame` emission removed), `e136d1e61`
(ret carry cites `{S}_win_frame`), `96258d860` (this doc deleted as fixed),
`6f6172a80` and `2fd02bba3` (sibling docs deleted as fixed). This copy exists
because a `bugs/hard/` copy re-entered via the stack-landall3 merges and the
reorg `1863d6031` renamed it `bugs/hard/` -> `bugs/focus/` (R100).

**Named red re-measured verbatim on base** (`tools/memslot.py --gb 8` wrapper;
peak 0.2 GB):

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_frame_carries_are_named_not_inline_simps

Result: **OK** (1 test, 2.173 s, exit 0). The Done-when pin already passes on
base: no inline frame-step simp remains in any `*_cont_*` or the universal
theorem, and each carry cites a declared lemma.

**Whole-class fresh count:** `TestBridgeSimpset` ran 27 tests, **1 failure**:
`test_no_mem_frame_is_emitted_uncited` -- `bigbody` generates 1 181 450 bytes
against the 1 181 443 ceiling set at `20e03cdd3`. The uncited-`_mem_frame`
sub-assertions pass; only the size assert fails, by 7 bytes.

**Where the 7 bytes are (measured, generation only).** Regenerating `bigbody`
at `20e03cdd3` in a detached worktree gives exactly 1 181 443 bytes. Diffing
that text against base: 28 replace hunks, no insertions/deletions, identical
declaration set. 21 hunks are same-length immediate/address changes. The
other 7 are each +1 byte: three-digit linked-image offsets became four-digit
(`360`/`368`/`376` -> `1400`/`1408`/`1416`, six in step lemmas and one in the
`bigbody_b0_qS8` term). I.e. the linked image grew between `20e03cdd3` and
base (1154 commits, runtime included), moving the referenced symbols ~1040
bytes further; the proof text itself gains no declaration and loses none.
1 181 450 is also well under this doc's 1 275 244-byte acceptance baseline.

**Plan for the closing commits.** (1) Re-pin the sibling ceiling to the
measured 1 181 450 with the provenance above -- the same re-measurement
`20e03cdd3` performed at 1 181 443; the named pin is not touched. (2) Secondary
seq2 Lean witness (`TestTheNestedMergeWalkTypechecks`, gb8). (3) Fresh
`TestBridgeSimpset` count. (4) Delete this doc with `formal_doc_index`
regeneration, the `bugs/hard/README.md` row removal, and the doc-refs ratchet,
mirroring `96258d860`.
