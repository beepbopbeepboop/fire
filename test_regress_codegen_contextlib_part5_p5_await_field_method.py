"""Regression (contextlib exit-wrapper part5-part5): awaiting a compiled
async method through an INSTANCE-FIELD receiver (`await self.gen.athrow(v)`).

Lib/contextlib.py's _AsyncGeneratorContextManager.__aexit__ does

    await self.gen.athrow(value)

The same call WITHOUT `await` compiles (the sync method-call path knows a
field receiver's struct type), but the await lowering only resolves a method
directly on `self` or on a struct-pointer LOCAL, so the awaited field form is
refused with

    only `await asyncio.sleep(<seconds>)`, `await asyncio.sock_recv(<fd>)`,
    or `await <call to another compiled async function this module already
    compiled>` is supported in a compiled async function body (got CallExpr)

Compile-only: the class must compile and emit a co_await.

Run:  python3 test_regress_codegen_contextlib_part5_p5_await_field_method.py
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''class Gen:
    async def athrow(self, value):
        return None

class Manager:
    def __init__(self):
        self.gen = Gen()

    async def __aexit__(self, typ, value, traceback):
        await self.gen.athrow(value)
        return False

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


def test_await_through_an_instance_field_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='await_field_method.mojo')
    except Exception as e:
        check('await of an async method through a field compiles', False,
              f'exception: {e}')
        return
    check('await of an async method through a field compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'await asyncio.sleep' not in cpp_code,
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
