#!/usr/bin/env python3
"""Two templates of one name, told apart by their bracket parameters.

`pick[Int](1)` means `pick[T: AnyType]` and `pick[7](1)` means `pick[n: Int]`;
`pick[String]` means `pick[T: Stringable]` and not `pick[T: Intable]`. The
formal path instantiates by name and binds a value specialization by name, so
it took whichever definition came first (or last)."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
TYPE = '''def pick[T: AnyType](x: Int) -> Int:
    return 100
'''
VALUE = '''def pick[n: Int](x: Int) -> Int:
    return 200 + n
'''
VALUE_TWO = '''def pick[n: Int](x: Int, y: Int) -> Int:
    return 300 + n + y
'''
INTABLE = '''def pick[T: Intable](x: T) -> Int:
    return 100
'''
STRINGABLE = '''def pick[T: Stringable](x: T) -> Int:
    return 200
'''
MAIN = '''def main():
    var a: Int = pick[Int](1)
    print(a)
    var b: Int = pick[7](1)
    print(b)
'''


def build(d, files):
    for name, source in files.items():
        with open(os.path.join(d, name), 'w') as f:
            f.write(source)
    return subprocess.run(
        [sys.executable, os.path.join(ROOT, 'fire.py'), 'build', '--formal',
         '--no-prove', 'm.mojo', '-o', 'm.exe'],
        cwd=d, capture_output=True, text=True, timeout=600)


class TemplateOverload(unittest.TestCase):
    def runs(self, files, out):
        with tempfile.TemporaryDirectory() as d:
            r = build(d, files)
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            run = subprocess.run([os.path.join(d, 'm.exe')], capture_output=True,
                                 text=True, timeout=60)
            self.assertEqual(run.stdout, out)

    def refuses(self, source, why):
        with tempfile.TemporaryDirectory() as d:
            r = build(d, {'m.mojo': source})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(why, r.stdout + r.stderr)

    def test_value_template_in_either_order(self):
        for parts in ((TYPE, VALUE), (VALUE, TYPE)):
            self.runs({'m.mojo': '\n\n'.join((*parts, MAIN))}, '100\n207\n')

    def test_two_value_templates_told_apart_by_runtime_arguments(self):
        main = '''def main():
    var a: Int = pick[7](1)
    print(a)
    var b: Int = pick[7](1, 5)
    print(b)
'''
        self.runs({'m.mojo': '\n\n'.join((VALUE, VALUE_TWO, TYPE, main))},
                  '207\n312\n')

    def test_inside_the_declaring_library_of_an_import(self):
        lib = '\n\n'.join((VALUE, TYPE, '''def run() -> Int:
    var a: Int = pick[7](1)
    var b: Int = pick[Int](1)
    return a * 1000 + b
'''))
        main = '''from lib import run

def main():
    var r: Int = run()
    print(r)
'''
        self.runs({'lib.mojo': lib, 'm.mojo': main}, '207100\n')

    def test_trait_bound_the_type_does_not_meet_is_skipped(self):
        for call in ('pick[String](s)', 'pick(s)'):
            main = f'''def main():
    var s: String = "a"
    var r: Int = {call}
    print(r)
'''
            self.runs({'m.mojo': '\n\n'.join((INTABLE, STRINGABLE, main))},
                      '200\n')

    def test_a_declared_bound_is_preferred_to_anytype(self):
        other = '''def pick[T: Intable](x: Int) -> Int:
    return 300
'''
        main = '''def main():
    var a: Int = pick[Int](1)
    print(a)
'''
        self.runs({'m.mojo': '\n\n'.join((TYPE, other, main))}, '300\n')

    def test_a_type_meeting_both_bounds_is_ambiguous(self):
        self.refuses('\n\n'.join((INTABLE, STRINGABLE, '''def main():
    var a: Int = pick[Int](1)
    print(a)
''')), '`pick[Int]` is ambiguous between overloaded templates')


if __name__ == '__main__':
    unittest.main()
