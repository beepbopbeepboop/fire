# CODEGEN: an overridden method returning int in one class and float in another

**Area:** exact-solve method dispatch when a variable holds values of two classes in
one hierarchy. Split from `bugs/hard/CODEGEN_slot_float_or_none.md` (hard — no slot:
opus), section 2, the overridden-method bullet.

## Goal

A method overridden in a subclass with a float return is cut to an int when one
variable holds an instance of either class. Measured program:

    class A:
        def get(self):
            return 1
    class B(A):
        def get(self):
            return 1.5
    o = A()
    print(o.get())
    o = B()
    print(o.get())

CPython prints `1` and `1.5`; compiled prints `1` and `1`.

Cause: `o` is assigned `A()` and `B()`; `sty.join(struct:A, struct:B)` is `dyn`
(the struct-with-struct rule in `mojo/tsolve/sty.py`). `solve._Solver.method`
returns `dyn` for a receiver of kind `dyn`, and `ExactProgram.open_unknown_receivers`
in `mojo/tsolve/exact.py` then calls `open_method(name, True)`, which adds `dyn` to
every `get` return (via `open_var(fs.ret)`) and to every parameter. `link_hierarchies`
had already linked the override returns, but the opened return is `dyn`, so
`number_kind` answers `''` and the old C type is `int64_t`.

Next step: stop treating a receiver whose flows are all known struct classes as an
unknown receiver. Either keep the candidate classes (a union-of-structs type in
`sty`/`solve`) or, in `ExactProgram`, resolve a method call whose receiver variable
has struct-class flows to each candidate's method summary (the override returns are
already unified by `link_hierarchies`), and skip `open_method(name, True)` for it.
An unknown receiver that truly may be any class must still be opened as today.

## Acceptance

- The program above prints `1` and `1.5` in the whole-program and per-file builds.
- A method called on a genuinely unknown/dynamic receiver still opens conservatively,
  and the same method called directly on `A()` / `B()` keeps both answers.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label slot-float-or-none-part6 -- \
      python3 test_codegen_slot_float_or_none.py part6

It currently prints `1` and `1` where CPython prints `1` and `1.5`; it must exit 0.
