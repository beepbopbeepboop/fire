"""Regression test: a fresh operand of a `%`-format string is freed.

`"%s!" % s[1:4]` lowers each `%s` to the operand's own string and joins the
pieces with `mojo_str_cat`. The concatenation copies its operands and keeps
neither, so a slice temp that only the format read was dead the moment the
cat returned -- but nothing released it, and it leaked on every evaluation.
That is the same class as the `+` operator's fresh operands (which
`_emit_str_cat` already frees) and the f-string parts (test_gimple's
f-string cat), design (1) of the fresh-operand free census (commit history, 2026-12-08).

The `%` lowering (`emit_exprs._lower_percent_format`) now hands each piece's
freshness to `_emit_str_cat`, using the same predicate every other consumer
uses (`emit_infra.is_fresh_container_operand`), so a named operand keeps its
owner, a borrowed list element (`s.split(",")[0]`) is never freed, and a
piece that is not the operand's own value (an `%d` conversion) is left alone.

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


def _temps_from(lines, producer):
    """Every temp assigned from `producer (...)`, in source order."""
    pat = re.compile(r"\s*(\w+) = %s \(" % re.escape(producer))
    out = []
    for line in lines:
        m = pat.match(line)
        if m:
            out.append(m.group(1))
    return out


def test_percent_single_slice_frees_the_slice_after_the_cat():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%s!" % s[1:4]\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, tmp)


def test_percent_tuple_of_slices_frees_each_slice_once():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%s-%s" % (s[0:2], s[1:4])\n'))
    temps = _temps_from(lines, "mojo_cstr_slice_cp")
    assert len(temps) == 2, "\n".join(lines)
    for tmp in temps:
        _assert_freed_once_after_read(lines, tmp)


def test_percent_named_operand_is_not_freed():
    # A name owns its value: `t` is read by the format and freed by nobody here.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    t = s[1:4]\n'
        '    return "%s!" % t\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


def test_percent_borrowed_list_element_is_not_freed():
    # `s.split(",")[0]` is an element the list owns; freeing it here would
    # be a use-after-free of the list's string.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%s!" % s.split(",")[0]\n'))
    elem = _temp_from(lines, "mojo_list_get_str_checked")
    assert _free_indices(lines, elem) == [], "\n".join(lines)


def test_runtime_percent_format_is_unchanged_by_the_free():
    # The freed operands are read by the cat before the free: the linked
    # program's text matches CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len("%s-%s" % (s[1:3], s[3:5]))\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # "bc" + "-" + "de" is 5 characters.
    assert stdout.strip() == str(1000 * 5), stdout


def _sprintf_buffers(lines):
    """Every buffer a `sprintf (<buf>, ...)` writes, in source order."""
    pat = re.compile(r"\bsprintf \((\w+),")
    out = []
    for line in lines:
        m = pat.search(line)
        if m:
            out.append(m.group(1))
    return out


def test_percent_d_piece_frees_its_buffer_after_the_cat():
    # `%d` renders into a malloc'd buffer that the cat copies and keeps
    # nothing of. The operand is a NAMED int, so the buffer -- not the
    # operand -- is what must be released: before this, nothing freed it
    # and every evaluation leaked a 256-byte block.
    lines = _lines(_compile(
        'def f(n: int) -> str:\n'
        '    return "%d!" % n\n'))
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    _assert_freed_once_after_read(lines, bufs[0])


def test_percent_d_and_slice_pieces_both_free_after_the_cat():
    lines = _lines(_compile(
        'def f(s: str, n: int) -> str:\n'
        '    return "%s%d" % (s[1:4], n)\n'))
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    _assert_freed_once_after_read(lines, bufs[0])
    slice_tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, slice_tmp)


def test_percent_single_d_piece_is_returned_not_freed():
    # One piece has no cat: the buffer is the result, handed to the caller
    # as it always was. Freeing it here would hand back a dangling pointer.
    lines = _lines(_compile(
        'def f(n: int) -> str:\n'
        '    return "%d" % n\n'))
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    assert _free_indices(lines, bufs[0]) == [], "\n".join(lines)


def test_runtime_percent_d_is_unchanged_by_the_free():
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len("%d-%s" % (i, s[1:3]))\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # Each line is the digits of i, then "-bc": 3 chars of "-bc" plus the digits.
    expected = sum(len(str(i)) + len("-bc") for i in range(1000))
    assert stdout.strip() == str(expected), stdout


# --- the width/precision forms (Status 2026-12-10f) -------------------------
#
# A spec with a width/precision renders through `_sprintf_n`, which mallocs a
# 256-byte buffer per spec: that buffer is the piece (the same class as the
# `%d`-family piece above), and the operand/render the spec's stringify or
# repr read is dead behind it. A bare `%r` (and a `%s` of a fresh container)
# leaks the operand the read consumed even without a width. All of these now
# free; the pins below are the leak shapes first measured with
# `compile_to_gimple` on each snippet.


def test_percent_width_s_frees_its_buffer_and_the_operand_it_read():
    # `%5s` renders the slice into a malloc'd buffer through sprintf: the
    # buffer is the piece the cat copies and keeps nothing of, and the slice
    # is dead once the render read it. Both leaked.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%5s!" % s[1:4]\n'))
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    _assert_freed_once_after_read(lines, bufs[0])
    slice_tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, slice_tmp)


def test_percent_width_r_frees_the_buffer_the_repr_and_the_operand():
    # `%5r` renders the repr into a buffer: the buffer is the piece, the repr
    # result is dead once the sprintf copied it, and the slice is dead once
    # the repr read it. All three leaked.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%5r!" % s[1:4]\n'))
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    _assert_freed_once_after_read(lines, bufs[0])
    repr_tmp = _temp_from(lines, "mojo_repr_str_or_none")
    _assert_freed_once_after_read(lines, repr_tmp)
    slice_tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, slice_tmp)


def test_percent_plain_r_frees_the_operand_the_repr_read():
    # The repr result is the piece (the cat frees it, as before), but the
    # slice the repr read kept nothing and leaked behind it -- the same free
    # the `repr()` builtin's arm makes (test_repr_frees_fresh_operand.py).
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%r!" % s[1:4]\n'))
    slice_tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, slice_tmp)
    repr_tmp = _temp_from(lines, "mojo_repr_str_or_none")
    _assert_freed_once_after_read(lines, repr_tmp)


def test_percent_width_s_of_a_fresh_list_frees_list_and_render():
    # The stringify walker reads the list and keeps nothing; its result is
    # dead once the sprintf copied it; the buffer is the piece.
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return "%5s!" % [1, 2]\n'))
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    _assert_freed_once_after_read(lines, bufs[0])
    render_tmp = _temp_from(lines, "mojo_repr_list_ints")
    _assert_freed_once_after_read(lines, render_tmp)
    list_tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, list_tmp, fn="mojo_list_free")


def test_percent_plain_s_of_a_fresh_list_frees_the_list():
    # The piece is the walker's string (the cat frees it, as before); the
    # list the walker read kept nothing and leaked behind it.
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return "%s!" % [1, 2]\n'))
    list_tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, list_tmp, fn="mojo_list_free")
    render_tmp = _temp_from(lines, "mojo_repr_list_ints")
    _assert_freed_once_after_read(lines, render_tmp)


def test_percent_width_named_operand_keeps_its_owner_and_frees_the_buffer():
    # The buffer is fresh whatever the operand is; the NAME is not a temp --
    # its one free is the local's own cleanup, and no second free appears.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    t = s[1:4]\n'
        '    return "%5s!" % t\n'))
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    _assert_freed_once_after_read(lines, bufs[0])
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


def test_percent_width_borrowed_element_is_not_freed():
    # `s.split(",")[0]` is an element the list owns; freeing it here would
    # be a use-after-free of the list's string. The buffer still frees.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%5s!" % s.split(",")[0]\n'))
    elem = _temp_from(lines, "mojo_list_get_str_checked")
    assert _free_indices(lines, elem) == [], "\n".join(lines)
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    _assert_freed_once_after_read(lines, bufs[0])


def test_percent_star_c_frees_its_buffer():
    # `%*c` renders the code through the UTF-8/code-point runtime helper into
    # a fresh malloc'd buffer; the cat copies it and keeps nothing. (The
    # operand is an int: nothing else to free. Width specs like `%5c` and
    # `%*c` all take this path now, not C sprintf.)
    lines = _lines(_compile(
        'def f(w: int, n: int) -> str:\n'
        '    return "%*c!" % (w, n)\n'))
    assert _sprintf_buffers(lines) == [], "\n".join(lines)
    buf = _temp_from(lines, "mojo_percent_c_word")
    _assert_freed_once_after_read(lines, buf)


def test_runtime_percent_width_is_unchanged_by_the_free():
    # Every freed buffer/operand/render is read before its free: the linked
    # program's text matches CPython's across a 1000-iteration loop (a
    # double free would abort the run, a wrong value would print wrong).
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len("%5s-%5r" % (s[1:3], s[3:5]))\n'
           '        total = total + len("%*c" % (3, 72))\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # "   bc" (5) + "-" (1) + " 'ef'" (5) = 11, plus "  H" (3) = 14 per loop.
    assert stdout.strip() == str(1000 * 14), stdout


def test_percent_lone_d_piece_printed_is_freed_after_print():
    # `print("%d" % n)`: the sprintf buffer is the whole value and its only
    # consumer is the print. Nothing released it before, so every evaluation
    # leaked a 256-byte block. The buffer is registered fresh at the render,
    # so the print (like the lone `%5s` piece) releases it after reading it.
    from test_print_frees_fresh_temp import _assert_freed_after_print
    lines = _lines(_compile(
        'def main():\n'
        '    n = 5\n'
        '    print("%d" % n)\n'))
    bufs = _sprintf_buffers(lines)
    assert len(bufs) == 1, "\n".join(lines)
    _assert_freed_after_print(lines, bufs[0])


def test_runtime_lone_percent_d_print_loop_is_unchanged_by_the_free():
    # 1000 prints of a lone `%d` piece and of a lone `%f` piece: each buffer
    # is freed once, after its print. A double or early free would abort the
    # run or print a wrong value.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    for i in range(1000):\n'
           '        print("%d" % i)\n'
           '    print("%.2f" % 2.5)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    expect = "".join("%d\n" % i for i in range(1000)) + "2.50\n"
    assert stdout == expect, stdout[-200:]
