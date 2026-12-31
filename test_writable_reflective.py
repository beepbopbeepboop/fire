#!/usr/bin/env python3
"""Regression: a struct that declares `Writable` and lacks `write_to` /
`write_repr_to` gets the reflective default (`mojo/middle/writable_defaults.py`);
`Float32` elements format, and a `UInt64` field past `Int64.MAX` stays
unsigned. The expected lines are real Mojo's, except that it spells the
`LinkedList[Float32]` parameter `SIMD[DType.float32, 1]`.

Run: `python3 test_writable_reflective.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList
from std.collections import Set

struct W(Copyable, Movable, Writable):
    var x: Int
    var f: Float64
    var s: String
    var b: Bool
    var u: UInt8
    var big: UInt64
    def __init__(out self, x: Int):
        self.x = x
        self.f = 1.5
        self.s = "ab"
        self.b = True
        self.u = 7
        self.big = 18446744073709551615
    def write_to(self, mut w: Some[Writer]):
        w.write("W(", self.x, ")")

struct Inner(Copyable, Movable, Writable):
    var a: Int
    def __init__(out self):
        self.a = 2

struct Outer(Copyable, Movable, Writable):
    var i: Inner
    var w: Int32
    var g: Float32
    def __init__(out self):
        self.i = Inner()
        self.w = 3
        self.g = 0.1

@fieldwise_init
struct G[T: Copyable & Writable & Deinitable](Writable):
    var v: Self.T

@fieldwise_init
struct C(Writable):
    var xs: List[Int]
    var ss: List[String]
    var nest: List[List[Int]]
    var d: Dict[String, Int]
    var se: Set[Int]
    var o: Optional[Int]
    var os: Optional[String]

def containers():
    var d = Dict[String, Int]()
    d["k'"] = 1
    d["j"] = 2
    var se = Set[Int]()
    se.add(3)
    se.add(4)
    var c = C([1, 2], ["a'b"], [[1], []], d^, se^, None, String("z"))
    print(c)
    print(repr(c))
    var c2 = C([], [], [], Dict[String, Int](), Set[Int](), 0, None)
    print(c2)
    print(repr(c2))
    var g = G[Int](3)
    print(g)
    print(repr(g))
    var g2 = G[String]("q'")
    print(g2)
    print(repr(g2))
    var x = 7
    var y: Int = 8
    var u: Optional[UInt64] = UInt64(1)
    print(repr(3), repr(x), repr(y), repr(x + 1))
    print(repr(u), repr(Optional[Int](0)), repr(Optional[Bool](False)))
    print(repr(String("a'b")), repr(Float32(2.5)))

def main():
    var l = LinkedList[W](W(1))
    print(repr(l))
    print(l)
    print(repr(W(3)))
    print(Outer())
    print(repr(Outer()))
    var f = LinkedList[Float32](1.5, 0.1)
    print(repr(f))
    print(f)
    containers()
'''
EXPECTED = (
    "LinkedList[W]([W(x=Int(1), f=Float64(1.5), s='ab', b=True, u=UInt8(7), big=UInt64(18446744073709551615))])\n"
    '[W(1)]\n'
    "W(x=Int(3), f=Float64(1.5), s='ab', b=True, u=UInt8(7), big=UInt64(18446744073709551615))\n"
    'Outer(i=Inner(a=2), w=3, g=0.1)\n'
    'Outer(i=Inner(a=Int(2)), w=Int32(3), g=Float32(0.1))\n'
    'LinkedList[Float32]([Float32(1.5), Float32(0.1)])\n'
    '[1.5, 0.1]\n'
    "C(xs=[1, 2], ss=[a'b], nest=[[1], []], d={k': 1, j: 2}, se={3, 4}, o=None, os=z)\n"
    "C(xs=List[SIMD[DType.int, 1]]([Int(1), Int(2)]), ss=List[String](['a\\'b']), nest=List[List[SIMD[DType.int, 1]]]([List[SIMD[DType.int, 1]]([Int(1)]), List[SIMD[DType.int, 1]]([])]), d=Dict[String, SIMD[DType.int, 1]]({'k\\'': Int(1), 'j': Int(2)}), se=Set[SIMD[DType.int, 1], Hasher=AHasher[[0, 0, 0, 0] : SIMD[DType.uint64, 4]]]({Int(3), Int(4)}), o=Optional[SIMD[DType.int, 1]](None), os=Optional[String]('z'))\n"
    'C(xs=[], ss=[], nest=[], d={}, se={}, o=0, os=None)\n'
    'C(xs=List[SIMD[DType.int, 1]]([]), ss=List[String]([]), nest=List[List[SIMD[DType.int, 1]]]([]), d=Dict[String, SIMD[DType.int, 1]]({}), se=Set[SIMD[DType.int, 1], Hasher=AHasher[[0, 0, 0, 0] : SIMD[DType.uint64, 4]]]({}), o=Optional[SIMD[DType.int, 1]](Int(0)), os=Optional[String](None))\n'
    'G[SIMD[DType.int, 1]](v=3)\n'
    'G[SIMD[DType.int, 1]](v=Int(3))\n'
    "G[String](v=q')\n"
    "G[String](v='q\\'')\n"
    'Int(3) Int(7) Int(8) Int(8)\n'
    'Optional[SIMD[DType.uint64, 1]](UInt64(1)) Optional[SIMD[DType.int, 1]](Int(0)) Optional[Bool](False)\n'
    "'a\\'b' Float32(2.5)\n"
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='refl_')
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

    print('PASS  default write_to/write_repr_to match real Mojo')
    return 0


if __name__ == '__main__':
    sys.exit(main())
