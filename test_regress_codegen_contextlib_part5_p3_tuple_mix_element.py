"""Regression (contextlib exit-wrapper part5-part3, Acceptance second half): a
TUPLE literal mixing an attribute read, a plain identifier and a `None`,
inside a compiled coroutine body.

The companion test test_regress_codegen_contextlib_part5_p3_tuple_attr_element.py
covers the reduced `exc, exc, exc.__traceback__` shape. This one covers the
mixed shape the doc asks for: `None, exc, exc.__traceback__` (the `type(exc)`
slot is supplied by the sibling part2, so `None` stands in for it here).
Before the element typer fell back to the boxed word, the attribute read off
the untyped parameter refused the whole coroutine:

    an element of a list-literal argument of a compiled-generator call has a
    value kind that cannot be resolved in a coroutine body

Compile-only: the coroutine must compile and emit a co_await.

Run:  python3 test_regress_codegen_contextlib_part5_p3_tuple_mix_element.py
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''async def tick():
    pass

async def gather(exc):
    details = None, exc, exc.__traceback__
    await tick()
    return 0

def main():
    pass
'''

_PASS = 0
_FAIL = 0


def check(name, cond, detail=''):
    global _PASS, _FAIL
    if cond:
        print(f'PASS  {name}')
        _PASS += 1
    else:
        print(f'FAIL  {name}  {detail}')
        _FAIL += 1


def test_mixed_tuple_with_attribute_read_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='tuple_mix_element.mojo')
    except Exception as e:
        check('mixed tuple (None, identifier, attribute read) compiles', False,
              f'exception: {e}')
        return
    check('mixed tuple (None, identifier, attribute read) compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'value kind that cannot be resolved' not in cpp_code,
          f'cpp_len={len(cpp_code or "")}')


def run_all():
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, f'exception: {e}')
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
