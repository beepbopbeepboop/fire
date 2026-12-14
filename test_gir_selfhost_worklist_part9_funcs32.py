#!/usr/bin/env python3
"""GIR self-host worklist part 9 part 2: `digits(n, acc)` keeps its list type.

Under the built self-hosted binary, `funcs/32_recursion_accumulator.py` must
report `identical` against the reference path, and `chain` must show all four
steps equal for each of the four parameter pairs in `CHAIN_SPEC`. The binary
is the integrator's build, so this test takes its location from `SELFHOST_OUT`
(the directory holding `mojo_selfhost`, as `tools/selfhost_probe.py build <dir>`
writes it) and fails loudly when that variable is unset or holds no binary.

The reference half is always runnable and is pinned here too: the reference
`PARAM-CHAIN` rows for the four parameter pairs the `chain` acceptance names
(parsed with the probe's own parser, so the pin cannot drift from the
measurement), and byte-identical `.ci` across two consecutive reference
`--dump-full` runs (the acceptance's "reference output unchanged" half).
Those two runs were previously re-measured by hand every round.

Run: SELFHOST_OUT=<dir> python3 -m unittest
test_gir_selfhost_worklist_part9_funcs32
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'tools'))

from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
import selfhost_probe as _probe  # noqa: E402

PROGRAM = os.path.join('tools', 'pydiff_corpus', 'funcs',
                       '32_recursion_accumulator.py')
ENV_VAR = 'SELFHOST_OUT'
CHAIN_SPEC = 'digits:acc,flatten:acc,flatten:items,sum_to:acc'
CHAIN_PAIRS = CHAIN_SPEC.split(',')
PROBE_PY = os.path.join(HERE, 'tools', 'selfhost_probe.py')
# Reference `PARAM-CHAIN` rows (raw repr text, as `_probe.parse_param_chain`
# returns them), measured on the reference path at 443d52136. The binary side
# must reproduce exactly these rows for the chain verdict to be identical.
EXPECTED_REFERENCE_CHAIN = {
    'digits.acc': {'container_obs': "['MojoList *']",
                   'noncontainer_obs': "['n']",
                   'container_types': "'MojoList *'",
                   'inferred': "'MojoList *'"},
    'flatten.acc': {'container_obs': "['MojoList *']",
                    'noncontainer_obs': '[]',
                    'container_types': "'MojoList *'",
                    'inferred': "'MojoList *'"},
    'flatten.items': {'container_obs': "['MojoList *']",
                      'noncontainer_obs': '[]',
                      'container_types': 'None',
                      'inferred': "'int64_t'"},
    'sum_to.acc': {'container_obs': '[]',
                   'noncontainer_obs': "['n']",
                   'container_types': 'None',
                   'inferred': 'None'},
}


def _reference_dump(work, src):
    """One reference `--dump-full` of `src` in `work`; returns (proc, .ci bytes)."""
    env = dict(os.environ, GMH_PARAM_CHAIN=CHAIN_SPEC)
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, 'fire.py'), '--dump-full', src],
        cwd=work, env=env, capture_output=True, text=True,
        timeout=COMPILE_TIMEOUT_S)
    ci_path = os.path.join(
        work, os.path.splitext(os.path.basename(src))[0] + '.ci')
    ci = None
    if os.path.isfile(ci_path):
        with open(ci_path, 'rb') as fh:
            ci = fh.read()
    return proc, ci


def _required_selfhost_out(case):
    """`case` fails naming the problem unless SELFHOST_OUT holds a binary.

    Same contract as the part2 ladder test: unset variable, or a directory
    with no `mojo_selfhost`, is a loud failure here rather than a
    `FileNotFoundError` traceback out of the probe tool (which only `chain`,
    not `probe`, guards against itself).
    """
    out_dir = os.environ.get(ENV_VAR)
    case.assertTrue(
        out_dir,
        f'{ENV_VAR} is unset: point it at the directory holding the built '
        'mojo_selfhost binary (tools/selfhost_probe.py build <dir>)')
    exe = os.path.join(out_dir, 'mojo_selfhost')
    case.assertTrue(
        os.path.isfile(exe),
        f'no mojo_selfhost in {ENV_VAR}={out_dir!r} (looked for {exe!r}): '
        'build it first (tools/selfhost_probe.py build <dir>)')
    return out_dir


class Funcs32Selfhost(unittest.TestCase):
    def test_reference_param_chain_rows_and_dump_determinism(self):
        """The reference side of the chain, and a deterministic reference dump.

        Pins the exact `PARAM-CHAIN` row `chain digits:acc` (and the other
        three pairs part 1's acceptance names) must match on the binary side,
        and that two reference dumps are byte-identical. No binary needed.
        """
        work = tempfile.mkdtemp(prefix='gir9p2p2_ref_',
                                dir=os.environ.get('TMPDIR') or None)
        try:
            src = os.path.join(work, os.path.basename(PROGRAM))
            shutil.copyfile(os.path.join(HERE, PROGRAM), src)
            dumps = []
            for trial in (1, 2):
                proc, ci = _reference_dump(work, src)
                report = proc.stdout + proc.stderr
                self.assertEqual(
                    proc.returncode, 0,
                    f'reference dump trial {trial}: exit '
                    f'{proc.returncode}:\n{report}')
                self.assertIsNotNone(
                    ci, f'reference dump trial {trial} wrote no .ci:\n{report}')
                dumps.append((proc, ci))
            self.assertEqual(
                dumps[0][1], dumps[1][1],
                'two consecutive reference --dump-full runs differ')
            rows = _probe.parse_param_chain(dumps[0][0].stdout
                                            + dumps[0][0].stderr)
            for key, expected in EXPECTED_REFERENCE_CHAIN.items():
                self.assertEqual(
                    rows.get(key), expected,
                    f'reference PARAM-CHAIN row for {key} changed')
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def test_funcs32_probe_is_identical_on_the_selfhost_binary(self):
        out_dir = _required_selfhost_out(self)
        proc = subprocess.run(
            [sys.executable, PROBE_PY, 'probe', out_dir, PROGRAM],
            cwd=HERE, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        report = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, report)
        self.assertIn(' identical ', report, report)
        self.assertNotIn('DIFFERENT', report, report)

    def test_funcs32_chain_is_identical_on_the_selfhost_binary(self):
        """Acceptance: `chain` shows all four steps equal for every pair.

        The canned parser/verdict tests live in
        `test_gir_selfhost_worklist_part9_chain.py`; this is the same verdict
        run end-to-end through the real binary, against the reference rows
        pinned by `test_reference_param_chain_rows_and_dump_determinism`.
        """
        out_dir = _required_selfhost_out(self)
        proc = subprocess.run(
            [sys.executable, PROBE_PY, 'chain', out_dir] + CHAIN_PAIRS
            + ['--file', PROGRAM],
            cwd=HERE, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        report = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, report)
        self.assertEqual(report.count('all four steps identical'),
                         len(CHAIN_PAIRS), report)
        self.assertNotIn('<-- differs', report, report)
        self.assertNotIn('pair(s) differ', report, report)


if __name__ == '__main__':
    unittest.main()
