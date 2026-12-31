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


LIBRARY = '''struct P(Writable):
    var a: Int
    var b: Int

    def __init__(out self, a: Int, b: Int):
        self.a = a
        self.b = b

    def write_to(self, mut writer: Some[Writer]):
        writer.write("P(", self.a, ", ", self.b, ")")


def show():
    var p = P(1, 2)
    print(p)
'''

IMPORTER = '''from wlib import P, show


def main():
    show()
    var p = P(3, 4)
    print("got", p)
'''


class WritablePrint(unittest.TestCase):
    def check(self, backend, files=(('m.mojo', SOURCE),), expected=OUT):
        with tempfile.TemporaryDirectory() as d:
            for name, text in files:
                with open(os.path.join(d, name), 'w') as f:
                    f.write(text)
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
            self.assertEqual(run.stdout, expected)

    def test_arm64(self):
        self.check('arm64')

    def test_x86_64(self):
        self.check('x86_64')

    #: A library's own print, and a program's print of an imported struct.
    ACROSS = (('wlib.mojo', LIBRARY), ('m.mojo', IMPORTER))

    def test_across_modules_arm64(self):
        self.check('arm64', self.ACROSS, 'P(1, 2)\ngot P(3, 4)\n')

    def test_across_modules_x86_64(self):
        self.check('x86_64', self.ACROSS, 'P(1, 2)\ngot P(3, 4)\n')


if __name__ == '__main__':
    unittest.main()
