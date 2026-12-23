"""REAL behavioral tests for device_context.mojo's follow-on async support,
landed this session on top of the general closure-capture fixes in
test_closure_capture_comptime_func_params.py:

  1. Void/None-returning compiled async functions (`async def f() -> None:`
     or unannotated with no value-carrying `return` anywhere) — previously
     an honest whole-module refusal ("every `return` must carry a scalar
     value"); device_context.mojo's `async def wrapper(...) capturing ->
     None:` closures never return a value at all.
  2. A NESTED async closure (defined inside a struct method, not itself a
     method or a top-level function) — a shape neither the top-level
     free-function async pre-pass nor the generator/async-METHOD passes
     ever attempted. Its captured free variable(s) (the enclosing method's
     comptime-threaded function parameter) are threaded through as an
     ordinary trailing parameter of the compiled coroutine unit, and the
     `wrapper()` call site (inside the method's own ordinary GIMPLE body)
     supplies them automatically.
  3. A bare CallExpr inside a compiled async closure's body, calling the
     captured function-type value (`func()`/`func(idx)`) — the coroutine
     sub-compiler (_cpp_expr/_cpp_stmt) previously had no CallExpr case at
     all.
  4. The `std.builtin.coroutine` primitives device_context.mojo's real code
     actually uses on the resulting coroutine object: `_set_noop_callback()`
     (a no-op, matching this codegen's synchronous-stub simplification),
     `_take_handle()` (returns the same MojoAsync* handle as a plain
     int64_t), and `_coro_resume_fn`/`_coro_destroy_fn` used as bare
     function-pointer VALUES (substituted for this codegen's own generic
     `mojo_coro_resume_generic`/`mojo_coro_destroy_generic`), wired through
     `external_call["AsyncRT_DeviceContext_enqueueHostFunction", ...]` (the
     honest synchronous-simplification stub from runtime/
     fire_async_runtime.h/.cpp, commit 2ea4eaf) to ACTUALLY invoke the
     captured function for real.

This compiles + links + RUNS the full device_context.mojo-shaped repro
(not compile-only) and asserts on real stdout — verifying the captured
function genuinely gets called via the runtime stub's resume callback,
not just that the pieces compile.
"""
import os
import subprocess
import tempfile

import gimple_codegen
from mojo.middle import coro
from build_config import find_gcc, find_gxx
from test_coro_future_await import _build_and_run as _build_stackswitch
from exec_budget import COMPILE_TIMEOUT_S, run_captured

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(HERE, 'runtime')
RUNTIME_C = os.path.join(RUNTIME_DIR, 'fire_runtime.c')
ASYNC_RUNTIME_CPP = os.path.join(RUNTIME_DIR, 'fire_async_runtime.cpp')
GCC = find_gcc()
GXX = find_gxx()

_PASS = 0
_FAIL = 0


def check(name, cond, detail=""):
    global _PASS, _FAIL
    if cond:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}  {detail}")
        _FAIL += 1


def _build_and_run(mojo_src: str) -> str:
    """Compile mojo_src (written to a REAL file — the method-comptime-
    parameter-threading registration in gen_module reads the source back
    off disk, see _method_threaded_comptime_params) to real .c/.cpp text,
    build both with gcc -fgimple / g++ -std=c++20, link against this
    project's own runtime/fire_runtime.c + runtime/fire_async_runtime.cpp
    via fire.py's real link_executable(cxx=True), run it, and return
    stdout. Mirrors test_gimple_async_runner.py's harness shape."""
    with tempfile.TemporaryDirectory(prefix='mojo_async_void_',
                                     ignore_cleanup_errors=True) as wd:
        src_path = os.path.join(wd, 'prog.mojo')
        with open(src_path, 'w') as f:
            f.write(mojo_src)

    # The companion .cpp is the C++20-coroutine backend's output (MOJO_CORO=cpp,
        # the escape hatch). Pinned around this one compile, the way test_taskgroup.py
        # does it process-wide, because the stack-switch default never emits one.
        with coro.pinned('cpp'):
            c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(mojo_src, filename=src_path)
        if not cpp_code:
            raise RuntimeError(
                "expected a non-empty generated .cpp — this source doesn't "
                "actually contain a supported async function/closure")

        c_path = os.path.join(wd, 'prog.c')
        cpp_path = os.path.join(wd, 'prog_async.cpp')
        with open(c_path, 'w') as f:
            f.write(c_code)
        with open(cpp_path, 'w') as f:
            f.write(cpp_code)

        c_o = os.path.join(wd, 'prog.o')
        async_o = os.path.join(wd, 'prog_async.o')
        runtime_o = os.path.join(wd, 'fire_runtime.o')
        async_runtime_o = os.path.join(wd, 'fire_async_runtime.o')
        exe = os.path.join(wd, 'prog.exe')

        r = subprocess.run([GCC, '-fgimple', f'-I{RUNTIME_DIR}', '-c', '-o', c_o, c_path],
                            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if r.returncode != 0:
            raise RuntimeError(f"gcc -fgimple compile of .c failed: {r.stderr}\n---\n{c_code}")

        r = subprocess.run([GXX, '-std=c++20', f'-I{RUNTIME_DIR}', '-c', '-o', async_o, cpp_path],
                            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if r.returncode != 0:
            raise RuntimeError(f"g++ compile of .cpp failed: {r.stderr}\n---\n{cpp_code}")

        r = subprocess.run([GCC, f'-I{RUNTIME_DIR}', '-c', '-o', runtime_o, RUNTIME_C],
                            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if r.returncode != 0:
            raise RuntimeError(f"gcc compile of fire_runtime.c failed: {r.stderr}")

        r = subprocess.run([GXX, '-std=c++20', f'-I{RUNTIME_DIR}', '-c', '-o', async_runtime_o,
                            ASYNC_RUNTIME_CPP], capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if r.returncode != 0:
            raise RuntimeError(f"g++ compile of fire_async_runtime.cpp failed: {r.stderr}")

        import fire
        r = fire.link_executable([c_o, async_o, runtime_o, async_runtime_o], exe, cxx=True)
        if r.returncode != 0:
            raise RuntimeError(f"link_executable(cxx=True) failed: {r.stderr}")

        os.chmod(exe, 0o755)
        r = run_captured([exe])
        if r.returncode != 0:
            raise RuntimeError(f"program exited {r.returncode}, stderr={r.stderr}")
        return r.stdout


def test_void_returning_async_function_driven_via_asyncio_run():
    """A plain top-level async function with no return value at all,
    actually driven to completion via asyncio.run(...) (not just
    constructed) — proves the void co_return/return_void() plumbing is
    real, not just "doesn't fail to compile"."""
    src = """\
import asyncio

async def noop() -> None:
    print(42)

def main() raises:
    asyncio.run(noop())
"""
    out = _build_and_run(src)
    check("void async function actually runs its body via asyncio.run(...)",
          out == "42\n", detail=repr(out))


def test_device_context_shaped_repro_end_to_end():
    """The real device_context.mojo shape, full chain: a comptime
    function-typed bracket method parameter, a nested async closure
    capturing it, `_set_noop_callback()`/`_take_handle()`, and
    `_coro_resume_fn`/`_coro_destroy_fn` threaded through `external_call[
    "AsyncRT_DeviceContext_enqueueHostFunction", ...]` — must actually
    invoke `func_impl` for real (via the runtime stub's synchronous
    resume_fn callback), not merely construct-and-never-run it."""
    src = """\
from std.builtin.coroutine import AnyCoroutine, _coro_resume_fn, _coro_destroy_fn

struct Ctx:
    var _handle: Int
    def __init__(out self):
        self._handle = 0

    def enqueue_cpu_function[
        func: def() capturing -> None,
    ](self) raises:
        async def wrapper() capturing -> None:
            func()

        var coro = wrapper()
        coro._set_noop_callback()
        external_call["AsyncRT_DeviceContext_enqueueHostFunction", UnsafePointer[Int8]](
            self._handle,
            _coro_resume_fn,
            _coro_destroy_fn,
            coro^._take_handle(),
        )

fn func_impl():
    print("ran-for-real")

def main() raises:
    var c = Ctx()
    c.enqueue_cpu_function[func_impl]()
    print("done")
"""
    out = _build_and_run(src)
    check("device_context.mojo-shaped repro: func_impl actually invoked via the runtime stub",
          out == "ran-for-real\ndone\n", detail=repr(out))


def test_enqueue_cpu_range_shaped_repro_multiple_handles():
    """device_context.mojo's SECOND real shape: `wrapper(idx: Int)` (an
    ordinary int64_t parameter, not just captures), called in a loop to
    build up a List[AnyCoroutine] of handles, then all enqueued together
    via AsyncRT_DeviceContext_enqueueHostFunctionRange. Each of the three
    handles must independently drive its own captured call with the right
    index."""
    src = """\
from std.builtin.coroutine import AnyCoroutine, _coro_resume_fn, _coro_destroy_fn

struct Ctx:
    var _handle: Int
    def __init__(out self):
        self._handle = 0

    def enqueue_cpu_range[
        func: def(count: Int) capturing -> None,
    ](self, count: Int) raises:
        var handles = List[Int](capacity=count)

        async def wrapper(idx: Int) capturing -> None:
            func(idx)

        for j in range(count):
            var coro = wrapper(j)
            coro._set_noop_callback()
            handles.append(coro^._take_handle())

        for h in handles:
            external_call["AsyncRT_DeviceContext_enqueueHostFunction", UnsafePointer[Int8]](
                self._handle,
                _coro_resume_fn,
                _coro_destroy_fn,
                h,
            )

fn print_idx(i: Int):
    print("idx", i)

def main() raises:
    var c = Ctx()
    c.enqueue_cpu_range[print_idx](3)
"""
    out = _build_and_run(src)
    check("enqueue_cpu_range-shaped repro: three captured calls, each with the right idx",
          out == "idx 0\nidx 1\nidx 2\n", detail=repr(out))


def test_comptime_bracket_arg_not_counted_as_user_positional():
    """Regression pin for the threaded-comptime arity judgement: a method
    whose comptime bracket parameter is threaded onto the call as a trailing
    runtime argument must count only what the USER wrote when it raises
    CPython's "takes N positional arguments but M were given". Counting the
    threaded `func` made the valid `c.m[f]()` reject itself (the whole
    device_context-shaped chain went red on the gate at 83133fdc10), and the
    surplus `c.m[f](5)` reported "but 3 were given" for one user argument.
    The valid call must run, and the surplus must raise with the user's count."""
    src = """\
async def noop() -> None:
    pass

struct Ctx:
    var _handle: Int
    def __init__(out self):
        self._handle = 0

    def enqueue_cpu_function[
        func: def() capturing -> None,
    ](self) raises:
        func()

fn func_impl():
    print("ran-for-real")

def main() raises:
    var c = Ctx()
    try:
        c.enqueue_cpu_function[func_impl](5)
    except e:
        print("caught", e)
    c.enqueue_cpu_function[func_impl]()
    print("done")
"""
    out = _build_and_run(src)
    check("comptime bracket arg: surplus user positional reports the user's count",
          out == ("caught Ctx.enqueue_cpu_function() takes 1 positional argument "
                  "but 2 were given\nran-for-real\ndone\n"),
          detail=repr(out))


def test_cpp_harness_pins_its_own_backend():
    """Regression pin for the gate job's three failures: importing this
    file's stack-switch harness (test_coro_future_await) used to leave
    MOJO_CORO=stackswitch set process-wide, so the cpp-path cases above were
    lowered by the A3 backend — no generated .cpp at all for a void async
    function, and stack-switch runtime symbols in a harness that links only
    fire_runtime/fire_async_runtime. The harness must select the backend it
    names regardless of the caller's environment."""
    src = """\
import asyncio

async def noop() -> None:
    print(7)

def main() raises:
    asyncio.run(noop())
"""
    prev = os.environ.get('MOJO_CORO')
    os.environ['MOJO_CORO'] = 'stackswitch'
    try:
        out = _build_and_run(src)
    finally:
        if prev is None:
            os.environ.pop('MOJO_CORO', None)
        else:
            os.environ['MOJO_CORO'] = prev
    check("cpp-path harness compiles the cpp backend even under MOJO_CORO=stackswitch",
          out == "7\n", detail=repr(out))


def _async_refusal(src: str) -> str | None:
    # Compile-only: the refusal is raised by the async lowering itself, so
    # no gcc/link is needed to observe it. None means the module compiled.
    try:
        gimple_codegen.compile_to_gimple_with_cpp(src, do_imports=False)
    except RuntimeError as e:
        return str(e)
    return None


def test_async_mixed_return_kinds_refused():
    # `return 1` and `return "s"` share the one int64_t result slot: awaited,
    # the string came back as its pointer printed as a number (measured
    # 4367193456). Must refuse, not compile.
    src = ('async def f(x: Int):\n'
           '    if x > 0:\n'
           '        return 1\n'
           '    return "s"\n'
           '\n'
           'def main():\n'
           '    print(0)\n')
    msg = _async_refusal(src)
    check('async mixed return kinds refused',
          msg is not None and 'disagree on one kind' in msg, detail=repr(msg))


def test_async_float_and_int_returns_refused():
    # `return 1.5` and `return x` (an Int) cannot share one typed result slot:
    # awaited, one of the two would come back as the other's bits. Refused.
    src = ('async def f(x: Int) -> Float64:\n'
           '    if x > 0:\n'
           '        return 1.5\n'
           '    return x\n'
           '\n'
           'def main():\n'
           '    print(0)\n')
    msg = _async_refusal(src)
    check('async float and int returns refused',
          msg is not None and 'disagree on one kind' in msg, detail=repr(msg))


# The awaiting side reads the typed result slot back as the callee's own kind
# (coro.py's _ASYNC_BITS_SHIM). Each case below was measured against Python's
# output: a float used to come back as its truncated integer, a string as its
# pointer printed as a number, and a bool as `1`.
_SHIM_REQUIRE = ('__mojo_bits_d', '__mojo_bits_b', '__mojo_bits_p',
                 '__mojo_gen_set_return_d', '__mojo_gen_set_return_p')


def test_async_float_result_awaited_and_driven():
    src = ('import asyncio\n'
           'async def f() -> Float64:\n'
           '    return 1.5\n'
           'async def amain() -> None:\n'
           '    print(await f())\n'
           'async def g() -> Float64:\n'
           '    return 2.25\n'
           'def main():\n'
           '    asyncio.run(amain())\n'
           '    print(asyncio.run(g()))\n')
    out = _build_stackswitch(src, require=_SHIM_REQUIRE)
    check('async Float64 result round-trips through await and asyncio.run',
          out == '1.5\n2.25\n', detail=repr(out))


def test_async_float_result_through_task_and_handle():
    src = ('import asyncio\n'
           'async def f() -> Float64:\n'
           '    return 3.5\n'
           'async def h() -> Float64:\n'
           '    return 4.5\n'
           'async def amain() -> None:\n'
           '    var t = create_task(f())\n'
           '    var x = await t\n'
           '    print(x)\n'
           'def main():\n'
           '    asyncio.run(amain())\n'
           '    var t2 = create_task(f())\n'
           '    print(t2.wait())\n'
           '    var c = h()\n'
           '    print(asyncio.run(c))\n')
    out = _build_stackswitch(src, require=_SHIM_REQUIRE)
    check('async Float64 result round-trips through await, a task and a bound handle',
          out == '3.5\n3.5\n4.5\n', detail=repr(out))


def test_async_string_result_awaited():
    src = ('import asyncio\n'
           'async def f() -> String:\n'
           '    return "s"\n'
           'def main():\n'
           '    print(asyncio.run(f()))\n')
    out = _build_stackswitch(src, require=_SHIM_REQUIRE)
    check('async String result round-trips through asyncio.run',
          out == 's\n', detail=repr(out))


def test_async_bool_result_prints_as_bool():
    src = ('import asyncio\n'
           'async def f(x: Int):\n'
           '    return x > 1\n'
           'def main():\n'
           '    print(asyncio.run(f(2)))\n')
    out = _build_stackswitch(src, require=_SHIM_REQUIRE)
    check('async bool result prints True, not its 0/1 integer',
          out == 'True\n', detail=repr(out))


def test_async_same_kind_returns_still_compile():
    # Two int returns agree, and a nested def's own mixed returns belong to
    # the nested def, not to the async function. Both must keep compiling.
    src = ('async def f(x: Int):\n'
           '    def helper():\n'
           '        return "s"\n'
           '    if x > 0:\n'
           '        return 1\n'
           '    return 2\n'
           '\n'
           'def main():\n'
           '    print(0)\n')
    msg = _async_refusal(src)
    check('async same-kind returns still compile', msg is None, detail=repr(msg))


def test_lift_refuses_nested_async_def_closing_over_comptime_callable_param():
    """Regression pin for the async-lift enqueue_cpu unresolved-callee bug:
    a nested `async def` that references the enclosing method's function-typed
    comptime bracket parameter (`func: def() capturing -> None`) must NOT be
    lifted to module level as `__lift_<Owner>_<method>_<name>` — the lifted
    copy would leave `func` bound to nothing, and the coroutine body checker
    refuses the module with "a call to unresolved callee 'func(...)'". It
    must stay nested, where the nested-async-closure path captures the
    callable as a declared callable-value local."""
    from fire_compiler import Parser, py_tokenize_named
    src = """\
struct Ctx:
    var _handle: Int
    def __init__(out self):
        self._handle = 0

    def enqueue_cpu_function[
        func: def() capturing -> None,
    ](self) raises:
        async def wrapper() capturing -> None:
            func()
"""
    from fire_compiler import FunctionDef
    stmts = Parser(py_tokenize_named(src, '<lift-pin>')).parse_module()
    coro._lift_capture_free_nested_scopes(stmts)

    def all_defs(ss):
        for st in ss:
            if isinstance(st, FunctionDef):
                yield st
                yield from all_defs(st.body)
            elif hasattr(st, 'methods') and st.methods:
                yield from all_defs(st.methods)
            elif hasattr(st, 'body') and isinstance(st.body, list):
                yield from all_defs(st.body)

    names = [d.name for d in all_defs(stmts)]
    lifted = [n for n in names if n.startswith('__lift_')]
    if lifted or 'wrapper' not in names:
        # raise (not just check()) so a failure is visible to BOTH runners:
        # this file is registered as `python3 test_async_void_return.py`
        # (run_all counts check() failures), but under pytest only an
        # exception fails the test.
        raise AssertionError(
            f"nested async def closing over a comptime callable param was "
            f"lifted out of its method (or dropped): {names}")
    check("nested async def closing over a comptime callable param is NOT lifted to __lift_*",
          True, detail=repr(names))


def run_all():
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, detail=f"exception: {e}")
    print(f"\nResults: {_PASS} passed, {_FAIL} failed")
    return _FAIL == 0


if __name__ == '__main__':
    import sys
    sys.exit(0 if run_all() else 1)
