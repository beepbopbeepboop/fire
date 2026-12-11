# A lone width `%`-piece returned as a value leaks its buffer

Part 5 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary whose consumer does not let it escape must be freed.

## Goal

The width forms (`"%5s" % x`, `"%-4d" % x`) free their buffer when a consumer takes the rendered string (Status
2026-12-10f/g in the hard doc: `print` consumes and frees them). When the lone piece is RETURNED as the value of a
function, or assigned to a name that outlives the statement, the buffer must instead be handed over, not freed. Confirm
the current behaviour first: in `mojo/backend_gimple/` find where a width piece registers its buffer as fresh, and make
the return path (and any let-binding path) transfer ownership to the caller (no free in the callee, no double free at
the consumer), while the consumed-by-call path keeps freeing as it does now.

Measure first with `compile_to_gimple` on `def f(x): return "%5s" % x` and on `print(f("a"))` to see the buffer
lifetime in each.

## Acceptance

- `def f(x): return "%5s|" % x` followed by `print(f("a"))` prints `    a|` (or the current correct output) with no
  double free and no use-after-free under a linked run in a 1000-iteration loop.
- The `print("%5s" % s)` case still frees its buffer exactly once.

## Done when

Test (new): `test_width_piece_returned_ownership.py` in the repo root.
Command: `python3 test_width_piece_returned_ownership.py`
Red before the change if the return path frees early, otherwise the test pins the ownership transfer and the
`print` case; green after. Both cases must pass together.

Pins that must stay green: `test_print_frees_fresh_temp.py`, `test_call_arg_nonescaping_frees.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
