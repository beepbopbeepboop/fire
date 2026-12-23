#!/usr/bin/env python3
"""`self.x: dict = other.attr` keeps the annotated container type.

The store's value is a word to the importer (it comes off an imported class), so
only the annotation says what the field holds. It was ignored for dict/list/set,
the field stayed `int64_t`, and iterating it read the dict as a list: the
self-built compiler segfaulted on every input (`ExactProgram.mods`).
"""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))

HOLDER = '''\
class S:
    def __init__(self):
        self.mods: dict = {}
        self.names: list = []
'''

MAIN = '''\
import smod as _s


class E:
    def __init__(self):
        s = _s.S()
        s.mods["a"] = 1
        s.names.append("x")
        self.mods: dict = s.mods
        self.names: list = s.names

    def go(self):
        for p in self.mods:
            print(p, self.mods[p])
        for n in self.names:
            print(n)


def main():
    E().go()


main()
'''


OR_BOOL = '''\
class G:
    def __init__(self):
        self.units: list = []
        self.bridge: bool = False


def check(g):
    if getattr(g, "units", None) or getattr(g, "bridge", False):
        print("yes")
    else:
        print("no")


def main():
    g = G()
    check(g)
    g.bridge = True
    check(g)


main()
'''


class ListOrBoolGetattr(unittest.TestCase):
    """`xs or getattr(o, 'flag', False)` with `xs` empty selects the bool. It was
    stored in the list-typed result and tested with `mojo_list_len` on address 1
    (the self-built compiler's own `_stackswitch_coro_c_units` condition)."""

    def test_empty_list_or_true_flag(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'm.py'), 'w') as f:
                f.write(OR_BOOL)
            exe = os.path.join(d, 'm.exe')
            built = subprocess.run(
                [sys.executable, os.path.join(ROOT, 'fire.py'), 'build', 'm.py', '-o', exe],
                cwd=d, capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr[-2000:])
            ran = subprocess.run([exe], cwd=d, capture_output=True, text=True, timeout=60)
            self.assertEqual((ran.returncode, ran.stdout), (0, 'no\nyes\n'), ran.stderr[-2000:])


UNPACK_CAPTURE = '''\
def pair():
    return 4, "four"


def main():
    n, s = 7, "seven"
    head, *rest = [10, 11, 12]
    i, w = pair()

    def show():
        print(n, s, head, rest, i + 1, len(w))

    def shadow():
        s, n = "inner", 1
        print(s, n)

    show()
    shadow()
    print(n, s)


main()
'''


class TupleUnpackCapture(unittest.TestCase):
    """A nested def reading a name the enclosing function bound with
    `a, b = …` got a constant 0 (`/* ct param or undeclared */`); the
    self-built compiler's `print(..., sep=)` dropped the separator that way."""

    def test_unpacked_names_are_captured(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'm.py'), 'w') as f:
                f.write(UNPACK_CAPTURE)
            exe = os.path.join(d, 'm.exe')
            built = subprocess.run(
                [sys.executable, os.path.join(ROOT, 'fire.py'), 'build', 'm.py', '-o', exe],
                cwd=d, capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr[-2000:])
            ran = subprocess.run([exe], cwd=d, capture_output=True, text=True, timeout=60)
            self.assertEqual(
                (ran.returncode, ran.stdout),
                (0, '7 seven 10 [11, 12] 5 4\ninner 1\n7 seven\n'), ran.stderr[-2000:])


class AnnotatedSelfField(unittest.TestCase):
    def test_annotated_containers_from_an_imported_object(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (('smod.py', HOLDER), ('m.py', MAIN)):
                with open(os.path.join(d, name), 'w') as f:
                    f.write(text)
            exe = os.path.join(d, 'm.exe')
            built = subprocess.run(
                [sys.executable, os.path.join(ROOT, 'fire.py'), 'build', 'm.py', '-o', exe],
                cwd=d, capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr[-2000:])
            ran = subprocess.run([exe], cwd=d, capture_output=True, text=True, timeout=60)
            self.assertEqual((ran.returncode, ran.stdout), (0, 'a 1\nx\n'), ran.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()
