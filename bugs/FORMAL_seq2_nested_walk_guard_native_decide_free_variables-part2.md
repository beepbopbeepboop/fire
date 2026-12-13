# FORMAL: emit per-fact bound lemmas for multi-fact dead stack-floor guards

Part 2 of 3 of the replan of
`bugs/hard/FORMAL_seq2_nested_walk_guard_native_decide_free_variables.md`
(see its SPLIT line). Parts 2 and 3 are sequential: part 3 closes the
guard with the bounds this part emits. This part changes only the
generator's text, and proves it with a text pin.

## Goal

The open half of the original doc is `bigbody`'s dead stack-floor guards
24, 28, 32, 36 (`formal/arm64_proof_gen.py`, `_emit_dead_arm` and
`_guard_facts`). Their flag is computed from the running sum, which is
spilled and reloaded through earlier walk blocks, so each guard reads
several carried facts `hv_k : st.xR = if … then 1 else 0`. Today
`_emit_dead_arm` only rewrites the carried facts the guard's own block
names, and then closes with `(repeat' split)` over the remaining `if`s.
With six facts that is 2^6 leaves per guard, and the kernel reports
`(kernel) excessive memory consumption` on `bigbody_cont_1..5` (see the
third round in the original doc). The path-wide variant was measured as
the failing one; this part does not change which facts are rewritten.

What this part adds: for each carried fact a guard reads, the emitter
states the bound as its own lemma, `hb_k : st.xR ≤ 1` (two cases each,
independent, no product), proved from `hv_k` by `split <;> omega` or the
same shape, and emits those lemmas before the closer. Nothing splits on
them yet; part 3 uses them. The `(repeat' split)` closer is NOT removed
here (that is part 3's change), so seq2 behaviour is unchanged by this
part.

## Acceptance

- For a dead guard with K facts (`facts=` non-empty), `_emit_dead_arm`
  emits one `hb_k` bound lemma per fact, each named after the fact it
  bounds (`hb_<k>`), placed before the dead-arm closer.
- For `facts=()` callers (the DFS / terminal dead FALL arms), the emitted
  text is byte-identical to master's. Check it: generate those arms before
  and after and `cmp` the emitted text, or assert in the pin that the
  FALL-arm text is unchanged.
- `TestTheNestedMergeWalkTypechecks`'s seq2 text is unchanged apart from
  the added `hb_` lines (the seq2 Lean verdict is not re-run by this part).

## Done when

A text pin in `test_formal_eval_eq_mojo_bridge.py`, in a NEW class that
does not run Lean: its `setUpClass` only calls the pure-python generator
(`_generate`), and it must not inherit the `setUpClass` of
`TestTheNestedMergeWalkTypechecks`, which runs the seq2 Lean check:

`python3 test_formal_eval_eq_mojo_bridge.py -v TestMultiFactDeadGuardBounds`

The pin generates the `bigbody` program (`PROGRAMS` entry), finds the
guard-36 arm (`have hguard_36 : ¬`) and asserts it contains `hb_6 :` (the
bound for the fact `hv_6`) before the closer. It must FAIL on master's
generator and PASS on this part's.

This pin proves the emitted shape, not that bigbody closes. Closure is
judged by the integrator's `TestBridgeTypechecks` run under its own memory
budget (`PROOF_CPU_S = 1500`, not raisable by an agent), which the original
doc's Done-when still requires. Say so in the commit message.
