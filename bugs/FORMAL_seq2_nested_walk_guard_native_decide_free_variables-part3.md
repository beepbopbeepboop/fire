# FORMAL: close multi-fact dead stack-floor guards with bitvector bounds, not a split

Part 3 of 3 of the replan of
`bugs/hard/FORMAL_seq2_nested_walk_guard_native_decide_free_variables.md`
(see its SPLIT line). Depends on part 2 (the `hb_k` bound lemmas it emits).

## Goal

Replace the `(repeat' split)` closer for multi-fact dead guards with a
non-splitting one, so `bigbody`'s guards 24–36 close without the 2^K
case blowup that the kernel rejects. Each guard's dead flag is a bound on
the path's carried values, so the closer should:

1. unfold the flag's `arm64_adds_flags` / `arm64_matches_condition`
   application to a bitvector form (the doc's round-2 step E showed a bare
   `bv_decide` fails because `arm64_adds_flags` is an OPAQUE atom: the
   unfolding is required, not optional);
2. close with `bv_decide` or `omega` over the `hb_k` bounds from part 2.

The `facts=()` closer (`all_goals native_decide`) and the single-fact seq2
closer are unchanged in behaviour: `native_decide` stays first, so what
it already closes still closes.

## Acceptance

- Seq2 (`TestTheNestedMergeWalkTypechecks`): Lean accepts the walk with
  no sorries. This is the regression check for the single-fact and
  two-fact shapes this part touches.
- The multi-fact closer is emitted without `(repeat' split)` for any
  guard with K >= 2 facts, and the pin from part 2 still passes.
- `bigbody`'s guards 24–36 close with no `(kernel) excessive memory
  consumption` in `TestBridgeTypechecks`. THIS is the decider for the
  original doc. It is an integrator run (`PROOF_CPU_S = 1500`, memory
  bound); a worker does not run it. If this part lands without it, its
  commit says "unverified against bigbody" and the original doc stays.

## Done when

`python3 tools/suite.py -j1 prooflib` (restores `lib/*.olean`, a CAS hit,
~1 s), then, under the memory slot:

`python3 tools/memslot.py --gb 8 --label seq2-p3 -- python3 test_formal_eval_eq_mojo_bridge.py -v TestTheNestedMergeWalkTypechecks`

Both tests OK (the Lean check and the part-2 pin), no sorries. Peak was
4.1 GB, ~96 s on 2026-12-12. This is the one quick test. The bigbody
verdict is NOT part of this part's Done-when; it is the integrator's, and
is listed under NOT DONE if it is not run.

## Notes for the worker

- Measured dead ends (round 2 of the original doc): step E (bare
  `bv_decide` on the doc's proposed closer) fails; mem names left in the
  unfold list block the store-load; `disch := decide` cannot prove the
  `(sp-16)+8` wrap, `omega` can. Keep the mem-unfold removal and the
  `first | decide | omega` discharger that are already landed.
- The per-guard fact set is `_guard_facts(G)`, which currently returns
  only the guard's own block's `hv_k` (third round). Part 3 may need the
  path-wide set for bigbody guard 36 (`hv_1..hv_6`); re-measure, do not
  assume.
- Lean output on a bigger program is large: pipe it through `tail`/`grep`
  and write the goal to `.tmp/`, not the terminal.
