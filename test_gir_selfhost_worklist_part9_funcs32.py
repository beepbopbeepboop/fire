#!/usr/bin/env python3
"""GIR self-host worklist part 9 part 2: `digits(n, acc)` keeps its list type.

Under the built self-hosted binary, `funcs/32_recursion_accumulator.py` must
report `identical` against the reference path. The binary is the integrator's
build, so this test takes its location from `SELFHOST_OUT` (the directory
holding `mojo_selfhost`, as `tools/selfhost_probe.py build <dir>` writes it)
and fails loudly when that variable is unset.

Run: SELFHOST_OUT=<dir> python3 -m unittest
test_gir_selfhost_worklist_part9_funcs32
"""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
PROGRAM = os.path.join('tools', 'pydiff_corpus', 'funcs',
                       '32_recursion_accumulator.py')
ENV_VAR = 'SELFHOST_OUT'


class Funcs32Selfhost(unittest.TestCase):
    def test_funcs32_probe_is_identical_on_the_selfhost_binary(self):
        out_dir = os.environ.get(ENV_VAR)
        self.assertTrue(
            out_dir,
            f'{ENV_VAR} is unset: point it at the directory holding the built '
            'mojo_selfhost binary (tools/selfhost_probe.py build <dir>)')
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
             'probe', out_dir, PROGRAM],
            cwd=HERE, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        report = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, report)
        self.assertIn(' identical ', report, report)
        self.assertNotIn('DIFFERENT', report, report)


if __name__ == '__main__':
    unittest.main()
