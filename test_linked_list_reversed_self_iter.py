#!/usr/bin/env python3
"""Regression (part 4): a `for` loop over a self-iterator struct (one whose
`__iter__` returns `self.copy()`, like `_LinkedListIter.__iter__`) drives the
receiver directly instead of calling `__iter__`.

Calling `__iter__` routed through this codegen's `copy()`, which deep-copies
pointer fields with no NULL guard and crashed walking `curr._prev` past the
linked list's head node.

Run: `python3 test_linked_list_reversed_self_iter.py`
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
    var i = LinkedList[Int](1, 2, 3)
    var it = reversed(i)
    for x in it:
        print(x)
    var total = 0
    for x in reversed(i):
        total += x
    print(total)
'''
EXPECTED_STDOUT = '3\n2\n1\n6\n'


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_rev_selfiter_')
    src_path = os.path.join(td, 'prog.mojo')
    with open(src_path, 'w') as f:
        f.write(SOURCE)
    out = os.path.join(td, 'prog')
    cwd = os.getcwd()
    os.chdir(td)
    try:
        try:
            rc = driver.compile_program(src_path, SOURCE, output=out,
                                        run=False)
        except driver.BuildFailed as e:
            print(f'FAIL  link-mode build failed:\n{str(e)[:2000]}')
            return 1
    finally:
        os.chdir(cwd)
    if rc != 0 or not os.path.exists(out):
        print(f'FAIL  compile_program rc={rc}, '
              f'binary exists={os.path.exists(out)}')
        return 1
    ran = run_captured([out])
    if ran.returncode != 0 or ran.stderr != '':
        print(f'FAIL  rc={ran.returncode} stderr={ran.stderr!r}, '
              f'stdout={ran.stdout!r}')
        return 1
    if ran.stdout != EXPECTED_STDOUT:
        print(f'FAIL  stdout {ran.stdout!r}, want {EXPECTED_STDOUT!r}')
        return 1
    print('PASS  for loop over a self-iterator drives the receiver directly')
    return 0


if __name__ == '__main__':
    sys.exit(main())
