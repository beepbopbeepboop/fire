"""Regression test: a fresh slice argument to a builtin `str` method is freed.

`s.replace("a", s[1:2])`, `s.find(s[1:3])`, `s.startswith(s[1:2])` and
`s.split(s[1:2])` each build a string temp that exists only to be passed
to the method. The runtime helpers read that argument and keep nothing (the
replace helpers copy into a new buffer, find/startswith compare, split copies
each field), so the temp was leaked on every evaluation -- the containers-and-
strings live set of the 2026-12-08c census (`bugs/hard/gate-native-dumpfull.md`,
design (1)).

The free goes through `emit_methods._free_fresh_str_arg`, which calls
`emit_infra.free_fresh_read_operand` for `char *` arguments only, so the same
fresh-operand guard every other read-and-discard consumer uses applies: a
named argument (`t = s[1:2]; s.find(t)`) keeps its owner and is freed once by
the local's own cleanup, and the free lands after the runtime call that reads
it.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that the freed arguments are read correctly across a loop.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple


def _compile(src):
    return compile_to_gimple(src, do_imports=False)


def _lines(c):
    return c.splitlines()


def _slice_results(lines):
    """The result temp of each `mojo_cstr_slice_cp` slice call, in order."""
    pat = re.compile(r"(\w+) = mojo_cstr_slice_cp \(")
    out = []
    for line in lines:
        m = pat.search(line)
        if m:
            out.append(m.group(1))
    assert out, "no mojo_cstr_slice_cp in:\n%s" % "\n".join(lines)
    return out


def _free_indices(lines, temp, fn="free"):
    pat = re.compile(r"\b%s \(%s\);" % (re.escape(fn), re.escape(temp)))
    return [i for i, line in enumerate(lines) if pat.search(line)]


def _last_read_index(lines, temp):
    """The last line that mentions `temp` other than a free of it."""
    pat = re.compile(r"\b%s\b" % re.escape(temp))
    hits = [i for i, line in enumerate(lines)
            if pat.search(line) and not re.search(r"\w*free\w* \(%s\);" % re.escape(temp), line)]
    assert hits, "no read of %s in:\n%s" % (temp, "\n".join(lines))
    return hits[-1]


def _assert_freed_once_after_read(lines, temp, fn="free"):
    frees = _free_indices(lines, temp, fn)
    assert len(frees) == 1, (
        "%s (%s) must appear exactly once, found %s:\n%s"
        % (fn, temp, frees, "\n".join(lines)))
    read = _last_read_index(lines, temp)
    assert frees[0] > read, (
        "%s (%s) at line %d precedes the read at line %d:\n%s"
        % (fn, temp, frees[0], read, "\n".join(lines)))


def _fresh_arg_temp(lines):
    """The one fresh slice temp of a single-slice function."""
    (tmp,) = _slice_results(lines)
    return tmp


def test_replace_frees_a_fresh_replacement_after_the_call():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s.replace("a", s[1:2])\n'))
    tmp = _fresh_arg_temp(lines)
    _assert_freed_once_after_read(lines, tmp)


def test_replace_frees_a_fresh_old_string_after_the_call():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s.replace(s[1:2], "b")\n'))
    tmp = _fresh_arg_temp(lines)
    _assert_freed_once_after_read(lines, tmp)


def test_replace_with_count_frees_a_fresh_argument_after_the_call():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s.replace("a", s[1:2], 1)\n'))
    tmp = _fresh_arg_temp(lines)
    _assert_freed_once_after_read(lines, tmp)


def test_find_frees_a_fresh_needle_after_the_call():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return s.find(s[1:3])\n'))
    tmp = _fresh_arg_temp(lines)
    _assert_freed_once_after_read(lines, tmp)


def test_startswith_frees_a_fresh_prefix_after_the_call():
    lines = _lines(_compile(
        'def f(s: str) -> bool:\n'
        '    return s.startswith(s[1:2])\n'))
    tmp = _fresh_arg_temp(lines)
    _assert_freed_once_after_read(lines, tmp)


def test_split_frees_a_fresh_separator_after_the_call():
    lines = _lines(_compile(
        'def f(s: str) -> list[str]:\n'
        '    return s.split(s[1:2])\n'))
    tmp = _fresh_arg_temp(lines)
    _assert_freed_once_after_read(lines, tmp)


def test_split_frees_a_fresh_keyword_separator_after_the_call():
    lines = _lines(_compile(
        'def f(s: str) -> list[str]:\n'
        '    return s.split(sep=s[1:2])\n'))
    tmp = _fresh_arg_temp(lines)
    _assert_freed_once_after_read(lines, tmp)


def test_named_argument_is_not_freed_by_the_method():
    # A name owns its value: the method must not free `t` itself. At most one
    # free of `t` may appear (its own cleanup, if the function emits one), and
    # any free must land after the `find` that reads it. A second free here is
    # the double free this guards against.
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    t = s.upper()\n'
        '    return s.find(t)\n'))
    frees = _free_indices(lines, "t")
    assert len(frees) <= 1, "\n".join(lines)
    if frees:
        assert frees[0] > _last_read_index(lines, "t"), "\n".join(lines)


def test_runtime_method_results_are_unchanged_by_the_free():
    # The freed arguments are read by the method before the free: the linked
    # program's results match CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + s.find(s[1:3])\n'
           '        if s.startswith(s[0:2]):\n'
           '            total = total + 1\n'
           '        total = total + len(s.split(s[2:3]))\n'
           '        total = total + len(s.replace(s[1:2], "XY"))\n'
           '        total = total + len(s.replace("a", s[1:2]))\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # Per iteration: find -> 1, startswith -> 1, split on "c" -> 2 fields,
    # "aXYcdef" -> 7, "bbcdef" -> 6. CPython gives the same 17 per iteration.
    assert stdout.strip() == str(1000 * (1 + 1 + 2 + 7 + 6)), stdout


if __name__ == "__main__":
    test_replace_frees_a_fresh_replacement_after_the_call()
    test_replace_frees_a_fresh_old_string_after_the_call()
    test_replace_with_count_frees_a_fresh_argument_after_the_call()
    test_find_frees_a_fresh_needle_after_the_call()
    test_startswith_frees_a_fresh_prefix_after_the_call()
    test_split_frees_a_fresh_separator_after_the_call()
    test_split_frees_a_fresh_keyword_separator_after_the_call()
    test_named_argument_is_not_freed_by_the_method()
    test_runtime_method_results_are_unchanged_by_the_free()
    print("ok")
