# PART 7 — relative/absolute module-name canonicalization (one canonical name per file)

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`
(module-name canonicalization section, ~2026-12-04).
**Scope:** one commit. **Depends on:** nothing; **complements** the landed
link fixes (`fc35a24`, `f3f614a68`, `b9b72d68c`).

## Objective

A file reached under several import spellings (e.g. `.helper` vs
`pkg.helper`, bare `_regexes` vs `.sub._regexes`, basename vs dotted)
compiles/registers under **one** canonical name. Today
`_gmp_pre_register_inline_module_names` (`module_gen.py` ~10545) picks
`_canon = map.get(abspath) or _lmi`; sorted order puts `.` before letters
→ relative spelling (`.helper`) wins → basename remap. Goal: canonical =
**most-qualified** spelling (real package prefix), and only then remap.

## Verified facts

- `_gmp_pre_register_inline_module_names` seeds `_inline_module_qualifiers`
  `[abspath]=canon`, `[module_qualifier(spelling)]=canon`,
  `[module_qualifier(module_name_for_path(path))]=canon`, BEFORE the
  compile loop. Rollbacks (`emit_resolve` ~1645) delete keys added by
  failed attempts. 
- **Measured-negative prior attempt** (recorded; reverted): a blunt
  remap before `_compile_imported_module` of `_mn → canonical` made the
  c-analyzer `relpkg3` repro **TIME OUT at 160 s** (was ~100 s). Because
  canonical `.`-relative spelling re-resolves to the same file through
  the import-cycle guard. **Re-entry hazard.**
- `_resolve_import_module_qualifier` (`funcs_shared` ~905) resolves
  relative refs, uses map when `do_imports`, falls back to module string;
  **returns `mod` raw, not sanitized** (caller sanitizes via
  `module_qualifier`). 
- `module_name_for_path` returns **basename** outside `STDLIB_PATH`;
  dotted for stdlib. `_func_qualifier` already consumes `_inline_module_
  qualifiers`. `_materialize_imported_struct` now uses the same resolver
  (`f3f614a68`). 
- My landed `fc35a24` shares `_unsupported_generator_names`; it does NOT
  fix spelling canonicalization. Nondeterminism in `.tmp/ca` partly traces
  here. Pre-existing `relpkg3` repro referenced.

## Recommended plan (per the recorded reading; NOT attempted in `fc35a24`)

1. In `_gmp_pre_register_inline_module_names`, when several spellings map
   to one `abspath`, choose the **most-qualified** spelling as `_canon`
   (prefer one with a real package prefix; NOT bare `.helper`; NOT
   basename). Seed all keys to it. **`_canon` must be a stable ABSOLUTE
   identity** (or dotted `pkg.helper`), not a relative spelling.
2. Only THEN remap the compile loop: `_mn → canon`. **Avoid re-entry**:
   compiling under `_canon` must resolve back to the same file and hit
   `_compiling_file_paths`/`_compiled_modules`, NOT re-resolve to a
   different file (the measured 160 s timeout). Verify no infinite
   recursion; `_compiled_modules` keyed consistently.
3. Keep my `fc35a24` ordering: register names BEFORE callers' externs;
   share across temp_gens.
4. Validate against the **self-host / stdlib closure**, not just `relpkg3`
   (per recorded note).

## Files / functions

- `mojo/backend_gimple/module_gen.py::_gmp_pre_register_inline_module_names`.
- `mojo/backend_gimple/emit_resolve.py::_compile_imported_module`;
  `_compiling_file_paths`; `_compiled_modules`; `_module_candidate_paths`.
- `module_loader.py::module_name_for_path`; `_resolve_import_module_
  qualifier`; `module_qualifier`.

## Tests

- `relpkg3` repro (no timeout; same output; **two runs** for the known
  nondeterminism).
- c-analyzer build twice; self-host closure `compile_stdlib` + `make
  gate`-adjacent but NOT run by agents (say so). shared gate.
- `_inline_module_qualifiers` canonical assertions.

## Honest unknowns

How to pick "most-qualified" robustly (package prefix vs `.`-relative vs
absolute). Re-entry avoidance details. Not attempted; explicitly blocked
on the measured-timeout hazard.
