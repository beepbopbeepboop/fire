"""Regression test: `assert <fresh>` frees the fresh condition temp on the
passing path, and tests its truthiness the way `if <fresh>:` does.

`emit_stmts._gen_stmt_AssertStmt` lowered `assert s[1:4]` as a raw branch
on the condition value (`if (_t4) goto bb_4; else goto bb_3;`): no
truthiness read was emitted, so `assert ""`-shaped and `assert []`-shaped
conditions passed on a pointer's nullness, and the fresh temp was never
freed on the passing edge -- every passing assertion over a fresh string
or container leaked it. `if <fresh>:` routes the condition through
`_ensure_bool_cond` (the `mojo_truthy_cstr` / container-length read) and
then frees it through `emit_infra.free_fresh_read_operand`; the assert
lowering now does the same.

A named condition (`t = s[1:4]; assert t`) keeps its owner and is not
freed. The 1000-iteration linked run checks that passing asserts over fresh
conditions leave the program's output unchanged.

Built on `gimple_codegen.compile_to_gimple(src)` for the shape assertions
and on `test_gimple.program_stdout_linked` for the runtime check.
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


def _producer_temp(lines, producer):
    """The (first) temp assigned from `producer (...)`."""
    for line in lines:
        m = re.match(r"\s*(\w+) = %s \(" % re.escape(producer), line)
        if m:
            return m.group(1)
    raise AssertionError("no temp from %s in:\n%s" % (producer, "\n".join(lines)))


def _consumer_index(lines, temp, consumer):
    needle = "%s (%s)" % (consumer, temp)
    for i, line in enumerate(lines):
        if needle in line:
            return i
    raise AssertionError("no %s of %s in:\n%s" % (consumer, temp, "\n".join(lines)))


def _free_indices(lines, temp, fn="free"):
    needle = "%s (%s)" % (fn, temp)
    return [i for i, line in enumerate(lines) if needle in line]


def _assert_freed_after(lines, temp, consumer, fn="free"):
    """`temp` is read by `consumer` and freed by `fn` exactly once, after
    that read (never before it, never twice)."""
    used = _consumer_index(lines, temp, consumer)
    frees = _free_indices(lines, temp, fn)
    assert len(frees) == 1, (
        "%s (%s) must be freed exactly once after its %s, found %d at "
        "%s (consumer at line %d):\n%s"
        % (fn, temp, consumer, len(frees), frees, used, "\n".join(lines)))
    assert frees[0] > used, (
        "%s (%s) at line %d frees the temp BEFORE the %s that reads it at "
        "line %d:\n%s" % (fn, temp, frees[0], consumer, used, "\n".join(lines)))


def _assert_never_freed(lines, temp, fn="free"):
    frees = _free_indices(lines, temp, fn)
    assert frees == [], (
        "%s (%s) must never be freed, found at %s:\n%s"
        % (fn, temp, frees, "\n".join(lines)))


_SLICE = 'def main():\n    s = "abcdef"\n'


def test_assert_frees_slice_temp():
    c = _compile(_SLICE + '    assert s[1:4]\n    print(1)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_assert_frees_list_display_temp():
    c = _compile('def main():\n    x = 1\n    assert [x]\n    print(1)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_list_new")
    _assert_freed_after(lines, temp, "mojo_list_len", fn="mojo_list_free")


def test_assert_tests_string_truthiness_not_pointer_nullness():
    # `assert s[1:1]` is an EMPTY string: it must fail. The pointer
    # nullness test (`if (_t)`) passed it; the truthiness read must be used.
    c = _compile(_SLICE + '    assert s[1:1]\n    print(1)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_assert_failure_edge_still_traps():
    c = _compile(_SLICE + '    assert s[1:4]\n    print(1)\n')
    lines = _lines(c)
    assert any("__builtin_trap ()" in line for line in lines), (
        "a failing assert must still trap:\n%s" % "\n".join(lines))


def test_assert_named_condition_is_not_freed():
    c = _compile(_SLICE + '    t = s[1:4]\n    assert t\n    print(t)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_never_freed(lines, temp)


def test_assert_1000_iterations_linked_passes_and_prints_cpython_answer():
    # Every assert passes; each fresh condition is read and freed inside the
    # loop. The linked program's total matches CPython's.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        assert s[1:4]\n'
           '        assert [i]\n'
           '        total = total + i\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == str(sum(range(1000))), stdout


if __name__ == "__main__":
    test_assert_frees_slice_temp()
    test_assert_frees_list_display_temp()
    test_assert_tests_string_truthiness_not_pointer_nullness()
    test_assert_failure_edge_still_traps()
    test_assert_named_condition_is_not_freed()
    test_assert_1000_iterations_linked_passes_and_prints_cpython_answer()
    print("PASS")
