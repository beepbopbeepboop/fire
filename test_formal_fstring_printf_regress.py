#!/usr/bin/env python3
"""`printf` of a plain format prints; of an f-string it is refused by name.

An f-string's value needs a buffer this path does not have, and `printf` needs
the value for its format. (`print` of one is lowered piece by piece.)

    python3 test_formal_fstring_printf_regress.py
"""
import os
import subprocess
import sys
import tempfile

from exec_budget import COMPILE_TIMEOUT_S, run_captured

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM = 'def main() -> Int:\n    x = 42\n    %s\n    return 0\n'
PLAIN = r'printf("x=%d\n", x)'
FSTRING = r'printf(f"x={x}\n")'


def test_fstring_printf_transformed():
    with tempfile.TemporaryDirectory() as tmp:
        for i, call in enumerate((PLAIN, FSTRING)):
            src = os.path.join(tmp, f'case{i}.mojo')
            exe = os.path.join(tmp, f'case{i}')
            with open(src, 'w') as f:
                f.write(PROGRAM % call)
            r = subprocess.run(
                [sys.executable, 'fire.py', 'build', '--formal', '--no-prove',
                 '-o', exe, src], cwd=HERE, capture_output=True, text=True,
                timeout=COMPILE_TIMEOUT_S)
            if call is FSTRING:
                assert r.returncode != 0 and "no buffer" in r.stderr, (
                    call, r.stdout, r.stderr)
                continue
            assert r.returncode == 0, (call, r.stdout, r.stderr)
            ran = run_captured([exe])
            assert (ran.returncode, ran.stdout) == (0, 'x=42\n'), (call, ran)


if __name__ == '__main__':
    test_fstring_printf_transformed()
    print("ok")
