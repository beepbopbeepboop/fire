SPLIT: GIR_selfhost_worklist-part1, GIR_selfhost_worklist-part2, GIR_selfhost_worklist-part3, GIR_selfhost_worklist-part4, GIR_selfhost_worklist-part5, GIR_selfhost_worklist-part6, GIR_selfhost_worklist-part7, GIR_selfhost_worklist-part8, GIR_selfhost_worklist-part9, GIR_selfhost_worklist-part10

# GIR self-hosted compiler: per-program worklist

One line per failing class. Fix one, check it, delete the line. Delete this file when empty.
Context: `GIR_selfhost_compiled_output_diverges.md`. Harness: `/tmp/gcdev/prog/cmp_one.sh`
(MOJOC=binary), corpus `tools/pydiff_corpus`, 293 programs.
Measured with mojoc69 (HEAD, 2026-12-11, after merging master's large GIR changes): 174 SAME, 112 DIFF, 7 crashes of 293 (mojoc51 before that merge was 232/60/1; mojoc68 right after it 126 SAME, 97 crashes). Recovered since the merge: gcc prototype conflicts (annotate returns of cross-module callees; pass defaults positionally), `ownership_check._check_stmt` typed tuple read, `_reset_func` now clears `_literal_arg_nodes` (stale temp names mis-boxed `"for"` varargs). Open: 112 DIFF (funcs 24, containers 23, params 18, flow 16, min 12, classes 11, strings 8), mostly `_tN` temp drift — e.g. classes/03: the CPython path emits `mojo_box_none()` twice for `self.session = None` (an extra `_t3`), the compiled binary once — and crashes flow/22, min/fs_pct, strings/11, strings/12 (IndexError), flow/33, params/30 (segv), params/41 (needs `_mojo_dflt_` cell, patches/c4.md).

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
