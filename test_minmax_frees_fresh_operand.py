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
from test_sorted_frees_fresh_operand import _function_of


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


# --- keyed min/max: `max(xs, key=f)` / `min(xs, key=f)` -----------------------
#
# The keyed lowering (`_lower_minmax_keyed`) builds a keys list and sorts a
# copy of the operand with `mojo_sorted_by_keys`, which COPIES the operand and
# retains neither argument. So after that call the operand (when fresh) and the
# keys list are both dead. The keys list holds pointers or ints, never storage
# it owns, so it is released shell-only (`mojo_list_free`).

def _keyed_sort_args(lines):
    """(operand, keys) temps passed to the keyed sort."""
    pat = re.compile(r"mojo_sorted_by_keys \((\w+), (\w+), ")
    for line in lines:
        m = pat.search(line)
        if m:
            return m.group(1), m.group(2)
    raise AssertionError("no mojo_sorted_by_keys in:\n" + "\n".join(lines))


def test_keyed_max_of_display_frees_operand_and_keys():
    lines = _function_of(_lines(_compile(
        'def k(v: int) -> int:\n'
        '    return -v\n'
        '\n'
        'def f() -> int:\n'
        '    return max([3, 1, 2], key=k)\n')), "mojo_list_new")
    operand, keys = _keyed_sort_args(lines)
    _assert_freed_once_after_read(lines, operand, fn="mojo_list_free")
    _assert_freed_once_after_read(lines, keys, fn="mojo_list_free")


def test_keyed_min_of_display_frees_operand_and_keys():
    lines = _function_of(_lines(_compile(
        'def f() -> int:\n'
        '    return min([3, 1, 2], key=lambda v: -v)\n')), "mojo_list_new")
    operand, keys = _keyed_sort_args(lines)
    _assert_freed_once_after_read(lines, operand, fn="mojo_list_free")
    _assert_freed_once_after_read(lines, keys, fn="mojo_list_free")


def test_keyed_max_frees_the_sorted_copy_after_its_final_read():
    # `mojo_sorted_by_keys` returns a fresh COPY of the operand. The answer is
    # one word read out of that copy, and nothing else references the copy, so
    # its shell is released once that read has been emitted.
    lines = _function_of(_lines(_compile(
        'def k(v: int) -> int:\n'
        '    return -v\n'
        '\n'
        'def f() -> int:\n'
        '    return max([3, 1, 2], key=k)\n')), "mojo_list_new")
    srt = _temp_from(lines, "mojo_sorted_by_keys")
    _assert_freed_once_after_read(lines, srt, fn="mojo_list_free")


def test_keyed_max_with_default_frees_the_sorted_copy_once_after_both_arms():
    # The default form reads the copy in one arm and not in the other, so the
    # free belongs at the join (after both arms), not in either arm alone.
    lines = _function_of(_lines(_compile(
        'def k(v: int) -> int:\n'
        '    return -v\n'
        '\n'
        'def f() -> int:\n'
        '    return max([3, 1, 2], key=k, default=0)\n')), "mojo_list_new")
    srt = _temp_from(lines, "mojo_sorted_by_keys")
    _assert_freed_once_after_read(lines, srt, fn="mojo_list_free")


def test_keyed_min_of_packed_arguments_frees_packed_list_and_sorted_copy():
    # `min(a, b, c, key=f)` packs its arguments into a list the sort reads
    # (`_lst`) and answers one word of the sorted copy. Both are dead after the
    # winner is read: the packed list is the operand of the sort, and its shell
    # is released with the copy's.
    lines = _function_of(_lines(_compile(
        'def k(v: int) -> int:\n'
        '    return -v\n'
        '\n'
        'def f() -> int:\n'
        '    return min(3, 1, 2, key=k)\n')), "mojo_list_new")
    packed, _keys = _keyed_sort_args(lines)
    srt = _temp_from(lines, "mojo_sorted_by_keys")
    _assert_freed_once_after_read(lines, packed, fn="mojo_list_free")
    _assert_freed_once_after_read(lines, srt, fn="mojo_list_free")


def test_keyed_max_of_named_list_keeps_operand_and_frees_keys():
    # A name owns its value: `t` is read by the sort and freed by nobody here.
    # The keys list is still a temp this lowering built, and still freed.
    lines = _function_of(_lines(_compile(
        'def k(v: int) -> int:\n'
        '    return -v\n'
        '\n'
        'def f() -> int:\n'
        '    t = [3, 1, 2]\n'
        '    return max(t, key=k)\n')), "mojo_list_new")
    operand, keys = _keyed_sort_args(lines)
    assert _free_indices(lines, operand) == [], "\n".join(lines)
    assert _free_indices(lines, operand, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)
    _assert_freed_once_after_read(lines, keys, fn="mojo_list_free")


def test_keyed_max_of_string_list_keeps_operand():
    # A pointer-element list: the winner aliases an element the operand's slots
    # reference, so the operand is not freed (the same guard as the plain arm).
    lines = _function_of(_lines(_compile(
        'def f() -> str:\n'
        '    return max(["b", "a"], key=lambda v: v)\n')), "mojo_list_new")
    operand, _keys = _keyed_sort_args(lines)
    assert _free_indices(lines, operand) == [], "\n".join(lines)
    assert _free_indices(lines, operand, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)


def test_keyed_max_of_owned_strings_keeps_operand():
    # The split result OWNS its strings and the winner is one of them: an
    # owned-strings free of the operand would dangle the returned string.
    lines = _function_of(_lines(_compile(
        'def f() -> str:\n'
        '    return max("b,a".split(","), key=lambda v: v)\n')), "mojo_str_split")
    tmp = _temp_from(lines, "mojo_str_split")
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)
    assert _free_indices(lines, tmp, fn="mojo_list_free") == [], "\n".join(lines)


def test_keyed_max_runtime_answer_matches_cpython_over_a_loop():
    from test_gimple import program_stdout_linked
    src = ('def k(v: int) -> int:\n'
           '    return -v\n'
           '\n'
           'def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + max([i, 7, 2], key=k)\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    expected = sum(max([i, 7, 2], key=lambda v: -v) for i in range(1000))
    assert stdout.strip() == str(expected), stdout


if __name__ == "__main__":
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("PASS")
