#!/usr/bin/env python3
"""GIR self-host worklist part 9: an unannotated parameter that receives a list at
its call sites must keep the list type in the self-hosted binary, not fall back to
the `int64_t` default.

Subject programs (tools/pydiff_corpus):
  * funcs/32_recursion_accumulator.py -- `digits(n, acc)` appends to a list that every
    call site passes as `[]` or as a shared local list.
  * params/21_early_returns.py -- `first_negative(items)`, an untyped list parameter.

Mechanism (reference path, measured 2026-12-10): `_param_container_obs['digits']['acc']`
= {'MojoList *'} from the literal `[]` call sites, `_param_noncontainer_obs['digits']` =
{'n'} only, so `_gmh_resolve_param_containers` resolves it and
`_gmh_reconcile_param_container_kinds` writes `MojoList *` into
`_inferred_param_types`. The self-hosted binary reaches that answer since the
step-5 call-site container fix `42900519d` and the membership chain reads landed
in `46ed96f91`; both subject programs probe `identical` on a from-tree binary
(a20n444 census: funcs/32 and params/21, chain identical at every step).

This test needs the self-hosted binary built by `tools/selfhost_probe.py build`. It
fails when `SELFHOST_OUT` (the directory holding `mojo_selfhost`) is unset, so a run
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
    os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs', '32_recursion_accumulator.py'),
    os.path.join(HERE, 'tools', 'pydiff_corpus', 'params', '21_early_returns.py'),
]


class SelfhostWorklistPart9(unittest.TestCase):
    def test_untyped_list_parameters_match_reference_under_selfhost(self):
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
        for prog in PROGRAMS:
            name = os.path.splitext(os.path.basename(prog))[0]
            lines = [ln for ln in report.splitlines() if ln.startswith(name + ' ')]
            self.assertTrue(lines, f'probe printed no verdict for {name}:\n{report}')
            self.assertIn(' identical ', lines[0] + ' ',
                          f'{name} is not identical to the reference:\n{report}')
        self.assertEqual(r.returncode, 0, report)


if __name__ == '__main__':
    unittest.main()
