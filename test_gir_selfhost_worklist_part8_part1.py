#!/usr/bin/env python3
"""GIR self-host worklist part 8 part 1: `*extra` followed by keyword-only
parameters (no `**kwargs`) binds every slot by NAME.

Done-when test for part 1 of the GIR self-host worklist part 8 bug (`*extra`
slot padded with 0; that part closed 2026-12-14, a20n421 lane). Before the fix
`_pack_vararg_trailing_params` bound the fixed prefix and the trailing
keyword-only slots by position, so an omitted defaulted fixed parameter
shifted every later slot (`g("a")` gave `retries` the empty extra list's bits)
and a keyword-only parameter took its neighbour's default (`f(7, need=222)`).

Each program is compiled to a `gcc -fgimple` executable and run; its stdout is
compared with the expected text, which was checked against CPython.
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402
from gimple_codegen import compile_to_gimple  # noqa: E402
from exec_budget import run_captured  # noqa: E402

# `print(g(...))` prints g's own line, then the caller's `None`.
G_PROGRAM = '''
def g(name, retries=3, *extra, verbose=False):
    print(name + "/" + str(retries) + "/" + str(len(extra)) + "/" + str(verbose))

print(g("a"))
print(g("b", 5))
print(g("c", 5, 9, 10))
print(g(name="a", verbose=True))
'''
G_EXPECTED = [
    'a/3/0/False', 'None',
    'b/5/0/False', 'None',
    'c/5/2/False', 'None',
    'a/3/0/True', 'None',
]

F_PROGRAM = '''
def f(first=111, *extra, need, flag=False):
    print(str(first) + "/" + str(len(extra)) + "/" + str(need) + "/" + str(flag))

f(7, need=222)
f(7, 8, need=333, flag=True)
'''
F_EXPECTED = ['7/0/222/False', '7/1/333/True']

PARAMS30 = os.path.join(ROOT, 'tools', 'pydiff_corpus', 'params',
                        '30_kwargs_dict_collect.py')


def run_program(src: str) -> list:
    exe = compile_mojo_to_gimple_exe(src)
    # Bytes, decoded leniently: a mis-bound slot can print raw bytes, and that
    # must fail as a mismatch, not as a decode error.
    r = run_captured([exe],  text=False)
    out = r.stdout.decode('utf-8', errors='replace')
    if r.returncode != 0:
        raise AssertionError(f'exit {r.returncode}: {r.stderr!r}')
    return out.splitlines()


class VarargTrailingKwonlyBinding(unittest.TestCase):
    def test_fixed_default_and_keyword_slots_bind_by_name(self):
        self.assertEqual(run_program(G_PROGRAM), G_EXPECTED)

    def test_keyword_only_slot_takes_its_own_keyword(self):
        self.assertEqual(run_program(F_PROGRAM), F_EXPECTED)

    def test_kwargs_shape_keeps_empty_list_for_extra(self):
        # `configure(name, retries=3, *extra, verbose=False, **options)` is
        # the **kwargs shape this fix must not disturb: every call passes a
        # real empty list for `extra`, and `configure("a")` defaults retries.
        with open(PARAMS30) as fh:
            c_code = compile_to_gimple(fh.read(), filename=PARAMS30)
        calls = re.findall(r'= configure_\w+ \(\w+, \w+, (\w+), \w+, \w+\);', c_code)
        self.assertEqual(len(calls), 7, c_code)
        for extra in calls:
            self.assertRegex(c_code, rf'{extra} = mojo_list_new \(\);',
                             f'extra slot {extra} is not an empty list')


if __name__ == '__main__':
    unittest.main()
