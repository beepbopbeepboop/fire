"""Regression (contextlib exit-wrapper part5-part3): a TUPLE literal whose
elements are attribute reads, inside a compiled coroutine body.

Lib/contextlib.py's AsyncExitStack.__aexit__ builds

    exc_details = type(exc), exc, exc.__traceback__

and today the coroutine is refused with

    an element of a list-literal argument of a compiled-generator call has a
    value kind that cannot be resolved in a coroutine body

(the tuple is lowered through the flat list-literal builder, whose element
typer cannot infer a MemberExpr). A bare attribute read compiles, and a LIST
literal of attribute reads compiles; only the tuple-of-attributes refuses.

Compile-only: the coroutine must compile and emit a co_await.

Run:  python3 test_regress_codegen_contextlib_part5_p3_tuple_attr_element.py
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
    details = exc, exc, exc.__traceback__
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


def test_tuple_of_attribute_reads_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='tuple_attr_element.mojo')
    except Exception as e:
        check('tuple literal of attribute reads compiles', False,
              f'exception: {e}')
        return
    check('tuple literal of attribute reads compiles',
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
