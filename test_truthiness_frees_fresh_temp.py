"""Regression test: a fresh temp tested only for truthiness is freed.

`if <fresh>:`, `while <fresh>:`, `elif <fresh>:`, `not <fresh>`, a ternary
condition and a comprehension filter each lower their condition, ask the
runtime for its truth value (`mojo_truthy_cstr`, a container `len`), and
then never name the condition temp again -- but nothing freed it. A string
slice, a `str.strip()` result, a list display or any other provably-fresh
container/string temp in one of those positions leaked on every evaluation
(the live set at the 2026-12-08c census of the self-hosted compile was
exactly the containers and strings the passes build and drop: 85M lists,
135M small strings; the fresh-operand free census (commit history, 2026-12-08)
design (1): free expression temporaries whose consumer is known not to
retain them).

The consumer here is the truthiness test itself, which reads the value
once and keeps nothing. The free is therefore gated on the same predicate
every other consumer uses (`is_fresh_container_operand`: the node is an
expression that PRODUCES the value and the temp is still in `_fresh_vals`)
and emitted after the truthiness call that reads it, so a named temp
(`t = s[1:4]; if t:`), a walrus-bound temp and an `and`/`or` operand
selected AS the result keep their owner.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link): each
case compiles a snippet and asserts on the emitted C lines.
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


def test_if_frees_slice_temp():
    c = _compile(_SLICE + '    if s[1:4]:\n        print(1)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_elif_frees_slice_temp():
    c = _compile(_SLICE +
                 '    f = False\n'
                 '    if f:\n        print(0)\n'
                 '    elif s[1:4]:\n        print(1)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_while_frees_slice_temp():
    c = _compile(_SLICE +
                 '    while s[1:2]:\n        print(1)\n        break\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_not_frees_slice_temp():
    c = _compile(_SLICE + '    print(not s[1:4])\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_ternary_condition_frees_slice_temp():
    c = _compile(_SLICE + '    print(1 if s[1:4] else 2)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_comprehension_filter_frees_slice_temp():
    c = _compile('def main():\n'
                 '    xs = [x for x in ["ab", "a"] if x[1:2]]\n'
                 '    print(xs)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_if_frees_strip_temp():
    c = _compile('def main():\n    s = " abc "\n    if s.strip():\n        print(1)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "string_strip")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_if_frees_list_display_temp():
    c = _compile('def main():\n    if [1, 2]:\n        print(1)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_list_new")
    _assert_freed_after(lines, temp, "mojo_list_len", fn="mojo_list_free")


def test_if_frees_fresh_call_temp():
    c = _compile('def mk(s):\n    return s[1:2]\n'
                 'def main():\n    s = "abcdef"\n'
                 '    if mk(s):\n        print(1)\n')
    lines = _lines(c)
    # The call result temp is the one `mojo_truthy_cstr` reads in main.
    cond_temp = None
    for line in lines:
        m = re.search(r"mojo_truthy_cstr \((\w+)\)", line)
        if m:
            cond_temp = m.group(1)
    assert cond_temp is not None, "no truthiness read in:\n%s" % "\n".join(lines)
    _assert_freed_after(lines, cond_temp, "mojo_truthy_cstr")


def test_bool_frees_slice_temp():
    c = _compile(_SLICE + '    print(bool(s[1:4]))\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_bool_of_named_temp_is_not_freed():
    c = _compile(_SLICE + '    t = s[1:4]\n    print(bool(t))\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_never_freed(lines, temp)


def test_if_not_frees_slice_temp_once():
    # `if not s[1:4]:` -- the slice is freed by the `not` lowering's own
    # truthiness free, and the surrounding `if` must NOT free it a second
    # time (its condition node is the UnaryOp, which produces a bool).
    c = _compile(_SLICE + '    if not s[1:4]:\n        print(0)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after(lines, temp, "mojo_truthy_cstr")


def test_named_temp_is_not_freed():
    # `t = s[1:4]; if t:` -- the slice temp is bound to the NAME t, so the
    # test must not free anything. This is what stops the fix passing by
    # freeing every condition value.
    c = _compile(_SLICE + '    t = s[1:4]\n    if t:\n        print(t)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_never_freed(lines, temp)


def test_walrus_temp_is_not_freed():
    # `if (t := s[1:4]): print(t)` -- the body reads t, so the slice temp
    # (copied into t) must survive the condition.
    c = _compile(_SLICE + '    if (t := s[1:4]):\n        print(t)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_never_freed(lines, temp)


def test_name_condition_frees_nothing():
    c = _compile(_SLICE + '    if s:\n        print(s)\n')
    lines = _lines(c)
    for line in lines:
        assert "free (s)" not in line, (
            "a plain name condition freed its value:\n%s" % "\n".join(lines))


def test_and_operand_selected_as_result_is_not_freed():
    # `print(s[1:4] and "yes")` -- on the falsy edge the slice temp IS the
    # result (`_t7 = _t4`), so freeing it at its truthiness test would be
    # a use-after-free. The and/or lowering keeps its operand; only a
    # direct (pure) truthiness condition may free.
    c = _compile(_SLICE + '    print(s[1:4] and "yes")\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_never_freed(lines, temp)


def test_or_with_default_is_not_freed():
    # `x = s[1:4] or "d"` -- the slice temp is selected as x on the truthy
    # edge, so it must not be freed.
    c = _compile(_SLICE + '    x = s[1:4] or "d"\n    print(x)\n')
    lines = _lines(c)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_never_freed(lines, temp)


if __name__ == "__main__":
    test_if_frees_slice_temp()
    test_elif_frees_slice_temp()
    test_while_frees_slice_temp()
    test_not_frees_slice_temp()
    test_ternary_condition_frees_slice_temp()
    test_comprehension_filter_frees_slice_temp()
    test_if_frees_strip_temp()
    test_if_frees_list_display_temp()
    test_if_frees_fresh_call_temp()
    test_bool_frees_slice_temp()
    test_bool_of_named_temp_is_not_freed()
    test_if_not_frees_slice_temp_once()
    test_named_temp_is_not_freed()
    test_walrus_temp_is_not_freed()
    test_name_condition_frees_nothing()
    test_and_operand_selected_as_result_is_not_freed()
    test_or_with_default_is_not_freed()
    print("PASS")
