SPLIT: CODEGEN_slot_float_or_none-part1, CODEGEN_slot_float_or_none-part2, CODEGEN_slot_float_or_none-part3, CODEGEN_slot_float_or_none-part4, CODEGEN_slot_float_or_none-part5, CODEGEN_slot_float_or_none-part6, CODEGEN_slot_float_or_none-part7

# CODEGEN: a slot that holds a float and None, and the number slots nobody proves

Found 2026-12-22. A slot that holds ints and floats is a tagged word now, in a whole-program and
in a per-file build (`cross_module`'s number slots, rows `NUMBER_ROWS` of
`test_codegen_imported_float_slots.py`). What follows is left. Each program was wrong before that
as well.

## 1. A float beside None, not annotated

| program (class or function in `helper.py`, the prints in `main.py`) | CPython | compiled |
|---|---|---|
| `self.v = None` in `__init__`, `def set(self, x): self.v = x`, `a.set(1.5)`, `print(a.v)` | `1.5` | `1` in every build |
| `self.n = None` in `__init__`, `a.n = 2.5` outside, `print(a.n)` | `2.5` | `2` in every build |
| `def r(x):` returns `2.5` or `None`, `print(r(3), r(0))` | `2.5 None` | `2.5 0.0` whole program, `1 None` per file |
| `class A:` / `def __init__(self, v=None): self.v = v`, `print(A().v, A(1.5).v, A(3).v)` | `None 1.5 3` | `0.0 1.5 3.0` whole program; right per file |

The annotated dataclass form (`f: float | None = None`) is right.

Cause: `mojo/tsolve/exact.py` answers `''` for such a slot, because in `mojo/tsolve/sty.py`
none joined with a number is `dyn`.

Next step: under `sty._EXACT_NUMBERS[0]`, give the join of `none` with `float` or `num` a kind of
its own (`optnum`: `sty.join`, `sty.leq`, `_NUMBER_KINDS`), and have `ExactProgram.number_kind`
answer it. `cross_module._annotation` then writes `int | float | None`, which
`types.is_boxed_number_ann` already accepts for a dataclass field; `returns_number`,
`number_params` and the store arm of `funcs_shared._number_fields_of` ask `is_number_union`, which
does not, and are the three readers to widen. A `None` stored must be the shared None box
(`emit_infra.number_field_store` does that for a literal), and a read must be marked
`_word_mark_maybe_none`. An int beside None must stay what it is today.

## 2. Slots the solve leaves open on purpose

They keep their old C type, so they print the old wrong answer:

- a function defined in a function and called with ints and floats (`def tw(x): return x * 2`
  inside `show`): an int prints as a float;
- parameters of operator methods (`def __add__(self, o)`, `def __mul__(self, k)` with `k` 2 and
  0.5): the field they build is cut to an int;
- a property setter (`t.c = 2.5` after `T(1)`): cut to an int;
- an attribute only ever set from outside its class: cut to an int;
- a method overridden with an int return in one class and a float in another, called on a value
  of either class;
- a field that holds a float and then a bool: `self.n = 0.5` in `__init__`, then `c.n = True` and
  `c.n = 3` outside print `1.0` and `3.0` (CPython: `True` and `3`);
- a parameter that takes a bool, an int and a float: the bool and int print right, the float is cut.

Next step: `ExactProgram.open_callee` / `scan_modules` name why each is open. Operator methods are
the common one: flow both operands of `a + b` to `__add__` / `__radd__` of the classes the solve
sees in `a` and `b`, and stop opening those dunders.
