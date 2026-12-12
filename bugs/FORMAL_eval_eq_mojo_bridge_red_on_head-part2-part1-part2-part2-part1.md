# FORMAL: the net-zero chain blocks declare a `{S}_win_frame` lemma over the ret block's read window (part 1 of 2 of the ret-block frame carry replan)

Part 1 of 2 of the replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2.md`
(replanned 2026-12-11). Depends on part 1 of the parent split (landed `77621612a`:
`_ret_window` and the ret block's `{S}_ret_frame`, both on this tree). Part 2 follows in
`-part2.md` — the ret carry that cites these lemmas.

## Goal

Give the ret block's read window a named per-block fact for the guard chain to cite, so the
ret carry (part 2) is a lemma application and no inline frame simp remains in the `_cont_`
declaration.

The fact is the CHAIN's stack push versus the ret block's read window: "every block between
the merge entry and the ret leaves the ret block's read window alone". It is NOT the ret
block's own `{S}_ret_frame` — the parent doc's Status measures that lemma's memory conjuncts
as `X = X` by definitional unfolding (the ret block writes no memory), so citing them proves
nothing; what the carry's goal actually differs by is the guard chain's push, which only the
chain's facts supply.

Emission, per the parent doc's plan (steps 1-2):

- Compute the ret block's window once per program: `_ret_window(words, run_pcs)`
  (`formal/arm64_proof_gen.py` L8398) returns `(sp_deltas, base, offsets)` — the run's `sp`
  updates as signed deltas, the first read's offset from the entry `sp`, and every
  `mem_read_u64` address the run reads as an offset from the entry `sp`. Do not hard-code
  131072 or the offsets; a frame layout change must move both together.
- `_gen_universal_e2e_cfg` (L12460; the `_gen_block_walk_lemmas` call site L13040): get the
  window to the emission — `window=ret_win` on every call (plan step 1), or emit in a second
  pass over `run_info` after the per-block loop (the parent doc's Notes endorse the second
  pass: `run_info` carries every block's `exit_expr`, `def_names` and `run_pcs`, so the
  per-block loop's body need not grow a parameter — fewer merge conflicts with the landed
  `ret_frame` parameter). Either is acceptable as long as the lemma lands BEFORE the `_cont_`
  chain in text order. Note `run_info` is filled inside the per-block loop (L12961+), so a
  pre-loop computation has to identify the ret block from `blocks` (the planner picks it
  later as `R_bi = M_bi`, the convergence block with `kind == "ret"`, ~L15989); a post-loop
  (or post-planner) pass has it in hand. Derive the ret block; do not hard-code its index.
- `_gen_block_walk_lemmas` (L8462; mem-frame branch L8562): when `frame_defs is not None`
  (the run is net-zero in `sp`) and the run's located writes leave the window alone, emit
  `{S}_win_frame (st : Arm64State)` — one memory conjunct per offset in the window, stated
  at the block's exit expression, generic in `st`, proved by the SAME proof as
  `{S}_mem_frame` (the block's defs unfolded, then the frame simp set) with the address
  substituted. Reuse the mem-frame branch; do not add a parallel emitter (the parent doc:
  "the same proof closes it"; verified for seq2's chain block b8 — Lean rc 0, generation +
  kernel, no `sorry`).
- Emit NOTHING when `_run_write_intervals` cannot place every write, when any write interval
  overlaps a window word (the test: no `(lo, hi)` with `lo < base + off + 8` and
  `base + off < hi` for every `off` in the window), or when the run is not net-zero in `sp`.
  A shifted window address is a different fact; raise from the emitter rather than state a
  false lemma (part 2's site raises when a cited lemma is missing).

The theorem shape (the parent doc's Acceptance — the form kernel-checked for seq2's b8):

    theorem {S}_win_frame (st : Arm64State) :
        mem_read_u64 ({exit_expr}).mem (st.sp + UInt64.ofNat {base} + {off}).toNat =
        mem_read_u64 st.mem (st.sp + UInt64.ofNat {base} + {off}).toNat  ∧  ... one conjunct per offset ...

where `(base, offsets)` is the ret block's `_ret_window` result for this program and `{off}`
is `off - base` in the block defs' own spelling.

**Address spelling is load-bearing (measured, parent doc's Status).** The site's unfolded
address is `st.sp + UInt64.ofNat 131072 + UInt64.ofNat 16 + UInt64.ofNat 16 + 8`: the block
defs spell the `qT0` shift `UInt64.ofNat 131072` and the final pair offset as the plain
numeral `8`. A `win_frame` stated with a different spelling (`131072 + 16 + 16 + 8`, or
`... + UInt64.ofNat 8`) does not match under `rw` and the citation fails with "Did not find
an occurrence". Emit the lemma's address as `st.sp + UInt64.ofNat {base} + {off}` with
`{off}` written as the plain numeral the pair load uses. NOTE: this is NOT the landed
`ret_frame` branch's spelling — L8604 spells `st.sp + {base} + {off - base}` with a PLAIN
base, because `ret_frame` is proved by simp unfolding its own defs and only has to
normalise; `win_frame` is cited by `rw` at the site and must match the defs' spelling. Do
not copy L8604's address code.

## Acceptance

- Each net-zero block in a merge chain gets ONE `{S}_win_frame (st)` theorem, declared
  before the `_cont_` chain that cites it (beside its `_adv`/`_eq`, or in a second pass
  after the per-block loop — both are allowed; what matters is text order).
- The block gets no `win_frame` when `_run_write_intervals` cannot place every write, when a
  write interval overlaps any window word, or when the run is not net-zero in `sp`.
- The address spelling is the defs' spelling: `st.sp + UInt64.ofNat {base} + {off}`, `{off}`
  a plain numeral (see Goal — the ret_frame branch's plain-base spelling is wrong here).
- The ret block itself gets no `win_frame` (it is not net-zero; its window fact is
  `{S}_ret_frame`, whose memory conjuncts stay documentation only — part3-part3 retires
  them).
- Every fixture still generates: `test_every_program_generates_a_bridge` stays green. The
  emitter raises rather than stating a false lemma.
- The exit-`sp` fact is NOT in `win_frame`: it stays the block's `{S}_mem_frame.1`, which
  the site cites through `show (qT5 st).sp = st.sp from (…_mem_frame st).1` (the `.sp`
  projection of a structure literal reduces definitionally; the lemma is stated over the
  exit expression WITH its pc update).
- The site text is unchanged by this part: the `_cont_` declarations keep their inline
  frame simps until part 2 cites the lemmas.

## Done when

New pin `TestBridgeSimpset.test_the_chain_blocks_declare_win_frame_lemmas` in
`test_formal_eval_eq_mojo_bridge.py`. For the `seq2` fixture (generated from `SEQ2_SRC`, as
`test_every_cont_arm_declares_an_arm_frame_lemma` does):

- `seq2_b8_win_frame` — the chain block the ret carry visits — is declared: generic in
  `(st : Arm64State)`, stated at the block's exit expression, one memory conjunct per window
  offset (seq2: base 131072, offsets 0..40 — six words, three pair loads), each spelled
  `st.sp + UInt64.ofNat 131072 + {off}` with `{off}` a plain numeral, and declared before
  `theorem seq2_cont_`.
- For `bigbody`: the five chain blocks of the ret carry's chain (b20, b24, b28, b32, b36 —
  the five `hsid_` visits of `bigbody_cont_6`'s `hfr_40`, measured on this tree) each
  declare a `win_frame` over the same window (base 131072, offsets 0..72 — ten words), and
  the ret block b40 declares none.
- Every `*_win_frame` in the generated proofs is well-formed: one per block (no duplicates),
  stated at that block's exit expression, generic in `st`, one conjunct per window offset.
  Do NOT pin a file-wide count: the parent doc's plan emits for every eligible net-zero
  block, a superset of the chain blocks (see Notes).

Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_chain_blocks_declare_win_frame_lemmas

Generation only (seconds, 0.2 GB). Red on master before this part (measured 2026-12-11:
seq2 and bigbody declare 0 `_win_frame` lemmas), green after. Also run the whole
`TestBridgeSimpset` class — 23 tests, ~2 s, generation only — which must stay green.

## Notes

- Measured on this tree (2026-12-11, generation only): seq2 431 421 bytes, 6 `_mem_frame`
  (b3..b8), 1 `_ret_frame` (b12), 2 `_arm*_frame`, 0 `_win_frame`; seq2's window is base
  131072, offsets 0..40 (three pair loads). bigbody 1 162 980 bytes, 22 `_mem_frame`, 1
  `_ret_frame` (b40), 10 `_arm*_frame`, 0 `_win_frame`; window base 131072, offsets 0..72
  (five pair loads). The ret carry's chain: seq2 = b8 (one visit); bigbody = b20, b24, b28,
  b32, b36 (chain order 20→24→28→32→36), all five have `_mem_frame`; the ret block b40 has
  none. `TestBridgeSimpset` is 23/23 green (~1.7 s).
- Scoping: the parent doc's plan (steps 1-2) emits for EVERY block whose mem-frame branch is
  active and whose writes clear the window — a superset of the chain blocks; its Acceptance
  requirement is the chain blocks. Either scoping satisfies the pin above (it pins the
  chain blocks' lemmas + well-formedness, not a count). The uniform rule's byte cost on
  bigbody (22 eligible blocks × ten conjuncts each) is real: record the before/after bigbody
  byte figure in this doc's Status (plan step 5; the parent doc measured 1 149 819 on its
  tree, this tree is already 1 162 980 because the arm frame lemmas landed since). The
  currency is part3-part3's retirement of the uncited `_mem_frame` memory conjuncts — that
  doc owns the ceiling; do not raise any ceiling to match a figure, and if the uniform rule
  proves unpayable, say so in this doc's Status with the measurement rather than redesigning
  mid-part.
- The kernel evidence for the shape (parent doc's Status): `b8_win_frame` elaborates with
  the `_mem_frame` proof verbatim (Lean rc 0, generation + kernel, ~7 s), and the site proof
  in part 2's doc closes `hfr` from it plus `b8_mem_frame.1` with two `rw`s and no frame
  simp. The design is measured, not hypothesised; the missing piece is the emitter.
- Blocker for the Lean witness: `TestTheNestedMergeWalkTypechecks` (L1281 of the test file)
  is RED on master before any frame-carry work — Lean rejects `seq2_proof.lean` at the guard
  chain's `hguard_8` (`Expected type must not contain free variables`; `all_goals
  native_decide` over the opaque entry state); reproduced on `3622fc18f` and `86b0bf2f4`,
  `TestBridgeSimpset` green beside it. Filed as
  the seq2 nested-walk dead-guard bug, `bugs/mid/FORMAL_seq2_nested_walk_guard_native_decide_free_variables.md`. Until that is fixed
  the generation-only pin is the witness. The secondary check (after `prooflib`, under the
  8 GB memslot: `python3 tools/memslot.py --gb 8 --label seq2 -- python3 test_formal_eval_eq_mojo_bridge.py TestTheNestedMergeWalkTypechecks`, ~85 s, ~4 GB)
  is blocked-on, not a red this part owns — but if a `win_frame` of this part fails to
  elaborate, that IS this part: fix the statement, do not weaken the pin.
- Leave `_emit_cont_arm`'s arm frame sites alone: part 3
  (`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`; easy parts
  `-part3-part2.md`, `-part3-part3.md`) composes the same `win_frame`s for the arm carries.
- Family coordination:
  `bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3-part2.md` lists the ret
  carry site in its Goal but its Notes defer that site to this split. If it lands first, the
  ret sites stay inline and its pin stays red until part 2 lands; if part 2 lands first, that
  doc's ret bullet is already done. Do not weaken either pin.
