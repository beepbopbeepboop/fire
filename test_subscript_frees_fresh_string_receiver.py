"""Regression test: a fresh string receiver of a character subscript is freed.

`s.upper()[1]`, `s[1:4][0]` and `s.replace("a", "b")[-1]` each build a string
temp that exists only to be indexed. `mojo_char_at_str_cp` reads its receiver
and never returns it (its result is a new one-character string or a static
table entry), so the receiver temp was leaked on every evaluation -- the
containers-and-strings live set of the 2026-12-08c census
(the fresh-operand free census (commit history, 2026-12-08), design (1)).

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses: a named receiver
(`t = s.upper(); t[1]`) keeps its owner, and the free lands after the
character read that consumes it.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that the freed receivers are read correctly across a loop.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple
from test_slice_frees_fresh_receiver import (
    _assert_freed_once_after_read,
    _free_indices,
    _lines,
)


def _compile(src):
    return compile_to_gimple(src, do_imports=False)


def _char_at_receivers(lines):
    """The receiver temp of each `mojo_char_at_str_cp (recv, ...)` call, in order."""
    pat = re.compile(r"= mojo_char_at_str_cp \((?:mojo_str_data\()?(\w+)\)?,")
    out = []
    for line in lines:
        m = pat.search(line)
        if m:
            out.append(m.group(1))
    assert out, "no mojo_char_at_str_cp in:\n%s" % "\n".join(lines)
    return out


def test_char_of_upper_frees_the_receiver_after_the_read():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s.upper()[1]\n'))
    (recv,) = _char_at_receivers(lines)
    _assert_freed_once_after_read(lines, recv)


def test_char_of_slice_frees_the_inner_slice_after_the_read():
    # The slice result is a fresh receiver that only the character read uses.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s[1:4][0]\n'))
    (recv,) = _char_at_receivers(lines)
    _assert_freed_once_after_read(lines, recv)


def test_char_of_named_receiver_is_not_freed_by_the_subscript():
    # A name owns its value: the subscript must not free `t` itself. Its one
    # free is the local's own cleanup, so a second free here is a double free.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    t = s.upper()\n'
        '    return t[1]\n'))
    (recv,) = _char_at_receivers(lines)
    assert len(_free_indices(lines, recv)) == 1, "\n".join(lines)


def test_runtime_char_reads_are_unchanged_by_the_free():
    # The freed receivers are read by the character read before the free: the
    # linked program's characters match CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    hits = 0\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        if s.upper()[1] == "B":\n'
           '            hits = hits + 1\n'
           '        total = total + len(s[1:4][i % 3])\n'
           '        total = total + len(s.replace("a", "b")[-1])\n'
           '    print(hits)\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # One "B" per iteration; a one-character read is 1 per iteration on each
    # of the two sides.
    assert stdout.split() == [str(1000), str(2000)], stdout
