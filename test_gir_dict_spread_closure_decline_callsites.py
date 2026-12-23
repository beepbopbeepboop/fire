"""A closure call with a run-time-arity `*spread` beside a `**dict` spread.

The by-name binder declines that shape, and the closure path then lowered the dict as one more
positional argument (`inner(*args, **d)` printed a heap word). Compiled and interpreted output must
equal CPython's, for a sibling-closure call and a capturing closure too."""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))

PROGRAM = '''def main():
    def inner(a=0, b=0, c=0):
        return a + b + c
    args = [1]
    d = {"b": 2, "c": 3}
    print(inner(*args, **d))
    print(inner(*[1], **{"b": 2, "c": 3}))
    print(inner(**{"a": 1, "b": 2, "c": 3}))
    def outer():
        return inner(*args, **d)
    print(outer())
    base = 10
    def cap(a, b=5, *, c=7):
        return a + b + c + base
    xs = [1, 2]
    kw = {"c": 3}
    print(cap(*xs, **kw))
    print(cap(*args, **{}))
    try:
        print(inner(*[1, 2, 3, 4], **{}))
    except TypeError:
        print("TypeError")
main()
'''


def _run(argv, cwd):
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=600)
    return p.returncode, p.stdout


class ClosureDeclineSpread(unittest.TestCase):
    def test_compiled_and_interpreted_match_cpython(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, 'p.py')
            with open(src, 'w') as f:
                f.write(PROGRAM)
            want = _run([sys.executable, src], td)
            self.assertEqual(want[0], 0)
            fire = os.path.join(HERE, 'fire.py')
            self.assertEqual(_run([sys.executable, fire, 'run', src], td), want)
            exe = os.path.join(td, 'p.exe')
            self.assertEqual(_run([sys.executable, fire, 'build', src, '-o', exe], td)[0], 0)
            self.assertEqual(_run([exe], td), want)


if __name__ == '__main__':
    unittest.main()
