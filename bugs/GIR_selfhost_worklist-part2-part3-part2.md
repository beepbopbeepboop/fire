# GIR self-host worklist part 2 part 3 part 2: a dict slot in a spread tuple reaches an untyped parameter as its address

Split from `bugs/hard/GIR_selfhost_worklist-part2-part3.md` (hard), which owns the tuple-slot spread arm
of `lower_call_args` (`mojo/backend_gimple/emit_calls.py`, slots branch 13335-13346) and its slot reader
`_tuple_elem_value` (`mojo/middle/loops_shared.py:41`). The parent cannot be served by the pool. This
part takes ONE measured defect of that arm on the REFERENCE path.

## Goal

A tuple slot holding a DICT must reach the callee as the dict, exactly as the direct argument does:

    def f(a, b):
        print(a, b)

    print(f(*({"k": 1}, 3)))      # CPython: {'k': 1} 3
    def h():
        t = ({"k": 1}, 3)
        return f(*t)              # CPython: {'k': 1} 3

Today the compiled path prints the dict's ADDRESS (`4306135904 3`) where the direct call
`f({"k": 1}, 3)` prints `{'k': 1} 3`, and a spread of a SET slot (`f(*({1, 2}, 3))`) already prints the
set. So the dict is the one pointer slot the arm reads but does not hand over as a pointer value.

## Measured (2026-12-11, this worktree)

`python3 tools/pydiff.py <file>`:

- `print(f(*({"k": 1}, 3)))` — WRONG: CPython `{'k': 1} 3`, compiled `4298484576 3` (the dict's heap
  address, re-measured per run).
- the same through a function-local tuple variable — WRONG the same way.
- CONTROL `print(f({"k": 1}, 3))` — OK (prints `{'k': 1} 3`).
- CONTROL `print(f(*({1, 2}, 3)))` — OK (prints `{1, 2} 3`).
- The same programs with an ANNOTATED parameter (`def f(a: Dict[String, Int], b: Int)`) are OK through
  the arm, so the evidence is present and it is the untyped-parameter hand-over that loses it.

Emitted C (`fire.py --dump-full`) for `print(f(*({"k": 1}, 3)))`: the tuple literal records
`_tuple_slot_types[_t1] = ['MojoDict *', 'int']`, `_tuple_elem_value`'s pointer branch reads slot 0
with `mojo_list_get_int` and casts into a `MojoDict *` temp, and the callee was emitted with
`void f_2dbb98 (int64_t a, int64_t b)` and receives `(int64_t)` of that temp. The direct argument
instead specializes the callee's first parameter to `MojoDict *` (compare `direct_dict.ci`, where the
callee is `void f_c7d69d (MojoDict * a, int64_t b)` and prints through `_mojo_repr_dict`).

## Acceptance

- Both shapes print CPython's stdout with CPython's exit code on the compiled path.
- The direct-dict and set-slot controls still match CPython.
- Reference (`python3 fire.py run`) output is unchanged.
- The doc records which evidence was missing: the arm's element pair not carrying the slot's real C
  type, the callee's parameter not specializing from the spread's pair, or the value not being marked
  as the pointer view the argument coercion needs — measured, not guessed.

## Done when

`python3 test_gir_tuple_spread_dict_slot.py` passes. The test exists; it writes the two failing
programs plus the direct-dict and set-slot controls into `.tmp/`, runs each through
`tools/pydiff.py`'s `run_child` and fails today on the two dict-spread groups with the exact outputs
above. `~4 s` (one gcc run per program), no self-hosted binary.

## Notes

- Do not touch the list-literal arm (`bugs/mid/GIR_selfhost_worklist-part2-part2.md`), the unknown-arity
  arm (part 1 at `bugs/mid/`) or the `**` family (part 4 at `bugs/mid/`).
- Statement-position spreads are part 3 of this split; the module-scope variable twin is part 4. If
  either fix already makes one of THIS file's two shapes pass, verify with this test and keep the
  part scoped to what is still red — do not land one fix in two places.
- A LIST slot already survives this arm (and the direct call), so the fix must not change how a
  `MojoList *` slot is read; `_tuple_elem_value`'s two branches (MojoList* vs boxed handle) are the
  authority and must be reused, not duplicated.
