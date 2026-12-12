# GIR self-host worklist part 2 part 4 part 3: decline path `_kwp` read for `**dict` spreads

Split from `GIR_selfhost_worklist-part2-part4` (hard). The `**dict` spread family in `funcs/28` crashes the self-hosted compiler. When the binder `_try_lower_call_with_dict_spreads` DECLINES (returns `None`), the call falls to `lower_call_args`, whose generic branch (lines 13199-13201) appends the `**` argument's pair, and `_expand_sole_spread_into_fixed_slots` (line 13513) then sets it aside as `_kwp[0]` and reads it by parameter name (lines 13687-13700). This part owns that `_kwp` read path.

The binder declines for:
- Non-literal `*` spread (line 441) — e.g., `add3(*args)` (covered by part2-part1)
- Several `**` spreads (line 451) — not in `funcs/28`
- Unknown parameter names (line 453) — if `_func_param_names` not populated
- More positionals than named slots (line 458) — not in `funcs/28`
- `double` parameter (line 460) — not in `funcs/28`

For `funcs/28`'s six shapes, static analysis says NO shape should decline (all have known params, no `double`, positionals <= slots). However, if the self-hosted compiler does not have `_func_param_names` / `_callee_expected_params` populated for these callees, every shape would decline to this path. The binary measurement must check this first.

The `_kwp` read (lines 13687-13700 in `_expand_sole_spread_into_fixed_slots`):
```python
if _has_kwp and _kwnames and _pos < len(_kwnames):
    _pn2 = _as_str(_kwnames[_pos])
    _has2 = gen._rt_call('int', 'mojo_dict_contains',
                         [_as_str(_kwp[1]), gen._intern_string(_pn2)])
    _bb_read2, _bb_def2, _bb_done2 = (gen._new_bb(), gen._new_bb(),
                                      gen._new_bb())
    gen._cond_goto(_has2, f"{_bb_read2}", f"{_bb_def2}")
    gen._emit_label(_bb_read2)
    # ... pop from dict by name ...
    gen._emit_label(_bb_def2)
    # ... use default ...
    gen._emit_label(_bb_done2)
```
`_kwp` is set at lines 13633-13636 from `arg_pairs[_ai]` where `arg_kinds[_ai] == 'dstar'`. `_has_kwp` is the presence flag (commit fca35dff2 fixed the unreliable `_kwp is not None` check). The crash "object is not subscriptable" at `mojo_word_subscript` (line 13359-13360 in the old path) suggests the word at `_kwp[0]` or `_kwp[1]` is not a live pair.

## Goal

Make any `funcs/28` shape that declines to this path compile and run under the self-hosted compiler with CPython's stdout and exit code, by fixing the `_kwp` read in `_expand_sole_spread_into_fixed_slots`:
- Ensure `_kwp` is correctly captured from `arg_pairs` when `arg_kinds == 'dstar'`
- Ensure `_has_kwp` flag is correctly set
- Ensure the dict value (`_kwp[1]`) is passed to `mojo_dict_contains` and `mojo_dict_pop_int`/`mojo_dict_pop_str` with correct ctypes
- Ensure the parameter name lookup (`_kwnames[_pos]`) matches the callee's fixed params

## Measured (2026-12-10, static analysis)

- The decline path is reached when `_try_lower_call_with_dict_spreads` returns `None`.
- `_expand_sole_spread_into_fixed_slots` is called from `_lower_named_call` at line 16752 (after `lower_call_args` builds `arg_pairs`).
- `arg_kinds` comes from `_source_arg_kinds(node.args, arg_pairs)` which marks `'dstar'` for `**` spreads.
- `_kwp = arg_pairs[_ai]` where `_ai` is the index of the `'dstar'` kind.
- The crash "object is not subscriptable" at `mojo_word_subscript` suggests `_kwp[0]` or `_kwp[1]` is a raw word (int64_t) not a boxed pair.
- `_has_kwp` (commit fca35dff2) is the presence flag; the old `_kwp is not None` was unreliable because `None` erases to word 0 in the compiled compiler.
- The binder's decline guards that could fire for `funcs/28`: only line 453 (unknown param names) if `_func_param_names` is empty for these callees in the self-hosted build.
- Reference path is correct: all six shapes are `SAME` under `python3 fire.py run` vs `python3`.

## Acceptance

- Any `funcs/28` shape that declines to this path runs under the self-hosted binary with `identical` verdict from `tools/selfhost_probe.py probe` and exit 0, matching CPython's output.
- Reference behaviour unchanged: `python3 fire.py run` on each shape still equals `python3`.
- The doc records, per shape, whether it was bound by name or declined, and for a decline which value `_kwp` held when its read failed — the pair, the dict, or an int word — measured on the binary, not inferred.

## Done when

New test `test_gir_selfhost_worklist_part2_part4_part3.py` (added by this part). It writes the six programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT>` on the six programs and asserts every verdict is `identical` with rc=0. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py

The self-hosted half costs seconds per program; the ~15-minute build behind `SELFHOST_OUT` is the integrator's.

## Notes

- This part is a safety net: if parts 1 and 2 fix the binder success path, no shape should reach here. But if the self-hosted compiler lacks callee metadata (param names, expected params), all shapes decline here.
- The fix must stay in `_expand_sole_spread_into_fixed_slots` (lines 13687-13700 area). Do not change the binder (parts 1/2) and the decline path in one commit.
- Measure first: run `tools/selfhost_probe.py probe -v` on each shape, add temporary stderr prints at the decline sites (binder lines 441, 451, 453, 458, 460) and at the `_kwp` read (line 13687) to print `_kwp[0]`, `_kwp[1]`, `_has_kwp`, `_kwnames`.
- If `_kwp[1]` is not a `MojoDict *` (e.g., it's an int word), the bug is in `lower_call_args`/`_source_arg_kinds` building the wrong pair for the `**` spread. Check that `'dstar'` kind is correctly assigned and the pair is `(ctype, value)` not a raw word.

## Status (2026-12-11)

Planned. No code changed. No binary available in this worktree to measure the exact failure mode. The static analysis suggests NO shape should decline, but the binary may lack callee metadata. The next worker with a built `SELFHOST_OUT` must run the probe with `-v` and temporary prints to confirm the decline reason and `_kwp` value for each shape.