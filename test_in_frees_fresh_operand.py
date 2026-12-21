"""Regression test: a fresh operand of a plain `in` / `not in` is freed.

`s[1:4] in t`, `s in t[1:4]` and `s in s.split(",")` each build a string or
list temp for ONE membership test. The test reads both operands and keeps
neither, but only a display operand (`x in [1, 2]`) was ever released, so a
slice, a call result or a split as either side leaked on every evaluation --
the containers-and-strings live set of the 2026-12-08c census
(the fresh-operand free census (commit history, 2026-12-08), design (1)).

The free is emitted after the membership call that reads the operand
(`free_fresh_read_operand`, the same predicate every consumer uses:
`is_fresh_container_operand`), so a named operand (`t = s[1:4]; s in t`)
keeps its owner. A chain link (`s in t[1:4] < "z"`) is NOT freed: its middle
operand is the next link's left operand, so freeing it after the `in` link
would be a use-after-free. That case is pinned as "no free before the
comparison that reads it again".

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that the freed operands are still read correctly.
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


def _membership_index(lines, fn, temp):
    """Index of the membership call `<res> = fn (...)` that reads `temp`."""
    hits = [i for i, line in enumerate(lines)
            if re.search(r"= %s \(" % re.escape(fn), line) and
            re.search(r"\b%s\b" % re.escape(temp), line)]
    assert len(hits) == 1, "expected one %s reading %s, found %s in:\n%s" % (
        fn, temp, hits, "\n".join(lines))
    return hits[0]


def _free_indices(lines, temp, fn="free"):
    pat = re.compile(r"\b%s \(%s\);" % (re.escape(fn), re.escape(temp)))
    return [i for i, line in enumerate(lines) if pat.search(line)]


def _assert_freed_once_after(lines, temp, read_index, fn="free"):
    frees = _free_indices(lines, temp, fn)
    assert len(frees) == 1, (
        "%s (%s) must appear exactly once, found %s:\n%s"
        % (fn, temp, frees, "\n".join(lines)))
    assert frees[0] > read_index, (
        "%s (%s) at line %d precedes the read at line %d:\n%s"
        % (fn, temp, frees[0], read_index, "\n".join(lines)))


def test_right_slice_is_freed_after_contains():
    lines = _lines(_compile(
        'def f(s: str, t: str) -> bool:\n'
        '    return s in t[1:4]\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    read = _membership_index(lines, "mojo_str_contains", tmp)
    _assert_freed_once_after(lines, tmp, read)


def test_left_slice_is_freed_after_contains():
    lines = _lines(_compile(
        'def f(s: str, t: str) -> bool:\n'
        '    return s[1:4] in t\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    read = _membership_index(lines, "mojo_str_contains", tmp)
    _assert_freed_once_after(lines, tmp, read)


def test_not_in_left_slice_is_freed_after_contains():
    lines = _lines(_compile(
        'def f(s: str, t: str) -> bool:\n'
        '    return s[1:4] not in t\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    read = _membership_index(lines, "mojo_str_contains", tmp)
    _assert_freed_once_after(lines, tmp, read)


def test_list_slice_right_is_freed_after_membership():
    lines = _lines(_compile(
        'def f(s: str, t: list[str]) -> bool:\n'
        '    return s in t[1:3]\n'))
    tmp = _temp_from(lines, "mojo_list_slice")
    read = _membership_index(lines, "mojo_list_contains_str", tmp)
    _assert_freed_once_after(lines, tmp, read, fn="mojo_list_free")


def test_split_right_frees_its_owned_strings_after_membership():
    # A split result owns its strings: the free must be the owned-strings
    # free, or the pieces leak under a plain list free.
    lines = _lines(_compile(
        'def f(s: str) -> bool:\n'
        '    return s in s.split(",")\n'))
    tmp = _temp_from(lines, "mojo_str_split")
    read = _membership_index(lines, "mojo_list_contains_str", tmp)
    _assert_freed_once_after(lines, tmp, read, fn="mojo_list_free_owned_strs")


def test_display_right_is_still_freed_after_membership():
    # The display case that was already released stays released (and is not
    # freed twice now that the generic operand free covers it).
    lines = _lines(_compile(
        'def f(s: str) -> bool:\n'
        '    return s in ["a", "b"]\n'))
    tmp = _temp_from(lines, "mojo_list_new")
    read = _membership_index(lines, "mojo_list_contains_str", tmp)
    _assert_freed_once_after(lines, tmp, read, fn="mojo_list_free")


def test_named_operand_is_not_freed():
    # A name owns its value: `t` is read by the test and freed by nobody here.
    lines = _lines(_compile(
        'def f(s: str) -> bool:\n'
        '    t = s[1:4]\n'
        '    return s in t\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


def test_chain_middle_operand_is_not_freed_before_its_second_read():
    # `s in t[1:4] < "z"`: the slice is the `in` link's right operand AND the
    # `<` link's left operand. Freeing it at the `in` link would hand the
    # comparison a dead pointer, so no free may precede the comparison.
    lines = _lines(_compile(
        'def f(s: str, t: str) -> bool:\n'
        '    return s in t[1:4] < "z"\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    cmp_idx = [i for i, line in enumerate(lines)
               if "mojo_cstr_cmp" in line and re.search(r"\b%s\b" % re.escape(tmp), line)]
    assert len(cmp_idx) == 1, "\n".join(lines)
    for i in _free_indices(lines, tmp):
        assert i > cmp_idx[0], (
            "%s (%s) at line %d precedes the comparison at %d:\n%s"
            % ("free", tmp, i, cmp_idx[0], "\n".join(lines)))


def test_runtime_membership_reads_are_unchanged_by_the_free():
    # Both freed operands are read by the membership test before the free:
    # the linked program prints what CPython prints, across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    t = "xbcdx"\n'
           '    hits = 0\n'
           '    for i in range(1000):\n'
           '        if s[1:3] in t:\n'
           '            hits = hits + 1\n'
           '        if "bc" in t[0:5]:\n'
           '            hits = hits + 1\n'
           '    print(hits)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == "2000", stdout
