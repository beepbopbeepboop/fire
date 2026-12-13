#!/usr/bin/env python3
r"""Regression: `"\xNN"` for NN >= 0x80 is the UTF-8 of U+00NN, on every path.

GIR self-host worklist part 5 part 1 (the `"\xNN"` raw-byte gap). `_c_escape` (`mojo/middle/types.py`)
passed `\xNN` through to C unchanged, and C stores the single raw byte NN for
it, where CPython stores the code point U+00NN, which is two UTF-8 bytes.

Measured on the parent tree (2026-12-11): `print("\xe9")` wrote the single
byte `e9` on the reference codegen, where CPython and `fire.py run` write
`c3 a9`. `len("\xe9")` is 1 either way, so the byte dump is the measurement.
`"\xc0\x80"` was the bytes `C0 80`, which is exactly the modified-UTF-8
spelling of NUL that the NUL fix (`test_gimple_string_nul_literal.py`) uses,
so the two literals were indistinguishable: `"\xc0\x80" == "\x00"` was true.

A bytes literal `b"\xc0\x80"` is NOT a plain string and keeps its raw bytes
`C0 80`; the program below pins that too.

The output is compared as bytes against CPython's, for three engines: CPython
itself, `fire.py run` (the interpreter), and the `fire.py build` binary (the
reference codegen).

Run: `python3 test_gimple_string_escape_utf8.py`
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import SWEEP_TIMEOUT_S, run_captured  # noqa: E402
RUN_INTERP_CPU_S = 20  # `fire.py run` interpreter child: ~100x its measured ~0.2 s CPU (exec_budget precedent)
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

PROGRAM = r'''
def main():
    print("\xe9")
    print(len("\xe9"))
    print(len("\xc0\x80"))
    print("\xc0\x80" != "\x00")
    print(b"\xc0\x80")
    print(len(b"\xc0\x80"))
    print("\xff" == "ÿ")
    print(len("a\xe9b"))
    print(ord("\xe9"))
main()
'''


def run_program(tmp: str, text: str) -> int:
    name = 'escape'
    src = os.path.join(tmp, name + '.mojo')
    with open(src, 'w') as fh:
        fh.write(text)

    ref = run_captured([sys.executable, '-I', src],  text=False)
    if ref.returncode != 0:
        print(f'FAIL  test_gimple_string_escape_utf8  CPython exit '
              f'{ref.returncode}: {ref.stderr[:500]!r}')
        return 1

    interp = run_captured([sys.executable, os.path.join(HERE, 'fire.py'), 'run', src],
                             cwd=HERE, text=False, cpu_s=RUN_INTERP_CPU_S)
    if interp.returncode != 0 or interp.stdout != ref.stdout:
        print(f'FAIL  test_gimple_string_escape_utf8  `fire.py run` differs from CPython:\n'
              f'  cpython: {ref.stdout!r}\n  run:     {interp.stdout!r}\n'
              f'  stderr:  {interp.stderr[-500:]!r}')
        return 1

    exe = os.path.join(tmp, name + '-bin')
    build = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
         '--label', 'string-escape-utf8-build', '--',
         sys.executable, os.path.join(HERE, 'fire.py'), 'build', '-o', exe, src],
        capture_output=True, text=True, cwd=HERE, timeout=SWEEP_TIMEOUT_S)
    # The build's own verdict is its exit code and the binary it writes.
    # `error:` lines are not checked: the stdlib's skip-and-fall-back
    # notices print gcc diagnostics for modules this program never imports.
    if build.returncode != 0 or not os.path.exists(exe):
        print(f'FAIL  test_gimple_string_escape_utf8  build exit '
              f'{build.returncode}: {(build.stdout + build.stderr)[-500:]!r}')
        return 1

    got = run_captured([exe],  text=False)
    if got.returncode != 0:
        print(f'FAIL  test_gimple_string_escape_utf8  binary exit '
              f'{got.returncode}: {(got.stdout + got.stderr)[:500]!r}')
        return 1
    if got.stdout != ref.stdout:
        print(f'FAIL  test_gimple_string_escape_utf8  binary output differs from CPython:\n'
              f'  cpython: {ref.stdout!r}\n  binary:  {got.stdout!r}')
        return 1
    return 0


def main() -> int:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        if run_program(tmp, PROGRAM):
            return 1
        print('PASS  a "\\xNN" escape (NN >= 0x80) is the UTF-8 of U+00NN on the compiled path; b"\\xNN" stays raw')
        return 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
