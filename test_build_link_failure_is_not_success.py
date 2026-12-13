#!/usr/bin/env python3
"""Regression: `fire.py build` must not report success after its own link failed.

The link-mode pipeline's final link failed (here: the output directory does not
exist, so ld cannot create the file). compile_program used to return None, and
fire.py's `build` branch read None as "fall back to build_executable". That
second pipeline linked the same path, printed `Built:` and exited 0, so the
primary failure survived only as a `link failed:` line in scrollback.

Pinned: the failing build exits non-zero, prints no `Built:` line, and names the
failed link on stderr.

Run:  python3 test_build_link_failure_is_not_success.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import SWEEP_TIMEOUT_S, run_captured  # noqa: E402
FIRE = os.path.join(HERE, 'fire.py')

HELLO = 'def main():\n    print(1)\n\n\nmain()\n'


def _hello_src(tmp):
    src = os.path.join(tmp, 'hello.mojo')
    with open(src, 'w') as f:
        f.write(HELLO)
    return src


def test_failed_link_is_a_failed_build():
    tmp = tempfile.mkdtemp(prefix='link_fail_')
    try:
        src = _hello_src(tmp)
        out = os.path.join(tmp, 'no_such_dir', 'hello')
        r = subprocess.run([sys.executable, FIRE, 'build', '-o', out, src],
                           capture_output=True, text=True, timeout=SWEEP_TIMEOUT_S)
        combined = r.stdout + r.stderr
        assert r.returncode != 0, (
            f"a failed link exited 0:\n{combined}")
        assert 'Built:' not in combined, (
            f"a failed link still reported a build:\n{combined}")
        assert 'link failed' in r.stderr, (
            f"the failed link is not named on stderr:\n{combined}")
        assert not os.path.exists(out), "a binary appeared at a failed link's path"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_successful_build_still_builds_and_runs():
    # The fallback removal must not touch the success path.
    tmp = tempfile.mkdtemp(prefix='link_ok_')
    try:
        src = _hello_src(tmp)
        out = os.path.join(tmp, 'hello')
        b = subprocess.run([sys.executable, FIRE, 'build', '-o', out, src],
                           capture_output=True, text=True, timeout=SWEEP_TIMEOUT_S)
        assert b.returncode == 0, f"build failed:\n{b.stdout}\n{b.stderr}"
        assert 'Built:' in b.stdout, f"no Built: line:\n{b.stdout}\n{b.stderr}"
        r = run_captured([out],  text=True)
        assert r.returncode == 0 and r.stdout.split() == ['1'], (
            f"built binary misbehaved: rc={r.returncode} out={r.stdout!r}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    test_failed_link_is_a_failed_build()
    test_successful_build_still_builds_and_runs()
    print('PASS')
