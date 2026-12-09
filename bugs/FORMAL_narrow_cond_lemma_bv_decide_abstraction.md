# FORMAL: the narrow-typed B.cond condition lemma is not decidable as emitted — `bv_decide` abstracts `[3, t8s n]` and the kernel rejects

Status (2026-12-09, filed from `bug:FORMAL_call_proof_gen_reds_behind_the_same_image_fix`
triage): measured on master with `lib/ProofLib.olean` built; not fixed, not attempted.
One test entry in `test_formal_call_proof_gen.py` is red on this cause:

- `TestANarrowTypedParameterGetsItsRange::test_lean_accepts_the_three_examples`
  (fails on the first stem, `sgt8`; `sle8` and `ug8` are not reached)

## What was run

```
python3 -m pytest -q test_formal_call_proof_gen.py::TestANarrowTypedParameterGetsItsRange::test_lean_accepts_the_three_examples
```

plus a direct `lean` run on the regenerated `sgt8_proof.lean` (3716 lines) to get
the full diagnostic (`check_proof_cached`'s detail filter keeps only `error`/`⊢`
lines and cut the counterexample off).

## What was seen

The kernel rejects the file at the generated condition lemma for the block whose
branch is the `sgt` comparison:

```
sgt8_proof.lean:3163:216: error: The prover found a potentially spurious counterexample:
- It abstracted the following unsupported expressions as opaque variables: [3, t8s n]
Consider the following assignment:
  3 = 18446744073709551615
  t8s n = 9223372036854775807
  n = 9223372036854775807
  x19✝ = 9223372036854775807
```

The failing declaration is `sgt8_b2_cond` (line 3156):

```lean
theorem sgt8_b2_cond (st : Arm64State) (hpc : st.pc = 4294969200) (n : UInt64)
    (hx_n : st.x19 = n) :
    (arm64_matches_condition 13 (({ sgt8_b2_qT6 st with pc := 4294969228 })).nzcv = true)
      ↔ ¬((((t8s n) ^^^ (0x8000000000000000 : UInt64))
          > ((UInt64.ofNat 3) ^^^ (0x8000000000000000 : UInt64)))) := by
  simp only [...]
  rw [mem_read_two_writes_adj_uint _ ...]
  try rw [arm64_flag_le_s]
  try (simp only [arm64_subs_flags, arm64_matches_condition])
  try (split <;> simp_all)
  by_cases h : (...) <;> simp [h, arm64_flag_le_s, Arm64State.init, t8u, t8s,
    t16u, t16s, t32u, t32s, movk_insert] <;> bv_decide
```

Col 216 is the trailing `bv_decide`. Two things are notable in the diagnostic:

- `t8s n` (sign-extend of the 8-bit truncation — the narrowing the codegen
  emits for an `Int8` parameter) is abstracted as an OPAQUE variable: `bv_decide`
  does not have a bit-blast for it in the goal's shape.
- the literal `3` is ALSO abstracted (`3 = 18446744073709551615` in the
  counterexample) — a ground literal should never be an atom, so the post-`simp`
  goal is outside the fragment `bv_decide` decides, not merely hard for it.

The counterexample is therefore "potentially spurious" in exactly the sense the
message says: the goal may well be true, but it is not PROVABLE this way, and
the kernel rejects the file. The class's own message ("it did not before this
fix either") records that the kernel rejection predates the range-hypothesis
fix — the `nw : n < 128` binder closed the `t32s (t32u (t8s n)) = n` identity
side; this condition-lemma closer is the residual gap.

## What was expected

The generated proof typechecks with 0 errors and 0 sorries (the test's second
assertion), for all three stems: `sgt8`/`sle8` (`t32s (t32u (t8s n))`, bound
128) and `ug8` (`t8u n`, bound 256 — a zero-extend, possibly a different
fragment).

## Exact next step

1. Reproduce minimally: extract `sgt8_b2_cond` plus its imports into a small
   file against `lib/`, run `lean`, and read the goal the `by_cases`/`simp`
   chain leaves BEFORE `bv_decide` (the diagnostic does not show it). The goal
   is the object of the question: what shape makes `3` and `t8s n` atoms?
2. Decide the fix among three, in this order of preference:
   - make the narrowing decidable in the goal's own shape: a ProofLib lemma
     rewriting `t8s n`/`t8u n` under the `nw` bound into the bit-vector form
     `bv_decide` already blasts (the walk's `all_goals try simp [narrow_..., nw]`
     discharge is the precedent — the identity side already has this);
   - or give `bv_decide` what it lacks in `lib/ProofLib.lean` (a
     `@[bv_decimal]`/bit-blastable definition of `t8s`/`t8u` if the blocker is
     the definition's shape);
   - or change the closer the B.cond obligation gets for this branch shape
     (the `dba5441b5` "closer names the flag lemma" chain) so the decision is
     asked of a goal in the supported fragment.
3. Re-measure all three stems through `check_proof_cached` (`sgt8`, `sle8`,
   `ug8`), and check `lib/` consumers: a `t8s` definition change touches every
   proof that mentions the narrowing.

The test row itself needs no change — it is the measurement, and it fails for
the right reason. Do not pin it as `expect=` without a reason per stem.