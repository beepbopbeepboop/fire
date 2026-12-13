"""Regression: Lib/contextlib.py compiles under the DEFAULT (stack-switch)
coroutine backend -- not only under MOJO_CORO=cpp.

The contextlib inner() parts 1-9 pinned the C++ backend
(`os.environ.setdefault('MOJO_CORO', 'cpp')` in each part test), which hid
the default-backend refusal:

    cannot compile module: function(s) inner (async function(s), declared
    `async def`) ... Unsupported shape(s): inner: `async with` requires
    compiled async __aenter__/__aexit__ methods

`inner` (`AsyncContextDecorator.__call__`'s nested `async def`) is lowered
by the C++ nested-closure pass, whose `_cpw_async_with` resolves the
manager protocol units by bare name over `_async_api` -- the registry only
the C++ pass populates. Under the default backend the `__aenter__`/
`__aexit__` methods were lowered by the stack-switch pass (registered
under `__mgco_*` bases in `_generator_method_api`), so no `__aenter__`
unit existed in `_async_api` at all and the shape was refused. Two fixes,
both measured against this file's cases:

  * module_gen's protocol bridge also generates the C++ unit for each
    stack-switch-lowered `__aenter__`/`__aexit__` method (one shared unit
    per defining def, aliased under every owner struct, exactly pass 2's
    grouping), so the tag-dispatch table in `_cpw_async_with` has an arm
    per owning class on either backend;
  * `_gen_cpp_async_unit` registers struct-pointer CAPTURES (`self` of
    the enclosing method) in `_cpp_param_struct_names` like ordinary
    struct-pointer parameters, so the C++ preamble declares the layout
    the closure env/impl signatures spell (`Deco * self` was previously
    an undeclared type at g++ time).

Cases:
  * the real Lib/contextlib.py (sysconfig stdlib of the running
    interpreter) compiles under pinned stack-switch -- the refusal above
    is gone;
  * the reduced AsyncContextDecorator shape compiles under stack-switch
    and emits inner's closure factory (the multi-owner runtime-tag
    dispatch it then feeds is pinned by the untyped-manager test);
  * that reduced shape BUILD+LINKS+RUNS under stack-switch via
    `fire.py build` (the link step is what the capture fix restores;
    generation alone passed with an undeclared `Deco *` in the TU).

Run:  python3 test_regress_codegen_contextlib_inner_default_backend.py
"""
import os
import subprocess
import sys
import sysconfig
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen
from mojo.middle import coro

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


REDUCED_SRC = r'''
class ACM:
    async def __aenter__(self):
        return self
    async def __aexit__(self, t, e, tb):
        return False

class Deco:
    def _recreate_cm(self):
        return self
    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner

class CM(Deco, ACM):
    pass

def main():
    print("ok")
'''


def test_contextlib_compiles_under_default_backend():
    # The bug doc's measured file is CPython 3.14's Lib/contextlib.py.
    # (3.15 refactored AsyncContextDecorator into four kind-dispatched
    # inner variants -- nested sync/async GENERATORS in methods -- which
    # are different shapes and not this regression.) Prefer the doc's
    # file when the host has it; skip-print (not a pass) when it does not.
    candidates = ['/Users/mrs/net/Python-3.14.6/Lib/contextlib.py',
                  os.path.join(sysconfig.get_path('stdlib'), 'contextlib.py')]
    path = None
    for cand in candidates:
        if os.path.exists(cand):
            # Only the 3.14 file is this case's subject; a 3.15 sysconfig
            # file would measure the refactor, not the regression.
            if 'Python-3.14' in cand or '3.14' in cand:
                path = cand
            break
    if path is None:
        print('SKIP  contextlib.py compiles under stack-switch backend '
              '(no CPython 3.14 Lib/contextlib.py on this host)')
        return
    with open(path) as f:
        src = f.read()
    try:
        with coro.pinned('stackswitch'):
            _ci, cpp = gimple_codegen.compile_to_gimple_with_cpp(
                src, do_imports=False, filename='contextlib.py')
    except Exception as e:
        check('contextlib.py compiles under stack-switch backend', False,
              f'exception: {str(e)[:300]}')
        return
    check('contextlib.py compiles under stack-switch backend',
          bool(cpp) and 'requires compiled async' not in cpp,
          f'cpp_len={len(cpp or "")}')


def test_reduced_inner_shape_tag_dispatch():
    try:
        with coro.pinned('stackswitch'):
            _ci, cpp = gimple_codegen.compile_to_gimple_with_cpp(
                REDUCED_SRC, do_imports=False, filename='inner_shape.mojo')
    except Exception as e:
        check('reduced inner shape compiles under stack-switch', False,
              f'exception: {str(e)[:300]}')
        return
    check('reduced inner shape compiles under stack-switch',
          bool(cpp) and 'requires compiled async' not in cpp,
          f'cpp_len={len(cpp or "")}')
    # One protocol owner here, so the bare-name resolve answers directly
    # (no tag table is needed -- the multi-owner tag dispatch itself is
    # pinned by test_regress_codegen_async_with_untyped_manager_dispatch).
    # What this shape needs from the bridge is inner's closure factory in
    # the C++ TU, with the `self` capture threaded through it.
    check('reduced inner shape: closure factory emitted',
          '_inner_make_closure' in cpp and 'self' in cpp)


def test_reduced_inner_shape_builds_links_and_runs():
    name = 'reduced inner shape builds+links+runs under stack-switch'
    wd = tempfile.mkdtemp(prefix='mojo_contextlib_inner_')
    src_path = os.path.join(wd, 'prog.mojo')
    out_path = os.path.join(wd, 'prog.out')
    with open(src_path, 'w') as f:
        f.write(REDUCED_SRC)
    env = dict(os.environ)
    env['MOJO_CORO'] = 'stackswitch'
    try:
        r = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build',
             '-o', out_path, src_path],
            capture_output=True, text=True, env=env, cwd=HERE, timeout=600)
    except Exception as e:
        check(name, False, f'fire.py build raised: {e}')
        return
    if r.returncode != 0:
        check(name, False,
              f'fire.py build rc={r.returncode}: {(r.stderr or "")[-400:]}')
        return
    r2 = subprocess.run([out_path], capture_output=True, text=True, timeout=60)
    check(name, r2.returncode == 0 and r2.stdout == 'ok\n',
          f'rc={r2.returncode} stdout={r2.stdout!r} stderr={r2.stderr[-200:]!r}')


def run_all():
    test_contextlib_compiles_under_default_backend()
    test_reduced_inner_shape_tag_dispatch()
    test_reduced_inner_shape_builds_links_and_runs()
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
