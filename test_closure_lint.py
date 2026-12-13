#!/usr/bin/env python3
"""Whole-closure typed-IR check: dump fire.py's own closure, then lint it.

The closure build hands `fire.ci` to `gcc -fgimple`, which takes about ten minutes
to reject code that the typed-IR checker (mojo/ir, tools/gimple_lint.py) can reject
in seconds. This is that check on the real closure, not a corpus: a call with the
wrong number of arguments, a clash of two prototypes, an illegal pointer operator.

    python3 test_closure_lint.py

Exit status is 1 when any GCC-rejected code occurs in the closure, 0 when none does.
The dump is written to build/closure_lint/ (gitignored). The job is cached on the
compiler's own sources, so an unchanged tree replays its recorded result.
"""
from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from mojo.ir import verify  # noqa: E402
from exec_budget import SWEEP_TIMEOUT_S  # noqa: E402

OUT = os.path.join(ROOT, 'build', 'closure_lint')

# Codes whose presence means GCC (or the C compiler) rejects the closure. Every code
# here is either a GIMPLE rule `verify.is_gimple_illegal` already names, or a C-level
# rule GCC checks everywhere (a call's arity, a clashing prototype).
GATE_CODES = ('arg-count', 'cast-illegal', 'copy-int-ptr', 'sym-conflict', 'op-ptr-illegal')
for _code in GATE_CODES:
    assert _code == 'arg-count' or verify.is_gimple_illegal(_code), _code


def dump_closure() -> str:
    os.makedirs(OUT, exist_ok=True)
    fire_ci = os.path.join(OUT, 'fire.ci')
    if os.path.exists(fire_ci):
        os.remove(fire_ci)               # a stale closure must not be linted as the new one
    env = dict(os.environ, PYTHONPATH=ROOT)
    fire_py = os.path.join(ROOT, 'fire.py')
    r = subprocess.run([sys.executable, fire_py, fire_py, '--dump-full'],
                       cwd=OUT, env=env, timeout=SWEEP_TIMEOUT_S)
    if r.returncode != 0 or not os.path.exists(fire_ci):
        print(f'closure-lint: the --dump-full of fire.py failed (exit {r.returncode})')
        sys.exit(1)
    return fire_ci


def main() -> int:
    fire_ci = dump_closure()
    cmd = [sys.executable, os.path.join(ROOT, 'tools', 'gimple_lint.py')]
    for code in GATE_CODES:
        cmd += ['--fail-on', code]
    cmd.append(fire_ci)
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        print('closure-lint: the closure contains a rejected construct '
              f'({", ".join(GATE_CODES)}); see the findings above')
    else:
        print('closure-lint: no rejected construct in the closure')
    return r.returncode


if __name__ == '__main__':
    sys.exit(main())
