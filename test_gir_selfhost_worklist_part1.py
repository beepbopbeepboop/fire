#!/usr/bin/env python3
"""GIR self-host worklist part 1: containers/34 must not segfault the self-hosted
compiler in `mojo_set_sorted`.

Subject program: tools/pydiff_corpus/containers/34_list_copy_independent.py
(list copy / slice / copy() independence, dict copy).

It must be `identical` under tools/selfhost_probe.py probe (self-hosted .ci ==
reference .ci, both exit 0), and neither side's .ci may contain a
`mojo_set_sorted(` call: the typed-except lowering used to route its
exception-descendant names through `sorted(<set>)`, and the self-hosted binary
segfaulted on it.

This test needs the self-hosted binary built by `tools/selfhost_probe.py build`. It
FAILS when `SELFHOST_OUT` (the directory holding `mojo_selfhost`) is unset, so a run
without a binary cannot pass by accident. Run it under
`python3 tools/memcap.py --limit-gb 8 -- ...`.
"""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'containers',
                       '34_list_copy_independent.py')


class SelfhostWorklistPart1(unittest.TestCase):
    def test_containers34_matches_reference_under_selfhost(self):
        out_dir = os.environ.get('SELFHOST_OUT')
        self.assertTrue(
            out_dir,
            'SELFHOST_OUT is unset: point it at the directory holding the built '
            'mojo_selfhost (tools/selfhost_probe.py build <dir>)')
        self.assertTrue(
            os.path.isfile(os.path.join(out_dir, 'mojo_selfhost')),
            f'no mojo_selfhost in SELFHOST_OUT={out_dir!r}')
        r = subprocess.run([sys.executable, PROBE, 'probe', out_dir, PROGRAM],
                           capture_output=True, text=True, timeout=900)
        report = r.stdout + r.stderr
        name = os.path.splitext(os.path.basename(PROGRAM))[0]
        lines = [ln for ln in report.splitlines() if ln.startswith(name + ' ')]
        self.assertTrue(lines, f'probe printed no verdict for {name}:\n{report}')
        self.assertIn(' identical ', lines[0] + ' ',
                      f'{name} is not identical to the reference:\n{report}')
        self.assertEqual(r.returncode, 0, report)
        work = os.path.join(out_dir, 'probe')
        for suffix in ('.ref', '.ci'):
            ci_path = os.path.join(work, name + suffix)
            with open(ci_path, encoding='utf8', errors='replace') as f:
                ci_text = f.read()
            self.assertNotIn(
                'mojo_set_sorted(', ci_text,
                f'{name}{suffix}: emits mojo_set_sorted( -- the typed-except '
                f'lowering must sort descendant NAMES held in a list, not a set')


if __name__ == '__main__':
    unittest.main()
