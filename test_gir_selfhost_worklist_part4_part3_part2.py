#!/usr/bin/env python3
"""The reference lowering records the right per-slot kind bytes for None/bool literals.

A list literal whose slots are not all one scalar kind carries a kinds string
(one byte per slot) that `mojo_list_set_kinds` records on the list at run time.
A `None` slot must be `'n'` and a bool slot `'b'`; recording `'i'` for either
makes the runtime print `0`/`1` where CPython prints `None`/`True`.

This pins the kinds strings the reference (Python) compiler emits for four
literal shapes, through `gimple_codegen.compile_to_gimple`:

    [1, "two", None, True]        -> ipnb   (mixed; the None and bool slots are not 'i')
    [None]  (inner of
     {"outer": {"inner": [None]}}) -> n
    [True, False]                  -> bb
    [1, 2]                         -> ii     (control: homogeneous ints keep 'i')

Each shape is one literal, lowered on its own. The mixed literal's
`mojo_list_set_kinds` argument is checked for the same string.

It does not touch the self-hosted compiler and needs no build, so it runs in
the fast tier.

Run:  python3 test_gir_selfhost_worklist_part4_part3_part2.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple  # noqa: E402

_SLIT_DEF = re.compile(r'static char \* (_slit_\d+) = "((?:[^"\\]|\\.)*)";')
_TEMP_FROM_SLIT = re.compile(r'(_t\d+) = (_slit_\d+);')
_SET_KINDS = re.compile(r'mojo_list_set_kinds \(\s*([^,]+?)\s*,\s*([^)]+?)\s*\);')


def set_kinds_rows(c_text: str) -> list:
    """Every kinds string passed to `mojo_list_set_kinds` in the lowered C, in order.

    The argument is either a `_slit_N` literal or a temp assigned from one."""
    slits = dict(_SLIT_DEF.findall(c_text))
    temps = dict(_TEMP_FROM_SLIT.findall(c_text))
    rows = []
    for _lst, arg in _SET_KINDS.findall(c_text):
        name = temps.get(arg.strip(), arg.strip())
        if name in slits:
            rows.append(slits[name])
    return rows


CASES = [
    # (name, mojo source, expected kinds rows, slots that must not be 'i')
    (
        'mixed-none-bool',
        'x = [1, "two", None, True]\nprint(x)\n',
        ['ipnb'],
        {2: 'n', 3: 'b'},
    ),
    (
        'nested-none',
        'print({"outer": {"inner": [None]}})\n',
        ['n'],
        {0: 'n'},
    ),
    (
        'bool-pair',
        'x = [True, False]\nprint(x)\n',
        ['bb'],
        {0: 'b', 1: 'b'},
    ),
    (
        'int-control',
        'x = [1, 2]\nprint(x)\n',
        ['ii'],
        {},
    ),
]


def main() -> int:
    failures = []
    for name, src, want_rows, slot_kinds in CASES:
        case_fails = []
        rows = set_kinds_rows(compile_to_gimple(src))
        if rows != want_rows:
            case_fails.append(f"mojo_list_set_kinds rows {rows!r}, expected {want_rows!r}")
        for row in rows:
            for slot, kind in slot_kinds.items():
                if slot >= len(row):
                    case_fails.append(f"row {row!r} has no slot {slot}")
                elif row[slot] != kind:
                    case_fails.append(f"slot {slot} of {row!r} is {row[slot]!r}, expected {kind!r}")
        status = 'FAIL' if case_fails else 'PASS'
        print(f"{status}  {name}: {rows!r}")
        failures.extend(f"{name}: {m}" for m in case_fails)
    if failures:
        for f in failures:
            print("FAIL " + f)
        return 1
    print(f"OK: {len(CASES)} literal shapes")
    return 0


if __name__ == '__main__':
    sys.exit(main())
