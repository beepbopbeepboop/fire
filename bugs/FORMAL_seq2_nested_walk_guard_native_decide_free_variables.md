# FORMAL: seq2 nested walk's `cont_2` dead-guard arm fails Lean (`native_decide` on a goal with free variables)

Found 2026-12-11 while verifying the `{S}_ret_frame` part
(emit a named `{S}_ret_frame` window lemma for the ret block, part 1 of
the ret-block frame carry; its doc is deleted with that fix).
Pre-existing on master: reproduced with that change reverse-applied
(`git diff > patch; git apply -R patch`), same single error at the same
site (line shifted by the new lemma's height), so it is not a regression
from the ret-frame change. It is, however, exactly the secondary check
that part names ("must still pass"), so it is filed here rather than
left as a surprise in that part's report.

## What was run

    python3 tools/suite.py -j1 prooflib        # restore lib/*.olean (CAS hit, ~1 s)
    python3 tools/memslot.py --gb 8 --label ret-frame-p1 -- \
        python3 test_formal_eval_eq_mojo_bridge.py TestTheNestedMergeWalkTypechecks

## What was seen

    seq2_proof.lean:5821:16: error: Expected type must not contain free variables
      ¬(if 6 = 0 then decide (arm64_adds_flags ((if (st.sp - UInt64.ofNat 16).toNat = …

(one error; peak 4.4 GB, ~45 s). The site is inside `seq2_cont_2`'s
dead stack-floor guard arm for block 8:

    have hguard_8 : ¬ (arm64_matches_condition 6 s_8.nzcv = true) := by
      rw [hsid_8]
      simp only [hsid_8, seq2_b8_qS0, …]
      try simp (disch := decide) [mem_read_after_write_u64, …]
      all_goals native_decide        -- ← refuses: goal still mentions `st`

The emitter is `_emit_dead_arm` in `formal/arm64_proof_gen.py` (def near
L16421 in the nested-walk helpers): `simp only` over the unfold list,
`try simp (disch := decide) […]`, then `all_goals native_decide`. When
the `try simp` does not close the goal, the remainder still mentions
the free entry state `st`, and `native_decide` declines it outright.

Contrast the overflow-guard branch a few screens up (~L14721): its
comment says outright that that site uses `bv_decide` *instead of*
`native_decide` "because the state still mentions the free entry
parameter: the fact is a bitvector identity over every `n`, which is
exactly what `bv_decide` decides", and it closes with
`first | done | decide | bv_decide`.

## Expected

The seq2 nested-merge walk typechecks (this is the kernel witness the
ret-frame parts cite as their secondary check). The dead-guard arm
should close by a decider that accepts free variables, or the simp
set before it should be strengthened so the goal is closed/ground.

## Exact next step

1. Reproduce with the two commands above; confirm the single error is
   at `all_goals native_decide` in `seq2_cont_2`'s `hguard_8`.
2. In `_emit_dead_arm` (`formal/arm64_proof_gen.py`, near L16438-16440),
   replace the closer with the overflow branch's shape —
   `first | done | decide | bv_decide` (after the same `try simp`) —
   or record why this site's proposition is not a bitvector identity
   (the stack-floor guard is a flag test over the unfolded block run,
   so it should be) and use the matching closer.
3. Re-run the seq2 Lean check above under the 8 GB memslot; it must
   pass with no sorries. Pin if a cheap text pin exists (e.g. no
   `all_goals native_decide` remains in `_emit_dead_arm`'s emission).

## Status

Filed 2026-12-11. Not fixed in the ret-frame part (out of its claim);
that part's lemma itself elaborates — with it landed, the full-file
Lean run's only error is this pre-existing one.

### Status 2026-12-11 (second round): planning round, diagnosis measured

Not fixed. The doc's step 2 (swap `all_goals native_decide` for
`first | done | decide | bv_decide`) is WRONG, and step 1's reproduction
still holds (one error, `seq2_proof.lean:5821:16`, same site).

Measured (generate the proof with
`formal.bridge_proof.generate_proof`, `name="seq2"`, the SRC in
`TestTheNestedMergeWalkTypechecks`, then `formal.lean.check_proof_cached`):

1. **The guard is dead because of a PATH fact, not a universal identity.**
   Block 8 is `adds x0, x0, x1` with `x0 = x1 = x20` (x20 stored, reloaded),
   and `b.vs` on that flag. `x20` is not free on this path: the walk's
   carried `hv_1 : st.x20 = if n &&& 1 = 1 then 1 else 0` pins it to 0/1.
   Confirmed by instrumenting `_overflow_guard_taken_possible`: the range
   pass sees `x20 ∈ [0,1]` at pc `0x100000820` and marks the VS edge
   impossible. So `¬VS(st.x20 + st.x20)` is FALSE over every `st`; no closer
   that does not use `hv_1` can prove it, `bv_decide` included.
2. **The stack spill/reload is blocked by the unfold list.** `_emit_dead_arm`
   `simp only`s `mem_read_u64`/`mem_write_u64`/... into byte `if`-chains
   before `mem_read_after_write_u64` can fire, and the `(sp-16)+8` wrap
   (`% 2^64`) makes `mem_read_two_writes_same`'s disjointness side condition
   undecidable by `decide`. `omega` proves that side condition for every
   Nat `a` (`a+8 ≤ (a+8)%M ∨ (a+8)%M+8 ≤ a` with `M = 2^64`, `16 ≤ M`).
3. **Measured variants on the seq2 file (one site edited, 8 GB memslot):**
   - E, the doc's step 2 alone: FAILS, `bv_decide` "potentially spurious
     counterexample" (its atoms are the unreduced memory and `arm64_adds_flags`).
   - C1, mem names removed from unfold: FAILS (flag argument is `mem_read_u64`
     over `mem_write_u64`, not reduced: disch `decide` cannot prove the wrap).
   - G, mem removed + `try simp (disch := first | decide | omega)`: FAILS,
     remaining atom `arm64_adds_flags 1 x21`: `x21` needs `hv_2` too.
   - H, G + `simp only [hv_1, hv_2]` + `by_cases` on both conditions: **PASSES**
     (`ok=True`, no sorries). J, the same with `(repeat' split)` in place of
     the by_cases (the generic form): **PASSES**.
4. **The generic form regresses `bigbody`.** Implemented in
   `_emit_dead_arm` (new `facts=` parameter, passed from `_guard_chain` as
   `hv_1..hv_K`; mem names dropped from the unfold list; the closer
   `all_goals first | done | native_decide | ((repeat' split) <;> first | done
   | decide | bv_decide)`): `TestNestedMergeWalk` passes (seq2), but
   `TestBridgeTypechecks` fails `bigbody` with `unsolved goals case pos` at
   `bigbody_proof.lean:14243` and many `(kernel) excessive memory consumption`
   errors. `bigbody` has K=6, so `repeat' split` explodes to 2^6 cases.
   Baseline `bigbody` alone under 8 GB hit the memcap (RESOURCE, inconclusive
   as to its verdict; the full-file run with the change peaked 6.3 GB).

The WIP patch (generator + a pin test
`test_the_dead_guard_arm_closes_on_the_path_facts`) was NOT committed; it
is at `.tmp/seq2_candidate_fix_WIP.patch` in this worktree (git-ignored, lost
if the worktree is removed).

**Next step (the one to take):** do not split on every carried fact.
Restrict `facts=` at the call site to the `hv_k` whose register the dead
block's own run READS (the `x20` of `adds x0, x20, x20` is read; `x21` is
read by the same flags only through `hv_2` on this path, so the per-site
set is the registers feeding the guard's flag computation, the same set
`_overflow_guard_taken_possible`'s `st` tracks). Then `repeat' split` splits
at most that many `if`s. The `bigbody` memory blowup must be re-measured
under an 8 GB memslot after that change; it is the test that decides it.
Keep the closer's `native_decide` first (it closes what it can), and keep the
mem-unfold removal and `disch := first | decide | omega` (neither is the
regression: they are what let the store-load reduce).

**Test to land with the fix:** `TestTheNestedMergeWalkTypechecks` (the Lean
typecheck, fails before, passes after) plus the pin
`test_the_dead_guard_arm_closes_on_the_path_facts` in the same class
(the WIP patch has it; it asserts the `try simp only [hv_1, hv_2]` line and
the split closer). Then `TestBridgeTypechecks` must stay green under 8 GB,
which is the regression check the candidate failed.
