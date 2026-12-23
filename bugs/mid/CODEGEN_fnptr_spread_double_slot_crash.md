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