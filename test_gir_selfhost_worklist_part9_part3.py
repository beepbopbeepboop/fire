#!/usr/bin/env python3
"""GIR self-host worklist part 9 part 3: a readable parameter-container chain.

The self-host defect for `digits.acc` / `first_negative.items` is not yet located:
the four steps that give the reference path its `MojoList *` answer are only
visible as internal tables. This part makes them printable. When the env var
`GMH_PARAM_CHAIN` names `fn:param` pairs (comma-separated), the compiler writes one
line per pair to stderr at the reconcile point, so the same run on the reference
and on the self-hosted binary can be diffed step by step.

Line format (one per pair, the contract this test pins):

    PARAM-CHAIN <fn>.<param> container_obs=<sorted reprs> noncontainer_obs=<sorted names> container_types=<repr|None> inferred=<repr|None>

Reference-path pins (each FAILS if the trace is missing or changes):

* `funcs/32_recursion_accumulator.py`, `digits:acc`: `container_obs` is
  `['MojoList *']`, `noncontainer_obs` is `['n']` (no `acc`), and `container_types`
  and `inferred` are both `'MojoList *'`. Measured by the parent doc on this tree.
* `params/21_early_returns.py`, `first_negative:items`: `container_obs` is
  `['MojoList *']`, `noncontainer_obs` is `[]`, and `container_types` and `inferred`
  are both `'MojoList *'`. Measured by part 3's round on this tree: all three
  call sites are list literals in `main()`, so there is no forwarding call and no
  non-container contributor.

Runs `fire.py --dump-full` on the reference path only: no self-hosted binary, no
build. About 2 s wall per program (measured 1.8 s / 0.13 GB for digits).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
CORPUS = os.path.join(HERE, 'tools', 'pydiff_corpus')
ENV_VAR = 'GMH_PARAM_CHAIN'


def run_chain(program_rel, pair):
    """Compile one corpus program on the reference path with the trace on.

    Returns (returncode, output, the PARAM-CHAIN line for `pair`, or None).
    `pair` is `fn:param`; the line prefix is `PARAM-CHAIN fn.param `.
    """
    program = os.path.join(CORPUS, program_rel)
    work = tempfile.mkdtemp(prefix='gir9p3_chain_',
                            dir=os.environ.get('TMPDIR') or None)
    try:
        src = os.path.join(work, os.path.basename(program))
        shutil.copyfile(program, src)
        env = dict(os.environ)
        env[ENV_VAR] = pair
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), '--dump-full', src],
            cwd=work, env=env, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        prefix = 'PARAM-CHAIN ' + pair.replace(':', '.') + ' '
        lines = [ln for ln in proc.stderr.splitlines() if ln.startswith(prefix)]
        return proc.returncode, proc.stdout + proc.stderr, lines
    finally:
        shutil.rmtree(work, ignore_errors=True)


class ParamChainTrace(unittest.TestCase):
    def setUp(self):
        for rel in ('funcs/32_recursion_accumulator.py',
                    'params/21_early_returns.py'):
            self.assertTrue(os.path.isfile(os.path.join(CORPUS, rel)),
                            'corpus program missing: ' + rel)

    def test_digits_acc_chain_line_is_printed_on_the_reference_path(self):
        rc, out, lines = run_chain('funcs/32_recursion_accumulator.py', 'digits:acc')
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(lines), 1,
                         f'expected one PARAM-CHAIN digits.acc line, got:\n{out}')
        line = lines[0]
        self.assertIn("container_obs=['MojoList *']", line)
        self.assertIn("noncontainer_obs=['n']", line)
        self.assertIn("container_types='MojoList *'", line)
        self.assertIn("inferred='MojoList *'", line)

    def test_first_negative_items_chain_line_is_printed_on_the_reference_path(self):
        rc, out, lines = run_chain('params/21_early_returns.py', 'first_negative:items')
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(lines), 1,
                         f'expected one PARAM-CHAIN first_negative.items line, got:\n{out}')
        line = lines[0]
        self.assertIn("container_obs=['MojoList *']", line)
        self.assertIn('noncontainer_obs=[]', line)
        self.assertIn("container_types='MojoList *'", line)
        self.assertIn("inferred='MojoList *'", line)


if __name__ == '__main__':
    unittest.main()
