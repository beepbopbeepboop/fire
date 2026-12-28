#!/usr/bin/env python3
"""Regression: `print` / `repr` / `str` of `LinkedList[T]` in link mode
(`fire.py build`).

The materialized `LinkedList` reaches its formatting through
`write_sequence_to(writer, iterate)` and the comptime function parameter
`_write_self_to[f=write_to[T] | write_repr_to[T]]`. All three were missing: the
call bound to the weak "unavailable in compiled mode" stub, `f` was dropped
from the materialized method, and `write_repr_to[T]` had no function value.
`print(l)` also took the repr route instead of `write_to`.

The expected lines are real Mojo's output for the same program, except that it
spells `Int` as `SIMD[DType.int, 1]` in the type parameter.

Run: `python3 test_linked_list_format.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections.linked_list import LinkedList

struct Point(Copyable, Movable, Writable):
    var x: Int
    fn __init__(out self, x: Int):
        self.x = x
    fn write_to(self, mut w: Some[Writer]):
        w.write("P(", self.x, ")")
    fn write_repr_to(self, mut w: Some[Writer]):
        w.write("rP(", self.x, ")")

def main():
    var l = LinkedList[Int](1, 2, 3)
    print(repr(l))
    print(l)
    print(str(l) + "!")
    var s = LinkedList[String]("a", "b")
    print(repr(s))
    print(s)
    var e = LinkedList[Int]()
    print(repr(e))
    print(e)
    var f = LinkedList[Float64](1.5, 2.0)
    print(repr(f))
    print(f)
    var b = LinkedList[Bool](True, False)
    print(repr(b))
    print(b)
    var u = LinkedList[UInt64](UInt64(9223372036854775807))
    print(repr(u))
    print(u)
    var p = LinkedList[Point](Point(1), Point(2))
    print(repr(p))
    print(p)
    var one = Point(7)
    print(one)
    print(str(one))
    print(repr(one))
'''
EXPECTED = (
    'LinkedList[Int]([Int(1), Int(2), Int(3)])\n'
    '[1, 2, 3]\n'
    '[1, 2, 3]!\n'
    "LinkedList[String](['a', 'b'])\n"
    '[a, b]\n'
    'LinkedList[Int]([])\n'
    '[]\n'
    'LinkedList[Float64]([Float64(1.5), Float64(2.0)])\n'
    '[1.5, 2.0]\n'
    'LinkedList[Bool]([True, False])\n'
    '[True, False]\n'
    'LinkedList[UInt64]([UInt64(9223372036854775807)])\n'
    '[9223372036854775807]\n'
    'LinkedList[Point]([rP(1), rP(2)])\n'
    '[P(1), P(2)]\n'
    'P(7)\n'
    'P(7)\n'
    'rP(7)\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_fmt_')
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

    print('PASS  LinkedList print/repr/str match real Mojo')
    return 0


if __name__ == '__main__':
    sys.exit(main())
