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

### 2026-12-08: reproduced the mangling split; the stray prototype's writer is not yet located

Repro (no whole-closure build; `gimple_codegen._run_pipeline` on single modules, under
`tools/memslot.py --gb 8`):

- `mojo/backend_gimple/emit_calls.py` alone (185 MB of `.ci`, 7.5 GB peak): the file emits
  `_adopt_emitted_sig_2dbb98 (int64_t, int64_t)` at its call sites and
  `_adopt_emitted_sig_c2eb2a (int64_t, char *)` at its definition. The mismatch is bridged by
  a `_early_forwarders` shim (`emit_funcs.py`), so this run links but shows the call-site
  hash and the definition hash disagreeing. `gen` is `int64_t` here because `GimpleGen` is
  not a known struct in a standalone compile.
- Minimal module (`class GimpleGen` with a `names: dict` field; `def _adopt_sig(gen: GimpleGen,
  fname)` returning `str | None`, called from `use()` before its definition): the emitted
  suffix is `_adopt_sig_ba2192` with `(GimpleGen *, int64_t)`, the exact suffix in the
  reported symptom, and the prototype, call and definition all agree on `char *`. This
  variant does NOT reproduce the clash.
- Variant with an unannotated return type (`def _adopt_sig(gen, fname)` returning `None` or
  `str(...)`): still emits `char *`, still no clash.

What is established: the suffix `ba2192` is `hash(GimpleGen *, int64_t)`, i.e. the definition's
parameter `fname` is typed `int64_t` (the call-site view), while the return type is `char *`.
The clashing `int64_t (GimpleGen *, int64_t)` prototype is therefore a DECLARATION whose return
type is the unknown-default `int64_t`, emitted under the same suffix. The doc's Observation
that the name part is wrong is NOT supported: `_adopt_emitted_sig` is a single function; the
disagreement is its return type and its parameter ctype between two emitters.

Next step (planning, not yet a fix):
1. Find which emitter writes a `int64_t`-returning prototype for a local name with a known
   definition. Candidates: `module_gen.py` forward-declaration pass (the `_MOJO_STUB_` block
   near line 13280 reads `sym_info.get('return_type', 'int64_t')`), and `_func_csym`'s
   return-type mirror in `emit_funcs.py` (~line 4370), which the doc above notes can be stale.
2. Reproduce the clash by reproducing the return-type default: a call site compiled before the
   definer's `_commit_home_def_pts` refinement, inside a module that also has a forward
   declaration (`module_gen.py` forward pass). The minimal module above did not trigger it;
   add a second unit that imports `_adopt_sig` or defines a sibling with the same parameter
   tuple.
3. Fix at the writer that uses the default, by reading the authoritative
   `_emitted_sym_sigs[mangled]` record (`(ret, pts)`) before the `int64_t` default.
4. Quick test: add to `test_gimple_lint.py` or a new `test_gimple_*.py` a two-unit case where
   the emitted `.ci` has exactly one prototype per symbol.
