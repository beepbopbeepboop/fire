# PART 5 — reused local `parent` typed `char *` instead of struct value (Issue 2)

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`
(**Issue 2**).
**Scope:** one commit. **Depends on:** nothing.

## Objective

A local reused across assignments — first `parent = ""`, later a struct
value — keeps C type `char *`. C++ coroutine code then `parent.kind` /
`parent.name` → `member reference base type 'char *' is not a structure
or union`. Goal: correct single C type (struct pointer/value) via local
type inference reconciliation.

## Verified facts

- `_infer_local_var_types_core` in `mojo/middle/resolve_shared.py`
  (~line 2129; `VarDecl` branch ~2343–2381; multi-kind conflict block
  ~2578–2700) computes one C type per local.
- `TypeLattice.join` (`mojo/middle/types.py` ~884) / `join_all` (~925):
  measured `join_all(['char *', 'ParsedItem *' or 'int64_t']) == 'char *'`
  — **`is_cstr` short-circuit + pointer-wins**; string wins. `_known_
  structs` / `_str_word_conflict` do NOT catch it.
- `ParsedItem` = namedtuple `'file kind parent name data'`; `parent` field
  **unannotated** → `int64_t`. Reused local first bound `""` (string).
- Prior state in doc: a minimal repro **timed out under load**; latest
  `/tmp/ca_full.log` no longer contains `not a structure or union` →
  possibly already mitigated; **NOT re-verified**. Treat as "needs
  confirmation + fix", not "known still broken".
- The separate `unknown type name 'MojoGenerator'` family is **FIXED**
  (2026-12-05): the opaque handles now ride the root preamble, ahead of the
  `_<mod>_toplevel` struct that carried the field. It was preamble ordering,
  not parent typing. `test_gimple_generator_runner.py` 501/13 -> 510/4; see
  the entry in `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`.

## Root cause

One-C-type-per-local reconciliation picks `char *` from the first (string)
assignment and `TypeLattice.join` prefers `is_cstr`/pointer, not
struct-vs-string. No pass re-widens to struct when a later assignment is
struct-typed, and `_known_structs`/`_str_word_conflict` don't catch
string-vs-struct-int64.

## Implementation plan

1. **Reproduce deterministically.** Small two-module (or single) program:
   `x = ""` then `x = S(...)`, `x.f`. Compile; capture exact error + the
   local's inferred type in `_infer_local_var_types_core`. (Earlier minimal
   repro timed out; run with generous timeout / low load, `py_compile`
   first.)
2. **Inspect `VarDecl` + multi-kind paths.** `_infer_local_var_types_core`
   `VarDecl` branch and conflict block: when a local has **both** a string
   literal binding **and** a struct binding, currently `char *` wins.
3. **Fix join/boxing.** Either (a) struct wins over `char *` when any
   binding is a known struct (`_known_structs` + struct detection),
   matching struct-as-pointer convention; or (b) box string-or-struct
   uniformly (like `MojoUnknown`/word) so member access is guarded.
   **Do NOT** break `is_cstr`. Extend `_str_word_conflict`. Re-run
   `_infer_local_var_types_core` callers.
4. Confirm `_materialize_imported_struct` (Part `f3f614a68`) isn't
   masking it.

## Files / functions

- `mojo/middle/resolve_shared.py::_infer_local_var_types_core`; `_known_
  structs`; `_str_word_conflict`.
- `mojo/middle/types.py::TypeLattice.join` / `join_all`; `is_cstr`.
- `mojo/middle/exprtypes.py::_is_known_struct_ptr_ctype` (~1075).

## Tests

- new minimal repro test (string-then-struct reused local) compiled + run.
- `parent.kind`/`parent.name` reads correct in compiled C++ path.
- shared gate; `test_gimple_generator_runner` A/B; type-lattice tests
  (`test_type_lattice_predicates`, `type-string-ratchet` noted pre-existing).

## Honest unknowns

Is Issue 2 still a real blocker? (Doc suggests no longer in `/tmp/ca_full.log`.)
Which join arm produces `char *`; minimal repro feasibility (prior timeout).
No fix claimed yet.
