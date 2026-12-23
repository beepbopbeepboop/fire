#!/usr/bin/env python3
"""No arm64 image this compiler writes touches x18.

macOS reserves x18 and clears it when it switches threads, so a value kept there
is lost once in a while and only on a busy machine. The float-printing helper
kept its decimal-point counter in it: `print(3.5 // 2)` answered `0.1` for `1.0`
about once in ten thousand runs, too rarely for a test of the output to see.

The programs below print, format and walk containers, so that the helpers doing
it are emitted; every instruction they emit is disassembled and searched.

Run directly: python3 test_formal_reserved_register.py
"""
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402

PROGRAMS = {
    'floats': (
        "def f(a, c):\n    if c:\n        return a\n    return a / 2\n"
        "print(f(7, 1) // 2, f(7, 0) // 2, f(-7, 0) % 2)\n"
        "x = 0.1\nprint(x, x * 1e20, x / 1e20, -x, 1e16, 123.456)\n"
        "print(f'{x:.3f}')\n"),
    'containers': (
        "xs = [3, 1, 2]\nd = {'a': 1, 'b': 2}\n"
        "for x in xs:\n    print(x)\n"
        "print(d['a'], len(d), len(xs))\n"
        "d['c'] = 5\nprint(d['c'])\n"),
    'text': (
        "def mk(a, b):\n    return a + b\n"
        "s = mk('ab', 'cd')\nprint(s, len(s))\n"
        "print(f'{42:>6}|{42:08d}|')\n"),
    # Refused or misread with kinds read from the source, so compiled by
    # `formal/python_objects.py`, whose runtime this covers.
    'object words': (
        "def g(a, b):\n    return a + b\n"
        "print(g(1, 2.5), g('a', 'b'), g([1], [0.1]))\n"
        "d = {(1, 'a'): 7 // 2.0, 2: 2 ** 0.5, None: -3.5 % 2}\n"
        "d.update({3.0: sorted([2.5, 1, 0.75], key=lambda v: -v)})\n"
        "print(d, {5, 1, 0.5} | {2}, max(d[3], default=0), round(2.675, 2))\n"
        "print(f'{d[2]:10.4f}|{1e22}|%g' % 0.1, [str(k) for k in d])\n"
        "class A:\n    def __init__(self, **k):\n        self.k = k\n"
        "    def __repr__(self):\n        return f'A{self.k}'\n"
        "print(A(x=1.5), int('12') * 3, 'a-b'.split('-'))\n"),
}


def emitted_words(source: str, tmp: str) -> list:
    """Every instruction word the arm64 backend emits for `source`.

    Read as it is emitted and not out of the image, where string constants sit
    beside the code and disassemble as instructions that name any register."""
    from formal import build
    from formal.arm64_codegen import Assembler
    words, emit = [], Assembler.emit

    def recording(self, data):
        # One instruction at a time; the constants follow in one longer piece.
        if len(data) == 4:
            words.append(struct.unpack('<I', data)[0])
        return emit(self, data)

    src = os.path.join(tmp, 'p.py')
    with open(src, 'w') as f:
        f.write(source)
    Assembler.emit = recording
    try:
        build.compile_formal(src, output=os.path.join(tmp, 'p'), prove=False,
                             check=False, arch='arm64')
    finally:
        Assembler.emit = emit
    return words


def naming_x18(words: list, tmp: str, tool: str, cc: str) -> list:
    asm, obj = os.path.join(tmp, 'w.s'), os.path.join(tmp, 'w.o')
    with open(asm, 'w') as f:
        f.write('.text\n' + ''.join(f'.long {w:#x}\n' for w in words))
    subprocess.run([cc, '-c', '-arch', 'arm64', '-o', obj, asm], check=True,
                   timeout=COMPILE_TIMEOUT_S)
    text = subprocess.run([tool, '-d', obj], capture_output=True, text=True,
                          timeout=COMPILE_TIMEOUT_S, check=True).stdout
    return [ln.strip() for ln in text.splitlines()
            if re.match(r'\s*[0-9a-f]+:', ln) and re.search(r'\b[xw]18\b', ln)]


def main() -> int:
    tool, cc = shutil.which('objdump'), shutil.which('clang')
    if sys.platform != 'darwin' or tool is None or cc is None:
        print('SKIP: needs macOS with clang and objdump')
        return 0
    bad = 0
    with tempfile.TemporaryDirectory(prefix='reserved_register_') as tmp:
        # `mov x18, #1`: the search itself has to find one.
        if not naming_x18([0xD2800032], tmp, tool, cc):
            print('FAIL  the search does not see x18 where it is')
            bad += 1
        for name, source in PROGRAMS.items():
            words = emitted_words(source, tmp)
            uses = naming_x18(words, tmp, tool, cc)
            if len(words) < 50 or uses:
                print(f'FAIL  {name}: {len(uses)} of {len(words)} instructions '
                      f'name x18: {uses[:3]}')
                bad += 1
            else:
                print(f'PASS  {name}: {len(words)} instructions, none names x18')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
