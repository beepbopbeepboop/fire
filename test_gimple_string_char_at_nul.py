#!/usr/bin/env python3
"""Regression: iterating a str that holds a NUL (or any multi-byte character) yields
one element per CHARACTER on the compiled path, with no trailing phantom element.

GIR self-host worklist part 5 part 2 (2026-12-11): a `str` is UTF-8 with the
NUL carried as the two-byte modified-UTF-8 pair C0 80, so `"a\\x00b"` is four
bytes and three characters. The char*-typed loop emitters bounded the loop by
`mojo_strlen` (a BYTE count) while reading each element with the codepoint
accessor `mojo_char_at_str_cp`, so `for c in s` ran four times and the last
iteration bound `''`. The comprehension and enumerate forms indexed bytes
(`mojo_char_at_str`) and so split a multi-byte character into garbage bytes.

The wrapped-MojoStr index loop (`s[i]` with `len(s)`) was already correct and is
pinned by INDEX_PROGRAM so it cannot regress.

The materialize-as-list forms (`list(s)`, `tuple(s)`, `"".join(s)`)
reach a different emitter arm (`_materialize_as_list`'s char* arm in
`emit_infra.py`), which bounded its loop by `mojo_strlen` and read each element
with the byte accessor `mojo_char_at_str` -- the same byte/codepoint mismatch
the for-loop fix closed, one emitter over. MATERIALIZE_PROGRAM pins that arm
(2026-12-13): measured on the reference codegen before the fix, the generated
C for `list(t)` spelled `mojo_strlen` + `mojo_char_at_str`; after,
`mojo_str_codepoint_len` + `mojo_char_at_str_cp`, and no byte accessor remains.
The ORDERING program pins codepoint ordering for `<`, `<=`, `>`, `>=`, `min`,
`max`, `sorted` and `list.sort` over NUL-bearing strings: the NUL is stored as
the modified-UTF-8 pair C0 80, so a bytewise `strcmp` put it after every ASCII
byte instead of at codepoint 0 (the NUL-string ordering bug fixed by routing
relational and sort/min/max comparisons through mojo_str_cmp). It also runs
the same program through `fire.py run` (the interpreter), whose Python `str`
already orders by codepoint.

Run: `python3 test_gimple_string_char_at_nul.py`
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

from exec_budget import run_captured  # noqa: E402
from test_gimple_string_nul_literal import run_program  # noqa: E402

# The acceptance shape: a NUL-bearing string held in a MojoStr local (a slice of
# a concatenation), read by index in a while loop, with len, repr and ord of each
# element. Already correct on the reference codegen; pinned.
INDEX_PROGRAM = r'''
s = "x" + "a\x00b"
t = s[1:4]
n = len(t)
i = 0
while i < n:
    c = t[i]
    print(repr(c), ord(c), len(c))
    i += 1
print(t[-1], len(t))
'''

# The char*-typed iteration forms: a `for` loop, an enumerate, and a
# comprehension over a NUL-bearing string and over a multi-byte one. Each must
# yield exactly the characters CPython yields, in order, with no extra element.
ITER_PROGRAM = r'''
u = "a\x00b"
for c in u:
    print("for", repr(c))
s = "x" + "a\x00b"
t = s[1:4]
for c in t:
    print("slice", repr(c))
for i, c in enumerate(t):
    print("enum", i, repr(c))
print([c for c in t])
v = "é"
for c in v:
    print("multi", repr(c))
print([c for c in "a\x00é"])
w = "x" + "é" + "z"
w2 = w[1:]
for c in w2:
    print("tail", repr(c))
'''


# The materialize-as-list forms over a NUL-bearing and a multi-byte string:
# `list()`, `tuple()` and `str.join` all build their element list
# through `_materialize_as_list`'s char* arm, so each must yield one element
# per character.
MATERIALIZE_PROGRAM = r'''
t = "a\x00b"
print(list(t))
print(len(list(t)))
print(repr(list(t)))
u = "é\x00x"
print(list(u))
print(len(list(u)))
print(tuple(t))
print(repr("".join(t)))
print("".join(t) == t)
'''


# Ordering on strings holding a NUL: codepoint 0 sorts before every other
# character (and before a longer string sharing its prefix), not after ASCII
# because of the C0 80 pair. Covers the operators, the scalar and list
# min/max folds, sorted() (plus reverse and key), and list.sort() in place.
ORDERING_PROGRAM = r'''
u = "é\x00x"
print(repr(sorted(u)))
print("\x00" < "x")
print("\x00" > "x")
print("\x00" <= "")
print("" < "\x00")
print("a\x00" < "a\x00x")
print("a\x00" > "a")
print("é" > "\x00")
print("\x00" > "\u007f")
print(repr(min("\x00", "x")))
print(repr(max("\x00", "x")))
print(repr(min("é", "\x00")))
print(repr(max("é", "\x00")))
print(repr(min("\x00xé")))
print(repr(max("\x00xé")))
a = ["x", "\x00", "é"]
print(repr(sorted(a)))
print(repr(sorted(a, reverse=True)))
b = ["x", "\x00", "é"]
b.sort()
print(repr(b))
print(repr(min(["x", "\x00", "é"])))
print(repr(max(["x", "\x00", "é"])))
print(repr(sorted(a, key=lambda s: s)))
'''


def main() -> int:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        for name, text in (('index', INDEX_PROGRAM), ('iter', ITER_PROGRAM),
                           ('materialize', MATERIALIZE_PROGRAM),
                           ('ordering', ORDERING_PROGRAM)):
            if run_program(tmp, name, text):
                return 1
        # The interpreter path: fire.py run over the same ordering program.
        osrc = os.path.join(tmp, 'ordering.py')
        ref = run_captured([sys.executable, '-I', osrc], text=False)
        interp = run_captured([sys.executable, os.path.join(HERE, 'fire.py'), 'run', osrc],
                              cwd=HERE, text=False)
        if interp.returncode != 0 or interp.stdout != ref.stdout:
            print(f'FAIL  test_gimple_string_char_at_nul[ordering-interp]  '
                  f'`fire.py run` differs from CPython:\n'
                  f'  cpython: {ref.stdout!r}\n  run:     {interp.stdout!r}\n'
                  f'  stderr:  {interp.stderr[-500:]!r}')
            return 1
        print('PASS  iterating and ordering a NUL-bearing or multi-byte str matches CPython '
              'on the compiled and interpreted paths')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
