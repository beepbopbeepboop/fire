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
