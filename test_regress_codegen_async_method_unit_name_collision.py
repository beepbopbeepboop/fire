"""Regression (bug-codegen-async-method-unit-name-colli): two classes that each
define an `async def` with the same method name.

Before the fix, module_gen's async pass 2 registered every struct method under
its BARE name, and the unit base was derived from that bare name too. Two
classes' `m` therefore emitted `_mojoasync_m_impl` TWICE with different bodies
(a C++ redefinition: the module could not build), and both awaits resolved to
the same slot.

After the fix each method unit is named after its defining struct
(`_mojoasync_<Struct>_<m>`) and registered under `<Struct>.<m>`. An await
resolves its receiver's static struct type to that key. A receiver whose type
is unknown, or whose known struct has no async method of that name, is refused
(RuntimeError from the module compile) rather than dispatched to some other
class's unit.

Compile-only: the cpp coroutine backend's emitted text is what is checked.
"""
import os
import re
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

# The reproducer of the async-method unit-name collision (two classes, one
# method name, both `async def`).
TWO_CLASSES_SRC = r'''class A:
    async def m(self, x: Int) -> Int:
        return x + 1

class B:
    async def m(self, x: Int) -> Int:
        return x + 100

async def main_async() -> Int:
    a = A()
    b = B()
    p = await a.m(1)
    q = await b.m(1)
    return p + q
'''

# An untyped receiver: nothing says which class `r` is, and two classes
# define an async `m`. Must be refused, not dispatched to either unit.
AMBIGUOUS_RECEIVER_SRC = r'''class A:
    async def m(self, x: Int) -> Int:
        return x + 1

class B:
    async def m(self, x: Int) -> Int:
        return x + 100

async def use(r) -> Int:
    return await r.m(1)

async def main_async() -> Int:
    a = A()
    return await use(a)
'''

# A receiver whose static type is a known class with a SYNC `m`, while some
# other class has an async `m`. The await must not bind to the other class's
# async unit.
KNOWN_RECEIVER_NO_ASYNC_METHOD_SRC = r'''class A:
    async def m(self, x: Int) -> Int:
        return x + 1

class C:
    def m(self, x: Int) -> Int:
        return x

async def main_async() -> Int:
    c = C()
    return await c.m(1)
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


def _compile_cpp(src, label):
    _c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
        src, filename=f'{label}.mojo')
    return cpp_code or ''


def _impl_definitions(cpp_code):
    """Names of every `_impl` DEFINITION (not a call) in the emitted C++."""
    return re.findall(r'^static \w+ (\w+_impl) \(', cpp_code, re.M)


def _unit_body(cpp_code, impl_name):
    """The text of one `_impl` definition, from its header to the closing
    brace at column 0."""
    lines = cpp_code.splitlines()
    start = next((i for i, ln in enumerate(lines)
                  if re.match(rf'^static \w+ {re.escape(impl_name)} \(', ln)), None)
    if start is None:
        return ''
    end = next((j for j in range(start + 1, len(lines)) if lines[j] == '}'), len(lines))
    return '\n'.join(lines[start:end + 1])


def test_two_classes_get_two_distinct_method_units():
    cpp_code = _compile_cpp(TWO_CLASSES_SRC, 'two_classes')
    defs = _impl_definitions(cpp_code)
    check('each class method has its own _impl definition (no duplicate symbol)',
          len(defs) == len(set(defs)) and '_mojoasync_A_m_impl' in defs
          and '_mojoasync_B_m_impl' in defs,
          f'definitions={defs}')


def test_each_unit_keeps_its_own_body():
    cpp_code = _compile_cpp(TWO_CLASSES_SRC, 'two_bodies')
    a_body = _unit_body(cpp_code, '_mojoasync_A_m_impl')
    b_body = _unit_body(cpp_code, '_mojoasync_B_m_impl')
    check('A.m unit body is A\'s (x + 1), not B\'s',
          '+ 1' in a_body and '+ 100' not in a_body,
          f'a_body={a_body[:200]!r}')
    check('B.m unit body is B\'s (x + 100), not A\'s',
          '+ 100' in b_body and not re.search(r'\+ 1\b(?!00)', b_body),
          f'b_body={b_body[:200]!r}')


def test_each_await_calls_its_own_receivers_unit():
    cpp_code = _compile_cpp(TWO_CLASSES_SRC, 'two_awaits')
    await_lines = [ln for ln in cpp_code.splitlines() if 'co_await' in ln]
    a_line = next((ln for ln in await_lines if '(a)' in ln), '')
    b_line = next((ln for ln in await_lines if '(b)' in ln), '')
    check('await a.m(1) calls _mojoasync_A_m_impl with a as the receiver',
          '_mojoasync_A_m_impl ((int64_t)(intptr_t)(a), 1)' in a_line,
          f'line={a_line.strip()[:160]!r}')
    check('await b.m(1) calls _mojoasync_B_m_impl with b as the receiver',
          '_mojoasync_B_m_impl ((int64_t)(intptr_t)(b), 1)' in b_line,
          f'line={b_line.strip()[:160]!r}')


def test_ambiguous_receiver_is_refused():
    try:
        _compile_cpp(AMBIGUOUS_RECEIVER_SRC, 'ambiguous')
    except RuntimeError as e:
        check('await on an untyped receiver with two async `m` is refused',
              'use' in str(e), f'message={str(e)[:200]!r}')
        return
    check('await on an untyped receiver with two async `m` is refused',
          False, 'compiled without refusal')


def test_known_receiver_without_async_method_is_refused():
    try:
        _compile_cpp(KNOWN_RECEIVER_NO_ASYNC_METHOD_SRC, 'known_miss')
    except RuntimeError as e:
        check('await on a known receiver whose method is sync is refused, not sent to another class\'s async m',
              'main_async' in str(e), f'message={str(e)[:200]!r}')
        return
    check('await on a known receiver whose method is sync is refused, not sent to another class\'s async m',
          False, 'compiled without refusal')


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
