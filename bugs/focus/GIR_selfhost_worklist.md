SPLIT: GIR_selfhost_worklist-part2, GIR_selfhost_worklist-part7 (part4 closed 2026-12-22: acceptance test PASS on the flipped tree) (part3 closed 273c9e9e8; part6 closed a20n441 a27cfa1e8; part9 closed a20n444 e8cda04ca)

# GIR self-hosted compiler: per-program worklist

One line per failing class. Fix one, check it, delete the line. Delete this file when empty.
Context: `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)`. Harness: `/tmp/gcdev/prog/cmp_one.sh`
(MOJOC=binary), corpus `tools/pydiff_corpus`, 293 programs.
Measured with mojoc77 (HEAD, 2026-12-12): 267 SAME, 25 DIFF, 1 crash of 293 (mojoc76 246/46/1; mojoc75 228/64/1; mojoc51 before master's large merge 232/60/1). The only crash is params/41, which BOTH engines refuse alike (needs the `_mojo_dflt_` cell feature, patches/c4.md) — not a divergence. Second bootstrap (tools/bootstrap_dylib.py): 93/93 dylibs build, stage-A link ~24 min; stage A's python-level exceptions inside the compiled compiler were removed by the typed-read fixes, the remaining stage-A divergences are output diffs (re-measure with `python3 tools/bootstrap_dylib.py use`). [mojoc79: 276 SAME, no regressions vs mojoc77; full self-hosted --dump-full now reaches import compilation and dies in exprtypes._gmi_nested_struct_defs (list read of boxed element) while compiling fire_compiler] [mojoc104 (after upstream churn broke self-host to 0 SAME): 276 SAME of 293; 3 baseline programs strings/32, flow/14, params/33 still DIFF; see /tmp/gcdev/patches/stab.md]

Open crashes:
- funcs/28 `object is not subscriptable`: `arg_pairs: list` annotation landed, still crashes; next suspect the one-pair path in `lower_call_args`.
- params/41: refused by the Python reference too (mutable kw-only default on a generator); not a self-host bug, needs the `_mojo_dflt_` cell design in /tmp/gcdev/patches/c4.md.

Open, untraced (agent notes in /tmp/gcdev/patches/*.md):
- repr of containers holding None/bool use the generic `_mojo_repr_list` instead of `mojo_repr_list_kinds` (`_RuntimeKinded` list-subclass tag lost compiled): strings/17, strings/19, strings/20.
- `repr("\x00")` prints `''` (a `'\x00'` literal compiles to an empty C string): strings/18.
- keyword-argument packing for bare-statement calls: funcs/26; `*extra` slot padded with 0: params/30.
- untyped `acc` parameter gets int64_t: funcs/32, params/21.

Systemic finding (2026-12-10, do not retry blindly): ~150 GimpleGen attributes are assigned OUTSIDE `__init__` and read as `getattr(gen, '_x', default)`. A direct read `gen._x` after a dynamic store works self-hosted, but `getattr(gen, '_x', default)` on an attribute `__init__` never declares returned the default (this hid `_local_top_level_func_stmt_ids`, fixed by declaring it). Declaring ALL of them as `= None` crashed the compiled compiler at startup (`object is not iterable` in gen_module: readers with a non-None default such as `()` now got the erased None). Do it per attribute, matching each reader's default, with a stdlib compile and a self-host rebuild per small group. Candidates: /tmp/gcdev/attr_plan.json (108 None-only, 24 MIXED, 18 SAME); `_intu_local_copy_structs` is MIXED (readers pass `()` and `None`) and broke compile_stdlib when declared as None.

Master-tip self-host build break (2026-12-11): after master absorbed other lanes' typing work, `python3 fire.py build fire.py` refuses several modules with "a name bound to a container or pointer value ... also bound to a tagged generator word" (a parameter or local rebound to a different kind). Fixed on this branch: `cpp_core._cpp_literal_slot_ctype`, `_cpp_lower_posix_idioms`, the async-with protocol slots, `emit_calls._cont_arg` holders. STILL REFUSED at the last build (mojoc56): `myinterpreter.py` — `'args'` (MojoList *) and `'value'` (_AutoStubValue *) rebound in some function (find with `grep -a "ERROR: compiling" build log`; candidates for `args`: eval_CallExpr/invoke at the `args = _mojo_builtin_args(...)` rebind). Last good measurement is mojoc51 (232 SAME); no new measurement is possible until these refusals are cleared.

Scan/emission agreement for `gen`/`self` params exposes more of the same class (2026-12-11): seeding the scan's unannotated `gen`/`self` first params from `_selfhost_gen_self_param_ctype` (`resolve_shared._infer_return_elem_type` + `_infer_local_var_types_core`; patch preserved at tree root `b-scan-seeding.patch`, NOT landed) makes the scan type receivers `GimpleGen *` as emission does — but in a monolith build it then refuses `cpp_core` (bisected: with seeding, 2 refusals and the module dropped from `fire.ci`; without, clean). Mechanism: dict-get bindings off `gen` (`gen._generator_api.get(...)` cpp_core.py:2792, `getattr(gen, '_cpp_generator_var_api', {}).get(...)` :1060/:2441/:6734, `_generator_home_api.get` :2815/:13145, and `_cpp_tagged_next_api`'s triple-bound `api` :3481-3485) scan-type `MojoDict *` instead of the int64 word the slot historically carried, and the tagged-word store refusal (emit_stmts) fires. Cure per the landed pattern above (`_star: int = -1` slots, no-rebind helpers): annotate the word-slot locals `: int` or split names per binding; instance count unenumerated (the compile aborts at the first). Land the seeding together with those cures. (The `-Wint-conversion` build break that prompted this investigation is fixed without it: the frozen GimpleGen sigs now agree with the definitions — `emit_funcs._sgfs_inferred_ret` presence seeding plus word-annotation preference, and the `GimpleGen._get_fn_body -> list` annotation; gcc-verified.)

## Status 2026-12-13 (gir-build round 2: three more self-host build breaks fixed; fourth build owed)

`python3 fire.py build fire.py` on master d0b3d0951 (builds mojoc132 killed, mojoc133, mojoc134, all <= 16.1 GB). Each
stage exposed the next break; four root causes fixed at their emitters (no skip lists):

1. `cpp_core._cpp_async_api_is_foreign`: an `__mgco_` (stack-switch) callee has no C++ `{base}_Awaiter`/`_impl`, only
   the extern "C" `_start`. The protocol bridge's `AsyncExitStack.__aexit__` unit (contextlib host shim, link-inline) awaited
   `_run_word` through a typed `__mgco_*_Awaiter`; g++ refused the unit and the link then lacked every nested closure's
   `_make_closure`. Now composes via `_start` + DynAwaiter. Repro 1.6 s: `shim_main.py` over a copy of
   `runtime/host_shims/contextlib.mojo`. Test: `test_regress_codegen_ss_callee_awaited_from_cpp_bridge.py`.
2. `myinterpreter.py`: `_MojoScalarType.__call__`, `_coerce_to_declared_type`, `_declared_conversion`,
   `execute_VarDecl`, `execute_AugAssignStmt`, `_apply_augassign_op` return mixed int/float/object, so inference joined the
   return (and `value` param) to `double` and gcc died "invalid types in conversion to integer" (module `skip` in the
   build). Annotated `-> object`.
3. `gimple_codegen._merge_struct_inheritance`: a module imported by two siblings (`Float8DeviceRefusals` by emit_metal then
   emit_nvidia) is compiled once, so the second sibling's merge found no base and dropped inherited methods
   (`NvidiaEmitter__f8_init` implicit declaration). New `base_pool` parameter (structs of earlier-compiled modules; only
   answers a lookup the module's own view cannot). Test: `test_regress_codegen_shared_mixin_two_sibling_importers.py`.
4. `_SELFHOST_SIGS['_merge_struct_inheritance']` row updated to 3 params (the mojoc134 build died "conflicting types
   for '_merge_struct_inheritance'" until the row matched).

Verified before each build: compile_stdlib FAILED 0, dylib skip 0, test_tsolve 0, test_gir_build_gimple_operands OK.
NOT measured: the fourth build (item 4 unverified end-to-end) and the corpus count; the round's 3-build cap was reached.
Next: one `python3 tools/memcap.py --limit-gb 40 --time-limit-min 90 -- python3 fire.py build fire.py -o <bin>`
(script: gir-artifacts/build/run_build.sh N), then the cmp_one3.sh corpus vs prog/same122.txt. Notes: gir-artifacts/patches/build2.md.

## Status 2026-12-13 (gir-build: master self-host build unblocked in pieces; binary NOT yet produced)

`python3 fire.py build fire.py` on master 09013261b failed in gcc. Measured causes, each fixed at its
emitter and pinned by `test_gir_build_gimple_operands.py`:

1. **Host python moved to 3.15.2.** The dylib compiles CPython `argparse`/`_colorize`/`warnings`
   (`CPYTHON_DYLIB_MODULES`) from the host's Lib. 3.15's `_colorize` has `type X = Literal[...]`
   (PEP 695), which the parser read as the expression `type` plus an EAGER assignment, so module init
   referenced `typing.Literal` as a function: undefined `_typing_Literal`, every program aborted at
   load (the undefined-`_typing_Literal` load abort, closed with p10 in
   `test_stdlib_dylib_lazy_undefined_refs_probes.py`).
   Fix: `_parse_stmt` parses `type NAME[..] = expr` as an `is_alias` AssignStmt with the new
   `is_type_stmt` flag; `_gen_toplevel` does not evaluate it (struct table entry added in module_gen).
2. With that gone, `_colorize`'s module scope (`ANSIColors.__dict__.items()`) aborts at load in the
   dylib constructor, and 3.15 `argparse` itself does not compile (re.sub callback closure
   `_mojo_cb_..._expand_help_colorize` undeclared in 5 subclasses). The companions exist only to bind
   argparse's references, so `build_stdlib_dylib` now leaves them out when argparse did not compile.
   OPEN: argparse's closure-callback declaration gap (dylib `skip` count is 1, not 0, on python 3.15).
3. `fire_compiler` `self._parse_funcdef([])` etc: `_spread_default_value` passed `(int64_t)0` as a call
   argument (GIMPLE needs an SSA temp); now `_call_expr` with a typed pair (the "invalid argument to
   gimple call" at fire_compiler.py:11169).
4. `_cast`/`_cast_into`/`_copy` emitted `(int64_t)-2` and `_t = 0;` for word destinations (padding of
   `hint_star: int = -2`); routed through `_new_val`'s safe negative-literal spelling.
5. `_rt_args`: a string-pool global `_slit_N` is a VAR_DECL, now copied to a temp (myinterpreter
   `_MojoInvokeWrapper.__call__` `**kwargs` binder).
6. `_imported_overload_home_module` needs `-> str` (self-host conflicting-types).
7. Hidden `_clscell_<attr>` typedef fields of function-scoped classes (myinterpreter's
   `_MojoFloatLiteralType`, `sentinel`, `frozendict`) were registered in the imported module's temp gen
   but the typedef is rendered by the root gen: `_cell_struct_fields` is now shared like
   `struct_field_types` (emit_resolve).

Verified: compile_stdlib 610 passed / 0 failed; dylib skip 1 (argparse, python 3.15); test_tsolve 209 OK
(it was failing on master from item 1); the standalone gcc compile of `fire --dump` of fire_compiler,
myinterpreter and the `--dump-full` small repros is clean. Three `fire.py build fire.py` runs were used
(first killed by memcap's default 20 min limit: pass `--time-limit-min 90`, a build takes 20-28 min at
~15 GB; second and third found items 3-7). A fourth full build has NOT run, so the corpus count is
unmeasured (mojoc122 stays the last measured: 279 SAME).

## Status 2026-12-13 (gir-reg: self-host regression round, mojoc122)

Evidence root: /Users/mrs/net/chatgpt/claude/gir-artifacts (per-program results `prog/res*.txt`, harness `prog/cmp_t.sh`,
write-up `patches/reg.md`, net fix `reg/fix.diff` + `reg/fix_runtime.diff`, disassembly diff tools `reg/fcmp.py`, `reg/fd2.py`).

Landed: the 13 regressions of mojoc113 against mojoc104 (classes/25, containers/30, flow/13,15,16,18,41,43, funcs/20,29,37,
min/try_except, params/08) came from three defects, all fixed:
- bare `except:` capture decided by `ownership_destruct._exc_candidate_name`, whose `_starts_upper` test read a boxed `exc_type`
  through an unwrapping `isinstance(x, str)` (now `_starts_lower`, byte-level);
- pairs repr (`emit_infra._list_repr_fn`): `_nested_elem_types` read untyped (typed helpers `_nested_pair_spec`/`_nested_elem_text`);
- runtime `_slot_box_cached`: the per-slot box cache was sized once and read past its end after an append, so a 1-char string
  came back as a "box" (the funcs/39 flake); the cache now grows with the list (`test_ptr_registry.py --group boxkinds`).

Measured (mojoc122, 2026-12-13): 279 SAME of 293, a superset of mojoc104's 276 (funcs/39 SAME 8/8 runs); 13 DIFF + params/41.
Still differing (`prog/res122.txt`): classes/07, flow/14, 24, 35, funcs/09, 22, 26, 27, min/big_int_bitwise, min/ptr_print,
params/32, 33, strings/32. flow/14, params/33 and strings/32 were already DIFF in mojoc104 (patches/stab.md); the rest are
the older untyped-word clusters (default-argument capture, kwargs/varargs packing `*extra` padded with 0, global constants,
gen-with-args). params/41 is refused by both engines (`_mojo_dflt_` cell design in patches/c4.md), not a self-host divergence.
Next step per cluster: diff the program's .ci against the reference (`prog/cmp_t.sh`, output in /tmp/gcdev/cmpt/<name>/{s,p}) and
apply the `reg/fcmp.py` disassembly diff against mojoc104.

`--dump-full fire.py` by the compiled compiler: NOT achieved. Last data (patches/full3.md, full4.md): the run dies or is memcap-killed
(70 GB / 90 min on mojoc88; mojoc111 repro of module_gen 31 min, ~2.9 GB live, ownership_check SIGSEGV fixed by `not sdef`).
Open sub-errors: module_gen `//`, ownership_check `+`, `load_module_from_path`. No whole-fire run was made this round (40 GB rule).
Master itself (d3cd868c2) is not self-host-buildable: gcc fails at fire_compiler.py:11169 "invalid argument to gimple call"
(log: reg/drv_master_build.log); the build tree used was e6f1b06ad-based. Next step: bisect master's first bad commit with `reg/drv.py`.

Held back (not landed; diffs preserved in gir-artifacts/stale-diffs/): `wt-d2.diff` (d2c: 9 more programs but flow/33 segfaults ~50%
of runs; suspects `desired.append(f + '')` in module_gen, `_exc_name_text` read in stmts_shared) and `wt-gc.diff` (GC docs, plus S4
type-solver parameter adoption behind `FIRE_TSOLVE_PARAMS=1`, default off). Type solver status: bugs/focus/GIR_type_solver.md stays.
||||||| d3cd868c2


## Status (2026-12-13, planning round on branch `work/a20n05-gir-selfhost-worklist`): this file is not empty; do not delete it yet

No code changed this round. The blocker for every remaining item below is the same and is not
this lane's to spend: a self-hosted binary built from the current tree (`tools/selfhost_probe.py
build`, ~10 GB / memcap 30 per the part docs, over this lane's 8 GB memslot budget). Every part
doc below names that build the integrator's step. What this round did: measured the reference
path on the current tree, mapped every line above to its part doc, and transcribed the two
scratch-note designs (`c4.md`, `attr_plan.json` in the gir lane's scratch dir) into durable
form here, since scratch is not a bug queue.

### Measured this round (reference path, current tree)

- `python3 tools/pydiff.py` (reference-compiled program vs CPython) over the 16 corpus programs
  the lines above name — strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32, 41, 42;
  params/21, 30, 33; containers/34; flow/14 — prints `16 programs: OK 16`, exit 0, peak 2.1 GB
  under an 8 GB memslot. So the reference halves of parts 4 (repr kinds), 5 (NUL literal),
  6 (`!a`), 7 (statement kwargs) and 9 (untyped params) are landed and correct; what remains
  for them is only the self-hosted probe verdict, which needs the binary above.
- Line 25 (master-tip build break, mojoc56) is superseded: mojoc104 recovered the self-host to
  276 SAME of 293 (commit `a6ab8d09e`), past the refusals it lists. A later self-host build on
  checkpoint `36610b9c4` also completed and linked (recorded 2026-12-13 in the parked
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)` record). No build from current master was run or
  claimed this round; that measurement is still owed by whoever builds next.
- mojoc104's non-SAME set (17 of 293: 16 DIFF + the params/41 refusal) is: classes/07,
  flow/14, flow/24, flow/35, funcs/09, funcs/14, funcs/22, funcs/26, funcs/27, funcs/40,
  min/big_int_bitwise, min/ptr_print, min/sort_tuples, params/32, params/33, strings/32.
  Of these, funcs/26 is part 7's live item. Strings/32, flow/14 and params/33 (line 8's
  "3 baseline programs") have no part doc — they exist only in this file.

### Line-by-line disposition (where each line above now lives)

- containers/34 segfault → part 1, parked in `bugs/xhard/`. Not live work for this queue.
- funcs/28 `object is not subscriptable` → part 2 and subparts, parked in `bugs/xhard/`; the
  add3 spread leaf (the two list-literal spread shapes) is closed by probe-identical in the
  a20n437 round, closing commit `5415aa2cf`, its doc deleted; the reference pin test
  `test_gir_selfhost_worklist_part2_part2_part2.py` stays.
- params/41 refusal half → part 3, closed and deleted on master (commit `273c9e9e8`), pinned by
  `test_params41_reference_refusal.py`. The compile half (`_mojo_dflt_` cell) was explicitly
  left open in this file by that commit — see programme A below. It is recorded nowhere else.
- repr kinds (strings/17, 19, 20) → part 4 family, live in `bugs/hard/` (parts 4, 4-part2,
  4-part3, 4-part5; part4-part1 and part4-part3-part3 are parked in `bugs/xhard/`). Reference
  halves landed; `test_gir_selfhost_worklist_part4.py` is the proving test, needs `SELFHOST_OUT`.
- `repr("\x00")` (strings/18) → part 5, live in `bugs/hard/`; reference fix landed (modified
  UTF-8 `C0 80`), proving test `test_gir_selfhost_worklist_part5.py` needs `SELFHOST_OUT`.
- `!a` on literal f-strings (strings/10) → part 6, live in `bugs/hard/`; reference guard and
  row-annotation fix landed, proving test `test_gir_selfhost_worklist_part6.py` needs
  `SELFHOST_OUT`.
- Statement kwargs (funcs/26) → part 7 family, live in `bugs/hard/` and `bugs/` leaves
  (part7-part3 is the closer); proving test `test_gir_selfhost_worklist_part7.py`.
- `*extra` padded with 0 (params/30) → part 8, live in `bugs/hard/`; proving test
  `test_gir_selfhost_worklist_part8.py` needs `SELFHOST_OUT`.
- Untyped `acc`/`items` (funcs/32, params/21) → part 9 family, live in `bugs/hard/` (part9,
  part9-part3; part9-part2 parked in `bugs/xhard/`); proving tests
  `test_gir_selfhost_worklist_part9.py`, `test_gir_selfhost_worklist_part9_first_negative.py`.
- mojoc cwd segfault → part 10 closed 2026-12-14: ten-run harness green from the program directory and probe `identical` on this tree's binary (compiler fixes in ancestors `86bba5a6d` and `fd911352f`; harness `.ci`-output fix `602ba5e97`).

### Remaining programmes recorded only in this file (the reason it stays)

A. **params/41 compile half.** Today both engines refuse: `_refuse_dropped_companion`
   (`gimple_codegen.py`, called from `compile_to_gimple` and
   `compile_to_gimple_parallel_frozen`) fires because `def g(x, *, t=[])` falls off the
   stack-switch path — `_unrepresentable_kwonly` / `_default_is_faithful_literal`
   (`mojo/middle/coro.py`) accept only None/bool/int/float/str literals and bare names, so a
   container kwonly default routes the generator to the C++20 companion the single-.ci entry
   points cannot return. The cell mechanism already exists for non-generators
   (`_gmi_register_mutable_default_cells`, `module_gen.py`; consumed in `calls_shared.py`) but
   is unreachable for a lowered generator: the stack-switch body carries no `param_defaults`.
   Plan (from the c4 scratch design, transcribed 2026-12-13): (1) carry the container defaults
   onto the lowered body fd (or register their cells from the coro meta), and (2) relax
   `_default_is_faithful_literal` for containers only where that cell is registered
   (top-level defs). Relaxing (2) alone pads a NULL list and crashes — do not land it alone.
   Proving tests: `test_params41_reference_refusal.py` must flip to a compile-success pin;
   `fire.py --dump-full` on params/41 exits 0 with a `_mojo_dflt_g_t` cell in the `.ci`;
   pydiff on params/41 OK.
B. **Systemic undeclared GimpleGen attributes** (line 23). The scratch plan counts 150
   candidates (108 None-only, 24 MIXED, 18 SAME) but is stale in at least one entry, measured
   today: `_intu_local_copy_structs` is classified None-only there, yet its readers pass `()`
   (`emit_methods.py`, the `getattr(gen, '_intu_local_copy_structs', ())` gate) and `None`
   (`elab_intu.py`, `getattr(gen, '_intu_local_copy_structs', None)`) — it is MIXED, exactly as
   line 23 warns. Re-derive the plan from current readers before declaring anything.
   Plan unchanged: per attribute, match each reader's default, small groups, with
   `python3 tools/suite.py stdlib` and a self-host rebuild + corpus SAME count per group.
   Bulk `= None` declaration is known-harmful (line 23) — do not retry.
C. **Scan seeding + cpp_core word-slot cures** (line 27). Verified unlanded today: no
   `_selfhost_gen_self_param_ctype` use in `mojo/middle/resolve_shared.py`;
   `b-scan-seeding.patch` at the tree root is still the whole proposal. Cure sites have moved
   since line 27 was written; current dict-get bindings off `gen` in `cpp_core.py` include the
   `getattr(gen, '_cpp_generator_var_api', {}).get(...)` reads and `gen._generator_api.get` /
   `gen._generator_home_api.get` reads, plus `_cpp_tagged_next_api`. Plan unchanged: land the
   seeding together with `: int` annotations or split names at those bindings (instance count
   still unenumerated — the monolith compile aborts at the first refusal, so enumerate by
   repeated build-fix cycles), proving with stdlib compile + a monolith self-host build in
   which `cpp_core` is not dropped from `fire.ci`.
D. **mojoc104 non-SAME remainder with no part doc**: strings/32, flow/14, params/33 (and the
   other mojoc104 DIFFs listed above that no live part owns). Each needs, first, a current-tree
   binary and a `cmp_one`-style diff (self-hosted vs reference `.ci`) to localise; the
   reference path already matches CPython for strings/32, flow/14, params/33 (measured above),
   so these are self-host divergences, not reference bugs.

### Done when (unchanged)

Delete this file when empty. It is not empty: programmes A–D above are recorded only here, and
the live part docs (part 4/5/6/7/8/9 families and their leaves in `bugs/` and `bugs/hard/`)
still await their `SELFHOST_OUT` probe verdicts. The next round that can move this file is the
integrator's binary build: build once from master, run the part proving tests listed above,
record each verdict on its own part doc, and only then prune lines here.

## Status — 2026-12-14 (gir-fix lane): mojoc135 regression (250/293 vs mojoc122 279) diagnosed, three fixes landed unbuilt; no new binary

Binary mojoc135 (master ae87d62da) lost 29 programs. Causes, found by lldb on the binary (details in
gir-artifacts/patches/fix.md): (1) `_compute_exc_descendants`' new untyped `for key in descendants:
descendants[key]` -> `KeyError: None` on every class program (types.py, typed rewrite); (2) the compiled
`gen_print`'s `part_nodes` list has static elem prior 'p', so `_slot_kind_derive` stamped a struct slot 'p',
`mojo_list_get_boxed` returned a str box and `isinstance(node, CallExpr)` failed: wrong multi-arg print lowering
(runtime/fire_runtime.c `_slot_kind_derive`, struct word with prior 'p' -> 'i'); (3) `compiler_source_dir`'s
`os.environ.get('MOJO_HOME','')` ternary was boxed and `abspath` returned cwd, so annotated-parameter programs
died reading `<cwd>//fire_compiler.py` (module_loader.py, one-arg get). funcs/28 not diagnosed.
Not closed: all three gir-fix builds (mojoc140-142, master bc0cf6c9b + these fixes) failed in the gcc client unit
with funcs_shared.py ClosureLoader `var_decl`/`component_ref` "non-trivial conversion" (upstream a20n237's
unmasked locus; the `ClosureLoader.gen` diagnosis in the selfhost-build gcc-failures doc (deleted at fleet green, `3169f082c`) is wrong: renaming the
field changed nothing). Last candidate (hoist `_parsed` to module-level `_CLOSURE_PARSED`) is unbuilt. Corpus
count after fixes: not measured.
||||||| 888f4d0bb


## Status 2026-12-14 (a20n365 umbrella reconcile, branch `work/a20n365-gir-selfhost-worklist`, base `0a371f02a` = master): programmes A–D all remain; 11 part leaves deleted since a20n05; doc stays

Planning round, no code changed. Reconciles the a20n05 mapping above against
current master (`0a371f02a`). The blocker for every remaining item is still the
same fleet-form gb30 self-host build: the scan fix `b4c7e0669` (lane a20n304)
is landed on master in `237042a19` (ancestry verified, as is the earlier green
base `879acb224`), but the confirmation lane (a20n320) still tips at
`237042a19` with no fleet-green report on master, so no `SELFHOST_OUT` verdict
exists for any live part below. Sibling/CAS binaries are not proof and none was
used; no gb30 build was duplicated this round.

### Landed and deleted since a20n05 (11 leaves, absent at `0a371f02a`)

- part2-part1-part2-part1 — `c4a4be87b` (a20n353; the `full_arg_pairs` refusal,
  already fixed upstream in `b4c7e0669`).
- part2-part1-part2-part2 — `88e94a165` (a20n349 round 2).
- part2-part1-part2-part3 — `f3a3958c3` (a20n351).
- part2-part4-part1-part1 — `91520fc68` (a20n223, explicit kw beside `**spread`).
- part2-part4-part1-part2 — `61818e598` (a20n236, nested closure spreads).
- part2-part4-part1-part3 — `58c41fc0e` (a20n230, spread/pound collision).
- part2-part4-part1-part4 — `a1a86efc2` (non-string `**` keys raise TypeError).
- part2-part4-part1-part5 — `ab517ad58` (a20n231, omitted-params naming).
- part2-part4-part2-part1 — `c9b2f2ded` (binder literal-`*` arm pin).
- part4-part3-part3-part1 — `8ee031ff6` (a20n224, `is_none_literal_expr` route).
- part4-part3-part3-part2 — `210674c0d` (a20n218, per-shape kinds rows).

### Still live (36 part files; reference halves green, binary verdicts owed)

Every family root remains live in `bugs/` or `bugs/hard/`: part1
(containers/34), the part2 tree (funcs/28 add3 leaf part2-part1-part2-part4
still live, a20n362 round 3; part2-part2-part2 still live, its a20n194 gb30
attempt recorded gcc-red on the pre-scan-fix tree), part4 + part4-part2 +
part4-part3 tree, part5, part6, part7 + part7-part1/part7-part2/part7-part3
(funcs/26 closer still live), part8, part9 + part9-part2/part9-part3.
The Dec-14 rounds on these docs (lanes a20n259–a20n363, e.g. part8 in
`e11c0197a`, part7 in `4448f7437`) uniformly record: reference half fresh-green,
per-module `emit_calls` dump clean where measured, no gb30 run, fleet green
unreported, doc stays. The top-of-file open lines therefore keep their a20n05
dispositions unchanged; the params/41 refusal half stays closed by
`273c9e9e8` (its compile half is programme A below).

Fresh measurement this round (the umbrella-level quick test named above):
`tools/memslot.py --gb 8 -- python3 tools/pydiff.py` over the same 16 corpus
programs a20n05 measured (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32,
41, 42; params/21, 30, 33; containers/34; flow/14) prints `16 programs: OK 16`,
exit 0, peak 2.1 GB at `0a371f02a`. So the reference halves of parts 1, 4, 5, 6,
7, 8, 9 remain landed and correct; only the self-hosted verdicts are owed.

### Programmes A–D: all still unlanded (re-verified in code at `0a371f02a`)

- **A. params/41 compile half** — unchanged shape. `_refuse_dropped_companion`
  still fires (`gimple_codegen.py:8740`, called at :8685/:8730);
  `_default_is_faithful_literal` (`mojo/middle/coro.py:3211`) still accepts only
  scalar literals and module-function refs, gated by `_unrepresentable_kwonly`
  (coro.py:3262, called :3817/:5502); `_mojo_dflt_` cells exist only on the
  non-generator path (`mojo/backend_gimple/module_gen.py:18884`). Not a bounded
  slice: carrying container defaults onto the lowered generator body (or
  registering their cells from coro meta) is coro-lowering work, and relaxing
  `_default_is_faithful_literal` alone is known-harmful (a20n05). Proving test
  `test_params41_reference_refusal.py` still pins the refusal.
- **B. Undeclared GimpleGen attributes** — unchanged. `_intu_local_copy_structs`
  is still MIXED and undeclared: reader default `()` at
  `mojo/backend_gimple/emit_methods.py:3677`, default `None` (then a fresh set
  stored) at `mojo/backend_gimple/elab_intu.py:5114`, no declaration in
  `GimpleGen` (`gimple_codegen.py`). Next step stands: re-derive the candidate
  census from current `getattr(gen, ...)` readers, classify per reader default,
  declare in small groups matching each default — each group owes stdlib
  compile plus a self-host rebuild, so it cannot complete before the fleet
  binary below exists.
- **C. Scan seeding + cpp_core word-slot cures** — unchanged.
  `_selfhost_gen_self_param_ctype` is still absent from
  `mojo/middle/resolve_shared.py` (no hit; `git log -S` for that file empty)
  although the symbol exists in other modules, `b-scan-seeding.patch` is still
  at the tree root, and the `cpp_core.py` dict-get word slots it would cure are
  still live (e.g. `getattr(gen, '_cpp_generator_var_api', {}).get(...)` at
  :1069/:2814/:7279, `gen._generator_api.get` :3190, `gen._generator_home_api`
  :3213, `_cpp_tagged_next_api` :3896). Next step stands: land seeding together
  with `: int` annotations or split names, enumerating instances by repeated
  monolith build-fix cycles.
- **D. mojoc104 non-SAME remainder with no part doc** — unchanged and still
  binary-blocked: strings/32, flow/14, params/33 (reference halves OK in the
  fresh 16/16 above) plus classes/07, flow/24, flow/35, funcs/09, funcs/14,
  funcs/22, funcs/27, funcs/40, min/big_int_bitwise, min/ptr_print,
  min/sort_tuples, params/32. Localise each by a `cmp_one`-style diff
  (self-hosted vs reference `.ci`) once a from-tree binary exists.

### Exact next sequence

1. The a20n320 fleet gb30 confirmation for `b4c7e0669`/`237042a19` reports green
   on master (build exit 0, ladder prints 1, one GIR probe `identical` through
   that from-tree binary). Do not duplicate its build.
2. From that tree, build once fleet-form and run every live part's proving test
   with `SELFHOST_OUT` set (part4/5/6/7/8/9/10 families and their leaves);
   record each verdict on its own part doc and delete a part doc only on an
   observed `identical`.
3. Re-measure the corpus SAME count against the recorded baselines (mojoc104:
   276, mojoc122: 279 — both stale, pre-regression) and localise programme D by
   `.ci` diffs.
4. Then programmes A, B, C above, in that order or as interleaved by the
   integrator; A flips `test_params41_reference_refusal.py` to a
   compile-success pin, B and C each owe stdlib compile per group.

### Done when (unchanged)

Delete this file when empty. It is not empty: 37 live part files await binary
verdicts and programmes A–D remain, all recorded above with their loci. This
round lands no code, so no stdlib/test_gimple verdict is owed (docs-only);
the dangling-refs ratchet is kept at zero NEW citations (fixes named by hash,
never by a deleted doc's path).

### Status 2026-12-14 (lane gir-fix): self-host build works again; corpus 225/293 (mojoc153)

Measured: master could not self-host-build (gcc `invalid argument to gimple call`, `ClosureLoader`
`non-trivial conversion`, `emit_calls` dual-use-name refusals). `gir-fix` builds again (`mojoc153`,
peak 14.6 GB, ~25 min) and matches **225 of 293** corpus programs (67 DIFF, 1 CRASH = params/41);
the previous good build `mojoc122` matched 279, so 55 programs are still lost (list:
`gir-artifacts/prog/s153.txt` vs `same122.txt`).

Fixed this round (each confirmed by a built binary): `ClosureLoader.owner` held in a list (field was
typed `GimpleGen *` while `__init__` stayed `int64_t`); `emit_calls` `full_arg_pairs`/`_as_list` dual-use
names; `tsolve.summarize` `_target_names` -> `_ts_target_names` and `_Mod.names` -> `top_names`
(compiled attribute typing and bare-name dispatch are per bare name: another class in the same file has
`names: list`, and `fire_compiler`/`literal_bindings` define a two-arg `_target_names`);
`emit_exprs._target_names` -> `_ex_target_names`; bare `except:` capture, pairs repr, box-cache growth
(gir-reg); typed `exc_descendants`, struct-word slot kind, one-arg `MOJO_HOME` getenv (gir-fix).

Open, next step: the 55 lost programs share one visible divergence. Example `containers/01`:
`print(fill(0))` where `fill` returns a list of ints. The reference emits `mojo_repr_list_ints (_t32)`;
the compiled compiler emits the generic `_mojo_repr_list (_t32)`: it loses the element type of a
function's list RETURN, so every `print`/repr of such a value takes the generic path (and keeps the repr
cluster alive, which is why the cluster is also present). Find where the return element type of a list
function is recorded/read (return-type inference tables read untyped in the binary: the `.get()`/`is None`
quirks in `infra_infer`/`emit_resolve`) and compare the two outputs of `containers/01`, `classes/02`,
`flow/09` with `diff s/*.ci p/*.ci` under `gir-artifacts/build/cmp/<prog>/`. Two attempted fixes in
`module_gen` (typed repr-cluster gate constants; typed append of the cluster declarations) were measured
and changed nothing: the gate was a symptom, not the cause.

### Status 2026-12-14 (lane gir-ret): 225 -> 239/293 (mojoc162); classes/* regression diagnosed, fix committed UNBUILT

Builds mojoc160/161/162 (3 of 3 used). SAME: 151 (160, ctor-name crash), 231 (161), 239 (162).
Landed and confirmed by lldb on the binary: (1) a function's list-return element type was stored as a
`Type` into a `dict[str,str]` (`_elem_name` at the store); (2) fresh list args never freed because a
module-attribute call does not pad defaults (`free_fresh_nonescaping_call_args` now takes explicit
`is_method`); (3) empty cast `()x` from `var_types.get(x, '<str>')` boxing a `Type` (`_var_spelling`);
(4) bare-name attribute collisions: `Sig.params` -> `sig_params` (NOT `param_types`, that is the lambda AST
field), `FnSummary.params` -> `param_vars`, `ClassSummary.fields/methods` -> `field_vars/method_fns`;
(5) ctor-name tables read through typed `_struct_import_alias` / `_struct_c_rename` (the untyped `.get`
miss box crashed every class-instantiating program in mojoc160); (6) `_ctor_sym` prefers the file stem
over leaked coroutine body names (fixes the 5 `register_getattr_<stem>` DIFFs).
Remaining: 41 of the 279 same122 programs not SAME in mojoc162, 37 of them `classes/*` + min/class_dunder,
min/inherit, funcs/13, 19, 34, 37, containers/31. Cause (lldb, mojoc162): `method_measured_ret` reads
`node.body` on an untyped handle; the binary resolves `.body` by bare name and passes an empty list, so every
unannotated method measures `void` (`void Rectangle_area`). Fix committed this round
(`node = _as_funcdef_node(node)`), NOT built (build budget spent): next round builds mojoc163 and re-runs the
corpus; other untyped `node.body`/`node.params` reads in emit_funcs may need the same view.

## Status 2026-12-14 (a20n418 GIR part5): NUL-string repr identical on from-tree binary, part5 doc deleted (full)

The part 5 doc (the `repr("\x00")` / `strings/18_repr_string_quotes.py` defect: a
NUL-bearing literal compiled to an empty C string) is deleted in closing
commit `297fe2535a` (a20n418 lane); its SPLIT leaves part5-part1 and part5-part2
closed earlier and are ancestors of this tree (integrates `bf39133ea` and
`72b3f3ad5`). Evidence on this tree (base `6dd78406a` = master; fleet green
`3169f082c` an ancestor): fresh reference half — `test_gimple_string_nul_literal.py`
PASS (peak 1.1 GB), `tools/pydiff.py` on strings/18 prints `1 programs: OK 1`,
`fire.py run` matches CPython byte for byte including `'\x00'`; Done-when test
with `SELFHOST_OUT` unset FAILs as required. Sole from-tree build
(`tools/memslot.py --gb 30 --minutes 240 -- tools/selfhost_probe.py build <abs dir>`):
exit 0, peak 16.5 GB, no sibling/CAS binary. Done-when with that binary:
`18_repr_string_quotes rc=0 utf8-ok identical (0 diff lines)`, exit 0. No
production code touched. The part5 pin tests stay as regression pins; their
doc citations are rewritten above to name the defect, not the deleted doc.

### Status 2026-12-14 (a20n421 lane): part 8 closed — `params/30` probe `identical`

Part 8 (the `*extra` slot padded with 0 on `params/30_kwargs_dict_collect.py`) is
closed and its doc deleted in this commit: the reference fixes `8cb45b5f2` (a
concrete `*extra` slot pads an empty tuple-marked `mojo_list_new()`, never 0/NULL;
slot reserved by `module_gen` writing `_func_vararg_slot[name] = _star_i`, zero-fill
was the generic pad in `_lnc_pad_args` and its statement twin) and `2e6305b70`
(`_pop_spread_param` marks the dict-pop result tagged, so a `False` keyword-only
default under `**` spread is not re-boxed to True) are ancestors of this base. This
round: fresh reference half green (`tools/pydiff.py` on `params/30` + `params/31` =
`2 programs: OK 2`; the empty-pack, part2, part3 and spread-fixed pins pass; the
Done-when test with `SELFHOST_OUT` unset fails exit 1 as designed), then a sole
from-tree fleet-form gb30/240 self-host build (exit 0, peak 17.3 GB; no sibling or
CAS binary used) and the Done-when test with `SELFHOST_OUT` set PASS — direct probe
`30_kwargs_dict_collect ... identical (0 diff lines)` (and `params/31` identical).
The SPLIT line above drops part 8, the hard-index row is removed, and the citing
test docstrings are rewritten to name the bug, all in this commit. This umbrella
stays open for its remaining parts; no verdict for their shapes is claimed here.
No production code was touched this round.

### Status 2026-12-14 (lane a20n425): part 1 (containers/34) closed — probe `identical` on a from-tree binary

Branch `work/a20n425-gir-selfhost-worklist-part1`, base `22c438aab`
(= master at measurement time). No production code touched this
round, so no compiled-path gate is owed beyond the named tests'
own halves, which ran below.

Reconciled ancestors on this base (all `git merge-base --is-ancestor`
true): checkpoint `677172e68` (fixes 1–5), superseding rewrite
`776a762fc` (fix 6 closed by construction), scan fix `b4c7e0669`
landed via `237042a19`, and fleet green `3169f082c`.

Measured fresh on this tree:

- Reference pins under gb8: `test_gir_selfhost_worklist_part1_part1.py`
  4/4 OK; `test_gir_selfhost_worklist_part1_part2.py` PASS (no
  `mojo_set_sorted(` in the reference containers/34 compile);
  `test_unknown_decl_check.py` ok. The named test without
  `SELFHOST_OUT` still fails loudly naming the env var (by design).
- Sole from-tree build: `python3 tools/memslot.py --gb 30
  --minutes 240` wrapping `python3 tools/selfhost_probe.py build
  <absolute-out-dir>` (no nested memcap): exit 0, peak 17.6 GB,
  `mojo_selfhost` produced. No sibling/CAS binary was substituted.
- `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part1.py`
  under gb8: exit 0, 1 test OK. Direct probe line:
  `34_list_copy_independent rc=0 utf8-ok identical (0 diff lines)`.
  The binary `.ci` is byte-identical to the reference `.ci`
  (`cmp` clean) and neither contains `mojo_set_sorted(` (0 hits
  each). The refined `stdlib_path` leaf suspect in
  `unknown_decl_check` did not fire: no unknown-declaration
  divergence on this program, so no code fix was made.

The part 1 doc is deleted in closing commit `a9bb69e2e`
(this lane a20n425); the SPLIT line and the open-crashes bullet
above are repaired, and its hard-README citation row is dropped.
This parent doc is not deleted here: it stays for its own lane.

### Status 2026-12-14 (lane a20n441): part 6 closed — `!a` on literal f-strings probe `identical`

Part 6 (the `!a` conversion dropped on a literal f-string, `strings/10`) is
closed and its doc deleted in closing commit `a27cfa1e8` (lane a20n441): the reference fixes
are ancestors of this base (`7f2ea7f3d`/`6aa8ab5bf` part 1 annotated `gen`,
`b4943719c` part 2 re-tags `_spec`/`_conv` with `_as_str`, `b7aba5e16` the
parallel cpp-path consumer mirror). The non-literal f-string path already
handled `!a` through the shared `_parse_fstring_parts` parser and its
consumers, so no parallel path was added. Measured fresh on this tree:
reference guards pass (`test_gir_selfhost_worklist_part6.py` with
`SELFHOST_OUT` unset fails as designed naming the env var; part1/part2 pins
PASS; reference dump carries 2 `mojo_ascii_escape` calls for the two `!a`
interpolations), then a sole from-tree fleet-form gb30/240 build (exit 0,
peak 17.9 GB; no sibling/CAS binary, no nested memcap) and the Done-when
test with `SELFHOST_OUT` set PASS: `10_fstring_conversions rc=0 utf8-ok
identical (0 diff lines)`. The cpp-path generator shape (a generator body
with `f"{s!a}"` etc.) also probes `identical`, and the self-hosted dump
carries 5 `mojo_ascii_escape` calls. The SPLIT line above drops part 6, the
open bullet for strings/10 is removed, and the hard-README row is dropped,
all in this commit. No production code was touched this round, so no
compiled-path verification beyond the named test halves is owed. This
umbrella stays open for its remaining parts.

## Status 2026-12-15 (a20n477 census vs HEAD `95fcf54a0`): every SPLIT child re-verified; part3 token dropped; umbrella stays

Branch `work/a20n477-gir-selfhost-worklist`, at master `95fcf54a0`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `ls`/`find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (a20n473 partial; binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail): its own deletion/binary half still owed; blocked by the `_is_instance` whole-TU gcc wall (see addendum below) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail): deletion owed there once the whole-program conflicting-types family lands |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc. SPLIT token dropped in this census commit |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n471 partial; `_is_instance` wall first, then the a20n470 ctor family) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there. Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification and
this round's sole gb30 build measure follow in the addendum to this
entry; no child doc was edited by this lane (stay-in-stem).

### Addendum 2026-12-15 (a20n477): reference half fresh; sole gb30 build RED on the same `_is_instance` wall — no probe verdict on this tree, doc stays

Reference half of this umbrella's own named items (top-of-file open
lines), measured fresh at HEAD `95fcf54a0` + census commit
`6a6bd3297`, under memslot gb8:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365 rounds
  named (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32, 41, 42;
  params/21, 30, 33; containers/34; flow/14): `16 programs: OK 16`,
  exit 0, peak 2.2 GB. So none of the top-of-file bullets reproduce
  reference-side: funcs/28 no longer crashes the reference,
  strings/17/19/20 repr kinds, strings/18 NUL repr, funcs/26 kwargs
  packing, params/30 `*extra` pad, and funcs/32/params/21 untyped
  `acc` all match CPython. Their self-hosted halves remain owed
  (below).
- params/41 splits by entry point (new measurement, both fresh):
  `tools/pydiff.py` on it prints `1 programs: OK 1` (peak 0.2 GB,
  the build/`compile_mojo_to_gimple_exe` path matches CPython), but
  `test_params41_reference_refusal.py` PASSes its refusal pin —
  `fire.py --dump-full` exits 1 with "cannot compile this program
  to a single .ci" / "companion .cpp that compile_to_gimple cannot
  return" and writes no `.ci`. So this bullet still reproduces
  reference-side on the single-.ci path only; programme A below is
  unchanged.
- Programmes A–C loci re-grepped at this HEAD, all still unlanded:
  A — `_refuse_dropped_companion` (`gimple_codegen.py:8854`, called
  `:8799`/`:8844`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:3872`, default
  `None` at `elab_intu.py:5114`, no declaration hit in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py`, `b-scan-seeding.patch` still at
  the tree root, and the `cpp_core.py` dict-get word slots still
  live (`:1071`, `:2816`, `:3229`, `_cpp_tagged_next_api` `:3912`).
  D — strings/32, flow/14, params/33 are in the OK-16 reference set
  above; localising them needs a from-tree binary (below).

Sole gb30 build MEASURE this round (`tools/memslot.py --gb 30
--minutes 240 --label a20n477-build -- python3
tools/selfhost_probe.py build <abs>/build/selfhost-a20n477`, no
nested memcap, no sibling/CAS binary, no `--no-cache`): admitted
after the FIFO wait (76.0 of 96.0 GB in use, 3 ahead at enqueue),
**exit 1, peak 17.0 GB, no `mojo_selfhost` produced** (out dir
empty; log `build/selfhost-a20n477-build.log`, 608966 lines, in
this worktree). The only real gcc `error:` diagnostics (7 physical
lines, 6 unique positions, excluding source-text quotations in the
TU dump) are verbatim one family:

    myinterpreter.py:4706:58: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
    myinterpreter.py:4706:60: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
    myinterpreter.py:4752:65: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
    myinterpreter.py:4775:61: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
    myinterpreter.py:4775:65: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
    myinterpreter.py:6061:61: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]

(`:4775:61` appears twice in the log.) This is the identical wall
a20n471/a20n473 recorded at `63123f506`; the a20n470 interim land
`a816bca16` is an ancestor of this HEAD but touches
`gimple_codegen.py`/`runtime/fire_runtime.c`/test/`tools/suite.py`
only (not `myinterpreter.py`), so the wall is unchanged here.
Link and every probe were never reached, so the a20n470
registration-ctor family behind it remains unmeasured on this
tree. No cas.py bug is proven or claimed (no `--no-cache` used;
the build reached the real gcc compile of the sibling TU).

Verdict this round: **partial** (census `6a6bd3297` + reference
half + sole build measurement landed; binary clause blocked first
by the `_is_instance` int-conversion red, a20n470-owned, then by
its ctor family). No probe verdict for any part is claimed on
this tree, and this doc is NOT deleted: the SPLIT line still names
part2, part4 and part7 (leaf part7-part1-part1 live), and
programmes A–D remain. No production code was touched, so no
stdlib/test_gimple delta is owed or claimed.

Exact closing sequence:

1. The `_is_instance` arg-3 typing fix lands on master (a20n470
   lane or the sibling-TU owning lane; re-check ancestry against
   the then-base first). If `:4706/:4752/:4775/:6061` still
   diagnose, stop there — do not duplicate the fix here.
2. One fresh sole gb30 fleet-form build from that master
   (absolute out dir, no nested memcap, no sibling/CAS binary);
   the binary must appear as `<abs-dir>/mojo_selfhost`. If it
   links but probes are DIFFERENT on the registration-ctor
   family, that is the a20n470 locus — record verbatim, do not
   re-attribute to any part's named shapes.
3. On that binary, run every live part's proving test with
   `SELFHOST_OUT` set (part2's `test_gir_selfhost_worklist_part2.py`,
   part4's `test_gir_selfhost_worklist_part4.py`, the
   part7-part1-part1 extended shapes per its own doc, and the
   part2-part2 / part2-part4-part3 tails in their docs); record
   each verdict on its own part doc and delete a part doc only on
   an observed `identical`.
4. Then programmes A–D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
5. Only when the SPLIT line is empty, delete this file in that
   commit and run `python3 tools/dangling_doc_refs.py --ratchet`
   to zero-NEW.

## Status 2026-12-15 (a20n512 census vs HEAD `76facd728`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n512-gir-selfhost-worklist`, at master `76facd728`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `ls`/`find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n477 census at `95fcf54a0` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n510 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n511). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n512): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `76facd728` (= master at round start;
code identical at the census commit), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477
  rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32,
  41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.3 GB (label
  `a20n512-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n512-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n512-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:3872`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `76facd728` and
re-checked immediately before the build decision on master
`7f6c54948` (master advanced one unrelated land commit mid-round,
touching only an unrelated `bugs/` doc; HEAD here is the census
commit on `76facd728`):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on lane a20n493's branch. Lane
  a20n493's tip beyond `85bff83a3`: `git log
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` is
  empty — the tip IS `85bff83a3` exactly, an ancestor of master.
  The wall STANDS unaddressed.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`; also
  `126e6bd29` `_is_instance` and `ac0b60267` ctor), but the fixed4
  REBUILD verdict is still OWED. Measured by reading only
  (sibling tree and processes untouched beyond ps/log
  identification, never waited on or killed): the build is still
  LIVE in memslot (label `a20n493-build-fixed4`; ps tree bash
  35565 / memslot 35578 / memcap 48282 / `selfhost_probe.py build`
  48284, with gcc 69376 / `cc1` 69377 still compiling `fire.ci` at
  the pre-decision re-check, cc1 etime 12:02, tree etime 38:30),
  its out dir `build/selfhost-a20n493-fixed4/` in the sibling tree
  is still empty, and its build log is still 2 lines. Not cleared;
  ancestry alone is not a binary verdict for this base.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum. No production code
touched; no stdlib/`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n477
sequence above):

1. An emit_loops x13 fix landed on master AND the int-len
   fixed-rebuild (fixed4 or successor) binary verdict recorded
   on a master tree.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the owed fixed4 verdict). This doc is NOT deleted:
the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n517 census vs HEAD `ab30eaf41`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n517-gir-selfhost-worklist`, at master `ab30eaf41`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n512 census at `76facd728` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n515 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n516). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n517): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `ab30eaf41` (= master at round start
and at the pre-decision re-check; code identical at the census
commit `2d744a55e`), each under `tools/memslot.py --gb 8
--minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512 rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26,
  28, 32, 41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.4 GB (label
  `a20n517-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n517-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n517-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:3872`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `ab30eaf41` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `2d744a55e` on `ab30eaf41`):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on lane a20n493's branch. Lane
  a20n493's tip beyond `85bff83a3`: `git log
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` is
  empty — the tip IS `85bff83a3` exactly, an ancestor of master.
  The wall STANDS unaddressed.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`; also
  `126e6bd29` `_is_instance` and `ac0b60267` ctor), but the fixed4
  REBUILD verdict is still OWED. Measured by reading only
  (sibling tree and processes untouched beyond ps/log
  identification, never waited on or killed): the build is still
  LIVE in memslot (label `a20n493-build-fixed4`; ps tree bash
  35565 / memslot 35578 / memcap 48282 / `selfhost_probe.py build`
  48284, with gcc 69376 / `cc1` 69377 still compiling `fire.ci` at
  the pre-decision re-check, cc1 etime 24:11 at 98.8% CPU, tree
  etime 50:39), its out dir `build/selfhost-a20n493-fixed4/` in
  the sibling tree is still empty, and its build log is still
  2 lines. Not cleared; ancestry alone is not a binary verdict
  for this base.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum. No production code
touched; no stdlib/`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n512
sequence above):

1. An emit_loops x13 fix landed on master AND the int-len
   fixed-rebuild (fixed4 or successor) binary verdict recorded
   on a master tree.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the owed fixed4 verdict). This doc is NOT deleted:
the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n523 census vs HEAD `209dd3248`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n523-gir-selfhost-worklist`, at master `209dd3248`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n517 census at `ab30eaf41` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n520 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n521). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n523): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `209dd3248` (= master at round start
and at the pre-decision re-check; code identical at the census
commit `ee859e259`), each under `tools/memslot.py --gb 8
--minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517 rounds named (strings/17, 19, 20, 18, 10, 32;
  funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.3 GB (label
  `a20n523-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n523-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n523-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:3872`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `209dd3248` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `ee859e259` on `209dd3248`):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on lane a20n493's branch. Lane
  a20n493's tip beyond `85bff83a3`: `git log
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` is
  empty — the tip IS `85bff83a3` exactly, an ancestor of master.
  The wall STANDS unaddressed.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`; also
  `126e6bd29` `_is_instance` and `ac0b60267` ctor). The fixed4
  BUILD itself finished rc0-linked in the sibling lane
  (sibling-measured in a20n519: peak 17.3 GB, `mojo_selfhost`
  present there), but the corpus PROBE verdict is still owed by
  the a20n493 owner lane: read-only git reads only this round
  (sibling tree and processes never touched, not waited on or
  killed) show NO recount/verdict commits on the n493 branch
  beyond `85bff83a3` (`85bff83a3..<branch>` and `master..<branch>`
  both empty). A sibling build rc0 is not a master-tree corpus
  verdict — the same position a20n520/a20n521 recorded. Not
  cleared; and the standing emit_loops wall keeps this step open
  regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum. No production code
touched; no stdlib/`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n517
sequence above):

1. An emit_loops x13 fix landed on master AND the int-len
   fixed-rebuild (fixed4 or successor) corpus-probe verdict
   recorded on a master tree (the fixed4 build rc0 alone does
   not satisfy it).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the owed fixed4 corpus verdict). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n528 census vs HEAD `081708628`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n528-gir-selfhost-worklist`, at master `081708628`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n523 census at `209dd3248` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n526 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n527). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n528): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `081708628` (= master at round start
and at the pre-decision re-check; code identical at the census
commit `20ac17e07`), each under `tools/memslot.py --gb 8
--minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523 rounds named (strings/17, 19, 20, 18, 10,
  32; funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.2 GB (label
  `a20n528-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n528-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n528-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:3872`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `081708628` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `20ac17e07` on `081708628`):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on lane a20n493's branch. Lane
  a20n493's tip beyond `f33b2f55b`: `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` is
  empty — the tip IS `f33b2f55b` exactly (locus5, landed via the
  interim land), 0 unique commits vs master
  (`master..<branch>` empty; `master...<branch>` = 179/0). The
  wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), but the fixed5 REBUILD corpus-probe verdict is still
  OWED by the a20n493 owner lane: read-only git reads only this
  round (sibling tree and processes never touched, not waited on
  or killed) show NO verdict/recount commit on the n493 branch
  beyond `f33b2f55b` (`f33b2f55b..<branch>` empty), and the only
  `fixed5` mentions on master are the `2f5f7fa28` interim land
  ("fixed5 building") and sibling-lane Status commits recording
  the verdict as owed — no corpus verdict commit. A sibling build
  rc0 is not a master-tree corpus verdict — the same position
  a20n523/a20n526/a20n527 recorded. Not cleared; and the standing
  emit_loops wall keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum. No production code
touched; no stdlib/`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n523
sequence above):

1. An emit_loops x13 fix landed on master AND the int-len
   fixed-rebuild (fixed5 or successor) corpus-probe verdict
   recorded on a master tree (a sibling build rc0 alone does
   not satisfy it).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the owed fixed5 corpus verdict). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n533 census vs HEAD `00460ce78`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n533-gir-selfhost-worklist`, at master `00460ce78`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n528 census at `081708628` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n531 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n532). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n533): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `00460ce78` (= master at round start
and at the pre-decision re-check; code identical at the census
commit `5c0e3b360`), each under `tools/memslot.py --gb 8
--minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528 rounds named (strings/17, 19, 20,
  18, 10, 32; funcs/26, 28, 32, 41, 42; params/21, 30, 33;
  containers/34; flow/14): `16 programs: OK 16`, exit 0, peak 2.2 GB
  (label `a20n533-pydiff16`). So none of the top-of-file bullets
  reproduce reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n533-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n533-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:3872`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `00460ce78` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `5c0e3b360` on `00460ce78`, so
`HEAD...master` = 1/0):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on lane a20n493's branch. Lane
  a20n493's tip beyond `f33b2f55b`: `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` is
  empty — the tip IS `f33b2f55b` exactly (locus5, landed via the
  interim land), 0 unique commits vs master
  (`master..<branch>` empty; `master...<branch>` = 191/0). The
  wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), but the fixed5 REBUILD corpus-probe verdict is still
  OWED by the a20n493 owner lane: read-only git reads only this
  round (sibling tree and processes never touched, not waited on
  or killed) show NO verdict/recount commit on the n493 branch
  beyond `f33b2f55b` (`f33b2f55b..<branch>` empty), and the only
  `fixed5` mentions on master are the `2f5f7fa28` interim land
  ("fixed5 building") and sibling-lane Status commits recording
  the verdict as owed — no corpus verdict commit. A sibling build
  rc0 is not a master-tree corpus verdict — the same position
  a20n528/a20n531/a20n532 recorded. Not cleared; and the standing
  emit_loops wall keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum. No production code
touched; no stdlib/`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n528
sequence above):

1. An emit_loops x13 fix landed on master AND the int-len
   fixed-rebuild (fixed5 or successor) corpus-probe verdict
   recorded on a master tree (a sibling build rc0 alone does
   not satisfy it).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the owed fixed5 corpus verdict). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n538 census vs HEAD `a734a23d6`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n538-gir-selfhost-worklist`, at master `a734a23d6`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n533 census at `00460ce78` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n536 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n537). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n538): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `a734a23d6` (= master at round start
and at the pre-decision re-check; code identical at the census
commit `9c8eebe9e`), each under `tools/memslot.py --gb 8
--minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533 rounds named (strings/17, 19,
  20, 18, 10, 32; funcs/26, 28, 32, 41, 42; params/21, 30, 33;
  containers/34; flow/14): `16 programs: OK 16`, exit 0, peak 2.3 GB
  (label `a20n538-pydiff16`). So none of the top-of-file bullets
  reproduce reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n538-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n538-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:3872`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `a734a23d6` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `9c8eebe9e` on `a734a23d6`, so
`HEAD...master` = 1/0):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on lane a20n493's branch. Lane
  a20n493's tip beyond `f33b2f55b`: `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` is
  empty — the tip IS `f33b2f55b` exactly (locus5, landed via the
  interim land), 0 unique commits vs master
  (`master..<branch>` empty; `master...<branch>` = 204/0). The
  wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), but the fixed5 REBUILD corpus-probe verdict is still
  OWED by the a20n493 owner lane: read-only git reads only this
  round (sibling tree and processes never touched, not waited on
  or killed) show NO verdict/recount commit on the n493 branch
  beyond `f33b2f55b` (`f33b2f55b..<branch>` empty, and a
  `--grep=fixed5` log of that branch is empty), and the only
  `fixed5` mentions on master are the `2f5f7fa28` interim land
  ("fixed5 building") and sibling-lane Status commits recording
  the verdict as owed — no corpus verdict commit. A sibling build
  rc0 is not a master-tree corpus verdict — the same position
  a20n533/a20n536/a20n537 recorded. Not cleared; and the standing
  emit_loops wall keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum. No production code
touched; no stdlib/`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n533
sequence above):

1. An emit_loops x13 fix landed on master AND the int-len
   fixed-rebuild (fixed5 or successor) corpus-probe verdict
   recorded on a master tree (a sibling build rc0 alone does
   not satisfy it).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the owed fixed5 corpus verdict). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.
## Status 2026-12-15 (a20n550 census vs HEAD `8530db6c9`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n550-gir-selfhost-worklist`, at master `8530db6c9`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n538 census at `a734a23d6` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n546): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n547 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n537; lane a20n549's tip is `36012b3c9`, an ancestor with 0 unique commits, so nothing newer is landed). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).
### Addendum 2026-12-15 (a20n550): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `8530db6c9` (= master at round start
and at the pre-decision re-check; code identical at the census
commit `fd945ba8d`), each under `tools/memslot.py --gb 8
--minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538 rounds named
  (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32, 41, 42;
  params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.4 GB (label
  `a20n550-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n550-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n550-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021` — line
  moved since a20n538's `:3872`, default `None` at
  `elab_intu.py:5114`, zero hits in `gimple_codegen.py`). C — no
  `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `8530db6c9` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `fd945ba8d` on `8530db6c9`, so
`HEAD...master` = 1/0). Read-only git only this round: the
sibling a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on successor lane a20n542's
  branch `work/a20n542-gir-selfhost-compiled-output-d` (count 0).
  That lane owns the compiled-output doc and its tip beyond
  `ca1272479` is EMPTY — the tip IS `ca1272479` exactly
  (`ca1272479..<branch>` empty, `master..<branch>` empty, 0 unique
  commits vs master; `ca1272479` is an ancestor of master and is
  the doc-only land of `b691a7ea9`, 150 insertions in the
  compiled-output doc only). The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is now RECORDED on master — `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` — but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope,
  and the strings/17/19/20 identicals hold only at that
  `6181c3fbf` base where the emit_loops wall is absent. That is
  not a cleared verdict for current master, and the standing
  emit_loops wall keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum. No production code
touched; no stdlib/`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n538
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the uncleared fixed5 remainders in a20n542 scope).
This doc is NOT deleted: the SPLIT line still names part2, part4
and part7 (leaf part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n555 census vs HEAD `196a4e6cc`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n555-gir-selfhost-worklist`, at `196a4e6cc`
(`git rev-list --left-right --count HEAD...master` = 0/2; master
`5489afccc` is two doc-only commits ahead — the a20n553 part4
Status land, touching only that part doc). No production code
touched. Census method, fresh this round: `find bugs -name
'GIR_selfhost_worklist*.md'` plus `git merge-base --is-ancestor
<closing> HEAD` for every closing commit below (all verified
ancestors of HEAD unless stated). `find bugs` shows exactly seven
such docs, all under `bugs/focus/`: this umbrella, part2,
part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n550 census at `8530db6c9` (and the a20n538
census at `a734a23d6` in this file) and finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n546): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n553 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n554). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n555): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `196a4e6cc` (= HEAD at round start;
code identical at the census commit `470f3de4f`; master
`5489afccc` is two doc-only a20n553 part4 commits ahead), each
under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n550 rounds
  named (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32, 41, 42;
  params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.4 GB (label
  `a20n555-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n555-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n555-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `5489afccc` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `470f3de4f` on `196a4e6cc`, so
`HEAD...master` = 1/2). Read-only git only this round: the
sibling a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on successor lane a20n542's
  branch `work/a20n542-gir-selfhost-compiled-output-d` (count 0).
  That lane owns the compiled-output doc and its tip beyond
  `ca1272479` is EMPTY — the tip IS `ca1272479` exactly
  (`ca1272479..<branch>` empty, `master..<branch>` empty, 0 unique
  commits vs master; `master...<branch>` = 25/0; `ca1272479` is an
  ancestor of master and is the doc-only land of `b691a7ea9`, 150
  insertions in the compiled-output doc only). The wall STANDS
  unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is now RECORDED on master — `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` — but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope,
  and the strings/17/19/20 identicals hold only at that
  `6181c3fbf` base where the emit_loops wall is absent. No
  successor verdict commits exist: `ca1272479..<n542 branch>` is
  empty and the compiled-output doc has 0 commits in
  `ca1272479..master`. That is not a cleared verdict for current
  master, and the standing emit_loops wall keeps this step open
  regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum. No production code
touched; no stdlib/`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n550
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the uncleared fixed5 remainders in a20n542 scope).
This doc is NOT deleted: the SPLIT line still names part2, part4
and part7 (leaf part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n560 census vs HEAD `75ee6de95`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n560-gir-selfhost-worklist`, at master `75ee6de95`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n555 census at `196a4e6cc` (landed
`f05cb699a`) and finds it unchanged; the intervening master commits
are doc-only lands for sibling GIR docs (a20n556 part2, a20n557
stage2, a20n558 part4), none touching this umbrella's children set.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n546): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n558 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n554; leaf doc untouched in `196a4e6cc..master`). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n560): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `75ee6de95` (= master at round start;
code identical at the census commit `9bce5a9c1`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n550/a20n555
  rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32,
  41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.4 GB (label
  `a20n560-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n560-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n560-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `75ee6de95` and
re-checked immediately before the build decision on master
`db65e1b92` (master advanced two doc-only a20n559 part7-leaf
commits mid-round, touching only that leaf doc; HEAD here is the
census commit `9bce5a9c1` on `75ee6de95`, so
`HEAD...master` = 1/2). Read-only git only this round: the
sibling a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on successor lane a20n542's
  branch `work/a20n542-gir-selfhost-compiled-output-d` (count 0).
  That lane owns the compiled-output doc and its tip beyond
  `ca1272479` is EMPTY — the tip IS `ca1272479` exactly
  (`ca1272479..<branch>` empty, `master..<branch>` empty, 0 unique
  commits vs master; `master...<branch>` = 37/0 at the re-check;
  `ca1272479` is an ancestor of master and is the doc-only land
  of `b691a7ea9`, 150 insertions in the compiled-output doc
  only). The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is now RECORDED on master — `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` — but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope,
  and the strings/17/19/20 identicals hold only at that
  `6181c3fbf` base where the emit_loops wall is absent. No
  successor verdict commits exist: `ca1272479..<n542 branch>` is
  empty and the compiled-output doc has 0 commits in
  `ca1272479..master`. That is not a cleared verdict for current
  master, and the standing emit_loops wall keeps this step open
  regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n555
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the uncleared fixed5 remainders in a20n542 scope).
This doc is NOT deleted: the SPLIT line still names part2, part4
and part7 (leaf part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n565 census vs HEAD `e576c6512`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n565-gir-selfhost-worklist`, at `e576c6512`
(`git rev-list --left-right --count HEAD...master` = 0/2; master
`5bf342617` is two gate-ledger commits ahead, touching only
`bugs/gate-*.md` docs and `tools/suite.py`, none touching this
umbrella's children set). No production code touched. Census
method, fresh this round: `find bugs -name
'GIR_selfhost_worklist*.md'` plus `git merge-base --is-ancestor
<closing> HEAD` for every closing commit below (all verified
ancestors of HEAD unless stated). `find bugs` shows exactly seven
such docs, all under `bugs/focus/`: this umbrella, part2,
part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n560 census at `75ee6de95` and finds it
unchanged; the intervening commits on this base are doc-only
lands for sibling GIR docs (a20n561 part2, a20n563 part4, a20n564
part7-leaf) plus the a20n542 priority-1 land `62508ae61` (code
`d61a6751a`, doc deletions `0eb929bdb`, both ancestors), none
touching this umbrella's children set.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n561) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n546): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n563 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n564). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n565): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `e576c6512` (= HEAD at round start;
code identical at the census commit `fcd4618bb`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n550/a20n555/
  a20n560 rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26,
  28, 32, 41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.3 GB (label
  `a20n565-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n565-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n565-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `5bf342617` and
re-checked immediately before the build decision on master
`e8acd5029` (master advanced five commits mid-round — two
gate-ledger commits and the a20n566 part2 land, touching only
that part doc, the gate docs and `tools/suite.py`; HEAD here is
the census commit `fcd4618bb` on `e576c6512`, so
`HEAD...master` = 1/5). Read-only git only this round: the
sibling a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on successor lane a20n542's
  branch `work/a20n542-gir-selfhost-compiled-output-d` (count 0),
  and beyond the priority-1 commits `d61a6751a`/`0eb929bdb`
  (count 0 to master and to that branch). That lane owns the
  compiled-output doc and its tip beyond `ca1272479` is exactly
  the two landed priority-1 commits — `d61a6751a` (code-only in
  `emit_calls.py`/`emit_infra.py`/`emit_stmts.py`, no
  `emit_loops.py`) and `0eb929bdb` (doc deletions only) — the tip
  IS `0eb929bdb` exactly (`ca1272479..<branch>` is those two,
  `master..<branch>` empty, 0 unique commits vs master;
  `master...<branch>` = 58/0 at the re-check; both are ancestors
  of master and of this HEAD). The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is now RECORDED on master — `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` — but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope,
  and the strings/17/19/20 identicals hold only at that
  `6181c3fbf` base where the emit_loops wall is absent. No
  successor verdict commits exist: `ca1272479..<n542 branch>` is
  exactly `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit
  in that range) and the compiled-output doc has 0 commits in
  `ca1272479..master`, in `ca1272479..0eb929bdb`, and in
  `ca1272479..<n542 branch>`. That is not a cleared verdict for
  current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n560
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the uncleared fixed5 remainders in a20n542 scope).
This doc is NOT deleted: the SPLIT line still names part2, part4
and part7 (leaf part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n570 census vs HEAD `740965069`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n570-gir-selfhost-worklist`, at master `740965069`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n565 census at `e576c6512` and finds it
unchanged; the intervening lands on this base are sibling-lane
doc-only Status rounds (a20n566 part2, a20n567 stage2, a20n568
part4, a20n569 part7-leaf) plus gate-ledger commits, none touching
this umbrella's children set.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n566) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n546 via a20n565): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506 via a20n565): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n568 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n569). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n570): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `740965069` (= master at round start;
code identical at the census commit `abb52b0fb`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n550/a20n555/
  a20n560/a20n565 rounds named (strings/17, 19, 20, 18, 10, 32;
  funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.3 GB (label
  `a20n570-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n570-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n570-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `740965069` and
re-checked immediately before the build decision on master
`06b87da26` (master advanced two commits mid-round — the a20n569
part7-leaf Status `93e0b883a` and its land `06b87da26`, touching
only that part doc; HEAD here is the census commit `abb52b0fb` on
`740965069`, so `HEAD...master` = 1/2). Read-only git only this
round: the sibling a20n542 tree and its processes were never
touched, waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on successor lane a20n542's
  branch `work/a20n542-gir-selfhost-compiled-output-d` (count 0),
  and beyond the priority-1 commits `d61a6751a`/`0eb929bdb`
  (count 0 to master and to that branch). That lane owns the
  compiled-output doc and its tip beyond `ca1272479` is exactly
  the two landed priority-1 commits — `d61a6751a` (code-only in
  `emit_calls.py`/`emit_infra.py`/`emit_stmts.py`, no
  `emit_loops.py`) and `0eb929bdb` (doc deletions only) — the tip
  IS `0eb929bdb` exactly (`ca1272479..<branch>` is those two,
  `master..<branch>` empty, 0 unique commits vs master;
  `master...<branch>` = 67/0 at the re-check; both are ancestors
  of master and of this HEAD). The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is now RECORDED on master — `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` — but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope,
  and the strings/17/19/20 identicals hold only at that
  `6181c3fbf` base where the emit_loops wall is absent. No
  successor verdict commits exist: `ca1272479..<n542 branch>` is
  exactly `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit
  in that range) and the compiled-output doc has 0 commits in
  `ca1272479..master`, in `ca1272479..0eb929bdb`, and in
  `ca1272479..<n542 branch>`. That is not a cleared verdict for
  current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n565
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the uncleared fixed5 remainders in a20n542 scope).
This doc is NOT deleted: the SPLIT line still names part2, part4
and part7 (leaf part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n575 census vs HEAD `22ff2f9b9`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n575-gir-selfhost-worklist`, at `22ff2f9b9`
(master `f17526a48` at census start, 2 ahead — the a20n574
part7-part1-part1 Status `7a513f54c` and its land, touching only
that part doc; `git rev-list --left-right --count HEAD...master`
= 0/2). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n570 census at `740965069` and
finds it unchanged apart from sibling-lane doc-only Status
rounds landed in between (a20n571 part2, a20n572 stage2, a20n573
part4 — all ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n571) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n546 via a20n570): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506 via a20n570): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n573 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n569 at HEAD; a20n574 on master). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n575): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `22ff2f9b9` (= HEAD at census; code
identical at the census commit `62eeb19dc`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n550/a20n555/
  a20n560/a20n565/a20n570 rounds named (strings/17, 19, 20, 18, 10,
  32; funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.4 GB (label
  `a20n575-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n575-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n575-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `f17526a48` and
re-checked immediately before the build decision on master
`fa4200a9a` (master advanced 12 commits mid-round — integ merges
plus the a20n576 part2 Status land, touching no
`emit_loops.py`/compiled-output doc; HEAD here is the census
commit `62eeb19dc` on `22ff2f9b9`, so `HEAD...master` = 1/12).
Read-only git only this round: the sibling a20n542 tree and its
processes were never touched, waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on successor lane a20n542's
  branch `work/a20n542-gir-selfhost-compiled-output-d` (count 0),
  and beyond the priority-1 commits `d61a6751a`/`0eb929bdb`
  (count 0 to master and to that branch). That lane owns the
  compiled-output doc and its tip beyond `ca1272479` is exactly
  the two landed priority-1 commits — `d61a6751a` (code-only in
  `emit_calls.py`/`emit_infra.py`/`emit_stmts.py`, no
  `emit_loops.py`) and `0eb929bdb` (doc deletions only) — the tip
  IS `0eb929bdb` exactly (`ca1272479..<branch>` is those two,
  `master..<branch>` empty, 0 unique commits vs master;
  `master...<branch>` = 89/0 at the re-check; both are ancestors
  of master and of this HEAD). The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is now RECORDED on master — `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` — but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope,
  and the strings/17/19/20 identicals hold only at that
  `6181c3fbf` base where the emit_loops wall is absent. No
  successor verdict commits exist: `ca1272479..<n542 branch>` is
  exactly `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit
  in that range) and the compiled-output doc has 0 commits in
  `ca1272479..master`, in `ca1272479..0eb929bdb`, and in
  `ca1272479..<n542 branch>`. That is not a cleared verdict for
  current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n570
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the uncleared fixed5 remainders in a20n542 scope).
This doc is NOT deleted: the SPLIT line still names part2, part4
and part7 (leaf part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n583 census vs HEAD `998f2f49d`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n583-gir-selfhost-worklist`, at `998f2f49d`
(master `998f2f49d` at census start, 0/0 — the a20n581 land).
No production code touched. Census method, fresh this round:
`find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n575 census at `22ff2f9b9` and
finds it unchanged apart from sibling-lane doc-only Status
rounds landed in between (a20n578 part4, a20n580 this umbrella,
a20n581 stage2-attrib, a20n579 part7-part1-part1 — all ancestors
of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed via a20n570/a20n575): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed via a20n505/506/a20n570/a20n575): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n578 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n579 on master). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n583): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `998f2f49d` (= HEAD at census; code
identical at the census commit `dff65598c`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n550/a20n555/
  a20n560/a20n565/a20n570/a20n575 rounds named (strings/17, 19, 20, 18, 10,
  32; funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.3 GB (label
  `a20n583-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n583-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n583-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `998f2f49d` and
re-checked immediately before the build decision on the same
master `998f2f49d` (master did not advance mid-round; HEAD here
is the census commit `dff65598c` on `998f2f49d`, so
`HEAD...master` = 1/0). Read-only git only this round: the
sibling a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  --no-merges b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0 over 284 commits), as is the same range on
  successor lane a20n542's branch
  `work/a20n542-gir-selfhost-compiled-output-d` (count 0), and
  beyond the priority-1 commits `d61a6751a`/`0eb929bdb`
  (non-merge count 0 to master and to that branch). That lane
  owns the compiled-output doc and its tip beyond `ca1272479`
  is exactly the two landed priority-1 commits — `d61a6751a`
  (code-only in `emit_calls.py`/`emit_infra.py`/`emit_stmts.py`,
  no `emit_loops.py`) and `0eb929bdb` (doc deletions only) —
  the tip IS `0eb929bdb` exactly (`ca1272479..<branch>` is
  those two, `master..<branch>` empty, 0 unique commits vs
  master; `master...<branch>` = 108/0 at the re-check; both are
  ancestors of master and of this HEAD). No NEW `-> int`
  emit_loops commit exists on any ref (`git log --all -S '-> int'
  -- mojo/backend_gimple/emit_loops.py` empty): the annotation
  fix noted uncommitted/build2-testing in the sibling tree at
  last measure has NOT landed as a commit. The wall STANDS
  unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is RECORDED on master — `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` — but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope,
  and the strings/17/19/20 identicals hold only at that
  `6181c3fbf` base where the emit_loops wall is absent. No
  successor verdict commits exist: `ca1272479..<n542 branch>`
  is exactly `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict
  commit in that range; the only since-`ca1272479` message hits
  on master are sibling Status rounds repeating this RED) and
  the compiled-output doc
  the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master`, in
  `ca1272479..0eb929bdb`, and in `ca1272479..<n542 branch>`.
  That is not a cleared verdict for current master, and the
  standing emit_loops wall keeps this step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n575
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`: `python3 tools/memslot.py --gb 30 --minutes 240
   -- python3 tools/selfhost_probe.py build <abs-out>`; the
   binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census + reference half + wall
ancestry landed; binary clause blocked by the standing emit_loops
x13 wall and the uncleared fixed5 remainders in a20n542 scope).
This doc is NOT deleted: the SPLIT line still names part2, part4
and part7 (leaf part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n587 census vs HEAD `a005168fd`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n587-gir-selfhost-worklist`, at master `a005168fd`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master at census time). No production code touched. Census method,
fresh this round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n583 census at `998f2f49d` and finds it
unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n582 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n581/584/585). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Walls ancestry-checked at census time on master `a005168fd`
(read-only git only; the successor a20n542 tree and its processes
were never touched, waited on, or killed):

- emit_loops x13 wall (a20n499 at `b44d5772e`): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` EMPTY
  (0), as is the same range on successor lane a20n542's branch
  `work/a20n542-gir-selfhost-compiled-output-d` (0). That branch's
  tip IS `0eb929bdb` exactly (0 beyond it, 0 unique vs master);
  `d61a6751a` touches only `emit_calls.py`/`emit_infra.py`/
  `emit_stmts.py` and `0eb929bdb` deletes two unrelated docs -
  neither touches `emit_loops.py`. No NEW `-> int` emit_loops
  commit on any ref (`git log --all -S '-> int'` for that file
  empty): the annotation fix noted uncommitted/build2-testing at
  last measure has NOT landed. Wall STANDS.
- int-len fixed5 verdict: recorded RED at pre-wall base
  `6181c3fbf` (`b691a7ea9`, land `ca1272479`: corpus 10/18,
  recount 86/314 in `b691a7ea9`, 86/296 in the land); BinOp-
  left-drop and tsolve-q4 remain in successor a20n542 scope, no
  successor verdict commits (`ca1272479..<n542>` is exactly
  `d61a6751a`+`0eb929bdb`). Compiled-output doc: 0 commits in
  `ca1272479..master`.
- `_mojo_dup` CLEARED `f08fd5e7d` (ancestor, yes);
  `_fwg_children` LANDED `1bc63a1c6` (ancestor, yes).

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme A-D is met. It is not empty: part2
(incl. part2-part2/part2-part4/part2-part4-part3), part4 and the
part7-part1-part1 leaf are all present, and programmes A-D remain.
Reference-half verification, the pre-decision wall re-check and the
build decision follow in the addendum to this entry; no child doc
was edited by this lane (stay-in-stem). Ratchet rc=0 pre-commit
(539 `bugs/`-prefixed across 130 files, 90 bare across 46 files).

### Addendum 2026-12-15 (a20n587): reference half fresh 16/16 + params/41 split; walls stand on master - no gb30 burned, doc stays

Reference half fresh at base `a005168fd` (= master at round start;
code identical at the census commit `dab668295`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n575/a20n583
  rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32,
  41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.2 GB (label
  `a20n587-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n587-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n587-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A - `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B - `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C - no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D - strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `a005168fd` and
re-checked immediately before the build decision on master
`6a4d51a04` (master advanced mid-round; HEAD here is the census
commit `dab668295` on `a005168fd`). Read-only git only this round:
the successor a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0), as is the same range on successor lane a20n542's
  branch `work/a20n542-gir-selfhost-compiled-output-d` (count 0).
  That lane owns the compiled-output doc; its tip IS `0eb929bdb`
  exactly (0 beyond `0eb929bdb`, 0 unique vs master), landed via
  `d61a6751a` (code-only in `emit_calls.py`/`emit_infra.py`/
  `emit_stmts.py`) + `0eb929bdb` (doc deletions only) - neither
  touches `emit_loops.py`. No NEW `-> int` emit_loops annotation
  commit exists on any ref (`git log --all -S '-> int'` for that
  file empty): the fix noted uncommitted/build2-testing in the
  sibling tree at last measure has NOT landed as a commit. The
  wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is RECORDED on master - `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` - but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope, and
  the strings/17/19/20 identicals hold only at that `6181c3fbf`
  base where the emit_loops wall is absent. No successor verdict
  commits exist: `ca1272479..<n542 branch>` is exactly
  `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit in that
  range; the only since-`ca1272479` message hits on master are
  sibling Status rounds repeating this RED) and the
  compiled-output doc
  the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master`, in `ca1272479..0eb929bdb`, and
  in `ca1272479..<n542 branch>`. That is not a cleared verdict
  for current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n583
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `dab668295` + reference
half fresh + wall ancestry landed; binary clause blocked by the
standing emit_loops x13 wall and the uncleared fixed5 remainders
in a20n542 scope). This doc is NOT deleted: the SPLIT line still
names part2, part4 and part7 (leaf part7-part1-part1 live), and
programmes A-D remain.

## Status 2026-12-15 (a20n592 census vs HEAD `84805f80a`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n592-gir-selfhost-worklist`, at `84805f80a`
(master `07b732839` at census start, 2 ahead - the a20n590 part4
Status `57e1ac8c6` and its land, touching only that part doc;
`git rev-list --left-right --count HEAD...master` = 0/2). No
production code touched. Census method, fresh this round:
`find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n587 census at `a005168fd` and finds it
unchanged apart from sibling-lane doc-only Status rounds landed
in between (a20n590 part4 on master, a20n591 part7-part1-part1 at
HEAD - both ancestors of HEAD/master as applicable).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n590 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n591 at HEAD). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Walls ancestry-checked at census time on master `07b732839`
(read-only git only; the successor a20n542 tree and its processes
were never touched, waited on, or killed):

- emit_loops x13 wall (a20n499 at `b44d5772e`): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` EMPTY
  (0 over 311 commits), as is the same range on successor lane
  a20n542's branch `work/a20n542-gir-selfhost-compiled-output-d`
  (0). That branch's tip IS `0eb929bdb` exactly (0 beyond it,
  0 unique vs master); `d61a6751a` touches only
  `emit_calls.py`/`emit_infra.py`/`emit_stmts.py` and `0eb929bdb`
  deletes two unrelated docs - neither touches `emit_loops.py`.
  No NEW `-> int` emit_loops commit on any ref
  (`git log --all -S '-> int'` for that file empty): the
  annotation fix noted uncommitted/build2-testing at last measure
  has NOT landed as a commit. Non-master emit_loops hits on other
  branches, if any, do not clear the master wall. Wall STANDS.
- int-len fixed5 verdict: recorded RED at pre-wall base
  `6181c3fbf` (`b691a7ea9`, land `ca1272479`: corpus 10/18,
  recount 86/314 in `b691a7ea9`, 86/296 in the land); BinOp-
  left-drop and tsolve-q4 remain in successor a20n542 scope, no
  successor verdict commits (`ca1272479..<n542>` is exactly
  `d61a6751a`+`0eb929bdb`). Compiled-output doc: 0 commits in
  `ca1272479..master`.
- `_mojo_dup` CLEARED `f08fd5e7d` (ancestor of HEAD/master, yes);
  `_fwg_children` LANDED `1bc63a1c6` (ancestor, yes).

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme A-D is met. It is not empty: part2
(incl. part2-part2/part2-part4/part2-part4-part3), part4 and the
part7-part1-part1 leaf are all present, and programmes A-D remain.
Reference-half verification, the pre-decision wall re-check and the
build decision follow in the addendum to this entry; no child doc
was edited by this lane (stay-in-stem).

### Addendum 2026-12-15 (a20n592): reference half fresh 16/16 + params/41 split; walls stand on master - no gb30 burned, doc stays

Reference half fresh at base `84805f80a` (= HEAD at census; code
identical at the census commit `142d96568`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n575/a20n583/
  a20n587 rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26,
  28, 32, 41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.3 GB (label
  `a20n592-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n592-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n592-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A - `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B - `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C - no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D - strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `07b732839` and
re-checked immediately before the build decision on master
`30bbdeaae` (master advanced five doc-only commits mid-round -
the a20n590 part4 land pair and the a20n593 part2 census/Status
plus its land, touching only the part2/part4 docs; HEAD here is
the census commit `142d96568` on `84805f80a`, so
`HEAD...master` = 1/5). Read-only git only this round: the
successor a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0 over 314 commits at the re-check), as is the same range
  on successor lane a20n542's branch
  `work/a20n542-gir-selfhost-compiled-output-d` (count 0). That
  lane owns the compiled-output doc; its tip IS `0eb929bdb`
  exactly (0 beyond `0eb929bdb`, 0 unique vs master), landed via
  `d61a6751a` (code-only in `emit_calls.py`/`emit_infra.py`/
  `emit_stmts.py`) + `0eb929bdb` (doc deletions only) - neither
  touches `emit_loops.py`. No NEW `-> int` emit_loops annotation
  commit exists on any ref (`git log --all -S '-> int'` for that
  file empty): the fix noted uncommitted/build2-testing in the
  sibling tree at last measure has NOT landed as a commit.
  Non-master emit_loops hits on other branches do not clear the
  master wall. The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is RECORDED on master - `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` - but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope, and
  the strings/17/19/20 identicals hold only at that `6181c3fbf`
  base where the emit_loops wall is absent. No successor verdict
  commits exist: `ca1272479..<n542 branch>` is exactly
  `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit in that
  range; the only since-`ca1272479` message hits on master are
  sibling Status rounds repeating this RED) and the
  compiled-output doc
  the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master`, in `ca1272479..0eb929bdb`, and
  in `ca1272479..<n542 branch>`. That is not a cleared verdict
  for current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n587
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `142d96568` + reference
half fresh + wall ancestry landed; binary clause blocked by the
standing emit_loops x13 wall and the uncleared fixed5 remainders
in a20n542 scope). This doc is NOT deleted: the SPLIT line still
names part2, part4 and part7 (leaf part7-part1-part1 live), and
programmes A-D remain.

## Status 2026-12-15 (a20n600 census vs HEAD `77529b6e9`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n600-gir-selfhost-worklist`, at master `77529b6e9`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n592 census at `84805f80a` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n595 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n596). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n600): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `77529b6e9` (= master at round start;
code identical at the census commit `72ff64e30`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592
  rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32,
  41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.1 GB (label
  `a20n600-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n600-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n600-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `77529b6e9` and
re-checked immediately before the build decision on master
`2a394702b` (master advanced two doc-only commits mid-round — the
a20n599 part4 Status pair, touching only the part4 doc; HEAD here
is the census commit `72ff64e30` on `77529b6e9`, so
`HEAD...master` = 1/2). Read-only git only this round: the
successor a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0 over 331 commits at the re-check), as is the same range
  on successor lane a20n542's branch
  `work/a20n542-gir-selfhost-compiled-output-d` (count 0). That
  lane owns the compiled-output doc; its tip IS `0eb929bdb`
  exactly (0 beyond `0eb929bdb`, 0 unique vs master), landed via
  `d61a6751a` (code-only in `emit_calls.py`/`emit_infra.py`/
  `emit_stmts.py`) + `0eb929bdb` (doc deletions only) - neither
  touches `emit_loops.py`. No NEW `-> int` emit_loops annotation
  commit exists on any ref (`git log --all -S '-> int'` for that
  file empty): the fix noted uncommitted/build2-testing in the
  sibling tree at last measure has NOT landed as a commit.
  Non-master emit_loops hits on other branches do not clear the
  master wall. The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is RECORDED on master - `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` - but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope, and
  the strings/17/19/20 identicals hold only at that `6181c3fbf`
  base where the emit_loops wall is absent. No successor verdict
  commits exist: `ca1272479..<n542 branch>` is exactly
  `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit in that
  range; the only since-`ca1272479` message hits on master are
  sibling Status rounds repeating this RED) and the
  compiled-output doc
  the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master`, in `ca1272479..0eb929bdb`, and
  in `ca1272479..<n542 branch>`. That is not a cleared verdict
  for current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n592
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `72ff64e30` + reference
half fresh + wall ancestry landed; binary clause blocked by the
standing emit_loops x13 wall and the uncleared fixed5 remainders
in a20n542 scope). This doc is NOT deleted: the SPLIT line still
names part2, part4 and part7 (leaf part7-part1-part1 live), and
programmes A-D remain.

## Status 2026-12-15 (a20n607 census vs HEAD `a53299d36`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n607-gir-selfhost-worklist`, at master `a53299d36`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n600 census at `77529b6e9` and
finds it unchanged.

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal-half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain (`ls` no match) | stays: its own binary verdict at this base still owed (a20n599 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n606 at HEAD). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n607): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `a53299d36` (= master at round start;
code identical at the census commit `34c195157`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600 rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26,
  28, 32, 41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.3 GB (label
  `a20n607-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n607-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n607-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `a53299d36` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `34c195157` on `a53299d36`, so
`HEAD...master` = 1/0). Read-only git only this round: the
successor a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0 over 343 commits at both checks), as is the same range
  on successor lane a20n542's branch
  `work/a20n542-gir-selfhost-compiled-output-d` (count 0 over 176).
  That lane owns the compiled-output doc; its tip IS `0eb929bdb`
  exactly (0 beyond `0eb929bdb`, 0 unique vs master), landed via
  `d61a6751a` (code-only in `emit_calls.py`/`emit_infra.py`/
  `emit_stmts.py`) + `0eb929bdb` (doc deletions only) - neither
  touches `emit_loops.py`. No NEW `-> int` emit_loops annotation
  commit exists on any ref (`git log --all -S '-> int'` for that
  file empty): the fix noted uncommitted/build2-testing in the
  sibling tree at last measure has NOT landed as a commit.
  Non-master emit_loops hits on other branches do not clear the
  master wall. The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is RECORDED on master - `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` - but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope, and
  the strings/17/19/20 identicals hold only at that `6181c3fbf`
  base where the emit_loops wall is absent. No successor verdict
  commits exist: `ca1272479..<n542 branch>` is exactly
  `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit in that
  range; the only since-`ca1272479` message hits on master are
  sibling Status rounds repeating this RED) and the
  compiled-output doc
  the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master`, in `ca1272479..0eb929bdb`, and
  in `ca1272479..<n542 branch>`. That is not a cleared verdict
  for current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n600
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `34c195157` + reference
half fresh + wall ancestry landed; binary clause blocked by the
standing emit_loops x13 wall and the uncleared fixed5 remainders
in a20n542 scope). This doc is NOT deleted: the SPLIT line still
names part2, part4 and part7 (leaf part7-part1-part1 live), and
programmes A-D remain.

## Status 2026-12-15 (a20n612 census vs HEAD `17fbebc61`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n612-gir-selfhost-worklist`, at master `17fbebc61`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n607 census at `a53299d36` and
finds it unchanged apart from the a20n608 part2 and a20n610 part4
doc-only Status rounds landed in between (both ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n608) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n610 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n606 at ancestor `a53299d36`; leaf doc has 0 commits in `a53299d36..master`). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n612): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `17fbebc61` (= master at round start;
code identical at the census commit `1ca598494`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607 rounds named (strings/17, 19, 20, 18, 10, 32;
  funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.4 GB (label
  `a20n612-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n612-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n612-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `17fbebc61` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `1ca598494` on `17fbebc61`, so
`HEAD...master` = 1/0). Read-only git only this round: the
successor a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0 over 355 commits at both checks), as is the same range
  on successor lane a20n542's branch
  `work/a20n542-gir-selfhost-compiled-output-d` (count 0 over 176).
  That lane owns the compiled-output doc; its tip IS `0eb929bdb`
  exactly (0 beyond `0eb929bdb`, 0 unique vs master;
  `master...<branch>` = 179/0 at the re-check), landed via
  `d61a6751a` (code-only in `emit_calls.py`/`emit_infra.py`/
  `emit_stmts.py`) + `0eb929bdb` (doc deletions only) - neither
  touches `emit_loops.py`, and `git diff 0eb929bdb master --`
  that file is empty. No NEW `-> int` emit_loops annotation
  commit exists on any ref (`git log --all -S '-> int'` for that
  file empty): the fix noted uncommitted/build2-testing in the
  sibling tree at last measure has NOT landed as a commit.
  Non-master emit_loops hits on other branches do not clear the
  master wall. The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is RECORDED on master - `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` - but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope, and
  the strings/17/19/20 identicals hold only at that `6181c3fbf`
  base where the emit_loops wall is absent. No successor verdict
  commits exist: `ca1272479..<n542 branch>` is exactly
  `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit in that
  range; the only since-`ca1272479` message hits on master are
  sibling Status rounds repeating this RED) and the
  compiled-output doc
  the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master`, in `ca1272479..0eb929bdb`, and
  in `ca1272479..<n542 branch>`. That is not a cleared verdict
  for current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n607
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `1ca598494` + reference
half fresh + wall ancestry landed; binary clause blocked by the
standing emit_loops x13 wall and the uncleared fixed5 remainders
in a20n542 scope). This doc is NOT deleted: the SPLIT line still
names part2, part4 and part7 (leaf part7-part1-part1 live), and
programmes A-D remain.

## Status 2026-12-15 (a20n616 census vs HEAD `829953c7a`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n616-gir-selfhost-worklist`, at master `829953c7a`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n612 census at `17fbebc61` and
finds it unchanged apart from the a20n611/a20n613/a20n615 sibling
Status rounds landed in between (all ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n613) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n615 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n611). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n616): reference half fresh 16/16 + params/41 split; walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `829953c7a` (= master at round start;
code identical at the census commit `e7db4e36f`), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612 rounds named (strings/17, 19, 20, 18, 10,
  32; funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.4 GB (label
  `a20n616-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n616-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n616-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8877`
  (called `:8822`/`:8867`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked at round start on master `829953c7a` and
re-checked immediately before the build decision on the same
master (master did not advance during this round; HEAD here is
the census commit `e7db4e36f` on `829953c7a`, so
`HEAD...master` = 1/0). Read-only git only this round: the
successor a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (count 0 over 365 commits at both checks), as is the same range
  on successor lane a20n542's branch
  `work/a20n542-gir-selfhost-compiled-output-d` (count 0 over 176).
  That lane owns the compiled-output doc; its tip IS `0eb929bdb`
  exactly (0 beyond `0eb929bdb`, 0 unique vs master;
  `master...<branch>` = 189/0 at the re-check), landed via
  `d61a6751a` (code-only in `emit_calls.py`/`emit_infra.py`/
  `emit_stmts.py`) + `0eb929bdb` (doc deletions only) - neither
  touches `emit_loops.py`, and `git diff 0eb929bdb master --`
  that file is empty. No NEW `-> int` emit_loops annotation
  commit exists on any ref (`git log --all -S '-> int'` for that
  file empty): the fix noted uncommitted/build2-testing in the
  sibling tree at last measure has NOT landed as a commit.
  Non-master emit_loops hits on other branches do not clear the
  master wall. The wall STANDS unaddressed.
- int-len fixed5 corpus verdict: loci 1-5 are all ancestors of
  master (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`; also `126e6bd29` `_is_instance` and `ac0b60267`
  ctor), and the verdict is RECORDED on master - `b691a7ea9`
  (a20n493 final Status, ancestor of master and of the a20n542
  tip) plus its land `ca1272479` - but it is RED and recorded at
  the pre-wall base `6181c3fbf` only: fixed5 corpus 10/18
  identical, recount 86/314 in `b691a7ea9`'s message (its land
  `ca1272479` says "corpus 86/296 recount"); BinOp-left-drop,
  tsolve-q4 segv and subscriptable/unpack remainders remain,
  dispositioned to successor a20n542's compiled-output scope, and
  the strings/17/19/20 identicals hold only at that `6181c3fbf`
  base where the emit_loops wall is absent. No successor verdict
  commits exist: `ca1272479..<n542 branch>` is exactly
  `d61a6751a`+`0eb929bdb` (no fixed5/corpus/verdict commit in that
  range; the only since-`ca1272479` message hits on master are
  sibling Status rounds repeating this RED) and the
  compiled-output doc
  the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master`, in `ca1272479..0eb929bdb`, and
  in `ca1272479..<n542 branch>`. That is not a cleared verdict
  for current master, and the standing emit_loops wall keeps this
  step open regardless.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the walls stand by
ancestry measured immediately before the build decision. No
`--no-cache` used anywhere this round and no cas.py bug is proven
or claimed. No shape is claimed `identical` on a binary from this
base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n612
sequence above):

1. An emit_loops x13 fix landed on master AND the fixed5
   remainders (BinOp-left-drop, tsolve-q4, subscriptable/unpack)
   cleared in successor a20n542's compiled-output scope with a
   corpus-probe verdict recorded on a master tree (the recorded
   RED 10/18 verdict at the pre-wall `6181c3fbf` base does not
   satisfy this; a sibling build rc0 alone does not either).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `e7db4e36f` + reference
half fresh + wall ancestry landed; binary clause blocked by the
standing emit_loops x13 wall and the uncleared fixed5 remainders
in a20n542 scope). This doc is NOT deleted: the SPLIT line still
names part2, part4 and part7 (leaf part7-part1-part1 live), and
programmes A-D remain.

## Status 2026-12-15 (a20n624 census vs HEAD `ff9cc4057`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n624-gir-selfhost-worklist`, at master `ff9cc4057`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n616 census at `829953c7a` (48
commits behind) and finds it unchanged apart from the a20n617
part2, a20n619 stage2-attrib and a20n620 part7-part1-part1 Status
rounds landed in between (all ancestors of HEAD; the part4 doc
has 0 commits in `829953c7a..master`).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n617) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n615 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's code landed on its rescue lane and its self-hosted verdict is still owed there (refreshed a20n620: sole gb30 rc0 linked, all probes DIFFERENT verbatim). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

### Addendum 2026-12-15 (a20n624): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `ff9cc4057` (= master at round start
and at the pre-decision re-check; code identical at the census
commit `34db52451`, so `HEAD...master` = 1/0), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616 rounds named (strings/17, 19, 20,
  18, 10, 32; funcs/26, 28, 32, 41, 42; params/21, 30, 33;
  containers/34; flow/14): `16 programs: OK 16`, exit 0, peak 2.1 GB
  (label `a20n624-pydiff16`). So none of the top-of-file bullets
  reproduce reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n624-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n624-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:4074`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round and re-checked immediately
before the build decision on the same master `ff9cc4057` (master
did not advance during this round; HEAD here is the census commit
`34db52451` on `ff9cc4057`). Read-only git only on the successor
this round: the a20n542 tree and its processes were never touched,
waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681`/`ff9cc4057` a20n620 peak 20.8 GB). The build wall
  itself no longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 unique commits vs master
  (`master..<branch>` empty). The BinOp presence fix (the
  `comptime.py` `_eci` Ident-arm presence test, diff hunk at
  `:2234`) and the DBG53 multi-slot instrumentation (`coro.py`
  `_nontuple_generator_callee`) are NOT commits on any ref: they
  are uncommitted working-tree changes in the sibling tree only
  (`git status --short` there, read-only, shows exactly
  `M mojo/middle/comptime.py` and `M mojo/middle/coro.py`;
  diffstat 2 files, 19 insertions, 4 deletions). On this tree
  the `_eci` Ident arm still reads `bindings.get(node.name)`
  (`comptime.py:2237` region) and there are 0 `DBG53` hits under
  `mojo/`. In-tree/build3 state in a sibling tree is not a landed
  fix and no corpus verdict for it exists on master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD): BinOp-left-drop rc0 diffs and q4 tsolve segv rc139
  (`549558cf5` a20n619: probe corpus 10/18 identical, fixed5 RED
  verbatim — m1/m2/m4/m5/q1/t5/tc rc0 BinOp-left-drop DIFFERENT
  + q4 rc139); refuse-multi-slot coro misfire (funcs/26 rc1
  `coro_refuse_multi_slot` + generator shapes) and the
  print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope. The compiled-output
  doc the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` — no successor verdict has been
  recorded on master since the RED fixed5 verdict at its
  pre-wall base. The a20n619/a20n620 gb30 rc0 builds do not
  satisfy the binary clause: they link, and their probes are RED
  verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round, both checks).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round, both checks).

Per the brief, no gb30 build was burned: the remaining walls stand
by ancestry and by the a20n619/a20n620 master-tree probe verdicts,
re-checked immediately before the build decision. No `--no-cache`
used anywhere this round and no cas.py bug is proven or claimed.
No shape is claimed `identical` on a binary from this base; no
child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all at
or below baseline); re-run after this addendum before committing
it. No production code touched; no stdlib/`test_gimple` delta
owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n616
sequence above):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `34db52451` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n628 census vs HEAD `0b501fc06`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n628-gir-selfhost-worklist`, at master `0b501fc06`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD unless stated).
`find bugs` shows exactly seven such docs, all under `bugs/focus/`:
this umbrella, part2, part2-part2, part2-part4, part2-part4-part3,
part4, and part7-part1-part1. Fleet-green `3169f082c` also verified
ancestor. This refreshes the a20n624 census at `ff9cc4057` (16
commits behind) and finds it unchanged apart from the a20n623
part4, a20n625 part2, a20n626 stage2-attrib and a20n627
part7-part1-part1 Status rounds landed in between (all ancestors
of HEAD; the part4 doc has exactly one Status commit
`a20edb3f8` in `ff9cc4057..master`).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n625) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR docs are the part2/part4 subtrees above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n623 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n627: BinOp/coro/print-sep walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 branch tip is exactly
`dc2381982`, 0 commits beyond it (`dc2381982..<branch>` empty),
0 unique vs master (`master..<branch>` empty), and the sole
follow-on beyond `0eb929bdb` remains `dc2381982` (the emit_loops
`-> int` pin, ancestor of master via `abf8ed030`). On this tree
the `_eci` Ident arm still reads `bindings.get(node.name)`
(`comptime.py:2237`) and there are 0 `DBG53` hits under `mojo/`;
the compiled-output doc has 0 commits in `ca1272479..master`;
and the `comptime.py`/`coro.py`/`tsolve`/`emit_loops` diff is
empty both `c0b473824..master` and `ff9cc4057..HEAD`. So no NEW
a20n542 follow-on has landed beyond `dc2381982`: `_mojo_dup`
`f08fd5e7d` and `_fwg_children` `1bc63a1c6` are ancestors (both
verified), emit_loops x13 stays CLEARED, and the remaining walls
stand by ancestry pending the addendum's pre-decision re-check.

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130
files, 90 bare across 46 files, all at or below baseline);
re-run after this census before committing it.

### Addendum 2026-12-15 (a20n628): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `0b501fc06` (the census base; code
identical at the census commit `802ea03f2`, which touches only
this doc), each under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624 rounds named (strings/17,
  19, 20, 18, 10, 32; funcs/26, 28, 32, 41, 42; params/21, 30, 33;
  containers/34; flow/14): `16 programs: OK 16`, exit 0, peak
  2.3 GB (label `a20n628-pydiff16`). So none of the top-of-file
  bullets reproduce reference-side; their self-hosted halves
  remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n628-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n628-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision. Master moved
during the round to `553775589` (the a20n625 part2 land only;
`HEAD...master` = 1/3, this branch's census commit ahead);
the `0b501fc06..master` and `ff9cc4057..master` diffs over
`comptime.py`/`coro.py`/`tsolve`/`emit_loops`/`emit_calls`/
`emit_exprs` are both empty, and the a20n542 tip is still
exactly `dc2381982` with 0 unique commits vs that master.
Read-only git on refs only this round: the a20n542 tree and its
processes were never touched, waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681` a20n620 peak 20.8 GB). The build wall itself no
  longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 commits beyond it and 0 unique vs master.
  The BinOp presence fix (the `comptime.py` `_eci` Ident-arm
  presence test) and the DBG53 multi-slot instrumentation
  (`coro.py` `_nontuple_generator_callee`) are NOT commits on
  that branch tip or on master: on this tree the `_eci` Ident
  arm still reads `bindings.get(node.name)` (`comptime.py:2237`)
  and there are 0 `DBG53` hits under `mojo/`. No corpus verdict
  for any such fix exists on master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD, refreshed on newer masters by a20n623/a20n625/a20n626/
  a20n627 with the relevant diffs empty): BinOp-left-drop rc0
  diffs and q4 tsolve segv rc139 (`549558cf5` a20n619: probe
  corpus 10/18 identical, fixed5 RED verbatim — m1/m2/m4/m5/
  q1/t5/tc rc0 BinOp-left-drop DIFFERENT + q4 rc139);
  refuse-multi-slot coro misfire (funcs/26 rc1
  `coro_refuse_multi_slot` + generator shapes) and the
  print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope. The compiled-output
  doc the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` — no successor verdict has been
  recorded on master since the RED fixed5 verdict at its
  pre-wall base. The a20n619/a20n620 gb30 rc0 builds do not
  satisfy the binary clause: they link, and their probes are RED
  verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `553775589`) shows
no NEW a20n542 commit beyond `dc2381982`, no `_eci` presence fix
and no DBG53 on any ref, and an empty relevant-file diff since
the a20n619/a20n620 master-tree builds, so a build now would
only re-measure a20n620's RED (rc0-linked probes DIFFERENT:
funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43 print-
separator/`_slit` rc0) and a20n619's corpus RED (BinOp-left-drop
rc0 + q4 rc139). No `--no-cache` used anywhere this round and
no cas.py bug is proven or claimed. No shape is claimed
`identical` on a binary from this base; no child doc was edited
(stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n624
sequence above only in that its step 1 remains the gate):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `802ea03f2` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n634 census vs HEAD `662b8a5a6`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n634-gir-selfhost-worklist`, at master `662b8a5a6`
(`git rev-list --left-right --count HEAD...master` = 0/0; HEAD ==
master). No production code touched. Census method, fresh this
round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n628 census at `0b501fc06` and finds it
unchanged apart from the a20n629 part4, a20n630 part7-part1-part1,
a20n631 part2 and a20n633 part4 Status rounds landed in between
(all ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n631) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n633 partial on master; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n630: BinOp/coro/print-sep walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 branch tip is exactly
`dc2381982`, 0 commits beyond it (`dc2381982..<branch>` empty),
0 unique vs master (`master..<branch>` empty; `master...<branch>`
= 264/0), and the sole follow-on beyond `0eb929bdb` remains
`dc2381982` (the emit_loops `-> int` pin, ancestor of master via
`abf8ed030`). On this tree the `_eci` Ident arm still reads
`bindings.get(node.name)` (`comptime.py:2237`) and there are 0
`DBG53` hits under `mojo/`; the compiled-output doc has 0 commits
in both `ca1272479..master` and `dc2381982..master`; and the
`comptime.py`/`coro.py`/`emit_loops` diff `dc2381982..master` is
0 lines (the `emit_calls`/`emit_exprs` changes in that range are
only the bytes-% template fix `710a17eed` and the arms extraction
`01d71809d`/`de091df8f`, with land/integrate wrappers
`19a8ce8e3`/`0fd6499c3` — 0 hits for `_slit`/`coro_refuse`/`_eci`/
`multi_slot`/`DBG53` in that diff). So no NEW a20n542 follow-on
has landed beyond `dc2381982`: `_mojo_dup` `f08fd5e7d` and
`_fwg_children` `1bc63a1c6` are ancestors (both verified),
emit_loops x13 stays CLEARED, and the remaining walls stand by
ancestry pending the addendum's pre-decision re-check.

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130
files, 90 bare across 46 files, all at or below baseline);
re-run after this census before committing it.

### Addendum 2026-12-15 (a20n634): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `662b8a5a6` (the census base; code
identical at the census commit `91a984a1b`, which touches only
this doc), each under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624/a20n628 rounds named
  (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32, 41, 42;
  params/21, 30, 33; containers/34; flow/14): `16 programs: OK 16`,
  exit 0, peak 2.4 GB (label `a20n634-pydiff16`). So none of the
  top-of-file bullets reproduce reference-side; their
  self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n634-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n634-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision. Master did not
advance during the round (`662b8a5a6` at both checks;
`HEAD...master` = 1/0, the census commit ahead); the
`dc2381982..master` diff over `comptime.py`/`coro.py`/
`emit_loops.py` is 0 lines, the a20n542 tip is still exactly
`dc2381982` with 0 unique commits vs that master, and the
`549558cf5..master`/`f6eb5c681..master` logs over
`comptime.py`/`coro.py`/`emit_loops.py`/`emit_calls.py`/
`emit_exprs.py` carry only the arms extraction
(`01d71809d`/`de091df8f`) and the a20n544 step22c land
(`edcadf182`) — no `_eci`/`_slit`/`coro_refuse` subject. Read-only
git on refs only this round: the a20n542 tree and its processes
were never touched, waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  the sole `b44d5772e..master` commit touching `emit_loops.py`,
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681` a20n620 peak 20.8 GB). The build wall itself no
  longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 commits beyond it and 0 unique vs master.
  The BinOp presence fix (the `comptime.py` `_eci` Ident-arm
  presence test) and the DBG53 multi-slot instrumentation
  (`coro.py` `_nontuple_generator_callee`) are NOT commits on
  that branch tip or on master: on this tree the `_eci` Ident
  arm still reads `bindings.get(node.name)` (`comptime.py:2237`,
  re-verified pre-decision) and there are 0 `DBG53` hits under
  `mojo/`. No corpus verdict for any such fix exists on master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD, refreshed on newer masters by a20n629/a20n630/a20n631/
  a20n633 with the relevant diffs empty): BinOp-left-drop rc0
  diffs and q4 tsolve segv rc139 (`549558cf5` a20n619: probe
  corpus 10/18 identical, fixed5 RED verbatim — m1/m2/m4/m5/
  q1/t5/tc rc0 BinOp-left-drop DIFFERENT + q4 rc139);
  refuse-multi-slot coro misfire (funcs/26 rc1
  `coro_refuse_multi_slot` + generator shapes) and the
  print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope. The compiled-output
  doc the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` — no successor verdict has been
  recorded on master since the RED fixed5 verdict at its
  pre-wall base. The a20n619/a20n620 gb30 rc0 builds do not
  satisfy the binary clause: they link, and their probes are RED
  verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `662b8a5a6`) shows
no NEW a20n542 commit beyond `dc2381982`, no `_eci` presence fix
and no DBG53 on any ref, and an empty relevant-file diff since
the a20n619/a20n620 master-tree builds, so a build now would
only re-measure a20n620's RED (rc0-linked probes DIFFERENT:
funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43 print-
separator/`_slit` rc0) and a20n619's corpus RED (BinOp-left-drop
rc0 + q4 rc139). No `--no-cache` used anywhere this round and
no cas.py bug is proven or claimed. No shape is claimed
`identical` on a binary from this base; no child doc was edited
(stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n628
sequence above only in that its step 1 remains the gate):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `91a984a1b` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n639 census vs HEAD `66445eecd`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n639-gir-selfhost-worklist`, at `66445eecd`
(`git rev-list --left-right --count HEAD...master` = 0/2 at round
start: master `aff9ea6b9` is two commits ahead, the a20n638 part4
land only, touching only `...-part4.md`). No production code
touched. Census method, fresh this round: `find bugs -name
'GIR_selfhost_worklist*.md'` plus `git merge-base --is-ancestor
<closing> HEAD` for every closing commit below (all verified
ancestors of HEAD). `find bugs` shows exactly seven such docs,
all under `bugs/focus/`: this umbrella, part2, part2-part2,
part2-part4, part2-part4-part3, part4, and part7-part1-part1.
Fleet-green `3169f082c` also verified ancestor. This refreshes
the a20n634 census at `662b8a5a6` and finds it unchanged apart
from the a20n635 part2, a20n636 part7-part1-part1 and a20n637
stage2 Status rounds landed in between (all ancestors of HEAD;
a20n638 part4 is the same verdict on master ahead of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n635) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n633 partial at HEAD, refreshed a20n638 on master ahead; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n636: BinOp/coro/print-sep walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 branch tip is exactly
`dc2381982`, 0 commits beyond it (`dc2381982..<branch>` empty),
0 unique vs master (`master..<branch>` empty; `master...<branch>`
= 278/0), and the sole follow-on beyond `0eb929bdb` remains
`dc2381982` (the emit_loops `-> int` pin, ancestor of master via
`abf8ed030`, the sole `b44d5772e..master` commit touching
`emit_loops.py`). On this tree the `_eci` Ident arm still reads
`bindings.get(node.name)` (`comptime.py:2237`) and there are 0
`DBG53` hits under `mojo/`; the compiled-output doc has 0 commits
in both `ca1272479..master` and `dc2381982..master`; and the
`comptime.py`/`coro.py`/`emit_loops.py` diff `dc2381982..master`
is 0 lines, as is `c0b473824..master` over the same loci, while
the `emit_calls`/`emit_exprs` changes in `dc2381982..master` carry
0 hits for `_slit`/`coro_refuse`/`_eci`/`multi_slot`/`DBG53`; the
`HEAD..master` diff over those loci is 0 lines (master ahead is
doc-only here). So no NEW a20n542 follow-on has landed beyond
`dc2381982`: `_mojo_dup` `f08fd5e7d` and `_fwg_children`
`1bc63a1c6` are ancestors (both verified), emit_loops x13 stays
CLEARED, and the remaining walls stand by ancestry pending the
addendum's pre-decision re-check.

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130
files, 90 bare across 46 files, all at or below baseline);
re-run after this census before committing it.

### Addendum 2026-12-15 (a20n639): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `66445eecd` (the census base; code
identical at the census commit `76c3abf15`, which touches only
this doc), each under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624/a20n628/a20n634 rounds
  named (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32, 41, 42;
  params/21, 30, 33; containers/34; flow/14): `16 programs: OK 16`,
  exit 0, peak 2.2 GB (label `a20n639-pydiff16`). So none of the
  top-of-file bullets reproduce reference-side; their
  self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n639-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n639-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision. Master is
`aff9ea6b9` at both checks (`HEAD...master` = 1/2, the census
commit ahead and the a20n638 part4 land on master touching only
`...-part4.md`); the `dc2381982..master` diff over
`comptime.py`/`coro.py`/`emit_loops.py` is 0 lines, the
`HEAD..master` diff over those loci plus `emit_calls.py`/
`emit_exprs.py` is 0 lines, the a20n542 tip is still exactly
`dc2381982` with 0 unique commits vs that master, and the
`549558cf5..master`/`f6eb5c681..master` logs over
`comptime.py`/`coro.py`/`emit_loops.py`/`emit_calls.py`/
`emit_exprs.py` carry only the arms extraction
(`01d71809d`/`de091df8f`) and the a20n544 step22c land
(`edcadf182`) — no `_eci`/`_slit`/`coro_refuse` subject. Read-only
git on refs only this round: the a20n542 tree and its processes
were never touched, waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  the sole `b44d5772e..master` commit touching `emit_loops.py`,
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681` a20n620 peak 20.8 GB). The build wall itself no
  longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 commits beyond it and 0 unique vs master.
  The BinOp presence fix (the `comptime.py` `_eci` Ident-arm
  presence test) and the DBG53 multi-slot instrumentation
  (`coro.py` `_nontuple_generator_callee`) are NOT commits on
  that branch tip or on master: on this tree the `_eci` Ident
  arm still reads `bindings.get(node.name)` (`comptime.py:2237`,
  re-verified pre-decision) and there are 0 `DBG53` hits under
  `mojo/` (and 0 on the n542 tip via `git grep`). No corpus
  verdict for any such fix exists on master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD, refreshed on newer masters by a20n635/a20n636/a20n637 and
  a20n638 on master ahead with the relevant diffs empty):
  BinOp-left-drop rc0 diffs and q4 tsolve segv rc139 (`549558cf5`
  a20n619: probe corpus 10/18 identical, fixed5 RED verbatim —
  m1/m2/m4/m5/q1/t5/tc rc0 BinOp-left-drop DIFFERENT + q4 rc139);
  refuse-multi-slot coro misfire (funcs/26 rc1
  `coro_refuse_multi_slot` + generator shapes) and the
  print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope. The compiled-output
  doc the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` and in `dc2381982..master` — no
  successor verdict has been recorded on master since the RED
  fixed5 verdict at its pre-wall base. The a20n619/a20n620 gb30
  rc0 builds do not satisfy the binary clause: they link, and
  their probes are RED verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `aff9ea6b9`) shows
no NEW a20n542 commit beyond `dc2381982`, no `_eci` presence fix
and no DBG53 on any ref checked, and an empty relevant-file diff
since the a20n619/a20n620 master-tree builds, so a build now
would only re-measure a20n620's RED (rc0-linked probes DIFFERENT:
funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43 print-
separator/`_slit` rc0) and a20n619's corpus RED (BinOp-left-drop
rc0 + q4 rc139). No `--no-cache` used anywhere this round and
no cas.py bug is proven or claimed. No shape is claimed
`identical` on a binary from this base; no child doc was edited
(stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n634
sequence above only in that its step 1 remains the gate):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `76c3abf15` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n644 census vs HEAD `b5812482e`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n644-gir-selfhost-worklist`, at `b5812482e`
(`git rev-list --left-right --count HEAD...master` = 0/0 at round
start; HEAD == master). No production code touched. Census method,
fresh this round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n639 census at `66445eecd` and finds it
unchanged apart from the a20n640 part2, a20n641 stage2 and a20n642
part4 Status rounds landed in between (all ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n640) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n642 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n636: BinOp/coro/print-sep walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 branch tip is exactly
`dc2381982`, 0 commits beyond it (`dc2381982..<branch>` empty),
0 unique vs master (`master..<branch>` empty; `master...<branch>`
= 288/0), and the sole follow-on beyond `0eb929bdb` remains
`dc2381982` (the emit_loops `-> int` pin, ancestor of master via
`abf8ed030`, the sole `b44d5772e..master` commit touching
`emit_loops.py`). On this tree the `_eci` Ident arm still reads
`bindings.get(node.name)` (`comptime.py:2237`) and there are 0
`DBG53` hits under `mojo/` (and 0 on the n542 tip and on master via
`git grep`); the compiled-output doc has 0 commits in both
`ca1272479..master` and `dc2381982..master`; and the
`comptime.py`/`coro.py`/`emit_loops.py` diff `dc2381982..master`
is 0 lines, as is `c0b473824..master` over the same loci, while
the `emit_calls`/`emit_exprs` changes in `dc2381982..master` carry
0 hits for `_slit`/`coro_refuse`/`_eci`/`multi_slot`/`DBG53`. So
no NEW a20n542 follow-on has landed beyond `dc2381982`: `_mojo_dup`
`f08fd5e7d` and `_fwg_children` `1bc63a1c6` are ancestors (both
verified), emit_loops x13 stays CLEARED, and the remaining walls
stand by ancestry pending the addendum's pre-decision re-check.

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline); re-run after
this census before committing it and after the addendum.

### Addendum 2026-12-15 (a20n644): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `b5812482e` (the census base; code
identical at the census commit `8413a04f1`, which touches only this
doc), each under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624/a20n628/a20n634/a20n639
  rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26, 28, 32,
  41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.1 GB (label
  `a20n644-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n644-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n644-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision. Master is still
`b5812482e` at both checks (`HEAD...master` = 1/0, the census
commit ahead); the `dc2381982..master` diff over
`comptime.py`/`coro.py`/`emit_loops.py` is 0 lines, the
`HEAD..master` diff over those loci plus `emit_calls.py`/
`emit_exprs.py` is 0 lines, the a20n542 tip is still exactly
`dc2381982` with 0 unique commits vs that master
(`master...<branch>` = 288/0), and the
`549558cf5..master`/`f6eb5c681..master` logs over
`comptime.py`/`coro.py`/`emit_loops.py`/`emit_calls.py`/
`emit_exprs.py` carry only the arms extraction
(`01d71809d`/`de091df8f`) and the a20n544 step22c land
(`edcadf182`) — no `_eci`/`_slit`/`coro_refuse` subject. Read-only
git on refs only this round: the a20n542 tree and its processes
were never touched, waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  the sole `b44d5772e..master` commit touching `emit_loops.py`,
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681` a20n620 peak 20.8 GB). The build wall itself no
  longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 commits beyond it and 0 unique vs master.
  The BinOp presence fix (the `comptime.py` `_eci` Ident-arm
  presence test) and the DBG53 multi-slot instrumentation
  (`coro.py` `_nontuple_generator_callee`) are NOT commits on
  that branch tip or on master: on this tree the `_eci` Ident
  arm still reads `bindings.get(node.name)` (`comptime.py:2237`,
  re-verified pre-decision) and there are 0 `DBG53` hits under
  `mojo/` (and 0 on the n542 tip and on master via `git grep`).
  No corpus verdict for any such fix exists on master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD, refreshed on newer masters by a20n635/a20n636/a20n637 and
  a20n638/a20n640/a20n641/a20n642 with the relevant diffs empty):
  BinOp-left-drop rc0 diffs and q4 tsolve segv rc139 (`549558cf5`
  a20n619: probe corpus 10/18 identical, fixed5 RED verbatim —
  m1/m2/m4/m5/q1/t5/tc rc0 BinOp-left-drop DIFFERENT + q4 rc139);
  refuse-multi-slot coro misfire (funcs/26 rc1
  `coro_refuse_multi_slot` + generator shapes) and the
  print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope. The compiled-output
  doc the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` and in `dc2381982..master` — no
  successor verdict has been recorded on master since the RED
  fixed5 verdict at its pre-wall base. The a20n619/a20n620 gb30
  rc0 builds do not satisfy the binary clause: they link, and
  their probes are RED verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `b5812482e`) shows
no NEW a20n542 commit beyond `dc2381982`, no `_eci` presence fix
and no DBG53 on any ref checked, and an empty relevant-file diff
since the a20n619/a20n620 master-tree builds, so a build now
would only re-measure a20n620's RED (rc0-linked probes DIFFERENT:
funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43 print-
separator/`_slit` rc0) and a20n619's corpus RED (BinOp-left-drop
rc0 + q4 rc139). No `--no-cache` used anywhere this round and
no cas.py bug is proven or claimed. No shape is claimed
`identical` on a binary from this base; no child doc was edited
(stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n639
sequence above only in that its step 1 remains the gate):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `8413a04f1` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n648 census vs HEAD `b0e3857ce`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n648-gir-selfhost-worklist`, at `b0e3857ce`
(`git rev-list --left-right --count HEAD...master` = 0/0 at round
start; HEAD == master). No production code touched. Census method,
fresh this round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n644 census at `b5812482e` and finds it
unchanged apart from the a20n645 part2 and a20n646 stage2 Status
rounds landed in between (all ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n645) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n642 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n643: BinOp/coro/print-sep walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 branch tip is exactly
`dc2381982`, 0 commits beyond it (`dc2381982..<branch>` empty),
0 unique vs master (`master..<branch>` empty; `master...<branch>`
= 298/0), and the sole follow-on beyond `0eb929bdb` remains
`dc2381982` (the emit_loops `-> int` pin, ancestor of master via
`abf8ed030`, the sole `b44d5772e..master` commit touching
`emit_loops.py`, count 1). On this tree the `_eci` Ident arm still
reads `bindings.get(node.name)` (`comptime.py:2237`) and there are
0 `DBG53` hits in `*.py` (and 0 on the n542 tip and on master via
`git grep`); the compiled-output doc has 0 commits in both
`ca1272479..master` and `dc2381982..master`; and the
`comptime.py`/`coro.py`/`emit_loops.py` diff `dc2381982..master`
is 0 lines, as is `c0b473824..master` over the same loci, while
the `emit_calls`/`emit_exprs` changes in `dc2381982..master`
carry 0 hits for `_slit`/`coro_refuse`/`_eci`/`multi_slot`/`DBG53`.
So no NEW a20n542 follow-on has landed beyond `dc2381982`:
`_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` are
ancestors (both verified), emit_loops x13 stays CLEARED, and the
remaining walls stand by ancestry pending the addendum's
pre-decision re-check.

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline); re-run after
this census before committing it and after the addendum.

### Addendum 2026-12-15 (a20n648): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `b0e3857ce` (the census base; code
identical at the census commit `c2e0d87e3`, which touches only this
doc), each under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624/a20n628/a20n634/a20n639/
  a20n644 rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26,
  28, 32, 41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.1 GB (label
  `a20n648-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n648-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n648-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision. Master moved
mid-round from `b0e3857ce` to `de2a14ad6` (`HEAD...master` = 1/5,
the census commit ahead): the intervening lands are the a20n647
part4 and a20n649 part2 Status rounds, doc-only over the part2/
part4 docs (3 doc files in `HEAD..master`). At the pre-decision
re-check the `dc2381982..master` diff over
`comptime.py`/`coro.py`/`emit_loops.py` is 0 lines, the
`HEAD..master` diff over those loci plus `emit_calls.py`/
`emit_exprs.py`/`mojo/tsolve` is 0 lines, the a20n542 tip is still
exactly `dc2381982` with 0 unique commits vs that master
(`master...<branch>` = 303/0), and the
`549558cf5..master`/`f6eb5c681..master` logs over
`comptime.py`/`coro.py`/`emit_loops.py`/`emit_calls.py`/
`emit_exprs.py` carry only the arms extraction
(`01d71809d`/`de091df8f`) and the a20n544 step22c land
(`edcadf182`) — no `_eci`/`_slit`/`coro_refuse` subject. Master
then advanced doc-only once more to `663f608c5` (the a20n650
part7-part1-part1 land, 1 doc file); the final re-check there is
unchanged (`master...<branch>` = 305/0, loci diff from `de2a14ad6`
0 lines). Read-only
git on refs only this round: the a20n542 tree and its processes
were never touched, waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  the sole `b44d5772e..master` commit touching `emit_loops.py`,
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681` a20n620 peak 20.8 GB). The build wall itself no
  longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 commits beyond it and 0 unique vs master.
  The BinOp presence fix (the `comptime.py` `_eci` Ident-arm
  presence test) and the DBG53 multi-slot instrumentation
  (`coro.py` `_nontuple_generator_callee`) are NOT commits on
  that branch tip or on master: on this tree the `_eci` Ident
  arm still reads `bindings.get(node.name)` (`comptime.py:2237`,
  re-verified pre-decision on HEAD, tip and master) and there are
  0 `DBG53` hits in `*.py` (and 0 on the n542 tip and on master
  via `git grep`). No corpus verdict for any such fix exists on
  master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD, refreshed on newer masters by a20n635/a20n636/a20n637 and
  a20n638/a20n640/a20n641/a20n642, and again by a20n645/a20n646/
  a20n647/a20n649 with the relevant diffs empty): BinOp-left-drop
  rc0 diffs and q4 tsolve segv rc139 (`549558cf5` a20n619: probe
  corpus 10/18 identical, fixed5 RED verbatim — m1/m2/m4/m5/q1/
  t5/tc rc0 BinOp-left-drop DIFFERENT + q4 rc139);
  refuse-multi-slot coro misfire (funcs/26 rc1
  `coro_refuse_multi_slot` + generator shapes) and the
  print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope. The compiled-output
  doc the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` and in `dc2381982..master` — no
  successor verdict has been recorded on master since the RED
  fixed5 verdict at its pre-wall base. The a20n619/a20n620 gb30
  rc0 builds do not satisfy the binary clause: they link, and
  their probes are RED verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `de2a14ad6`) shows
no NEW a20n542 commit beyond `dc2381982`, no `_eci` presence fix
and no DBG53 on any ref checked, and an empty relevant-file diff
since the a20n619/a20n620 master-tree builds, so a build now
would only re-measure a20n620's RED (rc0-linked probes DIFFERENT:
funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43 print-
separator/`_slit` rc0) and a20n619's corpus RED (BinOp-left-drop
rc0 + q4 rc139). No `--no-cache` used anywhere this round and
no cas.py bug is proven or claimed. No shape is claimed
`identical` on a binary from this base; no child doc was edited
(stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n644
sequence above only in that its step 1 remains the gate):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `c2e0d87e3` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n652 census vs HEAD `663f608c5`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n652-gir-selfhost-worklist`, at `663f608c5`
(`git rev-list --left-right --count HEAD...master` = 0/0 at round
start; HEAD == master). No production code touched. Census method,
fresh this round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n644 census at `b5812482e` and finds it
unchanged apart from the a20n645 part2, a20n646 stage2, a20n647
part4, a20n649 part2 and a20n650 part7-part1-part1 Status rounds
landed in between (all ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n649) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n647 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n650: BinOp/coro/print-sep walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 branch tip is exactly
`dc2381982`, 0 commits beyond it (`dc2381982..<branch>` empty),
0 unique vs master (`master..<branch>` empty; `master...<branch>`
= 305/0), and the sole follow-on beyond `0eb929bdb` remains
`dc2381982` (the emit_loops `-> int` pin, ancestor of master via
`abf8ed030`, the sole `b44d5772e..master` commit touching
`emit_loops.py`, count 1). On this tree the `_eci` Ident arm still
reads `bindings.get(node.name)` (`comptime.py:2237`) and there are
0 `DBG53` hits under `mojo/` (and 0 on the n542 tip and on master
via `git grep`); the compiled-output doc has 0 commits in both
`ca1272479..master` and `dc2381982..master`; and the
`comptime.py`/`coro.py`/`emit_loops.py` diff `dc2381982..master`
is 0 lines, as is `c0b473824..master` over the same loci, while
the `emit_calls`/`emit_exprs` changes in `dc2381982..master` carry
0 hits for `_slit`/`coro_refuse`/`_eci`/`multi_slot`/`DBG53`.
So no NEW a20n542 follow-on has landed beyond `dc2381982`:
`_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` are
ancestors (both verified), emit_loops x13 stays CLEARED, and the
remaining walls stand by ancestry pending the addendum's
pre-decision re-check.

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130
files, 90 bare across 46 files, all at or below baseline);
re-run after this census before committing it and after the
addendum.

### Addendum 2026-12-15 (a20n652): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `663f608c5` (the census base; code
identical at the census commit `ee1dc08bc`, which touches only
this doc), each under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624/a20n628/a20n634/a20n639/
  a20n644 rounds named (strings/17, 19, 20, 18, 10, 32; funcs/26,
  28, 32, 41, 42; params/21, 30, 33; containers/34; flow/14):
  `16 programs: OK 16`, exit 0, peak 2.2 GB (label
  `a20n652-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n652-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n652-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision. Master is
`ff9a2e88a` at the pre-decision re-check (master advanced three
doc-only a20n648 commits touching only this doc mid-round;
`HEAD...master` = 1/3, the census commit ahead); the
`dc2381982..master` diff over
`comptime.py`/`coro.py`/`emit_loops.py` is 0 lines, the
`HEAD..master` diff over those loci plus `emit_calls.py`/
`emit_exprs.py` is 0 lines, the a20n542 tip is still exactly
`dc2381982` with 0 unique commits vs that master
(`master...<branch>` = 308/0), and the
`549558cf5..master`/`f6eb5c681..master` logs over
`comptime.py`/`coro.py`/`emit_loops.py`/`emit_calls.py`/
`emit_exprs.py` carry only the arms extraction
(`01d71809d`/`de091df8f`) and the a20n544 step22c land
(`edcadf182`) — no `_eci`/`_slit`/`coro_refuse` subject. Read-only
git on refs only this round: the a20n542 tree and its processes
were never touched, waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  the sole `b44d5772e..master` commit touching `emit_loops.py`,
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681` a20n620 peak 20.8 GB). The build wall itself no
  longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 commits beyond it and 0 unique vs master.
  The BinOp presence fix (the `comptime.py` `_eci` Ident-arm
  presence test) and the DBG53 multi-slot instrumentation
  (`coro.py` `_nontuple_generator_callee`) are NOT commits on
  that branch tip or on master: on this tree the `_eci` Ident
  arm still reads `bindings.get(node.name)` (`comptime.py:2237`,
  re-verified pre-decision) and there are 0 `DBG53` hits under
  `mojo/` (and 0 on the n542 tip and on master via `git grep`).
  No corpus verdict for any such fix exists on master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD, refreshed on newer masters by a20n645/a20n646/a20n647/
  a20n648/a20n649/a20n650 with the relevant diffs empty):
  BinOp-left-drop rc0 diffs and q4 tsolve segv rc139 (`549558cf5`
  a20n619: probe corpus 10/18 identical, fixed5 RED verbatim —
  m1/m2/m4/m5/q1/t5/tc rc0 BinOp-left-drop DIFFERENT + q4 rc139);
  refuse-multi-slot coro misfire (funcs/26 rc1
  `coro_refuse_multi_slot` + generator shapes) and the
  print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope. The compiled-output
  doc the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` and in `dc2381982..master` — no
  successor verdict has been recorded on master since the RED
  fixed5 verdict at its pre-wall base. The a20n619/a20n620 gb30
  rc0 builds do not satisfy the binary clause: they link, and
  their probes are RED verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `ff9a2e88a`) shows
no NEW a20n542 commit beyond `dc2381982`, no `_eci` presence fix
and no DBG53 on any ref checked, and an empty relevant-file diff
since the a20n619/a20n620 master-tree builds, so a build now
would only re-measure a20n620's RED (rc0-linked probes DIFFERENT:
funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43 print-
separator/`_slit` rc0) and a20n619's corpus RED (BinOp-left-drop
rc0 + q4 rc139). No `--no-cache` used anywhere this round and
no cas.py bug is proven or claimed. No shape is claimed
`identical` on a binary from this base; no child doc was edited
(stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n648
sequence above only in that its step 1 remains the gate):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `ee1dc08bc` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n657 census vs HEAD `652bb400f`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n657-gir-selfhost-worklist`, at `652bb400f`
(`git rev-list --left-right --count HEAD...master` = 0/0 at round
start; HEAD == master). No production code touched. Census method,
fresh this round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n652 census at `ee1dc08bc` and finds it
unchanged apart from the a20n653 part2, a20n654 stage2, a20n655
part4 and a20n656 part7-part1-part1 Status rounds landed in between
(all ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n653) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n655 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n656: BinOp/coro/print-sep walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 branch tip is exactly
`dc2381982`, 0 commits beyond it (`dc2381982..<branch>` empty),
0 unique vs master (`master..<branch>` empty; `master...<branch>`
= 320/0), and the sole follow-on beyond `0eb929bdb` remains
`dc2381982` (the emit_loops `-> int` pin, ancestor of master via
`abf8ed030`, the sole `b44d5772e..master` commit touching
`emit_loops.py`, count 1). On this tree the `_eci` Ident arm still
reads `bindings.get(node.name)` (`comptime.py:2237`) and there are
0 `DBG53` hits under `*.py` on HEAD, on the n542 tip and on master
via `git grep`; the compiled-output doc has 0 commits in both
`ca1272479..master` and `dc2381982..master`; and the
`comptime.py`/`coro.py`/`emit_loops.py` diff `dc2381982..master`
is 0 lines, as is `c0b473824..master` over the same loci plus
`mojo/tsolve`, while the `emit_calls`/`emit_exprs` changes in
`dc2381982..master` carry 0 hits for
`_slit`/`coro_refuse`/`_eci`/`multi_slot`/`DBG53`. So no NEW
a20n542 follow-on has landed beyond `dc2381982`: `_mojo_dup`
`f08fd5e7d` and `_fwg_children` `1bc63a1c6` are ancestors (both
verified), emit_loops x13 stays CLEARED, and the remaining walls
stand by ancestry pending the addendum's pre-decision re-check.

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130
files, 90 bare across 46 files, all at or below baseline);
re-run after this census before committing it and after the
addendum.

### Addendum 2026-12-15 (a20n657): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `652bb400f` (the census base; code
identical at the census commit `096cab5d2`, which touches only
this doc), each under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624/a20n628/a20n634/a20n639/
  a20n644/a20n652 rounds named (strings/17, 19, 20, 18, 10, 32;
  funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.4 GB (label
  `a20n657-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n657-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n657-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision. Master is
still `652bb400f` at the pre-decision re-check
(`HEAD...master` = 1/0, the census commit ahead); the
`dc2381982..master` diff over
`comptime.py`/`coro.py`/`emit_loops.py` is 0 lines, the
`HEAD..master` diff over those loci plus `emit_calls.py`/
`emit_exprs.py` is 0 lines, the a20n542 tip is still exactly
`dc2381982` with 0 unique commits vs master
(`master...<branch>` = 320/0), and the
`emit_calls`/`emit_exprs` changes in `dc2381982..master` carry
0 hits for `_slit`/`coro_refuse`/`_eci`/`multi_slot`/`DBG53`.
Read-only git on refs only this round: the a20n542 tree and its
processes were never touched, waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  the sole `b44d5772e..master` commit touching `emit_loops.py`,
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681` a20n620 peak 20.8 GB). The build wall itself no
  longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 commits beyond it and 0 unique vs master.
  The BinOp presence fix (the `comptime.py` `_eci` Ident-arm
  presence test) and the DBG53 multi-slot instrumentation
  (`coro.py` `_nontuple_generator_callee`) are NOT commits on
  that branch tip or on master: on this tree the `_eci` Ident
  arm still reads `bindings.get(node.name)` (`comptime.py:2237`,
  re-verified pre-decision) and there are 0 `DBG53` hits under
  `*.py` on HEAD, on the n542 tip and on master via `git grep`.
  No corpus verdict for any such fix exists on master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD, refreshed on newer masters by a20n645/a20n646/a20n647/
  a20n648/a20n649/a20n650/a20n653/a20n654/a20n655/a20n656 with the
  relevant diffs empty): BinOp-left-drop rc0 diffs and q4 tsolve
  segv rc139 (`549558cf5` a20n619: probe corpus 10/18 identical,
  fixed5 RED verbatim — m1/m2/m4/m5/q1/t5/tc rc0 BinOp-left-drop
  DIFFERENT + q4 rc139); refuse-multi-slot coro misfire
  (funcs/26 rc1 `coro_refuse_multi_slot` + generator shapes) and
  the print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope. The compiled-output
  doc the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` and in `dc2381982..master` — no
  successor verdict has been recorded on master since the RED
  fixed5 verdict at its pre-wall base. The a20n619/a20n620 gb30
  rc0 builds do not satisfy the binary clause: they link, and
  their probes are RED verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `652bb400f`) shows
no NEW a20n542 commit beyond `dc2381982`, no `_eci` presence fix
and no DBG53 on any ref checked, and an empty relevant-file diff
since the a20n619/a20n620 master-tree builds, so a build now
would only re-measure a20n620's RED (rc0-linked probes DIFFERENT:
funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43 print-
separator/`_slit` rc0) and a20n619's corpus RED (BinOp-left-drop
rc0 + q4 rc139). No `--no-cache` used anywhere this round and
no cas.py bug is proven or claimed. No shape is claimed
`identical` on a binary from this base; no child doc was edited
(stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n652
sequence above only in that its step 1 remains the gate):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `096cab5d2` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n662 census vs HEAD `59b6825b0`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n662-gir-selfhost-worklist`, at `59b6825b0`
(`git rev-list --left-right --count HEAD...master` = 0/0 at round
start; HEAD == master). No production code touched. Census method,
fresh this round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n657 census at `096cab5d2` and finds it
unchanged apart from the a20n658 part2, a20n659 stage2, a20n660
part4 and a20n661 part7-part1-part1 Status rounds landed in between
(all ancestors of HEAD).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there; refreshed a20n658) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n660 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n661: BinOp/coro/print-sep walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 branch tip is exactly
`dc2381982`, 0 commits beyond it (`dc2381982..<branch>` empty),
0 unique vs master (`master..<branch>` empty; `master...<branch>`
= 332/0), and the sole follow-on beyond `0eb929bdb` remains
`dc2381982` (the emit_loops `-> int` pin, ancestor of master via
`abf8ed030`, the sole `b44d5772e..master` commit touching
`emit_loops.py`, count 1). On this tree the `_eci` Ident arm still
reads `bindings.get(node.name)` (`mojo/middle/comptime.py:2237`)
and there are 0 `DBG53` hits under `*.py` on HEAD, on the n542 tip
and on master via `git grep`; the compiled-output doc has 0
commits in both `ca1272479..master` and `dc2381982..master`; and
the `comptime.py`/`coro.py`/`emit_loops.py` diff
`dc2381982..master` is 0 lines, as is `c0b473824..master` over the
same loci plus `mojo/tsolve`, while the
`emit_calls`/`emit_exprs`/`module_gen` changes in
`dc2381982..master` carry 0 hits for
`_slit`/`coro_refuse`/`_eci`/`multi_slot`/`DBG53`/
`_async_value_api` (the 48-line `module_gen` diff is the unrelated
mutator-None methods pass). The `_async_value_api` truthiness site
at `module_gen.py:8594-8595` (`_aapi = _async_value_api(...)` /
`if _aapi is not None:`) is byte-identical at HEAD, on the n542 tip
and on master. So no NEW a20n542 follow-on has landed beyond
`dc2381982`: `_mojo_dup` `f08fd5e7d` and `_fwg_children`
`1bc63a1c6` are ancestors (both verified), emit_loops x13 stays
CLEARED, and the remaining walls stand by ancestry pending the
addendum's pre-decision re-check.

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130
files, 90 bare across 46 files, all at or below baseline);
re-run after this census before committing it and after the
addendum.

### Addendum 2026-12-15 (a20n662): reference half fresh 16/16 + params/41 split; emit_loops cleared but remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `59b6825b0` (the census base; code
identical at the census commit `b92cf394a`, which touches only
this doc), each under `tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624/a20n628/a20n634/a20n639/
  a20n644/a20n652/a20n657 rounds named (strings/17, 19, 20, 18, 10,
  32; funcs/26, 28, 32, 41, 42; params/21, 30, 33; containers/34;
  flow/14): `16 programs: OK 16`, exit 0, peak 2.1 GB (label
  `a20n662-pydiff16`). So none of the top-of-file bullets reproduce
  reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n662-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n662-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision. Master moved
mid-round from `59b6825b0` to `0376beb11` (`HEAD...master` = 1/11,
the census commit ahead): the intervening lands are the a20n545
step22d formal lands and two cannot-land doc lands (12 files,
`formal/*` plus docs; the loci diff `HEAD..master` over
`comptime.py`/`coro.py`/`emit_loops.py`/`emit_calls.py`/
`emit_exprs.py`/`mojo/tsolve` is 0 lines). At the pre-decision
re-check the `dc2381982..master` diff over
`comptime.py`/`coro.py`/`emit_loops.py` is 0 lines, as is
`c0b473824..master` over the same loci plus `mojo/tsolve`, the
a20n542 tip is still exactly `dc2381982` with 0 unique commits vs
that master (`master...<branch>` = 343/0), and the
`549558cf5..master`/`f6eb5c681..master` logs over
`comptime.py`/`coro.py`/`emit_loops.py`/`emit_calls.py`/
`emit_exprs.py` carry only the arms extraction
(`01d71809d`/`de091df8f`) and the a20n544 step22c land
(`edcadf182`) — no `_eci`/`_slit`/`coro_refuse` subject. Read-only
git on refs only this round: the a20n542 tree and its processes
were never touched, waited on, or killed.

- emit_loops x13 wall CLEARED (the a20n619/a20n620 update):
  `dc2381982` is an ancestor of master (landed via `abf8ed030`),
  the sole `b44d5772e..master` commit touching `emit_loops.py`,
  and both successor lanes measured sole gb30 builds rc0 linked
  from master trees (`549558cf5` a20n619 peak 19.0 GB;
  `f6eb5c681` a20n620 peak 20.8 GB). The build wall itself no
  longer blocks this umbrella.
- a20n542 follow-ons beyond `0eb929bdb`: exactly ONE commit —
  `dc2381982` (the emit_loops `-> int` pin above). The branch tip
  IS `dc2381982`, 0 commits beyond it and 0 unique vs master.
  The BinOp presence fix (the `comptime.py` `_eci` Ident-arm
  presence test) and the DBG53 multi-slot instrumentation
  (`coro.py` `_nontuple_generator_callee`) are NOT commits on
  that branch tip or on master: on this tree the `_eci` Ident
  arm still reads `bindings.get(node.name)`
  (`mojo/middle/comptime.py:2237`, re-verified pre-decision on
  HEAD, tip and master) and there are 0 `DBG53` hits under
  `*.py` on HEAD, on the n542 tip and on master via `git grep`.
  No corpus verdict for any such fix exists on master.
- Remaining binary walls STAND on master, measured on master-tree
  gb30 binaries by the successor-scope lanes (both ancestors of
  HEAD, refreshed on newer masters by a20n645/a20n646/a20n647/
  a20n648/a20n649/a20n650/a20n653/a20n654/a20n655/a20n656/a20n658/
  a20n659/a20n660/a20n661 with the relevant diffs empty):
  BinOp-left-drop rc0 diffs and q4 tsolve segv rc139 (`549558cf5`
  a20n619: probe corpus 10/18 identical, fixed5 RED verbatim —
  m1/m2/m4/m5/q1/t5/tc rc0 BinOp-left-drop DIFFERENT + q4 rc139);
  refuse-multi-slot coro misfire (funcs/26 rc1
  `coro_refuse_multi_slot` + generator shapes) and the
  print-separator/`_slit` rc0 family (funcs/41 32 diff lines,
  funcs/43 87; extended 135/1862rc1/464/72/312, all DIFFERENT)
  (`f6eb5c681` a20n620); subscriptable/unpack remainders remain
  in the same a20n542 compiled-output scope, including the
  `_async_value_api` truthiness site at `module_gen.py:8594-8595`
  (byte-identical at HEAD, on the n542 tip and on master,
  re-verified pre-decision; its queued fix is not a commit on
  any ref checked). The compiled-output doc
  the fresh-operand free census (commit history, 2026-12-08) has 0
  commits in `ca1272479..master` and in `dc2381982..master` — no
  successor verdict has been recorded on master since the RED
  fixed5 verdict at its pre-wall base. The a20n619/a20n620 gb30
  rc0 builds do not satisfy the binary clause: they link, and
  their probes are RED verbatim on the families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `0376beb11`) shows
no NEW a20n542 commit beyond `dc2381982`, no `_eci` presence fix
and no DBG53 on any ref checked, and an empty relevant-file diff
since the a20n619/a20n620 master-tree builds, so a build now
would only re-measure a20n620's RED (rc0-linked probes DIFFERENT:
funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43 print-
separator/`_slit` rc0) and a20n619's corpus RED (BinOp-left-drop
rc0 + q4 rc139). No `--no-cache` used anywhere this round and
no cas.py bug is proven or claimed. No shape is claimed
`identical` on a binary from this base; no child doc was edited
(stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n657
sequence above only in that its step 1 remains the gate):

1. The remaining binary walls cleared in successor a20n542's
   compiled-output scope with a corpus-probe verdict recorded on
   a master tree: the `_eci` BinOp presence fix and the
   multi-slot coro fix committed (not sibling-working-tree only),
   BinOp-left-drop and q4 cleared, the print-separator/`_slit`
   family and subscriptable/unpack remainders cleared (including
   the `module_gen.py:8594-8595` `_async_value_api` site; the
   emit_loops part of the old step 1 is DONE: `dc2381982` landed,
   gb30 rc0 measured twice). The a20n619/a20n620 rc0-linked but
   probes-RED verdicts do not satisfy this step.
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `b92cf394a` + reference
half fresh + wall ancestry landed; binary clause blocked by the
remaining BinOp/q4/coro-refuse/print-separator/subscriptable
walls in a20n542 scope, emit_loops cleared). This doc is NOT
deleted: the SPLIT line still names part2, part4 and part7 (leaf
part7-part1-part1 live), and programmes A-D remain.

## Status 2026-12-15 (a20n675 census vs HEAD `fb6ce8bc0`): every SPLIT child re-verified; umbrella stays

Branch `work/a20n675-gir-selfhost-worklist`, at `fb6ce8bc0`
(`git rev-list --left-right --count HEAD...master` = 0/0 at round
start; HEAD == master). No production code touched. Census method,
fresh this round: `find bugs -name 'GIR_selfhost_worklist*.md'` plus
`git merge-base --is-ancestor <closing> HEAD` for every closing
commit below (all verified ancestors of HEAD). `find bugs` shows
exactly seven such docs, all under `bugs/focus/`: this umbrella,
part2, part2-part2, part2-part4, part2-part4-part3, part4, and
part7-part1-part1. Fleet-green `3169f082c` also verified ancestor.
This refreshes the a20n662 census at `59b6825b0` and finds it
unchanged apart from the a20n672 stage2, a20n673 part4 and a20n674
part7-part1-part1 Status rounds landed in between (all ancestors
of HEAD, via their land commits).

| SPLIT child | doc at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2 | present (`...-part2.md`) | its own SPLIT records part1 `8bf0e85cf` (yes) and part3 `0fc68eebc` (yes) | stays until part2-part2 and part2-part4 close (binary half owed there) |
| part2-part2 (via part2) | present | children `51a2237de`, `5415aa2cf` (yes/yes); its own SPLIT reads none-open, both child docs deleted | sibling-owned (a20n469 tail, refreshed a20n509): its own deletion/binary half still owed; blocked by the standing walls (see addendum) |
| part2-part4 (via part2) | present | its SPLIT records part1 `ccde47e27` (yes), part2 `51467edc4` (yes) | parent; stays until part2-part4-part3 closes |
| part2-part4-part3 (via part2-part4) | present | children `f78847ec6`, `a1de23823` (yes/yes); its own SPLIT reads none-open | sibling-owned (a20n472 tail, refreshed a20n505/506): deletion owed there once the walls clear |
| part3 | ABSENT (no `...-part3.md` anywhere under `bugs/`; the only `*part3*` GIR doc is part2-part4-part3 above) | `273c9e9e8` (yes) retired the refusal-half doc (params/41) | FULL-closed for the refusal half; the compile half is programme A recorded in this file, not a SPLIT doc |
| part4 | present (`...-part4.md`) | every descendant closed: part1 `71dac765a`, part2 `a8f8df18b`, part3 `278a1f8bf`, part3-part3 `eeb3582ba`, part4-part4 (its SPLIT child) `5b145633b`, part5 `8192ee09e` (all yes); zero `part4-part*` docs remain | stays: its own binary verdict at this base still owed (a20n673 partial; walls first) |
| part6 | ABSENT | `a27cfa1e8` (yes), land `f241b5602` (yes) | FULL-closed a20n441 (`strings/10` identical) |
| part7 | ABSENT root; leaf present | root chain close `79b0f1a35` (yes) deleted six docs; reopen `c4dcaaedf` (yes) re-filed the narrow remainder as part7-part1-part1 (present) | root closed for its original acceptance (funcs/26/41/42/43 identical), but the family is NOT empty: part7-part1-part1's self-hosted verdict is still owed there (refreshed a20n674: the erased-None walls stand in a20n542 scope). Token kept to name the family; umbrella stays |
| part9 | ABSENT | `e8cda04ca` (yes), land `36559e0f4` (yes) | FULL-closed a20n444 (`funcs/32` + `params/21` identical) |

Already-dropped context, re-verified ancestors and absent at HEAD:
part1 `a9bb69e2e`, part5 `297fe2535`, part8 `0ff8cd40a`, part10
`787a08517`.

Done-when (unchanged): delete this file only when the SPLIT line is
empty AND every programme above (A-D at the a20n05/a20n365 entries)
is met. It is not empty: part2 (incl. part2-part2/part2-part4/
part2-part4-part3), part4 and the part7-part1-part1 leaf are all
present, and programmes A-D remain. Reference-half verification,
the wall ancestry re-check and the build decision follow in the
addendum to this entry; no child doc was edited by this lane
(stay-in-stem).

Walls ancestry-checked FIRST this round (read-only git on refs
only; the a20n542 tree and its processes were never touched,
waited on, or killed): the a20n542 successor tip is now
`1d3fba2a5` ("compiled-binary: erased-None decline tests at three
loci (BinOp fold, refuse pass, tsolve mul_of)", parent
`dc2381982`, touching only `mojo/middle/comptime.py`,
`mojo/middle/coro.py` and `mojo/tsolve/solve.py`, +46/-8). It is
NOT an ancestor of master or of HEAD (both `merge-base
--is-ancestor` rc1); the a20n542 branch tip IS `1d3fba2a5`
exactly, 0 commits beyond it (`1d3fba2a5..<branch>` empty), 1
unique commit vs master (`master...<branch>` = 401/1), and no
other local branch head contains it. No NEW commit beyond
`1d3fba2a5` exists on any ref checked, and no successor of it is
an ancestor of master, so the parent's landing of it (awaiting
n542's build7 round: the subscript `_aapi` truthiness fix is
in-tree awaiting build7, then `test_gimple` + `compile_stdlib`
+ recount + doc Status on that lane) has not happened at this
measure. On master/HEAD every erased-None locus that commit
would fix still reads in the old form (re-verified in the
addendum): `_eci` Ident arm `bindings.get(node.name)`
(`mojo/middle/comptime.py:2237`), coro refuse pass
`callee is not None` (`mojo/middle/coro.py:1736`, `:1744`) and
tsolve `rep is not None` (`mojo/tsolve/solve.py:352`, `:356`).
emit_loops x13 stays CLEARED: `dc2381982` is an ancestor of
master via `abf8ed030` (both verified); master's later
`emit_loops.py` touch `b78cb6562` is the unrelated proven-int
fold ("scope plain-int is-None fold to proven ints"), not the
`_gen_for_list` pin. `_mojo_dup` `f08fd5e7d` and
`_fwg_children` `1bc63a1c6` are ancestors (both verified). The
remaining walls therefore stand on master pending the
addendum's pre-decision re-check; no gb30 build is justified
while they do (see addendum).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits (539 `bugs/`-prefixed across 130
files, 90 bare across 46 files, all at or below baseline);
re-run after this census before committing it and after the
addendum.

### Addendum 2026-12-15 (a20n675): reference half fresh 16/16 + params/41 split; successor `1d3fba2a5` unlanded, remaining binary walls stand on master — no gb30 burned, doc stays

Reference half fresh at base `fb6ce8bc0` (master at round start
and at the pre-decision re-check; code identical at the census
commit `bfd44b7af`, which touches only this doc), each under
`tools/memslot.py --gb 8 --minutes 60`:

- `tools/pydiff.py` over the 16 programs the a20n05/a20n365/a20n477/
  a20n512/a20n517/a20n523/a20n528/a20n533/a20n538/a20n587/a20n592/
  a20n600/a20n607/a20n612/a20n616/a20n624/a20n628/a20n634/a20n639/
  a20n644/a20n652/a20n657/a20n662 rounds named (strings/17, 19, 20,
  18, 10, 32; funcs/26, 28, 32, 41, 42; params/21, 30, 33;
  containers/34; flow/14): `16 programs: OK 16`, exit 0, peak 2.2 GB
  (label `a20n675-pydiff16`). So none of the top-of-file bullets
  reproduce reference-side; their self-hosted halves remain owed.
- params/41 split by entry point, both fresh: `tools/pydiff.py`
  prints `1 programs: OK 1`, exit 0, peak 0.2 GB (label
  `a20n675-params41-pydiff`), while
  `test_params41_reference_refusal.py` PASSes its refusal pin
  ("reference refuses params/41 with the companion-check refusal
  and writes no .ci"), exit 0, peak 0.0 GB (label
  `a20n675-params41-refusal`). Programme A is unchanged.
- Programmes A-C loci re-grepped at this base, all still unlanded:
  A — `_refuse_dropped_companion` defined at `gimple_codegen.py:8882`
  (called `:8827`/`:8872`), `_default_is_faithful_literal`
  (`mojo/middle/coro.py:3211`), `_unrepresentable_kwonly`
  (`coro.py:3262`). B — `_intu_local_copy_structs` still MIXED and
  undeclared (reader default `()` at `emit_methods.py:4021`,
  default `None` at `elab_intu.py:5114`, zero hits in
  `gimple_codegen.py`). C — no `_selfhost_gen_self_param_ctype` in
  `mojo/middle/resolve_shared.py` (grep rc1),
  `b-scan-seeding.patch` still at the tree root, and the
  `cpp_core.py` dict-get word slots still live
  (`_cpp_generator_var_api` reads at `:1157`/`:2958`/`:7570`,
  `gen._generator_api.get` `:3348`, `gen._generator_home_api.get`
  `:3371`, `_cpp_tagged_next_api` defined `:4054`). D — strings/32,
  flow/14, params/33 are in the OK-16 set above.

Walls ancestry-checked FIRST this round (census entry above) and
re-checked immediately before the build decision on the same
master `fb6ce8bc0` (master did not advance during this round;
HEAD here is the census commit `bfd44b7af` on `fb6ce8bc0`, so
`HEAD...master` = 1/0). Read-only git on refs only this round:
the a20n542 tree and its processes were never touched, waited
on, or killed.

- n542 successor `1d3fba2a5` NOT landed: not an ancestor of
  master (rc1, re-verified pre-decision), the branch tip IS
  `1d3fba2a5` exactly with 0 commits beyond it and 1 unique
  commit vs master (`master...<branch>` = 401/1); no other local
  branch contains it, and there are 0 commits in
  `fb6ce8bc0..master` over the loci files because master did not
  move. Its parent is `dc2381982` (emit_loops, landed), so the
  follow-ons beyond `0eb929bdb` are exactly `dc2381982` +
  `1d3fba2a5`. The commit touches only
  `mojo/middle/comptime.py`, `mojo/middle/coro.py` and
  `mojo/tsolve/solve.py` (+46/-8): the three erased-None decline
  loci its message names (BinOp fold q1/t5 via `_eci` presence
  plus flagged `eval_const_bool_state`; refuse pass x104 via
  truthiness at both coro raise sites; tsolve q4 via truthiness
  at both `rep` tests), which that lane measured `identical` on
  its own build6 binary. That is a sibling-tree verdict, not a
  master-tree one, and the parent lands it only when n542's
  build7 round completes (the subscript `_aapi` truthiness fix
  in-tree awaiting build7, then `test_gimple` + `compile_stdlib`
  + recount + doc Status on that lane). Until then its three
  loci stand on master in the old form, re-verified
  pre-decision: `_eci` Ident arm `bindings.get(node.name)`
  (`mojo/middle/comptime.py:2237`), coro `callee is not None`
  (`mojo/middle/coro.py:1736`, `:1744`), tsolve `rep is not
  None` (`mojo/tsolve/solve.py:352`, `:356`); the
  `1d3fba2a5..master` diff over those three files re-adds exactly
  those old forms (5 hits) and nothing else at those loci.
- emit_loops x13 wall CLEARED (unchanged since a20n662):
  `dc2381982` is an ancestor of master via `abf8ed030` (both
  verified this round); master's later `emit_loops.py` touch
  `b78cb6562` is the unrelated proven-int fold, discriminated in
  the census entry. The build wall itself no longer blocks this
  umbrella.
- Remaining binary walls STAND on master: the three
  erased-None loci above (BinOp-left-drop rc0 / q4 rc139 corpus
  RED at `549558cf5` a20n619; coro refuse-multi-slot funcs/26 rc1
  at `f6eb5c681` a20n620), the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT at a20n620; the `1d3fba2a5..master` diff
  over `emit_calls.py`/`emit_exprs.py`/`module_gen.py` carries 0
  `_slit` hits, so no print-separator fix has landed either),
  and subscriptable/unpack remainders including the
  `_async_value_api` truthiness site at
  `module_gen.py:8594-8595` (`_aapi = _async_value_api(...)` /
  `if _aapi is not None:`), byte-identical on master/HEAD and
  untouched by `1d3fba2a5` (that fix is the sibling in-tree edit
  awaiting build7, not a commit on any ref checked). The
  a20n619/a20n620 gb30 rc0 builds do not satisfy the binary
  clause: they link, and their probes are RED verbatim on the
  families above.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an ancestor
  of master (verified this round).
- `_fwg_children` LANDED, as briefed: locus1 `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned — explicitly justified:
the pre-decision re-check (above, vs master `fb6ce8bc0`, which
did not advance) shows the successor `1d3fba2a5` still unlanded
with its three erased-None loci in the old form on master, the
subscript `_aapi` fix still sibling-in-tree only, and 0 `_slit`
hits in the relevant diff, so the tree is unchanged at the loci
since the a20n620/a20n619 master-tree builds and a build now
would only re-measure a20n620's RED (rc0-linked probes
DIFFERENT: funcs/26 rc1 `coro_refuse_multi_slot`, funcs/41/43
print-separator/`_slit` rc0) and a20n619's corpus RED
(BinOp-left-drop rc0 + q4 rc139). It cannot yield an
`identical` umbrella probe while those loci stand. No
`--no-cache` used anywhere this round and no cas.py bug is
proven or claimed. No shape is claimed `identical` on a binary
from this base; no child doc was edited (stay-in-stem).

Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
before this round's edits and after the census commit (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files, all
at or below baseline); re-run after this addendum before
committing it. No production code touched; no stdlib/
`test_gimple` delta owed or claimed.

Exact closing sequence once the walls clear (re-check ancestry
against the then-master first; this supersedes the a20n662
sequence above only in that its step 1 now names the landed
successor explicitly):

1. Successor `1d3fba2a5` (or a successor of it) landed on master
   by the parent after n542's build7 round (subscript `_aapi`
   truthiness fix committed, `test_gimple` + `compile_stdlib`
   green, recount + doc Status on that lane), AND the
   print-separator/`_slit` family and the remaining
   subscriptable/unpack remainders cleared, with a corpus-probe
   verdict recorded on a master tree (its build6 `identical`
   verdict is sibling-tree only and does not satisfy this step;
   the emit_loops part of the old step 1 is DONE: `dc2381982`
   landed, gb30 rc0 measured twice).
2. Re-run the reference half (pydiff 16/16 OK above; params/41
   split unchanged) to confirm it is unchanged.
3. One sole gb30 fleet-form build from that tree, absolute out
   dir, no nested memcap / sibling / CAS binary, no
   `--no-cache`:
   `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`;
   the binary must appear at `<abs-out>/mojo_selfhost`.
4. Umbrella probes on that binary: every live part's proving
   test with `SELFHOST_OUT` set (part2, part4, the
   part7-part1-part1 leaf, and the part2-part2 /
   part2-part4-part3 tails per their own docs); record each
   verdict on its own part doc and delete a part doc only on an
   observed `identical`.
5. Then programmes A-D above (A flips
   `test_params41_reference_refusal.py` to a compile-success pin;
   B and C each owe stdlib compile per group; D by `.ci` diff).
6. Only when the SPLIT line is empty AND Done-when is met,
   delete this file in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

Verdict this round: **partial** (census `bfd44b7af` + reference
half fresh + wall ancestry landed; binary clause blocked by the
unlanded successor's three erased-None loci, the
print-separator/`_slit` family and the subscriptable/unpack
remainders in a20n542 scope, emit_loops cleared). This doc is
NOT deleted: the SPLIT line still names part2, part4 and part7
(leaf part7-part1-part1 live), and programmes A-D remain.
