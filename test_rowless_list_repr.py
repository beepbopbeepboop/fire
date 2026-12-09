#!/usr/bin/env python3
"""A row-less all-int list prints its ints, not a dereference of them.

`be2d55e0e` stopped recording a kinds row for a list whose slots are all
`int64_t`, so `list(d.keys())`, `sorted(<set>)` and `ks.sort()` on such a list
print through the codegen-emitted `_mojo_repr_list` ->
`_mojo_generic_elem_repr` pair, which has no kinds row to consult. That pair
classified every word above 65536 as a string and handed it to `mojo_repr_str`,
so a bare integer such as 100000 was dereferenced: SIGSEGV in the PRINT.

Small ints (<= 65536) and every value below the walker's guard printed fine,
which is why the bug only shows for keys like 100000 (a SIGSEGV, exit 139,
in the print of `list(d.keys())` over a dict keyed by 100000).

The guards below keep the other side of the same walker honest: a row-less
STRING list must still print its strings, and a struct/list/dict word must not
be re-read as an int.

Every case is a whole program run twice, once compiled through the GIMPLE
backend and once by CPython on the same text; stdout and exit status must
agree. The expected values are Python's, so a divergence is the compiler's.

Run:  python3 test_rowless_list_repr.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_classattr_comprehension import _compare

CASES = {
    'dict-keys-big-int': (
        "d = {100000: 1, 3: 2}\n"
        "print(list(d.keys()))\n"
    ),
    'set-sorted-big-int': (
        "print(sorted({100000, 3, 0}))\n"
    ),
    'sort-big-int': (
        "d = {100000: 1, 3: 2, 0: 3}\n"
        "ks = list(d.keys())\n"
        "ks.sort()\n"
        "print(ks)\n"
    ),
    'above-2gib-int': (
        "d = {3000000000: 1, 5: 2}\n"
        "print(list(d.keys()))\n"
    ),
    'row-less-str-list-kept': (
        "xs = ['a', 'c']\n"
        "print(xs)\n"
        "print(xs[0] + 'b')\n"
    ),
}


def main():
    problems = []
    for label, src in CASES.items():
        _compare(label, src, problems)
    if problems:
        for p in problems:
            print('FAIL  ' + p)
        return 1
    print('PASS  rowless_list_repr: a row-less int list prints its ints, '
          'and a row-less str list still prints its strings')
    return 0


if __name__ == '__main__':
    sys.exit(main())
