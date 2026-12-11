"""Regression (contextlib exit-wrapper part4): an `async def __aenter__` that
returns a FIELD of self (`return self.thing`), as in Lib/contextlib.py's
aclosing.__aenter__ and nullcontext.__aenter__. Today the coroutine is refused
with "every `return` must carry a value of one consistent supported type",
because the field's type is not known at the return statement.

Compile-only: the cpp coroutine backend must accept the class (no
"cannot compile module" refusal, no return-type refusal) and emit a co_await.

Run:  python3 test_regress_codegen_contextlib_part4_aenter_field_return.py
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''async def tick():
    pass

class Wrap:
    def __init__(self, thing):
        self.thing = thing

    async def __aenter__(self):
        await tick()
        return self.thing

    async def __aexit__(self, *exc_info):
        await tick()
        return None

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


def test_aenter_returning_field_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='aenter_field.mojo')
    except Exception as e:
        check('__aenter__ returning self.<field> compiles', False,
              f'exception: {e}')
        return
    check('__aenter__ returning self.<field> compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'one consistent supported type' not in cpp_code,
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
