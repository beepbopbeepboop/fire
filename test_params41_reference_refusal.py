#!/usr/bin/env python3
"""The reference refuses params/41 as a single-.ci compile, and says why.

`tools/pydiff_corpus/params/41_mutable_default_beside_module_global.py` defines a generator with a
mutable keyword-only default. Its companion `.cpp` cannot be returned by `compile_to_gimple`, so the
reference `fire.py --dump-full` must exit 1 with "cannot compile this program to a single .ci", and
must not leave a `.ci` behind. This pins that reference behaviour on every change. The self-hosted
half -- both engines refusing alike is agreement, not a divergence -- is pinned by the `refused`
verdict cases in `test_selfhost_probe_verdict.py`.
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.abspath(__file__))
PROGRAM = os.path.join(REPO, 'tools', 'pydiff_corpus', 'params',
                       '41_mutable_default_beside_module_global.py')
REFUSAL = 'cannot compile this program to a single .ci'
COMPANION = 'companion .cpp that compile_to_gimple cannot return'
TIMEOUT_S = 600


def main() -> int:
    assert os.path.isfile(PROGRAM), f'missing corpus program: {PROGRAM}'
    # `--dump-full` writes <basename>.ci into the cwd, so an empty temp cwd shows any partial artifact.
    with tempfile.TemporaryDirectory() as work:
        r = subprocess.run([sys.executable, os.path.join(REPO, 'fire.py'), '--dump-full', PROGRAM],
                           cwd=work, capture_output=True, text=True, timeout=TIMEOUT_S)
        out = (r.stdout or '') + (r.stderr or '')
        cis = sorted(f for f in os.listdir(work) if f.endswith('.ci'))
    assert r.returncode == 1, f'reference --dump-full exit {r.returncode}, expected 1:\n{out[-2000:]}'
    assert REFUSAL in out, f'reference did not print the refusal:\n{out[-2000:]}'
    assert COMPANION in out, f'reference refusal is not the companion check:\n{out[-2000:]}'
    assert not cis, f'reference wrote a .ci for a refused program: {cis}'
    print('ok: reference refuses params/41 with the companion-check refusal and writes no .ci')
    return 0


if __name__ == '__main__':
    sys.exit(main())
