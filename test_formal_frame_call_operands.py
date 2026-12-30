#!/usr/bin/env python3
"""A container operation on a CALL that returns a struct frame.

The call's value is an address, so `for x in mk()` ran the loop as many times
as the struct's first field said, `12 in mk()` answered False, and
`argv()[1]` printed `(null)`. Such an operand is now bound to a temporary and
decided by the frame rules, like a name."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
STRUCT = '''struct V:
    var a: Int
    var n: Int

    def __init__(out self, a: Int, n: Int):
        self.a = a
        self.n = n

    def __len__(self) -> Int:
        return self.n

    def __getitem__(self, i: Int) -> Int:
        return self.a + i


def mk() -> V:
    return V(10, 3)
'''


def build(d, files):
    for name, source in files.items():
        with open(os.path.join(d, name), 'w') as f:
            f.write(source)
    return subprocess.run(
        [sys.executable, os.path.join(ROOT, 'fire.py'), 'build', '--formal',
         '--no-prove', 'm.mojo', '-o', 'm.exe'],
        cwd=d, capture_output=True, text=True, timeout=600)


class FrameCallOperand(unittest.TestCase):
    def refuses(self, body):
        with tempfile.TemporaryDirectory() as d:
            r = build(d, {'m.mojo': STRUCT + '\n\ndef main():\n' + body})
            self.assertNotEqual(r.returncode, 0, r.stdout[-2000:])
            self.assertIn('FRAME ADDRESS', r.stdout + r.stderr)
            self.assertIn('mk_result', r.stdout + r.stderr)

    def test_iteration_of_a_returned_frame_is_refused(self):
        self.refuses('    for x in mk():\n        print(x)\n')

    def test_membership_in_a_returned_frame_is_refused(self):
        self.refuses('    var b: Bool = 12 in mk()\n    print(b)\n')

    def test_len_and_subscript_of_an_imported_returned_frame(self):
        main = '''from s import mk

def main():
    print(len(mk()))
    var x: Int = mk()[1]
    print(x)
    var i: Int = 0
    while i < len(mk()):
        i = i + 1
    print(i)
'''
        with tempfile.TemporaryDirectory() as d:
            r = build(d, {'s.mojo': STRUCT, 'm.mojo': main})
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            run = subprocess.run([os.path.join(d, 'm.exe')], capture_output=True,
                                 text=True, timeout=60)
            self.assertEqual(run.stdout, '3\n11\n3\n')

    def test_an_argv_element_is_not_read_as_a_blob(self):
        with tempfile.TemporaryDirectory() as d:
            r = build(d, {'m.mojo': '''from std.sys.arg import argv

def main():
    var s: String = argv()[1]
    print(s)
'''})
            self.assertNotEqual(r.returncode, 0, r.stdout[-2000:])
            self.assertIn('FRAME ADDRESS', r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
