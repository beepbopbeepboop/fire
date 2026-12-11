"""Regression test: a dict subscript whose key is a slice keeps the boxed lookup.

`d[s[1:4]]` parses as `SubscriptExpr(obj=d, index=SliceExpr(obj=s, ...))`:
the parser's own slice-of-a-subscript arm (`x[y[1:]]`) keeps the inner
slice's object. `_lower_subscript`'s regular-slice arm then reassigned the
key's `.obj` to the OUTER receiver (the dict) and lowered the bounds against
it, so the key became pointer arithmetic on the dict (`(MojoDict *)(d + 1)`)
and the program read a machine address back as the value (measured: prints
`4382091681` where CPython prints `42`). The fix attaches the outer object
only to a slice that still needs one (`obj is None`), so a slice key lowers
as the key expression it is and reaches the string-key boxed lookup that
`d["bcd"]`, `d[k]` and `d[s.upper()]` already take.

A FRESH key (slice, `upper()`) is freed behind its lookup. The read's record
names the key for a deferred `mojo_dict_slot_boxed` re-read (`x = d[k]; print(x)`),
so the lowering re-names it to a dict-owned copy (`mojo_dict_adopt_key`) before
the temp is freed; a named key is neither copied nor freed. (Before this, every
fresh slice/`upper()`/concat key leaked one `char *` per read.)

Shape assertions use `gimple_codegen.compile_to_gimple(src)` (no build, no
link); the runtime checks use `test_gimple.program_stdout_linked`.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple


_PROG = (
    'def main():\n'
    '    d: dict[str, int] = {"bcd": 42}\n'
    '    s = "abcdef"\n'
    '    k = "bcd"\n'
    '    print(d[%s])\n'
    'main()\n'
)


def _main_body(key_expr: str) -> list[str]:
    """The lines of `main` between the dict's setup and its destroy."""
    c = compile_to_gimple(_PROG % key_expr, do_imports=False).splitlines()
    start = next(i for i, line in enumerate(c)
                 if 'mojo_dict_init (&_owned_storage1_d)' in line)
    end = next(i for i, line in enumerate(c)
               if i > start and 'mojo_dict_destroy (d)' in line)
    return c[start:end + 1]


def test_slice_key_is_not_pointer_arithmetic_on_the_dict():
    body = _main_body('s[1:4]')
    text = "\n".join(body)
    assert not re.search(r"\(MojoDict \*\)\s*\(?\s*_t\d+\s*\+", text), (
        "slice key lowered as pointer arithmetic on the dict:\n" + text)
    assert not re.search(r"\(int64_t\)\s*d\b", text), (
        "the dict was cast to an integer for a slice bound:\n" + text)


def test_slice_key_reaches_the_boxed_string_key_lookup():
    body = _main_body('s[1:4]')
    text = "\n".join(body)
    assert re.search(r"mojo_dict_subscript_boxed \(d, _t\d+\)", text), (
        "slice key does not reach mojo_dict_subscript_boxed:\n" + text)


def test_literal_and_named_and_upper_keys_keep_the_boxed_lookup():
    # Pins: the shapes that were already correct keep the same lowering.
    for key_expr in ('"bcd"', 'k', 's.upper()'):
        text = "\n".join(_main_body(key_expr))
        assert re.search(r"mojo_dict_subscript_boxed \(d, \w+\)", text), (
            "%s lost its boxed lookup:\n%s" % (key_expr, text))


def _lines_matching(body: list[str], pattern: str) -> list[int]:
    return [i for i, line in enumerate(body) if re.search(pattern, line)]


def test_fresh_key_is_adopted_then_freed_behind_its_lookup():
    # Pins the lifetime order: lookup, then the dict-owned copy, then the free
    # of the fresh temp. A free before the adopt would hand the copy a freed key.
    for key_expr in ('s[1:4]', 's.upper()'):
        body = _main_body(key_expr)
        look = _lines_matching(body, r"mojo_dict_subscript_boxed \(d, _t\d+\)")
        adopt = _lines_matching(body, r"_t\d+ = mojo_dict_adopt_key \(d, _t\d+\)")
        assert look and adopt, (
            "%s: no lookup/adopt pair:\n%s" % (key_expr, "\n".join(body)))
        m = re.search(r"mojo_dict_adopt_key \(d, (_t\d+)\)", body[adopt[0]])
        key = m.group(1)
        free = _lines_matching(body, r"^\s*free \(%s\);" % key)
        assert free and free[0] > adopt[0] > look[0], (
            "%s: fresh key %s not freed after its lookup:\n%s"
            % (key_expr, key, "\n".join(body)))
        # The record re-reads the OWNED copy, never the freed temp.
        reread = [line for line in body if "mojo_dict_slot_boxed (d," in line]
        assert reread and all(key not in line for line in reread), (
            "%s: a re-read still names the freed temp %s:\n%s"
            % (key_expr, key, "\n".join(body)))


def test_named_key_is_neither_copied_nor_freed():
    text = "\n".join(_main_body('k'))
    assert "mojo_dict_adopt_key" not in text, text
    assert not re.search(r"free \(k\)", text), text


def test_slice_key_linked_run_prints_the_cpython_answer():
    from test_gimple import program_stdout_linked
    src = (
        'def main():\n'
        '    d: dict[str, int] = {"bcd": 42}\n'
        '    s = "abcdef"\n'
        '    print(d[s[1:4]])\n'
        'main()\n'
    )
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == "42", stdout


def test_slice_key_read_then_reread_survives_the_key_free():
    # `x = d[s[1:4]]; print(x)` re-reads the record AFTER the fresh key temp
    # is freed; the re-read must go through the dict-owned copy and print 42.
    from test_gimple import program_stdout_linked
    src = (
        'def main():\n'
        '    d: dict[str, int] = {"bcd": 42}\n'
        '    s = "abcdef"\n'
        '    x = d[s[1:4]]\n'
        '    print(x)\n'
        '    print(x + 1)\n'
        'main()\n'
    )
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.split() == ["42", "43"], stdout


def test_slice_key_linked_loop_sum_matches_cpython():
    from test_gimple import program_stdout_linked
    src = (
        'def main():\n'
        '    d: dict[str, int] = {"bcd": 42}\n'
        '    s = "abcdef"\n'
        '    total = 0\n'
        '    for i in range(1000):\n'
        '        total = total + d[s[1:4]]\n'
        '    print(total)\n'
        'main()\n'
    )
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.strip() == str(1000 * 42), stdout


def test_fresh_key_on_str_and_double_values_linked_runs():
    # The str and double value reads return by copy/dict-owned value, so the
    # fresh key is freed straight after them; this pins the answers in a loop.
    from test_gimple import program_stdout_linked
    src_str = (
        'def main():\n'
        '    d: dict[str, str] = {"bcd": "xyz"}\n'
        '    s = "abcdef"\n'
        '    total = 0\n'
        '    for i in range(1000):\n'
        '        total = total + len(d[s[1:4]])\n'
        '    print(total)\n'
        '    print(d[s[1:4]])\n'
        'main()\n'
    )
    out, _c, err = program_stdout_linked(src_str)
    assert not err, err
    assert out.split() == ["3000", "xyz"], out
    src_dbl = (
        'def main():\n'
        '    d: dict[str, float] = {"bcd": 2.5}\n'
        '    s = "abcdef"\n'
        '    total = 0.0\n'
        '    for i in range(1000):\n'
        '        total = total + d[s[1:4]]\n'
        '    print(total)\n'
        'main()\n'
    )
    out, _c, err = program_stdout_linked(src_dbl)
    assert not err, err
    assert out.strip() == "2500.0", out


if __name__ == "__main__":
    failures = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except AssertionError as e:
                failures += 1
                print("FAIL", name, str(e)[:800])
    sys.exit(1 if failures else 0)
