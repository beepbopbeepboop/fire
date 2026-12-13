# Gate: gimple is red on master

**Job:** `gimple`. Filed by the full gate at `6c7a854115`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py gimple`), then fix the cause.

## Gate ledger

- **Last known working:** `128bc1eb82` integrate fix-proof-fix-gate-type-string-ratchet
- **First known not working:** `8bc7bb14af` integrate bug-codegen-per-file-from-import-calls-m
- **Seen red in the full gate at:** `6c7a854115` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-6c7a8541.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## PARKED 2026-12-13 (owner directive: stop, checkpoint, resume later from this writeup)

**Cold-resume state.** Worktree `/Users/mrs/net/chatgpt/claude/a20-a20-gate-gimple`,
branch `work/a20-gate-gimple` (created at master `cf4aa5a36`), claim name
`a20-gate-gimple` (registered by the parent for 24h; original task said do not
release/renew it — the park directive did not say to release it either).
This doc was moved `bugs/gate-gimple.md` → `bugs/xhard/gate-gimple.md` by the
park commit only; the `disabled='bugs/gate-gimple.md'` marker in
`tools/suite.py` (~line 1848) is therefore now dangling by design of the park
(the landing stack regenerates the registry/index; do not treat the dangling
marker as a new finding). Machine was under ~20-worker load throughout: full
`test_gimple.py` runs take ~40+ min wall; wrap in
`tools/memslot.py --gb 8 --minutes 180`, run unbuffered to a log file
(`PYTHONUNBUFFERED=1 ... -u test_gimple.py > <log> 2>&1`).

**Baseline measurement (before any fix).** Full direct run of the job's argv
(`python3 test_gimple.py`): **486 passed, 10 failed**. The 10 failures, and
their dispositions as far as this round established them (F-numbers are this
round's fix labels):

1. `generator_unresolved_callee_honest_refusal` — STALE TEST. A nested
   capturing `def` in a generator now compiles via the C++ companion as
   `_mojogen_outer_h_helper(section, scale)`. Build-and-run probed correct
   (`2\n4\n` = CPython). Remaining: rewrite the pin (see Remaining 2a).
   Locus: `test_gimple.py` ~6687 (`test_raises` expecting the old
   "Unsupported shape(s): unresolved callee 'helper(...)'").
2. `generator_next_on_assigned_var_compiles_via_cpp_path` — STALE TEST.
   Exhaustion now signals `mojo_exc_set_empty(<id>); mojo_raise ();`,
   identical to `raise StopIteration` (runtime `mojo_exc_set_empty` wraps
   `mojo_exc_type_set`). Remaining: assertion update (Remaining 2b).
   Locus: `test_gimple.py` ~7583.
3. `user_defined_dunder_repr_is_called` — STALE TEST. `repr(q)` for a struct
   without `__repr__` now routes through `_mojo_dispatch_repr_owned`
   (deliberate reroute, commit `df6c9d292`). Tag-dispatch value behaviour is
   unchanged from before that commit. Remaining: assertion update
   (Remaining 2c). Locus: `test_gimple.py` ~10854.
4. `gen_taking_middle_helper_is_never_reached_by_a_local_import` — REAL,
   FIXED in checkpoint (F4 below).
5. `func_state_snapshot_covers_reset_func` — REAL, FIXED (F5).
6. `callable_return_type_survives_its_carrier` [single-TU] — REAL, FIXED
   (F7; probed byte-identical to CPython after fix).
7. `len_of_a_local_declared_from_None_is_cast_into_its_int64_t_copy` —
   STALE TEST. `len(info)` now takes the dyn/mixed arm straight to runtime
   `mojo_len_word` (runtime checks registries incl. bytes itself).
   Semantics probed: list → `3`, `b"xy"` → `2`. Remaining: must-have update
   (Remaining 2d). Locus: `test_gimple.py` ~17450.
8. `prelude_sort_without_import_runs_the_real_sort` and
   `prelude_sort_runs_the_real_sort` — REAL (same root), PARTIALLY FIXED
   (F9): `is_defined`/`get_defined_string` undefined symbols eliminated;
   `_is_gpu` remains (Remaining 1).
9. `preseeded_ast_struct_tables_match_the_dataclasses` — REAL, FIXED (F6;
   probed 0 mismatches).

Also investigated and cleared: the ledger's first-bad merge
`8bc7bb14af` (`a342b09c1`, dedented `<mod>_init` emission in
`mojo/backend_gimple/module_gen.py:_gmp_emit_toplevel_function`) was already
mitigated same-day by `5d9e1acc9` and `db10db619`; in-process probes of all
`do_imports`/per-file/module-alias `_toplevel`/`_init` shapes show consistent
defs/calls, no duplicates, no undefined sub-toplevel calls. The adjacent
pass `inlined_def_only_module_registers_no_toplevel_without_a_body` covers
the `5d9e1acc9` shape. Mach-O note: `nm` shows a leading `_` on every C
symbol — `_sort_4_...` in an object IS the demanded `sort_4_...`; do not
chase that as a mismatch again.

**Landed (checkpoint commit `a6e53cdaf`, this round's only code commit):**

- F5 `mojo/backend_gimple/emit_infra.py`: `FuncState.fs_literal_arg_nodes`
  added; `save_func_state` captures `gen._literal_arg_nodes`,
  `restore_func_state` puts it back (beside `temp_counter`, which
  `_reset_func` restarts together with the dict). Probed: AST snapshot
  check now finds the field in both.
- F7 `mojo/backend_gimple/emit_infra.py:_note_global_callable_store`:
  name-keyed fallbacks (`_callable_ret_types[gname]`,
  `_bound_method_ret_types[gname]`, `_func_value_names[gname]`) when the
  value-temp lookups miss. Root cause of failure 6: `g = mk_str("<")` in
  `use_str_factory` takes the BUG-2026-018 bare-name global-store route, so
  the call read `_global_callable_ret_types['g']`, which still held `_Bool`
  from the earlier module-global `g = lambda x: x > 1`; the factory hop
  (`carry_callable_ret_from_call`) had recorded `char *` only under the
  name in the per-function tables. Probed: full carrier program stdout now
  exactly CPython (was `True` where CPython prints `<>`).
- F8 `mojo/backend_gimple/emit_exprs.py:_closure_value` bare branch:
  record `gen._callable_ret_types[fp] = func_return_types.get(lifted, ...)`
  mirroring the env/variadic branches. Probed: non-capturing nested-def
  float factory bound to a local prints `2.5` (was `0`). Not exercised by
  failure 6's src; same defect class, fixed while tracing it.
- F6 `mojo/backend_gimple/module_gen.py` preseed tables: `SubscriptExpr`
  `kw_names` row moved after `line`/`col` (dataclass order obj, index,
  attrs, line, col, kw_names). Probed: 0 preseed mismatches (was 1).
- F4 `mojo/middle/resolve_shared.py` (~2229): function-local
  `from mojo.middle.funcs_shared import _solver_local_adoption` replaced by
  qualified `import mojo.middle.funcs_shared as _funcs_shared` +
  `_funcs_shared._solver_local_adoption(gen, ...)` (the `infra_infer.py`
  `_fs` precedent; avoids both the cycle and the `inline_defined` escape
  the test pins). NOT yet exercised on the self-hosted compiled path.
- F9 `monomorphize.py:_instance_module_object`: standalone module objects
  now publish a `.links` sidecar (the module compile's
  `build_stdlib_dylib._LAST_INSTANCE_OBJECTS`) under their CAS key,
  rebuild-once on hit-without-sidecar, memo carries `(path, deps)`, and
  deps are appended to the caller's `gen._link_objects`. Probed: linked
  prelude-sort objects 20 → 22; undefined
  `_is_defined_4_name_*` / `_get_defined_string_4_name_*` gone.

**Remaining items, in order:**

1. **`_is_gpu` undefined (failures 8/10 remainder).** Full link error for the
   linked sort program is now exactly one symbol:
   `"_is_gpu", referenced from __assert_enabled_16_assert_x005Fmode_4_mode_13_cpu_x005Fonly_4_True`.
   `is_gpu` is a plain def in stdlib `std/sys/info.mojo` (~1270, returns
   `is_nvidia_gpu() or is_amd_gpu() or is_apple_gpu()`); the referencing
   instance is `__assert_enabled[mode=cpu_only, True]` (its body reaches
   `is_gpu()` via `std/sys/intrinsics.mojo`'s
   `comptime if is_gpu() and invariant:` shapes). Next steps: with
   `MOJO_LINKS_DEBUG=1`, trace `compile_linked` for the sort source and
   check (a) whether `_instance_module_object(gen, 'std.sys.info', ...)`
   builds, returns None (compile failure is swallowed to None by design —
   check by calling `build_stdlib_dylib.compile_module_to_c` on info.mojo
   directly), or builds but its path never reaches the root link line;
   (b) the `.links` sidecar of the assert_enabled instance object in
   `~/.gmojo/cas/inst/` (object symbols are the stable identifiers; CAS
   hashes from this session will not recur). Two diagnostic shells
   (stdlib grep for `__assert_enabled` definition site; CAS sidecar cat)
   were still running at park time and were cancelled by a server restart —
   rerun them.
2. **Test-pin updates in `test_gimple.py`** (no code change):
   (a) ~6687: replace the `test_raises` refusal pin with a supported-shape
   pin in the neighbouring pattern (`_mojogen_outer_h_helper(section, scale)`
   in cpp + `_gxx_syntax_ok(cpp)` + gcc syntax on the `.c`; build-and-run
   already probed correct in this round).
   (b) ~7583: `mojo_exc_type_set` → `mojo_exc_set_empty` in the
   StopIteration assertion (+ message/comment).
   (c) ~10854: `_mojo_dispatch_repr (` → `_mojo_dispatch_repr_owned (`.
   (d) ~17450: drop `mojo_is_registered_bytes`/`mojo_is_registered_dict`
   from must-have (keep `mojo_len_word`, `int64_t info;`); adjust the
   comment above (~17425) to the runtime-dispatch fact.
3. **Re-run** `test_gimple.py` in full after 1+2 (expect 496 tests, was
   486P/10F); then `python3 tools/suite.py stdlib` (compiled-path files
   touched: emit_infra, emit_exprs, module_gen, resolve_shared,
   monomorphize) and watch its two verdicts (skip count, unexpected-failure
   count must not increase). Do not run `make gate` (owner's call).
4. **Finish the original doc contract:** remove
   `disabled='bugs/gate-gimple.md'` from the `gimple` registration in
   `tools/suite.py`, delete this doc, fix every citation (known one:
   `bugs/COMPILE_FAIL_Tools_gdb_libpython.md` lines 30–33 cites
   `bugs/gate-gimple.md`; `test_suite.py`/`tools/test_gate_doc.py` mentions
   are synthetic fixtures, not citations), run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean — all in the
   fix commit. (Park directive forbade touching these this round.)
5. **Caveat probe (invented variant, not in the suite):**
   `global g; g = mk_str("<"); print(g(">"))` failed gcc with `'g'
   undeclared` at the read. Check after F7 whether this is real
   (global-declared read path) or an artefact of the probe shape; if real
   it is a separate bug, not part of failure 6's src.

**Unverified caveats.** No full `test_gimple.py` run after the checkpoint
fixes (only the targeted probes quoted above). F4's compiled-path behaviour
rests on the `infra_infer` precedent, not a self-host run. F9's
rebuild-once-on-hit path and memo-hit path are new code exercised only on
miss paths in probes so far. F7's stale-seed safety argument is by
construction (seed skipped for locally-bound names; global-declared route
rewrites the same value) plus probes, not a proof. Byte-identical-C
comparison was not applicable (these are behaviour fixes, not refactors).
