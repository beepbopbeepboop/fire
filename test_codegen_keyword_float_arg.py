#!/usr/bin/env python3
"""Regression: a float passed BY KEYWORD is typed and boxed at the call site,
exactly as the same float passed positionally is.

The per-argument scalar-observation walk in `gen_module_impl`
(`mojo/backend_gimple/module_gen.py`) recorded `_scalar_obs` for positional
arguments only. The keyword loop recorded the container/elem/dict-value/kind
observations and nothing else, so `g(a=1.5)` contributed no scalar evidence:
`_int64_may_hold_float` was never registered, `_box_float_call_args` boxed
nothing, and the double was plain-cast into the `int64_t` slot:

  def g(a): print(a)
  g(a=1.5); g(2)     CPython 1.5 / 2     compiled 1 / 2
  g(a=1.5)           CPython 1.5         compiled 1

The method walk (`_collect_method_scalar_obs`) had the same hole for
`obj.m(a=1.5)`: it iterated positional arguments only.

Every program is built with `fire.py build` and its stdout is compared with
CPython's on the same text (the oracle is measured here, not hardcoded).

Run: python3 tools/memslot.py --gb 8 --label kw-float-arg -- \\
     python3 test_codegen_keyword_float_arg.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402
FIRE = os.path.join(HERE, 'fire.py')

CASES = {
    # The doc's mixed shape: the keyword float must box at the call site.
    'plain_mixed': '''\
def g(a):
    print(a)
g(a=1.5)
g(2)
''',
    # The doc's unanimous shape: the keyword float must refine `a` to double.
    'plain_unanimous': '''\
def g(a):
    print(a)
g(a=1.5)
''',
    # The generator unanimous shape: a keyword float alone must still type
    # the generator's parameter as double.
    'generator_unanimous': '''\
def g(a):
    print(a)
    yield 0
it = g(a=1.5)
next(it)
''',
    # The method unanimous shape: `obj.m(a=1.5)` alone, no positional twin.
    'method_unanimous': '''\
class C:
    def m(self, a):
        print(a)
c = C()
c.m(a=1.5)
''',
    # The generator twin: the same observation walk feeds the construction
    # call sites.
    'generator_mixed': '''\
def g(a):
    print(a)
    yield 0
it = g(a=1.5)
next(it)
it = g(2)
next(it)
''',
    # The method walk: `obj.m(a=1.5)` must observe its keyword float too.
    'method_mixed': '''\
class C:
    def m(self, a):
        print(a)
c = C()
c.m(a=1.5)
c.m(2)
''',
}


def main() -> int:
    os.makedirs(os.path.join(HERE, '.tmp'), exist_ok=True)
    failed = 0
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, '.tmp')) as tmp:
        for name, src_text in CASES.items():
            src = os.path.join(tmp, f'kw_float_{name}.py')
            out = os.path.join(tmp, f'out_kw_float_{name}')
            with open(src, 'w', encoding='utf-8') as f:
                f.write(src_text)
            want = run_captured([sys.executable, src], text=True)
            if want.returncode != 0:
                print(f'FAIL {name}: CPython could not run the program')
                print('stderr:', (want.stderr or '')[-400:])
                failed += 1
                continue
            r = subprocess.run(
                [sys.executable, FIRE, 'build', '-o', out, src],
                cwd=HERE, capture_output=True, text=True,
                timeout=COMPILE_TIMEOUT_S,
            )
            if r.returncode != 0:
                print(f'FAIL {name}: build refused the program')
                print('stderr:', (r.stderr or '')[-1200:])
                failed += 1
                continue
            got = run_captured([out], text=True)
            if got.returncode != 0:
                print(f'FAIL {name}: built binary failed')
                print('stderr:', (got.stderr or '')[-400:])
                failed += 1
                continue
            g = (got.stdout or '').strip().splitlines()
            w = (want.stdout or '').strip().splitlines()
            if g != w:
                print(f'FAIL {name}: keyword float truncated at the call site')
                print('compiled:', g)
                print('cpython: ', w)
                failed += 1
            else:
                print(f'PASS {name}: {w}')
    print(f'\n{len(CASES) - failed} passed, {failed} failed')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
