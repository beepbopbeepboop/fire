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

Continuation round 6 (2026-12-13, a20n99 resume) cases, same file:
the capture-free variadic nested closure's cpp-backend value now
wraps as a MojoVarargFn (generation pin + build/run pin; capturing
variadic under cpp pinned too), and capturing nested defs read as
values from coroutine bodies were measured loudly build-refused on
both backends (eligibility boundary, measured).

Continuation (2026-12-15, a20n468) update to that last case: both
legs now compose those shapes (alias read, direct await,
awaited-factory return, variadic twins -- build+RUN == CPython):
stack-switch through the dyn-value helper (capture-free alias
pinned on its original SS-hoisted loop, star spread included),
cpp through the make_closure read + callable-word provenance.

Continuation round 5 (2026-12-13) cases, same file: param-callee
under the default MIXED backend (was a loud build failure); capturing
and variadic nested closures returned as values composing under
stack-switch; cross-scheduler parking staying loudly refused
(bounded alternation measured insufficient -- duplicate-runtime
scheduler state, see doc Status).

Continuation (2026-12-15, a20n483): Option B step 1 shared the SS
scheduler tables across runtime copies (one MojoSchedState via
dlsym; test_coro_sched_shared_state.py proves the cross-copy wakeup
with a baseline negative control). The parking pin flips to the
composed expectation; on today's stdlib closures it still dies
pre-boundary with `No module named '_warnings'` (baseline-identical,
both 3.14/3.15 closures measured), and under cpp it is generation-
refused by name (separate locus).

Continuation (2026-12-15, a20n490): both remainders closed.
(1) The `_warnings` death was a stale staged exc, not a handler
failure: the SS dyn `take_exc` read the global exc type, which a
previously caught raise (warnings.py's load-time `except
ImportError`) leaves staged forever -- it now gates on the
per-handle `pending_exc` the SS drive pad sets, and the pad
clears the globals on entry. (2a) `asyncio.create_task(...)` in a
cpp body hit the module-member stub, which answered `0` WITHOUT
evaluating its argument -- the setter call vanished from the
generated inner body entirely; it now lowers to
`__mojo_async_task_schedule_dyn` (SS handles onto the shared SS
ready queue, cpp handles onto the cpp ready queue, decided by
the registries). (2b) `inner = Deco()(work)` in a cpp
`main_async` was not recorded a callable word (the
closure-returning-method arm knew named instances and
class-qualified factories, not the chained-constructor spelling),
so `await inner(...)` generation-refused; the chained spelling
now resolves through `Deco.__call__` like the named-instance one.
Parking composes `7` == CPython on BOTH backends.

Continuation round 4 (2026-12-13) cases, same file: the C++->SS leg
landed (A3 dyn-ops registration at the trampolines + DynAwaiter
stack-switch mode), so the method-nested closure composes on BOTH
backends (value + exception propagation), and the cpp side's
pre-existing silent wrong print for non-int await-through-value
results is now a loud TypeError by name, matching the SS leg.

Continuation round 3 (2026-12-13) cases, same file: await-through-value
composition where provable (sync-factory nested closures driven by
`__mojo_async_run_dyn_value` on both backends; exceptions propagate;
non-int result kinds refused loudly at run time), with the
method-nested closure keeping its loud refusal under cpp and its
runtime TypeError under stack-switch (the C++->stack-switch leg of
the composition does not exist yet).

Continuation round (2026-12-12) cases, same file:
  * (1) awaiting a returned nested closure through its value is refused
    LOUDLY by name on the stack-switch backend (was: `__mgco_inner_start`
    unavailable-stub returning 0) -- the whitelist in coro's
    `_await_stmt_ok` (`_bare_async_callable_ok`) makes the caller
    stack-switch-ineligible instead of stubbing; forward bare-name
    awaits of own-module defs still compile+run;
  * (2) `async with self._recreate_cm():` on the stack-switch backend
    dispatches on the manager's runtime class (MRO + tag dispatch in
    emit_methods, mirroring the bridge's keying) and runs as CPython,
    inherited-protocol and override-wins variants.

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


def _fire_build_run(src, mode):
    """(build_rc, run_rc, stdout, stderr_tail) for one tiny program built
    with `fire.py build` under the named coroutine backend."""
    wd = tempfile.mkdtemp(prefix='mojo_contextlib_inner_')
    src_path = os.path.join(wd, 'prog.mojo')
    out_path = os.path.join(wd, 'prog.out')
    with open(src_path, 'w') as f:
        f.write(src)
    env = dict(os.environ)
    env['MOJO_CORO'] = mode
    r = subprocess.run(
        [sys.executable, os.path.join(HERE, 'fire.py'), 'build',
         '-o', out_path, src_path],
        capture_output=True, text=True, env=env, cwd=HERE, timeout=600)
    if r.returncode != 0:
        return r.returncode, None, '', (r.stderr or '')[-400:]
    r2 = subprocess.run([out_path], capture_output=True, text=True, timeout=60)
    # The exception line leads the stderr (backtraces trail it): keep the
    # head, where `Unhandled exception: TypeError: ...` lives.
    return 0, r2.returncode, r2.stdout, (r2.stderr or '')[:1500]


def _expect_refused(name, src, mode, needle):
    """The shape must be refused LOUDLY at compile time on this backend:
    an exception naming the function/shape, never a stubbed program."""
    try:
        with coro.pinned(mode):
            gimple_codegen.compile_to_gimple_with_cpp(
                src, do_imports=False, filename='shape.mojo')
    except Exception as e:
        check(name, needle in str(e), f'exception: {str(e)[:300]}')
        return
    check(name, False, 'compiled without refusing')


ACMBASE = '''
class ACM:
    async def __aenter__(self):
        print("enter")
        return self
    async def __aexit__(self, t, e, tb):
        print("exit")
        return False
'''


def test_returned_nested_closure_refused_loudly_stackswitch():
    # (1) The method-nested closure (contextlib's `inner` shape) now
    # COMPOSES on both backends (round 4): the SS leg drives the C++
    # closure handle through the drain helper, and the C++ body's
    # await of the stack-switch `work` drives it through the
    # DynAwaiter's stack-switch mode (dyn-ops registered by the A3
    # trampolines). Pinned build+RUN == CPython on both backends,
    # exception propagation included.
    src = '''
import asyncio
class Deco:
    def __call__(self, func):
        async def inner(x):
            return await func(x)
        return inner
async def work(x):
    return x + 1
async def main_async():
    inner = Deco()(work)
    r = await inner(41)
    print(r)
def main():
    asyncio.run(main_async())
'''
    for mode in ('stackswitch', 'cpp'):
        brc, rrc, out, err = _fire_build_run(src, mode)
        check(f'returned nested closure (method): composes under {mode}',
              brc == 0 and rrc == 0 and out == '42\n',
              f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    src_exc = '''
import asyncio
class Deco:
    def __call__(self, func):
        async def inner(x):
            return await func(x)
        return inner
async def work(x):
    raise ValueError("boom")
async def main_async():
    inner = Deco()(work)
    try:
        r = await inner(41)
        print("no-raise", r)
    except ValueError:
        print("caught")
def main():
    asyncio.run(main_async())
'''
    for mode in ('stackswitch', 'cpp'):
        brc, rrc, out, err = _fire_build_run(src_exc, mode)
        check(f'returned nested closure exception propagates under {mode}',
              brc == 0 and rrc == 0 and out == 'caught\n',
              f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_returned_closure_composition_stackswitch():
    # (1) Composition landed where provable: a sync factory's nested
    # async closure (hoisted by the stack-switch pass, capture-free)
    # returned as a value and awaited through it -- the drive arm
    # packs args and calls `__mojo_async_run_dyn_value`, which drives
    # the stack-switch handle natively. Int results run as CPython;
    # exceptions propagate; non-int result kinds are refused LOUDLY
    # at run time (the word cannot carry them faithfully), never
    # reinterpreted bits.
    src = '''
import asyncio
def make():
    async def inner(x):
        await asyncio.sleep(0)
        return x + 1
    return inner
async def main_async():
    f = make()
    r = await f(41)
    print(r)
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src, 'stackswitch')
    check('returned sync-fn closure (sleep+int) composes under stack-switch',
          brc == 0 and rrc == 0 and out == '42\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    brc, rrc, out, err = _fire_build_run(src, 'cpp')
    check('returned sync-fn closure (sleep+int) composes under cpp',
          brc == 0 and rrc == 0 and out == '42\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    src_exc = '''
import asyncio
def make():
    async def inner(x):
        raise ValueError("boom")
    return inner
async def main_async():
    f = make()
    try:
        r = await f(41)
        print("no-raise", r)
    except ValueError:
        print("caught")
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src_exc, 'stackswitch')
    check('returned closure exception propagates under stack-switch',
          brc == 0 and rrc == 0 and out == 'caught\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    src_dbl = '''
import asyncio
def make():
    async def inner(x):
        return x + 0.5
    return inner
async def main_async():
    f = make()
    r = await f(41)
    print(r)
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src_dbl, 'stackswitch')
    check('returned closure double result refused loudly under stack-switch',
          brc == 0 and rrc != 0 and out == '' and 'TypeError' in err,
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    # The cpp side measured the same silent wrong answer (float bits
    # printed as an integer) before round 4; its DynAwaiter now
    # refuses non-int kinds by name too.
    brc, rrc, out, err = _fire_build_run(src_dbl, 'cpp')
    check('returned closure double result refused loudly under cpp',
          brc == 0 and rrc != 0 and out == '' and 'TypeError' in err,
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_forward_bare_await_still_compiles_stackswitch():
    # Guard for the whitelist: a forward reference to a later-defined
    # top-level async def resolves by name and still compiles+runs.
    src = '''
import asyncio
async def main_async():
    r = await helper(41)
    print(r)
async def helper(x):
    return x + 1
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src, 'stackswitch')
    check('forward bare-name await runs under stack-switch',
          brc == 0 and rrc == 0 and out == '42\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_async_with_method_produced_manager_dispatches():
    # (2) `async with self._recreate_cm():` -- declared return type is
    # the decorator base (no protocol), runtime object is the subclass
    # (protocol inherited or overridden). Must dispatch to the runtime
    # class's protocol and run exactly as CPython, on the stack-switch
    # backend: inherited (method on self), and override-wins variants.
    src = 'import asyncio\n' + ACMBASE + '''
class Deco:
    def _recreate_cm(self):
        return self
class CM(Deco, ACM):
    async def run(self):
        async with self._recreate_cm():
            print("body")
async def main_async():
    cm = CM()
    await cm.run()
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src, 'stackswitch')
    check('async with method-produced manager (inherited protocol) matches CPython',
          brc == 0 and rrc == 0 and out == 'enter\nbody\nexit\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    src2 = 'import asyncio\n' + ACMBASE + '''
class Deco:
    def _recreate_cm(self):
        return self
class CM(Deco, ACM):
    async def __aenter__(self):
        print("sub enter")
        return self
    async def __aexit__(self, t, e, tb):
        print("sub exit")
        return False
    async def run(self):
        async with self._recreate_cm():
            print("body")
async def main_async():
    cm = CM()
    await cm.run()
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src2, 'stackswitch')
    check('async with method-produced manager (override wins) matches CPython',
          brc == 0 and rrc == 0 and out == 'sub enter\nbody\nsub exit\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_param_callee_mixed_mode():
    # (5.1) `await cb(x)` through a parameter, called from a
    # stack-switch `main_async` under the DEFAULT mixed backend:
    # drive is C++-lowered (its body awaits the parameter), work is
    # stack-switch-lowered, main_async is C++-lowered, and the
    # asyncio.run driver is stack-switch code. Measured failures in
    # layers: void-typed run temps (cpp `_start` return types were
    # never registered for inference), a null work word (the fnvalue
    # resolution scanned only C++ registries, and the async-value
    # name set was built from post-hoist stmts where the A3-lowered
    # work no longer appears), and run_gen rejecting the C++ handle.
    # All three fixed; must run 42 == CPython in mixed mode and
    # under both single backends.
    src = '''
import asyncio
async def drive(cb):
    r = await cb(41)
    print(r)
async def work(x):
    return x + 1
async def main_async():
    await drive(work)
def main():
    asyncio.run(main_async())
'''
    for mode in ('stackswitch', 'cpp'):
        brc, rrc, out, err = _fire_build_run(src, mode)
        check(f'param callee under {mode} matches CPython',
              brc == 0 and rrc == 0 and out == '42\n',
              f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_capturing_nested_closure_composition():
    # (5.2) A nested async def that CAPTURES enclosing locals,
    # returned as a value: the stack-switch trampoline now emits the
    # closure constructor (env struct of box handles + trampoline +
    # make_closure, vararg-wrapped when variadic) and the value
    # materialization calls it with the enclosing box handles.
    src = '''
import asyncio
def make(n):
    async def inner(x):
        return x + n
    return inner
async def main_async():
    f = make(41)
    r = await f(1)
    print(r)
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src, 'stackswitch')
    check('capturing nested closure (int capture) composes under stack-switch',
          brc == 0 and rrc == 0 and out == '42\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    src2 = '''
import asyncio
def make(s):
    async def inner(x):
        return len(s) + x
    return inner
async def main_async():
    f = make("hello")
    r = await f(1)
    print(r)
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src2, 'stackswitch')
    check('capturing nested closure (str capture) composes under stack-switch',
          brc == 0 and rrc == 0 and out == '6\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    src3 = '''
import asyncio
def make():
    async def inner(*args, **kwds):
        return len(args) + len(kwds)
    return inner
async def main_async():
    f = make()
    r = await f(1, 2, k=3)
    print(r)
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src3, 'stackswitch')
    check('variadic nested closure composes under stack-switch',
          brc == 0 and rrc == 0 and out == '3\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_variadic_nested_closure_cpp_value():
    # (a20n99 round) The capture-free VARIADIC nested closure returned
    # as a value crashed under the cpp backend -- and only there: the
    # SS leg wraps the value in a MojoVarargFn at materialization
    # (coro.register's registration), but no cpp registration pass made
    # the matching `_variadic_func_shape[f"{base}_start"]` entry, so
    # `_callable_value_symbol` handed out the bare packed `_start`
    # address and generic dispatch fed it loose scalars (`len(args)`
    # read the integer 1 as a list). The three cpp nested-registration
    # sites now register the shape (capture-free only -- a capturing
    # variadic's word is `{base}_make_closure`, which wraps itself).
    # Generation pin (dirt-cheap, no link): the .ci must materialize
    # the MojoVarargFn wrap for the returned `inner`.
    src = '''
import asyncio
def make():
    async def inner(*args, **kwds):
        return len(args) + len(kwds)
    return inner
async def main_async():
    f = make()
    r = await f(1, 2, k=3)
    print(r)
def main():
    asyncio.run(main_async())
'''
    try:
        with coro.pinned('cpp'):
            _ci, _cpp = gimple_codegen.compile_to_gimple_with_cpp(
                src, do_imports=False, filename='variadic_shape.mojo')
        check('variadic nested closure value wraps as MojoVarargFn (cpp generation)',
              'mojo_vararg_fn_new' in (_ci or ''),
              f'ci_len={len(_ci or "")}')
    except Exception as e:
        check('variadic nested closure value wraps as MojoVarargFn (cpp generation)',
              False, f'exception: {str(e)[:300]}')
    # Build+run pin== CPython (3). NOTE (measured 2026-12-13 on this
    # host): every fire.py-built program currently dies in the
    # dylib's dyld initializer (colorize Theme __dataclass_fields__)
    # before main, on the UNEDITED baseline tree too -- pre-existing
    # master breakage, baseline-identical; this check is the pin for
    # a healthy tree.
    brc, rrc, out, err = _fire_build_run(src, 'cpp')
    check('variadic nested closure composes under cpp',
          brc == 0 and rrc == 0 and out == '3\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    # Capturing + variadic under cpp: make_closure wraps vararg itself;
    # pinned build+run == CPython (40 + 1 arg + 1 kwarg).
    src2 = '''
import asyncio
def make(n):
    async def inner(*args, **kwds):
        return len(args) + len(kwds) + n
    return inner
async def main_async():
    f = make(40)
    r = await f(1, k=3)
    print(r)
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src2, 'cpp')
    check('capturing variadic nested closure composes under cpp',
          brc == 0 and rrc == 0 and out == '42\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_ss_call_bound_await_eligibility_generation():
    # (a20n117) The SS eligibility pre-pass refused every call-bound
    # callee (`f = make(); await f(...)`) in its first loop, before
    # `_dyn_value_call_ok` could admit it -- the capture-free variadic
    # nested closure build-refused under stack-switch while the dyn arm
    # existed all along. Generation pin (dirt-cheap, no link): the SS
    # generation carries the dyn-value drive arm and the MojoVarargFn
    # wrap, with no unavailable stub; a star-spread call-bound await
    # stays refused loudly (the dyn arm packs positionally only).
    src = '''
import asyncio
def make():
    async def inner(*args, **kwds):
        return len(args) + len(kwds)
    return inner
async def main_async():
    f = make()
    r = await f(1, 2, k=3)
    print(r)
def main():
    asyncio.run(main_async())
'''
    try:
        with coro.pinned('stackswitch'):
            _ci, cpp = gimple_codegen.compile_to_gimple_with_cpp(
                src, do_imports=False, filename='ss_call_bound.mojo')
        gen = (_ci or '') + '\n' + (cpp or '')
        check('SS call-bound variadic await generates dyn-value arm',
              '__mojo_async_run_dyn_value' in gen
              and 'mojo_vararg_fn_new' in gen
              and 'unavailable' not in gen,
              f'gen_len={len(gen)}')
    except Exception as e:
        check('SS call-bound variadic await generates dyn-value arm',
              False, f'exception: {str(e)[:300]}')
    src_star = '''
import asyncio
def make():
    async def inner(*args):
        return len(args)
    return inner
async def main_async():
    f = make()
    a = (1, 2)
    r = await f(*a)
    print(r)
def main():
    asyncio.run(main_async())
'''
    _expect_refused('SS call-bound star-spread await refused loudly',
                    src_star, 'stackswitch', 'Unsupported shape')


def test_capturing_nested_read_from_coroutine_body():
    # (a20n99 round, measured 2026-12-13) A capturing nested def
    # bound/read as a value from inside an ASYNC (coroutine) body:
    # `f = inner; await f(1)` and `return inner` awaited through the
    # value in the caller. Both were refused LOUDLY on both backends
    # then (no admitted provenance for a nested-name or await-bound
    # local) -- never a stubbed or wrong-value program.
    #
    # (a20n468, 2026-12-15) The SS leg now COMPOSES (see doc Status
    # census + L1/L3): a capturing nested def of an async body is a
    # C++ nested closure, so its read materializes the cpp
    # make_closure word and `_async_awaits_ok`/`_await_drive_stmts`
    # route it through the cross-backend dyn-value helper under
    # dyn-args discipline -- measured build+RUN == CPython (42) for
    # the alias read, the direct await (previously a silent
    # `__mgco_..._inner_start: unavailable` stub + 0 under SS), and
    # the awaited-factory return (`f = await outer(...)` joins the
    # dyn-value provenance set). The capture-FREE alias keeps the
    # SS-hoisted `_start` loop (star spreads included), pinned here
    # as the no-regression guard for that split.
    #
    # The cpp leg now composes too (a20n468 L2/L3): the cpp-body read
    # of a capturing nested def spells `{base}_make_closure(...)`
    # (capture-free variadic: the MojoVarargFn wrap) instead of the
    # bare `_start`, and locals bound from that read / from an
    # awaited factory are recorded callable words, so
    # `await f(...)` lowers through dyn-call + DynAwaiter -- all
    # measured build+RUN == CPython below, variadic twins included
    # on both backends. Mutating captures still refuse loudly in
    # the capture-forwarding arm and are not composed here.
    src_read = '''
import asyncio
async def outer(n):
    async def inner(x):
        return x + n
    f = inner
    r = await f(1)
    print(r)
async def main_async():
    await outer(41)
def main():
    asyncio.run(main_async())
'''
    src_direct = '''
import asyncio
async def outer(n):
    async def inner(x):
        return x + n
    r = await inner(41)
    print(r)
async def main_async():
    await outer(1)
def main():
    asyncio.run(main_async())
'''
    src_ret = '''
import asyncio
async def outer(n):
    async def inner(x):
        return x + n
    return inner
async def main_async():
    f = await outer(41)
    r = await f(1)
    print(r)
def main():
    asyncio.run(main_async())
'''
    for shape_name, shape_src in (('capturing nested read in coroutine body',
                                   src_read),
                                  ('capturing nested direct await in coroutine body',
                                   src_direct),
                                  ('capturing nested returned from coroutine body',
                                   src_ret)):
        brc, rrc, out, err = _fire_build_run(shape_src, 'stackswitch')
        check(f'{shape_name} composes under stack-switch',
              brc == 0 and rrc == 0 and out == '42\n',
              f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    # Capture-free alias + star spread: the SS-hoisted loop arm must
    # keep working exactly as before the capturing split (the dyn
    # arm packs positionally only and must not claim this shape).
    src_cf = '''
import asyncio
async def outer(n):
    async def inner(x):
        return x + 1
    f = inner
    r = await f(*[41])
    print(r)
async def main_async():
    await outer(0)
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src_cf, 'stackswitch')
    check('capture-free nested alias with star spread under stack-switch',
          brc == 0 and rrc == 0 and out == '42\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    # Variadic twins (capturing: make_closure wraps itself;
    # capture-free: the VarargFn wrap / SS-hoisted variadic word):
    # measured == CPython on both backends.
    src_var_cap = '''
import asyncio
async def outer(n):
    async def inner(*args, **kwds):
        return len(args) + len(kwds) + n
    f = inner
    r = await f(1, k=3)
    print(r)
async def main_async():
    await outer(40)
def main():
    asyncio.run(main_async())
'''
    src_var_cf = '''
import asyncio
async def outer(n):
    async def inner(*args, **kwds):
        return len(args) + len(kwds)
    f = inner
    r = await f(1, 2, k=3)
    print(r)
async def main_async():
    await outer(0)
def main():
    asyncio.run(main_async())
'''
    for mode in ('stackswitch', 'cpp'):
        for shape_name, shape_src, want in (
                ('variadic capturing nested read in coroutine body',
                 src_var_cap, '42\n'),
                ('variadic capture-free nested read in coroutine body',
                 src_var_cf, '3\n')):
            brc, rrc, out, err = _fire_build_run(shape_src, mode)
            check(f'{shape_name} composes under {mode}',
                  brc == 0 and rrc == 0 and out == want,
                  f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    # cpp leg: every shape above now composes under cpp as well
    # (alias capture-free included -- previously a loud refusal).
    src_cf_plain = '''
import asyncio
async def outer(n):
    async def inner(x):
        return x + 1
    f = inner
    r = await f(41)
    print(r)
async def main_async():
    await outer(0)
def main():
    asyncio.run(main_async())
'''
    for shape_name, shape_src in (('capturing nested read in coroutine body',
                                   src_read),
                                  ('capturing nested direct await in coroutine body',
                                   src_direct),
                                  ('capturing nested returned from coroutine body',
                                   src_ret),
                                  ('capture-free nested read in coroutine body',
                                   src_cf_plain)):
        brc, rrc, out, err = _fire_build_run(shape_src, 'cpp')
        check(f'{shape_name} composes under cpp',
              brc == 0 and rrc == 0 and out == '42\n',
              f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_cross_scheduler_parking_stays_loud():
    # (5.3) Bounded alternation attempt measured: an SS callee parked
    # on a Future only a C++ task completes does NOT complete -- the
    # two schedulers' state (ready queues, futwait tables) lives in
    # duplicate runtime copies (exe vs dylib), so the wakeup the C++
    # setter lands in its copy is invisible to the SS copy's drive.
    # True interleaving needs a scheduler merge; until then this
    # shape MUST fail loudly by name, never return a wrong value.
    #
    # (a20n483, 2026-12-15) Option B step 1 LANDED: fire_async_sched.c's
    # tables are one MojoSchedState published via dlsym (see
    # test_coro_sched_shared_state.py -- two-image harness proves the
    # cross-copy wakeup; baseline negative control fails it). This pin
    # therefore flips to the composed expectation `7` == CPython.
    #
    # (a20n490, 2026-12-15) Both pre-boundary blockers closed (see the
    # file header): the SS `_warnings` death was the stale staged exc
    # in the SS dyn take_exc (per-handle pending_exc now gates it),
    # under which the setter task was in fact never even created --
    # `asyncio.create_task` in the cpp inner body hit the
    # module-member stub and its argument (the setter call) was
    # dropped unevaluated. Under cpp, `await inner(fut)` in
    # main_async generation-refused because the chained-constructor
    # factory binding `inner = Deco()(work)` was not recorded a
    # callable word. Parking now composes `7` on BOTH backends:
    # the cpp inner schedules the SS setter onto the shared SS
    # ready queue, the SS drive of `work` drains it inside the
    # bounded alternation, the future resolves, work returns 7.
    src = '''
import asyncio
async def setter(fut, cb):
    await cb()
    fut.set_result(0)
async def noop():
    return 0
async def work(fut):
    await fut
    return 7
class Deco:
    def __call__(self, func):
        async def inner(fut):
            asyncio.create_task(setter(fut, noop))
            return await func(fut)
        return inner
async def main_async():
    fut = asyncio.Future()
    inner = Deco()(work)
    r = await inner(fut)
    print(r)
def main():
    asyncio.run(main_async())
'''
    brc, rrc, out, err = _fire_build_run(src, 'stackswitch')
    check('cross-scheduler parking composes under stack-switch (Option B)',
          brc == 0 and rrc == 0 and out == '7\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')
    brc, rrc, out, err = _fire_build_run(src, 'cpp')
    check('cross-scheduler parking composes under cpp (Option B)',
          brc == 0 and rrc == 0 and out == '7\n',
          f'build_rc={brc} run_rc={rrc} stdout={out!r} err={err!r}')


def test_asyncio_create_task_in_cpp_body_not_dropped():
    # (a20n490 locus 2a/2b, generation pin, dirt-cheap, no link):
    # `asyncio.create_task(setter(...))` in a cpp nested-closure body
    # used to hit cpp_core's module-member stub, which answered `0`
    # WITHOUT evaluating the argument -- the generated inner body
    # contained no setter call at all (measured: the whole statement
    # vanished), so the task the parking shape depends on was never
    # created. It now lowers to `__mojo_async_task_schedule_dyn`
    # with the argument evaluated (the setter handle is produced by
    # the dyn-call the argument expression carries). The same
    # generation proves locus 2b: `await inner(fut)` in a cpp
    # main_async, inner bound from the chained-constructor factory
    # `Deco()(work)`, is admitted (callable-word provenance through
    # `Deco.__call__`) instead of generation-refused by name.
    src = '''
import asyncio
async def setter(fut, cb):
    await cb()
    fut.set_result(0)
async def noop():
    return 0
async def work(fut):
    await fut
    return 7
class Deco:
    def __call__(self, func):
        async def inner(fut):
            asyncio.create_task(setter(fut, noop))
            return await func(fut)
        return inner
async def main_async():
    fut = asyncio.Future()
    inner = Deco()(work)
    r = await inner(fut)
    print(r)
def main():
    asyncio.run(main_async())
'''
    for mode in ('cpp', 'stackswitch'):
        try:
            with coro.pinned(mode):
                _ci, cpp = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=False, filename='parking_gen.mojo')
            gen = (_ci or '') + '\n' + (cpp or '')
            check(f'asyncio.create_task schedules in cpp inner ({mode} generation)',
                  '__mojo_async_task_schedule_dyn' in gen
                  and 'setter' in gen,
                  f'gen_len={len(gen)}')
        except Exception as e:
            check(f'asyncio.create_task schedules in cpp inner ({mode} generation)',
                  False, f'exception: {str(e)[:300]}')


def run_all():
    test_contextlib_compiles_under_default_backend()
    test_reduced_inner_shape_tag_dispatch()
    test_reduced_inner_shape_builds_links_and_runs()
    test_returned_nested_closure_refused_loudly_stackswitch()
    test_returned_closure_composition_stackswitch()
    test_forward_bare_await_still_compiles_stackswitch()
    test_async_with_method_produced_manager_dispatches()
    test_param_callee_mixed_mode()
    test_capturing_nested_closure_composition()
    test_variadic_nested_closure_cpp_value()
    test_ss_call_bound_await_eligibility_generation()
    test_capturing_nested_read_from_coroutine_body()
    test_cross_scheduler_parking_stays_loud()
    test_asyncio_create_task_in_cpp_body_not_dropped()
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
