# FORMAL: the arm64 two-parameter proof's frame-bound obligation is false as emitted — `omega` at twoparams_proof.lean:3966

Status (2026-12-09, filed from `bug:FORMAL_call_proof_gen_reds_behind_the_same_image_fix`
triage): measured on master with `lib/ProofLib.olean` built; not fixed, not attempted.
One test entry in `test_formal_call_proof_gen.py` is red on this cause:

- `TestEntryArity::test_lean_accepts_the_two_parameter_proof_on_both_backends`
  (subtest `arch='arm64'`; the `x86_64` subtest PASSES — the asymmetry is the
  finding)

Status (2026-12-09, round 2): the step this doc asked for is located — it is NOT
a missing hypothesis on `n`/`sp`. `twoparams_proof.lean:3966` is
`have hgbl_5 := go_exit_step s_4 … 4294969272 4294969272 hbl_5 (by rfl) hpcb_5
(by omega) (by omega)` in the arm64 `bl` arm (`formal/arm64_proof_gen.py`
~12577). The `BL` at `4294969272` is the overflow trap call, UNLINKED (its
target is its own address), so `tgt = b_pc` and the `(by omega)` for
`hne : tgt ≠ b_pc` is the false literal `4294969272 ≠ 4294969272`. The `omega`
counterexample shown is the context's `sp` constraints, which is why it
looks like a frame bound. Same root as
`FORMAL_proof_code_slice_unlinked_relocations.md`; the fix is that doc's Option
A (relocation-applied bytes), with the plan in
`bugs/FORMAL_call_proof_gen_reds_behind_the_same_image_fix.md`'s Status.
Also measured: `def main(n: Int) -> Int: return n + 1` fails the same `omega`
(line 3909), so the arity-1 proofs do not "carry it by accident" — they share
the defect. The x86_64 twin has no call step in its walk at all.

## What was run

```
python3 -m pytest -q test_formal_call_proof_gen.py::TestEntryArity::test_lean_accepts_the_two_parameter_proof_on_both_backends
```

Fixture (`TestEntryArity.SOURCE`): `def main(n: Int, m: Int) -> Int: return n + m`,
generated with `prove=True, check=False`, then `check_proof_cached`.

## What was seen

```
twoparams_proof.lean:3966:200: error: omega could not prove the goal:
a possible counterexample may satisfy the constraints
  b ≥ 0
  0 ≤ a ≤ 140668802416645
  131136*a - b ≤ -131136
where
 a := ↑n.toNat
 b := ↑(let __src := Arm64State.init n 4294968960;
     { x0 := __src.x0, x1 := n1, x2 := __src.x2, ...,
       x30 := UInt64.ofNat 4294970524, sp := __src.sp, ...,
       pc := 4294969112, ... }).sp.toNat
```

Reading of the constraints: `omega` was asked for a goal whose negation is
satisfiable with `b ≥ 131136*a + 131136` — and `b` is the `sp` of a state that
is `Arm64State.init` with `x1 := n1` and `pc` pinned past the prologue, so
`b` is bounded only by `b ≥ 0` (init's `sp` is `0xfffffffffffffff0`, and the
counterexample uses that freedom). `131136` is the two-parameter frame's bytes
per call (the one-parameter proofs carry `131168`; the floordiv universal
theorem's side condition is the same shape:
`131136 * (n.toNat + 1) + 131136 ≤ 18446744073709551600`).

So the obligation at this step is FALSE under the context as emitted: whatever
bounds `sp` relative to the frame (the walk's frame-bound hypothesis, the
`hbnd`-style side condition, or the post-prologue `sp` rather than init's) is
not in scope at the `omega` call — or the state's `sp` field is the one the
step does not move while the goal asks about the one it should.

## What was expected

Lean accepts the arm64 file, as it accepts the x86_64 one (the x86_64
generator's corresponding step proves the same obligation — compare the two
emissions at the same point in the walk).

## Exact next step

1. Regenerate the fixture (`def main(n: Int, m: Int) -> Int: return n + m`,
   arm64, `prove=True`) and read the declaration around `twoparams_proof.lean`
   line 3966 — which step of the walk emits it (the frame-bound / `go_exit_step`
   fuel arithmetic of `_gen_universal_e2e_cfg`, most likely the `hbnd`
   construction for the two-parameter entry).
2. Diff against the x86_64 emission of the same obligation (that backend
   passes): find which hypothesis the arm64 step omits from the `omega` call's
   context — the side condition on `n` (`131136 * (n.toNat + 1) + … ≤ 2^64-16`),
   or the `sp` invariant.
3. Fix the emission so the goal is true under the context it is asked in; do
   not "fix" it by weakening the goal (the frame bound is the theorem's
   content).
4. Re-measure through `check_proof_cached` on both backends, and check the
   one-parameter corpus (`formal/examples`) for the same omission — if the
   arm64 frame-bound step drops a hypothesis for arity 2, the arity-1 shape
   may be carrying it by accident (a `sp` that never moves) rather than by
   proof.

Do not pin this as `expect=` without a reason per subtest.