# Dylib client links against a mangled name the definer never exports — via the usage-inference seed

**Symptom:** a link-mode client that calls a re-exported dylib-member function
whose parameter is a CONTAINER (iterated / list-literal) fails to build with an
`Undefined symbols` link error, the same symptom class as the
`warnings.filterwarnings` bug fixed by the S4 snapshot gate — but through a
DIFFERENT tier. Found 2026-12-27 by censusing the `_py_warnings` re-export
family (the fixed bug's doc next-step #3: "check whether other re-exported
dylib-member functions diverge the same way").

The census compiled `Lib/_py_warnings.py` with `build_stdlib_dylib.compile_module_to_c`
(the definer shape the dylib build uses, in one process) and a link-mode client
with `gimple_codegen.compile_linked` (in a SECOND process, so the definer's
process-wide `_PUBLISHED_DEF_PTS` publish does not re-converge the two sides),
then compared every `_py_warnings_<fn>_<hex>` symbol the client references
against the symbols the definer emits. 11 of 13 agreed; 2 did not:

| function | client references | definer emits |
|---|---|---|
| `_processoptions` | `_py_warnings__processoptions_815e8f` = `['MojoList *']` | `_py_warnings__processoptions_9f63a2` = `['int64_t']` |
| `_is_filename_to_skip` | `_py_warnings__is_filename_to_skip_3011db` = `['char *', 'MojoList *']` | `_py_warnings__is_filename_to_skip_e253d6` = `['char *', 'int64_t']` |

(the other 11 — `filterwarnings`, `simplefilter`, `showwarning`, `formatwarning`,
`warn`, `_getaction`, `_getcategory`, `_is_internal_filename`, `_formatwarnmsg`,
`_showwarnmsg`, `_setoption` — agree; `filterwarnings` only AFTER the S4 snapshot
gate landed.)

## Measured mechanism

The importer-side signature snapshot (`mojo/middle/funcs_shared.py::_home_signature_ctypes`)
seeds `_inferred_param_types` from `_infer_param_types(fs)` — described in its own
docstring as "the definer body's own usage inference, a pure function of the
definer's source available identically on both sides." That claim held for the
`_deprecated` string-method case the seed was landed for, but it is FALSE for
iteration/container parameters: the SAME `_infer_param_types` over the SAME source
returns different answers depending on which gen runs it.

Measured (instrumented both compiles):

- CLIENT gen (the `_home_signature_ctypes` seed call, a `_run_pipeline` link-mode
  build): `_processoptions` -> `{'args': 'MojoList *'}`; `_is_filename_to_skip`
  -> `{'filename': 'char *', 'skip_file_prefixes': 'MojoList *'}`.
- DEFINER's own gen (a `compile_module_to_c` module build, at its definition
  emission): `_processoptions` -> `{}` — it misses even the direct
  `for arg in args:` ForStmt; `_is_filename_to_skip` -> `{'filename': 'char *'}`
  — it misses the genexp `for prefix in skip_file_prefixes`. `_inferred_param_types`
  holds NOTHING for either name at definition time, so the definer emits the
  `int64_t` box.

The definer emits from its own gen's answer (`int64_t`); the client's snapshot
hashes from its gen's answer (`MojoList *`). Two suffixes for one function — the
client names a symbol the dylib never exports.

## Why it matters

Any link-mode client calling these re-exported dylib members fails to LINK (loud,
at build time, but on whoever calls them). It is the inference-seed tier of the
same general re-export mangling gap the S4 snapshot gate closed for the solver
tier. The `stdlib-dylib` gate job is disabled (`bugs/gate-stdlib-dylib.md`) and
does not check client-side symbol resolution against the definer's exports, so
nothing gates this.

NOTE the definer side may itself be under-inferring: `_processoptions`' body
iterates `args` (`for arg in args:`) yet the definer declares it `int64_t`, so
the definer's own compiled body iterates a word. Whether that is a separate
definer-side miscompile or expected (the runtime boxing an iterated word) needs
reading first — it decides which side of the divergence is "correct."

## Next step

1. Pin the exact gen-state dependency that makes the definer's gen miss
   `for arg in args:` while the client's gen catches it. Candidates inside
   `_infer_param_types` / `analyze_param_usage` (mojo/middle/infra_infer.py):
   `gen._param_usage_scan_cache`, `gen._iter_list_guess`, the `struct_field_types`
   home-table swap `_home_signature_ctypes` performs BEFORE the seed call, and
   any container-observation table the `_run_pipeline` gen carries that the
   `compile_module_to_c` gen does not. Diff the two gens' inputs at the seed call.
2. Decide the fix direction (they are not equivalent):
   a. DEFINER side — make `_infer_param_types`' iteration->container inference
      gen-independent so the definer's module compile catches `for arg in args:`
      (emits `MojoList *`). If the definer's `int64_t` is the under-inference,
      this is the correct fix and the client's seed (already `MojoList *`)
      converges with it. Changes the dylib ABI (new suffix), so it needs the
      stdlib-dylib skip/undefined-ref verdicts.
   b. IMPORTER side — make the seed reproduce the definer gen's answer (run
      `_infer_param_types(fs)` under the same gen-state conditions as the
      definer's pre-pass). Fragile: the definer's inference is gen-state-dependent,
      so "matching it" means reproducing state the importer does not have.
   c. AUTHORITATIVE list — persist the definer's committed parameter list
      cross-process (`_definer_committed_pts` / `_PUBLISHED_DEF_PTS` is
      process-wide in-memory only) into the dylib's reflection/export table, and
      have the client read the definer's emitted list instead of recomputing it.
      This is the robust end-state for the WHOLE class (solver tier, inference
      tier, anything else) and is the fixed bug's doc's own alternative
      ("the client must resolve the symbol from the dylib's export table").
      Architectural.
3. Quick test: extend the p22 census
   (`test_stdlib_dylib_lazy_undefined_refs_probes.py::test_p22_dylib_client_names_the_definers_symbol`,
   whose definer/client two-process harness is exactly this census) to also
   assert `_processoptions` and `_is_filename_to_skip` agree. It FAILS today
   (a pin documenting the bug) and passes after the fix.

Related (different symptom or tier, same area): `bugs/gate-stdlib-dylib.md` (the
disabled gate job), the S4 snapshot gate that fixed the solver-tier sibling
(`_tsolve_snapshot_gate` / `_definer_in_this_tu` in `mojo/middle/funcs_shared.py`,
gating `_solver_param_adoption` for an external definer).
