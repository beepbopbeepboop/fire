#!/usr/bin/env python3
"""Regression: `for x in reversed(l)` over a `LinkedList[T]` iterates
BACKWARD in link mode (`fire.py build`), for every element type.

`_lower_builtin_reversed` had no arm for a struct argument with its own
`__reversed__`: it fell through returning the container UNCHANGED, so the
consuming for-loop took the forward `__iter__` path and printed the list
forwards (measured pre-fix: `1 2 3 4` for `reversed(LinkedList[Int](1, 2,
3, 4))`, likewise Float64/String). Dispatching to `__reversed__` itself
is not available: its body (`return {Pointer(to=self)}`) lowers as a SET
literal (a `MojoSet *` built by hashing `self`) and returns it cast to
`int64_t`, and the `forward=False` `_LinkedListIter` instantiation its
return annotation names is never materialized (the bracket kwarg
`forward=False` binds positionally to garbage in `bind_type_args`).

Fix (`emit_calls._lower_reversed_struct_iter`): the same
eagerly-reversed-copy model the list/str/bytes arms of
`_lower_builtin_reversed` use, driven through the container's forward
iterator (the resolution `_gen_for_struct_iter` performs: ref `__iter__`
overload preferred, raise-exhaustion or `__has_next__` loop), collected
into a `MojoList *` under a setjmp exhaustion frame, reversed with
`mojo_list_reverse`, and handed to the loop with the element type
`__next__` reports. Gated on a registered `__reversed__` in the struct
method signature table plus a drivable forward iterator; every other
shape declines to the old fallthrough unchanged.

FAILS before the fix (every reversed loop prints forwards) and passes
after it. Run: `python3 test_linked_list_reversed.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList

def main():
    var l = LinkedList[Int](1, 2, 3, 4)
    for x in reversed(l):
        print(x)
    for x in l:
        print(x)
    var f = LinkedList[Float64](1.5, 2.5, 3.5)
    for x in reversed(f):
        print(x)
    var s = LinkedList[String]("a", "b", "c")
    for x in reversed(s):
        print(x)
    var b = LinkedList[Bool](True, False)
    for x in reversed(b):
        print(x)
    var u = LinkedList[UInt64](UInt64(42), UInt64(7))
    for x in reversed(u):
        print(x)
    var f32 = LinkedList[Float32](Float32(1.5), Float32(2.5))
    for x in reversed(f32):
        print(x)
    var e = LinkedList[Int]()
    for x in reversed(e):
        print(x)
    print(len(e))
    for x in reversed(l):
        if x == 3:
            continue
        if x == 1:
            break
        print(x)
    var total = 0
    var l2 = LinkedList[Int](1, 2)
    for a in l2:
        for c in reversed(l2):
            total += a * c
    print(total)
    var r = reversed(l)
    for x in r:
        print(x)
    print(len(l))
'''
EXPECTED = (
    '4\n3\n2\n1\n'
    '1\n2\n3\n4\n'
    '3.5\n2.5\n1.5\n'
    'c\nb\na\n'
    'False\nTrue\n'
    '7\n42\n'
    '2.5\n1.5\n'
    '0\n'
    '4\n2\n'
    '9\n'
    '4\n3\n2\n1\n'
    '4\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_rev_')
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

    print('PASS  reversed(LinkedList[T]) iterates backward for all element types')
    return 0


if __name__ == '__main__':
    sys.exit(main())
