#!/usr/bin/env python3
"""GIR self-host worklist part 9 part 2 part 1: the divmod / unknown-declaration ladder.

The walker-scalar guard (`_fwg_is_scalar` in emit_exprs.py, pinned by
test_fw_walker_scalar_entries.py) is already on master. What this test adds is the
ladder the split part doc names, run through a compiler with `--dump-full`:

  * `n = 12` / `print(n % 10)`
  * `n = 12` / `print(n // 10)`
  * `acc = []` / `acc.append(n % 10)` / `print(acc)` (with `n = 12`)
  * `x = 1` / `print(x)`
  * `print(1)`

Each must exit 0 twice in a row (deterministic), and `print(zzz)` must exit 1
with `use of unknown declaration 'zzz'`.

Two halves share one runner (the same `--dump-full` invocation the probe uses):
  1. Reference (always runnable): `python3 fire.py --dump-full` -- this pins the
     ladder on the reference path the binary is compared against.
  2. Self-hosted binary: with `SELFHOST_OUT=<dir>` holding `mojo_selfhost`, the
     same ladder through that binary. With `SELFHOST_OUT` unset this half FAILS
     naming the variable, same pattern as
     test_gir_selfhost_worklist_part9_funcs32.py, so an unset variable cannot
     read as a pass.

Run: SELFHOST_OUT=<absolute dir> python3 -m unittest
     test_gir_selfhost_worklist_part9_part2_ladder
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402

ENV_VAR = 'SELFHOST_OUT'
PROGRAMS = {
    'mod': 'n = 12\nprint(n % 10)\n',
    'floordiv': 'n = 12\nprint(n // 10)\n',
    'append_mod': 'n = 12\nacc = []\nacc.append(n % 10)\nprint(acc)\n',
    'x': 'x = 1\nprint(x)\n',
    'one': 'print(1)\n',
}
UNDEFINED = ('zzz', 'print(zzz)\n')


def _run_ladder(case, prefix, label):
    """Run every ladder program twice, then the undefined name, via `prefix`."""
    work = tempfile.mkdtemp(prefix='gir9p2_ladder_',
                             dir=os.environ.get('TMPDIR') or None)
    try:
        for name, text in PROGRAMS.items():
            src = os.path.join(work, name + '.mojo')
            with open(src, 'w', encoding='utf-8') as fh:
                fh.write(text)
            for trial in (1, 2):
                proc = subprocess.run(
                    prefix + ['--dump-full', src], cwd=work,
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                case.assertEqual(
                    proc.returncode, 0,
                    f'{label} {name} trial {trial}: exit {proc.returncode}:\n'
                    f'{proc.stdout}{proc.stderr}')
        name, text = UNDEFINED
        src = os.path.join(work, name + '.mojo')
        with open(src, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(
            prefix + ['--dump-full', src], cwd=work,
            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        report = proc.stdout + proc.stderr
        case.assertEqual(proc.returncode, 1,
                         f'{label} {name}: exit {proc.returncode}:\n{report}')
        case.assertIn("use of unknown declaration 'zzz'", report, report)
    finally:
        shutil.rmtree(work, ignore_errors=True)


class Part9Part2Ladder(unittest.TestCase):
    def test_reference_ladder(self):
        _run_ladder(self, [sys.executable, os.path.join(HERE, 'fire.py')],
                    'reference')

    def test_selfhost_ladder(self):
        out_dir = os.environ.get(ENV_VAR)
        self.assertTrue(
            out_dir,
            f'{ENV_VAR} is unset: point it at the directory holding the built '
            'mojo_selfhost binary (tools/selfhost_probe.py build <dir>)')
        exe = os.path.join(out_dir, 'mojo_selfhost')
        self.assertTrue(os.path.isfile(exe),
                        f'no mojo_selfhost in {ENV_VAR}={out_dir!r}')
        _run_ladder(self, [exe], 'self-hosted')


if __name__ == '__main__':
    unittest.main()
