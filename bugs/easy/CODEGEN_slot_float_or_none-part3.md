# CODEGEN: a nested function called with ints and floats

**Area:** exact-solve modelling of a function defined inside a method or function.
Split from `bugs/hard/CODEGEN_slot_float_or_none.md` (hard — no slot: opus), section 2,
the function-defined-in-a-function bullet.

## Goal

A function defined inside another body (`def tw(x): return x * 2` inside `show`) keeps
the old C type for its parameter because the exact solve marks nested functions
undecidable. Measured program:

    class C:
        def show(self):
            def tw(x):
                return x * 2
            print(tw(3), tw(1.5), tw(2))
    C().show()

CPython prints `6 3.0 4`; compiled prints `6 2 4` (the float parameter is cut to an
int; the original doc measured the twin shape where the int printed as a float).

Cause: `_Summarizer._nested_def` in `mojo/tsolve/summarize.py` binds the local name
to kind `dyn` and sets `fs.decidable = False`. `ExactProgram.param_kinds` /
`ret_kind` / `number_locals` in `mojo/tsolve/exact.py` skip every `not fs.decidable`
function, so no number annotation is written for `tw`.

Next step: give a nested `FunctionDef` its own `FnSummary` key (do not collide with a
top-level function of the same name), bind the local name as kind `func` to that key
so direct calls in the enclosing body reach `_static_call`, and let `fs.decidable` be
True when the nested def has no decorator/generator/async and its body is
summarizable. A nested def that captures an outer variable must still open the
captured slot (or keep its summary non-decidable until closure capture is modelled).

## Acceptance

- The program above prints `6 3.0 4` in the whole-program and per-file builds.
- A nested function called only with ints still prints ints, and a nested function
  that reads/writes an outer variable is not mis-typed (or stays conservatively open).

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label slot-float-or-none-part3 -- \
      python3 test_codegen_slot_float_or_none.py part3

It currently prints `6 2 4` where CPython prints `6 3.0 4`; it must exit 0.
