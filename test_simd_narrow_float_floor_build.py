#!/usr/bin/env python3
"""Regression: scalar-erased `SIMD[DType.bfloat16, 2]` floor/ceil/trunc.

`SIMD[DType.bfloat16, 2].__floor__()` (and `__ceil__` / `__trunc__`) is a
method call on a scalar-erased narrow float (`__bf16`). Before the fix it
missed the scalar libm arm in `emit_methods.py` (which covers only `double`
and `float`), so the call elaborated the stdlib `SIMD` method for the narrow
instance. That instance's `-> Self` return resolves to `int64_t`, so every
float intrinsic on it mis-typed: gcc reported `invalid conversion in gimple
call`, `build_stdlib_dylib` skipped `std/simd.mojo`, and `fire.py build` still
exited 0.

The check is a COLD build on a scratch `GMOJO_HOME` (so no cached instance can
hide the defect), under the 8 GB memslot reservation. It requires exit 0, no
`error:` and no `skip` line on stdout or stderr, and a binary that runs.

FAILS before the fix (the build prints the `error:` and `skip` lines) and
passes after it.

Run: `python3 test_simd_narrow_float_floor_build.py`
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

# The results are read back through `Float32(...)`: this test is about the
# floor/ceil/trunc lowering, not `print()` of a bfloat16 lane (that is pinned by
# test_bf16_scalar_print.py).
SOURCE = '''\
def main():
    var x = SIMD[DType.bfloat16, 2](1.5)
    print(Float32(x.__floor__()))
    print(Float32(x.__ceil__()))
    print(Float32(x.__trunc__()))
'''
# CPython has no bfloat16 SIMD, so the expected lines are the IEEE values of
# floor/ceil/trunc(1.5) written out.
EXPECTED = '1.0\n2.0\n1.0\n'


def main() -> int:
    os.makedirs(SCRATCH, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        src = os.path.join(tmp, 'simd_narrow_floor.mojo')
        with open(src, 'w') as f:
            f.write(SOURCE)
        exe = os.path.join(tmp, 'simd-narrow-floor-bin')
        home = os.path.join(tmp, 'cas')
        env = dict(os.environ, GMOJO_HOME=home)

        build = subprocess.run(
            [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
             '--label', 'simd-narrow-floor-build', '--',
             sys.executable, os.path.join(HERE, 'fire.py'), 'build',
             '-o', exe, src],
            capture_output=True, text=True, cwd=HERE, env=env,
            timeout=BUILD_TIMEOUT)
        out = build.stdout + build.stderr
        bad = [ln for ln in out.splitlines()
               if 'error:' in ln or ln.lstrip().startswith('skip ')]
        if build.returncode != 0 or bad:
            print(f'FAIL  simd narrow floor build exit {build.returncode}, '
                  f'{len(bad)} error/skip line(s); first: {bad[:1]}')
            return 1

        ran = run_captured([exe])
        if ran.returncode != 0:
            print(f'FAIL  simd narrow floor binary exit {ran.returncode}: '
                  f'{ran.stderr[:500]}')
            return 1

        if ran.stdout != EXPECTED:
            print(f'FAIL  SIMD narrow floor output {ran.stdout!r}, want {EXPECTED!r}')
            return 1

        print('PASS  SIMD[bfloat16, 2] floor/ceil/trunc build cold, no error/skip, values match')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
