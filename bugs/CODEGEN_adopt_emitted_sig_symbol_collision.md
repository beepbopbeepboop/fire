# CODEGEN: two definitions in one translation unit get the same mangled name

Filed 2026-12-03 from the `fire.py` whole-closure build (`fire.ci`, `gcc-mp-15 -fgimple`).

## Symptom (from the user's log)

```
mojo/backend_gimple/emit_calls.py:287:8: error: conflicting types for
  'mojo_backend_gimple_emit_calls__adopt_emitted_sig_ba2192';
  have 'char *(GimpleGen *, int64_t)'
  previous declaration ... with type 'int64_t(GimpleGen *, int64_t)'
```

Line 287 is `def _raw_gimple_operand(gen, ctype: str, val: str) -> str` (`emit_calls.py:287`).
Its emitted symbol is the name of `_adopt_emitted_sig(gen, fname)` (`emit_calls.py:257`).
Two different functions share one C symbol.

## Observations (from the log and source; not reproduced in isolation)

- The suffix `_ba2192` is `overload_suffix_for(param ctypes)` (`emit_funcs.py:2230`). It hashes
  the parameter types, so any two functions with the same ctype tuple get the same suffix. The
  suffix is only unique if the NAME part is unique.
- So the name part is wrong for `_raw_gimple_operand`: its symbol took `adopt_emitted_sig`. The
  reported `char *(GimpleGen *, int64_t)` type also differs from the 3-parameter `def`, which
  suggests the emitted prototype is built from a different function's parameter list.
- The name comes from `_func_csym(bare_name)` / `_csym_bare` (`emit_funcs.py:4305`, `:4332`).
  The record `gen._csym_bare` maps symbol to bare name and is written from several places
  (`funcs_shared.py:1474`, `emit_funcs.py:4328`). One of those writes is suspect.

## Quick test (to add)

Compile a module with two adjacent top-level functions whose names differ only in the way
`_raw_gimple_operand`/`_adopt_emitted_sig` do (a function defined immediately after a function
with a same-ctype signature). Assert each emitted definition has its own name.

## Status

### 2026-12-03: filed, not reproduced. Next step: reproduce with the `--dump-full` of
`emit_calls.py` alone, then find which `_csym_bare` write maps the wrong bare name.

### 2026-12-03: confirmed by the typed-IR checker

`tools/gimple_lint.py` now reports `sym-conflict` for `mojo_backend_gimple_emit_calls__adopt_emitted_sig_ba2192`:
declared as `char *(GimpleGen *, int64_t)` and earlier as `int64_t(GimpleGen *, int64_t)`. The reader
used to overwrite the first prototype silently, so this clash was invisible before. Test:
`test_gimple_lint.py` `test_sym_conflict`.
