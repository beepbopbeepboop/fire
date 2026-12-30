#!/usr/bin/env python3
"""Regression: a `UInt64` literal above `Int64.MAX`, and `//` on unsigned
operands, in a `fire.py build` binary.

The literal is lowered to a bignum handle; converting it to `uint64_t` cast the
handle's address, so `print(UInt64(18446744073709551615))` printed a
pointer-sized number. `a // 2` went to the signed floor-division helper and
read the top half of the range as negative.

Run: `python3 test_uint64_wide_literals.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
def main():
    print(18446744073709551615)
    print(UInt64(18446744073709551615))
    var a: UInt64 = 9223372036854775808
    print(a)
    print(a + 1)
    print(a > 5)
    print(a // 2)
    var two: UInt64 = 2
    print(a // two)
    print(a % 3)
    a //= 2
    print(a)
    var u: UInt = 18446744073709551615
    print(u // 10)
    print(u % 10)
    var h: UInt64 = 0xFFFF_FFFF_FFFF_FFFF
    print(h)
'''
EXPECTED = (
    '18446744073709551615\n'
    '18446744073709551615\n'
    '9223372036854775808\n'
    '9223372036854775809\n'
    'True\n'
    '4611686018427387904\n'
    '4611686018427387904\n'
    '2\n'
    '4611686018427387904\n'
    '1844674407370955161\n'
    '5\n'
    '18446744073709551615\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='u64_')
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

    print('PASS  wide UInt64 literals and unsigned division')
    return 0


if __name__ == '__main__':
    sys.exit(main())
