"""Regression test: a fresh list operand of `sorted` is freed after the sort.

`sorted([3, 1, 2])` and `sorted(s[1:5].split(","))` build a list temp for ONE
sorted call. Every sorter the keyless lowering can pick (`mojo_sorted_kind`,
`mojo_list_sorted_str`, `mojo_sorted_by_keys`-free paths) COPIES the operand
(`mojo_list_copy`) and returns the copy, so the operand's slot array is dead
once the call has returned. The temp was never released: it leaked on every
evaluation -- the containers live set of the 2026-12-08c census
(`bugs/hard/gate-native-dumpfull.md`, design (1), consumer class `sorted(<fresh list>)`).

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses, so a named operand
(`t = [3, 1, 2]; sorted(t)`) keeps its owner. A list whose elements the
operand OWNS (`_owned_str_elem_vals`, a split result) is left alone: the sorted
copy shares those strings, so the owned-strings free would leave the result
dangling. An operand that `_materialize_as_list` rebuilt (a set, a dict, a
generator) is left alone too, as the other consumers leave it.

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


def test_sorted_of_display_frees_it_after_the_sort():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return len(sorted([3, 1, 2]))\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_sorted_of_named_list_is_not_freed():
    # A name owns its value: `t` is read by the sort and freed by nobody here.
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    t = [3, 1, 2]\n'
        '    return len(sorted(t))\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)


def test_sorted_of_owned_strings_is_not_freed():
    # The split result OWNS its strings, and the sorted copy shares them: an
    # owned-strings free of the operand would dangle the returned list's
    # elements. The operand is left alone (the shell leaks, as before).
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(sorted(s[1:5].split(";")))\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)
    assert _free_indices(lines, tmp, fn="mojo_list_free") == [], "\n".join(lines)


def test_runtime_sorted_reads_are_unchanged_by_the_free():
    # The freed operand is read by the sort before the free: the linked
    # program's output matches CPython across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + sorted([i, 1, 2])[0]\n'
           '        total = total + sorted([5, 4])[1]\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # sorted([i, 1, 2])[0] is 1 for i >= 1 and 0 for i == 0: 999 + 0.
    # sorted([5, 4])[1] is 5. Over 1000 iterations: 999 + 5000.
    assert stdout.strip() == str(999 + 5000), stdout
