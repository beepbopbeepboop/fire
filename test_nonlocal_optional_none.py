#!/usr/bin/env python3
"""Regression: `Optional` local captured by a `nonlocal` writer keeps its None.

Tools/cases_generator/analyzer.py's `check_escaping_calls` declares
`error: lexer.Token | None = None`, and a nested `visit` closure assigns it
through `nonlocal error`. The local becomes a heap-boxed capture cell, a
machine word, and a None stored into that cell was a bare `0`. The
`is not None` test reads the cell through `mojo_word_is_none`, which answers
True only for the shared None box, so `error is not None` was True for a
local that was None, and the compiled analyzer raised "Escaping call" on
every instruction whose escaping-call list was empty.

The same shape with `int | None` and `str | None` fails the same way, so the
program below covers all three. It must build with `fire.py build`, run, and
print exactly what CPython prints. The fast half checks the generated C
directly: the None store into the cell is the shared None box.

Run: `python3 test_nonlocal_optional_none.py`   (~2 min cold, < 1 GB)
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)
sys.path.insert(0, HERE)

PROGRAM = r'''
from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class Token:
    kind: str
    text: str


def scan_token(items: list[Token], flag: bool) -> None:
    error: Token | None = None

    def visit(t: Token) -> None:
        nonlocal error
        if flag and t.kind == "BAD":
            error = t

    for t in items:
        visit(t)
    if error is not None:
        print("token error", error.text)
    else:
        print("token none")


def scan_int(flag: bool) -> None:
    e: int | None = None

    def g() -> None:
        nonlocal e
        if flag:
            e = 5

    g()
    if e is not None:
        print("int value", e)
    else:
        print("int none")


def scan_str(flag: bool) -> None:
    e: str | None = None

    def g() -> None:
        nonlocal e
        if flag:
            e = "z"

    g()
    if e is not None:
        print("str value", e)
    else:
        print("str none")


scan_token([Token("OK", "a"), Token("OK", "b")], True)
scan_token([Token("OK", "a"), Token("BAD", "b")], True)
scan_token([], True)
scan_int(False)
scan_int(True)
scan_str(False)
scan_str(True)
'''


def _c_check() -> str | None:
    """The None store into the heap-boxed word cell is the shared None box.

    Before the fix `scan_int`'s `e = None` stored the bare literal `0` into
    the `int64_t *` cell, and a reader that asks `mojo_word_is_none` (the only
    None test a word cell can answer) saw a value, not None. The check is on
    `scan_int`'s own body, because `mojo_box_none` also appears elsewhere.
    """
    import build_stdlib_dylib as b
    path = os.path.join(HERE, 'no_such_dir_nonlocal_optional_none', 'p.mojo')
    c = b.compile_module_to_c(PROGRAM, path, 'p', linkable=False)
    # The C name carries a hash suffix (`p_scan_int_5a67e9`). `(_Bool flag)`
    # is what tells the function apart from its nested closure `scan_int_g`.
    m = re.search(r'\nvoid \w*scan_int_\w+ \(_Bool flag\)\s*\n\{', c)
    if m is None:
        return 'scan_int is not in the generated C'
    body = c[m.end():c.index('\n}', m.end())]
    if 'mojo_box_none' not in body:
        return 'scan_int stores its None as a bare word, not the shared None box'
    return None


def main() -> int:
    bad = _c_check()
    if bad:
        print(f'FAIL  test_nonlocal_optional_none  {bad}')
        return 1

    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        src = os.path.join(tmp, 'nonlocal_optional_none.py')
        with open(src, 'w') as f:
            f.write(PROGRAM)

        ref = subprocess.run([sys.executable, '-I', src], capture_output=True, text=True,
                             timeout=120)
        if ref.returncode != 0:
            print(f'FAIL  test_nonlocal_optional_none  CPython exit {ref.returncode}: '
                  f'{ref.stderr[:500]}')
            return 1

        exe = os.path.join(tmp, 'nonlocal-optional-bin')
        build = subprocess.run(
            [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
             '--label', 'nonlocal-optional-build', '--',
             sys.executable, os.path.join(HERE, 'fire.py'), 'build', '-o', exe, src],
            capture_output=True, text=True, cwd=HERE, timeout=600)
        if build.returncode != 0 or any('error:' in ln for ln in (build.stdout + build.stderr).splitlines()):
            print(f'FAIL  test_nonlocal_optional_none  build exit {build.returncode}: '
                  f'{(build.stdout + build.stderr)[:500]!r}')
            return 1

        got = subprocess.run([exe], capture_output=True, text=True, timeout=60)
        if got.returncode != 0:
            print(f'FAIL  test_nonlocal_optional_none  binary exit {got.returncode}: '
                  f'{(got.stdout + got.stderr)[:500]!r}')
            return 1
        if got.stdout != ref.stdout:
            print('FAIL  test_nonlocal_optional_none  binary output differs from CPython:\n'
                  f'  cpython: {ref.stdout!r}\n  binary:  {got.stdout!r}')
            return 1

        print('PASS  nonlocal-captured Optional keeps None in the compiled path')
        return 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
