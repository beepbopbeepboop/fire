"""Regression test: a fresh operand of an f-string `!r` / `!a` conversion is freed.

`f"{s[1:4]!r}"` builds a slice temp, hands it to the repr, and the repr
result (a new string) is what the f-string keeps. The slice temp itself is
read once and never named again, so nothing released it: it leaked on every
evaluation, the same class as `repr(<fresh>)` (test_repr_frees_fresh_operand.py,
design (1) of the fresh-operand free census (commit history, 2026-12-08)).

The `!a` arm already freed its REPR temp; it did not free the operand that
the repr read. Both arms now release a fresh operand behind the repr through
`emit_infra.free_fresh_read_operand`, so a named operand (`t = s[1:4]`) keeps
its owner, and a value whose repr is the operand itself is never released
(the repr would then hand back a freed pointer).

Built on `gimple_codegen.compile_to_gimple(src)` for the shape assertions and
on `test_gimple.program_stdout_linked` for the runtime check.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple
from test_repr_frees_fresh_operand import (
    _lines, _temp_from, _free_indices, _assert_freed_once_after_read,
)


def _compile(src):
    return compile_to_gimple(src, do_imports=False)


def test_fstring_repr_of_slice_frees_the_slice_after_the_repr():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return f"{s[1:4]!r}"\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, tmp)


def test_fstring_ascii_of_slice_frees_the_slice_after_the_repr():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return f"{s[1:4]!a}"\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, tmp)


def test_fstring_repr_of_named_operand_is_not_freed():
    # A name owns its value: `t` is read by the repr and freed by nobody here.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    t = s[1:4]\n'
        '    return f"{t!r}"\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


def test_fstring_plain_interpolation_is_unchanged():
    # A plain `{s[1:4]}` is not a conversion: the str() passthrough is the
    # cat's to free (it already is), and this change must not add a second
    # free of the same temp.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return f"{s[1:4]}"\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert len(_free_indices(lines, tmp)) <= 1, "\n".join(lines)


def test_runtime_fstring_conversions_are_unchanged_by_the_free():
    # The freed operand is read by the repr before the free: the linked
    # program's text matches CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(f"{s[1:3]!r}")\n'
           '        total = total + len(f"{s.split(\'d\')!r}")\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # repr("bc") is 4 characters; repr(['abc', 'ef']) is 13.
    assert stdout.strip() == str(1000 * (4 + 13)), stdout
