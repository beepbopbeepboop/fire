"""Regression pin: a parameter that receives two struct classes and calls
methods on them is dispatched on the object's tag at run time.

It has no single C signature, so it stays the boxed word; its methods and
fields resolve from the instance, which therefore must be a heap object (the
tag of a frame-built struct is not readable). The output is CPython's.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n
    def scale(self, k, sep="x"):
        return sep + str(self.n * k)
    def kind(self):
        return "T"
    def val(self):
        return 2.5

class U:
    def __init__(self, n):
        self.tag = 0
        self.n = n
    def numel(self):
        return self.n + 1
    def scale(self, k, sep="y"):
        return sep + str(self.n + k)
    def kind(self):
        return 3
    def val(self):
        return 7

def a(w):
    return w.numel()

def b(w):
    print(w.n, w.scale(3), w.scale(4, sep="-"), w.kind(), w.val())
    w.n = w.n + 1
    return a(w)

def main():
    t = T(5)
    u = U(7)
    print(a(t))
    print(a(u))
    print(b(t))
    print(b(u))
    print(t.n, u.n)
    print(a(T(1)), a(U(1)))

main()
'''


def main() -> int:
    want = run_captured([sys.executable, '-c', SOURCE])
    td = tempfile.mkdtemp(prefix='polym_')
    src_path = os.path.join(td, 'prog.py')
    with open(src_path, 'w') as f:
        f.write(SOURCE)
    out = os.path.join(td, 'prog')
    built = subprocess.run(
        [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path, '-o', out],
        capture_output=True, text=True, cwd=td)
    if built.returncode != 0 or not os.path.exists(out):
        print(f'FAIL  build rc={built.returncode}: {built.stderr[-1500:]}')
        return 1
    got = run_captured([out])
    if got.returncode != 0 or got.stdout != want.stdout:
        print(f'FAIL  rc={got.returncode} stdout={got.stdout!r} want={want.stdout!r} '
              f'stderr={got.stderr[:500]!r}')
        return 1
    print('PASS  polymorphic struct receiver dispatches at run time')
    return 0


if __name__ == '__main__':
    sys.exit(main())
