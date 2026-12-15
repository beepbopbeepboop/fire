#!/usr/bin/env python3
"""The five-shape kinds-row check has teeth, without a self-hosted binary.

`test_gir_selfhost_worklist_part4_part3.py` reads each of the doc's five one-line
shapes' self-hosted `.ci` and requires the reference's kinds row (`n`, `b`, `b`,
`ipnb`, `n`); that check only runs against a built compiler. This pin drives the
SAME row-checking logic (`kinds_rows` / `check_shape_row` / `check_ci`, imported
from that test) against synthetic `.ci` text in the reference's lowering shape, so
a weakening that would let a misrecorded `'i'` (the compiled-path None/bool-slot
defect this doc tracks) or a missing row through is caught on any machine, in
under a second.

It is the regression test for the row check: it FAILS if `check_shape_row` stops
rejecting an `'i'` where a None/bool slot is expected, or if a shape's expected
row stops being required. It does not need, and must not be given, SELFHOST_OUT.

Run:  python3 test_gir_selfhost_worklist_part4_part3_shapes.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gir_selfhost_worklist_part4_part3 import (  # noqa: E402
    FIVE_SHAPES, check_ci, check_shape_row, kinds_rows)


def _ci_with_rows(*kinds):
    """A minimal `.ci` whose `mojo_list_set_kinds` rows are `kinds`, in order.

    Same shape the reference lowers to (and `kinds_rows` parses): a `_slit_N`
    string def per kind, a `_tN = _slit_M` temp, then the call naming the temp.
    """
    lines = []
    slit_ids = []
    for i, kind in enumerate(kinds):
        sid = 10000 + i
        slit_ids.append(sid)
        lines.append('static char * _slit_%d = "%s";' % (sid, kind))
    for i, sid in enumerate(slit_ids):
        lines.append('  _t%d = _slit_%d;' % (i + 1, sid))
    for i in range(len(kinds)):
        lines.append('  mojo_list_set_kinds (_lst%d, _t%d);' % (i + 1, i + 1))
    return '\n'.join(lines) + '\n'


def main() -> int:
    failures = []

    # 1. Each shape's expected row is parsed back exactly and passes its check.
    for stem, _src, expected, label in FIVE_SHAPES:
        ci = _ci_with_rows(expected)
        rows = kinds_rows(ci)
        if rows != [expected]:
            failures.append('%s: fixture rows %r != [%r]' % (stem, rows, expected))
        probs = check_shape_row(ci, expected, label)
        if probs:
            failures.append('%s: correct row rejected by check_shape_row: %r'
                            % (stem, probs))

    # 2. A None/bool slot misrecorded as 'i' FAILS, and the message blames the 'i'.
    for stem, _src, expected, label in FIVE_SHAPES:
        probs = check_shape_row(_ci_with_rows('i'), expected, label)
        if not probs:
            failures.append('%s: misrecorded "i" row PASSED (check has no teeth)' % stem)
        elif not any("'i'" in p for p in probs):
            failures.append('%s: misrecorded "i" failure does not name the i: %r'
                            % (stem, probs))

    # 3. A missing row FAILS.
    empty = 'static char * _slit_1 = "x";\n'
    for stem, _src, expected, label in FIVE_SHAPES:
        if not check_shape_row(empty, expected, label):
            failures.append('%s: missing row PASSED (check has no teeth)' % stem)

    # 4. The composite misrecord ('ipnb' -> 'ipii': None+bool both read 'i') FAILS.
    if not check_shape_row(_ci_with_rows('ipii'), 'ipnb', 'composite'):
        failures.append('composite misrecord ipii PASSED (check has no teeth)')

    # 5. The corpus check (check_ci) still requires both ipnb and n.
    if check_ci(_ci_with_rows('ipnb', 'n', 'ii')):
        failures.append('check_ci rejected a correct ipnb/n/ii corpus')
    if not check_ci(_ci_with_rows('ii', 'n')):
        failures.append('check_ci accepted a corpus missing ipnb')
    if not check_ci(_ci_with_rows('ipnb', 'ii')):
        failures.append('check_ci accepted a corpus missing n')

    for f in failures:
        print('FAIL:', f)
    if not failures:
        print('PASS: five-shape row check has teeth -- correct rows accepted, '
              'misrecorded i / missing rows rejected, corpus ipnb+n required')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
