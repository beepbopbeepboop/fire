#!/usr/bin/env python3
"""Regression: a generator construction call contributes NOTHING to the
call-site evidence passes — its float/bool arguments reach the body
raw-cast (measured: CPython `1.5\nTrue`, compiled `1\n1`).

The coro pre-pass replaces each top-level generator's FunctionDef with its
`__mgco_<g>_body` before the evidence passes run, so the generator's SOURCE
name was in neither `_free_params` nor `_fn_by_name`: the construction call
sites (`g(1.5)`, `g(True)`) contributed nothing to the scalar-observation
walk, the `_int64_may_hold_float` row was never registered, and the
bool/None call-site tagging never saw the name. The float was plain-cast at
the construction site (`_t2 = (int64_t)1.5`, no `mojo_box_from_double`),
and the bool reached the body as the bare 1.

The three programs below are the doc's measured set. Each must print what
CPython prints, with the oracle measured at test time (the runner's own
`test_generator_matches_cpython` rule) rather than hardcoded. The plain
may-hold-float shape is part of the set on purpose: it must STOP printing
`1\\n2` (the doc's "Done when" names it explicitly).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_gimple_generator_runner as tgr

# The shapes are valid Python, so the CPython twin IS the same source.
_CASES = [
    # g(1.5); g(True) -- float AND bool at construction sites.
    ('generator_ctor_float_then_bool', """\
def g(a):
    print(a)
    yield 0
it = g(1.5)
next(it)
it = g(True)
next(it)
"""),
    # g(1.5); g(2); g(True) -- the float-possible AND tagged slot together:
    # the float boxer must keep its box through the tagged re-box (the
    # shared-pair fix), and the bool must box.
    ('generator_ctor_float_int_bool', """\
def g(a):
    print(a)
    yield 0
it = g(1.5)
next(it)
it = g(2)
next(it)
it = g(True)
next(it)
"""),
    # g(1.5); g(2) -- the PLAIN may-hold-float shape, no bool: the float
    # row alone must box the double at the construction site.
    ('generator_ctor_plain_may_hold_float', """\
def g(a):
    print(a)
    yield 0
it = g(1.5)
next(it)
it = g(2)
next(it)
"""),
    # g(1.5); g("s") -- a float AND a str observed at the construction sites
    # (a generator with a float-and-str parameter printed the float truncated). The
    # slot is str-observed, so the float row is excluded by design and the
    # float must still box at the construction site (the plain twin does, via
    # the `_param_box_names` table the generator path bypasses). Measured
    # before the fix: compiled `1\\ns`, CPython `1.5\\ns`.
    ('generator_ctor_float_then_str', """\
def g(a):
    print(a)
    yield 0
it = g(1.5)
next(it)
it = g("s")
next(it)
"""),
]


def test():
    passed = 0
    failed = 0
    for name, src in _CASES:
        try:
            want = tgr._cpython_stdout(src)
            exe = tgr._build_generator_program(src)
            got = tgr.run_captured([exe], text=False).stdout.decode()
            if got == want:
                print(f"PASS  {name}")
                passed += 1
            else:
                print(f"FAIL  {name}: CPython {want!r}, compiled {got!r}")
                failed += 1
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            failed += 1
    return passed, failed


if __name__ == '__main__':
    p, f = test()
    print(f"\n{p} passed, {f} failed")
    if f:
        raise SystemExit(1)