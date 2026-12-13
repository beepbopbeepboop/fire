SPLIT: GIR_selfhost_worklist-part1, GIR_selfhost_worklist-part2, GIR_selfhost_worklist-part3, GIR_selfhost_worklist-part4, GIR_selfhost_worklist-part5, GIR_selfhost_worklist-part6, GIR_selfhost_worklist-part7, GIR_selfhost_worklist-part8, GIR_selfhost_worklist-part9, GIR_selfhost_worklist-part10

# GIR self-hosted compiler: per-program worklist

One line per failing class. Fix one, check it, delete the line. Delete this file when empty.
Context: `GIR_selfhost_compiled_output_diverges.md`. Harness: `/tmp/gcdev/prog/cmp_one.sh`
(MOJOC=binary), corpus `tools/pydiff_corpus`, 293 programs.
Measured with mojoc77 (HEAD, 2026-12-12): 267 SAME, 25 DIFF, 1 crash of 293 (mojoc76 246/46/1; mojoc75 228/64/1; mojoc51 before master's large merge 232/60/1). The only crash is params/41, which BOTH engines refuse alike (needs the `_mojo_dflt_` cell feature, patches/c4.md) — not a divergence. Second bootstrap (tools/bootstrap_dylib.py): 93/93 dylibs build, stage-A link ~24 min; stage A's python-level exceptions inside the compiled compiler were removed by the typed-read fixes, the remaining stage-A divergences are output diffs (re-measure with `python3 tools/bootstrap_dylib.py use`). [mojoc79: 276 SAME, no regressions vs mojoc77; full self-hosted --dump-full now reaches import compilation and dies in exprtypes._gmi_nested_struct_defs (list read of boxed element) while compiling fire_compiler] [mojoc104 (after upstream churn broke self-host to 0 SAME): 276 SAME of 293; 3 baseline programs strings/32, flow/14, params/33 still DIFF; see /tmp/gcdev/patches/stab.md]

Open crashes:
- containers/34 segfault (`mojo_set_sorted(NULL)` in typed except; descendant-list fix landed in source, still crashes: re-trace on mojoc31).
- funcs/28 `object is not subscriptable`: `arg_pairs: list` annotation landed, still crashes; next suspect the one-pair path in `lower_call_args`.
- params/41: refused by the Python reference too (mutable kw-only default on a generator); not a self-host bug, needs the `_mojo_dflt_` cell design in /tmp/gcdev/patches/c4.md.

Open, untraced (agent notes in /tmp/gcdev/patches/*.md):
- repr of containers holding None/bool use the generic `_mojo_repr_list` instead of `mojo_repr_list_kinds` (`_RuntimeKinded` list-subclass tag lost compiled): strings/17, strings/19, strings/20.
- `repr("\x00")` prints `''` (a `'\x00'` literal compiles to an empty C string): strings/18.
- `!a` conversion dropped on a literal f-string: strings/10.
- keyword-argument packing for bare-statement calls: funcs/26; `*extra` slot padded with 0: params/30.
- untyped `acc` parameter gets int64_t: funcs/32, params/21.
- mojoc intermittently segfaults in gen_module_impl on trivial programs, and always when the program sits in the binary's cwd.

Systemic finding (2026-12-10, do not retry blindly): ~150 GimpleGen attributes are assigned OUTSIDE `__init__` and read as `getattr(gen, '_x', default)`. A direct read `gen._x` after a dynamic store works self-hosted, but `getattr(gen, '_x', default)` on an attribute `__init__` never declares returned the default (this hid `_local_top_level_func_stmt_ids`, fixed by declaring it). Declaring ALL of them as `= None` crashed the compiled compiler at startup (`object is not iterable` in gen_module: readers with a non-None default such as `()` now got the erased None). Do it per attribute, matching each reader's default, with a stdlib compile and a self-host rebuild per small group. Candidates: /tmp/gcdev/attr_plan.json (108 None-only, 24 MIXED, 18 SAME); `_intu_local_copy_structs` is MIXED (readers pass `()` and `None`) and broke compile_stdlib when declared as None.

Master-tip self-host build break (2026-12-11): after master absorbed other lanes' typing work, `python3 fire.py build fire.py` refuses several modules with "a name bound to a container or pointer value ... also bound to a tagged generator word" (a parameter or local rebound to a different kind). Fixed on this branch: `cpp_core._cpp_literal_slot_ctype`, `_cpp_lower_posix_idioms`, the async-with protocol slots, `emit_calls._cont_arg` holders. STILL REFUSED at the last build (mojoc56): `myinterpreter.py` — `'args'` (MojoList *) and `'value'` (_AutoStubValue *) rebound in some function (find with `grep -a "ERROR: compiling" build log`; candidates for `args`: eval_CallExpr/invoke at the `args = _mojo_builtin_args(...)` rebind). Last good measurement is mojoc51 (232 SAME); no new measurement is possible until these refusals are cleared.

Scan/emission agreement for `gen`/`self` params exposes more of the same class (2026-12-11): seeding the scan's unannotated `gen`/`self` first params from `_selfhost_gen_self_param_ctype` (`resolve_shared._infer_return_elem_type` + `_infer_local_var_types_core`; patch preserved at tree root `b-scan-seeding.patch`, NOT landed) makes the scan type receivers `GimpleGen *` as emission does — but in a monolith build it then refuses `cpp_core` (bisected: with seeding, 2 refusals and the module dropped from `fire.ci`; without, clean). Mechanism: dict-get bindings off `gen` (`gen._generator_api.get(...)` cpp_core.py:2792, `getattr(gen, '_cpp_generator_var_api', {}).get(...)` :1060/:2441/:6734, `_generator_home_api.get` :2815/:13145, and `_cpp_tagged_next_api`'s triple-bound `api` :3481-3485) scan-type `MojoDict *` instead of the int64 word the slot historically carried, and the tagged-word store refusal (emit_stmts) fires. Cure per the landed pattern above (`_star: int = -1` slots, no-rebind helpers): annotate the word-slot locals `: int` or split names per binding; instance count unenumerated (the compile aborts at the first). Land the seeding together with those cures. (The `-Wint-conversion` build break that prompted this investigation is fixed without it: the frozen GimpleGen sigs now agree with the definitions — `emit_funcs._sgfs_inferred_ret` presence seeding plus word-annotation preference, and the `GimpleGen._get_fn_body -> list` annotation; gcc-verified.)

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
type-solver parameter adoption behind `FIRE_TSOLVE_PARAMS=1`, default off). Type solver status: bugs/hard/GIR_type_solver.md stays.
