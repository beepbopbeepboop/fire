# FORMAL: `two_prints` generated proof leaves an unsolved goal (and fails its Extern check)

Found 2026-12-10 while running `test_formal_call_proof_gen.py` for the
`FORMAL_condition_on_a_local_computed_earlier_proves_false` fix. It fails
identically with that fix reverted, so it predates it.

## What was run, what was seen

    python3 tools/memslot.py --gb 8 --label prefix-check -- python3 -m pytest -q \
        test_formal_call_proof_gen.py::TestLean::test_generated_proofs_typecheck_with_no_sorries

Result: `SUBFAILED(program='two_prints')`, with

    AssertionError: False is not true : two_prints: Extern ...
    two_prints_proof.lean:3932:128: error: unsolved goals

## Expected

The `two_prints` program's generated proof typechecks with `n_sorries == 0`, and
the Extern check passes.

## Next step

1. Re-run the single subtest and save the full failure text: the Extern
   assertion's detail, and the goal shown at `two_prints_proof.lean:3932:128`.
2. Identify which generator emits the tactic block at that line (the proof file
   is kept by `formal.build.compile_formal(..., prove=True, check=False)`).
3. Fix the emitter so the goal closes, and add a pinning assertion next to the
   existing Lean test. Do not mark the subtest `expect=` without a reason.
