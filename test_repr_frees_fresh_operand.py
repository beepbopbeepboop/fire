"""Regression test: a fresh operand of the `repr()` builtin is freed.

`repr(s[1:4])`, `repr(s.split(","))` and `repr([1, 2])` each build a string
or container temp for ONE repr call. The repr reads its operand and keeps
nothing of it (the result is a new string), but the operand temp was never
released: it leaked on every evaluation -- the containers-and-strings live
set of the 2026-12-08c census (the fresh-operand free census (commit history, 2026-12-08),
design (1)).

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses, so a named operand
(`t = s[1:4]; repr(t)`) keeps its owner, and the free lands after the repr
call that reads the operand.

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


def test_repr_of_slice_frees_the_slice_after_the_repr():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return repr(s[1:4])\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, tmp)


def test_repr_of_split_frees_its_owned_strings_after_the_repr():
    # A split result owns its strings: the free must be the owned-strings
    # free, or the pieces leak under a plain list free.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return repr(s.split(","))\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free_owned_strs")


def test_repr_of_display_frees_it_after_the_repr():
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return repr([1, 2])\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_repr_of_named_operand_is_not_freed():
    # A name owns its value: `t` is read by the repr and freed by nobody here.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    t = s[1:4]\n'
        '    return repr(t)\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


def test_repr_of_a_string_literal_is_unchanged():
    # A literal is never fresh: no free is emitted for it.
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return repr("abc")\n'))
    assert not any(re.search(r"\bfree\w* \(", line) for line in lines), "\n".join(lines)


def test_runtime_repr_reads_are_unchanged_by_the_free():
    # The freed operand is read by the repr before the free: the linked
    # program's repr text matches CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(repr(s[1:3]))\n'
           '        total = total + len(repr(s.split("d")))\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # repr("bc") is 4 characters; repr(['abc', 'ef']) is 13.
    assert stdout.strip() == str(1000 * (4 + 13)), stdout
