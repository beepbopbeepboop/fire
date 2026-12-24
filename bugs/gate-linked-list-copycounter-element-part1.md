# Gate: local CopyCounter-class element in LinkedList[T] materializes and runs

**Area:** single-translation-unit materialization and iteration of a local
CopyCounter-class struct in `LinkedList[T]`. Split from
`bugs/hard/gate-linked-list-copycounter-element.md` (hard — no slot: opus).

## Goal

The local half of the `linked-list-copycounter-element` pin defines a faithful
local copy of stdlib `test_utils.CopyCounter`'s shape: a generic struct with
type-parameter defaults (`T = NoneType`, `*trivial_copy: Bool = False`), three
`__init__` overloads (default, value with the comptime assert over
`Self.T.__copy_ctor_is_trivial`, and the keyword copy constructor). It then
uses BARE inferred construction `CopyCounter(10)` / `CopyCounter(copy=x)` in
`LinkedList[CopyCounter](CopyCounter(1), CopyCounter(2))`, iterates it with
`for e in l`, and prints `len(l)`.

In the single-translation-unit path (`compile_module_to_c` + gcc `-fgimple`
plus the runtime and a wrapper `main`), the bare inferred constructor must
materialize the struct (`_alloc_CopyCounter` in the generated C), not lower to
an undefined bare extern (`extern int64_t CopyCounter (...)` / `=
CopyCounter (...)`). The compiled binary must exit 0 and print exactly:

    10
    1
    1
    2
    2

This part owns the local half and the ability to run that half alone. It is
measured PASS on current master; the case selector is the pinned entry point.
If it regresses, fix the root cause in the compiled path rather than weakening
the assertions.

## Acceptance

- `python3 test_linked_list_copycounter_element.py local` prints
  `PASS  [local] LinkedList[CopyCounter] bare ctor + iteration run (single-TU)`
  and exits 0.
- The generated C has no `extern int64_t CopyCounter` and no `= CopyCounter (`
  call, and contains `_alloc_CopyCounter` and the `_llcopycounter_main` entry.
- The binary's stdout is exactly `10\n1\n1\n2\n2\n` and its exit code is 0.
- The default (`python3 test_linked_list_copycounter_element.py`) still runs
  both halves unchanged.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label copycounter-part1 -- \
        python3 test_linked_list_copycounter_element.py local

It currently prints the `PASS  [local]` line and must keep exiting 0.
