#!/usr/bin/env python3
"""Regression: `pop()` / `maybe_pop()` return the popped VALUE (not freed
memory) in link mode (`fire.py build`).

`LinkedList.pop`/`maybe_pop` take the tail node out with
`var node = nn.unsafe_take_pointee()`, free the node storage
(`dealloc(nn)`), and only then read the value
(`return node^._into_value()`). `unsafe_take_pointee` on a struct element
lowered to the pointee's OWN address ("a struct value is already carried
as its `S *`, so the address IS the value" -- `emit_methods` guard arm,
`_lmc_pointer_word`, `_lower_pointer_method`), so `_into_value` read the
freed chunk: `maybe_pop` on `LinkedList[Float64](1.5, 2.5)` printed
`5.06e-321` (the freed chunk's first word, 1024, reinterpreted as double
bits) and Int/String tails printed `1024`. Take is a move OUT of the
pointee, so the struct arm now bit-copies the pointee into fresh storage
(malloc + memcpy, size via `_c_sizeof_helper` since `sizeof` is not a
valid GIMPLE operand), exactly as the scalar arm already loaded a copy.
The list mutation itself was always correct (len decremented properly) --
only the returned value was read after free.

Indexed `pop(i)`/`maybe_pop(i)` values are correct too, but they route
through `_get_node_ptr` -> `check_bounds`, whose generic `@inline`
definition is not elaborated into the instance TU (weak "unavailable in
compiled mode" stub noise on stdout) -- a separate defect, deliberately
not exercised here.

FAILS before the fix (garbage values above) and passes after it.

Run: `python3 test_linked_list_pop_values.py`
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
    var f = LinkedList[Float64](1.5, 2.5)
    print(f.maybe_pop())
    print(f.pop())
    print(len(f))
    var s = LinkedList[String]("a", "b")
    print(s.maybe_pop())
    print(s.pop())
    var i = LinkedList[Int](10, 20)
    print(i.maybe_pop())
    print(i.pop())
    print(len(i))
    var u = LinkedList[UInt64](UInt64(42), UInt64(7))
    print(u.maybe_pop())
    print(u.pop())
    var e = LinkedList[Int]()
    print(e.maybe_pop())
    print(len(e))
'''
EXPECTED = (
    '2.5\n'
    '1.5\n'
    '0\n'
    'b\n'
    'a\n'
    '20\n'
    '10\n'
    '0\n'
    '7\n'
    '42\n'
    '0\n'
    '0\n'
)

# The empty-list `maybe_pop` above prints the erased Optional word (0);
# real Mojo prints `None`. Pinning the word documents the current
# Optional-erasure semantics, not the value: the take/copy defect this
# test guards returned heap garbage for PRESENT elements of every type.


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_pop_')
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

    print('PASS  pop/maybe_pop return the popped values for all element types')
    return 0


if __name__ == '__main__':
    sys.exit(main())
