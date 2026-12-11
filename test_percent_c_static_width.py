"""Regression test: `%c` with a STATIC width applies the width.

`"%5c" % 72` must print `    H` (CPython does). Before the fix the `%c` arm of
`emit_resolve._format_percent_spec` routed through `_sprintf_n` only when
`width_ints` (the `*`/`.*` operands) was non-empty; a static width like `5`
lives in the spec text, not in `width_ints`, so both the str-operand path
(`return ev`) and the int-operand path (`mojo_char_to_str`) dropped it.

The fix sends every `%c` spec that is not the bare `%c` through `_sprintf_n`,
with the width in the format text -- the same shape `%s`/`%r` already use.
The bare `%c` keeps its paths: a char_to_str static-table pointer must never be
freed, and that is still true because it is not reached for a width form.

Built on `gimple_codegen.compile_to_gimple(src)` for the shape assertion and on
`test_gimple.program_stdout_linked` for the runtime check.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple
from test_repr_frees_fresh_operand import _lines


def _compile(src):
    return compile_to_gimple(src, do_imports=False)


def _sprintf_formats(lines):
    """The C format string of every `sprintf (<buf>, <fmt>, ...)`.

    The format is a `static char * _slit_N = "...";` literal copied into a
    temp (`_t4 = _slit_N;`) before the call, so resolve both hops."""
    literals = {}
    alias = {}
    lit_pat = re.compile(r'static char \* (\w+) = "([^"]*)";')
    assign_pat = re.compile(r'\s*(\w+) = (\w+);')
    sprintf_pat = re.compile(r'\bsprintf \(\w+, (\w+),')
    calls = []
    for line in lines:
        m = lit_pat.search(line)
        if m:
            literals[m.group(1)] = m.group(2)
            continue
        m = assign_pat.match(line)
        if m:
            alias[m.group(1)] = m.group(2)
        m = sprintf_pat.search(line)
        if m:
            calls.append(m.group(1))
    out = []
    for name in calls:
        seen = 0
        while name in alias and seen < 8:
            name = alias[name]
            seen += 1
        out.append(literals.get(name, name))
    return out


def test_static_width_int_code_renders_through_sprintf():
    # `%5c` on an int code: the width must ride in a sprintf format, not be
    # dropped by the bare `mojo_char_to_str` path.
    lines = _lines(_compile(
        'def f(n: int) -> str:\n'
        '    return "%5c" % n\n'))
    fmts = _sprintf_formats(lines)
    assert "%5c" in fmts, "\n".join(lines)
    assert not any("mojo_char_to_str" in line for line in lines), "\n".join(lines)


def test_static_width_str_operand_renders_through_sprintf():
    # `%5c` on a one-character str: the operand is rendered as text, so the
    # width spec becomes `%5s` in the sprintf format.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%5c" % s\n'))
    fmts = _sprintf_formats(lines)
    assert "%5s" in fmts, "\n".join(lines)


def test_bare_percent_c_keeps_char_to_str_path():
    # No width: the existing static-table path is unchanged (no sprintf).
    lines = _lines(_compile(
        'def f(n: int) -> str:\n'
        '    return "%c" % n\n'))
    assert any("mojo_char_to_str" in line for line in lines), "\n".join(lines)
    assert _sprintf_formats(lines) == [], "\n".join(lines)


def test_runtime_static_width_percent_c_matches_cpython():
    # CPython: "%5c" % 72 -> "    H"; "%5c" % "i" -> "    i". Lengths are 5,
    # and a 1000-iteration loop checks the render is stable as well as right.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len("%5c" % 72) + len("%5c" % "i")\n'
           '    print(total)\n'
           '    print("[%5c]" % 72)\n'
           '    print("[%5c]" % "i")\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.splitlines() == [str(1000 * 10), "[    H]", "[    i]"], stdout
