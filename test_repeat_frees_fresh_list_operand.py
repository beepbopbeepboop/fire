"""Regression test: a fresh list operand of `*` (repeat) is freed after the repeat.

`xs[0:2] * 3` builds a slice temp that exists only to be repeated. The repeat
(`mojo_list_repeat`) copies the operand's ELEMENTS into a new list and keeps
neither the operand's shell nor its slot buffer, so the operand temp was leaked
on every evaluation. The list arm of `_lower_binary_tail` now frees the fresh
operand's own shell (`mojo_list_free`) right after the repeat, through the same
predicate every other read-and-discard list consumer uses
(`is_fresh_container_operand`).

Three guards keep this safe:
  - the free is `mojo_list_free` on the operand's shell only: the repeat result
    shares its element pointers, so the elements are never released here;
  - an operand that OWNS its element strings (`s.split(",") * 3`) is never freed
    here: its owned-strings free would release strings the result still names;
  - a named operand (`t = xs[0:2]; t * 3`) keeps its owner.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check across a loop. The string arms of `*` are covered by their own tests.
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


def _repeat_operands(lines):
    """The operand temp of each `mojo_list_repeat (operand, ...)` call, in order."""
    pat = re.compile(r"= mojo_list_repeat \((\w+),")
    out = []
    for line in lines:
        m = pat.search(line)
        if m:
            out.append(m.group(1))
    assert out, "no mojo_list_repeat in:\n" + "\n".join(lines)
    return out


def _frees_of(lines, temp, fn="mojo_list_free"):
    pat = re.compile(r"\b%s \(%s\);" % (re.escape(fn), re.escape(temp)))
    return [i for i, line in enumerate(lines) if pat.search(line)]


def _repeat_index(lines, temp):
    pat = re.compile(r"= mojo_list_repeat \(%s," % re.escape(temp))
    hits = [i for i, line in enumerate(lines) if pat.search(line)]
    assert len(hits) == 1, "\n".join(lines)
    return hits[0]


def test_list_slice_repeat_frees_the_slice_after_the_repeat():
    lines = _lines(_compile(
        'def f(xs: list[int]) -> int:\n'
        '    return len(xs[0:2] * 3)\n'))
    (recv,) = _repeat_operands(lines)
    frees = _frees_of(lines, recv)
    assert len(frees) == 1, "\n".join(lines)
    assert frees[0] > _repeat_index(lines, recv), "\n".join(lines)


def test_named_list_operand_of_repeat_is_not_freed_by_the_repeat():
    # `t` owns its value: its one free is the local's own cleanup, after the
    # repeat. The repeat must not add a second free of it.
    lines = _lines(_compile(
        'def f(xs: list[int]) -> int:\n'
        '    t = xs[0:2]\n'
        '    return len(t * 3)\n'))
    (recv,) = _repeat_operands(lines)
    assert recv == "t", "\n".join(lines)
    assert len(_frees_of(lines, "t")) == 1, "\n".join(lines)


def test_parameter_list_operand_of_repeat_is_not_freed_by_the_repeat():
    lines = _lines(_compile(
        'def f(xs: list[int]) -> int:\n'
        '    return len(xs * 3)\n'))
    (recv,) = _repeat_operands(lines)
    assert recv == "xs", "\n".join(lines)
    assert _frees_of(lines, "xs") == [], "\n".join(lines)


def test_owned_strings_list_operand_of_repeat_is_never_freed_with_its_strings():
    # `s.split(",")` owns its element strings. The repeat result shares them,
    # so neither the owned-strings free nor a plain list free may touch the
    # operand here.
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(s.split(",") * 3)\n'))
    (recv,) = _repeat_operands(lines)
    assert [l for l in lines if re.search(r"\b%s\b" % re.escape(recv), l)
            and re.search(r"free", l)] == [], "\n".join(lines)


def test_runtime_repeat_reads_are_unchanged_by_the_free():
    # The freed operand is read by the repeat before the free: the linked
    # program's repeats match CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    xs = [1, 2, 3, 4, 5, 6]\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(xs[0:2] * 3)\n'
           '        total = total + xs[1:3][0] * len(xs[2:5] * 2)\n'
           '        total = total + (xs[4:6] * 2)[3]\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # Per iteration: 6 + 2*6 + xs[4:6]*2 == [5, 6, 5, 6], index 3 == 6  -> 6 + 12 + 6 = 24
    assert stdout.strip() == str(1000 * 24), stdout


if __name__ == '__main__':
    _tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    for _t in _tests:
        _t()
        print('PASS', _t.__name__)
