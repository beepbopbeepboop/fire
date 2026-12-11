"""Regression (contextlib exit-wrapper part5-part1): a LOCAL named `cls` that
holds a runtime class value, read as `cls.<attr>` from an ordinary (non
classmethod) method. Lib/contextlib.py's AsyncExitStack.enter_async_context
does `cls = type(cm)` then `_enter = cls.__aenter__`, and because the local
is spelled `cls` the coroutine emitter routes the read through the
`cls.<attr>` classmethod class-attribute redirect, which refuses a method of
ANY other class:

    cls.__aenter__: only a class-level attribute assigned in the enclosing
    class's own body is supported for `cls.<attr>` reads ...

Today the coroutine is refused for that reason. This is the first wall
behind part2's `type(x)` builtin.

Compile-only: the cpp coroutine backend must accept the class (no
"cannot compile module" refusal) and emit a co_await.

Run:  python3 test_regress_codegen_contextlib_part5_p1_cls_local_attr.py
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''async def tick():
    pass

class Stack:
    async def __aenter__(self):
        await tick()
        return self

    async def __aexit__(self, *exc_info):
        await tick()
        return None

    async def enter_one(self, cm):
        cls = cm
        _enter = cls.__aenter__
        _exit = cls.__aexit__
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


def test_local_named_cls_reads_compile():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='cls_local_attr.mojo')
    except Exception as e:
        check('local named `cls` attribute read compiles', False,
              f'exception: {e}')
        return
    check('local named `cls` attribute read compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'class-level attribute' not in cpp_code,
          f'cpp_len={len(cpp_code or "")}')


# The receiver half: a REAL @classmethod's `cls` still takes the classmethod
# class-attribute redirect (a class-level attribute of the enclosing class),
# and must not be routed through the run-time class-word lookup that a
# body-local `cls` uses.
SRC_RECEIVER = r'''async def tick():
    pass

class Reg:
    TAG = 5

    @classmethod
    async def get(cls):
        _tag = cls.TAG
        await tick()
        return 0

def main():
    pass
'''


def test_classmethod_receiver_cls_attr_keeps_class_redirect():
    try:
        _c, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC_RECEIVER, filename='cls_receiver_attr.mojo')
    except Exception as e:
        check('classmethod receiver `cls.<attr>` keeps class redirect', False,
              f'exception: {e}')
        return
    check('classmethod receiver `cls.<attr>` keeps class redirect',
          bool(cpp_code) and 'co_await' in cpp_code and
          'mojo_classobj_tag(cls)' not in cpp_code,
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
