# GIR self-host worklist part 2 part 2: the list-literal spread arm of `lower_call_args`

Split from `GIR_selfhost_worklist-part2` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`, and the one-pair path of `lower_call_args` is the named suspect.
Its spread arms are tuple-slots (part 3), list/tuple-literal (this part) and unknown-arity (part 1);
the `**` family is part 4. This part takes the list-LITERAL spread arm,
`mojo/backend_gimple/emit_calls.py:13184-13193`, which expands `f(*[1, 2])` into one pair per
element.

The other arms are separate parts and must not be touched here:
`GIR_selfhost_worklist-part2-part1.md` (unknown-arity `*x`, `emit_calls.py:13197`),
`GIR_selfhost_worklist-part2-part3.md` (tuple-slot spreads, `emit_calls.py:13168-13175`), and
`GIR_selfhost_worklist-part2-part4.md` (the `**dict` binder, `emit_calls.py:331`).

## Goal

Make `funcs/28`'s list-literal spread calls compile and run under the self-hosted compiler with
CPython's stdout and exit code: `add3(*[1], *[2, 3])` (two literal spreads in one call),
`add3(*[n, n + 1, n + 2])` (elements from variables), and `print(*[1, 2, 3])`.

The same arm also covers a METHOD callee's list-literal spread (`"-".join(*[["a", "b"]])`,
`xs.append(*[2])`): it is the same static expansion, but the method lowerings consume the argument
nodes directly and never see the free-function expansion. Round 8 fixed and measured that half (see
its Status); a runtime-arity spread on a method (`"-".join(*xs)`) is part 1's arm, not this one.

## Measured (2026-12-10, this worktree)

- The reference path is correct and is the oracle: all three shapes are `SAME` under
  `python3 fire.py run` against `python3`, and `funcs/28` itself exits 0 with CPython's output.
- The arm lowers each literal element into its own pair (`emit_calls.py:13188-13192`), so
  `arg_pairs` has one entry per ELEMENT, not one per source argument
  (`add3(*[1], *[2, 3])` is 3 pairs for 2 source arguments).
- The value-consuming consumer `_expand_sole_spread_into_fixed_slots` only packs and expands when
  `len(arg_pairs) == len(node.args)` (`emit_calls.py:13283`). That is FALSE for these shapes, so
  the packing is skipped and the expanded pairs go to `_lower_named_call`'s ordinary
  positional binding. The one-pair packing is therefore not what these calls exercise — if one of
  them fails on the binary, the cause is what the ordinary path does with an element pair.
- There is no self-hosted binary in this worktree; building one is ~15 min / ~10 GB
  (`tools/selfhost_probe.py`), an integrator job for a light worker.
- The worklist measured the crash on mojoc43; this worktree cannot re-measure it, so which arm
  fails is still unconfirmed.

## Acceptance

- The three shapes above are OK under the self-hosted binary (probe verdict OK, exit 0, CPython's
  output), and `funcs/28` is OK once parts 1, 3 and 4 also cover their arms.
- The doc records which of the three places the failure is in — the per-element expansion, the
  `len(arg_pairs) == _nargs` guard that skips the packing, or the ordinary positional binding —
  measured on the binary, not inferred.
- Reference behaviour is unchanged: the three shapes still print CPython's output under
  `fire.py run`.

## Done when

Test `test_gir_selfhost_worklist_part2_part2.py` (in the tree since 2026-12-11). It writes the three
shape programs into a scratch directory and asserts `python3 fire.py run` on each equals CPython on
the same file (with a trailing `main()` call). It then runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> <prog1> <prog2> <prog3>` and asserts exit 0 (every
verdict `identical`). It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py

The reference half passes now. The self-hosted half needs the binary, whose ~15-minute build is the
integrator's, exactly as for `test_selfhost.py`. Note the probe compares `--dump-full` output, not the
program's run output (see Status 2026-12-11).

## Status (2026-12-22, round 13, rescue): method-callee family LANDED on master; 13 programs still red

**Verdict first.** Master deleted this doc in `aef232dde` ("acceptance tests PASS on the flipped
tree"), but the pin test `test_gir_spread_static_literal_args.py` (the branch's, copied here) FAILS on
that master: 21 failing cases (18 FAIL + 3 ERROR), measured in a `git archive` snapshot of
`aef232dde`. The deleted doc was premature; the work was outstanding, so the doc is restored.

**The branch alone cannot run the test** (`emit_infra.py` imports `is_none_literal_expr`, which the
merge base `c8f1eee7c` does not have). The branch's net change, `c8f1eee7c..3b3b5bee2`, does NOT
apply to master cleanly: 65 hunks conflict in `emit_calls.py`, `emit_infra.py`, `emit_methods.py`,
`emit_stmts.py`, `module_gen.py`, because master has 558 commits on those files since the base. So
this round did not replay the branch: it reset to master, took the branch's net change as a
reference only, and fixed the root cause directly on master's code. Old branch tip: `3b3b5bee2` (16 commits, reachable by SHA).

**Landed (this round):** the container-method leaves now expand a static `*` spread before lowering.
- `mojo/middle/calls_shared.py`: `expand_static_star_call_args` (+ `_static_star_elements`), the one
  implementation, AST analysis only.
- `mojo/backend_gimple/emit_methods.py`: `args = expand_static_star_call_args(args)` at the top of
  `_lower_dict_method`, `_lower_list_method`, `_lower_set_method`, `_lower_str_method`,
  `_lower_bytes_method`, `_lower_memoryview_method`. Every method-call entry (direct,
  bound-method value, struct method) reaches these leaves, so one leaf edit covers all callers.

**Measured after the landing** (`python3 tools/memslot.py --gb 8 -- python3 test_gir_spread_static_literal_args.py`,
ran 3 tests in 65 s): 13 FAIL, 0 ERROR. The eight `method_callee_*` programs now match CPython
(join, join-variable, join-in-fstring, split, replace, list append, list extend, dict get; on master
those were 3 ERROR + 5 FAIL). Not yet covered, in four groups:

1. **Parameter-evidence collectors ignore the spread's elements** (typed `int` from the spread node):
   `method_float_spread` (`o.m(*[1.5, 2.5])` prints `3` for `4.0`), `method_tagged_spread`
   (`o.m(*[True, None])` prints `1 0` for `True None`), `self_method_float_spread`,
   `ctor_float_spread`, `ctor_tagged_spread`. The branch's fix: the collectors read the spread's
   ELEMENTS (`d21de27a6`). Next step: find master's evidence collectors for a `MemberExpr` callee
   and the same-module constructor, and apply `expand_static_star_call_args` before reading
   `node.args` there.
2. **Imported callees**: `imported_tagged_literals` (`[1, 2]` vs `3`, a `*args`-style callee reading
   the spread as one argument), `imported_str_element_evidence` (`['c','b','a']` prints as pointer
   ints), `imported_ctor_float_spread`, `imported_ctor_tagged_spread`. These go through the
   cross-module path; the branch's notes say the struct-ctor splat must stay intact for
   `_bind_call_with_star_splat`, so the expansion must sit AFTER constructor dispatch.
3. **Bound-method VALUE with a spread argument** (`method_bound_var_spread`,
   `method_bound_var_two_spreads`, `maybe_bound_method_var_spread`: `[5, 2]` vs `7`, `[1, 2, 3, ...]`
   vs `321`): the call through `_lower_builtin_bound_method_call` / a user bound-method value does
   not go through the leaves for user methods. Needs the same one-line expansion at the user-method
   bound-value call site.
4. **Free-function `**kw` callee** (`literal_into_kwargs_callee`: `f(*[1, 2])` into
   `def f(a, b=7, **kw)` prints `1 2 None` for `1 2 {}`): the kwargs slot is not packed as an empty
   dict when the spread fills the positionals. Not a method issue; the free-function packer
   (`_expand_sole_spread_into_fixed_slots`, `emit_calls.py`) is the place to look.

**Carried bug docs (unverified against master, filed by earlier rounds of this branch):**
the class-name evidence fix (commit "CODEGEN: a bare class name resolves as a method's owning struct for param evidence"),
a double element in a `*` spread through a lambda value (`f(*[1.5, 2.5])` crashed at run
time; fixed 2026-12-22 by the commit "CODEGEN: a double through an untyped lambda is a box
word", pinned by `test_codegen_fnptr_spread_double.py`; its doc was deleted with the fix),
the method/constructor arity TypeError (ordinary constructor calls, fixed by `test_gir_call_arity_binding.py`),
the runtime-spread `print` bug (`print(*xs)` printed the list repr instead of
the elements; fixed 2026-12-22, `_gen_print`'s `_emit_runtime_spread`, pinned
by `test_gir_print_runtime_spread.py`; its doc was deleted with the fix),
`SUITE_gen_module_impl_over_line_ratchet.md` (the value-position `print` bug was fixed on
`work/bug-codegen-print-value-position-loses-a-2`; see `test_gir_print_value_position.py`).
Check each against master before working it. (An imported-float-param-
evidence doc was on this list too; it is FIXED — 2026-12-22, free functions
and imported methods, whole-program and per-file — and was deleted with the
fix.)
`CODEGEN_closure_float_param_evidence` was carried here too; it is FIXED as of 2026-12-22 and its doc is deleted.

**Not run this round:** `compile_stdlib.py` / `build_stdlib_dylib.py` (owed by the integrator: the
method-leaf change is in `mojo/backend_gimple`, so the compiled path needs the stdlib compile).
The pin test is the only quick test run.

## Status (2026-12-12, round 12): re-verified against current master on the merged tree — pin test, reference half and the `**` family all pass; the branch alone is not importable (pre-existing artifact of the merge-based workflow, NOT a bug to fix)

No code changed. Master moved on after round 11 (the `gir-perf2` merge, the
type()/len() runtime-kinded work in de5236d54/f5f27a09a, more), so this round
re-measured the merge and re-ran the quick tests on the tree the integrator
actually lands: a scratch merged tree (built from `git merge-tree master HEAD`
with the 6 conflict hunks resolved by taking the branch side — the round 11
merge note, re-verified hunk by hunk). Every run under `tools/memslot.py --gb
8`.

- The merge STILL leaves exactly 6 conflict hunks (emit_calls 2, emit_infra 1,
  emit_stmts 1, module_gen 2). Master's post-round-11 commits that touch these
  files (de5236d54, f5f27a09a) edit emit_calls.py:7690-8179 and
  emit_infra.py:12653-12662 — none of the 6 conflict regions (emit_calls
  ~13676/~13986, emit_infra ~6955, emit_stmts ~7476, module_gen ~24594/~26303).
  Take the branch side in all six, exactly as round 11 verified.
- `test_gir_spread_static_literal_args.py` on the merged tree: OK — 3 tests,
  87.6 s, peak 0.3 GB.
- Done-when reference half (`reference_check`, `fire.py run` == CPython on the
  three shapes): PASS.
- `test_dict_spread_method_call.py` (the `**` family, `fire run` + `fire
  --jit`): 12/12, peak 0.4 GB — the `_has_star` bail removal did not regress
  it.

The branch alone is NOT importable, and this round pinned the exact cause
(pre-existing since the round 11 adaptation, not new): that adaptation copied
master's emit-side content, which references four names master added AFTER this
branch's merge base — `is_none_literal_expr` (exprtypes, d6c9a9042),
`is_sys_audit_call` (calls_shared, 0ea10c7aa), `eval_const_int_flagged`
(comptime, 25ee77029), and the `GimpleGen._selfhost_gimplegen_loaded` init
(gimple_codegen, 17ed53611). The branch's copies of those four files sit at the
merge base, so `import mojo.backend_gimple.emit_calls` fails standalone
(ImportError; past it, AttributeError on `_selfhost_gimplegen_loaded`). The
MERGED tree is consistent — master supplies all four — and is the artifact that
lands; this is this worklist's established pattern (round 11 verified the same
way). Do NOT sync those files onto the branch: mirroring the three small hunks
got the branch importing further but it still fails at runtime on
`_selfhost_gimplegen_loaded`, and syncing gimple_codegen would bloat the branch
diff with master's work for zero merge benefit (at merge time the branch's
untouched copies yield to master's). The experimental syncs were reverted, not
committed.

Verified against master 57d6a01a5; current master (2db751c57) differs only in
bugs/ docs and two test-runner files (tools/suite.py,
test_doc_refs_ratchet_regress.py) — nothing under mojo/ changed — so the
verdict and the merge note hold. Integrator invariant: no master commit since the merge base
touches the 6 conflict regions, so the branch side stays correct; at
integration time re-run `git merge-tree master HEAD` and confirm the hunks are
still those six.

Still open, unchanged in kind: the Done-when test's self-hosted half. The
integrator builds the binary from the landed tree (`python3
tools/selfhost_probe.py build <dir>`, ~15 min / ~10 GB) and runs
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py`; the
per-shape verdict goes here, and this doc is deleted in the commit where that
test passes end to end.

## Status (2026-12-12, round 11): adapted to master's kind-tagged lowering; the module pass is gone; the bound-method-VALUE arm landed

Master grew its own fix for the same root cause this part's round 3 identified
(one source argument expanded into several `(ctype, value)` pairs, breaking the
`node.args` <-> `arg_pairs` 1:1 contract every spread consumer relies on):
`lower_call_arg_pairs` now returns `(pairs, kinds)` and the binder/packer read
the kinds ('pos'/'elem'/'star'/'dstar') instead of re-deriving the spread
shape — `ba43dc910` and the self-host sweep commits built on it. Measured on
master (07630bd1f) with this part's pin test
`test_gir_spread_static_literal_args.py`: the free-function binding shapes
pass there, but 24 of the pinned shapes still differ — the `print` fast path
(`print(*[1, 2, 3])` prints `[1, 2, 3]`), the method-callee leaves
(`"-".join(*[["a", "b"]])` raw pointer, `xs.append(*[2])` nested list,
`d.get(*["k", 0])` crash), the parameter-evidence collectors (`o.m(*[1.5,
2.5])` prints `3`, `C(*[True, None])` prints `1 0`, the imported
ctor/evidence shapes), and the `**`-mixed statement shapes (`label(*["a",
"-"], **{"tail": ""})` raw bytes). The doc's own three shapes on master's
GIMPLE backend: `add3(*[1], *[2, 3])` and `add3(*[n, n + 1, n + 2])` PASS;
`print(*[1, 2, 3])` does not.

Decision (landed this round): the two architectures are CONSOLIDATED, not
maintained in parallel. This branch's module-level AST pass
(`ast_rewriter.expand_static_star_args` + its struct/import name collectors)
is REMOVED — master's kinds lowering is the free-function path's expander
now — and every unique fix is re-applied on top of master's content at the
merge points:

- the one-call expansion (`ast_rewriter.expand_static_star_call_args`, wrapped
  by `emit_calls.expand_static_star_call_args`) stays, applied at the entry
  points that bypass the kinds lowering: `_lower_named_call`, the statement
  path (with the post-expansion binding re-check), `_gen_print`, the struct
  method path, the container-method leaves (`_method_call_args`), and the
  `_pv_*`/`_gmi`/`_gmp`/`_xg` evidence collectors;
- the `**`-only / elem+dstar packing: master's `if not _has_star` bail removed
  (master's list/dict decline stays removed — its own comment explains why);
- `_lower_struct_constructor` splat boxing reads the expanded element nodes;
- module_gen's main-observer walk keeps master's `_spread_slot_nodes` version
  as-is (it already maps literal spreads onto parameters); the contract-round
  and generator-prov loops keep this branch's expansion;
- master's `is_none_literal_expr` rename used where master renamed it;
  fire_compiler.py back to master (the `import_stmt_bound_names` extraction
  served only the removed module pass).

Plus one new fix the merged measurement exposed: the bound-method-VALUE call
paths (`_lower_bound_method_call_value` — shared by `f = o.m; f(...)` and a
call-result value callee — and its branch-joined twin
`_lower_maybe_bound_call`) consumed `node.args` raw: `f = o.m; f(*[1, 2])`
passed the list as one argument (a raw pointer where CPython prints the sum).
They now expand at the top (the fnptr twin routes spreads through
`_lower_fnptr_spread_call` already; a static spread needs no runtime
packing). Two pin cases added for the family
(`method_bound_var_two_spreads`, `maybe_bound_method_var_spread`); both
measured DIFFERENT on master, OK with the change.

Verified on the merged tree (master + this branch — what the integrator
lands), each under `tools/memslot.py --gb 8`:

- `test_gir_spread_static_literal_args.py`: 3 tests OK, 62 s, 0.2 GB (the 24
  shapes that differed on master: 0 differ now).
- `test_gir_selfhost_worklist_part2_part2.py`: reference half PASS (3
  shapes); binary half fails on the unset `SELFHOST_OUT` exactly as designed.
- `test_gir_selfhost_worklist_part2_part1_part2.py` (whole-file compile of
  the adapted emit_calls.py): 3 tests OK, 22 s, 0.6 GB.
- `test_dict_spread_method_call.py`: 12/12 (the `**` family is unaffected by
  the guard removal).
- `test_gimple_mixed_field_names.py`: 0 failures.

Two pre-existing callable-value gaps the probe measured, FILED not fixed
(both identical on master, both outside this arm):
bound-method-value kwargs path (f = o.m; f(1, b=9)) — the keyword
channel was missing from _lower_bound_method_call_value, now fixed via
expansion of `*` spreads in _bound_call_args_partition; and
a double element in a `*` spread through a lambda value (`f(*[1.5, 2.5])` crashed at
run time; fixed by the commit "CODEGEN: a double through an untyped lambda is a box word").

Still open, unchanged in kind: the Done-when test's self-hosted half. The
integrator builds the binary from the landed tree
(`python3 tools/selfhost_probe.py build <dir>`, ~15 min / ~10 GB) and runs
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py`; the
per-shape verdict goes here, and this doc is deleted in the commit where that
test passes end to end. This round changes which lowering the reference
compiler performs (and adds the bound-method-value expansion), so a rebuilt
binary should carry all of it, but the verdict is unmeasured here — the doc
stays until it exists.

Merge note for the integrator: `git merge-tree master HEAD` leaves 6 conflict
hunks (emit_calls 2, emit_infra 1, emit_stmts 1, module_gen 2); each hunk's
branch side is master's content PLUS this branch's fix — take the branch side
in all six (verified hunk by hunk). Master moved twice during this round
(07630bd1f -> ac33bd25e); neither touched the conflicting regions. The
verification above ran on exactly that resolution.

## Status (2026-12-11, round 10): the method-callee shapes the arm reaches are pinned; two non-arm defects filed

No arm change this round: a sweep of the method and callee shapes the literal arm can reach
(reference GIMPLE backend, compile + run vs CPython on the same text) found no further spread
mis-lowering. Measured, all CPython-identical with the spread: a bound method taken into a
variable (`f = o.m; f(*[1, 2])`), `super().m(*[3, 4])`, a `@staticmethod` through an instance
(`o.m(*[1, 2])`), a `*args` method (`o.m(*[1, 2])`), a keyword after the spread
(`o.m(*[1], b=9)`), `f(*[])`, `f(1, *[])`, `f(*[*[1, 2]])`, a lambda call, `*(1, 2)`,
`d.update(*[{"a": 1}])` and `"{}-{}".format(*[1, 2])`.

Those first six method/empty shapes are now PINNED in `test_gir_spread_static_literal_args.py`
(`method_bound_var_spread`, `method_super_spread`, `method_static_via_instance_spread`,
`method_star_args_spread`, `method_kw_after_spread`, `empty_static_spread`). They pass on this
branch (`OK`, 3 tests, 90 s, peak 0.2 GB under `tools/memslot.py --gb 8`); they are coverage, so
a later change to the method-callee expansion cannot silently break them.

Two shapes DIFFER, and both differ with the ORDINARY spelling too, so they are not this arm.
Filed, not fixed:

- the nested-def parameter bug (CODEGEN_closure_float_param_evidence — FIXED 2026-12-22,
  doc deleted with its fix; float half 86d6c0eca, tagged half 776b525a7): an unannotated
  parameter of a def NESTED in a function took `int64_t` and truncated a float argument
  (`g(1.5, 2.5)` printed `3`, CPython `4.0`); the spread spelling was the same. The tagged
  sibling (`g(True, None)` printed `1 0`, CPython `True None`) landed with the same
  mechanism.

Still open, unchanged: the Done-when test's self-hosted half (the integrator's binary build and
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py`). The doc stays until
that verdict exists.

## Status (2026-12-11, round 9): a static spread through the CLASS NAME (`A.m(*[1, 2])`) is expanded

Landed this round (see the commit): `emit_methods._lmc_unbound_class_receiver`, the arm of
`_lower_method_call` for `ClassName.method(args)` (a `@staticmethod`/`@classmethod` reached through
the class), lowers its arguments through `_method_call_args` like every other method path. It
lowered `node.args` raw, so a static spread reached the callee as one argument:
`A.m(*[1, 2])` passed the list `[1, 2]` as the first parameter and printed `[1, 2]` (static) or
`[1, 2] 0` (classmethod) where CPython prints `3` and `1 2`. Measured on the reference GIMPLE
backend before the change: both shapes DIFF; after: both SAME.

Regression cases added to `test_gir_spread_static_literal_args.py`: `static_method_literal_spread`
and `classmethod_literal_spread`. `test_gir_spread_static_literal_args.py` OK, 3 tests, 86 s, peak
0.2 GB (`tools/memslot.py --gb 8`). This is the arm's own method-callee half that round 8 did not
reach: round 8 covered container-method leaves, not user classes.

Still open (unchanged): the Done-when test's self-hosted half (integrator builds the binary and
runs `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py`). The float form
`A.m(*[1.5, 2.5])` through the class is still wrong, but that is the param-evidence gap in
the class-name evidence fix (commit "CODEGEN: a bare class name resolves as a method's owning struct for param evidence"), not this arm.

## Status (2026-12-11, round 8): the literals arm also reaches METHOD callees, where nothing expanded it

Landed this round (see the commit): `emit_methods._method_call_args`, called at the
top of the eight container-method leaf lowerings (`_lower_dict_method`,
`_lower_list_method`, `_lower_set_method`, `_lower_pointer_method`,
`_lower_file_method`, `_lower_str_method`, `_lower_bytes_method`,
`_lower_memoryview_method`). It is the one shared
`ast_rewriter.expand_static_star_call_args` expansion, applied where a method's
arguments are consumed raw.

Why this is part 2 part 2's arm and why it survived round 3: `ast_rewriter`'s
module pass deliberately leaves a `MemberExpr` callee's spread alone (it may be
an imported struct constructor, round 5), and the container-method lowerings
take `node.args` straight to `gen.lower_expr` — they never reach
`lower_call_args` (whose literal arm round 3 deleted) nor
`_lower_named_call`. So the spread NODE itself was lowered as one argument.
`_lower_method_call` is entered for the direct spelling and
`_lower_builtin_bound_method_call` for a bound-method value; both funnel into
these same leaves, so the leaves are the one place that covers every entry. A
struct CONSTRUCTOR never reaches them, so its splat still reaches
`_bind_call_with_star_splat` — the first attempt expanded at the top of
`_lower_method_call` instead and broke `xdefn.C(*[1])` (the imported
constructor's arity TypeError came back as a silent zero-pad, 2 failures in the
regression test), which is exactly why the expansion belongs at the leaves.

Measured on the reference GIMPLE backend (compile + `gcc -fgimple` + run vs
CPython on the same text; the self-hosted binary is still the integrator's):

- 15 of 18 probed method shapes differ without this round's code, 0 with it.
  Before -> after: `"-".join(*[["a", "b"]])` `X\x12'\x05\x01` -> `a-b`;
  `"-".join(*[xs])` raw pointer -> `a-b`; `"-".join` in an f-string raw pointer
  -> `a-b`; `"a-b".split(*["-"])` `['a-b']` -> `['a', 'b']`;
  `"a-b".replace(*["-", "+"])` `0` -> `a+b`; `" x ".strip(*[" "])` ` x ` -> `x`
  (the two-argument spread shape truncated to one); `xs.append(*[2])`
  `[1, [2]]` -> `[1, 2]`; `xs.extend(*[[2, 3]])` `[1, [2, 3]]` -> `[1, 2, 3]`;
  `d.get(*["k", 0])`, `d.get(*["k", 9])`, `d.pop(*["k"])` and
  `xs.index(*[8])` exit 1 on a runtime SIGSEGV/abort -> CPython's output;
  `s.add(*[3])` `[1, 2, [3]]` -> `[1, 2, 3]`. The shapes that already passed
  are unchanged (`str.startswith`, `str.format`, the statement-position join).
- `funcs/28_star_double_star_unpack.py` itself, compiled through the same
  reference pipeline, prints exactly CPython's stdout (all 12 output lines,
  including the blank one) and exits 0 — measured this round; it had not been
  run on this branch before.

New regression cases in `test_gir_spread_static_literal_args.py`:
`method_callee_join`, `method_callee_join_variable_element`,
`method_callee_join_in_fstring`, `method_callee_split`,
`method_callee_replace_two_args`, `method_callee_list_append`,
`method_callee_list_extend`, `method_callee_dict_get`. All eight were measured
DIFFERENT without this round's code and pass with it (`OK`, 3 tests, ~66 s).
`test_dict_spread_method_call.py` (the `**dict`-on-a-method area) is still
12/12, and `test_gir_spread_fixed_default_star_extra.py` still OK 10/10.

Still open, unchanged in kind:

- The Done-when test's self-hosted half. The integrator builds the binary
  (`python3 tools/selfhost_probe.py build <dir>`, ~15 min / ~10 GB) and runs
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py`.
  This round changes which lowering the reference compiler performs, so a
  rebuilt binary should carry it, but the verdict is still unmeasured here.
- A RUNTIME-arity spread on a method callee (`xs = [["a", "b"]]; "-".join(*xs)`)
  still prints garbage: that is part 1's arm
  (`GIR_selfhost_worklist-part2-part1.md`), measured here as
  `X\xef\xbf\xbd` vs CPython's `a-b`, NOT touched by this round (the literal
  expansion deliberately leaves a runtime operand as its single pass-through
  pair).
- A builtin-str method taken as a VALUE (`f = "-".join; f(["a", "b"])`) raises
  `AttributeError: join` at runtime. Measured with and without a spread, so it
  is not this arm: `_BUILTIN_METHOD_VALUE_SHIMS` / `_lower_builtin_method_value`
  cover LIST/dict/set/bytes/memoryview receivers only, and a `char *` receiver
  has no bound-method value path at all. Out of scope here; not filed as a new
  doc because it is the pre-existing "unsupported value shape" gap that
  `_lower_builtin_method_value`'s docstring already declares, not a
  mis-lowering of it.

## Status (2026-12-11, round 7): verification only; round 6's two non-shape controls are now FILED

No code changed. What this round did:

- Re-verified the branch on this worktree, each under `tools/memslot.py --gb
  8`: `test_gir_spread_static_literal_args.py` OK (3 tests, 56 s, peak 0.3
  GB), and the Done-when test's reference half still PASSES all three shapes
  (`fire.py run` == CPython); its binary half fails on the unset `SELFHOST_OUT`
  exactly as designed (exit 1).
- `git merge-tree --write-tree master HEAD` exits 0 with no conflicts: the
  branch merges onto current master cleanly (informational for the
  integrator; nothing was merged or rebased here).
- Re-measured round 6's two "measured non-shapes" controls (reference GIMPLE
  backend, compile+run vs CPython on the same text) and FILED them, each with
  the exact programs, the verdict table and the code-path pointers:
  - the method/constructor arity TypeError (since fixed; see `test_gir_call_arity_binding.py`) -- and the too-few facet is
    WORSE than round 6 recorded: `o.m(1)` prints `1 0` and `C(1)` constructs
    silently (exit 0, no raise), where CPython raises a catchable TypeError;
    the too-many facet is the gcc error round 6 described. The free-function
    controls (both directions) and the ctor SPLAT spellings already raise
    correctly (`_direct_call_binding_message` is gated to this module's free
    functions; `_bind_call_with_star_splat` owns the splat shapes).
  - The imported-float-param-evidence bug (FIXED 2026-12-22, doc deleted with
    the fix) -- as recorded there: the imported free
    function prints `3` in both spellings; the imported METHOD
    prints `3.0` (its definition is double-typed while the call site
    truncated the literals). Root read: the cross-module scalar-hint
    classifier `_gmi_literal_ctype` (`mojo/backend_gimple/module_gen.py:162`)
    answers only for container/string literals, so `_xg_record_scalar_args`
    records nothing for a float argument, while the same-module path's
    `_gmh_arg_scalar_type` (`:12971`) answers `double`; tagged literals cross
    through `infra_infer._tag_literal_call_args`, which is why they work.

Still open: unchanged -- only the Done-when test's self-hosted half. The
integrator builds the binary (~15 min, ~10 GB: `python3 tools/selfhost_probe.py
build <dir>` under `tools/memcap.py --limit-gb 30`), runs
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py`, and
records the per-shape verdict here; this doc is deleted in the commit where
that test passes end to end.

## Status (2026-12-11, round 6): the param-evidence collectors read a skipped callee's spread elements

Landed this round (see the commit): every positional parameter-evidence
collector now expands a STATIC `*` spread before mapping arguments onto
parameters, and the constructor splat binder's pairs are boxed against the
expanded element nodes. Round 5 fixed this for imported FREE functions; the
collectors for the other callees the AST pass deliberately skips still read
the spread NODE as one argument, so an unannotated parameter was typed from
the list literal (or not at all):

- `_collect_method_scalar_obs` and both `_ctor_scalar_obs` loops in
  `module_gen.py`, plus the ctor literal-evidence loops (`_ctor_lit_obs`,
  `_ctxlit_*`, `_ctle_*`), the method elem/dict-val observers, the main
  free-function observer, the contract-rounds loop, the cross-module hint
  recorders (`_xg_*`, `_xf_*`), the struct-forwarding and generator-prov
  observers. Each maps `expand_static_star_call_args(call.args)` onto the
  parameters instead of `call.args`; a runtime-arity spread expands to
  itself, so those paths are unchanged.
- `emit_infra._pv_collect_tagged` / `_pv_collect_bigint` /
  `_pv_collect_round` declined ANY spread; they now decline only a runtime
  one (`_pv_expanded_call_args`), so a static spread's elements take the
  ordinary per-slot evidence -- and a runtime spread still records the
  conservative unknown in `_pv_collect_round`.
- `_lower_struct_constructor`: the splat binder's pairs were boxed against
  the ORIGINAL `list(args)` (one spread node for two element pairs), so
  pair 0 aligned with the `*[...]` node and pair 1 with nothing:
  `C(*[True, None])` passed a bare `1` and an unboxed `0`. The boxing now
  gets the expanded element nodes.

Measured on the reference GIMPLE backend (compile + run vs CPython; the
self-hosted binary is still the integrator's):

- `o.m(*[1.5, 2.5])`, `self.m(*[1.5, 2.5])` (method float): `3` -> `4.0`.
- `o.m(*[True, None])` (method tagged): `1 0` -> `True None`.
- `C(*[1.5, 2.5])` same-module AND imported (ctor float): `3` -> `4.0`.
- `C(*[True, None])` same-module AND imported (ctor tagged): `1 0` ->
  `True None`.
- `f"{g(*[1.5, 2.5])}"` (f-string call, never rewritten): `3` -> `4.0`.

Ordinary spellings were already correct for every shape above, and the
runtime-list spellings (`o.m(*xs)` etc.) are unchanged -- that family is
part 1. Two measured non-shapes, pinned by controls, NOT fixed here (both
FILED in round 7 -- see the Status entry above):
an ordinary method/constructor too-many call (`o.m(1, 2, 3)`) is a gcc
error exactly like its literal spelling (a free function's is a TypeError;
the method arity check was a separate gap (since fixed; see `test_gir_call_arity_binding.py`), whose too-few facet was worse
than recorded -- it silently zero-pads), and an imported unannotated
free function/method called with floats (`g(1.5, 2.5)` from another module)
prints `3` in BOTH spellings (a cross-module evidence gap, not the literal
arm -- FIXED 2026-12-22, the imported-method
spelling's `3.0` call-site/definition mismatch included; both now print
`4.0`). A classmethod
called THROUGH THE CLASS NAME is wrong in both
spellings too: the class-name evidence fix (commit "CODEGEN: a bare class name resolves as a method's owning struct for param evidence").

New regression cases in `test_gir_spread_static_literal_args.py`:
`method_float_spread`, `method_tagged_spread`, `self_method_float_spread`,
`ctor_float_spread`, `ctor_tagged_spread`, `fstring_float_spread`,
`imported_ctor_float_spread`, `imported_ctor_tagged_spread`. All eight FAIL
on the branch without this round's code (8 failures) and pass with it
(`OK`, ~30 s). `test_gimple_mixed_field_names.py` (the
`collect_param_value_obs` consumer) still passes, and the Done-when test's
reference half still passes.

Still open: only the Done-when test's self-hosted half. `SELFHOST_OUT`
needs the ~15-minute `tools/selfhost_probe.py build` (the integrator's);
run `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py`
and record the per-shape verdict here. This round changes only which
evidence the reference collectors and the ctor boxing read; it does not
change any lowering the self-hosted binary performs, so the probe verdict
is expected to be unaffected -- but the doc's Done-when requires the
measured verdict, so the doc stays until it exists.

## Status (2026-12-11, round 5): the AST expansion no longer swallows an imported constructor's splat

Landed this round (see the commit): the static-`*` AST expansion now leaves a
callee that may be a STRUCT CONSTRUCTOR IN ANOTHER MODULE unexpanded, and the
call-site evidence passes read the spread's ELEMENTS explicitly so nothing is
lost by leaving it.

Why round 3's fix was incomplete: it exempted only THIS module's struct names.
`gcc -fgimple`'s constructor binder (`_bind_call_with_star_splat`) owns a
splat's CPython arity TypeErrors, but for `from xdefn import C` (or
`import xdefn` + `xdefn.C`) the name is not in this module and the AST pass
could not know it was a struct — so `C(*[1, 2, 3])` and `C(*[1])` were
expanded into plain positional arguments. Measured on the reference GIMPLE
backend (`compile_to_gimple(do_imports=True)` + gcc + run):

- before: `C(*[1, 2, 3])` (2 fields) failed the COMPILE with `too many
  arguments to function 'xdefn_C___init__'; expected 3, have 4`, and
  `C(*[1])` printed nothing (exit 0) instead of raising;
- after: both raise a catchable `TypeError`, exactly as the same-module
  `C(*[...])` and the runtime-list `C(*xs)` spellings already did.

`ast_rewriter.expand_static_star_args` therefore skips an `IdentExpr` bound by
any import statement (and, conservatively, every `MemberExpr` callee, which
includes `pkg.C(...)`); a `from m import *` makes the bare names unknowable so
that module keeps them all unexpanded. `import_stmt_bound_names` in
`fire_compiler.py` is the one reader of an import statement's bound names,
shared with `_module_level_names` rather than copied.

Skipping the AST expansion means the AST-reading evidence passes must see the
elements themselves. They now call the same
`ast_rewriter.expand_static_star_call_args` (one implementation, no second
expander): `infra_infer._tag_literal_call_args` (None/bool tagged-word
evidence), `module_gen._gmi_apply_call_site_param_evidence` and
`_gmi_closure_call_site_param_evidence` (str-vs-container call-site
inference), and the cross-module `_xg_record_scalar_args` (which now also
declines a call with an unknown-arity spread instead of hinting a slot from
the wrong argument). Measured before those halves: `g(*[True, None])` for an
imported unannotated `g` printed `1 0`, and `rev(*["abc"])` iterated the
string's own bytes and printed decimal addresses. Both are CPython-identical
after. The lowering fallbacks (`_lower_named_call`, `_gen_print`, the
statement path, struct methods) still expand a free-function call before any
argument is lowered, so their binding is unchanged.

New regression cases in `test_gir_spread_static_literal_args.py`:
`XMOD_PROGRAMS` (imported/qualified constructor: OK, too many, too few) and
`XMOD_EVIDENCE_PROGRAMS` (imported tagged literals, imported str evidence).
The four constructor cases FAIL on the branch without this round's code and
pass with it; the evidence cases pass in both (they pin that the skip does not
regress them). Reference behaviour is unchanged (`fire.py run` does not use
`ast_rewriter`).

Still open: the Done-when test's self-hosted half (below) has not been run —
`SELFHOST_OUT` needs the ~15-minute `tools/selfhost_probe.py build`, the
integrator's job for a light worker. Nothing in this round changes the
self-hosted-binary verdict.

## Status (2026-12-11, round 4): regression test confirmed against master; binary still unmeasured

No code changed. Checked the round-3 regression test against master's code in a throwaway
worktree: `test_gir_spread_static_literal_args.py` FAILS on master (4 failures, 1 error:
`literal_into_star_args`, `print_literal_spread`, `print_literal_spread_sep`, `one_element_spreads`,
`literal_into_kwargs_callee`) and PASSES on this branch (`OK`, 16.7 s). The Done-when test's
reference half also still passes; its self-hosted half still needs `SELFHOST_OUT` (the integrator's
binary build). The open items are unchanged from round 3.

## Status (2026-12-11, round 3): the literal arm's pair expansion is GONE; measured on the compiled path

Landed this round (see the commit): static `*` spreads are normalized on the
AST, not into extra `(ctype, value)` pairs, and the literal arm of
`lower_call_args` is deleted.

What the round measured, with the reference GIMPLE backend
(`test_gimple_runner.compile_mojo_to_gimple_exe`, gcc `-fgimple`, program run
and compared with CPython on the same text — the self-hosted binary is still
absent here, and this does not replace it):

- `add3(*[1], *[2, 3])`, `add3(*[n, n + 1, n + 2])` and `print(*[1, 2, 3])`
  are now all CPython-identical. Before this round the first two already were,
  and `print(*[1, 2, 3])` printed `[1, 2, 3]` (the statement print fast path
  never ran the call-argument lowering at all).
- The arm's expansion was also breaking, not merely redundant:
  - `f(*[1, 2])` against `def f(*rest)` in VALUE position raised
    `IndexError: list index out of range` in the reference compiler itself:
    `_bind_spread_vararg_call` walks `node.args` in step with `arg_pairs`, and
    two element pairs for one source argument ran it off the end. In the
    compiled compiler that family is the "object is not subscriptable" class
    the parent worklist reports.
  - `f(*[1], *[2])` and `f(*[1.5], *[2.5])`: two pairs for two source
    arguments reached the sole-spread packer, which treated each element pair
    as an iterable — a SIGSEGV, or the raw IEEE bits of `1.5 2.5` printed.
  - `def f(a, b=7, **kw)` called as `f(*[1, 2])` in statement position bound
    the whole list to `a` (the statement path lowered arguments one pair per
    node and never expanded at all).
  - float/bool elements lost their type (`1.5 2.5` -> raw bits, `True None` ->
    `1 0`) because the parameter-type observer runs on the AST, before
    lowering, and saw the spread node rather than its elements.

Root cause, as measured: `lower_call_args` expanded one SOURCE ARGUMENT into
several `(ctype, value)` pairs, which every consumer of `arg_pairs`
(`_expand_sole_spread_into_fixed_slots`, `_bind_spread_vararg_call`,
`_repack_method_call_spread_args`) reads as 1:1 with `node.args`. The
`len(arg_pairs) == _nargs` guard was a heuristic that hid the mismatch only
when the counts happened to differ.

The fix: `ast_rewriter.expand_static_star_args` rewrites `f(*[a, b])` /
`f(*(a, b))` into `f(a, b)` on the parsed AST, as part of the module rewrite —
so the parameter-type observers AND every lowering path see the element nodes.
It deliberately skips this module's own struct constructor calls, whose splat
binder (`_bind_call_with_star_splat`) owns the CPython arity TypeErrors.
`emit_calls.expand_static_star_call_args` is the same expansion for a call node
that never went through the module rewrite (f-string interpolation,
elaborated call), applied in `_lower_named_call`, `_gen_print`, the
statement-level call path and struct methods. The `**`-only shape
(`f(a, b, **{"tail": ""})`) now also reaches the packing loop, which already
bound the dict by name — previously it was only reached because a literal `*`
was still present.

Still open:

- The Done-when test's self-hosted half (`SELFHOST_OUT` + probe) has NOT been
  run; the ~15-minute binary build is the integrator's. Record the per-shape
  verdict here when it exists.
- `print(*xs)` for a runtime-sized `xs` printed the list repr; fixed 2026-12-22
  (`_gen_print`'s `_emit_runtime_spread`, mixed arguments included; pinned by
  `test_gir_print_runtime_spread.py`).
- `print` in VALUE position (`r = print(1, 2, 3)`) prints one argument and
  yields 0: fixed (`emit_infra.lower_print_value_call`, pinned by
  `test_gir_print_value_position.py`).
- Unknown-arity `*xs` float/bool binding is still wrong (`xs = [1.5, 2.5];
  f(*xs)` prints raw bits) — that is part 1's arm
  (`GIR_selfhost_worklist-part2-part1.md`), not the literal arm.

New regression test: `test_gir_spread_static_literal_args.py` (compiles and
runs ten shapes, compares stdout/exit with CPython; every one of the four
failing subtests it pins was measured failing before this round). It passes.
The doc's own Done-when test still fails only on the unset `SELFHOST_OUT`.

## Status (2026-12-11, round 2): planning round, code-read trace; binary still unmeasured

Round output: this entry only. No code changed. The Done-when test already matches the probe
interface (the 2026-12-10 plan's step 3 is done), and `test_gir_selfhost_worklist_part2_part2.py`
was re-run here: the reference half PASSES on all three shapes, and with `SELFHOST_OUT` unset it
FAILS with the expected message (exit 1). The binary half still needs the integrator's build.

Line numbers below are current (the 2026-12-10 ones were stale):

- The list-literal arm is `lower_call_args`, `emit_calls.py:13295-13304`. Each element is lowered
  from its own node and goes through `_note_literal_arg_node`, which only records `None`/bool
  literals; ints pass through as plain pairs.
- The packing in `_expand_sole_spread_into_fixed_slots` is gated by
  `len(arg_pairs) == _nargs` at `emit_calls.py:13439`. Its own docstring (`:13421`) says the packing
  is what fixed `add3(*[1], *[2, 3])` (funcs/28), but the literal arm now makes that guard false, so
  the packing is dead for every literal spread. The docstring describes an arm that no longer runs.
- Traced by reading, not measured: with the literal arm active, the three shapes reach
  `_lower_named_call` as flat positional pairs, and the pad check at `emit_calls.py:16564`
  (`len(arg_pairs) < len(expected_params)`) does not fire. So `add3(*[1], *[2, 3])` binds
  `a=1, b=2, c=3` (321, CPython's value), `add3(*[4,5,6])` binds 4,5,6 (654), and `print(*[1,2,3])`
  is the `print` builtin, outside this part. The ordinary binding is therefore correct on paper for
  all three, and a binary failure would have to come from element lowering or the self-hosted
  compile of the pairs, which only a binary run can show.
- Consequence for the decision, by verdict:
  - Only `add3(*[1], *[2, 3])` fails: the multi-spread count (3 pairs for 2 arguments) reaching the
    ordinary positional binder is the suspect. The packing that was meant to handle it is skipped
    at `:13439`, so the fix would be either to restore the packing for literal arms (count the
    spread elements, not the source arguments) or to make the binder accept surplus pairs. Choose
    after the binary shows which.
  - Only `add3(*[n, n+1, n+2])` fails: element lowering from variables (`_box_escaping_dict_slot_read`
    on `n + 1`), not the call binding.
  - Only `print(*[1, 2, 3])` fails: the `print` builtin path, outside this part; file it.
  - None fails: close the part as "not the crash site" and delete the doc only once parts 1, 3, 4
    are also covered.

Next step (unchanged, now with the trace above as the expected result): the integrator builds the
binary and runs `python3 tools/selfhost_probe.py probe <dir> <three shape files>`, then records the
verdict per shape here. Do not change `lower_call_args` before that verdict exists.

## Status (2026-12-11): test corrected to the real probe interface; binary still unmeasured

Landed: the Done-when test above. It replaces the `OK`-verdict interface from the previous round,
which `selfhost_probe.py` does not have. The reference half is verified: `fire.py run` equals CPython
on all three shapes, exit 0. The binary half was NOT run: no `mojo_selfhost` exists in this worktree,
and the light-worker rules exclude the build.

Still open:

- Which place fails on the binary (per-element expansion `emit_calls.py:13193-13200`, the
  `len(arg_pairs) == _nargs` guard at `:13292`, the ordinary positional binding, or the `print`
  builtin) is unmeasured. The integrator must build the binary and run
  `python3 tools/selfhost_probe.py probe <dir> <the three shape files>` to get the verdicts.
- The probe checks the binary's `.ci` dump only. Whether the self-hosted binary runs programs
  correctly (stdout and exit code equal to CPython) is still unestablished; no in-tree mode does that.
- Acceptance is not met yet: no fix, and no verdict on the binary.

Next step for the next round: once a binary exists, run the probe on the three shapes; the verdict
per shape decides the place above, and that is the round's first fix target.

## Notes

- Measure before changing anything: run the three shapes on the binary and record which one fails.
  If none fails, this arm is not the crash site — say so here and close the part; do not invent a
  fix for it.
- If only `add3(*[1], *[2, 3])` fails while a single literal spread passes, the cause is the
  multi-spread count (more pairs than source arguments), not the per-element lowering.
- A tuple literal (`*(1, 2)`) is part 3's arm when `_tuple_slot_types` has it (the slots check at
  `emit_calls.py:13168` runs first); do not move that shape here.

## Status (2026-12-10): planning round, no fix landed

Measured this round:

- **Reference path, all three shapes: SAME as CPython.** `python3 fire.py run <f>` prints `321`,
  `654`, `1 2 3` (exit 0), and `python3 <f>` with a trailing `main()` call prints the same.
  (Without the trailing call CPython prints nothing: the Mojo files do not call `main()`
  themselves, and `fire.py run` does.) The shapes are `add3(a, b, c) = a + 10*b + 100*c` with
  `add3(*[1], *[2, 3])`, `add3(*[n, n + 1, n + 2])` with `n = 4`, and `print(*[1, 2, 3])`.
- **Self-hosted binary: NOT measured.** There is no `mojo_selfhost` in this worktree, and building
  one (~15 min, ~10 GB via `tools/selfhost_probe.py build`) is an integrator job. Which arm (if
  any) fails on the binary is therefore still unknown. Nothing in this round changed code.
- **The list-literal arm already has per-element lowering** (`emit_calls.py:13193-13200`), with a
  comment that says it fixed a parameter binding case (params/30) and the `add3(*[1], *[2, 3])`
  packing (funcs/28). So the crash may already be gone, or may sit behind one of the other arms.
  The doc's Notes say to measure first, and this round could not.
- **The Done-when test cannot pass as written.** `tools/selfhost_probe.py probe` does not emit
  `OK` verdicts. It runs `<exe> --dump-full <prog>`, compares the `.ci` dump against
  `fire.py --dump-full` of the same file, and prints `identical` or `DIFFERENT` (plus a UTF-8
  check). It never runs the program and never compares stdout. `test_gir_selfhost_worklist_part10.py`
  is the in-tree pattern that uses the binary directly (`exe --dump-full file`, exit code and
  output). Note: the only binary mode the tree uses is `--dump-full`; this round did not establish
  whether the self-hosted binary has a program-run mode, so "CPython's stdout" from the binary is
  unverified.
- `_expand_sole_spread_into_fixed_slots` returns early unless `len(arg_pairs) == _nargs`
  (`emit_calls.py:13292`). The literal arm makes `arg_pairs` longer than `node.args` for
  `add3(*[1], *[2, 3])` (3 pairs, 2 args) and for `print(*[1, 2, 3])` (3 pairs, 1 arg), so the
  packing is skipped and these calls use the ordinary positional binding in `_lower_named_call`.
  Likewise `add3(*[n, n + 1, n + 2])` is 3 pairs for 1 argument.

Plan for the next round (executes without re-investigating):

1. Build the binary once, under the budget: `python3 tools/memcap.py --limit-gb 30 -- python3
   tools/selfhost_probe.py build <dir>`, then run `probe` under `tools/memslot.py --gb 8` on the
   three shapes (write them into `<dir>/probe` first, or use a corpus directory).
2. Read the verdict per shape. Record in this doc which place fails:
   - `s2` fails only: the per-element expansion (`emit_calls.py:13193-13200`) or the element
     lowering. Look at `_note_literal_arg_node` and `_append_vararg_element`.
   - `s1` fails only (multi-spread, more pairs than arguments): the `len(arg_pairs) == _nargs`
     guard at `:13292` plus positional binding in `_lower_named_call`.
   - `s3` fails only: the `print` builtin path, which is outside this part; file it.
   - None fails: close this part as "not the crash site" and delete the doc only if the
     binary's `funcs/28` run is OK with parts 1, 3 and 4 covered.
3. Replace the Done-when test with one that matches the real interface: `SELFHOST_OUT` must hold
   `mojo_selfhost`, the test runs `exe --dump-full <prog>` on each shape and compares the `.ci`
   with `fire.py --dump-full`, and it FAILS (not skips) when the variable is unset. Add a separate
   assertion that `fire.py run` equals CPython, which runs without the binary and passes now.

Verified this round: `python3 fire.py run` and `python3 <file>` (with `main()`) agree on all three
shapes. The tree is unchanged.

## Status (2026-12-22, round 14): 8 cases red on master; a parser desugar is a dead end; decision recorded

**Measured** on master `3145c8f5c`, `test_gir_spread_static_literal_args.py`: 8 FAIL (not 13; other landings fixed five):
`literal_into_kwargs_callee`, `method_tagged_spread`, `ctor_float_spread`, `ctor_tagged_spread`, `imported_tagged_literals`,
`imported_str_element_evidence`, `imported_ctor_float_spread`, `imported_ctor_tagged_spread`.

**Tried** (branch `work/gir-static-spread`, not merged): `fire_compiler` rewrites `f(*[1, 2])` to `f(1, 2)` when it builds the
`CallExpr`, and the `expand_static_star_call_args` call sites are deleted. All 8 pass, and `compile_stdlib.py` is `FAILED: 0`.
**Rejected:** a wrong-arity spread (`inner(*[1, 2, 3, 4])` against three slots) stops being a catchable `TypeError` and becomes a
gcc error on every call path, because a written-out wrong-arity call is already a gcc error
(`test_gir_dict_spread_closure_decline_callsites.py` caught it). Fixing that means an arity check on every lowering path.

**Next step (do this, not the desugar):** keep the AST as written and expand only in the EVIDENCE collectors and the `**kw`
packer. The prototype is the oracle for which readers matter: each of the 8 passes once that reader sees the elements. Add
one helper that returns the expanded view of `call.args` (the existing `expand_static_star_call_args`) and apply it at the
collectors not yet using it: the constructor/method tagged and float evidence, the cross-module literal hints
(`mojo/middle/cross_module.py`, `for i, a in enumerate(call.args or [])`), and the imported-constructor hints. For
`literal_into_kwargs_callee`, `_expand_sole_spread_into_fixed_slots` must pack an empty dict into the `**kw` slot.
Separately, a written-out wrong-arity call failing in gcc instead of raising `TypeError` is its own defect.
