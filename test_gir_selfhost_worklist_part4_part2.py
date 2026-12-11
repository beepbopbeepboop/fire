#!/usr/bin/env python3
"""GIR self-host worklist part 4, part 2: tuple-literal runtime-kinded tag (strings/20).

Done-when test for the tuple-literal runtime-kinded tag bug (strings/20; fix in 2924d6b45,
doc removed in 4fcea796a). It needs a self-hosted
binary (a ~15 minute, ~10 GB build), so it is deliberately NOT registered in
tools/suite.py and is run by the integrator with the build's directory:

    python3 tools/selfhost_probe.py build <SELFHOST_OUT>
    SELFHOST_OUT=<SELFHOST_OUT> python3 test_gir_selfhost_worklist_part4_part2.py

With SELFHOST_OUT unset this test FAILS, on purpose: an unset variable means the
self-hosted binary was never checked, and that must not read as a pass.

The reference-path half of the same contract (the tuple temp carries the
runtime-kinded mark) is pinned in test_gimple_list_repr_precedence.py, which runs
without a build.
"""
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
PROGRAM = 'tools/pydiff_corpus/strings/20_tuple_repr.py'


class SelfhostTupleRepr20(unittest.TestCase):
    def test_tuple_repr_probe_matches_reference(self):
        out = os.environ.get('SELFHOST_OUT')
        self.assertTrue(
            out,
            'SELFHOST_OUT is unset: build the self-hosted binary with '
            '`python3 tools/selfhost_probe.py build <dir>` and set SELFHOST_OUT=<dir>')
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, 'tools', 'selfhost_probe.py'),
             'probe', out, PROGRAM],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('identical', r.stdout, r.stdout + r.stderr)

    def test_tuple_repr_routes_none_and_bool_tuples_through_kinds(self):
        out = os.environ.get('SELFHOST_OUT')
        self.assertTrue(out, 'SELFHOST_OUT is unset (see the module docstring)')
        ci = os.path.join(out, 'probe', '20_tuple_repr.ci')
        self.assertTrue(os.path.exists(ci), f'probe did not write {ci}')
        text = open(ci, encoding='utf8', errors='replace').read()
        # `repr((None,))` and `repr((True, 2.5))` both answer through the kinds helper.
        calls = re.findall(r'mojo_repr_list_kinds \(', text)
        self.assertGreaterEqual(
            len(calls), 2,
            'self-hosted .ci for strings/20 does not route the (None,) and '
            '(True, 2.5) tuples through mojo_repr_list_kinds')


if __name__ == '__main__':
    unittest.main()
