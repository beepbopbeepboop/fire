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