#!/usr/bin/env python3
"""`print(...)` in VALUE position matches CPython.

`print` as a statement is routed to `_gen_print` by the statement dispatcher
(`emit_stmts._gen_stmt_ExprStmt`). Anywhere its value is consumed --
`r = print(1, 2, 3)`, `print(print(1))` -- the call reached the ordinary
call lowering, which printed only the first argument (no separator, no
newline) and bound the result to 0 where CPython binds `None`. The fix
(`emit_infra.is_print_value_call` / `lower_print_value_call`, called from
`_lower_call`) runs the same `_gen_print` and answers the value `None`.

Each program is compiled with the reference GIMPLE backend and run; stdout
and exit code must equal CPython's on the same text. Every case here printed
the wrong text before the fix (`r = print(1, 2, 3); print(r)` printed `1None`).

Run under `python3 tools/memslot.py --gb 8 --label x --`.
"""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402

PROGRAMS = {
    # The doc's reproduction: the value is printed, so the None is observable.
    'value_three_args': 'def g():\n    r = print(1, 2, 3)\n    print(r)\ng()\n',
    'value_one_arg': 'def g():\n    r = print(7)\n    print(r)\ng()\n',
    # The None result is a real None: identity checks and the repr both see it.
    'value_is_none': 'def g():\n    r = print("x")\n    print(r is None)\n    print(r)\ng()\n',
    # sep= and end= reach the value-position print exactly as on the statement.
    'value_sep_end': 'def g():\n    r = print(1, 2, sep="-", end="!\\n")\n    print(r)\ng()\n',
    # A statically sized spread is expanded before the arguments are printed.
    'value_literal_spread': 'def g():\n    r = print(*[1, 2, 3])\n    print(r)\ng()\n',
    # A value-position print as an argument of another print.
    'nested_value_print': 'print(print(1))\n',
}


def cpython_stdout(src: str) -> tuple:
    py = subprocess.run([sys.executable, '-c', src], capture_output=True, text=True, timeout=60)
    return py.returncode, py.stdout


class PrintValuePosition(unittest.TestCase):
    def test_each_program_matches_cpython(self):
        for name, src in PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_stdout(src)
                exe = compile_mojo_to_gimple_exe(src)
                r = subprocess.run([exe], capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, ref_rc,
                                 '%s: exit %d, stderr=%r' % (name, r.returncode, r.stderr[-800:]))
                self.assertEqual(r.stdout, ref_out, '%s: stdout' % name)


if __name__ == '__main__':
    unittest.main(verbosity=2)
