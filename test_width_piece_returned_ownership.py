"""Regression test: a lone width `%`-piece returned as a value hands its buffer to the caller.

`"%5s" % x` renders into a malloc'd buffer that is the whole value of the
expression. Two consumers can take it:

- a function RETURNS it: the buffer is the result, so the callee must not free
  it (a free there hands back a dangling pointer) and the caller owns it;
- a call CONSUMES it (`print(...)`): the consumer reads it and the buffer is
  released exactly once, after the read.

Design (1) of `bugs/hard/gate-native-dumpfull.md` (part 5). The width forms
register their buffer as fresh (`emit_resolve._format_percent_spec`), so the
callee-side free is decided by the cat/return path and the caller-side free by
the print consumer. This file pins both halves together, plus the let-bound
caller shape and a linked 1000-iteration run.

Built on `gimple_codegen.compile_to_gimple(src)` for the shape assertions and on
`test_gimple.program_stdout_linked` for the runtime check.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple
from test_repr_frees_fresh_operand import (
    _lines, _temp_from, _free_indices, _assert_freed_once_after_read,
)
from test_print_frees_fresh_temp import _assert_freed_after_print


def _compile(src):
    return compile_to_gimple(src, do_imports=False)


def _function_body(lines, name):
    """The lines of the C definition of user function `name` (`name_<hash> (...)`)."""
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^char \* %s_\w+ \(" % re.escape(name), line) \
                and i + 1 < len(lines) and lines[i + 1] == "{":
            start = i
            break
    assert start is not None, "no definition of %s in:\n%s" % (name, "\n".join(lines))
    end = start
    while lines[end] != "}":
        end += 1
    return lines[start:end + 1]


def _buffer_of(body):
    """The malloc'd buffer the width piece is sprintf'd into (`sprintf (buf, ...)`)."""
    for line in body:
        s = line.strip()
        if s.startswith("sprintf (") and "," in s:
            return s[len("sprintf ("):].split(",", 1)[0].strip()
    raise AssertionError("no sprintf in:\n%s" % "\n".join(body))


def test_returned_width_piece_is_not_freed_by_the_callee():
    # The callee returns the buffer itself; freeing it before the return
    # would hand the caller a dangling pointer.
    lines = _lines(_compile(
        'def f(x: str) -> str:\n'
        '    return "%5s" % x\n'))
    body = _function_body(lines, "f")
    buf = _buffer_of(body)
    assert _free_indices(body, buf) == [], "\n".join(body)
    assert any(l.strip() == "return %s;" % buf for l in body), "\n".join(body)


def test_returned_width_piece_with_a_literal_suffix_is_freed_only_by_the_cat():
    # `"%5s|" % x` routes the buffer through the cat, which copies it. The cat
    # is the buffer's only consumer, so the buffer is freed once after it, and
    # what the function returns is the cat's own fresh result (not the buffer).
    lines = _lines(_compile(
        'def f(x: str) -> str:\n'
        '    return "%5s|" % x\n'))
    body = _function_body(lines, "f")
    buf = _buffer_of(body)
    _assert_freed_once_after_read(body, buf)
    returned = [l.strip() for l in body if l.strip().startswith("return ")]
    assert returned and returned[0] != "return %s;" % buf, "\n".join(body)


def test_printed_width_piece_is_freed_once_after_the_print():
    # The print consumes a lone width piece and releases it -- the same
    # ownership the caller of a returned piece takes on, released once.
    lines = _lines(_compile(
        'def main():\n'
        '    s = "a"\n'
        '    print("%5s" % s)\n'))
    buf = _buffer_of(lines)
    _assert_freed_after_print(lines, buf)


def test_caller_of_a_returned_width_piece_frees_it_once_after_the_print():
    # The caller takes ownership of the returned buffer and its print is the
    # single consumer: one free, after the print.
    lines = _lines(_compile(
        'def f(x: str) -> str:\n'
        '    return "%5s" % x\n'
        '\n'
        'def main():\n'
        '    print(f("a"))\n'))
    # The caller's temp is whatever `f_<hash> (...)` returns into.
    caller = _temp_from(lines, _callee_name(lines, "f"))
    _assert_freed_after_print(lines, caller)


def test_let_bound_caller_of_a_returned_width_piece_frees_it_once():
    # `t = f(...)` is a name that outlives the statement: the local's cleanup
    # owns the buffer, and it is freed exactly once after the print.
    lines = _lines(_compile(
        'def f(x: str) -> str:\n'
        '    return "%5s" % x\n'
        '\n'
        'def main():\n'
        '    t = f("a")\n'
        '    print(t)\n'))
    # The call's result lands in the name `t` (`t = _t2`), whose cleanup frees it.
    _assert_freed_once_after_read(lines, "t")


def _callee_name(lines, name):
    """The mangled C name of the user function `name` (`name_<hash>`)."""
    pat = re.compile(r"^char \* (%s_\w+) \(" % re.escape(name))
    for line in lines:
        m = pat.match(line)
        if m:
            return m.group(1)
    raise AssertionError("no definition of %s in:\n%s" % (name, "\n".join(lines)))


def test_runtime_returned_width_piece_loop_has_no_double_free():
    # 1000 calls to a function that returns a width piece, each printed by the
    # caller; plus a direct width-piece print. A double free or a
    # use-after-free would abort the run or print a wrong line.
    from test_gimple import program_stdout_linked
    src = ('def f(x: str) -> str:\n'
           '    return "%5s|" % x\n'
           '\n'
           'def main():\n'
           '    for i in range(1000):\n'
           '        print(f("a"))\n'
           '    print("%5s" % "b")\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    expect = "    a|\n" * 1000 + "    b\n"
    assert stdout == expect, stdout[-200:]


if __name__ == "__main__":
    test_returned_width_piece_is_not_freed_by_the_callee()
    test_returned_width_piece_with_a_literal_suffix_is_freed_only_by_the_cat()
    test_printed_width_piece_is_freed_once_after_the_print()
    test_caller_of_a_returned_width_piece_frees_it_once_after_the_print()
    test_let_bound_caller_of_a_returned_width_piece_frees_it_once()
    test_runtime_returned_width_piece_loop_has_no_double_free()
    print("PASS")
