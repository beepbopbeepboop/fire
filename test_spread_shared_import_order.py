#!/usr/bin/env python3
"""Every middle-tier entry point imports cleanly when it is entered first.

`mojo/middle/spread_shared.py` exists so that `cross_module` and `infra_infer`
can import the static `*` spread expansion at their top level without closing
the cycle `calls_shared -> funcs_shared -> cross_module`. A regression puts the
import back on `calls_shared` and fails only for whichever module is entered
first, so each entry point is checked in its own fresh interpreter.

Run:  python3 test_spread_shared_import_order.py   (exit 0 = pass)
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

ENTRIES = [
    'mojo.middle.funcs_shared',
    'mojo.middle.calls_shared',
    'mojo.middle.cross_module',
    'mojo.middle.infra_infer',
    'mojo.middle.spread_shared',
    'mojo.backend_gimple.emit_stmts',
    'mojo.backend_gimple.emit_methods',
]


def main() -> int:
    failures = []
    for mod in ENTRIES:
        r = subprocess.run([sys.executable, '-c', f'import {mod}'],
                           cwd=HERE, capture_output=True, text=True)
        if r.returncode != 0:
            tail = (r.stderr or '').strip().splitlines()[-1:] or ['<no stderr>']
            failures.append(f'{mod}: {tail[0]}')
        else:
            print(f'PASS: import {mod} first')
    for f in failures:
        print('FAIL:', f)
    print(f'{len(ENTRIES) - len(failures)}/{len(ENTRIES)} entry points import cleanly')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
