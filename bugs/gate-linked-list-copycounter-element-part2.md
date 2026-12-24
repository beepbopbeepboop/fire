# Gate: imported test_utils.CopyCounter element resolves in-tree in LinkedList[T]

**Area:** in-tree resolution of `from test_utils import CopyCounter` and bare
inferred construction/iteration in `LinkedList[T]`. Split from
`bugs/hard/gate-linked-list-copycounter-element.md` (hard — no slot: opus).

## Goal

The imported half of the `linked-list-copycounter-element` pin compiles:

    from std.collections import LinkedList
    from test_utils import CopyCounter

with `CopyCounter(10)`, `CopyCounter(copy=x)` and
`LinkedList[CopyCounter](CopyCounter(1), CopyCounter(2))` iterated and printed.
`test_utils` is the stdlib-internal test package, locatable only in-tree: the
compiled file is anchored at the path
`<STDLIB_PATH>/test/collections/a20n474_probe_imported.mojo` (a path string
only; no file is created in the stdlib tree), which is the `compile_stdlib.py`
context where `_resolve_test_relative_module` in
`mojo/middle/funcs_shared.py` walks up and finds `test/test_utils/`.

In that context the imported generic `CopyCounter` must materialize an
instance (`_alloc_CopyCounter_...` in the generated C), with no undefined bare
extern, and the single-translation-unit binary must exit 0 and print exactly:

    10
    1
    1
    2
    2

Out-of-tree erasure is the measured scoping of the stdlib-internal
`test_utils` package (real Mojo resolves it only in-tree); this part does not
add a global fallback for the out-of-tree spelling. This part owns the
imported half and the ability to run that half alone. It is measured PASS on
current master; if it regresses, fix the root cause in import resolution or
generic instantiation rather than weakening the assertions.

## Acceptance

- `python3 test_linked_list_copycounter_element.py imported` prints
  `PASS  [imported] LinkedList[CopyCounter] bare ctor + iteration run (single-TU)`
  and exits 0.
- The generated C has no `extern int64_t CopyCounter` and no `= CopyCounter (`
  call, and contains `_alloc_CopyCounter` and the `_llcopyimported_main` entry.
- The binary's stdout is exactly `10\n1\n1\n2\n2\n` and its exit code is 0.
- No file is created in the stdlib tree (the anchor is only a path string),
  and the default (`python3 test_linked_list_copycounter_element.py`) still
  runs both halves unchanged.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label copycounter-part2 -- \
        python3 test_linked_list_copycounter_element.py imported

It currently prints the `PASS  [imported]` line and must keep exiting 0.
