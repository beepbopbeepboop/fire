"""Regression test: a fresh iterable operand of `str.join` is freed.

`",".join(s[1:4].split(","))` and `",".join(s.split(","))` each build a list
temp for ONE join call. `mojo_str_join` copies the element text into a new
buffer and keeps neither the list nor its strings, but the list temp was never
released: it leaked on every evaluation -- the containers-and-strings live set
of the 2026-12-08c census (the fresh-operand free census (commit history, 2026-12-08),
design (1), consumer class `",".join(<fresh list>)`).

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses, so a named iterable
(`t = s.split(","); ",".join(t)`) keeps its owner, and the free lands after the
join call that reads the operand.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that the freed operands are read correctly across a loop.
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


def _temp_from(lines, producer):
    """The (first) temp assigned from `producer (...)`."""
    pat = re.compile(r"\s*(\w+) = %s \(" % re.escape(producer))
    for line in lines:
        m = pat.match(line)
        if m:
            return m.group(1)
    raise AssertionError("no temp from %s in:\n%s" % (producer, "\n".join(lines)))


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


def test_join_of_split_frees_its_owned_strings_after_the_join():
    # A split result owns its strings: the free must be the owned-strings
    # free, or the pieces leak under a plain list free.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return ",".join(s.split(";"))\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free_owned_strs")


def test_join_of_slice_split_frees_the_split_after_the_join():
    # The iterable is itself a call on a fresh slice: the split result is
    # the fresh operand, the slice is consumed by the split and not by join.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return ",".join(s[1:5].split(";"))\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free_owned_strs")


def test_join_of_display_frees_it_after_the_join():
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return ",".join(["a", "b"])\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_join_of_named_iterable_is_not_freed():
    # A name owns its value: `t` is read by the join and freed by nobody here.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    t = s.split(";")\n'
        '    return ",".join(t)\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)


def test_runtime_join_reads_are_unchanged_by_the_free():
    # The freed operand is read by the join before the free: the linked
    # program's joined text matches CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abc;def;ghi"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(",".join(s.split(";")))\n'
           '        total = total + len(",".join(s[0:7].split(";")))\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # "abc,def,ghi" is 11 characters; "abc,def" is 7.
    assert stdout.strip() == str(1000 * (11 + 7)), stdout
