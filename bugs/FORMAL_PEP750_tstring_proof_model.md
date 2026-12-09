# FORMAL: PEP 750 t-strings — proof model lacks Template/Interpolation types

Filed 2026-12-04 after initial PEP 750/765 implementation.

## Symptom

The formal proof model (`formal/arm64_proof_gen.py`) recognizes `TstringLiteral` in:
- `_expr_go()` — models as string address (same as f-string)
- `_known_string_length()` — returns length of decoded template text

But it does NOT model:
- `Template` object with `strings` tuple and `interpolations` tuple
- `Interpolation` objects with `value`, `expression`, `conversion`, `format_spec`
- The semantic relationship between the template parts and the interpolation values

This means:
1. Programs using `t"..."` with interpolations can build with `--no-prove` but proof generation will fail or be incomplete
2. The Lean model has no `Template` or `Interpolation` types
3. Theorems about template string behavior cannot be stated or proven

## Root Cause

The Lean library (`lib/ProofLib.lean`) and the proof generator (`formal/arm64_proof_gen.py`) only have:
- String literals → modeled as `UInt64` (address)
- f-strings → modeled as string address (no structured representation)

No `Template`/`Interpolation` types exist in Lean, and the proof generator emits a simple string address term for `TstringLiteral`.

## Required Work (as filed; see Status for what has since landed)

### Lean Library (`lib/ProofLib.lean`):
1. Define `Template` structure:
   ```lean
   structure Template :=
     (strings : List String)
     (interpolations : List Interpolation)
   ```
2. Define `Interpolation` structure:
   ```lean
   structure Interpolation :=
     (value : UInt64)
     (expression : String)
     (conversion : Option Conversion)  -- 'r', 's', 'a'
     (format_spec : String)
   ```
3. Add `mojo_template_new` and `mojo_interpolation_new` specifications
4. Add lemmas about Template construction and field access

### Proof Generator (`formal/arm64_proof_gen.py`):
1. Update `_expr_go` for `TstringLiteral` to emit Template construction:
   - Evaluate each interpolation expression
   - Build list of string terms and interpolation terms
   - Emit call to `mojo_template_new`
2. Update formal codegen to emit proper Template construction (not just string address)

## Status

### 2026-12-04: Filed
- Proof model: ⚠️ partial (models as string address only)
- Lean types: ❌ missing
- Proof generator: ⚠️ partial

### 2026-12-04: Progress
- Runtime support: ✅ `mojo_template_build_simple()` implemented
- Gimple lowering: ✅ implemented
- Parser/Interpreter: ✅ complete with full self-documenting support
- Stdlib rebuild: ⚠️ stdlib dylib build has errors

### Depends On
- `CODEGEN_PEP750_tstring_gimple_lowering.md` — runtime Template support needed first
- Stdlib rebuild to include template functions

### Next Steps
1. Fix stdlib rebuild
2. Test gimple backend with t-strings once stdlib is fixed
3. Add Template/Interpolation types to Lean library
4. Update proof generator to emit Template construction
5. Add Template/Interpolation to formal codegen
### 2026-12-08: Partial fix — the proof model refuses t-strings

What the code actually does, measured before the change: `_expr_go` answered a
`TstringLiteral` with `(UInt64.ofNat <address of "n={k}">)`. The address came
from the intern table, which holds the PLACEHOLDER text the formal codegen
emits for a t-string (`_lower_TstringLiteral` in `formal/arm64_codegen.py` and
`formal/x86_64_codegen.py` interns `n={k}` as a plain `char *`). So the proof
was a theorem about that placeholder, not about a `Template` — the same
false-proof class `_str_addr_term`'s docstring forbids. `_known_string_length`
answered `len("n={k}")` for the same reason.

Landed (partial, behaviour-changing):
- `formal/arm64_proof_gen.py::_expr_go` now REFUSES a `TstringLiteral` by name
  (NotImplementedError saying its value is a Template).
- `formal/arm64_proof_gen.py::_known_string_length` returns None for a
  `TstringLiteral` (no fabricated length).
- Regression test `test_a_tstring_is_refused_not_modelled_as_its_placeholder_address`
  in `test_formal_call_proof_gen.py::TestGeneratorSource`: FAILS before, passes
  after; a plain string with the same text still gets its address (control).

Correction to the Status above: the Lean `Template`/`Interpolation` structures
DID land (commit dd1cb2882, `lib/ProofLib.lean` ~L946-975). The Lean types are
not the blocker. Still missing: `mojo_template_new` / `mojo_interpolation_new`
specs, lemmas, and any Template value on the machine.

Not done (the real fix, in order):
1. Formal codegen (arm64 AND x86_64) must build a Template object for a
   `TstringLiteral` instead of interning the placeholder text. Needs the runtime
   struct/constructor from `bugs/RUNTIME_PEP750_Template_Interpolation.md`.
2. Proof model: model that Template value (a term over `Template.mk strings
   interps`), and state `mojo_template_new` as its spec in `lib/ProofLib.lean`.
3. Then remove the refusal guard added above and replace its test with a
   proof-level one: a program `t"n={k}"` builds, its proof generates, and the
   model's term equals the machine's Template.

### 2026-12-08 (second round): placeholder killed — t-strings refused at build; Lean constructor specs landed

Measurement first, because it changed the shape of the work: the parser does
NOT spell a t-string as the interpolated `StringLiteral` an f-string keeps.
`fire_compiler` parses `t"n={n}"` into a `TstringLiteral` node with parsed
`parts`, and `formal/model/strings.py::is_interpolated_literal` asks only
about `StringLiteral` — so `refuse_interpolated_literals`, the shared
pipeline refusal both backends live by, walked past every t-string in every
program. Both emitters' synthetic-literal arms were therefore reachable from
real builds: `var t = t"n={n}"` built on both architectures, ran, and held
the placeholder text `n={n}` (measured via `compile_formal(..., prove=False)`;
`prove=True` refused on arm64 per the guard above and emitted the identity
fallback NOTE on x86_64). The corpus rows that pin the intended behaviour
already existed and were red: `test_formal_run.py::tstring_literal_refused`
and `tstring_refusal_says_its_field_is_a_template` both failed with "BUILT a
construct that has no representation", and the interpolated census in the
same file read the corpus through the same StringLiteral-only predicate and
reported 0 t-strings in a corpus holding them.

Landed (behaviour-changing, both architectures):
- `formal/model/strings.py`: `is_tstring_literal` names the node class, and
  `refuse_interpolated_literals` refuses a `TstringLiteral` with the shared
  `interpolated_literal_refusal` message (whose t-string kind and TEMPLATE
  sentence were written for this construct and simply never reached it).
  The pipeline position covers executable and dylib builds and parameter
  defaults on both front ends, before any emitter runs. A field-less
  t-string is refused too: it is a Template with zero interpolations, not
  the plain literal a field-less f-string folds into.
- `formal/arm64_codegen.py` / `formal/x86_64_codegen.py`: the placeholder
  arms (synthetic plain literal interned as `char *`) are replaced with the
  same refusal, for a caller that reaches an emitter without the pipeline.
  No image this path emits can now hold placeholder text for a t-string.
- `lib/ProofLib.lean`: the constructor structure step 2 needs, landed
  definitional (no `sorry`): `mojo_interpolation_new`,
  `mojo_template_new`, `conversionOfChar` (runtime byte → `Conversion`),
  field-access lemmas, `mojo_template_new_length_relation`
  (`strings.length = interpolations.length + 1` preserved) and
  `mojo_template_new_round_trip`.
- Tests: `test_formal_run.py` rows `tstring_used_as_a_value_is_refused`
  (value position) and `tstring_with_no_field_is_still_a_template` added
  beside the existing t-string rows — all four FAIL before, PASS after,
  with the f-string refusal/fold/guard rows unchanged; the census reader
  now admits `TstringLiteral` nodes and measures 59 t-strings in 24 files
  (section PASS=6 FAIL=0, was the pre-existing FAIL above). The proof-gen
  refusal test's wording updated to the present truth.

Not done (the real fix, renumbered):
1. Formal codegen builds a Template instead of refusing. The runtime
   constructors exist and ARE linked into formal Mach-O images
   (`mojo_template_new`/`mojo_interpolation_new` in the `fire_runtime_*.o`
   objects on the link line — `nm`-measured), so this is now an emitter
   program, not a runtime one: parse each part's expression text, evaluate
   it, build the strings/interpolations arrays in storage that survives
   the extern calls, call the constructors, on arm64 and x86_64 (Mach-O
   and ELF), plus `len`/member semantics for Template values, which today
   would read a Template pointer as a `char *`.
2. Proof model: model that Template value (extern contracts for the two
   constructors in `lib/Extern.lean` as hypotheses, since the machine
   model cannot step a `BL` out of the image; the `main_go` term cites
   `mojo_template_new`/`mojo_interpolation_new` from `lib/ProofLib.lean`).
3. Remove the three refusals (pipeline, both emitters, proof generator)
   and replace the refusal tests with the Done-when proof-level test.

Integrator note: 24 stdlib files contain t-strings (census above). Programs
importing them now refuse at build instead of building with placeholder
semantics; a formal-sweep ratchet keyed on build-vs-refuse counts may need
its baseline moved for exactly those files.

## Done when

A `def main(n) -> Int` program with `t"n={n}"` used as a value gets a proof
generated on both arm64 and x86_64 whose model term is the Template the machine
builds (not the placeholder address), and the t-string refusal test
`test_a_tstring_is_refused_not_modelled_as_its_placeholder_address` is replaced
by that test. Until then the refusal guard is the honest state.
