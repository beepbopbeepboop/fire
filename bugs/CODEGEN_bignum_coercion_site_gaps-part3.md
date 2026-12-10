# CODEGEN: materializing a bignum `range` still refuses; corpus row pins it (part 3 of 3)

Part of the split of `bugs/hard/CODEGEN_bignum_coercion_site_gaps.md` (direction 2: lazy range objects). Depends on parts 1 and 2.

## Goal

Once `range` is lazy (parts 1-2), only the operations that really need a list must refuse. `list(range(2 ** 100))` must still raise OverflowError with CPython's message, because CPython does the same when it materializes such a range. The three-engine row and the pydiff corpus row must agree with the new semantics.

## Acceptance

- `list(range(2 ** 100))` raises OverflowError `Python int too large to convert to C ssize_t`, caught by `except OverflowError`, in the compiled binary.
- `list(range(5))` and `list(range(10, 0, -3))` are unchanged.
- The pydiff corpus row `flow/43_bignum_coercion_sites.py` and the three-engine row `bignum_coercion_sites` in `test_runtime_diff.py` run green with the new semantics: `r[0]`, `r[1]` lazy answers match CPython.
- Process stays inside its memclass: the program with `range(2 ** 100)` used only for indexing does not get killed by the memory ceiling.

## Done when

Test: `test_gimple_runner.py::test_gimple_range_bignum_materialize_refuses_and_lazy_index_matches` (added in this part). Run:

    python3 -c "import test_gimple_runner as t; t.test_gimple_range_bignum_materialize_refuses_and_lazy_index_matches()"

It must compile, run under `python3 tools/memslot.py --gb 8 --label range-materialize -- <cmd>`, and require the output to match CPython for both the refusal and the indexing shapes.

## Status

**2026-12-10 — partial: coverage landed; the lazy-range half is still blocked on parts 1-2.**

What landed (this commit):
- `test_gimple_runner.py::test_gimple_list_of_bignum_range_raises_cpython_message`
  pins Acceptance item 1 exactly: `list(range(2 ** 100))` is caught by
  `except OverflowError` and prints `Python int too large to convert to C ssize_t`,
  the same text CPython prints (checked with python3 locally). It passes on
  current master; it is a pin, not a behaviour change, because the refusal in
  `_range_bound_word` / `mojo_range` already gave this answer. The existing
  `test_gimple_range_bignum_bound_refuses_instead_of_materializing` covers
  `len(range(...))` and the step shapes but not the message text.

What is still missing before this doc can be deleted:
- The named Done-when test `test_gimple_range_bignum_materialize_refuses_and_lazy_index_matches`
  does not exist yet, and cannot pass until part 1 makes `r = range(2 ** 100); r[0]`
  lazy. Its lazy-index shape must be added once part 1 lands.
- Part 1 (`work/bug-codegen-bignum-coercion-site-gaps-pa`) and part 2
  (`work/bug-codegen-bignum-coercion-site-gaps-pa-2`) are still held by other
  workers (see `tools/control.py claims`); nothing on this branch touches
  `mojo_range` or the range lowering in `mojo/backend_gimple/cpp_core.py`.
- The acceptance's corpus row `flow/43_bignum_coercion_sites.py` does not exist in
  the tree. The three-engine row `bignum_coercion_sites` in `test_runtime_diff.py`
  (around line 1898) covers `chr` and `int(float)` only and contains no `range`, so
  it cannot witness lazy `r[0]`/`r[1]`. The lazy-index witness has to be a new
  row, or the new row added to the corpus by the part-1 worker.
- Memory-ceiling acceptance (indexing a `range(2 ** 100)` stays inside its
  memclass) is part-1 behaviour and is unmeasured here.
