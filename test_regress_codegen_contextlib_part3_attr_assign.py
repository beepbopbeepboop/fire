"""Regression (contextlib exit-wrapper part3): an attribute assignment target
(`obj.attr = value`) inside a compiled coroutine body. Lib/contextlib.py's
_AsyncGeneratorContextManager.__aexit__ and AsyncExitStack.__aexit__ both do
this (e.g. `new_exc.__context__ = old_exc`, `value.__traceback__ = tb`); today
the coroutine is refused with "only a plain identifier assignment target is
supported".

Compile-only: the cpp coroutine backend must accept the coroutine (no
"cannot compile module" refusal) and emit a co_await.

Run:  python3 test_regress_codegen_contextlib_part3_attr_assign.py
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''class Box:
    pass

async def tick():
    pass

async def set_tb(o, v):
    await tick()
    o.a = v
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


def test_attr_assign_target_in_coroutine_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='attr_assign.mojo')
    except Exception as e:
        check('attribute assignment target in a coroutine body compiles', False,
              f'exception: {e}')
        return
    check('attribute assignment target in a coroutine body compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'plain identifier assignment target' not in cpp_code,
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
