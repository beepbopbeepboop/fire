SPLIT: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2-part1, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2-part2

# FORMAL: the `_ret_and_terminal` frame carry cites a declared chain window lemma (part 2 of 2 of the ret-block frame carry)

Part 2 of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2.md`
(replanned 2026-12-11). Depends on part 1 of this split, which has landed: the
`{S}_ret_frame` window lemma is now declared beside the ret block's `_adv`/`_eq`
(its doc is deleted with that fix, per the bug-doc rule). Without part 1 there
was nothing to cite.

## Goal

In `_emit_nested_conts` (`formal/arm64_proof_gen.py`, def near L16592 on
master with part 1 in), the `_ret_and_terminal` helper (near L16654) proves
`have hfr_{R_bi}` (the x30 frame carry) with an inline `simp (disch := omega)
[UInt64.toNat_sub, ...]` (the `hfr` starts near L16672). Replace that proof with a citation of the *chain's*
window facts, so the carry is a lemma application and no inline frame simp
remains in the `_cont_` declaration.

The goal's real content (measured, not inferred — see Status) is the *guard
chain's* stack push versus the ret block's read window. The ret block writes no
memory, so nothing about the ret block itself needs proving; the fact that is
needed is "every block between the merge entry and the ret leaves the ret
block's read window alone".

## Acceptance

- Each net-zero block in a merge chain gets ONE `{S}_win_frame (st)` theorem,
  declared before the `_cont_` chain that cites it (beside its `_adv`/`_eq`, or
  in a second pass after the per-block loop — see the plan):

      theorem {S}_win_frame (st : Arm64State) :
          mem_read_u64 ({exit_expr}).mem (st.sp + UInt64.ofNat {base} + {off}).toNat =
          mem_read_u64 st.mem (st.sp + UInt64.ofNat {base} + {off}).toNat  ∧  ... one conjunct per offset ...

  where `(base, offsets)` is the ret block's `_ret_window` result for this
  program and `{off}` is `off - base` (0, 8, ... in the block defs' own
  spelling — see the spelling note below). The block gets no `win_frame` when
  `_run_write_intervals` cannot place every write, when a write interval
  overlaps any window word, or when the run is not net-zero in `sp` (a shifted
  window address is a different fact; raise from the emitter rather than state
  a false lemma).
- `_ret_and_terminal`'s `hfr_{R_bi}` proof is the chain composition, then
  `rfl` — no inline frame simp. The form verified on this tree for `seq2`
  (single net-zero chain block; Lean rc 0 with no `sorry`) is:

      rw [hsid_8]
      simp only [<ret defs>, arm64_reg, arm64_set_reg, arm64_set_reg_reg_eq,
                 UInt64.sub_add_cancel]
      rw [show (seq2_b8_qT5 st).sp = st.sp from (seq2_b8_mem_frame st).1]
      rw [b8_win_frame st]

  For a longer chain, one `(sp, window-memory)` pair per `hsid_` visit in
  chain order (`rw` composes them; `Eq.trans` is the same argument if the
  forms need to be named). This is also the composition part 3 plans for the
  arm carries.
- The x30 side condition and the `hjump_{R_bi}` derivation
  (`rw [hfr_{R_bi}, hx30]; native_decide`) are unchanged.
- The `seq2` Lean check passes with no `sorry` (`TestTheNestedMergeWalkTypechecks`).
- `{S}_ret_frame`'s memory conjuncts are not cited anywhere: they are
  `X = X` by definitional unfolding of the block defs (the ret block writes no
  memory), so citing them proves nothing. If part 1 lands first, keep its
  `.sp` conjunct for the exit-`sp` facts and leave the memory conjuncts as
  documentation only (or drop them).

## Done when

New pin `TestBridgeSimpset.test_the_ret_block_frame_carry_is_named` in
`test_formal_eval_eq_mojo_bridge.py`: for the `seq2` fixture, the `_cont_`
declaration that contains the ret block's `hfr_` has

- no `simp (disch := omega) [UInt64.toNat_sub` text in the frame carry, and
- an `hfr_` proof that cites a declared `*_win_frame` lemma.

Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_ret_block_frame_carry_is_named

Generation only (seconds, 0.2 GB). Red before (the inline simp is there, and no
`*_win_frame` exists), green after.

Secondary, not the gate: the seq2 Lean check under the 8 GB memslot, after
`prooflib` is built (`python3 tools/suite.py -j1 prooflib`):

    python3 tools/memslot.py --gb 8 --label seq2 -- python3 test_formal_eval_eq_mojo_bridge.py TestTheNestedMergeWalkTypechecks

(about 85 s, ~4 GB). If this Lean check fails *because of this part*, fix the
statement or the composition, do not weaken the pin.

**Measured 2026-12-11: that check is red on `master` before any frame-carry
work.** Lean rejects `seq2_proof.lean` in the guard chain's dead-taken arm
(`hguard_8`: `Expected type must not contain free variables`, the goal is
`¬(arm64_matches_condition 6 s_8.nzcv = true)` over the opaque entry state, and
the proof ends in `all_goals native_decide`). It reproduces on `3622fc18f` and
on `86b0bf2f4`, and `TestBridgeSimpset` is green beside it, so it is unrelated
to this part: the seq2 nested-walk dead-guard bug, `bugs/mid/FORMAL_seq2_nested_walk_guard_native_decide_free_variables.md`.
Until that is fixed this check is blocked-on rather than a witness for any part
of the frame-carry family; the generation-only pin above is what this part can
prove in the meantime.

## Notes

- The `win_frame` shape is `{S}_mem_frame`'s with the window offsets in place of
  `(0, 8)`, and the same proof closes it (`simp only [defs]` then the frame simp
  set): the block's writes sit at `[-16, 0)` relative to `st.sp` and the window
  at `st.sp + base`. Reuse `_gen_block_walk_lemmas`'s mem-frame branch rather
  than adding a parallel emitter. Verified for `seq2`'s chain block `b8` (Lean
  rc 0, generation + kernel, no `sorry`).
- **Address spelling is load-bearing.** The site's unfolded address is
  `st.sp + UInt64.ofNat 131072 + UInt64.ofNat 16 + UInt64.ofNat 16 + 8`
  (the block defs spell the `qT0` shift `UInt64.ofNat 131072` and the final
  pair offset as the plain numeral `8`). A `win_frame` stated with a different
  spelling (`131072 + 16 + 16 + 8`, or `... + UInt64.ofNat 8`) does not match
  under `rw` and the citation fails with "Did not find an occurrence". Emit the
  lemma's address in the defs' spelling: `st.sp + UInt64.ofNat {base} + {off}`
  with `{off}` written as the plain numeral the pair load uses.
- The exit-`sp` fact comes from the block's existing `{S}_mem_frame.1`, which is
  stated over the exit expression *with its pc update*
  (`({qT5 st with pc := ...}).sp = st.sp`); the site's state has a different pc,
  so cite it through `show (qT5 st).sp = st.sp from (…_mem_frame st).1` (the
  `.sp` projection of a structure literal reduces definitionally). This is why
  the report keeps `{S}_mem_frame`'s `.sp` conjunct even though part 3 removes
  the unused memory ones.
- The offsets come from the ret block's `_ret_window` (part 1's helper, L8398 on
  master): `(sp_deltas, base, offsets)`, with `base = 131072` and the offsets the
  ten (seq2: six) words the pair loads read. Compute it once per program before
  the per-block loop; do not hard-code 131072 or the offsets. `win_frame` can be
  emitted in a second pass over `run_info` (which carries every block's
  `exit_expr`, `def_names` and `run_pcs`), so the per-block loop's body need not
  grow a parameter -- fewer merge conflicts with part 1's `ret_frame`.
- `_run_write_intervals(words, run_pcs)` already returns the located intervals;
  the window-clear test is "no `(lo, hi)` with `lo < base + off + 8` and
  `base + off < hi`" for every `off` in the window.
- Leave `_emit_cont_arm`'s arm frame sites alone (part 3,
  `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`); part 3
  composes the same `win_frame`s for the arm carries.

## Status

### 2026-12-11 — redesign after measurement (lane `...-he-8`); no code change

**Measurement (tree = `86b0bf2f4` + lane he-7's then-in-flight part-1 patch
applied locally for the Lean runs; that patch is now `77621612a` on `master`.
Generation only, 0.2 GB, plus Lean kernel runs through `formal/lean.py`'s
launcher. The guard failure below was re-measured on a `git archive` snapshot
of `3622fc18f` (current `master`); the byte figures are this tree's, and
`master`'s three compiler changes since `86b0bf2f4` may move them.)**

- seq2 generated proof: 3 inline frame simps inside `_cont_` declarations —
  `seq2_cont_2` 1 (this part's ret carry, `hfr_12`), `seq2_cont_1` 2 (part 3's
  arm carries). bigbody: 11 (`cont_6` 1, `cont_5..cont_1` 2 each). bigbody
  text on this tree: 1 149 819 bytes with part 1's `{S}_ret_frame` emitted;
  part 3's doc pins 1 147 779 for the tree *before* part 1 (`e18471f3d`), so
  part 1 alone already costs 2 040 bytes over part 3's budget. The window
  theorems have to be paid for, and the obvious currency is the uncited
  `{S}_mem_frame` memory conjuncts (part 3 measured 28 of those lemmas, 0
  cited): the composition here needs only their `.1` (`sp`), so the memory
  halves can go when the window halves arrive.
- The ret carry's goal, verbatim from Lean's `trace_state` after
  `simp only [<the `_unfold` list>]` then `UInt64.sub_add_cancel`:

      mem_read_u64
        (mem_write_u64 (mem_write_u64 st.mem (st.sp - 16).toNat (st.x20 + 0))
          (st.sp - 16 + 8).toNat st.x2)
        (st.sp + 131072 + 16 + 16 + 8).toNat
      = mem_read_u64 st.mem (st.sp + 131072 + 16 + 16 + 8).toNat

  The two addresses are already the *same* term; the difference is the guard
  chain's push (block 8's `qT1`, `sp - 16` / `sp - 8`). The ret block's reads
  are 131 112 bytes above `st.sp`, which is why the frame step is needed at
  all — and why a fact about the ret block cannot supply it.
- `{S_R}_ret_frame` (part 1) is vacuous for this goal. Its memory conjunct is
  `mem_read_u64 (qT4 st).mem A = mem_read_u64 st.mem A`, and `qT4`'s `qS0..qT3`
  leave `.mem` untouched, so the two sides are the same term up to unfolding:
  `example (st) : mem_read_u64 (seq2_b12_qT4 st).mem (st.sp + 131072 + 0).toNat
  = mem_read_u64 st.mem (st.sp + 131072 + 0).toNat := by rfl` only fails on
  `maxRecDepth` (100 000) from the deep defeq — the same wall the arm carry's
  comment already records. `exact`-ing the lemma at the site, in either
  direction or composed across the two entry states, therefore closes nothing:
  it is `X = X`. The `.sp` conjunct is likewise pure unfolding (`simp only
  [block defs]` leaves a numeral-associativity goal).
- The `simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add,
  mem_read_after_write_u64, mem_read_after_write_u64_ne,
  mem_read_two_writes_same]` set at the site is what strips the chain's two
  writes; at the seq2 site all but `UInt64.toNat_sub` are load-bearing
  (measured by dropping each: without any one of `toNat_add`,
  `mem_read_after_write_u64`, `mem_read_after_write_u64_ne`,
  `mem_read_two_writes_same` the goal is not closed; drop `toNat_sub` and it
  still closes). So the citation cannot be added beside the same simp; the writes
  have to be discharged by a named lemma.
- The named secondary check (`TestTheNestedMergeWalkTypechecks`) is **red on
  `master` before this part**: Lean rejects `seq2_proof.lean` at the guard
  chain's `hguard_8` (`Expected type must not contain free variables`;
  `all_goals native_decide` on a goal over the opaque entry state). Reproduced
  on `3622fc18f` and `86b0bf2f4`; `TestBridgeSimpset` 21/21 green beside it.
  Filed as the seq2 nested-walk dead-guard bug, `bugs/mid/FORMAL_seq2_nested_walk_guard_native_decide_free_variables.md`.
  The kernel evidence below for the design was obtained with a standalone
  harness over the same generated defs (`formal/lean.py`'s launcher, the
  `_mem_frame`/`win_frame`/carry lemmas copied verbatim out of the `seq2`
  proof), not with that test, which cannot pass until the guard bug is fixed.
- The replacement was built and kernel-checked on this tree before writing it
  down (Lean rc 0, no `sorry`, generation + kernel, ~7 s): `b8_win_frame` (the
  `win_frame` above, for the pushing chain block) elaborates with the
  `_mem_frame` proof verbatim, and the site proof in Acceptance closes `hfr`
  from it plus `b8_mem_frame.1` with two `rw`s and no frame simp. So the
  design is not a hypothesis: the only missing piece is the emitter that
  declares the lemmas at the right addresses/spelling.

**Decision (recorded, no second doc):** part 2 is not "cite `{S_R}_ret_frame`";
it is "give the chain a named window fact and cite that". That also mirrors
part 3, whose plan composes per-block facts along the `hsid_` visits: one
composition covers both the ret carry and the arm carries.

**Blocker (why no code lands this round):** the emission the design needs lives
in `_gen_block_walk_lemmas` and the `_gen_universal_e2e_cfg` call site, which is
part 1's code path. Part 1 landed while this round was measuring (`77621612a`,
"emit {S}_ret_frame window lemma for the ret block"; now on `master`, with
`_ret_window` at L8398, `_gen_block_walk_lemmas` taking `ret_frame` at L8462 and
the call site at L13041 on that tree). This branch was cut from
`86b0bf2f4`, before part 1, and this lane may not rebase onto `master`; an
emitter change written here would be a textual conflict with part 1's signature
change at integration, and it cannot call `_ret_window` on its own base. So the
round that implements this must start from `master` (part 1 present) and extend
it. Everything this lane owns (the `_ret_and_terminal` proof) depends on that
emission, so this round's output is the corrected, kernel-checked design, not a
half-citation that proves nothing.

**Implementation plan for the round that owns the emission (ordered, complete):**

1. `_gen_universal_e2e_cfg` (near L13041 on master): find the ret block's `run_info`
   entry (`is_ret`), compute `ret_win = _ret_window(words, run_pcs)` once
   before the per-block loop, and pass `window=ret_win` to every
   `_gen_block_walk_lemmas` call.
2. `_gen_block_walk_lemmas` (L8462 on master; its mem-frame branch follows
   `_ret_window` at L8398): in the mem-frame branch, when
   `frame_defs is not None` and the run's located writes do not overlap the
   window, emit `{S}_win_frame` with one conjunct per `off` in `ret_win`'s
   offsets and the frame simp proof (the `_mem_frame` proof with the address
   substituted). Return `None`/emit nothing when the window is not clear or the
   run is not net-zero, and make the site raise.
3. `_ret_and_terminal` (L16654 on master): after `simp only [ret_defs, arm64_reg,
   arm64_set_reg, arm64_set_reg_reg_eq]` and `UInt64.sub_add_cancel`, compose
   the chain in visit order — per `hsid_` visit, one `rw` of the block's
   `{S}_mem_frame.1` (for its exit `sp`) and its `{S}_win_frame` (for the
   window word), as in the verified proof in Acceptance; a named `Eq.trans`
   chain is the same argument where the intermediate forms must be spelled.
   Keep `hjump_{R_bi}` and the hit untouched.
4. Part 3 mirrors the composition in `_emit_cont_arm` (its plan already says
   so) and drops the now-dead `{S}_ret_frame` memory conjuncts / the un-emitted
   `{S}_mem_frame`s it replaces.
5. Add the pin above; run the seq2 Lean check; record the bigbody byte figure
   against 1 147 779 (part 3's target) in this Status.

### 2026-12-11 — adopted from `work/bug-mid-formal-eval-eq-mojo-bridge-red-o-3` (ADAPT); no code change

The branch's measured redesign (lane `...-he-8`, 9 doc-only commits, cut from
`86b0bf2f4`, before part 1) supersedes the replan above: its `{S_R}_ret_frame`
citation proves nothing (`X = X`), so the Done-when pin it replaces was vacuous.
Adopted here, with line numbers re-pointed to `e1ab3685e` (`_emit_nested_conts`
L16592, `_ret_and_terminal` L16654, `hfr` L16672, `_gen_universal_e2e_cfg` call
site L13041). The blocker that stops this part is filed as
the seq2 nested-walk dead-guard bug, `bugs/mid/FORMAL_seq2_nested_walk_guard_native_decide_free_variables.md`. Still
open: the `{S}_win_frame` emitter (plan step 1-3) and the seq2 Lean check, which
is red on master until that blocker is fixed.
