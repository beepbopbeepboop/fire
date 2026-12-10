# FORMAL: two out-of-image calls on SEPARATE paths still need a disjunction (refused by name)

Filed 2026-12-09 when the straight-line two-call refusal was lifted (4bc6a8084:
one halt address at the FIRST out-of-image call). That lift proves
`print(1); print(2)`. It does not cover a first call that only SOME inputs
reach, which is still refused as "behind a CONDITIONAL".

## What was run, what was seen

`test_formal_call_proof_gen.py::TestGeneratorSource::test_two_calls_on_separate_paths_are_refused_as_conditional`
(fixture `TWO_OPAQUE_CALLS`): each call sits behind `n > 0` / `n <= 0`.
The generator refuses with the reachability name, which is correct:
the theorem's premise "the run reaches the first call, for every input"
is false for half the inputs. The refusal text says the honest statement is
a disjunction over the paths, one terminal per call.

## Expected

A program whose out-of-image calls sit on different paths gets an arm64
proof whose universal theorem states a disjunction over the terminals
(one per call address, each closed where its condition selects it), instead
of a refusal. Until then the refusal stays by name, as it is.

## Next step

1. Decide the statement shape: `match` arms over the terminals, one per
   call, OR per-call reachability theorems closing each path at its own call
   (the trap-stop precedent in `_gen_universal_e2e_cfg`'s `bl` arm is the
   existing way to close a path at a terminal).
2. The walk's `bl` arm needs the second terminal's `hnone` fact over the
   concrete state (today a named leaf, not a sorry, so the shape is refused).
3. Replace the `_reached_without_a_condition` refusal for the two-path shape
   only; keep it for any shape the walk still cannot close.
4. Pin it with a test next to `test_two_calls_on_separate_paths_are_refused_as_conditional`,
   which must then be changed to assert the proof, not the refusal.

## Done when

`TestCallProofs::test_two_calls_on_separate_paths_are_refused_as_conditional`
in `test_formal_call_proof_gen.py` is rewritten to assert the PROOF for
`TWO_OPAQUE_CALLS` (a generated `.proof` whose universal theorem is the
disjunction over the two call terminals, with no `CONDITIONAL` refusal), and
it passes. This doc is then `git rm`'d in that commit.

## Status (2026-12-10): planning round — design and implementation guide

Nothing in the generator changed this round. The output is the guide below.

### Measured current state

- `python3 -m pytest -q "test_formal_call_proof_gen.py::TestCallProofs::test_two_calls_on_separate_paths_are_refused_as_conditional"`
  (via `tools/memslot.py --gb 8`): **1 passed in 5.86 s, peak 0.2 GB**. The
  refusal is still raised by `formal/arm64_proof_gen.py` at the
  `_reached_without_a_condition` check (about line 17949, message "behind a
  CONDITIONAL"). The test class is `TestCallProofs`, not `TestGeneratorSource`.
- The refusal is decided by the walk, not by Lean: the call-site code takes
  `_opaque` (the first out-of-image `BL` of the entry function, from
  `_unfollowable_calls`, about line 10405) and asks `_reached_without_a_condition`
  (about line 10626) whether that pc is reachable with no source conditional
  crossed. For `TWO_OPAQUE_CALLS` it is not, so the generator raises.
- The second terminal is NOT yet part of the statement. The reachability
  theorem `{f}_reaches_call_at_{first:#x}` (about line 18165) is emitted with
  `exit_at = first`, `prop = True`, `halt_only = True`, and the boundary note
  (about line 18196, "THE OTHER OUT-OF-IMAGE CALLS") names the rest only in prose.

### Correction to Next step 2

Step 2 says the second terminal's `hnone` fact is "a named leaf, not a sorry".
That is only true for an in-slice target. In the `bl` arm of
`_gen_universal_e2e_cfg` (about lines 13159-13225) an out-of-slice target
(`_hnone_ok`) is closed by `rfl` over the concrete code map (`hpc_{bi} ... := by
rfl`, then the `arm64_go_exit` unfold). The named leaf
(`_cfg_leaf(... "trap-stop-hnone", "first | done | sorry")`, about line 13264)
is the in-slice branch only. So the out-of-image second call needs no new
machinery for `hnone`. This is read from the code, not yet run on the two-path
fixture; confirm it when the implementation lands.

### Decision needed: statement shape

Two options. **Recommendation: (b).**

(a) One `match` with one arm per terminal. This needs `_gen_universal_e2e_cfg`
to take two `exit_at`s and pick the terminal per path. It is the same move the
trap stop already needs, and the current code refuses it for that reason
("one `match` is one shape", about line 17931).

(b) Per-call conditional reachability theorems plus one disjunction theorem.
Emit `{f}_reaches_call_at_{pcA}` with a premise that selects path A (the
`cond_branches` condition that leads to A, as the walk already knows it), and
`{f}_reaches_call_at_{pcB}` likewise for B. Then `{f}_reaches_some_call` states
`reaches A ∨ reaches B` and is proved by case-splitting on the source condition.
Each terminal reuses the single-terminal machinery unchanged; only the
disjunction theorem is new. This is less code and keeps every emitted
`exit_at` a single pc, which is what the rest of the walk already assumes.

Readings to lay out for the decider: under (a), `_reached_without_a_condition`
is kept for shapes the walk still cannot close; under (b) it is per-path, so
the refusal is replaced by a per-path reachability check
(`_reached_without_a_condition(... pc=A)` on the path where the condition holds,
and `pc=B` where it does not).

### Implementation plan (for option b)

1. `formal/arm64_proof_gen.py::_reached_without_a_condition`: add a helper that
   returns, for each out-of-image call pc, the source-condition edge set that
   selects it (reuse the `(block, crossed)` walk; return the path's crossed
   conditions instead of a bool). Keep the bool function as a thin wrapper so
   its existing tests (`test_formal_call_proof_gen.py` near line 11466) still hold.
2. Call site (about line 17949): replace the single `raise` for the two-path
   shape only. Build one `exit_at` theorem per out-of-image call whose
   reachability is conditional on its selecting path, and one disjunction
   theorem. Leave the raise for any shape the helper still cannot close.
3. Assembly (about line 18160-18200): emit the disjunction theorem and update
   the boundary note so it names both terminals and the disjunction, not only
   "THE OTHER OUT-OF-IMAGE CALLS".
4. Tests: rewrite `test_two_calls_on_separate_paths_are_refused_as_conditional`
   (line 5215) to assert a generated proof and the disjunction theorem name,
   and assert no "behind a CONDITIONAL" refusal. Keep
   `test_two_straight_line_calls_are_proved_and_the_boundary_names_both`
   (line 5266) unchanged: it is the one-call-unconditional case and must still
   pass.
5. Lean: `TestLean.test_generated_proofs_typecheck_with_no_sorries` covers the
   proof. It is heavy (lean), so it is the integrator's run, not a light
   worker's. The disjunction's Lean proof is the only new Lean obligation.

### Tests that prove it

- Quick (light): the rewritten line-5215 test passes; the line-5266 test still
  passes; the `_reached_without_a_condition` unit tests (line 11466) still pass.
- Integrator (heavy, not run here): the `prove=True` + `check=True` path for
  `TWO_OPAQUE_CALLS` typechecks with no `sorry` in the new theorem; the
  `compile_stdlib`/gate per the owner's usual run.

### Not verified this round

I did not generate the `.proof` for `TWO_OPAQUE_CALLS` and read its text, and I
did not run Lean. The guide's claims about the `bl` arm (the `rfl` closure of
the out-of-slice `hnone`) come from reading the code and must be checked at
implementation time.

## Status (2026-12-10, round 2): partial — step 1 infrastructure landed

**Landed** (`formal/arm64_proof_gen.py`, `test_formal_call_proof_gen.py`):

- `_must_source_selections(code, base, func_entry, func_end, cond_branches)`:
  forward MUST-analysis over the same `_cfg_blocks` walk. Per block start, the
  `(branch_pc, taken)` source-condition edges EVERY path from the entry crosses.
  Edges follow `_reached_without_a_condition`'s rules (`b`/`cbz` successors,
  `seq` by address, `bl` has no successor). Intersection at joins; terminates.
- `_source_selections_for_pc(...)`: the same, for the block containing `pc`
  (`None` when no path reaches it).
- Tests: `TestTheMustSelectionsAreTheEdgesEveryPathCrosses` (4 cases: each arm
  carries its own direction; a join forgets direction; a non-source branch adds
  nothing; an unreached pc is None). Synthetic encodings, no Lean.
- `_reached_without_a_condition` is UNCHANGED. The MAY walk (some path crosses no
  source condition) and this MUST analysis answer different questions and both
  are needed; the bool walk keeps its existing tests.

**Verified:** `python3 -m pytest -q test_formal_call_proof_gen.py -k "MustSelections
or ReachedWalk or two_calls_on_separate or two_straight"` under
`tools/memslot.py --gb 8`: 8 passed, peak 0.1 GB.

**Not done (the refusal still fires; the doc's Done-when is NOT met):**

- Step 2 (call site, `generate_arm64_proof` ~line 17949): still `raise`s for
  `TWO_OPAQUE_CALLS`. The must-selections for its two calls are NOT yet checked
  on the real binary. The expected result is `{(cbz_n, True)}` and
  `{(cbz_n, False)}`, but that is a prediction, not a measurement.
- Step 3 (assembly, ~line 18160-18200): no disjunction theorem is emitted and the
  boundary note still names only the first terminal.
- Step 4: `test_two_calls_on_separate_paths_are_refused_as_conditional` is not
  rewritten; it still asserts the refusal, which is correct until step 2 lands.
- Lean: the disjunction's proof is unwritten and unchecked. `lib/ProofLib.olean`
  is not built in this tree, so no `lean` check of a generated file was run.
  The integrator must run `TestLean` once step 2-3 exist.

**Next step:** measure the must-selections for `TWO_OPAQUE_CALLS` on the real
image (one `compile_formal` run, prove=False is enough to get `info`), confirm
they are disjoint and each non-empty, then write the disjunction emission against
them (step 2 and 3 together, because the raise and the theorem are one change).

## Status (2026-12-10, round 3): partial — step 2's premise measured on the real image

Still refused: `TWO_OPAQUE_CALLS` raises the CONDITIONAL refusal (`compile_formal`
with `prove=True`, 2.5 s, peak 0.1 GB). The Done-when is NOT met, so the doc stays.

**Measured** (`_must_source_selections` over `_proof_code_slice` of the built
image, `cond_branches = {0x100000784}`):

- call A, `0x100000798`, is in block `0x100000788`; its must-selection is
  `{(0x100000784, False)}`.
- call B (the `else` printf) is in block `0x1000007a4`; its must-selection is
  `{(0x100000784, True)}`.
- The two sets are non-empty, disjoint, and take opposite arms of the one
  condition. The prediction in round 2 was right.

**Landed:** `test_formal_call_proof_gen.py::TestTheTwoPathCallsSelectDisjointEdgesOnTheRealImage`
pins that measurement on the real image (`prove=False`, no Lean). 7 quick tests
pass under `tools/memslot.py --gb 8`: the new test, the two `two_calls_on_separate`
/ `two_straight` tests, and the four must-selection unit tests.

**Still missing (step 2 and 3 together, unchanged from round 2):**

1. Emit the per-call premises and the disjunction. Reuse `_gen_universal_e2e_cfg`
   per terminal. Terminal B needs an `exit_at` of `B`'s call address; the
   `else` path must be closed there (the `bl` arm, `rfl` closure of the
   out-of-slice `hnone`, unconfirmed on this fixture).
2. Replace the raise at the call site (~line 18042) for this two-path shape only.
3. Assembly: a `{f}_reaches_some_call` theorem stating `reaches A ∨ reaches B`,
   and a boundary note that names both terminals.
4. Rewrite `test_two_calls_on_separate_paths_are_refused_as_conditional` to
   assert the generated proof and the disjunction theorem name.

Lean has not been run on any of this. The integrator runs `TestLean` once 1-3
exist.
