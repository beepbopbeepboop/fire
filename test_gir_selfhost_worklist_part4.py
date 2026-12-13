#!/usr/bin/env python3
"""GIR self-host worklist part 4 (integration): containers holding None/bool must be
repr'd by the self-hosted binary through mojo_repr_list_kinds, as the reference does.

Subject programs (tools/pydiff_corpus/strings):
  * 17_str_repr_bool_none.py -- str([True, None, False]) and friends
  * 19_repr_containers.py    -- nested and mixed containers, dict-nested [None]
  * 20_tuple_repr.py         -- repr((None,)), repr((True, 2.5)), returned tuples

Each program must be `identical` under tools/selfhost_probe.py probe (self-hosted .ci
== reference .ci, exit 0). For each, the probe's `.ci` pair must also contain a
`mojo_repr_list_kinds (` call wherever the reference `.ci` does, so a regression that
still prints the right text through the generic `_mojo_repr_list` path is caught.

This test needs the self-hosted binary built by `tools/selfhost_probe.py build`. It
FAILS when `SELFHOST_OUT` (the directory holding `mojo_selfhost`) is unset, so a run
without a binary cannot pass by accident.
"""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import SWEEP_TIMEOUT_S  # noqa: E402
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')
PROGRAMS = [
    os.path.join(HERE, 'tools', 'pydiff_corpus', 'strings', '17_str_repr_bool_none.py'),
    os.path.join(HERE, 'tools', 'pydiff_corpus', 'strings', '19_repr_containers.py'),
    os.path.join(HERE, 'tools', 'pydiff_corpus', 'strings', '20_tuple_repr.py'),
]
KINDS_CALL = 'mojo_repr_list_kinds ('


class SelfhostWorklistPart4(unittest.TestCase):
    def test_none_and_bool_containers_match_reference_under_selfhost(self):
        out_dir = os.environ.get('SELFHOST_OUT')
        self.assertTrue(
            out_dir,
            'SELFHOST_OUT is unset: point it at the directory holding the built '
            'mojo_selfhost (tools/selfhost_probe.py build <dir>)')
        self.assertTrue(
            os.path.isfile(os.path.join(out_dir, 'mojo_selfhost')),
            f'no mojo_selfhost in SELFHOST_OUT={out_dir!r}')
        r = subprocess.run([sys.executable, PROBE, 'probe', out_dir] + PROGRAMS,
                           capture_output=True, text=True, timeout=SWEEP_TIMEOUT_S)
        report = r.stdout + r.stderr
        work = os.path.join(out_dir, 'probe')
        for prog in PROGRAMS:
            name = os.path.splitext(os.path.basename(prog))[0]
            lines = [ln for ln in report.splitlines() if ln.startswith(name + ' ')]
            self.assertTrue(lines, f'probe printed no verdict for {name}:\n{report}')
            self.assertIn(' identical ', lines[0] + ' ',
                          f'{name} is not identical to the reference:\n{report}')
            ref_ci = os.path.join(work, name + '.ref')
            self_ci = os.path.join(work, name + '.ci')
            with open(ref_ci, encoding='utf8', errors='replace') as f:
                ref_text = f.read()
            with open(self_ci, encoding='utf8', errors='replace') as f:
                self_text = f.read()
            if KINDS_CALL in ref_text:
                self.assertIn(KINDS_CALL, self_text,
                              f'{name}: reference routes a None/bool container through '
                              f'mojo_repr_list_kinds but the self-hosted .ci does not')
        self.assertEqual(r.returncode, 0, report)


if __name__ == '__main__':
    unittest.main()
