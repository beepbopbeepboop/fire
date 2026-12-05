#!/usr/bin/env python3
"""Quick repro/test: match_filter_forward runs as a compiled generator.

Regression for the c-analyzer `c_analyzer/match.py::filter_forward` consumer
path: it used to be emitted as a WEAK runtime stub ("unavailable in compiled
mode"), so `cmd_check`/`cmd_analyze`'s `filter_forward(analyzed,
markpublic=True)` yielded nothing. With the Part-1 cross-module generator
routing plus Part-3's `set()` support, filter_forward runs through its
compiled `_mojogen_*` unit on BOTH branches (the `markpublic=True` branch is
the one that builds a `set()`).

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
        (ca / '_check_ff.py').write_text(
            "from c_analyzer.match import filter_forward\n"
            "\n"
            "def main():\n"
            "    for _ in filter_forward([], markpublic=True):\n"
            "        pass\n"
            "    for _ in filter_forward([]):\n"
            "        pass\n"
            "    print('done')\n"
            "main()\n"
        )
        env = os.environ.copy()
        r = subprocess.run(
            [sys.executable, str(ROOT / 'fire.py'), 'build', '-o', '_check_ff', '_check_ff.py'],
            cwd=ca, env=env, capture_output=True, text=True,
        )
        if r.returncode != 0:
            sys.stdout.write(r.stdout)
            sys.stderr.write(r.stderr)
            print('FAIL: build/link failed')
            return 1
        r = subprocess.run([str(ca / '_check_ff')], cwd=ca, capture_output=True, text=True)
        if r.returncode != 0:
            sys.stdout.write(r.stdout)
            sys.stderr.write(r.stderr)
            print('FAIL: run failed')
            return 1
        out = r.stdout.strip().splitlines()
        if out != ['done']:
            print(f'FAIL: unexpected output: {out!r}')
            return 1
    print('PASS  test_filter_forward_consumer_runtime')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
