"""Regression (contextlib exit-wrapper, return naming an except binding): a `return <expr>` that
NAMES the exception bound by `except ... as <name>`, inside a compiled
coroutine body.

Lib/contextlib.py's _AsyncGeneratorContextManager.__aexit__ does

    except StopAsyncIteration as exc:
        return exc is not value

and once the attribute-assignment wall (part3) is past, the coroutine is
refused with

    every `return` must carry a value of one consistent supported type

because the handler-bound name has no inferred ctype at the return. The same
handler returning False (not naming the binding) compiles, and the identical
expression outside a handler compiles — only the handler binding is untyped.

Compile-only: the coroutine must compile and emit a co_await.

Run:  python3 test_regress_codegen_contextlib_part5_p4_except_binding_return.py
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''async def tick():
    pass

async def check(value):
    try:
        await tick()
    except BaseException as exc:
        return exc is not value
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


def test_return_naming_the_except_binding_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='except_binding_return.mojo')
    except Exception as e:
        check('return naming the `except ... as` binding compiles', False,
              f'exception: {e}')
        return
    check('return naming the `except ... as` binding compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'one consistent supported type' not in cpp_code,
          f'cpp_len={len(cpp_code or "")}')


SRC_HANDLERS = r'''async def tick():
    pass

async def check(value):
    try:
        await tick()
    except ValueError as e:
        return e is not value
    except BaseException as exc:
        return exc == value
    return False

def main():
    pass
'''

SRC_CMP = r'''async def tick():
    pass

async def cmp_or_int(x):
    await tick()
    if x > 0:
        return x < 3
    return 0

def main():
    pass
'''


def test_handlers_and_trailing_return_agree_on_one_ctype():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC_HANDLERS, filename='except_binding_handlers.mojo')
    except Exception as e:
        check('several handlers and a trailing `return False` agree', False,
              f'exception: {e}')
        return
    check('several handlers and a trailing `return False` agree',
          bool(cpp_code) and 'co_await' in cpp_code and
          'one consistent supported type' not in cpp_code,
          f'cpp_len={len(cpp_code or "")}')


def test_comparison_return_joins_with_word_return():
    # A comparison is a truth value (`_Bool`), and `return 0` is a word: the
    # two must still join, as they did when a comparison was typed by its left
    # operand (int64_t) -- the bool/word slot rule the yield join shares.
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC_CMP, filename='comparison_return.mojo')
    except Exception as e:
        check('comparison return joins with a word return', False,
              f'exception: {e}')
        return
    check('comparison return joins with a word return',
          'co_await' in cpp_code and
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
