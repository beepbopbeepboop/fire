#!/usr/bin/env python3
"""A nested def must see a str-typed call argument, not just a str literal.

`module_gen._gmi_closure_call_site_param_evidence` grounds an unannotated
nested-def parameter from the unambiguous ctypes its call sites pass. Before
this fix it only recognised literal arguments, so a call that passed a
string built by a function (`note('x', make(n))`, where `make` returns a
`char *`) left the parameter at the default word type: `not in` compared by
address (missing an equal string) and printing the list showed numbers
(`CODEGEN_nested_def_untyped_str_param_compared_by_address`, the doc
deleted with this test).

Each program is compiled with the reference GIMPLE backend and run; stdout
and exit code must equal CPython's on the same text.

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
    # The doc's measured repro: the callee returns a str, so the nested
    # def's `t` must be typed char* (content equality), not a word (pointer
    # equality). CPython prints ['A *', 'B *'].
    'nested_str_return_arg_not_in': '''\
def make(p):
    return p + ' *'

def gen(names):
    cands: dict = {}
    def note(k, t):
        cl = cands.get(k)
        if cl is None:
            cands[k] = [t]
        elif t not in cl:
            cl.append(t)
    for n in names:
        note('x', make(n))
    print(cands['x'])

gen(['A', 'B', 'B'])
''',
}


def cpython_stdout(src: str) -> tuple:
    py = subprocess.run([sys.executable, '-c', src],
                        capture_output=True, text=True, timeout=60)
    return py.returncode, py.stdout


class ClosureStrReturnArg(unittest.TestCase):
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
