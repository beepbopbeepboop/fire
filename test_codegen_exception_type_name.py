"""Regression: `type(e).__name__` on an `except ... as e` binding reports the
caught exception's class name, not `str`.

A handler-bound exception is represented as its message string (`char *`) in
the compiled runtime, so `type(e).__name__` classified that word as a string.
The binding now snapshots the caught exception's runtime type tag at handler
entry and names it through the runtime's tag->class-name table (builtin names
there, compiled user exception classes registered by their module constructor).

The repro is compared against CPython: the `%c` OverflowError and TypeError
from the error contract, a raised ValueError, a nested handler catching a
different exception (the outer binding's tag must not be overwritten), and a
user-defined exception caught through `except Exception as e`.

Run:  python3 test_codegen_exception_type_name.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_gimple import program_stdout, cpython_stdout   # noqa: E402

_BUILTIN_SRC = '''\
def main():
    try:
        "%c" % -1
    except OverflowError as e:
        print(type(e).__name__)
    try:
        "%c" % 233.5
    except TypeError as e:
        print(type(e).__name__)
        try:
            raise ValueError("inner")
        except ValueError:
            pass
        print(type(e).__name__)
    try:
        raise ValueError("boom")
    except ValueError as e:
        print(type(e).__name__)
main()
'''

_USER_SRC = '''\
class MyError(Exception):
    pass

def main():
    try:
        raise MyError("custom")
    except Exception as e:
        print(type(e).__name__)
main()
'''


def _check_matches_cpython(src, expected_lines):
    want = cpython_stdout(src)
    assert want is not None, "CPython does not run the fixture"
    assert want.splitlines() == expected_lines, want
    got, _c_src, err = program_stdout(src)
    assert not err, err
    assert got == want, f"compiled stdout {got!r} != CPython {want!r}"


def test_builtin_exception_type_name_matches_cpython():
    _check_matches_cpython(
        _BUILTIN_SRC,
        ['OverflowError', 'TypeError', 'TypeError', 'ValueError'])


def test_user_exception_type_name_matches_cpython():
    _check_matches_cpython(_USER_SRC, ['MyError'])


def run_all():
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:                              # noqa: BLE001
                failures += 1
                print(f'FAIL  {name}: {type(e).__name__}: {e}')
            else:
                print(f'PASS  {name}')
    return failures == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
