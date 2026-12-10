# CODEGEN: `for` over a lazy bignum `range` iterates lazily (part 2 of 3)

Part of the split of `bugs/hard/CODEGEN_bignum_coercion_site_gaps.md` (direction 2: lazy range objects). Depends on part 1, which introduces the lazy bignum range value.

## Goal

A `for` loop over a bignum-bound `range` must yield elements one at a time, so that a `break` (or an exception) stops it without ever materializing the bound. CPython does this: `for i in range(2**100): print(i); break` prints `0` and returns.

Current behaviour: the range-for lowering in `mojo/backend_gimple/cpp_core.py` (around lines 13409 and 15060) iterates the `MojoList*` that `mojo_range` returns. Once part 1 makes the value lazy, the loop must walk start/stop/step directly and must not call into a list.

## Acceptance

- `for i in range(2 ** 100): print(i); break` prints `0` in the compiled binary and exits 0.
- `for i in range(2 ** 100, 2 ** 100 + 3): print(i)` prints the three CPython values, exact.
- `for i in range(10, 0, -3): print(i)` (int64 range) prints `10 7 4 1`, unchanged.
- A bignum step, `for i in range(0, 10, 2 ** 100): print(i)`, prints `0` only (CPython's answer).

## Done when

Test: `test_gimple_runner.py::test_gimple_range_bignum_for_loop_is_lazy` (added in this part, next to the part-1 test). Run:

    python3 -c "import test_gimple_runner as t; t.test_gimple_range_bignum_for_loop_is_lazy()"

It compiles, runs, and requires stdout to equal CPython's output for the Acceptance shapes. Run under `python3 tools/memslot.py --gb 8 --label range-for-lazy -- <cmd>`.
