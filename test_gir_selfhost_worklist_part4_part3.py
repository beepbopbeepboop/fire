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
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'strings', '19_repr_containers.py')
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')
EXPECTED_VERDICT_NAME = '19_repr_containers'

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
    for f in failures:
        print('FAIL:', f)
    if not failures:
        print('PASS: %s identical; kinds rows include ipnb and n' % EXPECTED_VERDICT_NAME)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
