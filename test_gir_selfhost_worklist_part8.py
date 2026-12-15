#!/usr/bin/env python3
"""GIR self-host worklist part 8: `*extra` must not be padded with a zero.

Done-when test for the `*extra` slot padded with 0 bug (GIR self-host worklist
part 8; closed 2026-12-14, a20n421 lane, on a from-tree gb30 build whose probe
verdict for params/30 was `identical`). It needs a self-hosted
binary, which is a ~15 minute, ~10 GB build, so it is deliberately NOT registered
in tools/suite.py and is run by the integrator with the build's directory:

    python3 tools/selfhost_probe.py build <SELFHOST_OUT>
    SELFHOST_OUT=<SELFHOST_OUT> python3 test_gir_selfhost_worklist_part8.py

With SELFHOST_OUT unset this test FAILS, on purpose: an unset variable means the
self-hosted binary was never checked, and that must not read as a pass.
"""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
PROGRAM = 'tools/pydiff_corpus/params/30_kwargs_dict_collect.py'


class SelfhostParams30(unittest.TestCase):
    def test_params30_probe_matches_reference(self):
        out = os.environ.get('SELFHOST_OUT')
        self.assertTrue(
            out,
            'SELFHOST_OUT is unset: build the self-hosted binary with '
            '`python3 tools/selfhost_probe.py build <dir>` and set SELFHOST_OUT=<dir>')
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, 'tools', 'selfhost_probe.py'),
             'probe', out, PROGRAM],
            cwd=ROOT, capture_output=True, text=True)
        # The probe's verdict word for a match is `identical` (the self-hosted
        # `--dump-full` .ci equals the reference's), and it exits 0 only then.
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('identical', r.stdout, r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
