#!/usr/bin/env python3
"""A weak "unavailable in compiled mode" stub is emitted only for a name some
CODE refers to: not for one that merely appears in a string literal, a comment,
or as a variable's name."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
PROGRAM = '''\
class Node:
    def __init__(self, op: str):
        self.op = op


def main():
    op = "swap chr isatty next List"
    print(op, Node("op").op)


main()
'''


class UnreferencedStubs(unittest.TestCase):
    def test_no_stub_for_a_name_only_spelled(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'm.py'), 'w') as f:
                f.write(PROGRAM)
            r = subprocess.run([sys.executable, os.path.join(ROOT, 'fire.py'), '--dump-full', 'm.py'],
                               cwd=d, capture_output=True, text=True, timeout=600)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            with open(os.path.join(d, 'm.ci')) as f:
                c_code = f.read()
            self.assertNotIn('unavailable in compiled mode', c_code)


if __name__ == '__main__':
    unittest.main()
