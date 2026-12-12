#!/usr/bin/env python3
"""Regression: `print()` of a `__bf16` scalar shows its value, not its bits.

`SIMD[DType.bfloat16, 2]` erases to the scalar C type `__bf16`
(`types._DTYPE_CTYPE`). `emit_infra._gen_print` chooses the float format from
the static C type with a hand-listed predicate, `is_fp16 or is_double or
is_c_float`, and `__bf16` is in none of those arms, so the lane fell through
to the integer formatter and printed the 16 bits of 1.5 (0x3FC0) as `16320`.
`float16` (`__fp16`) had always been listed and printed `1.5`.

The check is a COLD build on a scratch `GMOJO_HOME` (so no cached instance can
hide the defect), under the 8 GB memslot reservation. It requires exit 0, no
`error:` / `skip` line, and a binary whose stdout is exactly the float text of
the lane value and of its `Float32` widening.

FAILS before the fix (the first line prints `16320`) and passes after it.

Run: `python3 test_bf16_scalar_print.py`
"""
import os
import shutil
import subprocess
import sys
import tempfile

from exec_budget import run_captured

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

# A cold build compiles the stdlib SIMD closure from nothing: budget is wall time.
BUILD_TIMEOUT = 600

SOURCE = '''\
def main():
    var y = SIMD[DType.bfloat16, 2](1.5)
    print(y[0])
    print(Float32(y[0]))
'''
# 1.5 is exactly representable in bfloat16, so both lines are exact.
EXPECTED = '1.5\n1.5\n'


def main() -> int:
    os.makedirs(SCRATCH, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        src = os.path.join(tmp, 'bf16_scalar_print.mojo')
        with open(src, 'w') as f:
            f.write(SOURCE)
        exe = os.path.join(tmp, 'bf16-scalar-print-bin')
        home = os.path.join(tmp, 'cas')
        env = dict(os.environ, GMOJO_HOME=home)

        build = subprocess.run(
            [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
             '--label', 'bf16-scalar-print-build', '--',
             sys.executable, os.path.join(HERE, 'fire.py'), 'build',
             '-o', exe, src],
            capture_output=True, text=True, cwd=HERE, env=env,
            timeout=BUILD_TIMEOUT)
        out = build.stdout + build.stderr
        bad = [ln for ln in out.splitlines()
               if 'error:' in ln or ln.lstrip().startswith('skip ')]
        if build.returncode != 0 or bad:
            print(f'FAIL  bf16 scalar print build exit {build.returncode}, '
                  f'{len(bad)} error/skip line(s); first: {bad[:1]}')
            return 1

        ran = run_captured([exe])
        if ran.returncode != 0:
            print(f'FAIL  bf16 scalar print binary exit {ran.returncode}: '
                  f'{ran.stderr[:500]}')
            return 1

        if ran.stdout != EXPECTED:
            print(f'FAIL  bf16 scalar print output {ran.stdout!r}, want {EXPECTED!r}')
            return 1

        print('PASS  print(bfloat16 lane) shows 1.5, cold build, values match')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
