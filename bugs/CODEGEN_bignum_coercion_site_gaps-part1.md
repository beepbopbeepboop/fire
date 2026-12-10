# CODEGEN: lazy `range` value for a bignum bound — indexing answers like CPython (part 1 of 3)

Part of the split of `bugs/hard/CODEGEN_bignum_coercion_site_gaps.md` (direction 2: lazy range objects).

## Goal

In the compiled path, `r = range(2 ** 100)` must build a lazy range value instead of materializing the bound, so that `r[0]` and `r[1]` answer `0` and `1` exactly as CPython does. The interpreter already does this (it uses CPython's own `range`), so this part is compiled-path only.

Current behaviour: `mojo_range` (`runtime/fire_runtime.c`, around line 23466) builds a real `MojoList`, and the `range` lowering in `mojo/backend_gimple/cpp_core.py` (around lines 5937-5942) calls it for every `range` value. The bignum bound is refused at that site with OverflowError (the 2026-12-08 landing), so `r[0]` never runs.

Scope of this part: the VALUE representation and indexing only (`r[i]`, `len(r)`). Iteration in `for` loops is part 2. Changing `list(range(...))` and the corpus row is part 3.

## Acceptance

- `r = range(2 ** 100); print(r[0], r[1])` prints `0 1`, with exit 0, in the compiled binary.
- `r = range(2 ** 100, 2 ** 100 + 5); print(r[0])` prints `1267650600228229401496703205376` (CPython's value).
- `len(r)` for a bignum-bound range raises OverflowError with message `Python int too large to convert to C ssize_t` (CPython's message), and the process does not hang or allocate.
- Ordinary int64 ranges (`range(5)`, `range(10, 0, -3)`) are unchanged: they still build the existing list-backed value, and `test_gimple_runner.py` tests for them still pass.
- The existing refusal test `test_gimple_range_bignum_bound_refuses_instead_of_materializing` is updated in this commit: its `r = range(2 ** 100)` / `len(r)` expectation stays OverflowError, and the `r[0]` shape is added to pin the new behaviour.

## Done when

Test: `test_gimple_runner.py::test_gimple_range_bignum_lazy_getitem_matches_cpython` (add it next to `test_gimple_range_bignum_bound_refuses_instead_of_materializing`). Run:

    python3 -c "import test_gimple_runner as t; t.test_gimple_range_bignum_lazy_getitem_matches_cpython()"

It must compile the program with `fire.py build`, run it, and require stdout to match CPython's output for the Acceptance shapes. Run it under `python3 tools/memslot.py --gb 8 --label range-lazy -- <cmd>`.
