# FORMAL: string-literal programs get no proof on arm64 (pre-existing, found 2026-12-08)

## Status (2026-12-09)

**The model/generation half is fixed; the Lean half is not verified.**

Provenance, corrected 2026-12-09: this branch (`work/bug-formal-string-literal-proofs-refused-2`)
adds NO code change. Its base f1551ea98 is an ancestor of master and already contains the
generation fix, so the fix is inherited, not landed here. No pre-fix commit was bisected, so
there is no failing-before test in this branch; the tests below are the ones that pass now.

Re-measured 2026-12-09 at this branch's HEAD, under `tools/memslot.py --gb 8`:

- `python3 -m pytest -q test_formal_call_proof_gen.py -k TestStringValueInTheModel`
  → 9 passed, 1 skipped (the Lean typecheck, skip reason: no `lib/ProofLib.olean`), 35 subtests passed.

Measured on `work/bug-formal-string-literal-proofs-refused` at f1551ea98:

- `python3 -m pytest -q test_formal_call_proof_gen.py -k "tstring or refus or modelled or StringValue"`
  → 61 passed, 2 skipped (both skips are the Lean-library gate), 57 subtests passed.
- `-k TestStringValueInTheModel` → 9 passed, 1 skipped (the Lean typecheck).
- `compile_formal(printf_literal.mojo, arch='arm64', prove=True, check=False)`
  returns a result dict; no `NotImplementedError` / "no proof was generated" refusal.

So `printf_literal`, `len_of_literal_local`, `len_of_literal_direct` and
`return_literal` now build and generate a proof on arm64, and the x86_64 `return_literal`
generates too. I did NOT bisect a refusal to a sub-expression, because none reproduces.
I also did not check the bug at a pre-fix commit, so "was failing" rests on the doc's record.

**Not verified — the doc's Done-when condition:**

`test_the_generated_proofs_typecheck_on_both_machines` (the Lean typecheck of the generated
proofs on both machines) is SKIPPED because `lib/ProofLib.olean` is not built. Two attempts
to build it under `tools/memslot.py --gb 8` were killed for memory (RESOURCE, not a verdict):
- `formal.lean.ensure_library(lean, 'lib')` — 8 concurrent lean processes, breached 8 GB;
  left a 19.6 MB `lib/ProofLib.olean` (a complete build is ~27 MB, so do not trust it) and
  stale `*.buildlock` files.
- running the typecheck test — it also breached 8 GB at 9 procs.

**Exact next step:** on a machine budget that can hold the prooflib build (integrator, not a
light worker): the suite's `prooflib` job (`tools/suite.py`, memclass `module`, MEASURED_PEAK_GB
9.0 GB, which the 8 GB memslot cap cannot hold), then
`python3 -m pytest -q test_formal_call_proof_gen.py -k test_the_generated_proofs_typecheck_on_both_machines`
with the library built fresh (`rm -f lib/ProofLib.olean*` first). If both architectures
typecheck, delete this doc with a pinning commit and run `python3 tools/dangling_doc_refs.py --ratchet`.
If the typecheck fails, the generation fix is incomplete at the Lean level — record the
failing obligation here and fix the model.

## Done when

`test_the_generated_proofs_typecheck_on_both_machines` (in `test_formal_call_proof_gen.py`,
class `TestStringValueInTheModel`) runs and PASSES, not skipped, with `lib/ProofLib.olean`
built fresh. Then delete this doc.

## What I ran

`python3 -m pytest -q test_formal_call_proof_gen.py -k "tstring or refus or modelled"`
on a tree with NO change to `formal/arm64_proof_gen.py` (reverted via patch for
the comparison). Failing at HEAD, identically before and after my t-string guard:

- `TestStringValueInTheModel::test_both_architectures_build_and_generate_a_proof`
  for arm64 `printf_literal`, `len_of_literal_local`, `len_of_literal_direct`
- `TestStringValueInTheModel::test_the_generated_proofs_typecheck_on_both_machines`
  for arm64 and x86_64 `return_literal`
- `TestStringValueInTheModel::test_len_of_an_image_string_is_its_character_count`
  (the same `len_of_literal_local` gap)

`setUpClass` records `FormalBuildError: no proof was generated: the semantic
model has no value for something in this program ...` for the arm64 programs.

## Expected

Each program builds and its proof is generated on both architectures, as the
test file asserts (the test's own docstring says these are the string-value
programs the model must now state).

## Not yet known

Which expression the model refuses. The refusal message is generic, so the
trigger has not been identified. The x86_64 `return_literal` failure is a
separate symptom of the same class and was not investigated.

## Exact next step (corrected 2026-12-09)

The bisect step this section used to name is obsolete: the refusal does not reproduce
on master (see Status). The remaining work is the Done-when Lean typecheck only, and it
is an integrator job, not a light-worker one: the `prooflib` suite job (MEASURED_PEAK_GB
9.0 GB, `tools/suite.py`) must build `lib/ProofLib.olean` fresh, then run
`test_the_generated_proofs_typecheck_on_both_machines`. An 8 GB memslot cannot hold that build.
