#!/usr/bin/env python3
"""Regressions for CODEGEN_a_parameter_and_its_default_or_its_namesake.

1. A container default whose body rebinds the parameter to a scalar string:

       def g(r=()):
           r = "a"
           return r
       print(g())

   The slot held both a MojoList pointer and a char pointer without a tag,
   so the compiled program printed/crashed through the wrong representation.

2. A free function and a method sharing a bare name:

       def names(stmt, roots): ...
       class C:
           def names(self, stmt, roots): ...

   The method resolved its `stmt` parameter from the free function's
   inferred row (`char *` from the `"a"` argument), so `1 in roots` compared
   a pointer against integer set elements and answered False.

Both run the compiled program and compare against CPython.
Run:  python3 test_codegen_param_default_and_namesake.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_gimple


CASES = {
    'container_default_rebound_to_string': '''\
def g(r=()):
    r = "a"
    return r
print(g())
''',
    'container_default_branch_and_explicit_args': '''\
def g(flag, r=()):
    if flag:
        r = "a"
    return r
print(g(0), g(1), g(1, ()), g(0, "x"))
print(g(1, (1, 2)), g(0, {"k": 1}))
''',
    'method_and_free_function_same_name': '''\
def names(stmt, roots):
    roots = set(roots or ())
    return stmt in roots, len(roots)
class C:
    def names(self, stmt, roots):
        roots = set(roots or ())
        return stmt in roots, len(roots)
print(names("a", ("a",)), C().names(1, (1, 2)))
''',
}


def main() -> int:
    bad = 0
    for label, src in CASES.items():
        want = test_gimple.cpython_stdout(src)
        got, c_src, err = test_gimple.program_stdout(src)
        if err or got != want:
            bad += 1
            print(f'FAIL {label}: got={got!r} want={want!r} err={err}')
        else:
            print(f'PASS {label}: {got!r}')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
