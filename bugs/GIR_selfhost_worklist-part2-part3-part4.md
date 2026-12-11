# GIR self-host worklist part 2 part 3 part 4: module-scope tuple variables lose their slot facts

Split from `bugs/hard/GIR_selfhost_worklist-part2-part3.md` (hard), which owns the tuple-slot spread arm.
Its Goal names "a tuple VARIABLE spread (`t = (1, 2, 3); print(add3(*t))`)" without a scope, and its
Status measured only the function-local form. This part takes the MODULE-scope half: the parent's
`_tuple_slot_types` / `_actual_types` facts must survive in `_toplevel` exactly as they do in a function.

## Goal

A module-scope tuple variable must keep its slot facts, so the three operations a function-local tuple
already supports print CPython's output at module scope too:

    t = ({"k": 1}, 3)

    a, b = t                # CPython: {'k': 1} 3
    print(t[0], t[1])       # CPython: {'k': 1} 3
    print(f(*t))            # CPython: {'k': 1} 3   (f takes Dict[String, Int], Int)

Today all three print the dict's ADDRESS (or garbage through the spread's packing path), while the
same three shapes inside a function print the dict. The module-scope global is declared `int64_t` in
`struct _root_toplev` whatever the value is, and the tuple's per-slot record is not carried onto the
global's name, so the dict slot's kind is gone before any consumer sees it.

## Measured (2026-12-11, this worktree)

`python3 tools/pydiff.py <file>`:

- `t = ({"k": 1}, 3); a, b = t; print(a, b)` — WRONG: CPython `{'k': 1} 3`, compiled
  `4370705248 3` (an address).
- `t = ({"k": 1}, 3); print(t[0], t[1])` — WRONG the same way.
- `t = ({"k": 1}, 3); print(f(*t))` with the annotated callee — WRONG: compiled
  `{'0<0x04 0x01>': 3, '0<0x04 0x01>': 3} 0`.
- CONTROL the function-scope twin of the destructure (`def h(): t = ...; a, b = t; print(a, b)`) — OK;
  its targets are declared `MojoDict *` and print through `_mojo_repr_dict`.
- CONTROL `t = (1, 2, 3); a, b, c = t; print(a + b + c)` at module scope — OK.
- Emitted C: the module globals are declared `typedef struct _root_toplev { int64_t a; int64_t b;
  int64_t t; }` and the destructure stores the boxed word (`_root_globals.a = _t37;`) with no kind;
  the spread loads `_root_globals.t` into an `int64_t` temp, so `_tuple_slot_types` (keyed `_t1`,
  the literal's temp) is not consulted and the packing path runs.

## Acceptance

- All three module-scope shapes print CPython's stdout with CPython's exit code on the compiled path.
- The function-scope destructure control and the module-scope all-int control still match CPython.
- The module-scope declaration/copy keeps value facts the same way `carry_value_info`
  (`mojo/backend_gimple/emit_infra.py:3041`) keeps them for a local copy: a global whose value is a
  tuple carries `_tuple_slot_types` onto its own name, and a destructured global target is declared
  with the slot's recorded ctype when one is known.
- `fire.py run` output is unchanged.

## Done when

`python3 test_gir_module_tuple_kinds.py` passes. The test exists; it writes the three failing
module-scope programs plus the two controls into `.tmp/`, runs each through `tools/pydiff.py`'s
`run_child`, and fails today on `mod_destructure` with the address output above (the other two fail
in the same group). `~5 s`, no self-hosted binary.

## Notes

- This is the third operation on the same missing facts; fix the fact-carrying once (module-global
  declaration + copy), not once per consumer.
- Sibling parts of this split: `...-part1` (None/bool slot kinds), `...-part2` (dict slot through an
  untyped parameter), `...-part3` (statement-level spread expansion). If one of their fixes already
  makes `mod_spread` pass, verify with this test and keep this part scoped to the still-red
  destructure/index twins.
- Do not touch the list-literal arm (`bugs/GIR_selfhost_worklist-part2-part2.md`) or the `**` family
  (`bugs/mid/GIR_selfhost_worklist-part2-part4.md`).
