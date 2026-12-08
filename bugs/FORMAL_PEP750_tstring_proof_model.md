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

## Done when

A `def main(n) -> Int` program with `t"n={n}"` used as a value gets a proof
generated on both arm64 and x86_64 whose model term is the Template the machine
builds (not the placeholder address), and the t-string refusal test
`test_a_tstring_is_refused_not_modelled_as_its_placeholder_address` is replaced
by that test. Until then the refusal guard is the honest state.
