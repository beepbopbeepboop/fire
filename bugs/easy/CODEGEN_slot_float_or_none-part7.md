# CODEGEN: bool joined with a number in the exact solve

**Area:** exact-solve lattice join of `bool` with numbers, and the boxed number
annotation that holds it. Split from
`bugs/hard/CODEGEN_slot_float_or_none.md` (hard — no slot: opus), section 2, the
float-then-bool field bullet and the bool/int/float parameter bullet.

## Goal

`sty.join` returns `dyn` for `bool` joined with `int` or `float` even under
`_EXACT_NUMBERS[0]`, so a slot that holds a bool beside numbers is left open and keeps
its old C type. Two measured shapes:

1. A field that holds a float and then a bool/bool-and-int, whole program and per file:

       class C:
           def __init__(self):
               self.n = 0.5
       c = C()
       print(c.n)
       c.n = True
       print(c.n)
       c.n = 3
       print(c.n)
       c.n = 1.5
       print(c.n)

   CPython prints `0.5`, `True`, `3`, `1.5`; compiled prints `0.5`, `1.0`, `3.0`,
   `1.5`.

2. A parameter called with a bool, an int and a float, per-file build (`helper.py`
   defines `def f(x): print(x)`, `main.py` calls `f(True); f(2); f(1.5)`): CPython prints
   `True`, `2`, `1.5`; compiled prints `1`, `2`, `1`.

Cause: `sty.join` in `mojo/tsolve/sty.py` only has the int/float/num promotion arms
under `_EXACT_NUMBERS[0]`; the fall-through rule 4 returns `DYN` for a bool paired with
a number. `ExactProgram.number_kind` answers `''`, so `cross_module._annotation`
writes nothing and the slot stays the old C type (`double` or `int64_t`).

Next step: under `_EXACT_NUMBERS[0]`, join `bool` with any of `int`, `float`, `num`
(and optnum) to a distinct numeric union kind that carries `bool`; have
`ExactProgram.number_kind` answer it. Extend the number-union machinery in
`mojo/middle/types.py` (`_number_union_members`, `is_boxed_number_ann`,
`NUMBER_UNION_ANN`/the spelling used by `cross_module._annotation`) to recognise a
`bool` member and write/spell e.g. `bool | int | float`; map the kind to the word
(`int64_t`) in `cross_module._SLOT_CTYPES` and accept it in the `is_number_union`
readers. On store/read, a bool must be the existing tagged bool box
(`runtime/fire_runtime.c` `mojo_box_from_bool`; the boxed repr already prints `True`)
and the read marked `_word_mark_maybe_none` as for other word slots.

## Acceptance

- Shape 1 prints `0.5`, `True`, `3`, `1.5` (the whole-program and per-file builds).
- Shape 2 prints `True`, `2`, `1.5` in the per-file build.
- A `bool | int` slot still prints `True` and `3` correctly (not `1`/`True` conflated).

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label slot-float-or-none-part7 -- \
      python3 test_codegen_slot_float_or_none.py part7

It currently prints `0.5`, `1.0`, `3.0`, `1.5` for shape 1 and `1`, `2`, `1` for
shape 2; it must exit 0.
