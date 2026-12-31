#!/usr/bin/env python3
"""`print` of a struct with `write_to`, built and run (formal backend)."""

import os
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))

SOURCE = '''struct One(Writable):
    var v: Int

    def __init__(out self, v: Int):
        self.v = v

    def write_to(self, mut writer: Some[Writer]):
        writer.write("One ", self.v)

    def show(self):
        print(self, self.v)


struct Box(Writable):
    var item: One
    var n: Int

    def __init__(out self, item: One, n: Int):
        self.item = item
        self.n = n

    def write_to(self, mut writer: Some[Writer]):
        writer.write("Box(")
        writer.write(self.item)
        if self.n > 1:
            writer.write_string(" big")
        writer.write(")")


def main():
    var a = One(5)
    a.show()
    var b = Box(a, 4)
    print(b, a, sep=" | ", end="!\\n")
    print(One(9))
'''

OUT = 'One 5 5\nBox(One 5 big) | One 5!\nOne 9\n'


class WritablePrint(unittest.TestCase):
    def check(self, backend):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'm.mojo'), 'w') as f:
                f.write(SOURCE)
            r = subprocess.run(
                [sys.executable, os.path.join(ROOT, 'fire.py'), 'build',
                 '--formal', '--no-prove', '--backend=' + backend, 'm.mojo',
                 '-o', 'm.exe'],
                cwd=d, capture_output=True, text=True, timeout=600)
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            argv = [os.path.join(d, 'm.exe')]
            if backend == 'x86_64' and platform.machine() == 'arm64':
                argv = ['arch', '-x86_64', *argv]
            run = subprocess.run(argv, capture_output=True, text=True,
                                 timeout=60)
            self.assertEqual(run.stdout, OUT)

    def test_arm64(self):
        self.check('arm64')

    def test_x86_64(self):
        self.check('x86_64')


if __name__ == '__main__':
    unittest.main()
