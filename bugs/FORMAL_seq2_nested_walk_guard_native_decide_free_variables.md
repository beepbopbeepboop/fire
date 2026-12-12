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
