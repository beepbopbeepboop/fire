"""Regression: a None returned from a function inferred as returning `char *`
must be falsy in `or`/truthiness (not treated as a non-empty C string).

Root cause: `mojo_word_str_view` leaves a None box as the box pointer, and
`mojo_truthy_cstr` dereferenced that pointer's bytes as a C string, so the
None read as truthy. The pydiff case params/33_falsy_returns_default.py
exposed it (its `get_name() or "anonymous"` returned None for the None case).
"""

import os
import subprocess
import sys

sys.path.insert(0, '.')
import test_gimple_runner as R


def _run(src: str) -> str:
    exe = R.compile_mojo_to_gimple_exe(src, filename='reg.mojo')
    try:
        r = subprocess.run([exe], capture_output=True, text=True)
    finally:
        try:
            os.unlink(exe)
        except OSError:
            pass
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_none_from_str_returning_fn_is_falsy_in_or():
    # A function that returns strings but also returns None: the None must not
    # be treated as a truthy C string by `or`.
    src = r'''
def get_name(flag):
    if flag == 1:
        return "ann"
    if flag == 2:
        return ""
    return None

def main():
    for f in [1, 2, 3]:
        print(get_name(f) or "anonymous")

main()
'''
    assert _run(src) == "ann\nanonymous\nanonymous\n"


def test_none_str_returning_fn_truthiness():
    # Direct truthiness / if-not on a None that came through a str-returning
    # function.
    src = r'''
def maybe(flag):
    if flag:
        return "hi"
    return None

def main():
    print(bool(maybe(1)))
    print(bool(maybe(0)))
    if maybe(0):
        print("bad")
    else:
        print("ok")
    if not maybe(0):
        print("falsy")

main()
'''
    assert _run(src) == "True\nFalse\nok\nfalsy\n"


if __name__ == '__main__':
    test_none_from_str_returning_fn_is_falsy_in_or()
    test_none_str_returning_fn_truthiness()
    print('PASS')
