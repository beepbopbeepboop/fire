# Land: should finished branch bug-codegen-stdlib-dylib-typing-literal land?

**Branch:** `work/bug-codegen-stdlib-dylib-typing-literal` (task `bug-codegen-stdlib-dylib-typing-literal`; its tip is also saved as `refs/archive/work/bug-codegen-stdlib-dylib-typing-literal`, so dropping it loses nothing).
**Age:** last commit 2026-12-14, first unlanded commit 2026-12-13; 4 commit(s) ahead of master, 504 behind it; task started 2026-12-14 02:53:05
**Original work:** An earlier attempt left 2 commit(s) on branch work/bug-codegen-stdlib-dylib-typing-literal-2, which you start from. Read `git log master..HEAD` and `git diff master...HEAD` first. Fix the bug in bugs/
**Original claims:** bug:CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined

This branch holds finished work that is not on master, and nothing is landing or continuing it. Sort it out:
decide what it is worth now, then act on the decision. Use your judgment; landing is one outcome of three.

Assess first (record the findings in Status):
- Does the branch's own test still fail on master and pass on the branch? If master already passes it, the bug
  may be fixed another way.
- Does master now solve the same problem differently or better (same files rewritten, the doc's subject gone,
  the function replaced)? Then the branch is obsolete.
- Is the change still correct and wanted against today's master, or was it written for a design that moved on?
- How stale is it, and how much of it merges cleanly?

Then do ONE of:
- **LAND**: start from master, bring in the NEWEST branch named in Status (`git merge <it>`, or cherry-pick), resolve
  conflicts keeping both sides' intent, make the result coherent, run the narrow tests that cover the files
  involved plus the branch's own tests, and commit.
- **ADAPT**: land only the part that is still right, rewritten against master, and say what you left out and why.
- **DROP**: land nothing. The reason goes in the commit message that deletes this doc.
In every case, `git rm` this doc in your commit (then `python3 tools/dangling_doc_refs.py --ratchet`). If the
original bug is still open, leave its own doc alone.

## Done when

A commit exists that records the decision: the change (LAND/ADAPT) or the reason it was dropped
(DROP), and this doc is gone.

## Status
- 2026-12-14 04:28:20: conflicts with master (last commit 2026-12-14, first unlanded commit 2026-12-13; 4 commit(s) ahead of master, 504 behind it; task started 2026-12-14 02:53:05)
  Branch: work/bug-codegen-stdlib-dylib-typing-literal
  Conflicting files: bugs/hard/GIR_selfhost_worklist-part2-part4-part3.md, build_stdlib_dylib.py, mojo/backend_gimple/emit_exprs.py, mojo/backend_gimple/module_gen.py, runtime/fire_runtime.c, runtime/fire_runtime.h
- 2026-12-14 (lane a20n348-land-codegen-stdlib-dylib-typi): BLOCKED (planning round, no code landed). The LAND doc stays; the original bug doc `bugs/CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined.md` also stays. Measurements and the exact remaining plan follow, so the next round executes without re-investigating.

  Ancestor check: none of the subject branch's 4 commits (`605c72b03`, `df3537f11`, `28fe34b73`, `d9c7def71`; tip also at `refs/archive/work/bug-codegen-stdlib-dylib-typing-literal`) is an ancestor of master (merge-base `a13c39616`). Master commit `bbb1c678a` only filed this LAND doc. But master already carries equivalent-or-better implementations of most of the branch, from ancestors `9d908eda8` (a20n58: `typing.Literal` subscript emits no undefined funcptr, pin p10), `1c1b478ff`/`fbd90085e` (a20n91: dataclass `__dataclass_fields__` synthesis + construct-by-tag as `_mojo_dc_construct_<S>`/`mojo_register_dc_construct`), `fcd1628a9` (gir-build: PEP 695 `type X = ...` lazy alias so no eager `_typing_Literal`, companions left out of the driver dylib when `argparse` does not compile, runtime `mojo_sys_modules` stub + `mojo_sys_warnoptions`), and `011b3c2bc` (module-globals job green via that companions-left-out rule). Duplicate parallel mechanisms must not both land.

  Measured at master `b8abc1c8a` (memslot gb8; master has since moved, incl. `163226238` touching emit_methods — re-check that site when landing):
  - `test_elaboration_recursion_diagnostic.py::test_nested_bracketed_call_in_instantiation_is_materialized` PASS; two-level sibling PASS.
  - Branch probes extracted and run against master code: p10 PASS, p12 (`sys.warnoptions`) PASS.
  - p11 FAILS first at its `_mojo_getattr_LiveProfiler` slot assertion. Diagnosis of master-generated `_colorize` C: classattr `__dataclass_fields__` arm present, `usage` key present, `_name_to_value` correctly absent, `_init_<S>` seeds the slot + presence bit, `_alloc_<S>` calls `_init_<S>`, `_mojo_dc_construct_<S>` (via `_alloc_<S>`) + `mojo_register_dc_construct` present, `_p->usage` setter present. Absent are only the branch's spellings: `_construct_<S>`, `mojo_register_struct_construct`, `__mojo_register_struct_constructs__<mod>`, `mojo_dict_contains (_kw, "usage")`. So p11's functional content is superseded on master; its test needs adapting to master's mechanism (assert `_init` seeding, `_mojo_dc_construct_` registration, slot return in `_mojo_getattr_<S>`), not the branch code. Only if a run-side probe finds an instance not built via `_init`/`_alloc` answering wrong, fix that one `_mojo_getattr_<S>` arm in `mojo/backend_gimple/module_gen.py` to call `_mojo_dataclass_fields_<S>()` directly.
  - p13 FAILS at `_mojo_moduleattr_get_warnings`. Diagnosis: master already emits `mojo_sys_modules()` with no `"modules"` dispatch string, but has no per-module accessors/`mojo_register_module_object`, no `_thread.RLock`/`_contextvars.ContextVar` lowering (`mojo_lock_new`/`mojo_contextvar_new` absent), no `sys.flags` arm, and `_py_warnings` does not compile at all on master (`compile_module_to_c` raises on its nested generator) because master's relaxed rule is env-only. `argparse`/`_colorize`/`warnings` do compile; the built dylib carries no companion toplevels (left out when the `argparse` TU fails in the driver build; that TU's gcc skip, `_mojo_cb_*_expand_help_colorize` undeclared, is pre-existing per `9d908eda8`) and no undefined `_typing_Literal`.
  - Merge simulation (`git merge-tree`): content conflicts in `build_stdlib_dylib.py` (1 hunk), `mojo/backend_gimple/emit_exprs.py` (1), `mojo/backend_gimple/module_gen.py` (5), `runtime/fire_runtime.c` (1), `runtime/fire_runtime.h` (2), plus modify/delete doc conflicts. `emit_methods.py`, `ast_rewriter.py`, `mojo/middle/rt_sigs.py` and the probe test file auto-merge textually — but auto-merge would land both construct-by-tag registries (branch `mojo_is_struct_tag` fnptr-arm hooks + master `mojo_register_dc_construct` in the same arms). Do not merge as-is.

  Remaining real delta = p13 only (`28fe34b73`, adapted to master, in this order):
  1. `runtime/fire_runtime.h` + `runtime/fire_runtime.c`: module-object registry (`mojo_register_module_object(name,get,set)`, `mojo_is_module_object`, `_mojo_moduleobj_getattr`/`_mojo_moduleobj_setattr`, module record/find tables), lock handles (`mojo_lock_new`, `mojo_is_lock`, `mojo_lock_acquire`/`release`/`locked`/`enter`/`exit`), contextvars (`mojo_contextvar_new`/`get`/`set`/`reset`, `mojo_is_contextvar`). Replace master's stub `mojo_sys_modules` (dict of int-zero placeholders) with the registry-backed dict of module handles; route module/lock/contextvar handles in dispatch getattr/setattr/call WITHOUT touching master's dc-construct fnptr-arm hooks. Regenerate/sync `mojo/middle/rt_sigs.py` from `runtime/*.h` and the ABI census if the header-scan gate requires it.
  2. `mojo/backend_gimple/module_gen.py`: `_gmp_module_object_accessors(mod, safe_name, globals_list)` emitting `_mojo_moduleattr_get_<mod>`/`_set_<mod>`/`_register_<mod>` plus a load-time constructor, called from `<mod>_toplevel_ctor` before the module body (idempotent registration; mind the toplevel-emission conflict hunk). Skip all branch dataclass/`_construct_` hunks in this file.
  3. `mojo/backend_gimple/emit_exprs.py`: `sys.flags.<flag>` arm (`_SYS_FLAGS_INT_FIELDS` → `0` literal) in `_lower_MemberExpr`. Keep master's `sys.modules` → `mojo_sys_modules()` and `sys.warnoptions` → `mojo_sys_warnoptions()` arms (drop the branch's `mojo_list_new` spelling).
  4. `mojo/backend_gimple/emit_methods.py`: in `_lmc_scalar_receiver`'s marker-module section (re-check site after `163226238`), `_thread`/`threading` `RLock`/`Lock`/`allocate_lock` → `mojo_lock_new()`; `_contextvars.ContextVar(name)` → `mojo_contextvar_new(name)`.
  5. `build_stdlib_dylib.py`: append `'_py_warnings'` to `CPYTHON_DYLIB_MODULES`; path-anchored `_cpython_lib_roots()`/`_is_cpython_lib_file(path)`; `relaxed_imports` = env `MOJO_DYLIB_RELAXED=1` OR `_is_cpython_lib_file(path)` in `compile_module_to_c`. Scope to real Lib files only — `test_dylib_generated_cpp_refusal.py` pins that synthetic `.py` probes must still refuse.
  6. Tests: land p12 as-is (passes today); adapt p11 to master's mechanism (above); p13 must pass after steps 1–5. Run-side: the nested + two-level tests above, `test_module_globals_compiled.py`, `test_casesgen_dataclass_ctor_literal_union.py`. Compiled-path verdicts owed before landing: `compile_stdlib.py` unexpected-failure count and `build_stdlib_dylib.py` skip count unchanged vs master baseline; self-host/bootstrap safety is the owner's gate — quick tests alone cannot claim it.
  7. Only then delete the original bug doc and this LAND doc in the same commit, fix citations by symptom/commit (branch `d9c7def71` names three citing docs + two emit_exprs comments; re-derive on the then-current tree), ratchet zero-new.

  Blockers for a quick-close slice: (i) the p13 delta is a runtime-ABI + codegen program (steps 1–5, incl. rt_sigs/ABI sync and master's parallel-mechanism resolution in module_gen/runtime), not a cherry-pick; (ii) its run-side proof inside the monolithic dylib is gated by the separate pre-existing `argparse` TU gcc skip above — until that lands, p13 is compile-shape + per-module link proof only. `605c72b03` and `df3537f11` should not land (superseded on master by `9d908eda8`, `1c1b478ff`, `fcd1628a9`, `011b3c2bc`); `28fe34b73` is the adapt-source for steps 1–5; `d9c7def71`'s doc deletion is premature until step 6 passes.
