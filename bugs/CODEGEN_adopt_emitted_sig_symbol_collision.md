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

### 2026-12-08 (round 2): planning guide, no code change landed

Measured this round (`compile_to_gimple` on scratch modules under `tools/memslot.py --gb 8`):

- Importer `use_mod.py` calls `lib_mod.adopt_emitted_sig(gen, fname) -> str | None`, with
  `GimpleGen` imported from `lib_mod` (`do_imports=False`): one prototype,
  `extern char * lib_mod_adopt_emitted_sig_ba2192 (GimpleGen *, int64_t);`. Correct.
- Same, with `GimpleGen` unresolved in the importer (`gen` untyped, struct in a third module):
  same correct `char *` prototype. Not reproduced.
- Same, `do_imports=True`, definition in the same unit: the prototype and definition agree on
  `char *`. Not reproduced.
- `mojo.middle.types._mojo_type`: `'str | None' -> 'char *'`, `'Optional[str]' -> 'char *'`,
  `'None | str' -> 'char *'`. So the reported `int64_t` return is NOT the resolver's answer for
  this annotation; it has to come from a path that bypasses `_mojo_type`.

Candidate writers that default the return to `int64_t` (read, not yet proven to be the source):

1. `mojo/backend_gimple/module_gen.py` ~13421 (`_sig_ret`, the empty-parameter arm of the
   import extern pass). When `c_return_type` is absent and `return_type` is multi-token
   (`str | None` contains a space, so the single-token guard rejects it), it falls back to
   `int64_t` without consulting `_mojo_type`. This is a genuine defect (should be `char *`), but
   it only fires when the import has NO parameters, which does not match the symptom's
   `(GimpleGen *, int64_t)`.
2. `mojo/backend_gimple/module_gen.py` ~13625: the return reconciliation uses `_sym_rec` only
   when the definition was already emitted. A prototype emitted BEFORE the definer's record
   exists keeps the scan's return. This matches the "pre-emission guess" hypothesis but needs a
   case where a record is absent at the importing extern's emission.
3. `mojo/middle/funcs_shared.py` ~1063: `info.get('c_return_type') or 'int64_t'`, overridden by
   `annotated_return_ctype` when `_fn.return_type` is set. Likely not the source.

Next step (measure before any fix):
- Reproduce with a stub import record that has parameters but NO `c_return_type` and a
  multi-token `return_type` (`str | None`): instrument `module_gen.py` ~13421/13438 to log which
  branch fires for `adopt_emitted_sig`, on a `do_imports=True` compile of `emit_calls.py`
  alone (the doc's 7.5 GB case) with `--gb 8` replaced by a single-module lib repro first.
- If (1) fires with params, the fix is to route the multi-token annotation through `_mojo_type`
  (never the `int64_t` literal), with the regression test: an import record without
  `c_return_type` for `def f(gen, fname) -> str | None` must produce `char *`.
- If only (2) fires, the fix is to read the definer's return from the home module's parsed
  `FunctionDef` before emitting the extern, not from `_sym_rec`.

Quick test to add once a branch is identified: `test_gimple_lint.py` or a new
`test_gimple_import_ret_annotation.py`, two-unit case, assert one prototype per symbol with the
annotated return ctype.

## Done when

`test_gimple_lint.py` (or a new `test_gimple_*.py` beside it) holds a two-unit case: importer
`use.mojo` calls `lib.f(gen, val)` where `lib` has one overload whose return is `str | None` and one
whose return is `Int`, both with the same mangled parameter tuple. `compile_to_gimple(do_imports=True)`
must emit exactly one prototype per C symbol, and each prototype's return type must match its
definition. The doc is deleted in the commit where that test passes.

### 2026-12-08 (round 3): planning guide, no code change landed

Measured with `compile_to_gimple` on scratch modules in `.tmp/repro/` (single-module, `--gb 8`
not needed at this size). Each row is a separate experiment:

- Loader scan (`ModuleLoader().load_module_from_path`): for an overloaded name the scan keeps the
  FIRST overload's `c_return_type` (`module_loader.py` ~1375, `existing` branch) and emits
  `signature = 'char * f (...)'`. So the bare-name import record carries the first overload's return.
- `from lib import f` with `f(gen: GimpleGen, fname) -> str | None` plus a second overload
  `f(gen: GimpleGen, fname: Int) -> Int`, call `f(gen, 3)` (`do_imports=True`): the two overloads hash
  to DIFFERENT suffixes (`_ba2192` for the untyped one, `_ba2192_2` for the Int one, via the
  duplicate-suffix disambiguation), each prototype and definition agree, and the call binds to the
  UNTYPED overload (`_ba2192`, `char *`). No `conflicting types` here.
- Same with the Int overload typed `(gen, fname: String)`: suffixes differ (`_74ddf0` vs `_ba2192`);
  the call with an int literal binds to the `String` overload (`_74ddf0 (gen, _t3)`, `char *` param).
- The clash class in the symptom (one symbol, two returns, same parameter tuple) therefore needs a
  path that emits a prototype under a suffix WITHOUT the `_2` disambiguation. Not yet found.

Candidate writer for the stray `int64_t` prototype (read, not yet reproduced):

1. `mojo/backend_gimple/emit_calls.py` ~15041, `_imported_overload_call_symbol`: the extern for the
   chosen overload is `_dret = imported_symbols[fname_raw].c_return_type or func_return_types[_sym]`.
   It takes the BARE-NAME scan record, which is the first overload's return (see above), not the
   chosen overload's `func_return_types[_sym]` that was just set from `_def`'s annotation. When the
   chosen overload returns `int64_t` and the scan says `char *` (or the reverse), this emits an extern
   whose return disagrees with its own definition. This is the one emitter in the call path that
   reads the bare name instead of the chosen symbol, and the comment there ("so the two prototypes
   cannot conflict") assumes the scan's return is the chosen overload's, which the first-overload
   rule breaks. Repro to try next: choose the SECOND overload (its `_sym` returns `Int`) while the
   scan record is the first's `char *`, with the two overloads' suffixes equal (no `_2` split).
2. `mojo/backend_gimple/module_gen.py` ~13421 (empty-parameter arm): not the symptom (the symptom has
   parameters). Still a real defect: a multi-token `return_type` falls back to `int64_t`. Fix only if
   it is shown to fire.

Next step:
- Build the repro: two overloads of `f` in `lib`, same parameter tuple WITHOUT the `_2` split (both
  untyped `fname`, or the same ctype), first returns `str | None`, second returns `Int`; importer calls
  the second. Expect the stray `int64_t` extern from `_dret`. If it reproduces, the fix is at
  `emit_calls.py` ~15041: `_dret` must be `func_return_types[_sym]` (the chosen overload's own return),
  with the scan's return used only when the chosen overload has no annotation.
- Quick test: the two-overload case above, asserting one prototype per symbol with the chosen
  overload's return.
- Separate bug found this round: a call with an int literal binds to a `String` overload of an
  imported overload set. Fixed in the expression-call path (`emit_calls._lower_named_call`), which
  now chooses an imported overload by its lowered argument types, as the statement path already did.
