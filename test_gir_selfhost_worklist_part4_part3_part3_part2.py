#!/usr/bin/env python3
"""Pin the per-shape `mojo_list_set_kinds` rows the self-host measurement reads.

The self-host measurement (`test_gir_selfhost_worklist_part4_part3.py`) reads
the kinds strings out of a self-hosted `.ci` for five shapes and names the
failing arm from those readings (`[None]` -> `'n'`, `[True]` -> `'b'`, a name
bound to `True` -> `'b'`, `[1, "two", None, True]` -> `ipnb`, the dict-nested
inner `[None]` -> `'n'`). Only the composite and nested rows were pinned
cheaply (`test_gir_selfhost_worklist_part4_part3_part2.py`); nothing pinned
`[None]`, `[True]` or the name-bound `[x]`, nor the corpus file's own row
sequence the binary `.ci` is compared against. This test pins every row on
the reference path, in the fast tier, so a reference-side regression of a
`'n'`/`'b'` slot (or a moved corpus row) turns a cheap test red instead of
surviving until somebody builds the compiler.

Each shape is one literal, lowered on its own through
`gimple_codegen.compile_to_gimple`, and the corpus file is lowered as one
unit; the rows are read with `set_kinds_rows` imported from
`test_gir_selfhost_worklist_part4_part3_part2.py` (not a second copy of its
regexes) and asserted in order:

    x = [None]                          -> ['n']
    x = [True]                          -> ['b']
    b = True; x = [b]                   -> ['b']
    x = [1, "two", None, True]          -> ['ipnb']
    print({"outer": {"inner": [None]}}) -> ['n']
    p = None; x = [p]  (control, 'o')   -> ['o']
    x = [1, 2]         (control)        -> ['ii']
    tools/pydiff_corpus/strings/19_repr_containers.py as a whole, in order:
        ['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']

No build, no SELFHOST_OUT, no gcc. This part adds the pin the measurement
reads; it does not change compiler behaviour, and the corpus file's text is
not changed (its rows are pinned here instead).

Run:  python3 test_gir_selfhost_worklist_part4_part3_part3_part2.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple  # noqa: E402
from test_gir_selfhost_worklist_part4_part3_part2 import set_kinds_rows  # noqa: E402

CORPUS = os.path.join(HERE, 'tools', 'pydiff_corpus', 'strings',
                      '19_repr_containers.py')

CASES = [
    # (name, mojo source, expected kinds rows in order)
    ('none-single', 'x = [None]\nprint(x)\n', ['n']),
    ('true-single', 'x = [True]\nprint(x)\n', ['b']),
    ('name-bound-bool', 'b = True\nx = [b]\nprint(x)\n', ['b']),
    ('mixed-none-bool', 'x = [1, "two", None, True]\nprint(x)\n', ['ipnb']),
    ('dict-nested-none', 'print({"outer": {"inner": [None]}})\n', ['n']),
    ('none-name-control', 'p = None\nx = [p]\nprint(x)\n', ['o']),
    ('int-control', 'x = [1, 2]\nprint(x)\n', ['ii']),
]

CORPUS_EXPECTED = ['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']


def check_rows(shape: str, rows: list, want_rows: list) -> list:
    """Failures for one shape's rows, naming the shape, row index and byte."""
    failures = []
    if len(rows) != len(want_rows):
        failures.append(
            f"{shape}: row count {len(rows)} rows {rows!r}, "
            f"expected {len(want_rows)} rows {want_rows!r}")
    for index, (row, want) in enumerate(zip(rows, want_rows)):
        if row == want:
            continue
        if len(row) != len(want):
            failures.append(
                f"{shape}: row {index} is {row!r}, expected {want!r}")
            continue
        for slot, (got_byte, want_byte) in enumerate(zip(row, want)):
            if got_byte != want_byte:
                failures.append(
                    f"{shape}: row {index} slot {slot} is {got_byte!r}, "
                    f"expected {want_byte!r} (row {row!r} != {want!r})")
    return failures


def main() -> int:
    failures = []
    for name, src, want_rows in CASES:
        rows = set_kinds_rows(compile_to_gimple(src))
        case_fails = check_rows(name, rows, want_rows)
        print(f"{'FAIL' if case_fails else 'PASS'}  {name}: {rows!r}")
        failures.extend(case_fails)

    with open(CORPUS, encoding='utf8') as fh:
        corpus_src = fh.read()
    rows = set_kinds_rows(compile_to_gimple(corpus_src))
    case_fails = check_rows('corpus-19_repr_containers', rows, CORPUS_EXPECTED)
    print(f"{'FAIL' if case_fails else 'PASS'}  "
          f"corpus-19_repr_containers: {rows!r}")
    failures.extend(case_fails)

    if failures:
        for f in failures:
            print("FAIL " + f)
        return 1
    print(f"OK: {len(CASES)} literal shapes + corpus row sequence")
    return 0


if __name__ == '__main__':
    sys.exit(main())
