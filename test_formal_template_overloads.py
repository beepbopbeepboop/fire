#!/usr/bin/env python3
"""Two templates of one name, told apart by the KIND of a bracket parameter.

`pick[Int](1)` means `pick[T: AnyType]` and `pick[7](1)` means `pick[n: Int]`.
The formal path instantiates by name and took the first: with the value template
declared first, `pick[Int]` ran the `n` body and printed a garbage word, and
`pick[7]` ran the other one."""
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
MAIN = '''def main():
    var a: Int = pick[Int](1)
    print(a)
    var b: Int = pick[7](1)
    print(b)
'''


def build(d, source):
    with open(os.path.join(d, 'm.mojo'), 'w') as f:
        f.write(source)
    return subprocess.run(
        [sys.executable, os.path.join(ROOT, 'fire.py'), 'build', '--formal',
         '--no-prove', 'm.mojo', '-o', 'm.exe'],
        cwd=d, capture_output=True, text=True, timeout=600)


class TemplateOverloadByBracketKind(unittest.TestCase):
    def test_value_template_last_runs_both_bodies(self):
        with tempfile.TemporaryDirectory() as d:
            r = build(d, TYPE + '\n\n' + VALUE + '\n\n' + MAIN)
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            run = subprocess.run([os.path.join(d, 'm.exe')], capture_output=True,
                                 text=True, timeout=60)
            self.assertEqual(run.stdout, '100\n207\n')

    def test_value_template_first_is_refused_not_miscompiled(self):
        with tempfile.TemporaryDirectory() as d:
            r = build(d, VALUE + '\n\n' + TYPE + '\n\n' + MAIN)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('is an overloaded template', r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
