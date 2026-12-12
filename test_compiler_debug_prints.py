#!/usr/bin/env python3
"""The compiler's stdout carries only what the program means to print.

Leftover `DBG` / `PARDBG` instrumentation in the boxed-parameter and
parameter-demotion paths (mojo/backend_gimple/emit_infra.py, module_gen.py,
mojo/middle/funcs_shared.py, mojo/middle/infra_infer.py) printed on every
compile: `fire.py --jit` merges compile and run into one captured stdout, so
the program's own output came back with debug lines appended. Two checks:

1. Behaviour: `fire.py --jit` on a one-line program prints exactly the
   program's output and nothing else.
2. Source pin: no `print('DBG ...')` / `print('PARDBG ...')` call survives
   under mojo/ (the compiler tree), so the residue cannot be reintroduced
   unnoticed.

Run:  python3 test_compiler_debug_prints.py
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
TIMEOUT = 300

DEBUG_PRINT = re.compile(r"""print\(\s*['"](?:PAR)?DBG\b""")


class CompilerStdoutIsClean(unittest.TestCase):

    def test_jit_stdout_is_only_program_output(self):
        tmp = tempfile.mkdtemp(prefix='dbgprint_')
        try:
            src = os.path.join(tmp, 'probe.mojo')
            with open(src, 'w') as fh:
                fh.write('def f(a):\n    return a\n\nprint(f(1))\n')
            proc = subprocess.run([sys.executable, FIRE, '--jit', src],
                                  capture_output=True, text=True,
                                  timeout=TIMEOUT)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, '1\n',
                         'compiler debug output leaked into stdout')

    def test_no_debug_print_survives_in_compiler_tree(self):
        pattern = os.path.join(HERE, 'mojo', '**', '*.py')
        hits = []
        for path in glob.glob(pattern, recursive=True):
            with open(path, encoding='utf-8') as fh:
                for lineno, line in enumerate(fh, 1):
                    if DEBUG_PRINT.search(line):
                        hits.append('%s:%d: %s' % (
                            os.path.relpath(path, HERE), lineno, line.strip()))
        self.assertEqual(hits, [], 'unconditional debug prints remain:\n'
                         + '\n'.join(hits))


if __name__ == '__main__':
    unittest.main()
