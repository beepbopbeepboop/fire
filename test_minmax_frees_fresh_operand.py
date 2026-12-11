"""Regression test: a fresh list operand of `min` / `max` is freed after the scan.

`max([3, 1, 2])` builds a list temp for ONE max call. `mojo_max` / `mojo_min`
(and the `_double` variant) read the slots and answer an ELEMENT of the
operand. For an int or double list that element is a VALUE copied out of the
slot, so nothing references the operand once the call has returned: the temp
was never released and leaked on every evaluation -- the containers live set of
the 2026-12-08c census (`bugs/hard/gate-native-dumpfull.md`, design (1),
consumer class `min(<fresh list>)` / `max(<fresh list>)`).

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses, so a named operand
(`t = [3, 1, 2]; max(t)`) keeps its owner. A list whose elements are POINTERS
(a str or container element: the winner aliases storage the slots reference)
is left alone, and so is a list that OWNS its strings (`_owned_str_elem_vals`,
a split result): the answer is one of those owned strings, and an owned-strings
free of the operand would dangle it. `min("b,a".split(","))` therefore keeps
its operand, as it did before this change.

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


def test_max_of_display_frees_it_after_the_scan():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return max([3, 1, 2])\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_min_of_display_frees_it_after_the_scan():
    lines = _lines(_compile(
        'def f() -> float:\n'
        '    return min([3.5, 1.5, 2.0])\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_max_of_named_list_is_not_freed():
    # A name owns its value: `t` is read by the scan and freed by nobody here.
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    t = [3, 1, 2]\n'
        '    return max(t)\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)


def test_min_of_owned_strings_is_not_freed():
    # The split result OWNS its strings, and the winner is one of them: an
    # owned-strings free of the operand would dangle the returned string. The
    # operand is left alone (the shell leaks, as before).
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return min("b,a".split(","))\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)
    assert _free_indices(lines, tmp, fn="mojo_list_free") == [], "\n".join(lines)


def test_runtime_minmax_reads_are_unchanged_by_the_free():
    # The freed operand is read by the scan before the free: the linked
    # program's output matches CPython across a loop, and the owned-strings
    # operand still answers its winner.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + max([i, 1, 2])\n'
           '        total = total + min([5, 4])\n'
           '    print(total)\n'
           '    print(min("b,a".split(",")))\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # max([i, 1, 2]) is max(i, 2); min([5, 4]) is 4 on every iteration.
    expected = sum(max(i, 2) for i in range(1000)) + 4 * 1000
    lines = stdout.strip().splitlines()
    assert lines == [str(expected), "a"], stdout
