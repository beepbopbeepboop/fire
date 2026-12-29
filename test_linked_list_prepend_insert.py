#!/usr/bin/env python3
"""`LinkedList` `prepend`/`insert` in a `fire.py build` binary, for `Int`, a
local struct, and a local struct with a one-letter name.

Four defects, each of which failed this program:

  * a generic `out node: Node[T]` result (`_make_node`) returned nothing;
  * `Pointer.unsafe_write` of a struct value was minted as a phantom FIELD of
    the pointee and called through an empty slot;
  * `prev.value()` on an `Optional[...]` parameter carried as one word was
    looked up on the payload, which has a `value` field of its own;
  * a struct named `P` was read as an unbound type parameter.

Run: `python3 test_linked_list_prepend_insert.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList

@fieldwise_init
struct Point(Copyable, Movable):
    var x: Int

@fieldwise_init
struct P(Copyable, Movable):
    var x: Int

def main():
    var i = LinkedList[Int](1, 2)
    i.prepend(7)
    i.insert(1, 9)
    for e in i:
        print(e)
    print(len(i))

    var a = LinkedList[Point]()
    a.append(Point(3))
    a.prepend(Point(4))
    a.insert(1, Point(5))
    for e2 in a:
        print(e2.x)
    print(len(a))

    var b = LinkedList[P]()
    b.append(P(3))
    b.prepend(P(4))
    b.insert(1, P(5))
    for e3 in b:
        print(e3.x)
    print(len(b))
'''
EXPECTED = '7\n9\n1\n2\n4\n' + '4\n5\n3\n3\n' * 2


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_prepend_')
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
        if ran.returncode != 0 or ran.stdout != EXPECTED:
            print(f'FAIL  binary exit {ran.returncode} stdout {ran.stdout!r} '
                  f'stderr {ran.stderr[:500]!r}, want {EXPECTED!r}')
            return 1
    finally:
        os.chdir(cwd)

    print('PASS  LinkedList prepend/insert: Int, Point and a one-letter struct')
    return 0


if __name__ == '__main__':
    sys.exit(main())
