# GIR self-host worklist part 2 part 4 part 2: binder literal-`*` expansion for `**dict` spreads

Split from `GIR_selfhost_worklist-part2-part4` (hard). The `**dict` spread family in `funcs/28` crashes the self-hosted compiler. The binder `_try_lower_call_with_dict_spreads` (`mojo/backend_gimple/emit_calls.py:384`) handles a `*` spread of a LITERAL (list/tuple) beside the `**` spread by expanding its elements into positional argument NODES at compile time (lines 436-450). This part owns that literal-`*` expansion logic.

Three shapes in `funcs/28` have a literal `*` spread:
- `add3(*[], **kwargs)` — empty list literal `*` + dict variable
- `label(*["a", "-"], **{"tail": ""})` — list literal `*` + dict literal
- `add3(0, *[0], **{"c": 0})` — positional + list literal `*` + dict literal

The expansion (lines 436-450) iterates `pos_nodes`, finds `UnaryOp` with `op == '*'`, checks the operand is a `ListExpr` or `TupleExpr` (not a variable), verifies no nested spreads in the elements, and replaces the `UnaryOp` with its elements in `pos_nodes`. If the operand is not a literal list/tuple, or contains a nested spread, the binder DECLINES (returns `None`) and the call falls to part 3's `_kwp` path.

## Goal

Make the three shapes with a literal `*` spread compile and run under the self-hosted compiler with CPython's stdout and exit code, by fixing the literal-`*` expansion in the binder:
- `add3(*[], **kwargs)` (empty literal `*` plus a dict variable)
- `label(*["a", "-"], **{"tail": ""})` (literal `*` plus a dict literal)
- `add3(0, *[0], **{"c": 0})` (positional plus literal `*` plus a dict literal)

After expansion, the call binds by name via part 1's core logic.

## Measured (2026-12-10, static analysis)

- The expansion code at `emit_calls.py:436-450`:
  ```python
  if has_star_spread:
      _expanded = []
      for _a in pos_nodes:
          if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*':
              _op = _a.operand
              if not isinstance(_op, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)):
                  return None  # DECLINE: non-literal *
              for _el in list(_op.elements):
                  if isinstance(_el, gimple_ctypes.UnaryOp) and _as_str(_el.op) in ('*', '**'):
                      return None  # DECLINE: nested spread
                  _expanded.append(_el)
          else:
              _expanded.append(_a)
      pos_nodes = _expanded
      has_star_spread = False
  ```
- For the three shapes:
  - `add3(*[], **kwargs)`: `_op` is `ListExpr` with empty `elements` → `_expanded` gets 0 elements → `pos_nodes` becomes `[]` → binds by name with 0 positionals.
  - `label(*["a", "-"], **{"tail": ""})`: `_op` is `ListExpr` with 2 string elements → `_expanded` gets 2 elements → `pos_nodes` becomes `[str, str]` → binds by name with 2 positionals.
  - `add3(0, *[0], **{"c": 0})`: `_op` is `ListExpr` with 1 int element → `_expanded` gets 1 element → `pos_nodes` becomes `[int, int]` → binds by name with 2 positionals.
- All three have `len(pos_nodes) <= 3` (_named_slots), so the binder should succeed after expansion.
- The decline at line 441 (non-literal `*`) and line 444 (nested spread) are the only ones in this block.
- Reference path is correct: all six shapes are `SAME` under `python3 fire.py run` vs `python3`.

## Acceptance

- The three shapes run under the self-hosted binary with `identical` verdict from `tools/selfhost_probe.py probe` and exit 0, matching CPython's output.
- Reference behaviour unchanged: `python3 fire.py run` on each shape still equals `python3`.
- The doc records whether the expansion succeeded or declined (measured on binary, not inferred).

## Done when

New test `test_gir_selfhost_worklist_part2_part4_part2.py` (added by this part). It writes the three programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT>` on the three programs and asserts every verdict is `identical` with rc=0. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part2.py

The self-hosted half costs seconds per program; the ~15-minute build behind `SELFHOST_OUT` is the integrator's.

## Notes

- If the expansion declines (returns `None`), the call falls to part 3's `_kwp` read in `_expand_sole_spread_into_fixed_slots`. This part only fixes the expansion success path.
- The core by-name binding (part 1) consumes the expanded `pos_nodes`. Do not change both the expansion and the binding in one commit.
- A non-literal `*` spread (e.g., `add3(*args)`) is NOT handled here — it declines at line 441 and falls to part 3. That shape is covered by `GIR_selfhost_worklist-part2-part1` (unknown-arity `*x`).
- The expansion creates new AST nodes in `_expanded`; these are then lowered by `gen.lower_expr(_a)` at line 514 (part 1). The self-hosted codegen for `ListExpr`/`TupleExpr` elements must be correct.

## Status (2026-12-11)

Planned. No code changed. No binary available in this worktree to measure the exact failure mode. The static analysis suggests all three shapes should expand successfully and then bind by name. The next worker with a built `SELFHOST_OUT` should run the probe with `-v` and a temporary print at line 441 and 444 to confirm the expansion does not decline.