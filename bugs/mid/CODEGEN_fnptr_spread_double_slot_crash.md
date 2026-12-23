# CODEGEN: a double element in a static spread through an fnptr/lambda VALUE crashes at run time

Found while probing the callable-value call shapes during the GIR part2-part2
adaptation round (2026-12-12). PRE-EXISTING ON MASTER, measured there; the
spread path it crashes in is master's `_lower_fnptr_spread_call`, untouched
by the part2-part2 branch.

## What was run

Reference GIMPLE backend (`test_gimple_runner.compile_mojo_to_gimple_exe` +
`gcc -fgimple` + run), vs CPython on the same text, on master
(07630bd1f) and on the part2-part2 branch — identical verdicts on both:

```python
def main():
    f = lambda a, b: a * b
    print(f(*[1.5, 2.5]))
main()
```

- CPython: `3.75`, exit 0.
- master AND the branch: the compiled exe CRASHES at run time (exit 1, a
  macOS stack trace through `_toplevel`/`main`), printing nothing.
- The ordinary spelling `f(1.5, 2.5)` (no spread) prints `3.75` correctly.
- The INT spread spelling `f = lambda a, b: a + b; f(*[1, 2])` prints `3`
  correctly — the gap is specific to a DOUBLE slot in the packed list.

## Root read (suspect, not yet diagnosed)

`_lower_fnptr_spread_call` (`mojo/backend_gimple/emit_calls.py`) packs the
call's arguments into a `MojoList *` and dispatches through `mojo_dyn_call`.
Its double branch appends with

```python
gen._rt_void('mojo_list_append_double_kinded', [f"{_a}", f"{_v}", "'i'"])
```

while the runtime declares

```c
void mojo_list_append_double_kinded(MojoList *l, double v, char prior);
/* append a double under kind 'd'; `prior` describes the slots already there */
```

— the third argument is the PRIOR-slot description, and `'i'` is passed
unconditionally (the function's own docstring says the 'd' kind "is recorded
at run time, so it may sit before or after a `*` spread whose length is
unknown here"). Whether the crash is the kind/prior row `mojo_dyn_call`
reads back for a double-returning lambda, or the helper's dispatch on the
lambda's parameter kinds, is unmeasured.

## Exact next step

Diagnose on master: instrument (or read) `mojo_dyn_call`'s slot-kind
dispatch for the packed list and the `prior` argument's effect on the kind
row; fix the kind recorded for double slots (or the read side), then pin:
the float spread above, a mixed `f(*[1, 2.5])`, and a double-returning
lambda through the same path. Measure each against CPython; record the
verdicts here. Not the part2-part2 arm: that arm's expansion sites all
succeed or decline cleanly here — the crash is inside master's runtime
packing helper for callable values.

## Done when

A new pin in `test_codegen_fnptr_spread_double.py` (to be written with the fix;
see Status) compiles and runs the program below through `fire.py build` and
requires stdout identical to CPython's, and this doc is then deleted:

```python
def main():
    f = lambda a, b: a * b
    print(f(*[1.5, 2.5]))
    g = lambda a, b: a + b
    print(g(*[1, 2]))
    print(g(*[1, 2.5]))
    print(f(*[1.5, 2.5]) + 1.0)
    print(f(1.5, 2.5))
main()
```

CPython prints `3.75`, `3`, `3.5`, `4.75`, `3.75`.

## Status (2026-12-22, round 1: diagnosed, planned, no fix landed)

**The root read above is wrong.** `mojo_list_append_double_kinded`'s `prior`
argument is not involved. Measured on this branch (23943745b):

- `f(*[1.5, 2.5])` does NOT crash in the callee. `mojo_dyn_call`
  (`runtime/fire_runtime.c`) REFUSES the call: its positional list carries a
  'd' kind, and the non-generator arm raises
  `TypeError: a float argument cannot be passed through a dynamic call to a
  function value that is not a compiled generator`. Exit 1, with a stack
  trace through `mojo_dyn_call` from `_gimple_main`. The `_lower_fnptr_spread_call`
  packing is correct; the refusal is the only thing that fires.
- The refusal exists because a plain function pointer has no way to receive a
  double: `mojo_dyn_call` dispatches on integer words only, and the typed
  `mojo_fnptr_call_DN` twins exist only for call sites whose argument TYPES
  are static. A spread's element kinds are known only at run time.

**The real defect is one level down: the lambda's parameters are int64 words.**
An untyped `lambda a, b: ...` is lifted with integer parameters, so a double
handed to it in an FP register is read from an integer register that holds 0.
Evidence from a probe built on the fixed tree (below):

- `g = lambda a, b: a + b; g(*[1, 2.5])` printed `1`; CPython `3.5`. That is
  `1 + 0`: `1` went to `x0`, `2.5` to `d0`, and `b` read `x1`.
- `f(*[1.5, 2.5])` printed `0` (`0 * 0`).
- `f(1.5, 2.5)` with NO spread, which never reaches `mojo_dyn_call`, ALSO
  prints `0` on this branch (the doc's "prints 3.75 correctly" does not hold
  here). It is the typed `_fnptr_family 'D'` path (`mojo_fnptr_call_D2`):
  it passes doubles to an int-typed lambda. So this is a second, pre-existing
  symptom of the same root, not something the spread packing introduced.

### Tried and reverted (do NOT retry as-is)

A mixed-register route in `mojo_dyn_call`: pass ints in six integer
registers and doubles in eight FP registers, via one 6-word + 8-double
signature (correct under AAPCS64 / SysV for a callee whose parameters are
typed). Built and run: the program then prints `0 3 1 1.0 0` instead of
`3.75 3 3.5 4.75 3.75`. It turned a LOUD refusal into SILENT WRONG ANSWERS
because the lambda's parameters are int words, so the mixed route is only
sound when the callee's parameter classes match the list's kinds — which
nothing at the spread site knows. Reverted; the refusal stays.

### Decision for the controller (the fix needs one)

The doubles have to reach an untyped lambda in a form its int-typed parameters
can carry. Two readings, to choose between:

- **(B, recommended) box the double as a word.** For an UNTYPED callee (a
  plain lambda or def with no float annotation), pack each double as a double
  BOX (`mojo_box_double`), appended with `mojo_list_append_int` so it stays
  kind 'i' and is not refused. The int-typed body then receives a box word;
  the existing float-box arithmetic (`mojo_float_arith_select`, "operands may
  be float boxes") computes `a * b` / `a + b` as doubles, and the result is
  a box word the caller narrows via `_callable_ret_types` /
  `_narrow_callable_result`. Typed generator parameters keep the raw 'd'
  bit route (`test_link_mode.py::test_generator_value_called_with_double_beside_star_spread`
  must stay green). The packing choice (box vs raw bits) is per CALLEE, so
  `_lower_fnptr_spread_call` needs the callee's parameter typing, or the
  runtime needs a per-callee registry bit; this is the design to settle.
- **(A) type the lambda's untyped parameters double** when any call site (or
  the spread's element kinds) says so. Not available at a spread site (the
  element kinds are run-time), so this only fixes non-spread calls. Does NOT
  close the doc.

### Exact next steps

1. Read `_lower_LambdaExpr` (`mojo/backend_gimple/emit_calls.py`) for how an
   untyped lambda's parameter and return types are chosen, and whether a
   per-callee "untyped, takes boxed words" marker can be recorded next to
   `_callable_ret_types` (the same way `_kind_tested_params` is stamped).
2. Decide (B) vs (A) with the owner; (B) is the implementation sketch above.
3. Write `test_codegen_fnptr_spread_double.py`: compile and run the Done-when
   program through `fire.py build` (wrap in `python3 tools/memslot.py --gb 8`)
   and compare to CPython. Confirm it FAILS on this tree first (it does:
   TypeError, then wrong values).
4. Implement (B) in `_lower_fnptr_spread_call` plus the lambda marker, make
   the Done-when test pass, delete this doc, `python3 tools/dangling_doc_refs.py --ratchet`.

### Probe (for the next round)

`FIRE_KEEP_BUILD_SCRATCH=1` did NOT keep the scratch dir on this branch (the
`.<stem>.build` directory was gone after the build), so reading the lifted
lambda's C needs another route (e.g. a `.ci` dump option, or printing
`_lower_LambdaExpr`'s chosen param types under a debug env var).

## Status (2026-12-22, round 2: pin landed, fix not landed)

Landed `test_codegen_fnptr_spread_double.py`: the `## Done when` program,
built through `test_link_mode._run_single_file_vs_cpython` and compared with
CPython. It FAILS on this tree (run under `tools/memslot.py --gb 8`):
`rc=1 stdout=''` against CPython `3.75\n3\n3.5\n4.75\n3.75\n`. The first
statement already refuses (`f(*[1.5, 2.5])` through `mojo_dyn_call`), so the
pin does not yet reach the int-word lambda body; once the refusal is lifted,
the wrong-value symptoms above take over.

Still open: the fix itself. Design (B) above (box doubles for an UNTYPED
callee, per-callee marker stamped in `_lower_LambdaExpr`) is not implemented.
Two parts of it were not measured this round: the return narrowing for
`f(*[1.5, 2.5]) + 1.0`, and how the typed `_fnptr_family 'D'` call site
(`f(1.5, 2.5)`) learns the callee is untyped when `f` is a variable, not a
name. Those two must be settled before the box route is coded.
