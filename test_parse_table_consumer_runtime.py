#!/usr/bin/env python3
"""Quick repro/test: parse_table runs as a compiled generator via _mojogen_*.

Regression for the c-analyzer `c_common/tables.py::parse_table` consumer
path: it used to be emitted as a WEAK runtime stub ("unavailable in compiled
mode"), returning 0 and breaking the caller's `for row, fname in ...` loop.
With the Part-1 cross-module generator routing (a supported generator in a
sibling module now reaches `_mojogen_*` at its call sites) parse_table runs
and yields the same rows as CPython.

The bug doc that tracked it was deleted with the fix.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CA_SRC = Path('/Users/mrs/net/Python-3.14.6/Tools/c-analyzer')


def main() -> int:
    if not CA_SRC.is_dir():
        print(f'SKIP: missing source tree {CA_SRC}')
        return 0
    with tempfile.TemporaryDirectory(dir=ROOT / '.tmp' if (ROOT / '.tmp').exists() else None) as td:
        ca = Path(td) / 'ca'
        shutil.copytree(CA_SRC, ca)
        (ca / '_check_pt.py').write_text(
            "from c_common.tables import parse_table\n"
            "\n"
            "def main():\n"
            "    for row, fname in parse_table(['a\\tb', '1\\t2'], '\\t'):\n"
            "        print(row)\n"
            "main()\n"
        )
        env = os.environ.copy()
        r = subprocess.run(
            [sys.executable, str(ROOT / 'fire.py'), 'build', '-o', '_check_pt', '_check_pt.py'],
            cwd=ca, env=env, capture_output=True, text=True,
        )
        if r.returncode != 0:
            sys.stdout.write(r.stdout)
            sys.stderr.write(r.stderr)
            print('FAIL: build/link failed')
            return 1
        r = subprocess.run([str(ca / '_check_pt')], cwd=ca, capture_output=True, text=True)
        if r.returncode != 0:
            sys.stdout.write(r.stdout)
            sys.stderr.write(r.stderr)
            print('FAIL: run failed')
            return 1
        out = r.stdout.strip().splitlines()
        if out != ["('a', 'b')", "('1', '2')"]:
            print(f'FAIL: unexpected output: {out!r}')
            return 1
    print('PASS  test_parse_table_consumer_runtime')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
