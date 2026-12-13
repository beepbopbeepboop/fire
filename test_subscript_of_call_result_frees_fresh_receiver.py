"""Regression test: a subscript applied to a call result frees the call result.

`make()[0]`, with `make() -> list[int]` returning a fresh list, builds a list
that exists only to be indexed once. The element read copies the element word
out of the list's own buffer and the list is dropped, but the call-result temp
was never freed: a leak on every evaluation (part 11 of
bugs/hard/gate-native-dumpfull.md, design (1): a fresh temporary consumed by a
call that does not let it escape must be freed after the call).

The sibling shapes already free: `len(make())` frees the call result after the
`len`, and part 4 freed a slice of a call result. This extends the list arm of
`emit_calls._lower_subscript` to a call-result receiver, guarded by the same
freshness predicate (`ginf.free_fresh_read_operand`) that every other consumer
uses: the call result must be in `_fresh_vals`, i.e. its callee provably
returns a fresh list.

Three things must hold, and they are tested separately:

- the call-result temp is freed exactly once, after the element read (int list);
- an element is NEVER freed. A string element is owned by whoever built the
  list, so only the list's shell is released (`mojo_list_free`), never the
  strings (`mojo_list_free_owned_strs` would free the very element returned,
  because a list of owned strings is in `_owned_str_elem_vals`);
- a NAMED list subscript (`xs[0]`) keeps its owner: its free stays the scope
  exit's, and no free of `xs` is added inside the subscript.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check across a loop.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple
from test_subscript_of_slice_frees_fresh_receiver import (
    _compile, _lines, _free_indices, _last_read_index, _element_temp)


def _call_temps(lines, fname):
    """The temp each `fname (...)` call assigns, in order."""
    pat = re.compile(r"(\w+) = %s \(" % re.escape(fname))
    out = []
    for line in lines:
        m = pat.search(line)
        if m:
            out.append(m.group(1))
    assert out, "no call to %s in:\n%s" % (fname, "\n".join(lines))
    return out


def _function_body(lines, name):
    """The lines of the C definition `<name> (void)`, up to its closing brace."""
    start = next(i for i, line in enumerate(lines)
                 if re.match(r"\w[\w *]* %s \(void\)$" % re.escape(name), line))
    end = next(i for i in range(start, len(lines)) if lines[i] == "}")
    return lines[start:end + 1]


def test_int_list_call_result_subscript_frees_the_call_result_after_the_read():
    lines = _lines(_compile(
        'def make() -> list[int]:\n'
        '    return [1, 2, 3]\n'
        'def f() -> int:\n'
        '    return make()[0]\n'))
    (call_t,) = _call_temps(lines, "make")
    frees = _free_indices(lines, call_t)
    assert len(frees) == 1, (
        "call-result temp %s must be freed exactly once, found %s:\n%s"
        % (call_t, frees, "\n".join(lines)))
    read = _last_read_index(lines, call_t)
    assert frees[0] > read, (
        "call-result temp %s freed at line %d before its read at line %d:\n%s"
        % (call_t, frees[0], read, "\n".join(lines)))
    # The free is the shell's (mojo_list_free), the element read is an int.
    assert "mojo_list_free (%s);" % call_t in "\n".join(lines), "\n".join(lines)


def test_str_list_call_result_subscript_frees_only_the_shell():
    # The element is a `char *` the list holds: it is returned intact, and
    # only the shell is released. Neither the element nor its strings are freed.
    lines = _lines(_compile(
        'def make_str() -> list[str]:\n'
        '    return ["a", "b"]\n'
        'def f() -> str:\n'
        '    return make_str()[0]\n'))
    (call_t,) = _call_temps(lines, "make_str")
    frees = _free_indices(lines, call_t)
    assert len(frees) == 1, "\n".join(lines)
    assert frees[0] > _last_read_index(lines, call_t), "\n".join(lines)
    elem = _element_temp(lines, call_t)
    assert not any(re.search(r"\bfree \(%s\);" % re.escape(elem), line)
                   for line in lines), "\n".join(lines)
    assert not any("mojo_list_free_owned_strs" in line for line in lines), \
        "\n".join(lines)


def test_owned_str_list_call_result_subscript_frees_only_the_shell():
    # A split result owns its strings (`_owned_str_elem_vals`): the subscript
    # must release the shell with `mojo_list_free`, never the owned-strings
    # free, which would free the very element the expression returns.
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return "a b c".split(" ")[1]\n'))
    body = "\n".join(_function_body(lines, "f"))
    assert "mojo_list_free_owned_strs" not in body, body
    assert "mojo_list_free (" in body, body


def test_named_list_subscript_is_not_freed_by_the_subscript():
    # `xs[0]` keeps its owner: no free of `xs` is emitted inside the read.
    # The only release of `xs` is the scope exit's own.
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    xs = [1, 2, 3]\n'
        '    return xs[0]\n'))
    body = _function_body(lines, "f")
    read_idx = next(i for i, line in enumerate(body)
                    if "mojo_list_get_int_fast (xs" in line
                    or "mojo_list_get_int_checked (xs" in line)
    assert not any(re.search(r"\bmojo_list_free \(xs\);", line)
                   for line in body[:read_idx + 1]), "\n".join(body)
    assert not any(re.search(r"\bmojo_list_free \(xs\);", line)
                   for line in body), "\n".join(body)


def test_runtime_subscript_of_call_result_reads_are_unchanged_by_the_free():
    # The freed call result is read (element copied out) before the free: the
    # linked program matches CPython's answer across a loop.
    from test_gimple import program_stdout_linked
    src = ('def make() -> list[int]:\n'
           '    return [1, 2, 3]\n'
           'def make_str() -> list[str]:\n'
           '    return ["aa", "b", "c"]\n'
           'def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + make()[0]\n'
           '        total = total + len(make_str()[0])\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # Per iteration: 1 (the int element) + 2 (len of "aa").
    assert stdout.strip() == str(1000 * (1 + 2)), stdout


if __name__ == "__main__":
    test_int_list_call_result_subscript_frees_the_call_result_after_the_read()
    test_str_list_call_result_subscript_frees_only_the_shell()
    test_owned_str_list_call_result_subscript_frees_only_the_shell()
    test_named_list_subscript_is_not_freed_by_the_subscript()
    test_runtime_subscript_of_call_result_reads_are_unchanged_by_the_free()
    print("ok")
