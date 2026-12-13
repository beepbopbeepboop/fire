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

### Status 2026-12-11 (third round): PARTIAL fix landed; seq2 closed, bigbody's dead guards still open

**Landed** (`formal/arm64_proof_gen.py`, `_emit_dead_arm` and `_guard_facts`):

- The dead-taken guard closer no longer leads with a bare `native_decide`
  over the free entry state. It is
  `try simp only [hv_k…]` (the carried facts the guard's OWN block names,
  `_guard_facts(G)`), then `all_goals first | done | native_decide |
  ((repeat' split) <;> first | done | decide | bv_decide)`.
- The memory accessors are out of the unfold list, and the side-condition
  discharger is `first | decide | omega`, so the stack store-load reduces
  (`mem_read_after_write_u64` fires; the `(sp-16)+8` wrap goes to `omega`).
- `facts=()` callers (the DFS / terminal dead FALL arms) keep the closer
  `all_goals native_decide`; the unfold/discharger change is shared.

**Passes:** `TestTheNestedMergeWalkTypechecks` (seq2, `ok`, no sorries; the
Lean verdict is content-cached, so a repeat run replays it). The new pin
`test_the_dead_guard_arm_closes_on_the_path_facts` passes on this tree and
FAILS on master's generator (checked in a scratch worktree).

**Other bridge programs:** `TestBridgeTypechecks` (a `subTest` per program)
passes for every program except `bigbody`, measured on this change.

**Still open: `bigbody`'s guards 24, 28, 32, 36.** Their closers fail. Each
guard gets only its own block's fact (`hv_3`, `hv_4`, …), but the flag the
guard tests is computed from the running sum, which is spilled and reloaded
through earlier walk blocks, so the registers it reads are the ones named by
EVERY block on the walked path. Measured:

1. Own-block facts (landed): guard 20 closes; guards 24–36 fail with
   `bv_decide` "potentially spurious counterexample" and an unsolved
   `case pos` at the guard-36 bullet (`bigbody_proof.lean:14243`).
2. Path-wide facts (`_guard_facts` over the walked `hsid_{bi}`s): guard 36
   gets `hv_1..hv_6`, and all four guards close. But `repeat' split` over six
   `if`s is 2^6 leaves per guard, and the KERNEL then reports
   `(kernel) excessive memory consumption` on the continuation theorems
   `bigbody_cont_1..5`. Not landed: unverified on the other programs, and it
   fails the kernel.
3. Master's `bigbody` verdict is not available here: the Lean run is killed
   at the proof wall/CPU bound (`PROOF_CPU_S = 1500`, not env-raisable), so
   `TestBridgeTypechecks` is red on the unmodified generator too. This is a
   CPU kill, not a verdict, so the bigbody regression status of this change
   is not established either way.

**Next step.** Replace the split closer for multi-fact guards with a
non-splitting one. The dead flag is a bound on the path's carried values
(each `hv_k` is `if … then 1 else 0`), so prove a per-fact bound
`hb_k : (st).xR ≤ 1` (2 cases each, independent, no product), unfold the
flag to a bitvector form, and close with `bv_decide` / `omega` over those
bounds. That needs the flag unfolded to bitvector terms first; a bare
`bv_decide` fails because `arm64_adds_flags` is an opaque atom (step E in
round 2). Seq2 (~100 s) is the fast iteration target; `bigbody` is the
decider and must be run under the integrator's gate, not an agent quick
run, because of its CPU bound.

## Done when

`TestTheNestedMergeWalkTypechecks` passes (seq2 closes) AND `bigbody`'s
guards 24–36 close with no kernel memory error in `TestBridgeTypechecks`.
The first half landed 2026-12-11; the second is the open part above, so this
doc stays until it does.

### Status 2026-12-11 (fourth round): re-measured at HEAD, no new code; bigbody probe handed to the integrator

Checked this round (no generator change):

- `python3 tools/suite.py -j1 prooflib` (restores `lib/*.olean`, exit 0), then
  `python3 tools/memslot.py --gb 8 --label seq2-verify -- python3
  test_formal_eval_eq_mojo_bridge.py -v TestTheNestedMergeWalkTypechecks`:
  2 tests OK (`test_the_continuation_chain_typechecks_with_no_sorries`,
  `test_the_dead_guard_arm_closes_on_the_path_facts`); the Lean verdict is
  content-cached, so this replays the earlier green check on the same text.
- Generated `bigbody` (`_generate` into a scratch dir, python only). The
  guard-36 dead arm reads `try simp only [hv_6]` and then the closer
  `all_goals first | done | native_decide | ((repeat' split) <;> …)`. That is
  the own-block shape: `_guard_facts(36)` returns only `hv_6`. So the
  bigbody failure is the one the third round named, not a new one.

Not measured, and why: the residual goal after `try simp only [hv_6]` on
guard 36 (the exact flag expression the closer must prove). Reading it needs
a Lean run of the whole `bigbody` file to that line (the `fail "GOAL"` probe
right after `try simp only [hv_6]`), and that run is the heavy job the light
worker rules hand to the integrator; `TestBridgeTypechecks` is the decider.

**Next step (unchanged in substance, now concrete):** run the bigbody probe
once under the integrator's memory budget, record the goal, then write the
per-fact bound lemmas and the bitvector unfolding of `arm64_adds_flags` for
guard 36 as a candidate in `_emit_dead_arm`. Judge it only by
`TestBridgeTypechecks` (no kernel `excessive memory`, guards 24–36 closed).

### Status 2026-12-11 (fifth round): duplicate doc removed

A top-level duplicate doc filed the
same failure (same `seq2_cont_2` `hguard_8` site, same test) and was deleted as
a duplicate of this doc. Verified at HEAD (`ProofLib` restored via
`python3 tools/suite.py -j1 prooflib`, then
`python3 tools/memslot.py --gb 8 --label seq2 -- python3 test_formal_eval_eq_mojo_bridge.py -v TestTheNestedMergeWalkTypechecks`):
both tests OK, peak 4.1 GB, 96 s. The seq2 half of this doc is closed; the
open part is still `bigbody` guards 24-36 as described above. Carried over
from the deleted duplicate (reviewer, 2026-12-11):
`TestTheNestedMergeWalkTypechecks` is still not registered in
`tools/suite.py` (no `eval_eq_mojo_bridge` / `NestedMergeWalk` entry), so
registering it — or marking it `expect=` pointing at this doc — remains part
of closing this doc.

### Status 2026-12-13 (sixth round): PARTIAL — the three replan parts landed; the guards close; bigbody is still red on pre-existing terminal/kernel failures

The SPLIT parts are deleted with this landing. What landed, measured:

- **Part 1 (registration):** `formal-nested-walk` in `tools/suite.py`'s
  `proofs` bucket runs `TestTheNestedMergeWalkTypechecks` alone, `deps=
  ['preflight', 'prooflib']`, `mem='small'` from the measured 4.1 GB peak
  (row in `MEASURED_PEAK_GB`, `memwhy` naming the debt), no marker. The
  file's whole-file `UNREGISTERED` excuse in `test_suite.py` is deleted
  (the estate anti-rot requires it once a spec names the file);
  `test_suite.py` shows no new failure from the registration (549 passed /
  5 failed on the finished tree, the same 5 as clean HEAD — the 5 are pre-existing:
  two `test_gir_selfhost_worklist` estate/budget rows and the disabled
  census, measured identical on a clean HEAD worktree).
- **Part 2 (bounds):** `_emit_dead_arm` emits `hb_k : (st).xR ≤ bound`
  per fact (`rw [hv_k]; split <;> simp`), where the fact set is now
  path-wide cumulative (`_path_guard_facts`: guard `gi`'s own facts plus
  every earlier guard's and fall chain's, each `(k, register, max vT vF)`).
  Guard 36 carries `hb_1..hb_6`.
- **Part 3 (closer):** `all_goals first | done | native_decide |
  (try simp only [arm64_adds_flags, arm64_subs_flags,
  arm64_matches_condition]; bv_decide)`, with NO `(repeat' split)` for
  ≥2 facts (a single-fact guard keeps the split behind the deciders).
  Two measured spellings matter: the bounds are numerals (`≤ 1`), because
  `≤ UInt64.ofNat 1` makes `bv_decide` abstract the inner numeral as an
  opaque variable and the bound stops constraining ("potentially spurious
  counterexample … abstracted [1]"); and `bv_decide` does use the `hb_k`
  hypotheses (the `arm64_slt_iff_lt` precedent in `lib/ProofLib.lean`).
  `facts=()` arms keep the bare `all_goals native_decide` byte-identical
  (pinned on `condassign`).
- **Pins:** the seq2 pin now asserts the `hb_` lines, the bv closer, and
  no split; new `TestMultiFactDeadGuardBounds` (no Lean: guard-36 bounds
  before the closer, no split on guards 24–36, FALL arm unchanged) passes.
  `TestBridgeSimpset` (30 tests with the pin classes) passes; bigbody
  generates 1,144,355 bytes, under the 1,149,819 ceiling.
- **Seq2 Lean (the named quick test):** `TestTheNestedMergeWalkTypechecks`
  passes on the new text (2 tests OK, peak 4.1 GB — the registry row's
  figure, re-measured).

**Bigbody, measured this round** (`check_proof_cached` on the generated
file, 8 GB slot, once): the guards close. Master's run shows 8 "potentially
spurious counterexample" `bv_decide` errors at the four guard closers
(24/28/32/36); the new run shows none. The residual goals, measured
standalone per guard, are `¬arm64_adds_flags (st.x20 + … + st.x24) st.x25
>>> 3 &&& 1 = 1` (guard 36) and its prefixes — closed by the bounds.

**Still red on bigbody, both pre-existing on master** (same classes and
counts on the master-generated file, run the same way):
1. `cont_6`'s terminal leaves 64 unsolved `mem_read_u64` goals. The
   terminal emitter is unchanged by this fix; its second simp lacks the
   `(disch := first | decide | omega)` the guard arms carry, and the
   `(sp-16)+8` disjointness side conditions are the round-2 lesson.
2. `(kernel) excessive memory consumption` in the arm-frame / continuation
   theorems after `cont_6` (91 on master, 99 here before the `maxErrors`
   cutoff — same class, cutoff ordering).

So `TestBridgeTypechecks`'s bigbody subtest still fails and the Done-when
above is not met; this doc stays. **Next step:** the terminal discharger
(one line in `_emit_nested_terminal`'s second simp, then re-measure
bigbody + seq2), and the kernel-excessive proof-term size in the arm
frames — separate defects, both pre-existing. The guards themselves are
done: do not re-split them.

### Status 2026-12-13 (seventh round): PARTIAL — cont_6 terminal leaves closed (64 → 0); kernel-excessive class dispositioned as independent and pre-existing

**Landed** (`formal/arm64_proof_gen.py`, `_emit_nested_terminal`): the
terminal's first simp no longer carries `_VSP`, and the memory peel after
it carries the guard arms' discharger `(disch := first | decide | omega)`;
`_VSP` is applied after the peel (`try simp only [{_VSP}]`), so its
value-flow lemmas still reach whatever goal remains.

Measured, by bisection on a standalone replica of cont_6's terminal
(verbatim hsids + ret exit state, three discharger variants × simp-set
variants): the discharger alone changed nothing (64 unsolved
`mem_read_u64` goals in every variant). The peel never fired because
`_VSP`'s `u64_sub_sub` / `u64_sub_add` folds — bisected from the full
`_VALUE_SIMP` list down to exactly those two — rewrite each guard block
boundary's `sp` arithmetic into a different syntactic address form
(`sp - (0 + 16)`, `sp - (0 + 16 - 8)`, ...), so the ret epilogue's reads
no longer match the guard blocks' writes. `seq2` never diverged (one
guard block). With the folds moved after the peel, the peel fires on the
address forms the block definitions write.

**Before → after** (bigbody full-file `check_proof_cached`, 8 GB slot, one
run each): unsolved goals **64 → 0** (no `case pos` terminal failure; the
guard spurious-counterexample errors remain 0); errors now 100×
`(kernel) excessive memory consumption` + the `maxErrors` cutoff line.

**Kernel class — independent, pre-existing, not chased.** Distribution in
the after-run, mapped to declarations: `bigbody_cont_6` 1 (at its theorem
line), `bigbody_b40_arm{1..8}_frame` 8 each, `bigbody_cont_{3,4,5}` 12
each (`cont_2`/`cont_1` fall past the 100-error cutoff). The arm-frame
theorems are `_gen_win_frame` simp proofs with untouched emitters and
simp sets, and the same class with the same shape is on master (91
errors, first at `bigbody_b40_arm3_frame`): it is the kernel rejecting
proof terms that embed the fully unfolded 40-field state expressions
repeatedly, in declarations this round does not touch. One nuance,
recorded honestly: `cont_6` itself carries 1 kernel error in the
after-run and none was reported for it on master within the cutoff —
its proof term is now complete (master's had holes where the guards and
terminal failed), so the kernel now checks all of it and exceeds its
bound. Same class, same remedy (proof-term size in the continuation /
frame emitters), which is a separate program from the terminal address
forms. `TestBridgeTypechecks`'s bigbody subtest therefore still fails on
the kernel class alone, and the Done-when above is still not met; this
doc stays for that class only. The guards and the terminal are done:
do not re-split them, and do not move `_VSP` back into the first simp.

**Passes:** seq2 fresh Lean (`TestTheNestedMergeWalkTypechecks`, in the
32-test run with the pins); the registered `formal-nested-walk` suite job
(3/3 with preflight+prooflib, Lean verdict content-cached from the fresh
run); `TestBridgeSimpset` and `TestMultiFactDeadGuardBounds`, including a
new pin asserting the terminal's first simp carries no `u64_sub_add`
fold, the peel carries the guard discharger, and `_VSP` is applied only
after it. Formal-only touches; no stdlib gate step applies.
