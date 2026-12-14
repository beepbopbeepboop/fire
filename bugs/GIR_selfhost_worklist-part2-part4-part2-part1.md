# GIR self-host worklist part 2 part 4 part 2 part 1: the binder's literal-`*` expansion decision, pinned on the reference

Split from `bugs/hard/GIR_selfhost_worklist-part2-part4-part2.md` (see its SPLIT line). That doc owns
the literal-`*` expansion inside `_try_lower_call_with_dict_spreads`
(`mojo/backend_gimple/emit_calls.py:511-525`): when a call carries a `*` spread whose operand is a
literal list or tuple BESIDE a `**` spread, the elements become positional argument NODES and the call
binds by parameter name. The block has one success arm and two declines: a non-literal operand
(`:516-517`) and a literal containing a starred element (`:519-520`). No test in the tree asserts WHICH
of those arms a given shape takes (measured 2026-12-13: no `test_*.py` reads these markers out of a
dump); output equality alone does not name the arm, and the self-hosted side (part 2) needs that name
to report a divergence.

## Goal

Pin the arm per shape on the reference compiler, with no self-hosted binary and no whole-closure
compile, so a future change that silently turns the expansion into a decline fails here, and so part 2
can classify a binary `.ci` with the same markers instead of by hand.

The shapes and the arm each must take (markers measured off `fire.py --dump-full`; `pop` =
`mojo_dict_pop_*`, the by-name binder; `get` = `mojo_dict_get_*` and `extend` =
`mojo_args_extend_word`, the `_kwp` fallback):

| shape | arm | pop | get | extend |
|---|---|---|---|---|
| `add3(*[], **kwargs)` (dict variable) | binder, 0 positionals, 3 by name | 3 | 0 | 0 |
| `label(*["a", "-"], **{"tail": ""})` | binder, 2 positionals | 1 | 0 | 0 |
| `add3(0, *[0], **{"c": 0})` | binder, 1 positional + 1 expanded | 1 | 0 | 0 |
| `label(*("a", "-"), **{"tail": ""})` (tuple literal) | binder, 2 positionals | 1 | 0 | 0 |
| `add3(*args, **kwargs)` (non-literal `*`) | decline at `:516`, fallback | 0 | 3 | 1 |
| `add3(*[*args], **kwargs)` (nested spread in the literal) | decline at `:519`, fallback | 0 | 3 | 0 |

The tuple-literal row matters because the success arm tests `ListExpr` and `TupleExpr`; `funcs/28`
only exercises list literals, so the tuple half of that check is otherwise unexercised.

## Acceptance

- A new test asserts the six rows above by PRESENCE of each marker family, not by exact count (a
  comment or an unrelated helper can move a count without moving the arm):
  - binder rows: `mojo_dict_pop` present, `mojo_dict_get` and `mojo_args_extend_word` absent;
  - `add3(*args, **kwargs)`: pop absent, get present, extend present (the `_kwp` fallback packing the
    variable `*args`);
  - `add3(*[*args], **kwargs)`: pop absent; extend is NOT asserted — the literal `*` still lowers to a
    list on the fallback, so the measured extend count is 0 even though the arm declined;
  - and every shape's `python3 fire.py run` stdout and exit code equal `python3` on the same file.
- The test prints one line per shape with the three counts it saw, so the doc's table is re-derived on
  every run rather than trusted.
- No compiler source changes. This part is a pin, not a fix.

## Done when

`test_gir_selfhost_worklist_part2_part4_part2_part1.py` (NEW; written by this part) writes the six
programs into a scratch directory under `.tmp/`, runs `fire.py --dump-full` for each in its own
subdirectory (so the `<name>.ci` outputs cannot collide), asserts the presence/absence sets above,
prints the counts, and compares `fire.py run` with CPython:

    python3 test_gir_selfhost_worklist_part2_part4_part2_part1.py

It is cheap enough for the fast tier: six `--dump-full` runs and six `fire.py run` runs, no `fire.py
build`, no binary. Measured on `a13c39616` with a prototype of exactly this test: 1.8 s for the six
dumps, 0.9 s for the six runs. It must not use `SELFHOST_OUT`; the binary side is part 2.

## Notes

- `fire.py --dump-full <file>` writes `<basename>.ci` into the CURRENT directory, so each `--dump-full`
  invocation runs with `cwd` set to that shape's own subdirectory (measured: running two shapes in one
  directory leaves only the last `.ci`). The reference run of an absolute path also writes into `cwd`,
  not next to the source.
- The counts are per-shape and stable across runs (the four binder rows measured in two independent
  scratch dirs on `a13c39616`, both agreeing); they are symbol counts in generated C, not addresses,
  so ASLR cannot move them.
- Part 2 of this split (`GIR_selfhost_worklist-part2-part4-part2-part2`) probes the same three shapes
  plus the tuple-literal sibling on a built `mojo_selfhost`; it reuses these rows as the per-shape
  discriminator. Keep the program texts identical between the two parts.
- Do not add a general lint for `isinstance(x, (A, B))`: the compiled path now implements it
  (`_lower_builtin_isinstance`, `emit_calls.py:9582-9606`), so a tree-wide rule would be false. The
  markers are the only claim this part makes about the self-hosted path.
