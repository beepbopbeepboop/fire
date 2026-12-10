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

## Required Work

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
- the PEP 750 t-string gimple-lowering bug (deleted with its fix) — runtime Template support needed first
- Stdlib rebuild to include template functions

### Next Steps
1. Fix stdlib rebuild
2. Test gimple backend with t-strings once stdlib is fixed
3. Add Template/Interpolation types to Lean library
4. Update proof generator to emit Template construction
5. Add Template/Interpolation to formal codegen