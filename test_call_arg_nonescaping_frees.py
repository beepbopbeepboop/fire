"""Regression test: a fresh call argument the callee provably does not keep is freed.

`count(s[1:4])` lowers the slice to a fresh temp, passes it to `count`, and
then never names the temp again -- but nothing freed it, so every call leaked
one string. the fresh-operand free census (commit history, 2026-12-08) design (1)'s
next increment: wire `ownership_destruct._summarize_params` (the escape
summary the ownership analysis already computes for a callee's parameters)
into the call lowering, so a fresh argument whose parameter does not escape
the callee is freed once the call returns.

The free is gated on the same predicate every other consumer uses
(`is_fresh_container_operand`: the argument node PRODUCES the value and the
temp is still in `_fresh_vals`), on the callee being this unit's ONE local
definition, and on the parameter being non-escaping by its body. A callee
that returns or stores its parameter, or hands it to something it cannot
see into, keeps the argument's owner.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the one
runtime check that a freed argument is still read correctly.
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


def _call_index(lines, fname, arg):
    """Index of the statement `<tmp> = fname_<hash> (arg);` or `fname_<hash> (arg);`."""
    pat = re.compile(r"\b%s_\w+ \(%s\);" % (re.escape(fname), re.escape(arg)))
    hits = [i for i, line in enumerate(lines) if pat.search(line)]
    assert len(hits) == 1, "expected one call of %s(%s), found %s in:\n%s" % (
        fname, arg, hits, "\n".join(lines))
    return hits[0]


def _producer_temp(lines, producer):
    for line in lines:
        m = re.match(r"\s*(\w+) = %s \(" % re.escape(producer), line)
        if m:
            return m.group(1)
    raise AssertionError("no temp from %s in:\n%s" % (producer, "\n".join(lines)))


def _free_indices(lines, temp):
    needle = "free (%s);" % temp
    return [i for i, line in enumerate(lines) if needle in line]


_COUNT = ('def count(s: str) -> int:\n'
          '    return len(s)\n')
_SHOW = ('def show(s: str):\n'
         '    print(s)\n')


def test_callee_that_only_reads_frees_the_argument_after_the_call():
    c = _compile(_COUNT +
                 'def main():\n'
                 '    s = "abcdef"\n'
                 '    n = count(s[1:4])\n'
                 '    print(n)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    call = _call_index(lines, "count", temp)
    frees = _free_indices(lines, temp)
    assert len(frees) == 1 and frees[0] > call, (
        "%s must be freed exactly once, after count(%s) at line %d; frees at %s:\n%s"
        % (temp, temp, call, frees, "\n".join(lines)))


def test_statement_call_frees_the_argument_after_the_call():
    c = _compile(_SHOW +
                 'def main():\n'
                 '    s = "abcdef"\n'
                 '    show(s[2:5])\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    call = _call_index(lines, "show", temp)
    frees = _free_indices(lines, temp)
    assert len(frees) == 1 and frees[0] > call, (
        "%s must be freed exactly once, after show(%s) at line %d; frees at %s:\n%s"
        % (temp, temp, call, frees, "\n".join(lines)))


def test_callee_that_returns_its_parameter_keeps_the_argument():
    # `ident` hands its parameter back: the result IS the argument, so the
    # argument must not be freed while the caller still reads the result.
    c = _compile('def ident(s: str) -> str:\n'
                 '    return s\n'
                 'def main():\n'
                 '    s = "abcdef"\n'
                 '    x = ident(s[1:4])\n'
                 '    print(x)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, temp) == [], (
        "%s is returned by ident and must not be freed:\n%s"
        % (temp, "\n".join(lines)))


def test_callee_that_forwards_to_a_reader_frees_the_argument():
    # `fwd` passes its parameter on to `count`, which only reads it. The
    # summary follows the forwarding call through this module's own function
    # table, so `fwd`'s parameter does not escape either and the caller frees
    # the argument after `fwd` returns.
    c = _compile(_COUNT +
                 'def fwd(s: str) -> int:\n'
                 '    return count(s)\n'
                 'def main():\n'
                 '    s = "abcdef"\n'
                 '    print(fwd(s[1:4]))\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    call = _call_index(lines, "fwd", temp)
    frees = _free_indices(lines, temp)
    assert len(frees) == 1 and frees[0] > call, (
        "%s must be freed exactly once, after fwd(%s) at line %d; frees at %s:\n%s"
        % (temp, temp, call, frees, "\n".join(lines)))


def test_callee_that_forwards_to_a_keeper_keeps_the_argument():
    # `fwd` hands its parameter to `keep`, which returns it: the parameter
    # escapes through the forwarding call, so the caller keeps the argument.
    c = _compile('def keep(s: str) -> str:\n'
                 '    return s\n'
                 'def fwd(s: str) -> str:\n'
                 '    return keep(s)\n'
                 'def main():\n'
                 '    s = "abcdef"\n'
                 '    x = fwd(s[1:4])\n'
                 '    print(x)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, temp) == [], (
        "%s is returned through fwd and keep and must not be freed:\n%s"
        % (temp, "\n".join(lines)))


def test_named_argument_is_not_freed():
    # A name owns its value; the call does not free it.
    c = _compile(_COUNT +
                 'def main():\n'
                 '    s = "abcdef"\n'
                 '    t = s[1:4]\n'
                 '    print(count(t))\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, temp) == [], (
        "%s is a named value and must not be freed by the call:\n%s"
        % (temp, "\n".join(lines)))


def test_loop_call_frees_each_iteration_once():
    c = _compile(_COUNT +
                 'def main():\n'
                 '    s = "abcdef"\n'
                 '    total = 0\n'
                 '    for i in range(3):\n'
                 '        total = total + count(s[1:4])\n'
                 '    print(total)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    call = _call_index(lines, "count", temp)
    frees = _free_indices(lines, temp)
    assert len(frees) == 1 and frees[0] > call, (
        "the loop's argument temp must be freed exactly once per iteration, "
        "after the call; frees at %s:\n%s" % (frees, "\n".join(lines)))


def test_runtime_reads_are_unchanged_by_the_free():
    # The freed argument is read by the callee before the free: the linked
    # program prints what CPython prints, across a loop that frees each slice.
    from test_gimple import program_stdout_linked
    src = ('def count(s: str) -> int:\n'
           '    return len(s)\n'
           'def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + count(s[1:4])\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == "3000", stdout


def test_runtime_forwarded_reads_are_unchanged_by_the_free():
    # The slice is handed to `fwd`, which hands it on to `count`: the freed
    # argument is still read correctly by the inner reader, across a loop.
    from test_gimple import program_stdout_linked
    src = ('def count(s: str) -> int:\n'
           '    return len(s)\n'
           'def fwd(s: str) -> int:\n'
           '    return count(s)\n'
           'def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + fwd(s[1:4])\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == "3000", stdout


_METHOD_COUNTER = ('struct Counter:\n'
                   '    var k: Int\n'
                   '    def m(self, s: str) -> Int:\n'
                   '        return len(s)\n')


def test_method_that_only_reads_frees_the_argument_after_the_call():
    # `c.m(s[1:4])` is a direct call to the static binding of `Counter.m`,
    # which only reads its parameter: the slice is freed after that call.
    c = _compile(_METHOD_COUNTER +
                 'def main():\n'
                 '    c = Counter()\n'
                 '    s = "abcdef"\n'
                 '    n = c.m(s[1:4])\n'
                 '    print(n)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    hits = [i for i, line in enumerate(lines)
            if re.search(r"\bCounter_m \(c, %s\);" % re.escape(temp), line)]
    assert len(hits) == 1, "expected one Counter_m(c, %s);\n%s" % (temp, "\n".join(lines))
    call = hits[0]
    frees = _free_indices(lines, temp)
    assert len(frees) == 1 and frees[0] > call, (
        "%s must be freed exactly once, after Counter_m(c, %s) at line %d; "
        "frees at %s:\n%s" % (temp, temp, call, frees, "\n".join(lines)))


def test_method_that_returns_its_parameter_keeps_the_argument():
    c = _compile('struct Keeper:\n'
                 '    var k: Int\n'
                 '    def ident(self, s: str) -> str:\n'
                 '        return s\n'
                 'def main():\n'
                 '    kp = Keeper()\n'
                 '    s = "abcdef"\n'
                 '    x = kp.ident(s[1:4])\n'
                 '    print(x)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, temp) == [], (
        "%s is returned by Keeper.ident and must not be freed:\n%s"
        % (temp, "\n".join(lines)))


def test_overridden_method_keeps_the_argument():
    # `a.m(...)` on a base-typed receiver dispatches through the virtual helper
    # (a subclass overrides `m` and may keep its argument): the static body's
    # summary does not describe what runs, so nothing is freed.
    c = _compile('class A:\n'
                 '    def m(self, s: str) -> int:\n'
                 '        return len(s)\n'
                 'class B(A):\n'
                 '    def m(self, s: str) -> int:\n'
                 '        return len(s) + 1\n'
                 'def main():\n'
                 '    a = A()\n'
                 '    s = "abcdef"\n'
                 '    n = a.m(s[1:4])\n'
                 '    print(n)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, temp) == [], (
        "%s goes to a virtual call that an override may keep; must not be freed:\n%s"
        % (temp, "\n".join(lines)))


def test_runtime_method_reads_are_unchanged_by_the_free():
    from test_gimple import program_stdout_linked
    src = (_METHOD_COUNTER +
           'def main():\n'
           '    c = Counter()\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + c.m(s[1:4])\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == "3000", stdout


if __name__ == "__main__":
    test_callee_that_only_reads_frees_the_argument_after_the_call()
    test_statement_call_frees_the_argument_after_the_call()
    test_callee_that_returns_its_parameter_keeps_the_argument()
    test_callee_that_forwards_to_a_reader_frees_the_argument()
    test_callee_that_forwards_to_a_keeper_keeps_the_argument()
    test_named_argument_is_not_freed()
    test_loop_call_frees_each_iteration_once()
    test_runtime_reads_are_unchanged_by_the_free()
    test_method_that_only_reads_frees_the_argument_after_the_call()
    test_method_that_returns_its_parameter_keeps_the_argument()
    test_overridden_method_keeps_the_argument()
    test_runtime_method_reads_are_unchanged_by_the_free()
    print("PASS")
