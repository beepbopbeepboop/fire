"""Regression test: a subscript applied to a slice frees the slice temp.

`[1, 2, 3, 4][1:3][0]` and `f(x)[1:3][0]` build a fresh list (the slice,
`mojo_list_slice` always mallocs a new `MojoList`) that exists only to be
indexed once. The element read copies the element word out of the slice's
own buffer and the slice is dropped, but the temp was never freed: a leak on
every evaluation (design (1) of bugs/hard/gate-native-dumpfull.md, the
subscript-of-slice consumer).

The fix lives in `emit_calls._lower_subscript`'s list arm: the slice temp is
registered as a fresh read operand and `free_fresh_read_operand` frees it
after `_ls_list` has read the element.

Two things must hold, and they are tested separately:

- the slice temp is freed exactly once, after the element read (int list);
- an element is NEVER freed. A string element is owned by whoever built the
  list, not by the slice; freeing the slice (`mojo_list_free`) releases only
  the slice's own slot buffer and leaves the strings alone.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check across a loop.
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


def _slice_temps(lines):
    """The temp each `mojo_list_slice (...)` call assigns, in order."""
    pat = re.compile(r"(\w+) = mojo_list_slice \(")
    out = []
    for line in lines:
        m = pat.search(line)
        if m:
            out.append(m.group(1))
    assert out, "no mojo_list_slice in:\n" + "\n".join(lines)
    return out


def _free_indices(lines, temp):
    pat = re.compile(r"\bmojo_list_free \(%s\);" % re.escape(temp))
    return [i for i, line in enumerate(lines) if pat.search(line)]


def _last_read_index(lines, temp):
    """The last line that mentions `temp` other than the free of it."""
    pat = re.compile(r"\b%s\b" % re.escape(temp))
    hits = [i for i, line in enumerate(lines)
            if pat.search(line) and "mojo_list_free (%s);" % temp not in line]
    assert hits, "no read of %s in:\n%s" % (temp, "\n".join(lines))
    return hits[-1]


def _element_temp(lines, slice_temp):
    """The temp the element read assigns from the slice temp."""
    pat = re.compile(r"(\w+) = mojo_list_get_\w+ \(%s," % re.escape(slice_temp))
    for line in lines:
        m = pat.search(line)
        if m:
            return m.group(1)
    raise AssertionError("no element read of %s in:\n%s"
                         % (slice_temp, "\n".join(lines)))


def test_int_list_slice_subscript_frees_the_slice_after_the_read():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return [1, 2, 3, 4][1:3][0]\n'))
    (slice_t,) = _slice_temps(lines)
    frees = _free_indices(lines, slice_t)
    assert len(frees) == 1, (
        "slice temp %s must be freed exactly once, found %s:\n%s"
        % (slice_t, frees, "\n".join(lines)))
    read = _last_read_index(lines, slice_t)
    assert frees[0] > read, (
        "slice temp %s freed at line %d before its read at line %d:\n%s"
        % (slice_t, frees[0], read, "\n".join(lines)))


def test_int_list_slice_subscript_of_a_call_result_frees_the_slice():
    # The receiver is a call result, not a display: same consumer.
    lines = _lines(_compile(
        'def g(x: int) -> list:\n'
        '    return [x, x + 1, x + 2]\n'
        'def f() -> int:\n'
        '    return g(7)[1:3][0]\n'))
    (slice_t,) = _slice_temps(lines)
    frees = _free_indices(lines, slice_t)
    assert len(frees) == 1, "\n".join(lines)
    assert frees[0] > _last_read_index(lines, slice_t), "\n".join(lines)


def test_string_list_element_is_not_freed():
    # Green before and after the fix: the element is owned by the list, so no
    # free names the element temp, and no owned-strings free is emitted.
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return ["a", "b", "c", "d"][1:3][0]\n'))
    (slice_t,) = _slice_temps(lines)
    elem = _element_temp(lines, slice_t)
    assert not any(re.search(r"\bfree \(%s\);" % re.escape(elem), line)
                   for line in lines), "\n".join(lines)
    assert not any("mojo_list_free_owned_strs" in line for line in lines), \
        "\n".join(lines)


def test_string_list_slice_subscript_frees_only_the_slice():
    # The slice temp (not its strings) is freed, once, after the read.
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return ["a", "b", "c", "d"][1:3][0]\n'))
    (slice_t,) = _slice_temps(lines)
    frees = _free_indices(lines, slice_t)
    assert len(frees) == 1, "\n".join(lines)
    assert frees[0] > _last_read_index(lines, slice_t), "\n".join(lines)


def test_runtime_subscript_of_slice_reads_are_unchanged_by_the_free():
    # The freed slice is read (element copied out) before the free: the
    # linked program matches CPython's answer across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + [1, 2, 3, 4][1:3][0]\n'
           '        total = total + len(["a", "bb", "c"][1:3][0])\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # Per iteration: 2 (the int element) + 2 (len of "bb").
    assert stdout.strip() == str(1000 * (2 + 2)), stdout
