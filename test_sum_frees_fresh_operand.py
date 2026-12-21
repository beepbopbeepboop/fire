"""Regression test: a fresh list operand of `sum` is freed after the total.

`sum(s[1:4].split(","))` and `sum([1, 2, 3])` each build a list temp for ONE
sum call. `mojo_sum` / `mojo_sum_word` / `mojo_sum_double` read the elements
and keep neither the list nor its slots, but the list temp was never released:
it leaked on every evaluation -- the containers live set of the 2026-12-08c
census (the fresh-operand free census (commit history, 2026-12-08), design (1),
consumer class `sum(<fresh list>)`).

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses, so a named iterable
(`t = [1, 2]; sum(t)`) keeps its owner, and the free lands after the sum call
that reads the operand. An operand that `_materialize_as_list` rebuilt (a set
or a dict) is left alone, as the join arm leaves it: the rebuilt list is not
the fresh value.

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


def test_sum_of_split_frees_the_split_after_the_sum():
    # The operand is a fresh split result of a slice; the sum reads its
    # numbers. The list owns its strings, but sum never sums strings, and the
    # slice is consumed by the split, so the split result is what is freed.
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return sum(s[1:5].split(";"))\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free_owned_strs")


def test_sum_of_display_frees_it_after_the_sum():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return sum([1, 2, 3])\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_sum_of_named_list_is_not_freed():
    # A name owns its value: `t` is read by the sum and freed by nobody here.
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    t = [1, 2, 3]\n'
        '    return sum(t)\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


def test_runtime_sum_reads_are_unchanged_by_the_free():
    # The freed operand is read by the sum before the free: the linked
    # program's total matches CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + sum([i, 1, 2])\n'
           '        total = total + sum([3, 4][0:2])\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # sum([i, 1, 2]) = i + 3 over i in 0..999: 499500 + 3000; sum([3, 4]) = 7.
    assert stdout.strip() == str(499500 + 3000 + 1000 * 7), stdout
