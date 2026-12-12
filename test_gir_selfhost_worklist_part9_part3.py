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

Reference-path pin: on `funcs/32_recursion_accumulator.py` with
`GMH_PARAM_CHAIN=digits:acc`, the `container_obs` set is `['MojoList *']`, the
`noncontainer_obs` set does not contain `acc`, and `container_types` and `inferred`
are both `'MojoList *'`. Measured by the parent doc on this tree; the trace is the
thing that makes it observable, so this test FAILS until the trace lands.

Runs `fire.py --dump-full` on the reference path only: no self-hosted binary, no
build. About 2 s wall (measured 1.8 s / 0.13 GB for the same program).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs',
                       '32_recursion_accumulator.py')
ENV_VAR = 'GMH_PARAM_CHAIN'
PREFIX = 'PARAM-CHAIN digits.acc '


class ParamChainTrace(unittest.TestCase):
    def test_digits_acc_chain_line_is_printed_on_the_reference_path(self):
        self.assertTrue(os.path.isfile(PROGRAM), 'corpus program missing: ' + PROGRAM)
        work = tempfile.mkdtemp(prefix='gir9p3_chain_',
                                dir=os.environ.get('TMPDIR') or None)
        try:
            src = os.path.join(work, os.path.basename(PROGRAM))
            shutil.copyfile(PROGRAM, src)
            env = dict(os.environ)
            env[ENV_VAR] = 'digits:acc'
            proc = subprocess.run(
                [sys.executable, os.path.join(HERE, 'fire.py'), '--dump-full', src],
                cwd=work, env=env, capture_output=True, text=True, timeout=600)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            lines = [ln for ln in proc.stderr.splitlines() if ln.startswith(PREFIX)]
            self.assertEqual(len(lines), 1,
                             f'expected one {PREFIX.strip()!r} line, got:\n{proc.stderr}')
            line = lines[0]
            self.assertIn("container_obs=['MojoList *']", line)
            self.assertIn("noncontainer_obs=['n']", line)
            self.assertIn("container_types='MojoList *'", line)
            self.assertIn("inferred='MojoList *'", line)
        finally:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
