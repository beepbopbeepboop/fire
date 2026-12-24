# CODEGEN: a property setter's parameter and the field it stores

**Area:** exact-solve modelling of `@property` / `@<name>.setter` methods. Split from
`bugs/hard/CODEGEN_slot_float_or_none.md` (hard — no slot: opus), section 2, the
property-setter bullet.

## Goal

Assigning a float through a property setter is cut to an int. Measured program:

    class T:
        def __init__(self, c):
            self._c = c
        @property
        def c(self):
            return self._c
        @c.setter
        def c(self, v):
            self._c = v
    t = T(1)
    print(t.c)
    t.c = 2.5
    print(t.c)
    t.c = 3
    print(t.c)

CPython prints `1`, `2.5`, `3`; compiled prints `1`, `2`, `3`.

Cause: `_Summarizer._new_fn` in `mojo/tsolve/summarize.py` sets
`fs.decidable = not (node.decorators or ...)`, so the `@property` getter and the
`@c.setter` method are both undecidable and the setter's `v` is never typed.
Separately, `_assign` flows a store to `t.c` after a field named `c`, not through the
setter parameter to the field `_c`, so `self._c` only ever sees the `int` from
`__init__`.

Next step: in `_new_fn`, accept `property`, `<name>.getter` and `<name>.setter`
decorators as modelled (decidable when the body is otherwise summarizable); in the
summarizer / exact scan, treat a read of `obj.prop` as the getter's return and flow an
assignment to `obj.prop` into the setter's parameter (and thus its `self._field`
store). The constructor store (`int`) joined with the setter store (`float`) then
makes `_c` a number word.

## Acceptance

- The program above prints `1`, `2.5`, `3` in the whole-program and per-file builds.
- A setter that is only ever assigned ints stays an int, and property reads keep
  working (getter return reaches the caller).

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label slot-float-or-none-part4 -- \
      python3 test_codegen_slot_float_or_none.py part4

It currently prints `1`, `2`, `3` where CPython prints `1`, `2.5`, `3`; it must exit 0.
