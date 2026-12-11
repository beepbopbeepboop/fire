"""Regression (contextlib part5, aclose): `await self.<method>(...)` inside a
compiled async METHOD resolves the receiver `self` to its OWN struct, so the
await dispatches to that struct's `<Struct>.<method>` unit.

Shape (CPython's `AsyncExitStack.aclose`): `self` is declared as the int64_t
word of the coroutine signature, and the receiver-typing call in the await arm
did not pass the owning struct. The receiver then typed as None, the lookup
fell to the unqualified-name scan, and with two classes that each define
`__aexit__` that scan is ambiguous, so the whole function was refused.

Two cases, each compile-only (cheap), each asserting the await names the
receiver's own unit:
  A. the subclass INHERITS `__aexit__`: `self.__aexit__` dispatches to the
     defining class's unit (`Base___aexit__`), not a sibling class's;
  B. the subclass OVERRIDES `__aexit__`: `self.__aexit__` dispatches to the
     subclass's own unit (`CM___aexit__`).

Run:  python3 test_regress_codegen_contextlib_aclose_self_await.py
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


# A second class defines `__aexit__` too, so an untyped `self.__aexit__` is
# ambiguous between the two units. That is the shape that used to refuse.
_INHERITED = '''
class Other:
    async def __aexit__(self, a, b, c):
        return True

class Base:
    async def __aexit__(self, a, b, c):
        return False

class CM(Base):
    async def aclose(self):
        await self.__aexit__(None, None, None)
'''

_OVERRIDDEN = '''
class Other:
    async def __aexit__(self, a, b, c):
        return True

class Base:
    async def __aexit__(self, a, b, c):
        return False

class CM(Base):
    async def __aexit__(self, a, b, c):
        return True

    async def aclose(self):
        await self.__aexit__(None, None, None)
'''


def _compile(src):
    """(cpp_text, None) on success, (None, refusal_message) on refusal."""
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            src, do_imports=False, filename='aclose_self_await.py')
        return cpp, None
    except Exception as e:
        return None, re.sub(r'\s+', ' ', str(e))


def test_inherited_exit_dispatches_to_defining_class():
    cpp, err = _compile(_INHERITED)
    check('inherited __aexit__: module compiles (no refusal)', cpp is not None,
          (err or '')[:300])
    if cpp is None:
        return
    check('inherited __aexit__: await targets Base.__aexit__ unit',
          'co_await _mojoasync_Base___aexit___Awaiter' in cpp,
          'no `co_await _mojoasync_Base___aexit___Awaiter` in output')


def test_overridden_exit_dispatches_to_own_class():
    cpp, err = _compile(_OVERRIDDEN)
    check('overridden __aexit__: module compiles (no refusal)', cpp is not None,
          (err or '')[:300])
    if cpp is None:
        return
    check('overridden __aexit__: await targets CM.__aexit__ unit',
          'co_await _mojoasync_CM___aexit___Awaiter' in cpp,
          'no `co_await _mojoasync_CM___aexit___Awaiter` in output')


def run_all():
    test_inherited_exit_dispatches_to_defining_class()
    test_overridden_exit_dispatches_to_own_class()
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
