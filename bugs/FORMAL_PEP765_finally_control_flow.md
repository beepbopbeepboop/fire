# FORMAL: PEP 765 — return/break/continue in finally rejected at parser, formal backend OK

Filed 2026-12-04 after PEP 765 implementation.

## Summary

PEP 765 disallows `return`, `break`, `continue` that would exit a `finally` block. This is implemented as a **parser-level syntax check** in `fire_compiler.py`:

- `_try_finally_stack` tracks try-finally contexts
- `_parse_return`, `_parse_break`, `_parse_continue` raise `SyntaxError` when inside a finally block

This check happens at parse time, **before any backend** (interpreter, gimple, formal) sees the AST.

## Formal Backend Impact

**No changes needed in formal backend** — the parser rejects these programs with:
```
build: parse error: test.mojo:5:5: 'return' not allowed inside a 'finally' block
```

This is the correct behavior: the formal backend (and all backends) never receive invalid ASTs.

## Verification

Tested with:
```mojo
try:
    pass
finally:
    return 1  # SyntaxError at parse time
```

All backends correctly report the parse error.

## Status

### 2026-12-04: Filed, Complete
- Parser: ✅ rejects at parse time
- Interpreter: ✅ never sees invalid AST
- Gimple codegen: ✅ never sees invalid AST  
- Formal codegen: ✅ never sees invalid AST
- Formal proof model: ✅ never sees invalid AST

No further work needed. ✅ **COMPLETE**