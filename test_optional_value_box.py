#!/usr/bin/env python3
"""Regression: `Optional[T]` of a value type `T` (Int, UInt*, Float*, Bool)
is carried as NULL for None, else a pointer to a cell
(`mojo/middle/types.opt_box_ctype_of`), so `Some(0)` is truthy and prints as
0 while an empty one prints None. Covers returns, annotated locals,
arguments, defaults, fields, `Dict.get`, lists and dicts of Optionals, and an
emptied `LinkedList.maybe_pop`. The expected lines are real Mojo's.

Run: `python3 test_optional_value_box.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList

struct S:
    var f: Optional[Int]

    def __init__(out self):
        self.f = None

def get(x: Int) -> Optional[Int]:
    if x > 0:
        return x - 1
    return None

def take(o: Optional[Int]):
    if o:
        print("some", o.value())
    else:
        print("none")

def scalars():
    var y: Optional[Int] = 0
    if y:
        print("truthy")
    else:
        print("falsy")
    print(y)
    var a = get(1)
    take(a)
    take(get(0))
    take(5)
    take(0)
    take(None)
    var s = S()
    print(s.f is None)
    s.f = 0
    print(s.f is None)
    if s.f:
        print("field truthy")
    print(get(1).value())
    print(get(0))
    print(get(1) == get(1))
    print(get(0).or_else(7), get(1).or_else(7))
    var z = Optional[Int](0)
    print(z, repr(z))
    var l = List[Optional[Int]]()
    l.append(0)
    l.append(None)
    for e in l:
        print(e)
    var fl: Optional[Float64] = 0.0
    var b: Optional[Bool] = False
    print(fl, b)

struct Box:
    var items: List[Optional[Int]]

    def __init__(out self):
        self.items = List[Optional[Int]]()

    def add(mut self, v: Optional[Int]):
        self.items.append(v)

    def first(self) -> Optional[Int]:
        return self.items[0]

def pair(x: Int) -> Tuple[Int, Optional[Int]]:
    return (x, Optional(x))

def gen_first[T: Copyable](v: T) -> Optional[T]:
    return v.copy()

def containers() raises:
    var d = Dict[String, Int]()
    d["a"] = 0
    var hit = d.get("a")
    var miss = d.get("b")
    print(hit, miss)
    if hit:
        print("hit", hit.value())
    if not miss:
        print("miss")
    print(d.get("b").or_else(4), d.get("a").or_else(4))
    var b = Box()
    b.add(0)
    b.add(None)
    b.add(3)
    for e in b.items:
        print(e)
    print(b.first(), b.items[1], b.items[2].value())
    var l: List[Optional[Int]] = [0, None, 2]
    for e in l:
        if e:
            print("some", e.value())
        else:
            print("none")
    var p = pair(0)
    print(p[0], p[1])
    var g = gen_first(0)
    if g:
        print("g some", g.value())
    else:
        print("g none")
    var dd = Dict[String, Optional[Int]]()
    dd["x"] = 0
    dd["y"] = None
    var vx = dd["x"]
    var vy = dd["y"]
    print(vx, vy)

@fieldwise_init
struct R(Copyable):
    var v: Optional[Int]

def defaults(a: Int, x: Optional[Int] = 5, y: Optional[Int] = None):
    print(a, x, y)

def widths():
    var r = R(0)
    print(r.v)
    defaults(1)
    var x: Optional[Int] = 3
    var t = x.take()
    print(t, x)
    var u: Optional[UInt64] = UInt64(18446744073709551615)
    var fl: Optional[Float32] = Float32(2.5)
    var bb: Optional[Bool] = True
    print(u, fl, bb)
    var z = LinkedList[Int](0)
    print(z.maybe_pop(), z.maybe_pop())

def deref():
    var a = Optional(123)
    print(a[])
    a = Optional[Int](None)
    try:
        _ = a[]
    except:
        print("raised")

def bare():
    var z = Optional(0)
    var n = 0
    var w = Optional(n)
    var f = Optional(0.0)
    var b = Optional(False)
    if z:
        print("some", z.value())
    else:
        print("none")
    print(z, w, f, b)

def main() raises:
    scalars()
    containers()
    widths()
    bare()
    deref()
'''
EXPECTED = (
    'truthy\n'
    '0\n'
    'some 0\n'
    'none\n'
    'some 5\n'
    'some 0\n'
    'none\n'
    'True\n'
    'False\n'
    'field truthy\n'
    '0\n'
    'None\n'
    'True\n'
    '7 0\n'
    '0 Optional[SIMD[DType.int, 1]](Int(0))\n'
    '0\n'
    'None\n'
    '0.0 False\n'
    '0 None\n'
    'hit 0\n'
    'miss\n'
    '4 0\n'
    '0\n'
    'None\n'
    '3\n'
    '0 None 3\n'
    'some 0\n'
    'none\n'
    'some 2\n'
    '0 0\n'
    'g some 0\n'
    '0 None\n'
    '0\n'
    '1 5 None\n'
    '3 None\n'
    '18446744073709551615 2.5 True\n'
    '0 None\n'
    'some 0\n'
    '0 0 0.0 False\n'
    '123\n'
    'raised\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='opt_box_')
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

    print('PASS  Optional of a value type keeps None apart from 0, as Mojo does')
    return 0


if __name__ == '__main__':
    sys.exit(main())
