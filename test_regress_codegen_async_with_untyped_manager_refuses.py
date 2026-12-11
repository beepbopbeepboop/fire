"""Regression: `async with` on a manager whose static type is UNKNOWN must not
dispatch its `__aenter__`/`__aexit__` to an arbitrary class's unit.

`make()` is unannotated, so `async with h.make():` has no struct type to pick
the unit with. Two classes each define `__aexit__`, so the unqualified name is
ambiguous. The lowering used to take the FIRST registered `__aexit__` in dict
order (here `Base`'s), while the runtime manager is `Sub`, which overrides it:
the override never runs, and nothing is refused.

Required behaviour: either the shape is refused (a refusal naming the
`async with`), or the exit is dispatched to the manager's own unit. Silently
awaiting `Base.__aexit__` is the failure this test pins.

Compile-only (cheap). Run:  python3 test_regress_codegen_async_with_untyped_manager_refuses.py
"""
import os
import re
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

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


SRC = '''
class Base:
    async def __aenter__(self):
        return self

    async def __aexit__(self, a, b, c):
        return False

class Sub(Base):
    async def __aexit__(self, a, b, c):
        return True

class Holder:
    def make(self):
        return Sub()

async def use(h):
    async with h.make():
        pass
'''


def test_untyped_manager_never_dispatches_to_base_exit():
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, do_imports=False, filename='untyped_with.py')
    except Exception as e:
        msg = re.sub(r'\s+', ' ', str(e))
        check('untyped async-with: refused with a named reason',
              'async with' in msg, msg[:300])
        return
    check('untyped async-with: no silent Base.__aexit__ dispatch',
          'co_await _mojoasync_Base___aexit___Awaiter' not in cpp,
          'compiled, and awaits Base.__aexit__ for a Sub manager')


def run_all():
    test_untyped_manager_never_dispatches_to_base_exit()
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
