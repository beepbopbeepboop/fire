# GIR self-host worklist part 2 part 4 part 1: binder core by-name binding for `**dict` spreads

Split from `GIR_selfhost_worklist-part2-part4` (hard). The `**dict` spread family in `funcs/28` crashes the self-hosted compiler. The binder `_try_lower_call_with_dict_spreads` (`mojo/backend_gimple/emit_calls.py:384`) binds calls with `**` spreads by parameter NAME using runtime dict lookups (`mojo_dict_contains` / `mojo_dict_pop_int` / `mojo_dict_pop_str`). This part owns the core by-name binding logic for `**dict` spreads when no `*` spread is present.

The six shapes in `funcs/28`:
- `add3(**kwargs)` — dict variable, no `*`
- `add3(*[], **kwargs)` — empty literal `*` + dict variable (literal-`*` expansion is part 2)
- `label(**{"name": "x"})` — dict literal only
- `label("n", **{"tail": "t"})` — positional + dict literal
- `label(*["a", "-"], **{"tail": ""})` — literal `*` + dict literal (literal-`*` expansion is part 2)
- `add3(0, *[0], **{"c": 0})` — positional + literal `*` + dict literal (literal-`*` expansion is part 2)

This part covers the core by-name binding for shapes 1, 3, 4 (no `*` spread, or `*` already expanded by part 2). The binder must:
1. Lower positional args and explicit kwargs
2. Copy the spread dict (`mojo_dict_copy`)
3. For each fixed parameter (skipping `**kwargs` slot): if unbound, check `mojo_dict_contains`, then `mojo_dict_pop_int`/`mojo_dict_pop_str` with the default as fallback, or emit a binding TypeError for required params
4. If callee has `**kwargs` slot, merge remaining spread keys + explicit extra kwargs into it

## Goal

Make the four shapes without a `*` spread (or with `*` already expanded) compile and run under the self-hosted compiler with CPython's stdout and exit code:
- `add3(**kwargs)` with `kwargs` a dict variable
- `label(**{"name": "x"})` (dict literal only)
- `label("n", **{"tail": "t"})` (positional plus a dict literal)
- `add3(0, *[0], **{"c": 0})` (positional plus literal `*` plus a dict literal) — *after part 2 expands the `*`*

## Measured (2026-12-10, static analysis)

- The binder is called from `_lower_named_call` at `emit_calls.py:16572-16578` when `_call_has_double_star_spread(node)` is true.
- For the four shapes above, static analysis shows: 0 positional (shapes 1, 3), 1 positional (shape 4), 2 positional after `*` expansion (shape 6). All have `len(pos_nodes) <= _named_slots` (3 for `add3`/`label`), no `double` param, param names known.
- So the binder should NOT decline for these shapes — it should return a full `arg_pairs` list.
- The decline guards that could fire: non-literal `*` (line 436-450, handled by part 2), several `**` spreads (line 451), unknown param names (line 453), more positionals than named slots (line 458), `double` param (line 460).
- The runtime dict lookup uses `mojo_dict_contains` + `mojo_dict_pop_int`/`mojo_dict_pop_str`. The self-hosted binary may have a codegen bug in these calls (wrong ctype, missing cast, wrong temp handling).
- Reference path is correct: all six shapes are `SAME` under `python3 fire.py run` vs `python3`.

## Acceptance

- The four shapes (1, 3, 4, and 6 after part 2) run under the self-hosted binary with `identical` verdict from `tools/selfhost_probe.py probe` and exit 0, matching CPython's output.
- Reference behaviour unchanged: `python3 fire.py run` on each shape still equals `python3`.
- The doc records whether each shape was bound by name or declined (measured on binary, not inferred).

## Done when

New test `test_gir_selfhost_worklist_part2_part4_part1.py` (added by this part). It writes the four programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT>` on the four programs and asserts every verdict is `identical` with rc=0. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part1.py

The self-hosted half costs seconds per program; the ~15-minute build behind `SELFHOST_OUT` is the integrator's.

## Notes

- If a shape declines (returns `None` from the binder), that is part 3's domain — the `_kwp` read in `_expand_sole_spread_into_fixed_slots`. This part only fixes the binder's success path.
- The literal-`*` expansion (lines 436-450 of `emit_calls.py`) is part 2. This part assumes `pos_nodes` already has the expanded elements.
- Do not fix `**d` with unknown key in this change: CPython raises `TypeError`, the binder currently drops the key (separate defect, fixed 2026-12-10 in `test_dict_spread_unexpected_key.py`).

## Status (2026-12-11)

Planned. No code changed. No binary available in this worktree to measure the exact failure mode. The static analysis suggests all four shapes should take the binder's success path. The next worker with a built `SELFHOST_OUT` should run the probe with `-v` and temporary prints at the decline sites (lines 436, 451, 453, 458, 460) to confirm which path each shape takes.

## Status (2026-12-12, a20 round): Done-when pin landed; two binder-core defects fixed on the reference compiler

Landed:

- `test_gir_selfhost_worklist_part2_part4_part1.py`, this doc's Done-when pin: the four Goal
  shapes with `funcs/28`'s exact callees, reference half (`fire.py run` == CPython), compiler
  half (`fire.py build` + run == CPython), and self-hosted half (`tools/selfhost_probe.py
  probe`, rc=0 and `identical` per shape, FAILs when `SELFHOST_OUT` is unset). Measured on
  this tree (`memslot --gb 8`, peak 0.9 GB): reference PASS 4/4, compiler PASS 4/4,
  self-hosted FAIL only for unset `SELFHOST_OUT` -- the designed failure mode, not a pass.
- `mojo/backend_gimple/emit_calls.py`, `_pop_spread_param` + the binder fill loop: a
  parameter whose slot is the TAGGED word (a `= True`/`= False`/`= None` default) kept its
  kind through a `**` spread. Before: `def f(a, flag=True); f(**{"a": 5})` printed `5|1`
  and `f(**{"a": 5, "flag": False})` printed `5|0` on the compiled path (CPython `5|True` /
  `5|False`). The fill loop now boxes a declared default by its own kind (the
  `_param_box_defaults` node, `mojo_box_none` under the `_param_none_defaults` flag, exactly
  as `_box_param_call_args`'s omitted arm) and reads a tagged slot with
  `mojo_dict_pop_tagged`. Pinned by `test_dict_spread_tagged_default.py`: 24/24 engine
  outputs (8 programs x CPython / `fire run` / `fire --jit`; before this change the five
  tagged shapes printed `1`/`0` for `True`/`False`/`None`).
- `mojo/backend_gimple/emit_calls.py`, binder admission + `_direct_call_binding_message`:
  a `**` spread into a ZERO-parameter callee compiles and binds. Before: `def f(): ...;
  f(**{})` failed the build ("too many arguments to function 'f'; expected 0, have 1")
  because the binder's `not param_names and not expected_params` guard declined a known
  zero-parameter callee exactly like an unknown one. Admission now requires positive
  evidence -- `_root_function_def` finds the one definition this call reaches and it
  declares no parameters (hence no pack and no `**kwargs` slot; a caller-supplied kwslot
  still declines) -- after which the existing leftover-key check raises CPython's
  unexpected-keyword TypeError for a non-empty mapping. The twin bail in
  `_direct_call_binding_message` (`if not _names: return ''`) is removed: an empty
  `_func_param_names` entry is a known callee with no ordinary named parameters (the
  presence test above already separated unknown), and the arms below already accept any
  surplus for a `*args` pack and any keyword for a `**kwargs` slot, so surplus/unexpected
  judgments now raise CPython's TypeError for zero-parameter, `*args`-only and
  `**kw`-only callees instead of emitting an unbuildable call. Pinned by
  `test_dict_spread_zero_param_callee.py`: 24/24 (empty literal/variable, unexpected key
  with CPython's exact message, surplus beside a spread, plain surplus/unexpected,
  star-only and `**kw`-only controls).
- `myinterpreter.py`: the surplus-positional message now says "was given" for exactly one
  argument given (both raise sites), matching CPython's wording the interpreter aims for;
  pinned by the `fire run` rows of the zero-parameter test above.

Measured on this tree (`memslot --gb 8` unless noted): the pin above 4/4 + 4/4;
`test_gir_selfhost_worklist_part2_part4.py` reference 6/6, compiler 28/28 (self-hosted
half FAILs only for unset `SELFHOST_OUT`, as specified); `test_dict_spread_missing_required.py`
15/15; `test_dict_spread_unexpected_key.py` 6/6; `test_dict_spread_method_call.py` 12/12;
`test_interp_double_star_spread_binding.py` 8/8; `python3 tools/suite.py stdlib` exit 0
(stdlib-syntax PASS, peak 3.8 GB, so its unexpected-failure count did not grow;
stdlib-dylib is DISABLED/not run on this tree, so its skip count could not be compared).

Still open (this doc is NOT deleted):

1. The self-hosted half of the named pin. No `mojo_selfhost` built from this tree was
   available, so whether each of the four shapes was bound by name or declined ON THE
   BINARY is still unmeasured -- the reference-compiler half passing is consistent with
   the binder's success path but is not binary evidence, and no such claim is made here.
   Next step (integrator): build with `python3 tools/selfhost_probe.py build <dir>` from
   this tree, then `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part1.py`
   (plus the family pin), recording per shape bound-by-name vs declined (`probe -v` /
   decline-site prints under `emit_calls.py` if any shape is not `identical`). Delete this
   doc in the same commit where the named test passes in full, then run
   `python3 tools/dangling_doc_refs.py --ratchet`.
2. Measured still reproducing on the compiled path this round, not fixed here (separate
   paths from this part's binder success path): a `**` spread into a NESTED function
   (`_lower_closure_call` never reaches this binder) prints a heap address where CPython
   prints `1|3`; the pack-before-keyword-only shape `def g(first, *extra, need,
   flag=False)` bound by spread prints a garbage first slot and `need` 0; a spread that
   omits several required parameters raises for the first slot only. The last two corners
   are tracked in the parent hard doc's Status.