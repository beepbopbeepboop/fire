#!/usr/bin/env python3
"""Regression: string concatenation on a plain IdentExpr operand inside a
__GIMPLE function must not emit a GIMPLE-invalid null-pointer comparison.

The string-concat lowering emits a NULL guard for IdentExpr operands (a
forwarded None must raise TypeError, not be treated as ""). The guard must be
GIMPLE-safe: comparing a pointer to `((char *)0)` is rejected by gcc -fgimple
inside __GIMPLE function bodies (class methods, nested functions, lambdas),
though the same text is accepted in plain-C top-level code. The guard compares
the pointer as int64_t to 0 instead.

These five corpus programs all exercise string `+` where an IdentExpr string
operand is in a __GIMPLE function (class methods + a closure + a lambda). They
must keep matching CPython.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import pydiff  # noqa: E402

CASES = [
    'classes/07_default_arguments.py',
    'classes/14_objects_in_list.py',
    'classes/32_builder_chaining.py',
    'funcs/01_nested_read_outer.py',
    'funcs/31_function_passed_applied_twice.py',
]


def main() -> int:
    bad = []
    for rel in CASES:
        path = os.path.join(HERE, 'tools', 'pydiff_corpus', rel)
        res = pydiff.run_child(path)
        if res['verdict'] != 'OK':
            print('FAIL  %s: %s' % (rel, res['verdict']))
            print('      ' + pydiff.report(rel, res).replace('\n', '\n      '))
            bad.append(rel)
        else:
            print('ok    %s' % rel)
    print('%d/%d ok, %d failure(s)' % (len(CASES) - len(bad), len(CASES), len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
