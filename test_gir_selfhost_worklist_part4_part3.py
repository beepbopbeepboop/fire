#!/usr/bin/env python3
"""The self-hosted compiler records the same per-slot kind bytes as the reference.

`repr([1, "two", None, True])` must reach CPython's text, and the list must carry
the kinds string `ipnb` (`'b'` for the bool, `'n'` for the None); the inner `[None]`
of `repr({"outer": {"inner": [None]}})` must carry `'n'`. Both are recorded by
`mojo_list_set_kinds` in slot order by the literal lowering (emit_exprs.py,
`_literal_slot_kinds` / `_literal_needs_kinds`). A self-hosted compiler that
substitutes `'i'` for a None or bool slot prints `0`/`1` where CPython prints
`None`/`True`.

This test needs a BUILT self-hosted compiler, so it cannot run from a bare
checkout. It fails (it does not skip) when SELFHOST_OUT is unset, because a
skipped check is a check nobody ran.

Run:  SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4_part3.py

The verdict comes from `tools/selfhost_probe.py probe <SELFHOST_OUT> <program>`,
which writes the self-hosted `.ci` to `<SELFHOST_OUT>/probe/19_repr_containers.ci`.

It also probes the doc's five one-line shapes (`FIVE_SHAPES` below) and requires
each to carry the reference's kinds row (`n`, `b`, `b`, `ipnb`, `n`), so one run
is the whole five-shape proof the doc's Goal asks for, not just the corpus file's
two rows. The row-checking logic is pinned without a binary by
`test_gir_selfhost_worklist_part4_part3_shapes.py`, which fails if a misrecorded
`'i'` or a missing row would slip through.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'strings', '19_repr_containers.py')
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')
EXPECTED_VERDICT_NAME = '19_repr_containers'

# The five one-line shapes of the None/bool list-slot-kinds worklist, each
# materialised and probed by `main`. `expected` is the kinds row the reference
# records for that shape's only list literal -- part 2's measurement table,
# re-measured on the reference path (each `.ci` carries exactly this one row).
# A compiled path that substitutes `'i'` for a None or bool slot (the defect
# fixed by d6c9a9042's one literal-None predicate and 7477c2c07's name-text
# keying of `_bool_valued`) reads a different row and fails here.
FIVE_SHAPES = [
    ('shape1_none',       'x = [None]\nprint(x)\n',                     'n',
     '[None]'),
    ('shape2_true',       'x = [True]\nprint(x)\n',                     'b',
     '[True]'),
    ('shape3_namebool',   'b = True\nx = [b]\nprint(x)\n',              'b',
     '[b] (name-bound bool)'),
    ('shape4_composite',  'x = [1, "two", None, True]\nprint(x)\n',     'ipnb',
     '[1, "two", None, True]'),
    ('shape5_dictnested', 'print({"outer": {"inner": [None]}})\n',      'n',
     '{"outer": {"inner": [None]}} inner [None]'),
]

_SLIT_DEF = re.compile(r'static char \* (_slit_\d+) = "((?:[^"\\]|\\.)*)";')
_TEMP_FROM_SLIT = re.compile(r'(_t\d+) = (_slit_\d+);')
_SET_KINDS = re.compile(r'mojo_list_set_kinds \(\s*([^,]+?)\s*,\s*([^)]+?)\s*\);')


def kinds_rows(ci_text: str) -> list:
    """Every kinds string passed to `mojo_list_set_kinds` in a `.ci`, in order.

    The argument is either a `_slit_N` literal or a temp assigned from one
    (`_t6 = _slit_10001;`), which is how the reference lowers it."""
    slits = dict(_SLIT_DEF.findall(ci_text))
    temps = dict(_TEMP_FROM_SLIT.findall(ci_text))
    rows = []
    for _lst, arg in _SET_KINDS.findall(ci_text):
        arg = arg.strip()
        name = temps.get(arg, arg)
        if name in slits:
            rows.append(slits[name])
    return rows


def check_ci(ci_text: str) -> list:
    """The failures in a self-hosted `.ci`'s kinds rows, as messages (empty = pass)."""
    rows = kinds_rows(ci_text)
    problems = []
    if 'ipnb' not in rows:
        problems.append("no mojo_list_set_kinds row 'ipnb' for [1, \"two\", None, True]; "
                        "rows seen: %r" % rows)
    if 'n' not in rows:
        problems.append("no mojo_list_set_kinds row 'n' for the inner [None]; "
                        "rows seen: %r" % rows)
    return problems


def check_shape_row(ci_text: str, expected: str, label: str) -> list:
    """The failures in one shape's self-hosted `.ci` kinds rows (empty = pass).

    The shape's only list literal must carry `expected`. A None or bool slot
    misrecorded as `'i'` on the compiled path makes the row read `'i'` (the
    decision table's failing reading), so an exact-`'i'` row is reported as the
    blamed arm rather than a bare missing row."""
    rows = kinds_rows(ci_text)
    if expected in rows:
        return []
    if 'i' in rows:
        return ["%s: kinds row reads 'i' (expected '%s') -- a None/bool slot was "
                "misrecorded; the compiled-path detection answered False; rows "
                "seen: %r" % (label, expected, rows)]
    return ["%s: no mojo_list_set_kinds row '%s'; rows seen: %r"
            % (label, expected, rows)]


def main() -> int:
    out_dir = os.environ.get('SELFHOST_OUT')
    if not out_dir:
        print('FAIL: SELFHOST_OUT is unset. This test needs a built self-hosted compiler '
              '(tools/selfhost_probe.py build <dir>) and must not skip.')
        return 1
    if not os.path.exists(os.path.join(out_dir, 'mojo_selfhost')):
        print('FAIL: no mojo_selfhost binary in SELFHOST_OUT=%s' % out_dir)
        return 1
    proc = subprocess.run([sys.executable, PROBE, 'probe', out_dir, PROGRAM],
                          capture_output=True, text=True)
    line = next((ln for ln in proc.stdout.splitlines()
                 if ln.startswith(EXPECTED_VERDICT_NAME)), '')
    failures = []
    if proc.returncode != 0 or ' identical' not in line:
        failures.append('probe verdict for %s is not identical (exit %d): %r'
                        % (EXPECTED_VERDICT_NAME, proc.returncode, line or proc.stdout[-400:]))
    ci_path = os.path.join(out_dir, 'probe', EXPECTED_VERDICT_NAME + '.ci')
    if not os.path.exists(ci_path):
        failures.append('no self-hosted .ci at %s' % ci_path)
    else:
        with open(ci_path, encoding='utf8', errors='replace') as fh:
            failures.extend(check_ci(fh.read()))
    # The five one-line shapes: each must carry the reference's kinds row. The
    # probe writes the self-hosted `.ci` to <out_dir>/probe/<stem>.ci; the row
    # check (not the probe's verdict) is the pass/fail, per the doc's step 3 --
    # the verdict is printed alongside as the recorded reading.
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        paths = []
        for stem, source, _expected, _label in FIVE_SHAPES:
            p = os.path.join(td, stem + '.py')
            with open(p, 'w') as fh:
                fh.write(source)
            paths.append(p)
        proc5 = subprocess.run([sys.executable, PROBE, 'probe', out_dir] + paths,
                               capture_output=True, text=True)
        verdict = {}
        for ln in proc5.stdout.splitlines():
            head = ln.split()
            if head:
                verdict[head[0]] = ln.strip()
        for stem, _source, expected, label in FIVE_SHAPES:
            ci_path = os.path.join(out_dir, 'probe', stem + '.ci')
            if not os.path.exists(ci_path):
                failures.append('%s (%s): no self-hosted .ci at %s -- the binary '
                                'produced none; probe: %s'
                                % (stem, label, ci_path,
                                   verdict.get(stem, '<no verdict line>')))
                continue
            with open(ci_path, encoding='utf8', errors='replace') as fh:
                text = fh.read()
            rows = kinds_rows(text)
            v = verdict.get(stem, '')
            vword = next((w for w in ('identical', 'DIFFERENT', 'refused') if w in v), '?')
            print('%-18s %-42s rows %r expected %r verdict %s  %s'
                  % (stem, label, rows, expected, vword,
                     'OK' if expected in rows else 'FAIL'))
            failures.extend(check_shape_row(text, expected, label))
    for f in failures:
        print('FAIL:', f)
    if not failures:
        print('PASS: %s identical; kinds rows include ipnb and n; five shapes '
              'record n/b/b/ipnb/n' % EXPECTED_VERDICT_NAME)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
