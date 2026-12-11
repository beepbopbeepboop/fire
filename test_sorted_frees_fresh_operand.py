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


def _function_of(lines, producer):
    """The lines of the generated C function that contains the first
    `producer (` call. The keyed tests need this: a lambda key is its own C
    function whose temps reuse the caller's names (`_t1`), so a read scan over
    the whole translation unit finds the lambda's body as a later read of the
    caller's temp."""
    pat = re.compile(r"\s*(\w+) = %s \(" % re.escape(producer))
    idx = next((i for i, line in enumerate(lines) if pat.match(line)), None)
    assert idx is not None, "no %s in:\n%s" % (producer, "\n".join(lines))
    start = max(i for i in range(idx + 1) if lines[i] == "{")
    end = min(i for i in range(idx, len(lines)) if lines[i] == "}")
    return lines[start:end + 1]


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


def test_keyed_sorted_of_display_frees_it_after_the_sort():
    # `sorted(<fresh list>, key=f)`: `_lower_builtin_sorted_keyed` hands the
    # operand to mojo_sorted_by_keys, which COPIES it and returns the copy, so
    # the display temp is dead after the call and must be released once.
    lines = _function_of(_lines(_compile(
        'def f() -> int:\n'
        '    return len(sorted([3, 1, 2], key=lambda v: -v))\n')), "mojo_list_new")
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_keyed_sorted_with_named_key_frees_the_display_temp():
    # A named `def` key is called through the ordinary call path; the operand
    # is still the fresh display list and still freed exactly once.
    lines = _function_of(_lines(_compile(
        'def neg(v: int) -> int:\n'
        '    return -v\n'
        '\n'
        'def f() -> int:\n'
        '    return len(sorted([3, 1, 2], key=neg))\n')), "mojo_list_new")
    tmp = _temp_from(lines, "mojo_list_new")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_list_free")


def test_keyed_sorted_of_named_list_is_not_freed():
    lines = _function_of(_lines(_compile(
        'def f() -> int:\n'
        '    t = [3, 1, 2]\n'
        '    return len(sorted(t, key=lambda v: -v))\n')), "mojo_list_new")
    tmp = _temp_from(lines, "mojo_list_new")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)


def test_keyed_sorted_of_owned_strings_is_not_freed():
    # The split result owns its strings and the sorted copy shares them: an
    # owned-strings free of the operand would dangle the result's elements.
    lines = _function_of(_lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(sorted(s[1:5].split(";"), key=lambda v: v))\n')), "mojo_str_split")
    tmp = _temp_from(lines, "mojo_str_split")
    assert _free_indices(lines, tmp, fn="mojo_list_free_owned_strs") == [], "\n".join(lines)
    assert _free_indices(lines, tmp, fn="mojo_list_free") == [], "\n".join(lines)


def test_reverse_only_sorted_lowers_its_operand_once():
    # `sorted(x, reverse=True)` has no key, so it takes the keyless path. The
    # keyed entry used to lower the operand BEFORE deciding there was no key,
    # then the keyless path lowered it again: a fresh operand was built twice,
    # the first copy leaked, and a call operand was evaluated twice.
    lines = _function_of(_lines(_compile(
        'def f() -> int:\n'
        '    return len(sorted([3, 1, 2], reverse=True))\n')), "mojo_list_new")
    creations = [l for l in lines if re.search(r"= mojo_list_new \(", l)]
    assert len(creations) == 1, "operand lowered more than once:\n" + "\n".join(lines)


def test_keyed_sorted_runtime_reads_are_unchanged_by_the_free():
    # The freed operand is read by the keyed sort before the free: the linked
    # program's output matches CPython across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + sorted([i, 1, 2], key=lambda v: -v)[0]\n'
           '        total = total + sorted([5, 4], key=lambda v: -v)[1]\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    expected = sum(sorted([i, 1, 2], key=lambda v: -v)[0]
                   + sorted([5, 4], key=lambda v: -v)[1] for i in range(1000))
    assert stdout.strip() == str(expected), stdout


def test_keyed_sorted_frees_the_keys_list_after_the_sort():
    # `_lower_builtin_sorted_keyed` builds a keys list that only
    # mojo_sorted_by_keys reads. It is released once, shell-only, after the sort.
    lines = _function_of(_lines(_compile(
        'def f() -> int:\n'
        '    return len(sorted([3, 1, 2], key=lambda v: -v))\n')), "mojo_list_new")
    m = next(re.search(r"mojo_sorted_by_keys \(\w+, (\w+), ", l)
             for l in lines if "mojo_sorted_by_keys (" in l)
    keys = m.group(1)
    _assert_freed_once_after_read(lines, keys, fn="mojo_list_free")


if __name__ == "__main__":
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("PASS")
