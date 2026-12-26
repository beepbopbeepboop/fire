#!/usr/bin/env python3
"""Regression (part 3): a brace literal in RETURN position whose declared
return type is a materialized struct lowers as the elided constructor call,
not as a SET literal.

A minimal two-field struct with `return {2, 3}` isolates the
`emit_stmts._gen_stmt_ReturnStmt` lowering from the LinkedList protocol.

Run: `python3 test_linked_list_reversed_brace_return.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
struct Pair:
    var a: Int
    var b: Int

    def __init__(out self, a: Int, b: Int):
        self.a = a
        self.b = b

def make() -> Pair:
    return {2, 3}

def main():
    var p = make()
    print(p.a)
    print(p.b)
'''
EXPECTED_STDOUT = '2\n3\n'


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_rev_brace_')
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
    print('PASS  brace-init in return position constructs the struct')
    return 0


if __name__ == '__main__':
    sys.exit(main())
