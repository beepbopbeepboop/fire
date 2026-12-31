#!/usr/bin/env python3
"""Regression: a `mut` parameter of a value type is a REFERENCE in real Mojo,
so a rebind in the callee reaches the caller -- CODEGEN_mut_value_params_are_passed_by_value.md (deleted).

This codegen passed such a parameter BY VALUE, so `n += 1`, `s += "y"`,
`xs = [9]` and `w.write("x")` inside the callee landed on the callee's local
and the caller printed the OLD value. Real Mojo (tools/mojo run, measured
2026-12-30) prints the new one for all four. The fix
(mojo.middle.mut_params.lower_mut_value_param_returns) lowers a void mutator
that rebinds one `mut` value parameter into a value-returning function and its
statement-position calls into `arg = f(arg)`, so the new value comes back
through the ordinary (ownership-aware) call-result path.

The four programs are the doc's Status examples. EXPECTED is what real Mojo
prints. Run: `python3 test_mut_value_params.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
def inc(mut n: Int):
    n += 1

def add(mut s: String):
    s += "y"

def reset(mut xs: List[Int]):
    xs = [9]

def put(mut w: String):
    w.write("x")

def main():
    var n = 1
    inc(n)
    print(n)
    var s = "a"
    add(s)
    print(s)
    var xs = [1]
    reset(xs)
    print(xs)
    var w = ""
    put(w)
    print(w)
'''

# real Mojo (tools/mojo run): 2 / ay / [9] / x
EXPECTED = '2\nay\n[9]\nx\n'


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='mvp_')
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

    print('PASS  mut value parameters propagate to the caller')
    return 0


if __name__ == '__main__':
    sys.exit(main())
