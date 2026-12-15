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
`sorted(s)` is deliberately not pinned: it orders the NUL character after 'b'
(C0 80 compares bytewise above ASCII), where CPython orders codepoint 0 first
-- a compare-ordering divergence recorded in bugs/CODEGEN_nul_str_ordering.md,
not this arm.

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


def main() -> int:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        for name, text in (('index', INDEX_PROGRAM), ('iter', ITER_PROGRAM),
                           ('materialize', MATERIALIZE_PROGRAM)):
            if run_program(tmp, name, text):
                return 1
        print('PASS  iterating a NUL-bearing or multi-byte str yields one element per character')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
