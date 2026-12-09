# CODEGEN: PEP 750 t-strings — gimple backend emits plain string, not Template object

Filed 2026-12-04 after initial PEP 750/765 implementation.

## Symptom

When compiling `t"hello {x} world"` with `fire.py build` (gimple backend), the generated code emits a plain `char *` string address instead of constructing a `Template` object with proper interpolations.

The parser correctly creates `TstringLiteral` nodes with structured parts:
```python
TstringLiteral(parts=[('lit', 'hello ', '', ''), ('expr', 'x', '', ''), ('lit', ' world', '', '')])
```

The interpreter correctly evaluates to `MojoTemplate` with `strings` and `interpolations`.

But the gimple codegen (`emit_exprs.py:_lower_TstringLiteral`) currently just concatenates literal parts and emits a string address — interpolation expressions are not evaluated, no `Template` is constructed.

## Root Cause

`_lower_TstringLiteral` in `mojo/backend_gimple/emit_exprs.py` is a placeholder:
```python
def _lower_TstringLiteral(gen, node) -> tuple[str, str]:
    parts = node.parts
    plain = ''
    for _pk, _pv, _ps, _pc in parts:
        plain += _pv
    escaped = gimple_ctypes._c_escape(plain)
    temp = gen._new_val('char *', f'{gen._intern_string(escaped)}')
    return 'char *', temp
```

It needs to:
1. Evaluate each interpolation expression (`node.parts` where `kind == 'expr'`)
2. Apply conversions (`!r`, `!s`, `!a`) and format specs (`:>10`)
3. Build array of string literals and array of `MojoInterpolation` structs
4. Call `mojo_template_new(strings, interpolations, n)`

## Required Runtime Support

Need to add to `runtime/fire_runtime.c`:
- `mojo_template_new(char **strings, MojoInterpolation *interpolations, int64_t n)` — constructs `Template` object
- `mojo_interpolation_new(void *value, char *expression, char *conversion, char *format_spec)` — constructs `Interpolation` struct
- `MojoTemplate` and `MojoInterpolation` struct definitions

## Formal Backend Status

Formal ARM64/x86_64 codegen emits string address (same as gimple placeholder). Proof model (`arm64_proof_gen.py`) recognizes `TstringLiteral` in `_expr_go` and `_known_string_length` but models it as a string address, not a Template with structured parts.

## Status

### 2026-12-04: Filed
- Parser: ✅ creates `TstringLiteral` with structured parts
- Interpreter: ✅ evaluates to `MojoTemplate` with strings/interpolations
- Gimple codegen: ❌ placeholder only
- Formal codegen: ❌ placeholder only
- Formal proof model: ⚠️ partial (models as string address)

### 2026-12-04: Progress
- Runtime support: ✅ `mojo_template_build_simple()` implemented in `runtime/fire_runtime.c`
- Gimple lowering: ✅ implemented in `emit_exprs.py:_lower_TstringLiteral` (generates correct C code)
- Stdlib rebuild: ⚠️ stdlib dylib build has errors (missing symbols)
- Formal codegen: ⚠️ partial (models as string address)
- Formal proof model: ⚠️ partial (models as string address)

### 2026-12-04: Parser/Interpreter Complete ✅
- Parser: correctly creates `TstringLiteral` with structured parts for all cases:
  - Basic: `t"hello {x} world"`
  - Format spec: `t"value={x:>10}"`
  - Conversions: `t"value={x!r}"`
  - Self-documenting: `t"x={x=}"`, `t"x={x=!r}"`, `t"x={x=:.2f}"`, `t"x={x=!r:.2f}"`
  - Escaped braces: `t"{{escaped}} and {x}"`
  - Nested t-strings
  - Multiple interpolations
- Interpreter: evaluates to `MojoTemplate` with correct `strings`, `interpolations`, `values`
  - `MojoInterpolation` includes `self_documenting` flag
  - All test cases pass

### Next Steps
1. Fix stdlib dylib rebuild (stdlib build has errors)
2. Test gimple backend with t-strings once stdlib is fixed
3. Update formal backends to construct Template objects
4. Add Template/Interpolation types to Lean model for proof generation

### 2026-12-09: Root-cause fix landed (gimple path complete)

- Lowering builds the `strings` array (`count + 1`) and one
  `mojo_interpolation_new` per interpolation, then `mojo_template_new` — no
  placeholder text, so no folded-marker/value-array mismatch is possible.
- Every interpolation is evaluated at RUNTIME. The old generic
  `gen._eval_const` fallback is gone: it folded a local's value at compile
  time (`x = 0; while x < 3: x += 1; t"{x}"` compiled to `"0"`) and ignored
  `!r` / `:spec` when it did. Only the compile-time-only shapes
  (`repr(Self.dtype)`, `reflect[T].name()`) still fold, and their folded
  values are boxed into the interpolation array like runtime ones.
- The boxed value is cast to the runtime's `void *` parameter explicitly;
  a bare local (`t"{index}"`) used to reach gcc as `int64_t` and fail
  stdlib-syntax in `test/format/test_tstring.mojo`.
- `t.strings` / `t.interpolations` / `t.values` lower to tuple-marked lists,
  `Interpolation.conversion` answers `'r'`/`'s'`/`'a'`/`None`, and
  `print`/`str`/`repr` of a Template or Interpolation answer with the
  `Template(...)` / `Interpolation(...)` spelling the interpreter uses.
- All 42 stdlib files containing a `t"..."` literal compile; the formal
  backend/Lean remainder stays in `bugs/FORMAL_PEP750_tstring_proof_model.md`.

## Done when

`python3 tools/memslot.py --gb 8 --label tstring-gimple -- python3
test_tstring_gimple.py` passes: one compiled program's stdout equals both
`fire.py run` on the same source and the hardcoded `Template(...)` text,
covering member access, conversions, format specs, self-documenting and
leading/trailing interpolations, a plain template, and an interpolation whose
value exists only at runtime.