#!/usr/bin/env python3
"""Regression: a program's own `Hasher` is honored when it travels as an erased
`Some[Hasher]` -- through a free function, through `LinkedList.__hash__`, for
scalar elements (`_update_with_simd`) and `String` elements (`update`).

The erased argument is one word; the runtime treated it as its own AHasher and
wrote into the struct's memory, leaving a custom hasher untouched. The expected
lines are real Mojo's (which also needs `from std.hash import Hasher`; the
stdlib this compiler reads spells that module `hashlib`).

Run: `python3 test_custom_hasher.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList

struct Sum(Hasher):
    var total: UInt64
    def __init__(out self):
        self.total = 0
    def _update_with_simd(mut self, value: SIMD[_, _]):
        self.total += 100
    def update(mut self, value: ImmSpan[Byte, _]):
        self.total += UInt64(len(value))
    def finish(self) -> UInt64:
        return self.total

struct P(Movable):
    var v: Int
    def __init__(out self, v: Int):
        self.v = v
    def feed(self, mut hasher: Some[Hasher]):
        self.v.__hash__(hasher)

def use(mut h: Some[Hasher], p: P):
    p.feed(h)

def main():
    var h = Sum()
    var p = P(3)
    p.feed(h)
    print(h.total)
    use(h, p)
    print(h.total)
    var l = LinkedList[Int](1, 2)
    var h2 = Sum()
    l.__hash__(h2)
    print(h2.total)
    var s = LinkedList[String]("abc", "de")
    var h3 = Sum()
    s.__hash__(h3)
    print(h3.total)
    print(hash(LinkedList[Int](1, 2)) == hash(LinkedList[Int](1, 2)))
'''
EXPECTED = (
    '100\n'
    '200\n'
    '200\n'
    '5\n'
    'True\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='hasher_')
    src_path = os.path.join(td, 'prog.mojo')
    with open(src_path, 'w') as f:
        f.write(SOURCE)
    out = os.path.join(td, 'prog')
    cwd = os.getcwd()
    os.chdir(td)
    try:
        try:
            rc = driver.compile_program(src_path, SOURCE, output=out, run=False)
        except driver.BuildFailed as e:
            print(f'FAIL  link-mode build failed:\n{str(e)[:2000]}')
            return 1
        if rc != 0 or not os.path.exists(out):
            print(f'FAIL  compile_program rc={rc}, binary exists={os.path.exists(out)}')
            return 1
        ran = run_captured([out])
        if ran.returncode != 0:
            print(f'FAIL  binary exit {ran.returncode}: {ran.stderr[:500]}')
            return 1
        if ran.stdout != EXPECTED:
            print(f'FAIL  stdout {ran.stdout!r}, want {EXPECTED!r}')
            return 1
    finally:
        os.chdir(cwd)

    print('PASS  a custom Hasher is honored through Some[Hasher]')
    return 0


if __name__ == '__main__':
    sys.exit(main())
