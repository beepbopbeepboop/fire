# FORMAL: string-literal programs get no proof on arm64 (pre-existing, found 2026-12-08)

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

## Exact next step

Run `formal.build.compile_formal(<path>, arch='arm64', prove=True, check=False)`
on `printf_literal` directly and bisect the `_expr_go` / `_call_go` refusal
(the `NotImplementedError` text it raises) to the sub-expression that has no
model. Fix the model if it is a real gap, or the program if the refusal is
correct and the test is stale.
