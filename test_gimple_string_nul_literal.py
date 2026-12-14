#!/usr/bin/env python3
"""Regression: a str holding a NUL character keeps its length and its bytes on the compiled path.

bugs/focus/GIR_selfhost_worklist-part5.md (2026-12-10): a `str` is a NUL-terminated
`char *`, so the literal `"\\x00"` was emitted as an empty C string and every
reader (`len`, `repr`, `print`) stopped at the NUL. `repr("\\x00")` had been
special-cased at compile time with a fold that only covered the literal
spelling; any str value holding a NUL (`s = "\\x00"`, `"a\\x00b"`, `"x" + "\\x00"`)
was still truncated.

The fix carries the NUL as the two-byte modified-UTF-8 sequence C0 80
(`mojo/middle/types.py` `_c_escape`), and the runtime decodes it at every
byte-to-output boundary: `mojo_print`/`mojo_str_print` write one 0x00 byte,
`mojo_repr_str` shows `\\x00`, `mojo_bytes_from_str` yields one 0x00 byte and
`mojo_bytes_decode` writes C0 80 for a 0x00 byte.

The program below must print, byte for byte, what CPython prints. The output
is compared as bytes because `print(s)` for a NUL-bearing `s` must emit a real
NUL byte, which text capture would hide.

Run: `python3 test_gimple_string_nul_literal.py`   (~2 min cold, < 1 GB)
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

PROGRAM = r'''
print(repr("\x00"))
print(len("\x00"))
print(repr("a\x00b"))
print(len("a\x00b"))
s = "\x00"
print(repr(s))
print(len(s))
print(s)
t = "a\x00b"
print(len(t))
print(repr(t))
u = "x" + "\x00"
print(len(u))
print(repr(u))
print(ord(s))
print(s == "\x00")
print(s == "")
print(len(b"a\x00b".decode()))
print(repr(b"\x00".decode()))
print(len("a\x00b".encode()))
print(list("a\x00b".encode()))
print(len(chr(0)))
'''

# Format and slice paths: a NUL-bearing str reaching `%`, an f-string, or a
# slice must keep its NUL and its length (measured 2026-12-11: already correct
# on the reference codegen; pinned so a regression is caught).
FORMAT_PROGRAM = r'''
s = "\x00"
t = "a\x00b"
print("[%s]" % s)
print("[%s]" % t)
print(f"[{s}]")
print(f"[{t}]")
print(len(f"{t}"))
print(repr(t[0:2]))
print(len(t[1:]))
print(repr(t[1]))
'''

# Codepoint indexing and slicing past a NUL pair, and around a multi-byte
# character: each NUL is one character, so the indices count it once. Measured
# 2026-12-11 against CPython on the reference codegen: already correct; pinned.
INDEX_PROGRAM = r'''
t = "a\x00b"
print(repr(t[2]))
print(repr(t[-1]))
print(len(t[1:]))
print(repr(t[2:]))
print(ord(t[1]))
u = "é\x00x"
print(len(u))
print(repr(u[1]))
print(repr(u[2]))
print(repr(u[1:3]))
'''

# Byte sinks: the write paths that take a str. Each must emit one NUL byte
# per C0 80 pair, not stop at it or write the pair as two bytes.
SINK_PROGRAM = r'''
import sys
sys.stdout.write("\x00")
sys.stdout.write("a\x00b\n")
s = "\x00"
sys.stdout.write(s)
sys.stdout.write("end\n")
print({"a\x00b"})
print({"a"})
'''


def run_program(tmp: str, name: str, text: str) -> int:
    src = os.path.join(tmp, name + '.py')
    with open(src, 'w') as fh:
        fh.write(text)

    ref = run_captured([sys.executable, '-I', src],  text=False)
    if ref.returncode != 0:
        print(f'FAIL  test_gimple_string_nul_literal[{name}]  CPython exit '
              f'{ref.returncode}: {ref.stderr[:500]!r}')
        return 1

    exe = os.path.join(tmp, name + '-bin')
    build = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
         '--label', 'string-nul-literal-build', '--',
         sys.executable, os.path.join(HERE, 'fire.py'), 'build', '-o', exe, src],
        capture_output=True, text=True, cwd=HERE, timeout=COMPILE_TIMEOUT_S)
    # The build's own verdict is its exit code and the binary it writes.
    # `error:` lines are not checked: the stdlib's skip-and-fall-back
    # notices print gcc diagnostics for modules this program never imports.
    if build.returncode != 0 or not os.path.exists(exe):
        print(f'FAIL  test_gimple_string_nul_literal[{name}]  build exit '
              f'{build.returncode}: {(build.stdout + build.stderr)[-500:]!r}')
        return 1

    got = run_captured([exe],  text=False)
    if got.returncode != 0:
        print(f'FAIL  test_gimple_string_nul_literal[{name}]  binary exit '
              f'{got.returncode}: {(got.stdout + got.stderr)[:500]!r}')
        return 1
    if got.stdout != ref.stdout:
        print(f'FAIL  test_gimple_string_nul_literal[{name}]  binary output differs from CPython:\n'
              f'  cpython: {ref.stdout!r}\n  binary:  {got.stdout!r}')
        return 1
    return 0


def main() -> int:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        for name, text in (('literal', PROGRAM), ('format', FORMAT_PROGRAM),
                           ('index', INDEX_PROGRAM), ('sinks', SINK_PROGRAM)):
            if run_program(tmp, name, text):
                return 1
        print('PASS  a str holding a NUL keeps its length, repr, bytes and write-sink bytes on the compiled path')
        return 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
