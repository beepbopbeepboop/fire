"""Regression test: a fresh string operand of `*` (repeat) is freed after the repeat.

`s[0:1] * 3` and `3 * s[0:1]` build a string temp for ONE repeat call.
`mojo_cstr_repeat` copies its receiver into a new string and keeps neither the
receiver nor its owner, so the slice temp was dead once the repeat returned and
leaked on every evaluation (the containers-and-strings live set of the
2026-12-08c census, design (1) of the fresh-operand free census (commit history, 2026-12-08),
consumer class `<fresh> * n`).

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses, so a named operand
(`t = s[0:1]; t * 3`) keeps its owner. The list arm of `*` is covered by a
separate test.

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


def _repeat_index(lines, producer):
    """The line index of the (single) repeat call."""
    pat = re.compile(r"= %s \(" % re.escape(producer))
    hits = [i for i, line in enumerate(lines) if pat.search(line)]
    assert len(hits) == 1, "expected one %s in:\n%s" % (producer, "\n".join(lines))
    return hits[0]


def _assert_freed_once_after_repeat(lines, temp, repeat_at, fn="free"):
    frees = _free_indices(lines, temp, fn)
    assert len(frees) == 1, (
        "%s (%s) must appear exactly once, found %s:\n%s"
        % (fn, temp, frees, "\n".join(lines)))
    assert frees[0] > repeat_at, (
        "%s (%s) at line %d precedes the repeat at line %d:\n%s"
        % (fn, temp, frees[0], repeat_at, "\n".join(lines)))


def test_string_slice_repeat_frees_the_slice_after_the_repeat():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s[0:1] * 3\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_repeat(
        lines, tmp, _repeat_index(lines, "mojo_cstr_repeat"))


def test_flipped_string_repeat_frees_the_slice_after_the_repeat():
    # `3 * s[0:1]`: the fresh operand is the right-hand string.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return 3 * s[0:1]\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_repeat(
        lines, tmp, _repeat_index(lines, "mojo_cstr_repeat"))


def test_named_string_operand_of_repeat_is_not_freed_by_the_repeat():
    # `t` owns the slice: the repeat reads a copy of `t` and frees nothing.
    # The one free of the slice's value is `t`'s own scope cleanup, so the
    # slice temp itself is never freed.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    t = s[0:1]\n'
        '    return t * 3\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)
    assert len(_free_indices(lines, "t")) == 1, "\n".join(lines)


def test_runtime_string_repeat_reads_are_unchanged_by_the_free():
    # The freed operands are read by the repeat before the free: the linked
    # program's string repeats match CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(s[0:2] * 3)\n'
           '        total = total + len(3 * s[1:3])\n'
           '        if s[0:2] * 2 == "abab":\n'
           '            total = total + 1\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # "ab" * 3 and "bc" * 3 are 6 characters each, and "abab" matches on
    # every iteration: 13 per iteration.
    assert stdout.strip() == str(1000 * (6 + 6 + 1)), stdout


if __name__ == '__main__':
    _tests = [v for k, v in sorted(globals().items())
              if k.startswith('test_') and callable(v)]
    for _t in _tests:
        _t()
        print('PASS', _t.__name__)
    print('ALL %d PASSED' % len(_tests))
