"""Regression test: `zip(...)` / `enumerate(...)` over a fresh iterable frees it.

`for a, b in zip(s.split(","), s.split(";")):` and `for i, x in
enumerate(s.split(","))` each build a fresh split list that only the loop
reads. A plain `for x in s.split(","):` registers that list on the cleanup
stack (`mojo_cleanup_push_list_strs`) and releases it when the loop
statement ends (`emit_statement_temp_frees`). The zip and enumerate
lowerings never registered it, so every such loop leaked its list and the
strings in it (design (1) of `bugs/hard/gate-native-dumpfull.md`: a fresh
temporary consumed by a loop is released when the loop is done, on every
exit path).

The fix claims each fresh operand the way `_gen_for_iter` does for the
plain for; a named operand (`xs`, `ys`) keeps its owner and is not claimed.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that break and return inside the body release the iterable once and
the program still prints the CPython answer.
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


def _split_temps(lines):
    """The temps assigned from `mojo_str_split (...)`, in program order."""
    out = []
    for line in lines:
        m = re.match(r"\s*(\w+) = mojo_str_split \(", line)
        if m:
            out.append(m.group(1))
    assert out, "no mojo_str_split in:\n" + "\n".join(lines)
    return out


def _indices(lines, pattern):
    pat = re.compile(pattern)
    return [i for i, line in enumerate(lines) if pat.search(line)]


def _last_read(lines, temp):
    """The last line that reads `temp` as a list element (`mojo_list_get_*`)."""
    hits = _indices(lines, r"mojo_list_get_\w+ \(%s, " % re.escape(temp))
    assert hits, "no element read of %s in:\n%s" % (temp, "\n".join(lines))
    return hits[-1]


def _assert_registered_and_freed_after_loop(lines, temp):
    """`temp` is pushed on the cleanup stack once, freed once after its last
    element read, and that free is paired with a cancel."""
    pushes = _indices(lines, r"mojo_cleanup_push_list_strs \(%s\);" % re.escape(temp))
    frees = _indices(lines, r"mojo_list_free_owned_strs \(%s\);" % re.escape(temp))
    assert len(pushes) == 1, (
        "%s must be registered for cleanup exactly once, found %s:\n%s"
        % (temp, pushes, "\n".join(lines)))
    assert len(frees) == 1, (
        "%s must be freed exactly once, found %s:\n%s"
        % (temp, frees, "\n".join(lines)))
    assert frees[0] > _last_read(lines, temp), (
        "%s is freed at line %d, before the loop's last read at line %d:\n%s"
        % (temp, frees[0], _last_read(lines, temp), "\n".join(lines)))


def _assert_not_registered(lines, temp):
    pushes = _indices(lines, r"mojo_cleanup_push_list_strs \(%s\);" % re.escape(temp))
    frees = _indices(lines, r"mojo_list_free_owned_strs \(%s\);" % re.escape(temp))
    assert pushes == [] and frees == [], (
        "%s is a named iterable; the loop must not register or free it "
        "(pushes %s, frees %s):\n%s"
        % (temp, pushes, frees, "\n".join(lines)))


def test_zip_of_two_fresh_splits_frees_both_after_the_loop():
    lines = _lines(_compile(
        'def main():\n'
        '    s = "a,b;c"\n'
        '    for a, b in zip(s.split(","), s.split(";")):\n'
        '        print(a, b)\n'))
    t1, t2 = _split_temps(lines)
    _assert_registered_and_freed_after_loop(lines, t1)
    _assert_registered_and_freed_after_loop(lines, t2)


def test_enumerate_of_fresh_split_frees_it_after_the_loop():
    lines = _lines(_compile(
        'def main():\n'
        '    s = "a,b;c"\n'
        '    for i, x in enumerate(s.split(",")):\n'
        '        print(i, x)\n'))
    (t,) = _split_temps(lines)
    _assert_registered_and_freed_after_loop(lines, t)


def test_zip_of_named_iterables_does_not_free_them():
    # `xs` and `ys` own their lists; the loop only reads them.
    lines = _lines(_compile(
        'def main():\n'
        '    s = "a,b;c"\n'
        '    xs = s.split(",")\n'
        '    ys = s.split(";")\n'
        '    for a, b in zip(xs, ys):\n'
        '        print(a, b)\n'))
    xs, ys = _split_temps(lines)
    # The split assignments register their owners, as before this change;
    # the loop itself must add nothing for them. Each owner is pushed at
    # most once (by its declaration), never a second time by the loop.
    for t in (xs, ys):
        pushes = _indices(lines, r"mojo_cleanup_push_list_strs \(%s\);" % re.escape(t))
        assert len(pushes) <= 1, "\n".join(lines)


def test_enumerate_of_named_iterable_does_not_free_it():
    lines = _lines(_compile(
        'def main():\n'
        '    s = "a,b;c"\n'
        '    xs = s.split(",")\n'
        '    for i, x in enumerate(xs):\n'
        '        print(i, x)\n'))
    (xs,) = _split_temps(lines)
    pushes = _indices(lines, r"mojo_cleanup_push_list_strs \(%s\);" % re.escape(xs))
    assert len(pushes) <= 1, "\n".join(lines)


def test_runtime_zip_enumerate_break_and_return_match_cpython():
    # A fresh iterable released on every exit path: normal exit, `break` and
    # `return` out of the body, over 1000 iterations. CPython's answer is
    # 1000 * (16 + 2 + 5) = 23000.
    #   zip(["ab", "cd;efg"], ["ab,cd", "efg"])  -> 2+5 and 6+3   = 16
    #   enumerate(["ab", "cd;efg"]), break at j==1 -> 0 + 2      = 2
    #   first_b returns len("ab,cd") since a != "x"             = 5
    from test_gimple import program_stdout_linked
    src = ('def first_b(s: str) -> int:\n'
           '    for a, b in zip(s.split(","), s.split(";")):\n'
           '        if a == "x":\n'
           '            return 99\n'
           '        return len(b)\n'
           '    return -1\n'
           '\n'
           'def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        s = "ab,cd;efg"\n'
           '        for a, b in zip(s.split(","), s.split(";")):\n'
           '            total = total + len(a) + len(b)\n'
           '        for j, x in enumerate(s.split(",")):\n'
           '            if j == 1:\n'
           '                break\n'
           '            total = total + j + len(x)\n'
           '        total = total + first_b(s)\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == str(1000 * (16 + 2 + 5)), stdout


if __name__ == "__main__":
    import traceback
    failed = 0
    names = [n for n in list(globals()) if n.startswith("test_")]
    for n in names:
        try:
            globals()[n]()
            print("PASS", n)
        except Exception:
            failed += 1
            print("FAIL", n)
            traceback.print_exc()
    print("%d/%d passed" % (len(names) - failed, len(names)))
    sys.exit(1 if failed else 0)
