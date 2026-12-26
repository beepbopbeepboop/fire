#!/usr/bin/env python3
"""Regression (part 1): `reversed(struct)` dispatches to the struct's own
`__reversed__` instead of falling through to the identity/`__iter__` path
(which silently iterated FORWARD).

A minimal non-generic struct with its own `__reversed__` returning an
iterator struct isolates the `_lower_builtin_reversed` dispatch arm from
the generic-mention materialization (part 2), brace-init return (part 3)
and self-iterator loop (part 4) defects.

Run: `python3 test_linked_list_reversed_dispatch.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
struct RevIter:
    var n: Int

    def __init__(out self, n: Int):
        self.n = n

    def __next__(mut self) -> Int:
        var v = self.n
        self.n -= 1
        return v

struct Countdown:
    var n: Int

    def __init__(out self, n: Int):
        self.n = n

    def __reversed__(self) -> RevIter:
        return RevIter(self.n)

def main():
    var c = Countdown(3)
    var it = reversed(c)
    print(it.__next__())
    print(it.__next__())
    print(it.__next__())
'''
EXPECTED_STDOUT = '3\n2\n1\n'


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_rev_dispatch_')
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
    print('PASS  reversed(struct) dispatches to __reversed__')
    return 0


if __name__ == '__main__':
    sys.exit(main())
