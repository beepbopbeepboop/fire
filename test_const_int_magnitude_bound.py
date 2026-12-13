#!/usr/bin/env python3
"""Regression for the unbounded compile-time integer magnitude bug
(CODEGEN_const_pow_tower_unbounded_magnitude).

A deeply nested integer power tower in source — `((2**1000)**1000)**1000)**1000`
— used to exhaust the compiler's memory: every compile-time evaluation site
(`eval_const_int`'s `*`/`**`, the bignum collector's `_pv_const_int`) computed
each level exactly and had no bound on the magnitude of the result, and nesting
compounds (2**1e6 bits, then 2**1e9, then 2**1e12). The policy now lives in ONE
helper, `comptime.const_int_op`, which predicts the bit length from the operands
before computing and declines past `CONST_INT_MAX_BITS`; every site routes
through it, and a declined fold answers None, which each caller already treats
as "no fold / no evidence".

Checks:
  1. The power tower folds to None through `eval_const_int` (in-process; before
     the fix this process exhausts memory, which the memslot ceiling turns into
     a failure).
  2. `const_int_op` is exact below the bound and declines exactly at it.
  3. The bignum collector's `_pv_const_int` declines the same tower, and still
     answers exactly for shapes the policy admits (`-2 ** 100`).
  4. Sequence repetition (`[0] * 2**40`) declines instead of allocating.
  5. The doc's named case: `fire.py --dump` of the four-line source COMPLETES
     under a 4 GB memslot reservation (a RESOURCE kill or a hang fails it).
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fire_compiler as N  # noqa: E402
from mojo.middle import comptime  # noqa: E402
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402

FIRE = os.path.join(HERE, 'fire.py')
MEMSLOT = os.path.join(HERE, 'tools', 'memslot.py')

TOWER_SRC = '''\
def f(a):
    return a < 0


def main():
    print(f((((2 ** 1000) ** 1000) ** 1000) ** 1000))
'''


def _lit(v):
    return N.IntLiteral(v)


def _pow(a, b):
    return N.BinaryOp('**', a, b)


def _tower():
    # ((((2 ** 1000) ** 1000) ** 1000) ** 1000)
    t = _pow(_lit(2), _lit(1000))
    for _ in range(3):
        t = _pow(t, _lit(1000))
    return t


def check_tower_declined():
    v = comptime.eval_const_int(_tower(), {})
    if v is not None:
        return f'eval_const_int(tower) = {v.bit_length()}-bit int, want None'
    return None


def check_policy_exact_and_boundary():
    bound = comptime.CONST_INT_MAX_BITS
    for a in (-7, -2, -1, 0, 1, 2, 3, 10, 1000):
        for b in (0, 1, 2, 5, 40):
            want = a ** b
            got = comptime.const_int_op('**', a, b)
            if got != want:
                return f'const_int_op(**, {a}, {b}) = {got}, want {want}'
    if comptime.const_int_op('**', 2, bound - 1) != 2 ** (bound - 1):
        return '2 ** (bound-1) declined; the bound must admit it'
    if comptime.const_int_op('**', 2, bound) is not None:
        return '2 ** bound (bound+1 bits) was not declined'
    if comptime.const_int_op('*', 1 << 3000, 1 << 3000) is not None:
        return 'a product past the bound was not declined'
    if comptime.const_int_op('*', 1 << 1000, 1 << 1000) != 1 << 2000:
        return 'a product within the bound was not exact'
    if comptime.const_int_op('<<', 1, bound) is not None:
        return '1 << bound was not declined'
    if comptime.const_int_op('<<', 3, 10) != 3 << 10:
        return '3 << 10 not exact'
    if comptime.const_int_op('**', 2, -1) is not None:
        return '2 ** -1 must decline (a float in Python), it returned an int'
    if comptime.const_int_op('**', 0, 10 ** 9) != 0:
        return '0 ** big was not 0'
    # The mild tower the runtime CAN compute stays an exact fold.
    v = comptime.eval_const_int(
        _pow(_pow(_lit(2), _lit(10)), _lit(10)), {})
    if v != 2 ** 100:
        return f'(2**10)**10 folded to {v}, want {2 ** 100}'
    return None


def check_collector_declines():
    from mojo.backend_gimple.emit_infra import _pv_const_int
    t = _tower()
    if _pv_const_int(t, 0) is not None:
        return '_pv_const_int(tower) did not decline'
    neg = N.UnaryOp('-', _pow(_lit(2), _lit(100)))
    if _pv_const_int(neg, 0) != -(2 ** 100):
        return '_pv_const_int(-2 ** 100) not exact'
    shl = N.BinaryOp('<<', _lit(1), _lit(70))
    if _pv_const_int(shl, 0) != 1 << 70:
        return '_pv_const_int(1 << 70) not exact'
    return None


def check_sequence_repeat_declines():
    big = N.BinaryOp('*', N.ListExpr([_lit(0)]), _lit(2 ** 40))
    if comptime.eval_const(big, {}) is not None:
        return '[0] * 2**40 was materialised instead of declined'
    small = N.BinaryOp('*', N.ListExpr([_lit(0)]), _lit(3))
    if comptime.eval_const(small, {}) != [0, 0, 0]:
        return '[0] * 3 not exact'
    return None


def check_dump_completes(tmp):
    src = os.path.join(tmp, 'tower.mojo')
    with open(src, 'w') as fh:
        fh.write(TOWER_SRC)
    cmd = [sys.executable, MEMSLOT, '--gb', '4', '--label', 'const-tower',
           '--', sys.executable, FIRE, '--dump', src]
    try:
        d = subprocess.run(cmd, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S,
                           cwd=tmp)
    except subprocess.TimeoutExpired:
        return 'fire.py --dump of the power tower hung (>600 s)'
    if d.returncode != 0:
        tail = (d.stdout + d.stderr)[-800:]
        return f'fire.py --dump exit {d.returncode}:\n{tail}'
    return None


def main():
    import tempfile
    checks = [
        ('tower_declined', check_tower_declined),
        ('policy_exact_and_boundary', check_policy_exact_and_boundary),
        ('collector_declines', check_collector_declines),
        ('sequence_repeat_declines', check_sequence_repeat_declines),
    ]
    failures = 0
    for name, fn in checks:
        err = fn()
        if err:
            print(f'FAIL {name}: {err}')
            failures += 1
        else:
            print(f'PASS {name}')
    with tempfile.TemporaryDirectory() as tmp:
        err = check_dump_completes(tmp)
        if err:
            print(f'FAIL dump_completes: {err}')
            failures += 1
        else:
            print('PASS dump_completes')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
