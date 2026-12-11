# `zip(...)` / `enumerate(...)` over a fresh iterable leaves the iterable unfreed

Part 13 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a loop must be released when the loop is done, on every exit path.

## Goal

Measured with `compile_to_gimple` on the current tree: `for a, b in zip(s.split(","), s.split(";")):` builds
`_t2` and `_t4` via `mojo_str_split` and iterates them by index, with no `mojo_cleanup_push_*` and no free in
the body; `for i, x in enumerate(s.split(",")):` leaks its split list the same way. A plain `for x in
s.split(","):` does this correctly — the plain-for path registers the fresh iterable with
`mojo_cleanup_push_list_strs` (`mojo/backend_gimple/emit_loops.py`, the two call sites in the generic for
lowering), so it is released on loop exit.

Give `_gen_for_zip` and `_gen_for_enumerate` (same file) the plain-for treatment for a fresh iterable operand:
register it on the cleanup stack (`mojo_cleanup_push_list_strs` when it owns its strings, the plain list push
otherwise — measure which cases the plain-for path distinguishes and mirror it), so break/continue/return
inside the body release it exactly once. A named iterable (`for a, b in zip(xs, ys)`) keeps its owner and must
not be pushed. Do not change the plain-for path.

Measure first with `compile_to_gimple` on the `zip`/`enumerate` snippets above and on the plain-for snippet
for the shape to mirror, before changing anything.

## Acceptance

- The generated C for `zip(s.split(","), s.split(";"))` and `enumerate(s.split(","))` loop bodies registers
  each fresh split list for cleanup (push present), and a linked run prints the CPython sums.
- A named iterable passed to `zip`/`enumerate` is not registered/freed by the loop.
- `break` and `return` inside the loop body still produce the CPython answers (single release, no crash, no
  double free under a 1000-iteration linked run).

## Done when

Test: `test_zip_enumerate_frees_fresh_iterable.py` (new; `compile_to_gimple` shape assertions plus linked
runtime loops including break/return-inside-body cases).
Command: `python3 test_zip_enumerate_frees_fresh_iterable.py`
Red before the change on the zip/enumerate cases, green after.

Pins that must stay green: `test_truthiness_frees_fresh_temp.py` and the existing for-loop free coverage in
`test_slice_frees_fresh_receiver.py`'s family (the plain-for split shape must be unchanged).

Not owed here: stdlib compile and the self-host build (the integrator's).
