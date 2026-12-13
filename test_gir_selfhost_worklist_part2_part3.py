#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 3: the tuple-slot spread arm of `lower_call_args`
(mojo/backend_gimple/emit_calls.py, the `_tuple_slots` branch) must emit the right
element pairs for the three value shapes it serves:

  * a tuple LITERAL spread:      `add3(*(1, 2), 3)`
  * a tuple VARIABLE spread:     `t = (1, 2, 3); add3(*t)`
  * a spread of a CALL that returns a tuple: `add3(*pair(), 3)`

Each shape takes different type evidence in the same arm (`_tuple_slot_types` keyed by
value for the first two, the callee's `-> tuple[...]` annotation for the third), so a
regression is named by WHICH shape fails. The variable shape is written inside a function:
at module scope the reference lowers `*t` through `_expand_sole_spread_into_fixed_slots`
(length-guarded reads that default to 0), not through this arm, so a module-scope program
would not exercise the arm this part is about (measured 2026-12-10, see the doc's Status).

Two halves, both required:

  1. Reference (runs everywhere): `python3 fire.py run` on each shape prints the same
     stdout and exits with the same code as CPython on the same file.
  2. Self-hosted (needs the binary): `tools/selfhost_probe.py probe <SELFHOST_OUT>` on the
     three shapes must report every one `identical` and exit 0. The probe diffs the
     self-hosted `--dump-full` against the reference's, so this half is codegen equality,
     not a run of the program.

It FAILS, and does not skip, when `SELFHOST_OUT` is unset or holds no `mojo_selfhost`:
the binary is an integrator build (`tools/selfhost_probe.py build <dir>`, ~15 min, ~10 GB).
Run under tools/memslot.py --gb 8 with `SELFHOST_OUT=<dir>` set.
"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import SWEEP_TIMEOUT_S, run_captured  # noqa: E402
RUN_INTERP_CPU_S = 20  # `fire.py run` interpreter child: ~100x its measured ~0.2 s CPU (exec_budget precedent)
FIRE = os.path.join(HERE, 'fire.py')
PROBE = os.path.join(HERE, 'tools', 'selfhost_probe.py')

SHAPES = {
    'part2_part3_literal': (
        'def add3(a: Int, b: Int, c: Int) -> Int:\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(*(1, 2), 3))\n'
    ),
    'part2_part3_variable': (
        'def add3(a: Int, b: Int, c: Int) -> Int:\n'
        '    return a + b + c\n'
        '\n'
        'def main():\n'
        '    t = (1, 2, 3)\n'
        '    print(add3(*t))\n'
        '\n'
        'main()\n'
    ),
    'part2_part3_call': (
        'def add3(a: Int, b: Int, c: Int) -> Int:\n'
        '    return a + b + c\n'
        '\n'
        'def pair() -> tuple[Int, Int]:\n'
        '    return (1, 2)\n'
        '\n'
        'print(add3(*pair(), 3))\n'
    ),
}


def _scratch_dir() -> str:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    return scratch


class SelfhostWorklistPart2Part3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(dir=_scratch_dir())
        cls.prog_dir = cls._tmp.name
        cls.programs = []
        for name, text in SHAPES.items():
            path = os.path.join(cls.prog_dir, name + '.mojo')
            with open(path, 'w') as f:
                f.write(text)
            cls.programs.append(path)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_reference_matches_cpython_on_each_shape(self):
        for prog in self.programs:
            name = os.path.basename(prog)
            oracle = run_captured([sys.executable, prog], 
                                    text=True)
            ours = run_captured([sys.executable, FIRE, 'run', prog],
                                   text=True, cpu_s=RUN_INTERP_CPU_S,
                                  cwd=HERE)
            self.assertEqual(ours.returncode, oracle.returncode,
                             f'{name}: exit {ours.returncode} != CPython '
                             f'{oracle.returncode}\n{ours.stderr[-2000:]}')
            self.assertEqual(ours.stdout, oracle.stdout,
                             f'{name}: stdout differs from CPython')

    def test_selfhosted_codegen_matches_reference_on_each_shape(self):
        out_dir = os.environ.get('SELFHOST_OUT')
        self.assertTrue(
            out_dir,
            'SELFHOST_OUT is unset: point it at the directory holding the built '
            'mojo_selfhost (tools/selfhost_probe.py build <dir>)')
        self.assertTrue(
            os.path.isfile(os.path.join(out_dir, 'mojo_selfhost')),
            f'no mojo_selfhost in SELFHOST_OUT={out_dir!r}')
        r = subprocess.run([sys.executable, PROBE, 'probe', out_dir] + self.programs,
                           capture_output=True, text=True, timeout=SWEEP_TIMEOUT_S)
        report = r.stdout + r.stderr
        for prog in self.programs:
            name = os.path.splitext(os.path.basename(prog))[0]
            lines = [ln for ln in report.splitlines() if ln.startswith(name + ' ')]
            self.assertTrue(lines, f'probe printed no verdict for {name}:\n{report}')
            self.assertIn(' identical ', lines[0] + ' ',
                          f'{name} is not identical to the reference:\n{report}')
        self.assertEqual(r.returncode, 0, report)


if __name__ == '__main__':
    unittest.main()
