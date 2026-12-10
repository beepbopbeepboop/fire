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
