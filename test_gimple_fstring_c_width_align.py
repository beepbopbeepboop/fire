"""Regression test: f-string `{x:Nc}` defaults to right-aligned padding.

CPython treats `'c'` as integer-like for default alignment, so `f"{72:5c}"` is
`"    H"` (both for ASCII and non-ASCII code points, padded by code point). The
`'c'` branch of `mojo_fmt_int` in `runtime/fire_runtime.c` passed `'<'` as the
default alignment to `_fmt_finish`, so a compiled program left-aligned `"H    "`.
An explicit spec alignment (`<`, `^`, `>`) must still win.

The compiled program's stdout bytes are compared with CPython run on the same
source.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple_runner import compile_mojo_to_gimple_exe, run_executable_stdout


def _mojo_source():
    return ('def main():\n'
            '    print(f"[{72:5c}]")\n'
            '    print(f"[{233:5c}]")\n'
            '    print(f"[{72:<5c}]")\n'
            '    print(f"[{72:^5c}]")\n'
            '    print(f"[{72:>5c}]")\n')


def _cpython_stdout(src):
    # The source is valid Python once `main()` is invoked.
    p = subprocess.run([sys.executable, '-c', src + 'main()\n'],
                       capture_output=True, text=True, check=True)
    return p.stdout


def test_fstring_c_width_matches_cpython():
    src = _mojo_source()
    exe = compile_mojo_to_gimple_exe(src)
    got = run_executable_stdout(exe)
    want = _cpython_stdout(src)
    assert got == want, (got, want)
    assert got.splitlines() == [
        '[    H]',
        '[    \u00e9]',
        '[H    ]',
        '[  H  ]',
        '[    H]',
    ], got
