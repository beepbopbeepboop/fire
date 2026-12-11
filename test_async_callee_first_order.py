"""Unit regression for `exprtypes.async_callee_first_order` (contextlib
exit-wrapper part5-part5).

The part5-part5 fix lowered pending async functions callee-first instead of
in plain name order, because module_gen's async pass 2 only resolves an
`await <call>` against units it has already registered in `_async_api`.
`__aexit__` sorts before `athrow`, so `await self.gen.athrow(value)` was
refused until `Gen.athrow` was lowered first.

The integration shape is covered by
`test_regress_codegen_contextlib_part5_p5_await_field_method.py`; this test
pins the ordering helper's own documented guarantees directly, fast and
without a codegen run:

- a callee reached through a field receiver (`self.gen.athrow(...)`) and
  through a bare name is lowered before its awaiter;
- dependencies are transitive;
- input order is preserved where no dependency forces a move;
- a mutual-recursion cycle and a self-call neither drop, duplicate, nor
  hang (the back edge is broken);
- a member call over-approximates by callee NAME: every pending unit with
  that name precedes the caller.

Without that branch's change `async_callee_first_order` does not exist
(import fails) and, with the helper reduced to the old name-order walk, the
field-receiver assertion below (`athrow` before `__aexit__`) fails.

Run:  python3 test_async_callee_first_order.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fire_compiler as N

try:
    from mojo.middle.exprtypes import async_callee_first_order
except Exception as _import_error:  # the pre-fix tree has no such helper
    async_callee_first_order = None
    _IMPORT_DETAIL = repr(_import_error)
else:
    _IMPORT_DETAIL = ''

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


def _await_call(func):
    return N.ReturnStmt(value=N.AwaitExpr(value=N.CallExpr(func=func, args=[])))


def _fn(name, calls=()):
    """An async FunctionDef whose body awaits each given call target."""
    return N.FunctionDef(
        name=name, params=[], return_type=None,
        body=[_await_call(c) for c in calls], is_async=True)


def _ident(name):
    return N.IdentExpr(name)


def _member(obj, member):
    return N.MemberExpr(obj=obj, member=member)


def _order(items):
    if async_callee_first_order is None:
        return None
    return async_callee_first_order(items)


def _keys(ordered):
    return [key for key, _fn in ordered] if ordered is not None else None


def test_helper_exists():
    check('async_callee_first_order is importable',
          async_callee_first_order is not None, _IMPORT_DETAIL)


def test_field_receiver_callee_comes_first():
    # The doc's shape, in the name-sorted input order module_gen used:
    # `__aexit__` (awaiting `self.gen.athrow`) sorts before `athrow`.
    aexit = _fn('__aexit__', [
        _member(_member(_ident('self'), 'gen'), 'athrow')])
    athrow = _fn('athrow')
    ordered = _order([('Manager.__aexit__', aexit), ('Gen.athrow', athrow)])
    check('field-receiver callee is lowered before its awaiter',
          _keys(ordered) == ['Gen.athrow', 'Manager.__aexit__'],
          f'got {_keys(ordered)}')


def test_bare_name_callee_comes_first():
    caller = _fn('caller', [_ident('callee')])
    callee = _fn('callee')
    ordered = _order([('caller', caller), ('callee', callee)])
    check('bare-name callee is lowered before its caller',
          _keys(ordered) == ['callee', 'caller'], f'got {_keys(ordered)}')


def test_transitive_dependencies():
    a = _fn('a', [_ident('b')])
    b = _fn('b', [_ident('c')])
    c = _fn('c')
    ordered = _order([('a', a), ('b', b), ('c', c)])
    check('transitive callees come first, deepest first',
          _keys(ordered) == ['c', 'b', 'a'], f'got {_keys(ordered)}')


def test_no_dependency_preserves_input_order():
    items = [('alpha', _fn('alpha')), ('beta', _fn('beta')),
             ('gamma', _fn('gamma'))]
    ordered = _order(items)
    check('input order is preserved without dependencies',
          _keys(ordered) == ['alpha', 'beta', 'gamma'],
          f'got {_keys(ordered)}')


def test_mutual_recursion_neither_drops_nor_hangs():
    a = _fn('a', [_ident('b')])
    b = _fn('b', [_ident('a')])
    ordered = _order([('a', a), ('b', b)])
    # Back edge broken at the cycle: visiting `a` emits `b` first.
    check('mutual recursion keeps every item exactly once',
          _keys(ordered) == ['b', 'a'], f'got {_keys(ordered)}')


def test_self_recursion_is_a_noop():
    f = _fn('f', [_ident('f')])
    ordered = _order([('f', f)])
    check('self-recursive unit stays single and in place',
          _keys(ordered) == ['f'], f'got {_keys(ordered)}')


def test_member_call_overapproximates_by_name():
    caller = _fn('caller', [_member(_ident('recv'), 'm')])
    items = [('caller', caller), ('A.m', _fn('m')), ('B.m', _fn('m'))]
    ordered = _order(items)
    check('every same-named unit precedes a member-call caller',
          _keys(ordered) == ['A.m', 'B.m', 'caller'],
          f'got {_keys(ordered)}')


def run_all():
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, f'exception: {e!r}')
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
