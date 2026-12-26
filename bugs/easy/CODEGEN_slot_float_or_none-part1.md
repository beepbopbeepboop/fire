# CODEGEN: a float beside None in an unannotated slot (optnum join)

**Area:** number-slot typing in the exact solve for unannotated slots that hold `None`
and a float or int-and-float. Split from
`bugs/hard/CODEGEN_slot_float_or_none.md` (hard — no slot: opus), section 1.

## Goal

A slot that can hold `None` and a float is left `dyn` by the exact solve, so it keeps
its old C `int64_t` type and truncates the float. Measured in a whole-program build
and in a per-file build (`cross_module` number slots):

| program (`helper.py` + `main.py`) | CPython | compiled |
|---|---|---|
| `self.v = None` in `__init__`, `def set(self, x): self.v = x`, `a.set(1.5)`, `print(a.v)` | `1.5` | `1` |
| `self.n = None` in `__init__`, `a.n = 2.5` outside, `print(a.n)` | `2.5` | `2` |
| `def r(x):` returns `2.5` or `None`, `print(r(3), r(0))` | `2.5 None` | whole program `2.5 0.0`, per file `1 None` |
| `class A:` / `def __init__(self, v=None): self.v = v`, `print(A().v, A(1.5).v, A(3).v)` | `None 1.5 3` | whole program `0.0 1.5 3.0`; right per file |

The annotated dataclass form (`f: float | None = None`) is already right and must stay
right.

Cause: in `mojo/tsolve/sty.py` `join` returns `dyn` for `none` joined with any number
kind (the `none` arm only keeps `_POINTER_KINDS`). `ExactProgram.number_kind` in
`mojo/tsolve/exact.py` therefore answers `''`, and `visited`/`cross_module` emit no
number-slot annotation.

Next step:

- Under `_EXACT_NUMBERS[0]` in `sty.join`, give the join of `none` with `float`,
  `num` or the new optnum kind a kind of its own (`optnum`, added to `_NUMBER_KINDS`;
  `none` joined with `int` stays what it is today).
- Have `ExactProgram.number_kind` in `mojo/tsolve/exact.py` answer `optnum`.
- `cross_module._annotation` writes `int | float | None` (update `NUMBER_UNION_ANN`
  in `mojo/middle/types.py` or add the optnum spelling there), which
  `types.is_boxed_number_ann` already accepts for a dataclass field. Map the optnum
  kind to the word (`int64_t`) in `cross_module._SLOT_CTYPES`; `field_slot_kind` /
  `number_member` / `funcs_shared.number_field` treat it as a number word too.
- Widen the three `is_number_union` readers the original doc names:
  `funcs_shared.returns_number`, `funcs_shared.number_params`, and the store arm of
  `funcs_shared._number_fields_of` (accept `is_boxed_number_ann` /
  `is_number_union` as appropriate, while plain `float` stays a double).
- A stored `None` must be the shared None box (`emit_infra.number_field_store`
  already does that for a literal), and a read must be marked
  `_word_mark_maybe_none`.

## Acceptance

- `sty.join` / the exact solve produce `optnum` for `None` joined with `float`/`num`,
  and `ExactProgram.number_kind` answers it; `none` joined with `int` is unchanged.
- The four rows above print CPython's output in the whole-program build and in the
  per-file build, and an `int | None` slot still prints its ints without a float suffix.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label slot-float-or-none-part1 -- \
      python3 test_codegen_slot_float_or_none.py part1

It currently fails `method_set`, `outside_attr`, `returns_none`, `default_none` (whole
program) and the per-file rows, and passes `int_beside_none` (the regression pin). It
must exit 0 with every `part1` row passing in both builds.
