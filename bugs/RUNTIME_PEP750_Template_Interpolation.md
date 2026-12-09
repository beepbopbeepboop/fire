# RUNTIME: PEP 750 — Template/Interpolation structs and constructors

Filed 2026-12-04 for gimple codegen lowering of t-strings.

## Summary

To properly lower `TstringLiteral` in the gimple backend, the runtime needs:
1. `MojoTemplate` struct definition
2. `MojoInterpolation` struct definition  
3. `mojo_template_new()` constructor
4. `mojo_interpolation_new()` constructor

## Required C API (runtime/fire_runtime.c/h)

### Struct Definitions
```c
typedef struct {
    char **strings;           // Array of string literals
    MojoInterpolation *interpolations;  // Array of interpolations
    int64_t count;            // Number of interpolations (strings = count + 1)
} MojoTemplate;

typedef struct {
    void *value;              // Evaluated expression value (boxed)
    char *expression;         // Source text of expression
    char conversion;          // 'r', 's', 'a', or 0 for none
    char *format_spec;        // Format specifier string (empty if none)
} MojoInterpolation;
```

### Constructor Functions
```c
// Create an Interpolation struct
MojoInterpolation *mojo_interpolation_new(
    void *value,           // The evaluated value (boxed word)
    char *expression,      // Source expression text
    char conversion,       // 'r', 's', 'a', or 0
    char *format_spec      // Format specifier (may be empty)
);

// Create a Template object from arrays
// strings: array of (count+1) string pointers
// interpolations: array of count MojoInterpolation pointers
MojoTemplate *mojo_template_new(
    char **strings,
    MojoInterpolation **interpolations,
    int64_t count
);

// Accessor functions (for interpreter/runtime use)
char **mojo_template_strings(MojoTemplate *t);
MojoInterpolation **mojo_template_interpolations(MojoTemplate *t);
int64_t mojo_template_count(MojoTemplate *t);
```

## Gimple Codegen Lowering

`emit_exprs.py:_lower_TstringLiteral` needs to:
```python
def _lower_TstringLiteral(gen, node) -> tuple[str, str]:
    parts = node.parts  # List of (kind, text, spec, conv)
    
    # Build strings array
    strings = []
    interp_exprs = []  # (expr_text, spec, conv)
    
    for kind, text, spec, conv in parts:
        if kind == 'lit':
            strings.append(text)
        else:
            interp_exprs.append((text, spec, conv))
    
    # For each interpolation:
    #   1. Evaluate the expression (gen.lower_expr on parsed expr)
    #   2. Apply conversion: 'r' -> repr, 's' -> str, 'a' -> ascii
    #   3. Apply format spec if present
    #   4. Create MojoInterpolation via mojo_interpolation_new
    #   5. Collect into array
    
    # Create strings array (interned)
    # Call mojo_template_new(strings, interpolations, len(interp_exprs))
```

## Formal Backend Impact

Once runtime support exists:
- Formal ARM64/x86_64 codegen should emit Template construction
- Proof generator should model Template/Interpolation (see FORMAL_PEP750_tstring_proof_model.md)

## Dependencies

Blocks:
- `CODEGEN_PEP750_tstring_gimple_lowering.md` — gimple lowering needs runtime
- `FORMAL_PEP750_tstring_proof_model.md` — formal model needs runtime types

## Status

### 2026-12-04: Filed
- Runtime structs: ❌ missing
- Constructors: ❌ missing
- Gimple lowering: ❌ placeholder only
- Formal codegen: ⚠️ partial (needs runtime)

### 2026-12-04: Runtime implemented
- Runtime structs: ✅ in `runtime/fire_runtime.h`
- Constructors: ✅ in `runtime/fire_runtime.c`
  - `mojo_interpolation_new()`
  - `mojo_template_new()`
  - `mojo_template_free()`
  - `mojo_template_strings()`
  - `mojo_template_interpolations()`
  - `mojo_template_count()`
  - `mojo_template_build_simple()` (simplified API for codegen)
- Compiles cleanly: ✅ `gcc -c runtime/fire_runtime.c`
- Gimple lowering: ✅ implemented (uses `mojo_template_build_simple`)
- Formal codegen: ⚠️ partial (models as string address)
- Stdlib rebuild: ⚠️ needs proper rebuild (stdlib build has errors)

### Next Steps
1. ~~Add struct definitions to `runtime/fire_runtime.h`~~ ✅
2. ~~Implement constructors in `runtime/fire_runtime.c`~~ ✅
3. ~~Update gimple lowering to use new runtime functions~~ ✅
4. Fix stdlib dylib rebuild (stdlib build has errors)
5. Test gimple backend with t-strings
6. Update formal backends