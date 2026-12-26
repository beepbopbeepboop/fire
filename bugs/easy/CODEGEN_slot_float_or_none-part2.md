# CODEGEN: operator-method parameters and fields (binary dunder operand flow)

**Area:** exact-solve flow for binary operator dunder methods. Split from
`bugs/hard/CODEGEN_slot_float_or_none.md` (hard — no slot: opus), section 2, the
operator-method bullet and its next step.

## Goal

Parameters of operator methods are opened by the exact solve (`dyn`), so a field the
operator builds is cut to an int. Measured program:

    class V:
        def __init__(self, x):
            self.x = x
        def __add__(self, o):
            return V(self.x + o.x)
        def __mul__(self, k):
            return V(self.x * k)
    a = V(1.5)
    b = V(2)
    print((a + b).x, (a * 2).x, (a * 0.5).x)

CPython prints `3.5 3.0 0.75`; compiled prints `3.5 3.0 0.0`.

Cause: `ExactProgram._scan_class` in `mojo/tsolve/exact.py` opens the parameters of
every dunder except `__init__` (`if foreign or (dunder and m != '__init__'):
self.open_params(fs)`) and opens every dunder return (`self.open_var(fs.ret)`). So
`o` and `k` receive `dyn`, `number_kind` answers `''`, and the field keeps the old
`int64_t` type.

Next step: flow both operands of a binary operator (`a + b`, `a * b`, and the other
arithmetic/comparison dunders) to `__add__` / `__radd__`, `__mul__` / `__rmul__`, etc.
of the classes the solve sees in `a` and `b`, then stop opening those dunders in
`_scan_class`. Keep dunders the runtime calls itself (`__str__`, `__repr__`,
`__hash__`, `__eq__`, `__len__`, ...) opened as they are.

## Acceptance

- The program above prints `3.5 3.0 0.75` (whole program and per-file build).
- An unannotated operator-method parameter that receives ints and floats is annotated
  as the number word (`int | float`) instead of being left open, while its return and
  fields containing ints still print ints.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label slot-float-or-none-part2 -- \
      python3 test_codegen_slot_float_or_none.py part2

It currently prints `3.5 3.0 0.0` where CPython prints `3.5 3.0 0.75`; it must exit 0.
