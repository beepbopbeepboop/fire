SPLIT: GIR_selfhost_worklist-part2-part4-part3 (part1 closed by probe-identical in the a20n439 round (ccde47e27); part2 closed by a20n438, doc deleted 51467edc4)

# GIR self-host worklist part 2 part 4: the `**dict` spread family

Split from `GIR_selfhost_worklist-part2` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`, and the one-pair path of `lower_call_args` is the named suspect.
The `**` half of `funcs/28` does not flow through `lower_call_args`'s `*` arms at all: a call with
a `**dict` spread is bound by parameter NAME in `_try_lower_call_with_dict_spreads`
(`mojo/backend_gimple/emit_calls.py:331`, called from `_lower_named_call` at
`emit_calls.py:15989-15999`). This part owns that whole family — the by-name binder, and the
`_kwp` pair read the call falls to when the binder DECLINES.

The `*` arms are separate parts and must not be touched here:
the unknown-arity `*x` arm (closed by cc5128556/80affbe4d),
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)` (list-literal spreads, `emit_calls.py:13184-13193`), and
the tuple-slot spreads (part 3, closed by probe-identical on a
from-tree binary; its pin test `test_gir_selfhost_worklist_part2_part3.py`
stays).

## Goal

Make all six `**` calls of `funcs/28` compile and run under the self-hosted compiler with CPython's
stdout and exit code:

- `add3(**kwargs)` with `kwargs` a dict variable,
- `add3(*[], **kwargs)` (empty literal `*` plus a dict variable),
- `label(**{"name": "x"})` (dict literal only),
- `label("n", **{"tail": "t"})` (positional plus a dict literal),
- `label(*["a", "-"], **{"tail": ""})` (literal `*` plus a dict literal),
- `add3(0, *[0], **{"c": 0})` (positional plus literal `*` plus a dict literal).

## Measured (2026-12-10, this worktree)

- The reference path is correct and is the oracle: all six shapes are `SAME` under
  `python3 fire.py run` against `python3`, and `funcs/28` itself exits 0 with CPython's output.
- The dispatch order is measured in the source, not inferred: `_call_has_double_star_spread`
  (`emit_calls.py:168`) is consulted at 15989; when `_try_lower_call_with_dict_spreads` returns a
  list, `arg_pairs = _spread_bound` (16001) and `lower_call_args` is never called for that call
  (`16002-16005`). So `funcs/28`'s `**` calls never reach the `*` arms of parts 1-3.
- The binder binds by parameter name with runtime dict lookups (`mojo_dict_contains` /
  `mojo_dict_get_*`), expands a literal `*` into positional argument NODES
  (`emit_calls.py:378-389`), and DECLINES (`return None`) a non-literal `*` (380-381), several
  `**` spreads (390), unknown parameter names (392), more positionals than named slots (397) and a
  `double` parameter (399-400).
- On a decline the call falls to `lower_call_args`, whose generic branch (13199-13201) appends the
  `**` argument's pair, and `_expand_sole_spread_into_fixed_slots` then sets it aside and reads it
  as `_kwp[0]` (`emit_calls.py:13348`, `13353`) — the read the parent doc names. `_has_kwp`
  (commit fca35dff2) already replaced the unreliable `_kwp is not None` gate.
- There is no self-hosted binary in this worktree; building one is ~15 min / ~10 GB
  (`tools/selfhost_probe.py`), an integrator job for a light worker.
- The worklist measured the crash on mojoc43; this worktree cannot re-measure it, so which family
  fails is still unconfirmed.

## Acceptance

- All six shapes are OK under the self-hosted binary (probe verdict OK, exit 0, CPython's output),
  and `funcs/28` is OK once parts 1-3 also cover their arms.
- The doc records, per shape, whether it was bound by name or declined, and for a decline which
  value `_kwp` held when its read failed — the pair, the dict, or an int word — measured on the
  binary, not inferred.
- Reference behaviour is unchanged: the six shapes still print CPython's output under
  `fire.py run`.

## Done when

New test `test_gir_selfhost_worklist_part2_part4.py` (added by this part). It writes the six shape
programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on the
same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT>` on the six programs and
asserts every verdict is OK. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4.py

The self-hosted half costs seconds per program; the one ~15-minute build behind `SELFHOST_OUT` is
the integrator's, exactly as for `test_selfhost.py`.

## Notes

- Measure one shape at a time: the binder's by-name path, its literal-`*` expansion and the
  decline-to-`lower_call_args` path are three different code paths in one family, and the doc must
  say which one a failing shape took.
- If the failure is in the binder's by-name binding, the fix stays in
  `_try_lower_call_with_dict_spreads`; if it is on a declining shape, the fix is the `_kwp` read in
  `_expand_sole_spread_into_fixed_slots`. Do not teach both a new argument carrier in one change.
- The parent doc's note "keep the fix scoped to `lower_call_args`" predates this dispatch
  measurement; for the `**` family the scope is this binder plus the `_kwp` read it falls to.
- Do not fix `**d` with an unknown key in the same change: CPython raises `TypeError` there and the
  binder currently drops the key (both engines, measured), but that is a separate defect: an unexpected
  keyword silently dropped under `**d` (fixed 2026-12-10, `test_dict_spread_unexpected_key.py`).

## Status (2026-12-10)

Landed: `test_gir_selfhost_worklist_part2_part4.py`, the `## Done when` test. Two halves:

- Reference half: writes the six shapes to `.tmp/`, runs `fire.py run` and `python3` on each, and
  compares stdout and exit code. PASSES on this tree (all six SAME, measured).
- Self-hosted half: `SELFHOST_OUT` unset makes it FAIL, as specified. With a binary, it runs
  `tools/selfhost_probe.py probe` on the six programs and requires rc=0 and `identical`. The doc's
  earlier wording "every verdict is OK" does not match the tool: `probe` prints `identical` or
  `DIFFERENT` for each program's `--dump-full` output, not a program-run verdict. The test asserts
  the tool's real verdicts. The probe compares `.ci` dumps, so CPython stdout is covered only by
  the reference half.

Not landed, and still open: the binary-measured per-shape bound-by-name vs declined reading, and the
`_kwp` value on a decline. No self-hosted binary exists in this worktree, so the root cause is not
identified and no compiler code was changed. Next step for an integrator or a worker with a built
binary: `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4.py`, then for each failing
shape record `probe -v` output and whether the call took `_try_lower_call_with_dict_spreads` (binder)
or fell to `lower_call_args`, and for a decline the value `_kwp[0]` held.

### Planning round (2026-12-11): static dispatch analysis, no binary

Worker measured nothing on a self-hosted binary (none exists in this worktree; building one is an
integrator job). What this round established by reading `emit_calls.py`:

- Callees in the six shapes: `add3(a=0, b=0, c=0)` and `label(name, sep="", tail="")`. Both have
  three named slots and `_func_kwargs_slot` is -1 (no `**kwargs` parameter), so `kwslot` never
  reduces `_named_slots`.
- Walking `_try_lower_call_with_dict_spreads` (`emit_calls.py:331`) for each shape:
  - `add3(**kwargs)`: 0 positional, no `*`; binds by name.
  - `add3(*[], **kwargs)`: literal `*` expands to 0 nodes; binds by name.
  - `label(**{"name": "x"})`: 0 positional; binds by name.
  - `label("n", **{"tail": "t"})`: 1 positional <= 3; binds by name.
  - `label(*["a", "-"], **{"tail": ""})`: literal `*` expands to 2 nodes <= 3; binds by name.
  - `add3(0, *[0], **{"c": 0})`: 2 positional after expansion <= 3; binds by name.
- So on this reading NO shape declines, and the `_kwp` read in `_expand_sole_spread_into_fixed_slots`
  (`emit_calls.py:13347-13362`) is not reached for funcs/28's six `**` calls. The only decline that
  could fire is the early `if not param_names or not expected_params` guard (`:392`): if the
  self-hosted compiler does not have `_func_param_names` / `_callee_expected_params` populated for
  these callees, every shape declines to the `_kwp` path. That is the first thing the binary
  measurement must check.

Plan for the next round (needs a built `SELFHOST_OUT`):

1. Run `tools/selfhost_probe.py probe -v` on each of the six programs and record, per shape, which
   path it took. Add a temporary stderr print at the decline sites (`:381`, `:384`, `:390`, `:392`,
   `:397`, `:399`) to name the decline reason, and at `:13360` to print `_kwp[0]`'s word if reached.
2. If all six bind by name and still fail, the defect is inside the binder's runtime
   `mojo_dict_contains` / `mojo_dict_get_*` lookup or the literal-`*` node expansion (`:372-387`);
   fix there, in `_try_lower_call_with_dict_spreads` only.
3. If a shape declines, the fix is the `_kwp` read at `:13347-13362` (keep `_has_kwp` as the
   presence flag). Do not change both carriers in one commit.
4. Quick test to pass before any deletion: `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4.py` (the self-hosted half is the integrator's build).

## Status (2026-12-11, part-6 round): the binder family fixed and measured on the REFERENCE COMPILER

The doc's six shapes and `funcs/28` itself were re-measured through every engine that needs no
binary: CPython, `fire.py run` (interpreter) and `fire.py build` + run (reference compiler). All
three agree on the six shapes and on `funcs/28`'s 11 lines (measured this round; the compiler
half is new coverage -- earlier rounds only measured the interpreter). Probing the WIDER family
the doc owns ("the by-name binder, and the `_kwp` pair read the call falls to when the binder
DECLINES") with ~30 more shapes found the family badly broken in the compiled engine even
without a self-hosted binary: 12+ shapes printed a heap pointer, a wrong arity, or segfaulted
(rc=139) where CPython prints a value or raises. Those defects are in the binder and the
call-binding judgment -- code this doc owns -- and are fixed here.

### Landed (mojo/backend_gimple/emit_calls.py)

- **Star-slot callees are no longer declined.** `_func_param_names` strips the `*`/`**`
  spellings (module_gen's registration loop) while `expected_params` keeps every emitted C
  slot, so the old `len(param_names) != len(expected_params)` guard declined EVERY `**kwargs`
  and `*args` callee, and the positional path passed the spread dict as parameter 0
  (`g(**{"a": 1, "b": 2})` on `def g(a, **kw)` printed `0|2`; `f(**{"a": 1})` on
  `def f(a, *xs)` printed a heap pointer). The guard now aligns through `_callee_slot_layout`
  (C-slot-aligned names + the pack slot) under a TRAILING-STARS condition -- the pack and dict
  slots must come after every named parameter, or `param_names` is not slot-aligned and the
  shape declines as before (`def f(*xs, a)`). The binder's existing kwslot/vararg machinery
  fills the star slots; an unreached `*args` pack now gets the EMPTY tuple-marked pack instead
  of a null word.
- **Several `**` spreads merge.** CPython binds `f(**d1, **d2)` left to right; the binder used
  to decline (`len(spread_args) != 1`) and each dict went in AS a positional argument
  (heap-pointer prints; `add3(*[1], **{"b": 2}, **{"c": 3})` died at run time in the fallback
  packer, "object is not iterable" in `mojo_args_extend_word`). The binder now unions copies
  (`mojo_dict_copy` + `mojo_dict_union`), so no caller dict is mutated.
- **Trailing `'...'` sentinel packs ride raw.** `_emit_call` packs `arg_pairs[n_fixed:]` into
  the callee's tuple ITSELF; the binder's pre-packed list became an ELEMENT of its own pack
  (`len(xs)==1` where CPython's is 0). The binder now returns the fixed pairs plus the surplus
  positionals raw and omits the pack slot, and the `_lnc_pad_args` path no longer pads a
  binder-bound call (it would install a null over the empty tuple).
- **Non-mapping spread operands raise CPython's TypeError.** The bare cast handed the dict
  readers a list's bits -- a measured segfault for `add3(**[1, 2])`, `**5` and `**xs`. A
  statically non-mapping container/str operand raises "Value after ** must be a mapping, not
  X" (CPython's exact text, no function name -- measured); a word-typed operand keeps a
  runtime test (`mojo_is_registered_dict`; every dict is registered via `mojo_dict_init`),
  whose message cannot name the type (no runtime type-name helper) -- the catchable class is
  right, the "not X" tail is missing.
- **Surplus positionals beside a spread raise.** `_direct_call_binding_message` bailed on ANY
  spread; now a `**` spread (which never contributes a positional) and a LITERAL `*` (compile-time
  arity) keep the count static and the surplus judgment applies (`add3(1, 2, 3, 4, **{"c": 4})`
  raised CPython's "takes 3 positional arguments but 4 were given" instead of printing 6). A
  non-literal `*` still bails (runtime count). The kwonly-missing check stands down when a `**`
  spread is present -- the dict can supply that name at run time.
- The collapsed-sentinel shape (`def f(a, *xs, b)`: trailing params collapse into the pack, no
  aligned layout / no identified pack slot) is now DECLINED by the binder instead of
  misbinding through it -- see the open gap below.
- **Self-host hardening of the newly-live paths**: the guard and the pack bookkeeping use INT
  tests only (`_star_slot_b`/`kwslot`/`_var_slot >= 0`) and a boolean presence flag for the
  merged dict (`_have_dvar`, not `_dvar is None`). A None-literal-initialized local tested with
  `is None` is the exact shape that read wrong for `_kwp` in this binder's decline path
  (fca35dff2 -- the bug this doc was split from), and the guard change makes those paths live
  under the self-hosted binary for the first time. Measured identical to the unhardened version
  on every battery shape and the doc test.

### Measured this round (no binary; reference compiler under memslot)

- `test_gir_selfhost_worklist_part2_part4.py` gained a compiler half: `fire.py build` + run vs
  CPython on the doc's six shapes plus 17 family shapes. BEFORE the fix 12 of the 23 fail
  (three of them rc=139 segfaults); AFTER, all 23 pass. The self-hosted half is unchanged and
  still FAILS with `SELFHOST_OUT` unset, as the Done-when requires.
- `funcs/28` itself: compiled == CPython == interpreter, 11 lines exact (all six `**` shapes,
  the three `*` shapes, `label("", "")`).
- `funcs/29` (the keyword-only binding corpus): compiled == CPython -- the binding-message
  change does not regress the plain-call judgments.
- A generator start fed a `**` spread (`gen(2, **{"a": 1})`): all three engines agree (the
  generator-start binder call site shares the guard).

### Still open (the doc is NOT deleted)

1. **The self-hosted binary verdict** -- the doc's core acceptance, still unmeasured:
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4.py` with the integrator's
   build, plus the per-shape bound-by-name vs declined reading and the `_kwp` value on a
   decline. The parent worklist records that the master-tip self-host build was REFUSED
   (myinterpreter.py, 2026-12-11) -- until that is cleared no new binary measurement is
   possible at all.
2. **Shapes completed by fixes that landed on master AFTER this branch's merge base.** The
   missing-required raise (74fd6702d) and the binder's leftover-key unexpected-keyword raise
   live in master's fill loop / else branch; this branch predates them. With the guard fix
   above they now REACH those raises after a merge: `add3(**{"a": 1})` (missing 'b','c'),
   `g(**{"b": 3})` on `def g(a, **kw)`, leftover-key `f(1, 2, **{"b": 3})` on
   `def f(a, *xs)`, and `add3(**{"a": 1, "b": 2, "c": 3, "zz": 4})`. Measured on THIS branch
   the compiled engine still prints the bound value (no raise) -- expected, the raises are on
   the master side, and the integrator's stdlib compile is the gate that sees the merged tree.
3. **Duplicate keys across several spreads** -- LANDED 2026-12-11 (part-8 round), both engines:
   the compiled fold is `mojo_dict_union_spread` (fire_runtime.c, next to `mojo_dict_union`),
   which raises "got multiple values for keyword argument 'k'" instead of keeping the last value;
   the interpreter's `**` arm in myinterpreter.py `eval_CallExpr` raises the same. Regression
   shape `duplicate_key_across_spreads` in `test_gir_selfhost_worklist_part2_part4.py`. Known
   difference: the compiled message omits the callee name (`add3() got ...` in CPython), since
   the runtime has no name to give. Explicit `name=` against a `**` key is still not checked
   (both engines; not in this shape). The interpreter's operand-type TypeErrors (a non-mapping
   `**` operand) are fixed and pinned by `test_interp_double_star_spread_binding.py`.
4. **The vararg + trailing-kwonly collapsed shape** (`f(1, 2, **{"b": 3})` on `def f(a, *xs,
   b)`): the binder now declines it, but `_pack_vararg_trailing_params` -- the path that owns
   it -- still binds the spread DICT into the trailing keyword-only slot (measured `1|1|513899428864`
   where CPython prints `1|1|3`). Next step: make that packer consume a trailing spread-dict
   pair as the keyword source for the trailing slots (the binder cannot: the collapsed
   signature has no slot for `b`).
5. **A generator with BOTH star slots plus a spread does not build -- PRE-EXISTING, measured
   identical before and after this round** (`def gen(n, *xs, **kw)` + `gen(2, 3, **{"a": 1})`:
   `error: too few arguments to function '__mgco_gen_start'; expected 3, have 2`, on both the
   branch point and this fix; the interpreter prints `[0, 1]`). The generator-start call site
   has its own star packing (`_generator_star_slot` / `_pack_generator_star_args`) that the
   spread shapes reach differently in each version, and both land on the same wrong-arity
   start call. Next step: give the generator-start binder path the same star-slot binding the
   free-function binder now has, or decline spreads at that site into a packing the start
   wrapper's arity accounts for.

### Status (2026-12-11, part-7 round): the collapsed trailing keyword-only spread landed

Still-open item 4 of the part-6 round (`f(1, 2, **{"b": 3})` on `def f(a, *xs, b=5)`) is fixed on
the reference compiler. Measured before the change with `fire.py build` on the same tree:
`f(1, 2, **{"b": 3})` printed `1|1|522619255296` (the spread dict bound into `b`) and
`f(1, **{"b": 3})` printed `1|1|5` (the dict bound into the pack). After it, all four shapes print
CPython's output (`1|1|3`, `1|0|3`, `1|2|5`, `1|0|5`).

Landed:

- `emit_calls.py` `_trailing_spread_dict_split`: `_pack_vararg_trailing_params` no longer returns
  early on any spread. For a `**` operand that is the last argument (the only `**`, other `*`
  literal) it splits the dict pair off the positional pairs and uses it as the keyword source for
  the trailing keyword-only slots. Any other spread shape keeps the old early return.
- `emit_calls.py` `_pop_spread_param`: the by-name pop (`mojo_dict_pop_str` / `mojo_dict_pop_int`
  with the typed default) that the binder used inline, now shared by the binder and the trailing
  packer. Binder behaviour is unchanged.
- The packer copies the spread dict once (`mojo_dict_copy`) so the caller's mapping is not
  mutated. Both packer call sites (`_lower_named_call`, `_gen_stmt_ExprStmt`) pass the call node;
  `gimple_codegen.py`'s delegating method forwards it.
- Regression shapes in `test_gir_selfhost_worklist_part2_part4.py`'s family table:
  `collapsed_trailing_kwonly_spread` (int keyword-only), `collapsed_trailing_str_kwonly_spread`
  (char* keyword-only), `collapsed_trailing_kwonly_spread_stmt` (bare statement call).
  Reference and compiler halves pass (6 and 26 shapes match CPython); the self-hosted half still
  fails with `SELFHOST_OUT` unset, as specified.

Still open (the doc is NOT deleted): the self-hosted binary verdict and the per-shape measurement
(part-6 open items 1), the master-side raises (item 2), duplicate keys across spreads (item 3;
its interpreter side is pinned by `test_interp_double_star_spread_binding.py`), and the generator with both
star slots plus a spread (item 5).

### Status (2026-12-11, part-9 round): the generator with both star slots plus a spread landed

Open item 5 of the part-6 round (`def gen(n, *xs, **kw)` + `gen(2, 3, **{"a": 1})`) is fixed on
the reference compiler. Measured before the change: `fire.py build` failed with
`error: too few arguments to function '__mgco_gen_start'; expected 3, have 2`. After it the
program prints `2 3 1`, CPython's output.

Root cause, measured rather than inferred. The generator-start call site passed its parameter
names to `_try_lower_call_with_dict_spreads` WITH the star spellings (`['n', '*xs', '**kw']`).
Two things then made the binder decline the call:

- the names must be one per NAMED slot (the star slots carry none), so the slot-alignment guard
  compared 3 names against 3 slots minus 2 star slots and declined;
- the binder got its `*args` slot from `_callee_slot_layout`, which answers `(None, -1)` for a
  generator because `_root_function_def` does not find a generator's def.

A decline falls back to the positional path, which packs `*xs` into the start call's list. The
binder had already built that pack and the dict into the call's slots, so the generator-start arm
packed a second time and the call reached `__mgco_gen_start` one argument short.

Landed (`mojo/backend_gimple/emit_calls.py`):

- `_emit_generator_start_call` strips the star spellings from the names it hands the binder, and
  passes the generator's own star slot (`api['star_slot']`, -1 when none) through a new
  `star_slot=` argument of `_try_lower_call_with_dict_spreads`. The explicit slot replaces the
  free-function layout lookup only when the caller supplies one; other callers are unchanged.
- The spread branch of `_emit_generator_start_call` no longer runs `_pack_generator_star_args`
  again: the binder already owns the pack.

Regression shape `generator_star_and_kw_spread` in `test_gir_selfhost_worklist_part2_part4.py`
(compiler half: fails before, passes after). The shape is typed and its loop sits in `main()`
with an explicit `main()` call: an untyped generator parameter, a module-level spread call, and
CPython's own no-auto-`main` all change the result for reasons unrelated to this fix. Measured on
this branch: reference half 6/6 match CPython, compiler half 28/28 match CPython. The self-hosted
half still FAILS with `SELFHOST_OUT` unset, as specified.

Not checked (the doc is NOT deleted):

- The self-hosted binary verdict and the per-shape bound-by-name vs declined reading (part-6 open
  item 1) -- still needs the integrator's build.
- Method generators: `emit_methods.py` has its own generator-start packing (`_gm_star`, around
  3593-3636) and does not call the binder, so a `**` spread into a generator METHOD with a star
  slot was not measured this round.
- The closure path (`emit_calls.py` near 11469) packs `*args` for a `{mut}`/inner generator and its
  `_has_kw` gate checks `*` in `node.args` but not `**`; a `**` spread into an inner generator with
  a `**kw` parameter was not measured this round.
- Item 2 of the part-6 round is unchanged (the master-side raises, which this branch predates).
  Items 3 and 4 landed earlier (part-8 and part-7).

### Status (2026-12-11, merge landing onto master): LAND with conflict resolution

Decision: LAND. The branch `work/bug-mid-gir-selfhost-worklist-part2-part-4` (9 commits,
2026-12-10/11) is merged onto master, conflicts resolved keeping both sides' intent. The
assessment that drove it, measured on the pre-merge tree:

- Master still fails the branch's own test: 14 of its 28 compiler-half shapes fail on
  master (three of them rc=139 segfaults -- the non-mapping spread operands -- plus the
  generator star-slot build failure); the reference half passes. The branch's fixes are
  still needed.
- Master evolved the same family meanwhile (53 commits to emit_calls.py since the branch
  point): method-call spread binding (`kwonly=`/`star_slot=` params), the missing-required
  raise (74fd6702d), the leftover-key unexpected-keyword raise, and the
  `_callee_has_vararg` presence-test hardening. The branch's fixes are complementary, not
  obsolete.

Landed clean (auto-merge): the runtime's `mojo_dict_union_spread` (fire_runtime.c/h,
rt_sigs.py), the interpreter's duplicate-key TypeError arm (myinterpreter.py), the packer's
`call_node=` threading (gimple_codegen.py, emit_stmts.py), `_trailing_spread_dict_split` /
`_pop_spread_param` / `_callee_slot_layout`, the binder's star-slot alignment guard, spread
merging, non-mapping operand refusal, surplus-positional refusal, the generator star-slot
fix, and the three-half test (reference / compiler / self-hosted).

Conflict resolutions (both sides' intent kept):

1. Binder signature: master's `kwonly=` plus the branch's `star_slot=` (both sides had
   added `star_slot=` independently; master's method-call work added `kwonly=`).
2. `_var_slot` discovery: the branch's moved-up int-sentinel form, with master's
   `_callee_has_vararg` presence-test hardening -- the nested `.get` the branch still had
   there is the boxed-word shape that helper exists to prevent.
3. Fill loop: master's missing-required raise, adapted from master's `_var_slot is None`
   test to the branch's int sentinel (`_var_slot < 0`), then the branch's shared
   `_pop_spread_param` pop.
4. `_pack_vararg_trailing_params`: master's `_by_name` naming path AND the branch's
   spread-dict arm; the spread arm was added to BOTH the by-name and the index paths (the
   branch only had the index path -- master's by-name path is the same trailing slots under
   a different naming source).
5. `_direct_call_binding_message`: master's positional-missing check, made to stand down
   when a `**` spread is present (`not _has_dstar` -- the branch's kwonly stand-down
   extended to the positional check: the dict can supply those names at run time, and the
   binder's fill loop owns the missing-required raise there). The surplus judgment still
   applies to `**`/literal-`*` calls (the branch's change). The function's docstring bullet
   was stale against the merged body and now describes the static-count behavior.

Measured on the merged tree (no self-hosted binary):

- The branch test: reference half 6/6, compiler half 28/28 match CPython (pre-merge master:
  14/28 fail, three segfaults). The self-hosted half still FAILS with `SELFHOST_OUT` unset,
  as its spec requires.
- Part-6 open item 2's shapes now REACH master's raises, as the branch predicted:
  `add3(**{"a": 1})`, `g(**{"b": 3})` on `def g(a, **kw)`, leftover-key
  `f(1, 2, **{"b": 3})` on `def f(a, *xs)`, and `add3(**{"a": 1, "b": 2, "c": 3, "zz": 4})`
  all raise a catchable TypeError under the compiled engine AND the interpreter, matching
  CPython's class and rc.
- Covering tests: `test_gir_selfhost_worklist_part8_part1.py` 3/3 OK (the packer).
  `test_dict_spread_missing_required.py`, `test_dict_spread_unexpected_key.py`,
  `test_dict_spread_method_call.py`: every `fire run` row passes and every compiled-engine
  value/message is correct (the method-call rows exercise the merged `kwonly=`/`star_slot=`
  path); their `fire --jit` rows are red ONLY from the pre-existing `DBG` print leak on
  master (the `DBG entry` / `PARDBG` instrumentation that wrote into the compiler's
  stdout; fixed by removing it, with `test_compiler_debug_prints.py` pinning that;
  the merge does not touch emit_infra.py; the prints postdate those tests).
- The interpreter duplicate-key arm: `add3(**{"a": 1, "b": 2}, **{"b": 3, "c": 4})` raises
  a catchable TypeError under `fire.py run` (message carries no callee-name prefix -- the
  same known difference the compiled side has).

Known differences / open corners (measured, NOT fixed -- pre-existing or out of scope):

- The compiled missing-required raise is per-parameter: `add3(**{"a": 1})` raises
  "missing 1 required positional argument: 'b'" where CPython lists all at once ("missing
  2 required positional arguments: 'b' and 'c'"). Class and catchability match; the text
  differs for the multi-missing case. Pre-existing on master (the raise is master's design,
  74fd6702d); master's test pins only the single-missing shape.
- Collapsed-shape corner with ZERO positionals: `f(**{"b": 3})` on `def f(a, *xs, b=5)` --
  the binder declines (collapsed sentinel), the packer's split guard
  (`len(_split[0]) < _n_fixed2`) returns unchanged, and the compiled engine binds `a` to the
  null default (prints `0|0|3`) where CPython and the interpreter raise TypeError ('a'
  missing). Measured on the merged tree; the branch's test does not cover it (every
  collapsed-shape call it pins has >= 1 positional) and the same guard exists on the branch,
  so it is not a merge regression. Next step: the packer's split should own the
  zero-positional shape, or a missing-required judgment must catch it.
- The part-9 "Not checked" items are unchanged: method generators (`emit_methods.py`'s own
  `_gm_star` packing) and the closure path's inner-generator spreads.
- The self-hosted binary verdict (part-6 open item 1) still needs the integrator's build.

Still open (the doc is NOT deleted): everything above.

### Status (2026-12-13, respin a20ce): collapsed zero-positional, method/inner generator spreads, and the generator-start post-pack `**kw` fill landed; self-host verdict still blocked by the HEAD-wide binary breakage

Verdict: real partial fix. The merge-landing corners above are closed on the
reference compiler and measured; the doc's core acceptance (the six shapes
under a self-hosted binary) is still unmeasured because the binary built
from this tree cannot compile ANY program (details below). The doc is NOT
deleted.

Landed (`mojo/backend_gimple/emit_calls.py`, `emit_methods.py`, `module_gen.py`):

- **Collapsed zero/short-positional spread** (the merge-landing corner:
  `f(**{"b": 3})` on `def f(a, *xs, b=5)` printed `0|0|3`): the packer's
  split no longer declines `len(pairs) < n_fixed`. `_pack_vararg_trailing_params`
  now fills omitted fixed slots from the spread (explicit keyword, else the
  spread's entry by name via the shared `_pop_spread_param`, else the declared
  default), reusing ONE copied dict for fixed and trailing slots. A required
  fixed or trailing keyword-only slot the mapping lacks raises CPython's
  missing-required TypeError (`_spread_missing_required_check`, the binder
  fill-loop's twin); leftover keys on a callee with no `**kwargs` slot raise
  the unexpected-keyword TypeError like the binder's no-kwslot arm. Regression
  shapes: `collapsed_zero_positional_spread`,
  `collapsed_zero_positional_default_spread` (spread wins over the default),
  `collapsed_trailing_required_spread`, `collapsed_spread_unexpected_key`,
  `collapsed_zero_positional_spread_stmt`.
- **Method generators** (part-9 "Not checked"): `_lmc_generator_method` now
  binds a `**` spread by name through `_try_lower_call_with_dict_spreads`
  before lowering anything, receiver excluded and the api's star/kwargs slot
  indices shifted for it — the free-function generator-start shape. Previously
  the spread dict rode into the `*args` pack and the dict slot was left null.
  Regression shape: `generator_method_star_and_kw_spread`.
- **Inner (nested, non-capturing) generators**: measured broken three ways on
  the reference compiler -- the C++-path api registration carried NO
  `star_slot`/`kwargs_slot` keys and bare parameter names, so a spread call
  raised "missing 1 required positional argument: 'kw'" from the binder and a
  plain positional call cast the raw int into the pack slot (body segfault in
  `mojo_list_len`). `_register_free_generator` and the generator-method
  registration now record both slots (`_cpp_generator_star_kw_slots`, twin of
  coro.py's stack-switch meta), and both generator-start paths exclude the
  star slots from the binder's name list by INDEX (bare names have no `*`
  spelling to strip). The cpp nested-capture path's refusal now also covers a
  `**` in `node.args` (it only tested `node.kwargs`). Regression shapes:
  `inner_generator_star_and_kw_spread`, `inner_generator_no_kwarg`.
- **Post-pack `**kw` fill** (found by the no-spread variants of the above):
  `gen(2, 3)` and `gen(2, 3, a=1)` on `def gen(n, *xs, **kw)` failed gcc with
  "too few arguments to function '__mgco_gen_start'; expected 3, have 2" for
  free, method and nested generators alike -- the pre-pack padding stops at
  the pack slot and nothing filled the dict slot after packing.
  `_emit_generator_start_call` (and its method twin) now lower the call's
  keywords once into a name-keyed dict, consume by name while padding, then
  fill keyword-only slots between pack and dict slot by name/default and pack
  the remainder as the dict (empty when none). Regression shapes:
  `generator_star_kw_no_kwarg`, `generator_star_kw_explicit_kw`,
  `generator_method_no_kwarg`.
- **`fire.py` async-runtime port**: the sibling part9-part2 fix (commit
  9cca6c7ca, fire.py hunk only, applies clean) hoisting the
  `fire_async_runtime.cpp` link out of `if cpp_code:` to after the sibling
  loop (`'fire_async_runtime.h' in c_code or sibling_cpp_objs`). Without it
  this tree's self-host build dies at link with undefined `mojo_dyn_async_*`
  symbols from a CAS sibling object -- measured by that lane, and this build
  linked with it (peak 14.5 GB). The `_SELFHOST_SIGS['jit_compile_and_execute']`
  arity fix needs no port: master already carries it (fd911352f).

Measured this round (reference compiler under memslot; no binary verdict --
see below):

- `test_gir_selfhost_worklist_part2_part4.py`: reference half 6/6, compiler
  half 39/39 shapes match CPython (was 28; +11 above). Self-hosted half still
  FAILS with `SELFHOST_OUT` unset, as specified -- and, with a binary built
  from this tree, for the global reason below.
- Inner/free/method probe battery (direct `fire.py build` vs CPython): inner
  spread-only, full spread, no-star spread, no-spread, explicit-kw and
  star-only calls all match CPython; free and method no-kwarg/explicit-kw
  match. Before this round: inner spread raised the missing-'kw' TypeError,
  inner positional segfaulted (rc=139), free/method no-kwarg did not build.
- Covering tests: part8-part1 packer 3/3 OK; `test_dict_spread_missing_required`
  15/15, `test_dict_spread_unexpected_key` 6/6,
  `test_dict_spread_method_call` 12/12,
  `test_interp_double_star_spread_binding` 8/8 (all engines incl. `--jit`).
- `python3 tools/suite.py stdlib`: `stdlib-syntax` PASS (first run
  RESOURCE-capped at the 4 GB ceiling after 31 s; rerun with `MEMLIMIT_GB=8`
  PASS, peak 2.4 GB, exit 0). `stdlib-dylib` is registry-DISABLED and was not
  run.

Self-hosted binary (built this round, absolute out dir, memslot --gb 30,
peak 14.5 GB, link fixed by the port above): `tools/selfhost_probe.py probe`
on the doc's six shapes reports rc=1 DIFFERENT for every shape, and the same
failure on a trivial two-line program and on funcs/28 itself:

    $ mojo_selfhost --dump-full trivial.mojo        # x = 1 / print(x)
    Error reading trivial.mojo: object does not support the context manager protocol
    Unhandled exception: NotImplementedError: sys.exit: module 'sys' is not compiled into this binary

The binary cannot get past reading its input -- it never reaches call
binding, so no per-shape bound-by-name vs declined reading (part-6 open
item 1) and no `_kwp` value could be measured on it. This is the HEAD-wide
self-host breakage the sibling part9-part2 lane measured on a near-identical
tree the same day (there: "use of unknown declaration" even on a two-line
program, in `gimple_codegen__run_pipeline`); the symptom here is the
file-read/`open()`-as-context-manager form of the same class. It is not in
this doc's binder/packer scope.

Still open (the doc is NOT deleted):

1. **The self-hosted binary verdict** -- blocked on the breakage above. Next
   step: whoever fixes the binary's input-reading path (part1/part4 lanes)
   lands it; then rebuild (`tools/selfhost_probe.py build <abs-dir>` under
   memslot --gb 30) and `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4.py` must pass all three halves.
   For a decline shape, record the `_kwp[0]` value then (the static reading
   still says all six bind by name in `_try_lower_call_with_dict_spreads`).
2. **Capturing nested generator + `**`/kwargs**: measured still broken --
   `def main(): k = 10; def gen(n, *xs, **kw): yield n + k ...; gen(2, 3,
   **{"a": 1})` fails the build with gcc "too few arguments to function
   '__mgco_main_gen_start'; expected 4, have 3". The stack-switch nested
   dispatch reaches `_emit_generator_start_call` (via the bare-name
   `_generator_api`), which never threads the capture slot; the cpp nested
   path (`_emit_nested_generator_start_call`) refuses keywords/`**` by design
   (now explicitly, above). Next step: thread captures after the binder/
   post-pack fill in `_emit_generator_start_call` for a nested api, or refuse
   honestly at that dispatch when the api carries captures and the call has
   keywords/a spread -- in `emit_calls.py` around `_lower_call`'s nested
   check and `_emit_generator_start_call`. Not in the test file (no shape
   pinned until it builds).
3. Method post-pack fill when the pre-pack padding ran: the dict packs empty
   (values were consumed by position pre-pack), so a keyword naming a
   keyword-only slot after the pack in that sub-shape takes its default
   instead -- pre-existing method-padding behaviour, unchanged here.

## PARKED (2026-12-13, owner directive): cold-resume state

Parked by owner directive 2026-12-13; accumulated work lands to master as-is
and this task resumes later from this section. Claim
`a20ce-gir-selfhost-worklist` (not released/renewed by the parked worker),
worktree `work/a20ce-gir-selfhost-worklist`,
branch `work/a20ce-gir-selfhost-worklist`, base `a50d08fb2` (master
2026-12-13 03:22). Master has since moved (incl. a6ab8d09e at 05:46 and an
09:09 integrate tip): expect landing dedupe, especially the runtime hunks
(already in master via a6ab8d09e -- drop this branch's duplicate if master
wins) and unknown_decl_check v2 (below).

### Commits on this branch

- `ceacf8f18` (round 1): collapsed zero-positional spread + method/inner
  generator spreads + post-pack `**kw` fill + `fire.py` async-runtime port
  (sibling 9cca6c7ca fire.py hunk) + 11 new regression shapes in
  `test_gir_selfhost_worklist_part2_part4.py`. Evidence then: reference 6/6,
  compiler 39/39, covering spread tests pass (part8-part1 3/3,
  missing-required 15/15, unexpected-key 6/6, method-call 12/12,
  interp double-star 8/8), `suite.py stdlib` stdlib-syntax PASS
  (MEMLIMIT_GB=8 rerun after a 4 GB RESOURCE cap; stdlib-dylib disabled).
- `73dfdc089` (round-2 checkpoint): `mojo_dyn_cm_*` registered-file
  enter/exit port in `runtime/fire_runtime.c` -- provenance: the with-open
  hunks of a6ab8d09e (external lane), re-derived onto this base. Runtime
  only; that commit carries no emit-side with-open hunks (checked). The
  `mojo_box_none_if_null` hunk from the same commit is a different locus
  (None-box locals) and was NOT ported.
- `a96a9bb70` (round-2 checkpoint): `unknown_decl_check.py` v2, ported
  wholesale from p9p2's worktree
  (`a20-gir-selfhost-worklist-part9-part2/unknown_decl_check.py`, its
  uncommitted 475-line v2; the committed 374-line base here, on master and
  on cc2's branch is identical pre-port). No `|` unions on the check path,
  per-type field-name cache, indexed `_as_list` iteration, `_as_str(n.name)`
  final filter. A partial variant (de26875e9, "memberships must not lower
  to int dispatch", 410 lines) also exists on another lane's branch --
  dedupe at landing, this port is the most complete of the three.
- `66a707efc` (round-2 checkpoint): capturing-nested-generator
  capture-splitting in `_emit_generator_start_call` (`emit_calls.py`).
- The park commit carrying this doc move (bugs/hard -> bugs/xhard) sits on
  top of the four above; its hash is the branch tip at park time.

### Binary input-reading failure: staged classification (measured)

- Stage (a) dyn-cm file enter -- FIRST and live. Round-1 binary (built from
  ceacf8f18's tree, memslot --gb 30, peak 14.5 GB) failed EVERY program at
  input reading: `Error reading <file>: object does not support the context
  manager protocol` (also on a trivial two-line program and funcs/28).
  Reference baseline on this base, measured before the port: compiled
  `with open(...)` shapes rc=1 while plain `open().read()` and the
  interpreter matched CPython. After 73dfdc089: reference compiled
  with-open read / write+read / line-iteration all match CPython
  (batch3, 2026-12-13). Binary-side re-verification is PENDING (no rebuild
  was done before the park).
- Stage (b) unknown-declaration -- expected underneath (a) (the sibling
  part9-part2 binary, whose input reading worked, crashed there on every
  program; this base's unknown_decl_check was the pre-v2 374-line file).
  Ported as a96a9bb70. Verified at park on the reference path only:
  `test_unknown_decl_check.py` PASS (rc=0), and the generated C for
  unknown_decl_check.py contains zero `mojo_or_word` and zero
  `mojo_in_dispatch_int`. Binary-side PENDING.
- Stage (c) further loci may surface after (a)+(b): a6ab8d09e bundles other
  self-host fixes (None-box locals, virtual-dispatch plan, census param
  types, split-borrow) that were NOT ported -- only its with-open hunks.
  If the post-rebuild ladder fails at a new stage, port from a6ab8d09e by
  locus/file (its stat is in `git show a6ab8d09e`).

### Capturing nested generator + `**` (round-2 item 2): implemented, partially measured

66a707efc splits coro's trailing `__cap_<name>` box-handle args
(`_apply_nested_async_capture` appends the captured name at call sites,
the handle param trails the user params) off the user call in
`_emit_generator_start_call`, binds/pads/packs user slots only, then
appends the capture pairs last (both binder and positional paths).
Measured build+run vs CPython (batch artifacts; console was lost to a
daemon stop and verdicts recovered by rerunning the built exes):
`cap_plain`, `cap_star_literal`, `cap_spread`, `cap_explicit_kw`,
`cap_spread_only`, `cap_no_star_spread`, `cap_in_method` -- all SAME.
Remaining measured gaps, NOT pinned in the test file:

- `cap_kwonly_spread` DIFF: `def gen(n, *xs, b=5, **kw)` capturing +
  `gen(2, 3, **{"b": 7, "a": 1})` printed `17` (b's default) and yielded
  the spread dict as an `*xs` element (heap pointer). The binder's
  trailing-stars guard (`emit_calls.py` ~557, star_slot < len(param_names))
  declines any kwonly-after-pack name, and the positional fallback packs
  the spread dict. Locus: that guard / a generator-start vararg-spread
  binding (the free-function `_bind_vararg_spread_call` shape). This gap
  is not capture-specific -- it is the guard's model.
- `cap_param` / `cap_param_plain` rc=1 crash (empty stdout) even WITHOUT
  a spread: capturing an enclosing PARAMETER (`def main(seed=10)` +
  nested gen reading `seed`). Likely pre-existing in coro's capture-plan
  parameter branch (`_apply_nested_async_capture` param case in
  `mojo/middle/coro.py`) -- outside the `**` scope; disposition on resume:
  measure plain-capture-param on a clean baseline, then fix there or file
  it out of this doc explicitly.

### Exact remaining steps on resume

1. Rebuild the binary from the branch tip: `python3 tools/memslot.py --gb 30
   --minutes 120 --label a20ce-gir-selfhost-worklist -- /opt/homebrew/bin/python3
   tools/selfhost_probe.py build <ABSOLUTE out dir>` (relative out dirs
   resolve inside the probe temp dir and lose the binary). Ladder x3 for
   determinism: trivial two-line program, a `with open()`-reading program,
   `--dump-full` on a small file. Classify the first failing stage again
   (see staging above; a6ab8d09e is the port source per locus).
2. Probe the doc's six shapes + funcs/28
   (`tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`) with
   `tools/selfhost_probe.py probe -v`, recording per shape bound-by-name
   vs declined (static reading: all six bind by name in
   `_try_lower_call_with_dict_spreads`; the `_kwp` read is unreachable for
   them -- confirm or correct from the binary). Then the Done-when:
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4.py`
   must pass all three halves.
3. Pin capturing shapes in the test file's FAMILY_PROGRAMS (plain/star/
   spread at minimum; compiler half) and re-measure cap_kwonly_spread and
   cap_param_plain above.
4. Covering spread tests (names in the round-1 Status) + `python3
   tools/suite.py stdlib` exit 0 (MEMLIMIT_GB=8 rerun acceptable, say so)
   on the round-2 checkpoints -- NOT yet run at park time (only
   test_unknown_decl_check and the batch3 shapes ran).
5. Doc deletion ONLY if the Done-when passes fully AND item 2's remaining
   gaps are landed or precisely dispositioned out of this doc's scope;
   then `python3 tools/dangling_doc_refs.py --ratchet` clean (at park time
   it was red only on pre-existing citations of the sibling-deleted
   CODEGEN_prelude_sort_is_not_resolved doc, baseline not updated here).

### Blockers and unverified caveats at park time

- memslot queue saturation throughout round 2 (30+ tickets ahead; single
  admissions took ~30-70 min). One combined batch's console output was
  lost to a daemon stop; verdicts were recovered from build artifacts and
  a rerun writing its own log file (`.tmp/a20ce_batch3.log`, untracked).
- UD v2 reference parity is verified only by test_unknown_decl_check and
  the generated-C zero counts; its effect inside the compiled binary is
  unverified until step 1-2 above.
- The CM exception path (`with open(...)` whose body raises ->
  `mojo_dyn_cm_exit_exc` file arm) was not measured on either engine.
- Round-2 checkpoints have no stdlib-suite verdict yet (step 4).
- No verification was run solely for this park, per the park directive.

## Status (2026-12-13, xhard-resume a20n92): kwonly-after-pack binder gap + capturing pins landed; self-host verdict still admission-blocked

Verdict: real partial fix (outcome 2). Branch
`work/a20n92-gir-selfhost-worklist-part2-pa`; unpark move `e29014122`
(`git mv` bugs/xhard -> bugs/hard, alone), this fix+Status commit on
top. The doc is NOT deleted: the Done-when self-hosted half still has
no binary measurement (build admission facts below).

### Landed state re-verified on current master (PARKED step 1)

All four PARKED checkpoints and their enablers are ancestors of the
resume HEAD (`git merge-base --is-ancestor`, measured):
`ceacf8f18` (spread family), `73dfdc089` (dyn-cm port), `a96a9bb70`
(unknown_decl_check v2), `66a707efc` (capturing capture-splitting),
plus `9cca6c7ca` (fire.py async-runtime port) and `a6ab8d09e`
(upstream self-host recovery). Do not re-land any of them.

Reference-level re-measurement of the capturing family (capturing a
LOCAL, `k = 10` in the enclosing body; plain / star-literal / spread /
explicit-kw / spread-only / no-star / in-method, typed and untyped
forms): interpreter and reference compiler match CPython on every
shape, confirming `66a707efc`'s capture-splitting on this HEAD. The
two PARKED gaps reproduce (below).

### Fix landed: keyword-only parameter between pack and `**kw` binds by name

The PARKED `cap_kwonly_spread` gap (`def gen(n, *xs, b=5, **kw)` +
`gen(2, 3, **{"b": 7, "a": 1})`, capturing) is fixed in
`_try_lower_call_with_dict_spreads` (`mojo/backend_gimple/emit_calls.py`):

- Root cause: the trailing-stars guard declined whenever the pack slot
  index was `< len(param_names)`, so a kwonly name after `*xs` declined
  and the generator-start positional fallback packed the spread DICT
  into `*xs` (measured before: `12, 3, <heap ptr>, 5, 0` where CPython
  prints `12, 3, 7, 1`). On a plain free function the same decline
  leaked `b` into `**kw` as well (`len(kw)==2`, measured).
- The binder now computes `_name_slots` -- each param name's C slot,
  skipping the pack (`_var_slot`) and dict (`kwslot`) slots -- and the
  explicit-keyword loop, spread fill loop, final unbound-slot loop and
  plain-defaults alignment all index through it. Identity for the
  previously admitted trailing-stars shapes. Name lists still carrying
  a `*` spelling, and any name/slot count mismatch, decline as before
  (before anything is lowered).
- Measured after: capturing kwonly `12,3,7,1`; free generator kwonly
  `2,3,7,1`; plain-function kwonly `1|1|7|1` then default `1|1|5|1` --
  all CPython's output.
- Generated C for `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`
  is BYTE-IDENTICAL before/after this change (temp-worktree baseline
  at `e29014122`, `compile_to_gimple` both sides, `cmp` identical).

### Pins added (`test_gir_selfhost_worklist_part2_part4.py`, +10 shapes)

Capturing plain / star-literal / spread / explicit-kw / spread-only /
no-star-spread / in-method (the PARKED step-3 minimum, plus the rest
of the measured family), `capturing_kwonly_spread`,
`generator_kwonly_spread`, and `plain_kwonly_after_pack_spread`.
Compiler-half shapes: 49 total (was 39).

### `cap_param` dispositioned OUT of this doc (measured, with locus)

Capturing an enclosing PARAMETER (not a local) still fails with NO
spread involved, so it is not this doc's `**` scope:

- Typed form builds, then the exe raises at runtime:
  `TypeError: main() missing 1 required positional argument:
  '__capsrc_seed'` -- coro's capture rewrite adds the hidden
  `__capsrc_<name>` parameter to the enclosing function
  (`mojo/middle/coro.py`, `__capsrc_` at :10504,
  `_apply_nested_async_capture` at :11107) but the `main()` call site
  never supplies it.
- Untyped form build-refuses instead, in
  `_nested_generator_start_arg_pairs` (`emit_calls.py:1877`): the
  nested-closure path demands exactly `user_n` positional args, which
  a `*args`/`**kw` callee's plain call does not have.
- Next step for its own lane: thread the `__capsrc_` handle at the
  enclosing function's call sites in coro's capture-plan parameter
  branch, or teach the nested-closure arg assembly the pack/dict
  filling the generator-start path already has. Not pinned here (no
  shape passes to pin).

### Measured this round (reference compiler; no binary verdict -- below)

- All 49 doc-test shapes (6 + 43 family): interpreter == CPython and
  `fire.py build`+run == CPython on every shape. Oracle note: the
  typed generator shapes need a CPython with deferred annotation
  evaluation (3.14+) while executables built by 3.14/3.15 currently die
  at startup in the pre-existing stdlib-dylib `_colorize` /
  `__dataclass_fields__` initializer breakage (reproduced this round
  with a trivial `print(42)`; also measured by the a20n84 lane), so
  the shapes were measured with a 3.12-built compiler/dylib against a
  3.15 CPython oracle. Under a single 3.12 interpreter the doc test
  itself reads: reference half PASS (6/6), compiler half FAIL only on
  the typed-annotation shapes' CPython-oracle rows (compiled outputs
  all correct) -- the same rows that fail on the pre-change tree.
- Covering spread tests: `test_dict_spread_missing_required` 15/15,
  `test_dict_spread_unexpected_key` 6/6,
  `test_dict_spread_method_call` 12/12,
  `test_gir_selfhost_worklist_part8_part1` 3/3 OK,
  `test_interp_double_star_spread_binding` 8/8 under the default
  interpreter (5/8 under 3.12, oracle-message rows only).
- Doc ratchet (`tools/dangling_doc_refs.py --ratchet`): output
  byte-identical at the move commit and after this fix (zero NEW
  citations from this slice; the red rows are pre-existing, including
  sibling docs citing this doc's pre-move `xhard/` path).
- `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`: exit 0 --
  `stdlib-syntax` PASS (peak 4.3 GB), `stdlib-dylib` registry-DISABLED,
  not run. This also discharges the PARKED step-4 stdlib debt.

### Self-host build: admission-blocked, no probe verdict claimed

A gb30 build from this tree was enqueued (`tools/memslot.py --gb 30
--minutes 120`, absolute out dir under this worktree's `build/`):
ticket 3001, 10 ahead at enqueue with system used 105.2 GB against
the 120 GB cap; after ~20 min it stood 5 ahead (heads holding process
through). The wrapper tree (bash + memslot, each pid identified by
`ps` before SIGTERM) was killed by exact pid; ticket 3001 is gone
from the ledger and no `mojo_selfhost` binary was produced. Per the
PARKED staging, the dyn-cm (73dfdc089) and unknown-decl v2 (a96a9bb70)
ports are on master, so the post-rebuild ladder starts at stage (c)
-- but that is UNVERIFIED until a build actually runs. No probe
verdict, bound-by-name reading, or `_kwp` value is claimed.

### Exact remaining steps (integrator, in order)

1. When the memslot FIFO clears (system used at or below ~90 GB, the
   gb30 tickets ahead gone): rebuild from this branch tip with an
   ABSOLUTE out dir, `tools/memslot.py --gb 30 --minutes 120 -- python3
   tools/selfhost_probe.py build <abs-dir>`. Ladder x3: trivial
   two-line program, a `with open()`-reading program, `--dump-full`
   on a small file; classify any first failing stage (PARKED staging;
   `a6ab8d09e` is the per-locus port source).
2. Probe the six shapes + `funcs/28` with `selfhost_probe.py probe -v`,
   recording bound-by-name vs declined per shape (static reading: all
   six bind by name; confirm or correct from the binary).
3. `SELFHOST_OUT=<abs-dir> python3
   test_gir_selfhost_worklist_part2_part4.py` must pass all three
   halves (needs the `_colorize` dylib breakage fixed upstream of it,
   or an interpreter pairing whose oracle and dylib both work).
4. Only then delete this doc (from `bugs/hard/`) in the same commit
   and run `python3 tools/dangling_doc_refs.py --ratchet` to zero NEW
   citations. `cap_param` stays dispositioned out above regardless.

## Status (2026-12-15, lane a20n479 census-interim: descendants census + reference/compiler halves fresh PASS; sole gb30 build next)

Branch `work/a20n479-gir-selfhost-worklist-part2-pa`, base
`f6c620b76`. Census-first entry; this umbrella doc is NOT deleted
(part4-part3 is still present, below, and the Done-when self-hosted
half has no binary yet on this base).

- **Descendant census (fresh, this worktree):**
  `GIR_selfhost_worklist-part2-part4-part1.md` **ABSENT** — closed
  by a20n439, deletion `ccde47e27`, `git merge-base
  --is-ancestor ccde47e27 HEAD` TRUE.
  `GIR_selfhost_worklist-part2-part4-part2.md` **ABSENT** — closed
  by a20n438, deletion `51467edc4`, ancestor TRUE.
  `GIR_selfhost_worklist-part2-part4-part3.md` **PRESENT** —
  partial-blocked per its a20n472 Status (read here, not edited by
  this lane): sole gb30 build gcc-red pre-probe on 7 external
  `_is_instance` int-conversion errors.
  This umbrella `GIR_selfhost_worklist-part2-part4.md` **PRESENT**.
- **Ctor locus ancestry (re-verified this round):** a20n470's fix
  `ac0b60267` ("mojo_set_copy dispatches on runtime kind; GimpleGen
  None-sentinel params unannotated", 2026-12-15 05:48) IS an
  ancestor of HEAD (`git merge-base --is-ancestor` TRUE; contained
  in `master` and this branch). At a20n472's round it was not yet
  an ancestor, so that wall's ancestry blocker is cleared; its
  build/probe effect is measured by the build below, not claimed
  here. The `_is_instance` gcc wall (owned by lane a20n470) is the
  expected pre-probe blocker — measured or cleared by that build.
- **Reference-half verification (fresh, gb8 memslot):**
  `python3 tools/memslot.py --gb 8 --minutes 60 --label
  a20n479-ref-half -- python3
  test_gir_selfhost_worklist_part2_part4.py`: `PASS: reference,
  6 shapes match CPython`, `PASS: compiler, 49 shapes match
  CPython`, exit 1 only at the by-design `SELFHOST_OUT` unset
  self-hosted half; peak 1.0 GB, ceiling 8.0 GB.

Next in this lane: the sole gb30 fleet-form build MEASURE
(absolute out dir, no nested memcap, no `--no-cache`, no
sibling/CAS binary probed), then the build result recorded
verbatim in a dated Status below and, only if part4-part3 closes
AND this doc's Done-when is met, deletion of this doc.

## Status (2026-12-15, lane a20n479 final: census + reference/compiler PASS fresh; sole gb30 build gcc-red pre-probe on the 7 external _is_instance errors — doc stays)

Verdict: partial (census-interim commit `fa1ed0481` plus this
entry). No production code changed. This umbrella doc is NOT
deleted: part4-part3 is still PRESENT (below) and this doc's
Done-when self-hosted half has no binary on this base.

- **Census (fresh, unchanged since the interim commit):**
  part4-part1 ABSENT (`ccde47e27`, a20n439, ancestor TRUE),
  part4-part2 ABSENT (`51467edc4`, a20n438, ancestor TRUE),
  part4-part3 PRESENT (partial-blocked, a20n472 Status; read-only
  here, not edited by this lane), this umbrella PRESENT.
  Ctor locus: `ac0b60267` (a20n470) IS an ancestor of HEAD
  (re-verified `git merge-base --is-ancestor` TRUE).
- **Reference/compiler halves (fresh, gb8 memslot, peak 1.0 GB):**
  `PASS: reference, 6 shapes match CPython` and `PASS: compiler,
  49 shapes match CPython`; exit 1 only at the by-design
  `SELFHOST_OUT` unset self-hosted half.
- **Sole gb30 fleet-form build MEASURE (the only build this
  lane ran; no nested memcap, no `--no-cache`, no sibling/CAS
  binary probed):**
  `python3 tools/memslot.py --gb 30 --minutes 240 --label
  a20n479-part4-build -- python3 tools/selfhost_probe.py build
  /Users/mrs/net/chatgpt/claude/a20-a20n479-gir-selfhost-worklist-part2-pa/build/selfhost-a20n479`
  **exit 1, peak 17.8 GB** (ceiling 30.0 GB), no `mojo_selfhost`
  produced (out dir empty), log
  `build/selfhost-a20n479-build.log` in this worktree (608,966
  lines; head is the whole-closure gcc stderr dump,
  `Compilation failed:`). Counted from the log: exactly **7 real
  `error:` diagnostics, 1 distinct message**, first verbatim:

      myinterpreter.py:4706:58: error: passing argument 3 of
      'myinterpreter_Interpreter__is_instance' makes pointer from
      integer without a cast [-Wint-conversion]

  Sites (identical to a20n472's measurement): 4706:58, 4706:60,
  4752:65, 4775:61 x2, 4775:65, 6061:61; notes expect `char *`,
  argument is `int64_t`. Zero `collect2:` lines and no link
  diagnostics (every `ld:` grep hit is a source-comment line):
  the build died at gcc compile, before link and before any
  probe. No cas.py anomaly is claimed.
- **Discriminated as external to this locus:** `ac0b60267` is
  now an ancestor, yet the build still dies pre-probe at the
  `_is_instance` gcc wall, so the ctor locus was neither reached
  nor cleared on this base — ancestry only. No error names
  `emit_calls.py`'s binder/`_kwp` path or any spread helper;
  the wall is owned by lane a20n470. (Inference, labelled as
  such: same erased-receiver string-argument typing class
  a20n472 recorded.) No shape is claimed `identical` on a
  binary from this base; the per-shape bound-by-name vs
  declined reading and any `_kwp` value remain unmeasured.

Exact closing sequence (re-check ancestry first):

1. The `_is_instance` gcc-error family lands on master (lane
   a20n470 owns it) AND a20n470's `ac0b60267` (or its landed
   successor) is an ancestor of the then-base.
2. Sole gb30 fleet-form build again (absolute out dir, no
   `--no-cache`); binary must appear as `<abs-dir>/mojo_selfhost`.
3. Probe the six shapes + `funcs/28` with
   `tools/selfhost_probe.py probe -v`, recording bound-by-name
   vs declined per shape (static reading: all six bind by name;
   confirm or correct from the binary, and record `_kwp[0]` for
   any decline).
4. Part4-part3 closes FIRST on its own Done-when
   (`SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part3.py` exit 0, its
   doc deleted by its lane).
5. `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4.py` exit 0 (reference
   6/6, compiler 49/49, self-hosted six shapes `identical`
   rc=0). Only then DELETE this doc in the same commit, fix the
   then-live citers (at this writing: `bugs/hard/README.md:44`,
   `the list-literal-spread worklist doc (deleted, closed 2026-12-22)`;
   part4-part3's citations go with step 4 — re-check existence
   then; no `tools/suite.py` registration names this doc,
   checked this round), and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, lane a20n502 quick-close: briefed walls ancestry-checked on master; census refresh + reference PASS fresh, compiler blocked by the external _mojo_dup dylib-load wall — doc stays, no gb30 burned)

Branch `work/a20n502-gir-selfhost-worklist-part2-pa`, base
`e18876da8`. No production code changed. Ancestry was checked at
spawn, again mid-round, and again immediately before the build
decision, against master as it moved (`1cf9c3fa6` -> `39536758b`
-> `f753ddc71` at the final check, after fetching
`../mojo-swe` master each time).

**Compiled-binary walls, ancestry-checked on master:**

- `_fwg_children` fix `1bc63a1c6` (land `2e0a3be96`): ancestor of
  HEAD and of current master — LANDED, as briefed.
- gen_module int-len loci 2-3: locus2 `38352a9bb` and locus3
  `576045936` are ancestors of master, landed via `1cf9c3fa6`
  ("lane continues, fixed3 rebuild in flight"). The a20n493
  follow-on check owed by the brief: worktree
  `a20-a20n493-gir-selfhost-compiled-output-d` is clean and its
  branch tip is still `576045936`, 0 commits ahead of master —
  NO follow-on/fixed3 rebuild commit exists, so the binary
  verdict on int-len is still owed by that lane, not cleared here.
- emit_loops char* int-conversion x13 wall (a20n499 measured at
  `b44d5772e`, sole gb30 build exit 1 at C-compile): `emit_loops.py`
  has ZERO commits in `b44d5772e..master` and ZERO in
  `9569ee8ce..master` (`f753ddc71`). The wall STANDS unaddressed.
- NEW `_mojo_dup` undefined dylib-load wall (a20n500 measured at
  `9569ee8ce`, CAS cleared there by its one sanctioned genuine
  `--no-cache` rebuild reproducing identically): no fix exists on
  current master — `git grep mojo_dup` over py/c/h on master is
  empty and the `9569ee8ce..master` py/c/h diff contains no
  `mojo_dup` change. Directly re-measured on this tree below.

Per the brief, no gb30 build was burned: the emit_loops and
`_mojo_dup` walls stand by ancestry measured immediately before
the build decision, and any binary would meet the load abort.

**Descendant census (fresh, this worktree and on master):**

- `GIR_selfhost_worklist-part2-part4-part1.md` **ABSENT** —
  closed by a20n439, deletion `ccde47e27`, ancestor TRUE.
- `GIR_selfhost_worklist-part2-part4-part2.md` **ABSENT** —
  closed by a20n438, deletion `51467edc4`, ancestor TRUE.
- `GIR_selfhost_worklist-part2-part4-part3.md` **PRESENT** —
  partial-blocked per its a20n500 Status (read here, not edited
  by this lane): same emit_loops + `_mojo_dup` walls.
- This umbrella `GIR_selfhost_worklist-part2-part4.md` **PRESENT**.
- Citers re-verified (brief said README:44 -> ~41 and
  part2-part2 :15/949): `bugs/hard/README.md:42` is this doc's
  row (part4-part3 row is :41, same on HEAD and master);
  `the list-literal-spread worklist doc (deleted, closed 2026-12-22)` cites this
  doc (its closing sequence near :950 still cites the stale
  `...-part2-part4.md:15` / `README:41` numbers — drift recorded,
  not edited here). No `tools/suite.py` registration names this
  doc (checked this round).

**Fresh gb8 measurements on this tree (base `e18876da8`):**

- Named test, `SELFHOST_OUT` unset, under
  `tools/memslot.py --gb 8 --minutes 60 --label a20n502-ref-half`:
  `PASS: reference, 6 shapes match CPython`; then compiler half
  FAIL — all 49 shapes (6 + 43 family) compiled exes give blank
  stdout, rc=-6 (SIGABRT) where CPython prints its value rc=0;
  peak 1.1 GB, ceiling 8.0 GB, child exit 1. The test returns at
  the compiler half, so the self-hosted half was not reached.
  This corrects the a20n479-era expectation (compiler 49/49 at
  its base): the whole compiled engine now aborts at load,
  spread or no spread (the family includes no-spread generator
  shapes, all rc=-6).
- Written-kwarg control `label(name="x")` (the a20n500 control),
  `fire.py build` under gb8: build rc=0, peak 0.1 GB; the exe
  dies before any program code: `dyld: symbol not found in flat
  namespace '_mojo_dup'`, rc=134 (CPython prints `x`).
  `nm -u build/libmojostdlib.arm64.dylib` on this tree shows
  `_mojo_dup` undefined. No `--no-cache` was used this round
  (a20n500 already cleared CAS suspicion with its sanctioned
  genuine rebuild at its base; the normal builds here reproduce
  the identical undefined symbol and abort).
- Ratchet: `python3 tools/dangling_doc_refs.py --ratchet` rc=0
  before this edit (no file gained a citation); re-run after.

Disposition: **doc STAYS; citers untouched.** No shape is claimed
`identical` on a binary from this base; no per-shape
bound-by-name vs declined reading and no `_kwp` value are claimed
(static reading still: all six bind by name in
`_try_lower_call_with_dict_spreads`).

Exact closing sequence (re-check ancestry of all three fixes
against the then-master first): (1) a20n493's emit_loops x13 fix
landed AND its int-len fixed-rebuild binary verdict recorded,
AND the `_mojo_dup` dylib-load wall fixed at its locus;
(2) written-kwarg control prints `x` and the compiler half
passes; (3) sole gb30 fleet-form build (absolute out dir, no
nested memcap, no `--no-cache`, no sibling/CAS binary probed),
binary at `<abs-dir>/mojo_selfhost`; (4) six-shape probes +
`funcs/28` with `tools/selfhost_probe.py probe -v` (record
bound-by-name vs declined per shape and `_kwp[0]` on any
decline); (5) part4-part3 closes FIRST on its own Done-when
(`SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4_part3.py` exit 0, its doc
deleted by its lane — its a20n500 Status records the same
sequence); (6) `SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4.py` exit 0 (reference 6/6,
compiler 49/49, self-hosted six shapes `identical` rc=0). Only
then DELETE this doc in the same commit, fix the then-live
citers (at this writing `bugs/hard/README.md:42`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)` — re-check
then), and run `python3 tools/dangling_doc_refs.py --ratchet`
to zero-NEW.

## Status (2026-12-15, lane a20n506 quick-close: briefed walls ancestry-checked on master; census refresh + reference/compiler halves PASS fresh gb8, control prints x; emit_loops x13 + int-len fixed4 verdict still stand — doc stays, no gb30 burned)

Branch `work/a20n506-gir-selfhost-worklist-part2-pa`, base
`903f543ae` (= master at spawn, after `git fetch mainrepo master`,
and again at the pre-build-decision re-check: FETCH_HEAD ==
`903f543ae`). No production code changed. Ancestry was checked at
spawn, mid-round, and again immediately before the build decision.

**Compiled-binary walls, ancestry-checked on master:**

- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d`, landed
  `a7e7ae49a`, ancestor of HEAD/FETCH_HEAD (`git merge-base
  --is-ancestor` TRUE). Fresh proof below (control prints `x`).
- emit_loops char* int-conversion x13 wall (a20n499 measured at
  `b44d5772e`): `mojo/backend_gimple/emit_loops.py` has ZERO
  commits in `b44d5772e..master` and in `b44d5772e..FETCH_HEAD`.
  The wall STANDS unaddressed; lane a20n493 owns it.
- int-len fixed-rebuild binary verdict: lane a20n493's branch
  tip is still `85bff83a3` (locus4) — `git log
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` is
  empty (NO follow-on commits beyond `85bff83a3`), the tip is
  an ancestor of master (0 ahead, 118 behind), and its worktree
  is clean at `85bff83a3`. The fixed4 rebuild verdict is still
  OWED: `build/selfhost-a20n493-fixed4/` in that worktree is
  empty and its build log is 2 lines (memslot wait + memcap
  header only, no binary, no verdict); nothing is recorded past
  `dee12e47b`'s "fixed4 building" (also an ancestor). The
  fixed3 binary there is pre-locus4 (its log: built, peak
  17.1 GB, child exit 0, no probe verdict recorded) — not a
  master-tree verdict. Not cleared.

Per the brief, no gb30 build was burned: the emit_loops and
int-len walls stand by ancestry measured immediately before
the build decision.

**Descendant census (fresh, this worktree):**

- `GIR_selfhost_worklist-part2-part4-part1.md` **ABSENT** —
  closed by a20n439, deletion `ccde47e27`, ancestor TRUE.
- `GIR_selfhost_worklist-part2-part4-part2.md` **ABSENT** —
  closed by a20n438, deletion `51467edc4`, ancestor TRUE.
- `GIR_selfhost_worklist-part2-part4-part3.md` **PRESENT** —
  partial-blocked per its a20n505 Status (read here, not edited
  by this lane): `_mojo_dup` cleared there, emit_loops x13 +
  int-len fixed4 verdict still stand, no gb30 burned.
- This umbrella `GIR_selfhost_worklist-part2-part4.md` **PRESENT**.
- Citers re-verified (brief said README:41-ish and
  part2-part2 :15/949): `bugs/hard/README.md:41` is the
  part4-part3 row and `:42` is this umbrella's row;
  `the list-literal-spread worklist doc (deleted, closed 2026-12-22)` cites
  this doc (its closing sequence near :949 still cites the
  stale `...-part2-part4.md:15` / `README:41` numbers — drift
  recorded, not edited here). No `tools/suite.py` registration
  names this doc (checked this round).

**Fresh gb8 measurements on this tree (base `903f543ae`):**

- Named test, `SELFHOST_OUT` unset, under
  `tools/memslot.py --gb 8 --minutes 60 --label a20n506-ref-half`:
  `PASS: reference, 6 shapes match CPython`,
  `PASS: compiler, 49 shapes match CPython`; exit 1 only at the
  by-design `SELFHOST_OUT` unset self-hosted half; peak 1.1 GB,
  ceiling 8.0 GB, child exit 1.
- Written-kwarg control `label(name="x")`
  (`def label(name, sep="", tail=""): return name + sep + tail`),
  `fire.py build` under gb8 (`--label a20n506-control`): build
  rc=0; the compiled exe prints `x` rc=0, exactly CPython;
  `nm -u build/libmojostdlib.arm64.dylib` shows no `_mojo_dup`
  undefined.
- Ratchet before this edit: `python3
  tools/dangling_doc_refs.py --ratchet` rc=0 (539 `bugs/`-prefixed
  across 130 files, 90 bare across 46 files, all at or below
  baseline); re-run after.

Disposition: **doc STAYS; citers untouched.** No shape is claimed
`identical` on a binary from this base; no per-shape
bound-by-name vs declined reading and no `_kwp` value are claimed
(static reading still: all six bind by name in
`_try_lower_call_with_dict_spreads`).

Exact closing sequence (re-check ancestry of both fixes against
the then-master first): (1) an emit_loops x13 fix landed AND
the int-len fixed-rebuild (fixed4 or successor) binary verdict
recorded on a master tree; (2) written-kwarg control prints `x`
(green on `903f543ae`, re-run then); (3) sole gb30 fleet-form
build (`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-dir>`), binary at
`<abs-dir>/mojo_selfhost`; (4) six-shape probes + `funcs/28`
with `tools/selfhost_probe.py probe -v` (record bound-by-name
vs declined per shape and `_kwp[0]` on any decline);
(5) part4-part3 closes FIRST on its own Done-when
(`SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4_part3.py` exit 0, its doc
deleted by its lane); (6) `SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4.py` exit 0 (reference 6/6,
compiler 49/49, self-hosted six shapes `identical` rc=0). Only
then DELETE this doc in the same commit, fix the then-live
citers (at this writing `bugs/hard/README.md:42`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)` — re-check
then), and run `python3 tools/dangling_doc_refs.py --ratchet`
to zero-NEW.

## Status (2026-12-15, lane a20n669 census-interim: SPLIT census vs HEAD `96b85232a`; n542 ancestry FIRST — tip still exactly `dc2381982`, 0 beyond/0 unique, remaining fixes uncommitted-only in its tree, none on master)

Branch `work/a20n669-gir-selfhost-worklist-part2-pa`, HEAD
`96b85232a` == master (`git fetch mainrepo master` FETCH_HEAD
== HEAD at this check). No production code changed. This
census commit lands first, before the fresh reference half;
the final Status below supersedes the build decision.

**SPLIT descendant census vs HEAD (fresh, this worktree):**

- SPLIT line 1 names only
  `GIR_selfhost_worklist-part2-part4-part3` as the open child.
- `GIR_selfhost_worklist-part2-part4-part1.md` **ABSENT** —
  closed by a20n439, deletion `ccde47e27`, ancestor of HEAD
  TRUE.
- `GIR_selfhost_worklist-part2-part4-part2.md` **ABSENT** —
  closed by a20n438, deletion `51467edc4`, ancestor TRUE.
- `GIR_selfhost_worklist-part2-part4-part3.md` **PRESENT**
  in `bugs/focus/` (its own SPLIT line reports its children
  closed; read-only here, not edited by this lane).
- This umbrella `GIR_selfhost_worklist-part2-part4.md`
  **PRESENT**. Umbrella deletion is therefore blocked on
  part4-part3 regardless of this lane's reference results.
- Citers re-verified: `bugs/hard/README.md:41` (part4-part3
  row) and `:42` (this umbrella's row);
  `the list-literal-spread worklist doc (deleted, closed 2026-12-22)` cites
  this doc. No `tools/suite.py` registration names this doc
  or its test (grep count 0 this round).
- Ratchet before this edit: `python3
  tools/dangling_doc_refs.py --ratchet` rc=0 (539
  `bugs/`-prefixed across 130 files, 90 bare across 46
  files, all at or below baseline); re-run after.

**n542 ancestry FIRST (read-only git only; sibling tree and
processes never touched, waited on, killed, or built from):**

- emit_loops x13 CLEARED, as briefed: fix `dc2381982`
  ("pin `_gen_for_list` return -> int") ancestor of HEAD
  TRUE, landed via `abf8ed030` (ancestor TRUE). Master's
  later `emit_loops.py` touches in `b44d5772e..HEAD` are
  exactly `dc2381982`, `b78cb6562` (proven-int fold, via
  merge `3a4250f47`) and that merge; the `dc2381982..HEAD`
  `emit_loops.py` diff is 149 lines with 0 hits for
  `_gen_for_list`, `_slit`, `_eci`, `DBG53` or
  `_async_value_api` — discriminated, not a remaining fix.
- Successor lane a20n542
  (`work/a20n542-gir-selfhost-compiled-output-d`): branch tip
  is still exactly `dc2381982b5ebe3d5723e47668a71eb24facee3c`
  — ZERO commits beyond `dc2381982`, ZERO unique commits vs
  HEAD/master, tip is an ancestor of HEAD. No NEW follow-on
  commits exist. `git log dc2381982..HEAD` on the
  compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08)) is
  empty (count 0), and `git diff dc2381982..HEAD` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py` and
  `mojo/tsolve/solve.py` is 0 lines; the same diff range
  over `emit_calls.py`/`emit_exprs.py`/`module_gen.py` has
  0 added-line hits for `_slit`, `DBG53`, `_eci` or
  `_async_value_api`.
- Remaining loci still read the old form on HEAD, the n542
  tip and master (all three verified `git show <rev>:...`
  this round): `_eci` presence at `comptime.py:2237` still
  `v = bindings.get(node.name)` (BinOp-left-drop family);
  coro refuse-multi-slot still `if callee is not None:`,
  with `DBG53` at 0 hits in committed `*.py` on HEAD
  (funcs/26+g shapes); tsolve `mul_of` still `if rep is not
  None:` (q4 family); and `module_gen.py:8594-8595` still
  `if _aapi is not None:` for `_async_value_api`. A
  read-only `git status` of the sibling worktree shows its
  candidate fixes are still uncommitted working-tree edits
  only (modified `comptime.py`/`coro.py`/`solve.py`; no
  `module_gen.py` edit yet, matching the briefed "queued
  after build6") — none is committed, none is on master,
  and none is claimed here as a verdict.
- Previously cleared walls stay cleared by ancestry:
  `_mojo_dup` fix `f08fd5e7d` and `_fwg_children` fix
  `1bc63a1c6` are both ancestors of HEAD.

Disposition at census: **doc STAYS.** The reference half and
the pre-build re-check follow in the final Status; no gb30
decision is taken on this interim alone.

## Status (2026-12-15, lane a20n669 final: census `c72ff5140` + reference/compiler halves and structural pins PASS fresh gb8; remaining n542 binary walls re-checked pre-decision vs master `685b3beb2` and stand — doc stays, NO gb30 burned)

Branch `work/a20n669-gir-selfhost-worklist-part2-pa`, census
commit `c72ff5140` on base `96b85232a`. No production code
changed. Verdict: **partial** (fresh reference evidence;
Done-when self-hosted half still has no binary verdict, and
part4-part3 is still PRESENT, so umbrella deletion is
blocked twice over).

**Fresh gb8 measurements on this tree (`SELFHOST_OUT` unset):**

- Named test under `tools/memslot.py --gb 8 --minutes 60
  --label a20n669-ref-half`: `PASS: reference, 6 shapes match
  CPython`, `PASS: compiler, 49 shapes match CPython`; exit 1
  only at the by-design unset self-hosted half; peak 1.1 GB,
  ceiling 8.0 GB. The compiler-half PASS also re-proves the
  compiled engine loads and runs spread shapes at this base
  (no `_mojo_dup`-class load abort).
- Structural pins, each gb8 memslot, all PASS exit 0:
  `test_dict_spread_missing_required.py` 15/15 (peak 0.4 GB);
  `test_dict_spread_unexpected_key.py` 6/6 (peak 0.4 GB);
  `test_dict_spread_method_call.py` 12/12 (peak 0.4 GB);
  `test_gir_selfhost_worklist_part8_part1.py` 3/3 OK
  (peak 0.2 GB);
  `test_interp_double_star_spread_binding.py` 8/8
  (peak 0.0 GB).
- Ratchet before this edit: rc=0, no file gained a citation
  (539 `bugs/`-prefixed across 130 files, 90 bare across 46
  files, all at or below baseline); re-run after.

**Pre-build re-check (immediately before the build decision,
`git fetch mainrepo master` FETCH_HEAD `685b3beb2` — master
moved `96b85232a..685b3beb2` mid-round on formal-only lands;
read-only git only on the sibling, tree/processes never
touched):** n542 tip still exactly `dc2381982`, 0 commits
beyond it, 0 unique vs FETCH_HEAD; `dc2381982` ancestor of
FETCH_HEAD TRUE; `dc2381982..FETCH_HEAD` diffs over
`comptime.py`/`coro.py`/`tsolve/solve.py`, the
compiled-output doc, and added-line hits for `_slit`/`DBG53`/
`_eci`/`_async_value_api` in
`emit_calls.py`/`emit_exprs.py`/`module_gen.py` are all 0
lines/hits; FETCH_HEAD loci still read `bindings.get`
(`comptime.py:2237`), `if callee is not None:` (coro
refuse-multi-slot), `if rep is not None:` (tsolve `mul_of`)
and `if _aapi is not None:` (`module_gen.py:8594-8595`);
`DBG53` 0 hits in committed `*.py` on FETCH_HEAD; sibling
status still shows only the three uncommitted modified files
(`comptime.py`/`coro.py`/`solve.py`), no `module_gen.py`
edit. emit_loops in `b44d5772e..FETCH_HEAD` remains exactly
`dc2381982` + discriminated `b78cb6562` + merge `3a4250f47`.

Per the brief, **no gb30 build was burned** — explicit skip
justification: the binary now links rc0 (emit_loops x13
cleared; a20n619/a20n620 sole gb30 builds from master trees
linked rc0), so a build from this tree would only re-measure
a20n620's RED on that rc0-linked binary (print-separator/
`_slit` rc0 DIFFERENT on funcs/41/43, coro
refuse-multi-slot rc1 on funcs/26+g) plus a20n619's corpus
10/18 RED (BinOp-left-drop rc0 diffs, q4 tsolve rc139,
subscriptable/unpack remainders incl. the
`_async_value_api` site). It cannot yield the six shapes
`identical` rc=0, and part4-part3's presence blocks umbrella
deletion regardless. No `--no-cache` used (no cas.py bug
proven this round). No shape is claimed `identical` on a
binary from this base; no bound-by-name vs declined reading
and no `_kwp[0]` value are claimed (static reading still:
all six bind by name in `_try_lower_call_with_dict_spreads`).

Exact closing sequence (re-check ancestry of every n542 fix
against the then-master FIRST, before queueing any build;
successor lane a20n542 owns the compiled-output remainders):
(1) a20n542 lands on master AND records a master-tree binary
verdict for: BinOp `_eci` presence fix, DBG53/coro
refuse-multi-slot fix, print-separator/`_slit` fix, q4
tsolve fix, and subscriptable/unpack remainders (incl.
`_async_value_api` truthiness at `module_gen.py:8594-8595`)
— the emit_loops x13 half of prior rounds is done
(`dc2381982` via `abf8ed030`); (2) sole gb30 fleet-form
build (`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-dir>`), binary at
`<abs-dir>/mojo_selfhost`; (3) six-shape probes + `funcs/28`
with `tools/selfhost_probe.py probe -v` (record bound-by-name
vs declined per shape and `_kwp[0]` on any decline);
(4) part4-part3 closes FIRST on its own Done-when
(`SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4_part3.py` exit 0, its
doc deleted by its lane); (5) `SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4.py` exit 0 (reference
6/6, compiler 49/49, self-hosted six shapes `identical`
rc=0). Only then DELETE this doc in the same commit, fix the
then-live citers (at this writing `bugs/hard/README.md:42`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)` —
re-check then), and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: **doc STAYS; citers untouched.**

## Status (2026-12-15, lane a20n680 census-interim: SPLIT census vs HEAD `3488401e3`; n542 ancestry FIRST — `1d3fba2a5` NOT ancestor of master, tip exactly it, 0 beyond/1 unique, remaining walls stand)

Branch `work/a20n680-gir-selfhost-worklist-part2-pa`, HEAD
`3488401e3` == master == `FETCH_HEAD` (`git fetch mainrepo
master` at this check). No production code changed. This
census commit lands first, before the fresh reference half;
the final Status below supersedes the build decision.

**SPLIT descendant census vs HEAD (fresh, this worktree):**

- SPLIT line 1 names only
  `GIR_selfhost_worklist-part2-part4-part3` as the open child.
- `GIR_selfhost_worklist-part2-part4-part1.md` **ABSENT** —
  closed by a20n439, deletion `ccde47e27`, ancestor of HEAD
  TRUE.
- `GIR_selfhost_worklist-part2-part4-part2.md` **ABSENT** —
  closed by a20n438, deletion `51467edc4`, ancestor TRUE.
- `GIR_selfhost_worklist-part2-part4-part3.md` **PRESENT**
  in `bugs/focus/` (its own SPLIT line reports its children
  closed; read-only here, not edited by this lane).
- This umbrella `GIR_selfhost_worklist-part2-part4.md`
  **PRESENT**. Umbrella deletion is therefore blocked on
  part4-part3 regardless of this lane's reference results.
- Parent `GIR_selfhost_worklist-part2.md` SPLIT lists
  part2-part2 + part2-part4; part2-part2's own sub-children
  are closed (`51a2237de`/`5415aa2cf` ancestors, pin tests
  `test_gir_selfhost_worklist_part2_part1.py` /
  `_part2_part2.py` present).
- Citers re-verified: `bugs/hard/README.md:41` (part4-part3
  row) and `:42` (this umbrella's row);
  `the list-literal-spread worklist doc (deleted, closed 2026-12-22)` cites
  this doc. No `tools/suite.py` registration names this doc
  or its test (grep count 0 this round).
- Ratchet before this edit: `python3
  tools/dangling_doc_refs.py --ratchet` rc=0 (539
  `bugs/`-prefixed across 130 files, 90 bare across 46
  files, all at or below baseline); re-run after.

**n542 ancestry FIRST (read-only git only; sibling tree and
processes never touched, waited on, killed, or built from;
the sibling working tree was not inspected this round):**

- emit_loops x13 CLEARED, as briefed: fix `dc2381982`
  ("pin `_gen_for_list` return -> int") ancestor of HEAD
  TRUE, landed via `abf8ed030` (ancestor TRUE). Master's
  later `emit_loops.py` touches in `b44d5772e..HEAD` are
  exactly `dc2381982`, `b78cb6562` (proven-int fold, via
  merge `3a4250f47`) and that merge; the `dc2381982..HEAD`
  `emit_loops.py` diff is 149 lines with 0 hits for
  `_gen_for_list`, `_slit`, `_eci`, `DBG53` or
  `_async_value_api` — discriminated, not a remaining fix.
- Successor lane a20n542
  (`work/a20n542-gir-selfhost-compiled-output-d`): branch tip
  is still exactly
  `1d3fba2a5515b2b2dbedc1e9065c4fd6d09f0146` — ZERO commits
  beyond it, 1 unique commit vs HEAD/master (417 behind),
  NOT an ancestor of HEAD/master/FETCH_HEAD. No NEW
  follow-on commits exist beyond `1d3fba2a5`. Its parent is
  `dc2381982`; its stat is only `comptime.py`/`coro.py`/
  `tsolve/solve.py` +46/-8 (erased-None BinOp fold q1/t5,
  refuse pass, tsolve q4 — verified identical on its
  build6 per its commit message), and it does not touch
  `module_gen.py`. Per the brief the subscript `_aapi`
  truthiness fix is in the sibling tree awaiting build7,
  then test_gimple+compile_stdlib+recount+doc Status before
  the parent lands it; none of that is claimed here.
- Remaining loci still read the old form on HEAD/master
  (all verified `git show master:...` this round):
  `_eci` presence at `comptime.py:2237` still
  `v = bindings.get(node.name)` (BinOp-left-drop family);
  coro refuse-multi-slot still `if callee is not None:` at
  `coro.py:1736,1744`; tsolve `mul_of` still
  `if rep is not None:` at `solve.py:352,356`;
  `module_gen.py:8594-8595` still `_aapi =
  _async_value_api(self, c_name)` / `if _aapi is not None:`,
  untouched by `1d3fba2a5`. Diffs `dc2381982..master` over
  `comptime.py`/`coro.py`/`tsolve/solve.py` are 0 lines;
  the compiled-output doc has 0 commits in that range;
  added lines in `emit_calls.py`/`emit_exprs.py`/
  `module_gen.py` have 0 hits for `_slit`/`DBG53`/`_eci`/
  `_aapi`/`_async_value_api` (print-separator/`_slit`
  funcs/41/43 family unchanged by ancestry; `DBG53` 0 hits
  in committed `*.py` on master).
- Previously cleared walls stay cleared by ancestry:
  `_mojo_dup` fix `f08fd5e7d` and `_fwg_children` fix
  `1bc63a1c6` are both ancestors of HEAD.

Disposition at census: **doc STAYS.** The reference half and
the pre-build re-check follow in the final Status; no gb30
decision is taken on this interim alone.

## Status (2026-12-15, lane a20n680 final: census `4484352be` + reference/compiler halves and structural pins PASS fresh gb8; remaining n542 binary walls re-checked pre-decision vs master `d53004eaf` and stand — doc stays, NO gb30 burned)

Branch `work/a20n680-gir-selfhost-worklist-part2-pa`, census
commit `4484352be` on base `3488401e3`. No production code
changed. Verdict: **partial** (fresh reference evidence;
Done-when self-hosted half still has no binary verdict, and
part4-part3 is still PRESENT, so umbrella deletion is
blocked twice over).

**Fresh gb8 measurements on this tree (`SELFHOST_OUT` unset):**

- Named test under `tools/memslot.py --gb 8 --minutes 60
  --label a20n680-ref-half`: `PASS: reference, 6 shapes match
  CPython`, `PASS: compiler, 49 shapes match CPython`; exit 1
  only at the by-design unset self-hosted half; peak 1.1 GB,
  ceiling 8.0 GB. The compiler-half PASS also re-proves the
  compiled engine loads and runs spread shapes at this base
  (no `_mojo_dup`-class load abort).
- Structural pins, each gb8 memslot, all PASS exit 0:
  `test_dict_spread_missing_required.py` 15/15 (peak 0.4 GB);
  `test_dict_spread_unexpected_key.py` 6/6 (peak 0.4 GB);
  `test_dict_spread_method_call.py` 12/12 (peak 0.4 GB);
  `test_gir_selfhost_worklist_part8_part1.py` 3/3 OK
  (peak 0.2 GB);
  `test_interp_double_star_spread_binding.py` 8/8
  (peak 0.0 GB).
- Ratchet before this edit: rc=0, no file gained a citation
  (539 `bugs/`-prefixed across 130 files, 90 bare across 46
  files, all at or below baseline); re-run after.

**Pre-build re-check (immediately before the build decision,
`git fetch mainrepo master` FETCH_HEAD `d53004eaf` — master
moved `3488401e3..d53004eaf` mid-round on a bool-return-word
land; read-only git only on the sibling, tree/processes never
touched or inspected):** n542 tip still exactly `1d3fba2a5`,
0 commits beyond it, 1 unique vs FETCH_HEAD, NOT an ancestor
of FETCH_HEAD; `dc2381982` ancestor TRUE (emit_loops x13
CLEARED via `abf8ed030`, `b78cb6562` proven-int fold
discriminated); `dc2381982..FETCH_HEAD` diffs over
`comptime.py`/`coro.py`/`tsolve/solve.py` are 0 lines, and
added-line hits for `_slit`/`DBG53`/`_eci`/`_aapi`/
`_async_value_api` in `emit_calls.py`/`emit_exprs.py`/
`module_gen.py` are 0 (325 added lines); FETCH_HEAD loci
still read `bindings.get` (`comptime.py:2237`), `if callee
is not None:` (`coro.py:1736,1744`), `if rep is not None:`
(`solve.py:352,356`) and `if _aapi is not None:`
(`module_gen.py:8594-8595`, untouched by `1d3fba2a5`);
`DBG53` 0 hits in committed `*.py` on FETCH_HEAD.

Per the brief, **no gb30 build was burned** — explicit skip
justification, re-checked immediately before this decision:
the spawn's landed+cleared condition is false on both
counts (`1d3fba2a5` and any successor are NOT on master;
the subscript `_aapi` truthiness fix is still only in the
sibling tree awaiting its build7 per the brief, and the
print-separator/`_slit` family shows 0 ancestry hits). A
build from this tree would only re-measure a20n620's RED
on the rc0-linked emit_loops-cleared binary (coro
refuse-multi-slot rc1 on funcs/26, print-separator/`_slit`
rc0 DIFFERENT on funcs/41/43) plus a20n619's corpus RED
(BinOp-left-drop rc0 diffs, q4 tsolve rc139,
subscriptable/unpack remainders incl. the `_async_value_api`
site). It cannot yield the six shapes `identical` rc=0,
and part4-part3's presence blocks umbrella deletion
regardless. No `--no-cache` used (no cas.py bug proven
this round). No shape is claimed `identical` on a binary
from this base; no bound-by-name vs declined reading and
no `_kwp[0]` value are claimed (static reading still: all
six bind by name in `_try_lower_call_with_dict_spreads`).

Exact closing sequence (re-check ancestry of every n542 fix
against the then-master FIRST, before queueing any build;
successor lane a20n542 owns the compiled-output remainders
and lands its three erased-None loci plus the `_aapi`
subscript fix after its build7 round):
(1) a20n542 lands on master AND records a master-tree binary
verdict for: BinOp `_eci` presence fix, DBG53/coro
refuse-multi-slot fix, print-separator/`_slit` fix, q4
tsolve fix, and subscriptable/unpack remainders (incl.
`_async_value_api` truthiness at `module_gen.py:8594-8595`)
— the emit_loops x13 half of prior rounds is done
(`dc2381982` via `abf8ed030`); (2) sole gb30 fleet-form
build (`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-dir>`), binary at
`<abs-dir>/mojo_selfhost`; (3) six-shape probes + `funcs/28`
with `tools/selfhost_probe.py probe -v` (record bound-by-name
vs declined per shape and `_kwp[0]` on any decline);
(4) part4-part3 closes FIRST on its own Done-when
(`SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4_part3.py` exit 0, its
doc deleted by its lane); (5) `SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4.py` exit 0 (reference
6/6, compiler 49/49, self-hosted six shapes `identical`
rc=0). Only then DELETE this doc in the same commit, fix the
then-live citers (at this writing `bugs/hard/README.md:42`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)` —
re-check then), and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: **doc STAYS; citers untouched.**

## Status (2026-12-15, lane a20n687 census-interim: SPLIT census vs HEAD `9f3b6216f`; n683 ancestry FIRST — 11-error fix NOT on master, tip exactly `c34dd3259` census-only, 0 commits touching wall files since `7489e4820`)

Branch `work/a20n687-gir-selfhost-worklist-part2-pa`, HEAD
`9f3b6216f` == master == `FETCH_HEAD` (`git fetch mainrepo
master` at this check). No production code changed. This
census commit lands first, before the fresh reference half;
the final Status below supersedes the build decision.

**SPLIT descendant census vs HEAD (fresh, this worktree):**

- SPLIT line 1 names only
  `GIR_selfhost_worklist-part2-part4-part3` as the open child.
- `GIR_selfhost_worklist-part2-part4-part1.md` **ABSENT** —
  closed by a20n439, deletion `ccde47e27`, ancestor of HEAD
  TRUE.
- `GIR_selfhost_worklist-part2-part4-part2.md` **ABSENT** —
  closed by a20n438, deletion `51467edc4`, ancestor TRUE.
- `GIR_selfhost_worklist-part2-part4-part3.md` **PRESENT**
  in `bugs/focus/` (its own SPLIT line reports no open
  children: part3-part1 closed `f78847ec6`, ancestor TRUE,
  part3-part2 closed in the a20n413 round, both child docs
  deleted; read-only here, not edited by this lane; its
  latest Status is a20n681 final, doc stays).
- This umbrella `GIR_selfhost_worklist-part2-part4.md`
  **PRESENT**. Umbrella deletion is therefore blocked on
  part4-part3 regardless of this lane's reference results.
- Parent `GIR_selfhost_worklist-part2.md` SPLIT lists
  part2-part2 + part2-part4; part2-part2's own sub-children
  are closed (`51a2237de`/`5415aa2cf` ancestors, pin tests
  `test_gir_selfhost_worklist_part2_part1.py` /
  `_part2_part2.py` present).
- Citers re-verified: `bugs/hard/README.md:41` (part4-part3
  row) and `:42` (this umbrella's row);
  `the list-literal-spread worklist doc (deleted, closed 2026-12-22)` cites
  this doc. No `tools/suite.py` registration names this doc
  or its test (grep count 0 this round).
- Ratchet before this edit: `python3
  tools/dangling_doc_refs.py --ratchet` rc=0 (539
  `bugs/`-prefixed across 130 files, 90 bare across 46
  files, all at or below baseline); re-run after.

**n683 ancestry FIRST (read-only git only; sibling tree and
processes never touched, waited on, killed, or built from):**

- n542 erased-None stack LANDED on master, superseding the
  a20n680 census: `7489e4820` (parent merge) ancestor of
  FETCH_HEAD TRUE, `dc2381982` TRUE, `1d3fba2a5` TRUE,
  `6a561f16a` TRUE (isolated `test_gimple` 537/0 per the
  spawn brief).
- Successor lane a20n683's 11-error fix is NOT on master,
  measured: `git log 7489e4820..FETCH_HEAD --
  mojo/middle/coro.py gimple_codegen.py myinterpreter.py
  mojo/middle/loops_shared.py` is EMPTY (count 0). Sibling
  branch `work/a20n683-gir-selfhost-compiled-output-d` tip
  is still exactly `c34dd3259` — its census commit only
  (1 file, the compiled-output doc, +38), 1 unique commit
  vs FETCH_HEAD, NOT an ancestor of FETCH_HEAD/master. No
  registrations-fix commit exists on that branch tip.
- NEW from-tree build wall stands at HEAD since
  `7489e4820`, measured identically by n683/n685 (verbatim
  in `the container-repr worklist doc (deleted, closed 2026-12-22)`, a20n685's
  sole gb30 build RED exit 1 peak 17.0 GB): conflicting
  types for `mojo_middle_coro__ParamFlow_use_ok` x2
  (definitions at `loops_shared.py:801` / `coro.py:1971`
  vs stub prototype `gimple_codegen.py:315` note) and
  pointer-from-integer x9 in `Interpreter_invoke` /
  `_bind_bracket_comptime` at
  `myinterpreter.py:4443/8788/12073/12081/12201`. Forms on
  this HEAD by inspection: `coro.py:1970`
  `def use_ok(self, fd: N.FunctionDef, pname: str, ...)`;
  `myinterpreter.py:12083` `def invoke(self, func, *args,
  **kwargs)` called at the briefed sites. Successor lane
  a20n683 OWNS the fix — not duplicated here.
- Previously cleared walls stay cleared by ancestry:
  `_mojo_dup` fix `f08fd5e7d` and `_fwg_children` fix
  `1bc63a1c6` are both ancestors of HEAD.

Disposition at census: **doc STAYS.** The reference half and
the pre-build re-check follow in the final Status; no gb30
decision is taken on this interim alone.

## Status (2026-12-15, lane a20n687 final: census `dd1b32072` + reference/compiler halves and structural pins PASS fresh gb8; n683 11-error wall re-checked pre-decision vs master `14c49d6d0` and stands — doc stays, NO gb30 burned)

Branch `work/a20n687-gir-selfhost-worklist-part2-pa`, census
commit `dd1b32072` on base `9f3b6216f`. No production code
changed. Verdict: **partial** (fresh reference evidence;
Done-when self-hosted half still has no binary verdict, and
part4-part3 is still PRESENT, so umbrella deletion is
blocked twice over).

**Fresh gb8 measurements on this tree (`SELFHOST_OUT` unset):**

- Named test under `tools/memslot.py --gb 8 --minutes 60
  --label a20n687-ref-half`: `PASS: reference, 6 shapes match
  CPython`, `PASS: compiler, 49 shapes match CPython`; exit 1
  only at the by-design unset self-hosted half; peak 1.1 GB,
  ceiling 8.0 GB. The compiler-half PASS also re-proves the
  compiled engine loads and runs spread shapes at this base
  (no `_mojo_dup`-class load abort).
- Structural pins, each gb8 memslot, all PASS exit 0:
  `test_dict_spread_missing_required.py` 15/15 (peak 0.4 GB);
  `test_dict_spread_unexpected_key.py` 6/6 (peak 0.4 GB);
  `test_dict_spread_method_call.py` 12/12 (peak 0.4 GB);
  `test_gir_selfhost_worklist_part8_part1.py` 3/3 OK
  (peak 0.2 GB);
  `test_interp_double_star_spread_binding.py` 8/8
  (peak 0.0 GB).
- Ratchet before this addendum: rc=0, no file gained a
  citation (539 `bugs/`-prefixed across 130 files, 90 bare
  across 46 files, all at or below baseline); re-run after.

**Pre-build re-check (immediately before the build decision,
`git fetch mainrepo master` FETCH_HEAD `14c49d6d0` — master
moved `9f3b6216f..14c49d6d0` mid-round; read-only git only
on the sibling, tree/processes never touched or inspected):**
`7489e4820` / `dc2381982` / `1d3fba2a5` / `6a561f16a` still
YES ancestors of FETCH_HEAD; `c34dd3259` still NOT an
ancestor; n683 tip still exactly `c34dd3259`, 1 unique vs
FETCH_HEAD, census only. `7489e4820..FETCH_HEAD` over
`coro.py` / `gimple_codegen.py` / `myinterpreter.py` /
`loops_shared.py` is now count 2 (was 0 at census):
`712d0b7d6` ("Fix zip target binds") + its integrate
`d841ae488` — discriminated, NOT n683's fix: the 59-line
diff has 0 hits for `ParamFlow` / `use_ok` /
`def invoke` / `_bind_bracket_comptime` (hunks are the
`_compr_zip_loop` / `_zip_carry_seq_types` delegators and
the loops_shared zip pair-spec). FETCH_HEAD loci still read
verbatim `def use_ok(self, fd: N.FunctionDef, ...)`
(`coro.py:1970`), `def invoke(self, func, *args, **kwargs)`
(`myinterpreter.py:12083`), and the briefed call sites at
`myinterpreter.py:4443/8788/12073/12081/12201` unchanged.

Per the brief, **no gb30 build was burned** — explicit skip
justification, re-checked immediately before this decision:
the spawn condition (a20n683's 11-error fix landed on
master) is false (tip is census-only; the only wall-file
touches since `7489e4820` are the discriminated zip commits
above, leaving the loci unchanged). A build from this tree
would exit 1 on the same 11 gcc errors a20n685 measured
(sole gb30 at `658b42fd0` RED exit 1, peak 17.0 GB, no
binary; `the container-repr worklist doc (deleted, closed 2026-12-22)`:
`ParamFlow_use_ok` conflicting types x2 vs the
`gimple_codegen.py:315` stub + `Interpreter_invoke` /
`_bind_bracket_comptime` pointer-from-integer x9) and
a20n683 measured identically from-tree at HEAD — so it
could not yield a binary, the six shapes `identical` rc=0,
or `funcs/28`. No `--no-cache` used (no cas.py bug proven
this round). No shape is claimed `identical` on a binary
from this base; no bound-by-name vs declined reading and
no `_kwp[0]` value are claimed (static reading still: all
six bind by name in `_try_lower_call_with_dict_spreads`).

Exact closing sequence (re-check ancestry of a20n683's fix
against the then-master FIRST, before queueing any build;
successor lane a20n683 owns the 11-error fix):
(1) a20n683 lands its registrations fix on master
(`ParamFlow_use_ok` stub-vs-definition conflict +
`Interpreter_invoke` / `_bind_bracket_comptime`
pointer-from-integer at `myinterpreter.py:4443/8788/
12073/12081/12201`); (2) sole gb30 fleet-form build
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-dir>`), binary at
`<abs-dir>/mojo_selfhost`; (3) six-shape probes + `funcs/28`
with `tools/selfhost_probe.py probe -v` (record bound-by-name
vs declined per shape and `_kwp[0]` on any decline);
(4) part4-part3 closes FIRST on its own Done-when
(`SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4_part3.py` exit 0, its
doc deleted by its lane); (5) `SELFHOST_OUT=<dir> python3
test_gir_selfhost_worklist_part2_part4.py` exit 0 (reference
6/6, compiler 49/49, self-hosted six shapes `identical`
rc=0). Only then DELETE this doc in the same commit, fix the
then-live citers (at this writing `bugs/hard/README.md:42`,
`the list-literal-spread worklist doc (deleted, closed 2026-12-22)` —
re-check then), and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: **doc STAYS; citers untouched.**
