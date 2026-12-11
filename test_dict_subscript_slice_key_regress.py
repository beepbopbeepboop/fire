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

Freeing the fresh key temp is NOT part of this test: a dict read records its
key for a deferred `mojo_dict_slot_boxed` re-read (`x = d[k]; print(x)`), so
the key must outlive the lookup. See bugs/gate-native-dumpfull-part12.md.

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
