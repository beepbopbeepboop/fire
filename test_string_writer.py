#!/usr/bin/env python3
"""Regression: a `String` used as a `Writer` -- `s.write(...)`,
`x.write_to(s)`, `x.write_repr_to(s)` -- and `String()`. The writes were
dropped and the empty String printed `None`. The expected lines are real
Mojo's, except that it spells `Int` as `SIMD[DType.int, 1]`.

Run: `python3 test_string_writer.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList

struct W(Copyable, Movable, Writable):
    var x: Int
    def __init__(out self, x: Int):
        self.x = x
    def write_to(self, mut w: Some[Writer]):
        w.write("W(", self.x, ")")

struct Log(Movable):
    var text: String
    def __init__(out self):
        self.text = String()

def main():
    var a = String()
    a.write("a", 1)
    print(a)
    var b = String("x")
    b.write("y", 2.5, True)
    print(b)
    var c = String()
    W(3).write_to(c)
    W(4).write_to(c)
    print(c)
    var d = String()
    d.write(W(9))
    print(d)
    var h = LinkedList[Int](1, 2)
    var e = String()
    h.write_to(e)
    print(e)
    var f = String("got ")
    f.write(h)
    print(f)
    var g = String()
    h.write_repr_to(g)
    print(g)
    var lg = Log()
    lg.text.write("in ", 3)
    W(5).write_to(lg.text)
    print(lg.text)
    print(String())
    print(String().byte_length())
'''
EXPECTED = (
    'a1\n'
    'xy2.5True\n'
    'W(3)W(4)\n'
    'W(9)\n'
    '[1, 2]\n'
    'got [1, 2]\n'
    'LinkedList[Int]([Int(1), Int(2)])\n'
    'in 3W(5)\n'
    '\n'
    '0\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='sw_')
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

    print('PASS  a String works as a Writer')
    return 0


if __name__ == '__main__':
    sys.exit(main())
