"""Regression: calling an INHERITED closure-returning method inside a
compiled coroutine body (contextlib inner part10).

The real Lib/contextlib.py layout is a hierarchy: `AsyncContextDecorator`
defines `_recreate_cm` (returning `self`) and `__call__` (returning the
nested `async def inner`), while the `__aenter__`/`__aexit__` protocol lives
on a SUBCLASS. Applying such a decorator — `d(foo)` (or `d.__call__(foo)`)
where `d`'s struct is the subclass and `__call__` is inherited — refused in
the caller (`main_co`: only await ... is supported, got CallExpr): the
assignment `decorated = d(foo)` was not typed as a callable WORD local, so
`await decorated(...)` had no resolvable callee.

Root cause: `_closure_returning_methods` (mojo/middle/infra_infer.py) was
keyed by the DECLARING struct only — `(AsyncContextDecorator, __call__)` —
while `_cpp_method_call_returns_closure` looks up the RECEIVER's struct
`(Dec, __call__)`. Part7 fixed the emission/static-typing arms for a
`__call__` the receiver's own class defines; the assignment-typing arm
never learned inheritance. The builder now also registers a subclass key
when the subclass's MRO resolves the method to that same declaring body
(the `_gmp_find_method` pattern module_gen already uses for generator
methods): an override in the subclass shadows the base factory and gets
no inherited key.

Part11 (same file): calls through MODULE-GLOBAL callable words inside a
compiled coroutine body (`g(41)`, `await g(41)`, `gg = g; await gg(...)`,
`async with managed(21)`, a module-level `@Dec()`-decorated async fn
awaited directly) dispatch through `mojo_dyn_call` like word locals,
admitted only when every top-level binding of the global is proven
closure-returning (`_build_global_callable_names`); a proven-int global
stays refused.

Part12 (same file): the IMPORTED form — `AsyncContextDecorator` /
`asynccontextmanager` ported into runtime/host_shims/contextlib.mojo and
exercised through the do_imports=True link-mode build (`fire.py build`
shape), incl. the grafted-body registration for an imported declaring
struct and the `__aexit__` exception path.

Part15 (same file): whole-file g++ shapes (nested sync helpers in async
units, exc-attribute reads, agen-start args), the ordinary-`with`
return-through ordering (value evaluated before `__exit__`), and the
sync twins (`ContextDecorator`/`contextmanager` in the shim, a sync
`with` inside an async body via the runtime dyn-cm dispatch).

Part16 (same file): throwing into a sync generator lands at its yield
(except suppresses, finally runs, mismatches propagate) for typed
handles, field-held handles, and the shim twins, same-module and
imported.

Built with the same harness as test_regress_codegen_async_with_aenter_boxed.py.
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import (run_captured, COMPILE_TIMEOUT_S)
from test_regress_codegen_async_with_aenter_boxed import _build_async_program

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


def _run(name, src, expected):
    try:
        exe = _build_async_program(src)
    except Exception as e:
        check(f'{name}: compiles', False, f'{e}')
        return
    check(f'{name}: compiles', True)
    r = run_captured([exe], text=True)
    check(f'{name}: runs cleanly', r.returncode == 0,
          f'rc={r.returncode} stderr={r.stderr[:300]}')
    check(f'{name}: stdout', r.stdout == expected,
          f'got {r.stdout!r}, want {expected!r}')


CONTEXTLIB_SHAPE_HEAD = '''import asyncio

class AsyncDec:
    def _recreate_cm(self):
        return self
    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner

class Dec(AsyncDec):
    async def __aenter__(self):
        print("enter")
        return self
    async def __aexit__(self, exc_type, exc, tb):
        print("exit")
        return False

async def foo(a, b):
    print("foo", a, b)
    return a + b
'''


def test_inherited_dunder_call_instance_spelling():
    _run('inherited __call__ (instance spelling)', CONTEXTLIB_SHAPE_HEAD + '''
async def main_co():
    d = Dec()
    decorated = d(foo)
    v = await decorated(20, 22)
    print("value", v)

def main():
    asyncio.run(main_co())
''', 'enter\nfoo 20 22\nexit\nvalue 42\n')


def test_inherited_dunder_call_member_spelling():
    _run('inherited __call__ (member spelling)', CONTEXTLIB_SHAPE_HEAD + '''
async def main_co():
    d = Dec()
    decorated = d.__call__(foo)
    v = await decorated(20, 22)
    print("value", v)

def main():
    asyncio.run(main_co())
''', 'enter\nfoo 20 22\nexit\nvalue 42\n')


def test_inherited_factory_two_levels_down():
    _run('inherited __call__ via two subclass levels', CONTEXTLIB_SHAPE_HEAD + '''
class GrandDec(Dec):
    pass

async def main_co():
    d = GrandDec()
    decorated = d(foo)
    v = await decorated(20, 22)
    print("value", v)

def main():
    asyncio.run(main_co())
''', 'enter\nfoo 20 22\nexit\nvalue 42\n')


def test_inherited_regular_factory_method():
    _run('inherited regular closure factory', '''import asyncio

class Base:
    def make(self, func):
        async def inner(a, b):
            return await func(a, b)
        return inner

class Sub(Base):
    pass

async def foo(a, b):
    return a + b

async def main_co():
    d = Sub()
    decorated = d.make(foo)
    v = await decorated(20, 22)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def test_inherited_factory_via_self():
    _run('inherited factory called through self', '''import asyncio

class Base:
    def make(self, func):
        async def inner(a, b):
            return await func(a, b)
        return inner

class Sub(Base):
    async def run(self, func, a, b):
        decorated = self.make(func)
        return await decorated(a, b)

async def foo(a, b):
    return a + b

async def main_co():
    d = Sub()
    v = await d.run(foo, 20, 22)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def test_subclass_override_shadows_base_factory():
    # The subclass's own non-closure __call__ must win: result is an int,
    # never dispatched as the base class's closure.
    _run('subclass __call__ override returning int', '''import asyncio

class Base:
    def __call__(self, func):
        async def inner(a, b):
            return await func(a, b)
        return inner

class Sub(Base):
    def __call__(self, x):
        return x + 1

async def foo(a, b):
    return a + b

async def main_co():
    c = Sub()
    v = c(41)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def test_global_sync_factory_call_in_async_body():
    # Part11: `g(41)` where `g` is a module-global bound from a
    # closure-returning factory — a dynamic-word call like a callable
    # parameter, not an unresolved callee.
    _run('module-global sync factory called in coroutine body', '''import asyncio

def make():
    def inner(a):
        return a + 1
    return inner

g = make()

async def main_co():
    v = g(41)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def test_global_async_factory_await_in_async_body():
    _run('module-global async factory awaited in coroutine body', '''import asyncio

def make():
    async def inner(a):
        return a + 1
    return inner

g = make()

async def main_co():
    v = await g(41)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def test_global_callable_rebound_to_local():
    _run('module-global async factory rebound to a local', '''import asyncio

def make():
    async def inner(a):
        return a + 1
    return inner

g = make()

async def main_co():
    gg = g
    v = await gg(41)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def test_global_cm_helper_async_with():
    _run('module-global cm helper as async-with manager', '''import asyncio

class Ctx:
    async def __aenter__(self):
        print("enter")
        return self
    async def __aexit__(self, exc_type, exc, tb):
        print("exit")
        return False

def make_cm():
    def helper(n):
        return Ctx()
    return helper

managed = make_cm()

async def main_co():
    async with managed(21):
        print("body")

def main():
    asyncio.run(main_co())
''', 'enter\nbody\nexit\n')


def test_module_level_decorated_async_fn_awaited():
    _run('module-level decorated async fn awaited in coroutine body', '''import asyncio

class Ctx:
    async def __aenter__(self):
        print("enter")
        return self
    async def __aexit__(self, exc_type, exc, tb):
        print("exit")
        return False

class Dec:
    def _recreate_cm(self):
        return Ctx()
    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner

@Dec()
async def foo(a, b):
    print("foo", a, b)
    return a + b

async def main_co():
    v = await foo(20, 22)
    print("value", v)

def main():
    asyncio.run(main_co())
''', 'enter\nfoo 20 22\nexit\nvalue 42\n')


def test_unproven_global_int_not_callable():
    # Guard: a module-global bound to a plain int stays a refusal (a
    # dynamic call through it would be a wild call, not a TypeError).
    import gimple_codegen
    src = '''import asyncio

g = 41

async def main_co():
    v = g(1)
    print(v)

def main():
    asyncio.run(main_co())
'''
    try:
        gimple_codegen.compile_to_gimple_with_cpp(src, filename='int_global.mojo')
        check('unproven int global call still refused', False,
              'compiled without refusal')
    except Exception as e:
        check('unproven int global call still refused',
              'unresolved callee' in str(e), f'{str(e)[:200]}')


def test_real_contextlib_single_module_usage_compiles():
    # Compile-only (the part5 convention): the whole of CPython's
    # Lib/contextlib.py in one TU plus the usage shapes this part admits
    # (`@asynccontextmanager` helper called as a manager by bare global
    # name, subclass-decorated async fn awaited directly) must compile
    # with no refusal. Runtime build of the whole file still hits
    # pre-existing g++ defects in unrelated units (AsyncExitStack
    # nested-sync `_fix_exception_context`, exc typing — measured on
    # the pre-part10 tree too), so this asserts the compile verdict
    # only; the minimal shapes above carry the runtime proof.
    import gimple_codegen
    src_path = os.environ.get(
        'CONTEXTLIB_SRC', '/Users/mrs/net/Python-3.14.6/Lib/contextlib.py')
    if not os.path.exists(src_path):
        check('real Lib/contextlib.py usage compiles single-module', False,
              f'source not found: {src_path} (set CONTEXTLIB_SRC)')
        return
    with open(src_path) as f:
        src = f.read()
    src += '''

@asynccontextmanager
async def managed(n):
    print("enter", n)
    try:
        yield n * 2
    finally:
        print("exit", n)

class Dec(AsyncContextDecorator):
    async def __aenter__(self):
        print("dec enter")
        return self
    async def __aexit__(self, exc_type, exc, tb):
        print("dec exit")
        return False

@Dec()
async def foo(a, b):
    print("foo", a, b)
    return a + b

async def main_co():
    async with managed(21) as v:
        print("value", v)
    r = await foo(20, 22)
    print("result", r)
'''
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            src, do_imports=False, filename='contextlib_usage.py')
    except Exception as e:
        import re
        check('real Lib/contextlib.py usage compiles single-module', False,
              re.sub(r'\s+', ' ', str(e))[:300])
        return
    check('real Lib/contextlib.py usage compiles single-module',
          bool(cpp) and 'co_await' in cpp and 'requires compiled async' not in cpp)


# ---------------------------------------------------------------------------
# Part12: the IMPORTED form — `from contextlib import ...` resolved through
# the compiled-path host shim (runtime/host_shims/contextlib.mojo), built in
# link mode (sibling objects for imported modules), like `fire.py build`.
# ---------------------------------------------------------------------------

def _build_imported_program(src):
    """Build+link `src` through the do_imports=True link-mode pipeline
    (the `_build_async_program` harness is single-TU do_imports=False)."""
    import subprocess
    import tempfile
    import gimple_codegen
    import fire
    from build_config import find_gcc, find_gxx
    runtime_dir = os.path.join(HERE, 'runtime')
    sibling = []
    c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
        src, do_imports=True, filename='prog.mojo',
        link_objects_out=sibling)
    if not cpp_code:
        raise RuntimeError('expected non-empty generated .cpp')
    wd = tempfile.mkdtemp(prefix='mojo_imported_ctx_')
    c_path = os.path.join(wd, 'prog.c')
    cpp_path = os.path.join(wd, 'prog_async.cpp')
    with open(c_path, 'w') as f:
        f.write(c_code)
    with open(cpp_path, 'w') as f:
        f.write(cpp_code)
    gcc = find_gcc()
    gxx = find_gxx()
    objs = []
    jobs = [(c_path, 'p.o', gcc, ['-fgimple']),
            (cpp_path, 'pa.o', gxx, ['-std=c++20'])]
    for sp in sibling:
        if sp.endswith('.o'):
            objs.append(sp)
        else:
            jobs.append((sp, f'sib{len(jobs)}.o', gxx, ['-std=c++20']))
    jobs.append((os.path.join(runtime_dir, 'fire_runtime.c'), 'rt.o', gcc, []))
    jobs.append((os.path.join(runtime_dir, 'fire_async_runtime.cpp'),
                 'art.o', gxx, ['-std=c++20']))
    for srcf, out, cc, flags in jobs:
        o = os.path.join(wd, out)
        objs.append(o)
        r = subprocess.run([cc] + flags + [f'-I{runtime_dir}', '-c', '-o', o, srcf],
                           capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if r.returncode != 0:
            raise RuntimeError(f'compile of {out} failed: {r.stderr[:1500]}')
    exe = os.path.join(wd, 'prog.exe')
    r = fire.link_executable(objs, exe, cxx=True)
    if r.returncode != 0:
        raise RuntimeError(f'link failed: {r.stderr}')
    os.chmod(exe, 0o755)
    return exe


def _run_imported(name, src, expected):
    try:
        exe = _build_imported_program(src)
    except Exception as e:
        check(f'{name}: compiles', False, f'{e}')
        return
    check(f'{name}: compiles', True)
    r = run_captured([exe], text=True)
    check(f'{name}: runs cleanly', r.returncode == 0,
          f'rc={r.returncode} stderr={r.stderr[:300]}')
    check(f'{name}: stdout', r.stdout == expected,
          f'got {r.stdout!r}, want {expected!r}')


def test_imported_contextlib_full_usage():
    _run_imported('imported contextlib (managed + Dec)', '''import asyncio
from contextlib import asynccontextmanager, AsyncContextDecorator

@asynccontextmanager
async def managed(n):
    print("enter", n)
    try:
        yield n * 2
    finally:
        print("exit", n)

class Dec(AsyncContextDecorator):
    async def __aenter__(self):
        print("dec enter")
        return self
    async def __aexit__(self, exc_type, exc, tb):
        print("dec exit")
        return False

@Dec()
async def foo(a, b):
    print("foo", a, b)
    return a + b

async def main_co():
    async with managed(21) as v:
        print("value", v)
    r = await foo(20, 22)
    print("result", r)

def main():
    asyncio.run(main_co())
''', 'enter 21\nvalue 42\nexit 21\ndec enter\nfoo 20 22\ndec exit\nresult 42\n')


def test_imported_contextlib_reuse_and_direct_manager():
    # NOTE: the throw-into-generator cases (except-suppress, finally,
    # mismatch) live in the part13 tests below; this case stays on the
    # normal path. (Yield-from-handler inside the generator still
    # diverges — bug doc remainder.)
    _run_imported('imported Dec as manager + managed reuse', '''import asyncio
from contextlib import asynccontextmanager, AsyncContextDecorator

@asynccontextmanager
async def managed(n):
    print("enter", n)
    try:
        yield n * 2
    finally:
        print("exit", n)

class Dec(AsyncContextDecorator):
    async def __aenter__(self):
        print("dec enter")
        return self
    async def __aexit__(self, exc_type, exc, tb):
        print("dec exit")
        return False

async def main_co():
    async with Dec():
        print("in dec")
    async with managed(1) as a:
        print("a", a)
    async with managed(2) as b:
        print("b", b)

def main():
    asyncio.run(main_co())
''', 'dec enter\nin dec\ndec exit\nenter 1\na 2\nexit 1\nenter 2\nb 4\nexit 2\n')


# ---------------------------------------------------------------------------
# Part13: `athrow` resumption — an exception in the `async with` body is
# thrown into the async generator at its yield: `except` may suppress,
# `finally` runs, a mismatched exception propagates through `__aexit__`.
# ---------------------------------------------------------------------------

_CM_HEAD = '''import asyncio

async def agen():
    try:
        yield 14
    finally:
        print("gen cleanup")

class CM:
    def __init__(self):
        self.gen = agen()
    async def __aenter__(self):
        return await anext(self.gen)
    async def __aexit__(self, typ, value, traceback):
        if typ is None:
            try:
                await anext(self.gen)
            except StopAsyncIteration:
                return False
            else:
                try:
                    raise RuntimeError("generator didn't stop")
                finally:
                    await self.gen.aclose()
        else:
            try:
                await self.gen.athrow(value)
            except StopAsyncIteration as exc:
                return exc is not value
            except BaseException as exc:
                if exc is not value:
                    raise
                return False

'''


def test_throw_runs_finally_and_propagates():
    _run('athrow runs generator finally, mismatch propagates', _CM_HEAD + '''
async def main_co():
    try:
        async with CM() as v:
            print("value", v)
            raise ValueError("boom")
    except ValueError:
        print("outer caught")
    print("done")

def main():
    asyncio.run(main_co())
''', 'value 14\ngen cleanup\nouter caught\ndone\n')


def test_throw_suppressed_by_generator_except():
    src = _CM_HEAD.replace('''    finally:
        print("gen cleanup")''', '''    except ValueError:
        print("gen caught")''') + '''
async def main_co():
    try:
        async with CM() as v:
            print("value", v)
            raise ValueError("boom")
    except ValueError:
        print("outer caught")
    print("done")

def main():
    asyncio.run(main_co())
'''
    _run('athrow suppressed by generator except', src,
         'value 14\ngen caught\ndone\n')


def test_throw_mismatched_exception_propagates():
    src = _CM_HEAD.replace('''    finally:
        print("gen cleanup")''', '''    except ValueError:
        print("gen caught")''') + '''
async def main_co():
    try:
        async with CM() as v:
            print("value", v)
            raise TypeError("boom")
    except TypeError:
        print("outer caught type")
    except ValueError:
        print("outer caught value")
    print("done")

def main():
    asyncio.run(main_co())
'''
    _run('athrow mismatched exception propagates', src,
         'value 14\nouter caught type\ndone\n')


def test_imported_throw_suppressed_by_generator_except():
    _run_imported('imported athrow suppressed by generator except', '''import asyncio
from contextlib import asynccontextmanager

@asynccontextmanager
async def managed(n):
    try:
        yield n * 2
    except ValueError:
        print("gen caught")

async def main_co():
    try:
        async with managed(7) as v:
            print("value", v)
            raise ValueError("boom")
    except ValueError:
        print("outer caught")
    print("done")

def main():
    asyncio.run(main_co())
''', 'value 14\ngen caught\ndone\n')


def test_imported_throw_finally_and_mismatch():
    _run_imported('imported athrow finally + mismatch propagates', '''import asyncio
from contextlib import asynccontextmanager

@asynccontextmanager
async def managed(n):
    try:
        yield n * 2
    finally:
        print("gen cleanup")

async def main_co():
    try:
        async with managed(7) as v:
            print("value", v)
            raise TypeError("boom")
    except TypeError:
        print("outer caught type")
    print("done")

def main():
    asyncio.run(main_co())
''', 'value 14\ngen cleanup\nouter caught type\ndone\n')


def test_imported_yield_from_handler_raises_runtime_error():
    # Yield-from-handler after athrow: CPython's __aexit__ raises
    # RuntimeError("generator didn't stop after athrow()") out of the
    # async-with (uncaught here -> the program exits nonzero with that
    # message). The trailing try/finally in the shim __aexit__ DOES
    # survive lowering (round-5 correction of the round-4 note, which
    # was measured on a probe subset that omitted it).
    try:
        exe = _build_imported_program('''import asyncio
from contextlib import asynccontextmanager

@asynccontextmanager
async def managed(n):
    try:
        yield n * 2
    except ValueError:
        print("gen caught")
        yield 99

async def main_co():
    try:
        async with managed(7) as v:
            print("value", v)
            raise ValueError("boom")
    except ValueError:
        print("outer caught")
    print("done")

def main():
    asyncio.run(main_co())
''')
    except Exception as e:
        check('imported yield-from-handler: compiles', False, f'{e}')
        return
    check('imported yield-from-handler: compiles', True)
    r = run_captured([exe], text=True)
    check('imported yield-from-handler: RuntimeError escapes',
          r.returncode != 0 and r.stdout == 'value 14\ngen caught\n'
          and "generator didn't stop after athrow()" in r.stderr,
          f'rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:300]}')


def test_nested_sync_helper_in_async_fn():
    # Part14 item2: a nested sync helper called from an async body —
    # the unit's void-return scan must not count the helper's returns,
    # and the helper (incl. captures) compiles ahead of the unit.
    _run('nested sync helper in async fn', '''import asyncio

async def f():
    base = 40
    def h(x):
        return x + base
    print(h(2))

async def main_co():
    await f()

def main():
    asyncio.run(main_co())
''', '42\n')


def test_exc_attr_reads_on_handler_var():
    # Part14 item2: `exc.__cause__` on a handler-bound exc var is the
    # None word in this model (message-only exceptions carry no cause
    # graph); identity comparisons against it must compile and answer
    # False, and __traceback__ assignment is accepted.
    _run('exc attribute reads on handler var', '''import asyncio

async def f():
    try:
        raise ValueError("x")
    except ValueError as exc:
        print(exc.__cause__ is exc)
        exc.__traceback__ = None
        print("ok")

async def main_co():
    await f()

def main():
    asyncio.run(main_co())
''', 'False\nok\n')


def test_parameterized_agen_start_from_init():
    # Part14 item3: `self.gen = agen(7)` in sync __init__ crashed the
    # compiler (_emit_call saw (name, ctype) pairs where bare ctypes
    # belong). Now builds and runs.
    _run('parameterized agen start from __init__', '''import asyncio

async def agen(n):
    yield n * 2

class CM:
    def __init__(self):
        self.gen = agen(7)
    async def __aenter__(self):
        return await anext(self.gen)
    async def __aexit__(self, exc_type, exc, tb):
        return False

async def main_co():
    async with CM() as v:
        print("value", v)

def main():
    asyncio.run(main_co())
''', 'value 14\n')


def test_whole_contextlib_cpp_passes_gxx():
    # Part14 item2: the whole Lib/contextlib.py single-module .cpp must
    # pass g++ syntax (previously: undeclared _fix_exception_context,
    # exc.__cause__ on char*, void-__aexit__ suppress casts). Runtime
    # of the whole file in do_imports=False mode still stops at the
    # unresolved functools.wraps stub — not pinned here.
    import subprocess
    import tempfile
    import gimple_codegen
    from build_config import find_gxx
    src_path = os.environ.get(
        'CONTEXTLIB_SRC', '/Users/mrs/net/Python-3.14.6/Lib/contextlib.py')
    if not os.path.exists(src_path):
        check('whole Lib/contextlib.py .cpp passes g++', False,
              f'source not found: {src_path} (set CONTEXTLIB_SRC)')
        return
    with open(src_path) as f:
        src = f.read()
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            src, do_imports=False, filename='contextlib.py')
    except Exception as e:
        check('whole Lib/contextlib.py .cpp passes g++', False, f'{e}')
        return
    wd = tempfile.mkdtemp(prefix='ctx_gxx_')
    p = os.path.join(wd, 'ctx.cpp')
    with open(p, 'w') as f:
        f.write(cpp)
    r = subprocess.run([find_gxx(), '-std=c++20',
                        f'-I{os.path.join(HERE, "runtime")}',
                        '-fsyntax-only', p],
                       capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    errs = [l for l in r.stderr.splitlines() if 'error:' in l]
    check('whole Lib/contextlib.py .cpp passes g++', r.returncode == 0,
          '; '.join(errs[:3]))


def test_imported_sync_contextmanager_and_decorator():
    _run_imported('imported sync contextmanager + ContextDecorator', '''import asyncio
from contextlib import contextmanager, ContextDecorator

@contextmanager
def managed(n):
    print("enter", n)
    try:
        yield n * 2
    finally:
        print("exit", n)

class Dec(ContextDecorator):
    def __enter__(self):
        print("dec enter")
        return self
    def __exit__(self, exc_type, exc, tb):
        print("dec exit")
        return False

@Dec()
def foo(a, b):
    print("foo", a, b)
    return a + b

def main():
    with managed(21) as v:
        print("value", v)
    r = foo(20, 22)
    print("result", r)
''', 'enter 21\nvalue 42\nexit 21\ndec enter\nfoo 20 22\ndec exit\nresult 42\n')


def test_imported_sync_with_inside_async_body():
    _run_imported('imported sync with inside async body', '''import asyncio
from contextlib import contextmanager

@contextmanager
def managed(n):
    print("enter", n)
    try:
        yield n * 2
    finally:
        print("exit", n)

async def main_co():
    with managed(21) as v:
        print("value", v)
    print("done")

def main():
    asyncio.run(main_co())
''', 'enter 21\nvalue 42\nexit 21\ndone\n')


# NOTE (part16, landed): throwing into a field-held sync generator
# (`self.gen.throw(value)` in the shim __exit__) now lands in the body
# — except suppresses, finally runs, mismatches propagate — pinned by
# the throw cases below, same-module and imported.


def test_imported_sync_throw_suppresses():
    _run_imported('imported sync throw suppresses via generator except', '''import asyncio
from contextlib import contextmanager

@contextmanager
def managed(n):
    try:
        yield n * 2
    except ValueError:
        print("gen caught")

def main():
    try:
        with managed(7) as v:
            print("value", v)
            raise ValueError("boom")
    except ValueError:
        print("outer caught")
    print("done")
''', 'value 14\ngen caught\ndone\n')


def test_imported_sync_throw_finally_and_mismatch():
    _run_imported('imported sync throw finally + mismatch propagates', '''import asyncio
from contextlib import contextmanager

@contextmanager
def managed(n):
    try:
        yield n * 2
    finally:
        print("gen cleanup")

def main():
    try:
        with managed(7) as v:
            print("value", v)
            raise TypeError("boom")
    except TypeError:
        print("outer caught type")
    print("done")
''', 'value 14\ngen cleanup\nouter caught type\ndone\n')


def test_field_held_gen_throw_suppresses_same_module():
    _run('field-held gen throw suppresses (same-module)', '''import asyncio

def gen():
    try:
        yield 14
    except ValueError:
        print("gen caught")
        return

class CM:
    def __init__(self):
        self.gen = gen()
    def __enter__(self):
        return next(self.gen)
    def __exit__(self, typ, value, tb):
        if typ is None:
            try:
                next(self.gen)
            except StopIteration:
                return False
            return False
        try:
            self.gen.throw(value)
        except StopIteration as exc:
            return exc is not value
        except BaseException as exc:
            if exc is not value:
                raise
            return False

async def main_co():
    try:
        with CM() as v:
            print("value", v)
            raise ValueError("boom")
    except ValueError:
        print("outer caught")
    print("done")

def main():
    asyncio.run(main_co())
''', 'value 14\ngen caught\ndone\n')


def test_plain_with_return_evaluates_before_exit():
    # Part17 item1: plain `with CM():` (direct struct manager, sync
    # code) — the round-5 "hang" reproducers were contention timeouts
    # in the probes, not a product hang (baseline-verified timing);
    # the ordering pin is the real content: return value evaluates,
    # then __exit__ runs, then the value is delivered.
    from test_gimple_runner import compile_mojo_to_gimple_exe
    src = '''class CM:
    def __enter__(self):
        print("enter")
        return self
    def __exit__(self, typ, value, tb):
        print("exit")
        return False
def g():
    print("g body")
    return 42
def f():
    with CM():
        return g()
def main():
    with CM():
        x = 42
    print("after", x)
    print("result", f())
'''
    try:
        exe = compile_mojo_to_gimple_exe(src)
        r = run_captured([exe], text=True)
        check('plain with: return evaluates before __exit__',
              r.returncode == 0 and r.stdout ==
              'enter\nexit\nafter 42\nenter\ng body\nexit\nresult 42\n',
              f'rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]}')
    except Exception as e:
        check('plain with: return evaluates before __exit__', False, f'{e}')


def test_dyn_throw_on_non_generator_is_loud():
    # Part17 item2: dyn throw on a word that is not a registered
    # gensig handle refuses loudly (AttributeError named "throw"),
    # never a silent no-op.
    from test_gimple_runner import compile_mojo_to_gimple_exe
    src = '''def main():
    x = 42
    x.throw(ValueError("boom"))
'''
    try:
        exe = compile_mojo_to_gimple_exe(src)
        r = run_captured([exe], text=True)
        check('dyn throw on non-generator is loud',
              r.returncode != 0 and 'AttributeError: throw' in r.stderr,
              f'rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:300]}')
    except Exception as e:
        check('dyn throw on non-generator is loud', False, f'{e}')


def run_all():
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, f'exception: {e}')
    print(f'\n{_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
