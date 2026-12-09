# FORMAL_bigbody_generation_refuses_same_image_call: `bigbody` proof generation refuses on master (same-image call at pc == target)

## What was run

On master at `a5f19dd20` (and identically on the tree that lands
`work/bug-formal-eval-eq-mojo-bridge-red-on-he-5`/`-he-3` rounds 1-6 onto
that master):

```
python3 tools/memslot.py --gb 8 --label bridge-full-master -- \
  python3 -m pytest test_formal_eval_eq_mojo_bridge.py \
  -k "not BridgeTypechecks" -q
```

and, to isolate generation from the test assertions, a direct
`formal.build.compile_formal(src, arch="arm64", prove=True)` of
`PROGRAMS["bigbody"]` from `test_formal_eval_eq_mojo_bridge.py`.

## What was seen

Generation refuses; no proof file is produced (`self.proofs["bigbody"]`
is `None` in `TestBridgeSimpset.setUpClass`):

```
NotImplementedError: same-image call: the call at 0x100000984 -> 0x100000984
cannot be followed by this walk, and .
```

raised from `emit_block`'s `bl` arm in
`formal/arm64_proof_gen.py::_gen_universal_e2e_cfg` (the
`_is_intralocal(entry)` / `_intra_returns` refusal), wrapped as
`formal.build.FormalBuildError: no proof was generated ...`.

The same refusal shape (call pc == call target, empty `_intra_why`)
hits the spill fixture in
`TestAConditionalExpressionIsAValue.test_a_spill_is_not_attributed_to_the_conditional_expression`
(`0x1000007c0 -> 0x1000007c0`). Neither program contains a call in its
source: `bigbody` is six independent `if (n & 2**k)` arms returning a
sum, and the spill program is twelve locals and a sum.

Measured failure census on pure master (2026-12-08, command above):
`8 failed, 23 passed, 7 skipped`. Every failure is this refusal:
`test_every_program_generates_a_bridge` (bigbody subtest),
`test_a_many_condition_bridge_is_split_once`,
`test_step_lemma_facts_are_decided_and_decoded_not_recomputed`,
`test_the_block_advance_applies_its_runs_certificate_once`,
`test_the_block_prefix_is_not_reproved_per_self`,
`test_the_code_image_is_read_per_block_not_walked_flat`,
`test_the_decode_lemmas_stop_at_the_executable_region`, and the spill
test above. On the landing tree the same 8 fail, plus the two landed
pins that read `bigbody`
(`test_the_block_advance_and_identity_are_declared_per_block`,
`test_the_state_summaries_are_declared_per_block_for_x0`) — they fail
at `_read(self.proofs["bigbody"])` with `path is None`, before any
assertion about `_adv`/`_eq`/`_sum_x0`; the same assertions pass on
the `elif3`/`ifonly`/`condassign` fixtures, which still generate.

At the branch's base (`07514d385`, 2026-11-23) `bigbody` generated
fine (55,788 lines, measured in part2 round 1). The regression is
therefore in `07514d385..master` — among its 17 commits touching
`formal/arm64_proof_gen.py` (`8acf369df` named step facts,
`06b35f103` `_gen_wp_walk`, the dec-while series, the fib commits,
`281b2e4eb` Mach-O linker, `b6bfb06fb` PEP 750) or in codegen/linker
commits among the 1,258 in that range that changed the image the
walk sees. Which one is not yet identified; that identification is
the next step, not a conjecture to bake in here.

## What was expected

`bigbody` and the spill program generate proofs (as at `07514d385`),
and the seven `TestBridgeSimpset` tests that read `bigbody` reach
their assertions.

## Exact next step

1. Bisect generation of `PROGRAMS["bigbody"]` between `07514d385`
   (generates) and master `a5f19dd20` (refuses) over
   `formal/arm64_proof_gen.py` and the codegen/linker inputs to the
   image; the first refusing commit is the suspect set.
2. At that commit, inspect which block the walk's `bl` arm is
   visiting when it raises (block start, kind, targets), why its
   target equals its own pc, and why `_intra_returns` has no entry
   for it while `_intra_why` is empty — the refusal should name a
   reason. `_cfg_blocks` spans "every function from the entry to the
   image's last `RET`"; check whether the visited block is such a
   spanned tail block and whether the walk should reach it at all
   for a call-free source program.
3. The fix must make the bigbody-reading pins reach their assertions
   again without weakening them; `test_the_block_advance_and_identity_are_declared_per_block`
   and `test_the_state_summaries_are_declared_per_block_for_x0`
   (landed with the rounds 1-6 merge) are ready-made witnesses, as
   are master's own `test_the_block_prefix_is_not_reproved_per_self`
   and `test_the_block_advance_applies_its_runs_certificate_once`.

Related, still open on their own terms:
`bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2.md` (the
compositional walk; its Done-when test still does not exist) and
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head.md` (the parent
bridge doc; `bigbody`'s Lean-side cost there predates this refusal).
