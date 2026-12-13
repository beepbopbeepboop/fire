"""REAL behavioral test for `await <call through a callable word>` in a
compiled (MOJO_CORO=stackswitch, the default) async function body -- the
stack-switch twin of `test_await_callable_param.py` (which pins the
MOJO_CORO=cpp backend).

Filed from the stage-1 closure residue (`__mgco_contextlib_w_start`):
the stack-switch await rewrite built `{base}_start` for the callee NAME,
so `await w()` through a callable-word parameter manufactured
`__mgco_<module>_w_start` -- a weak "unavailable in compiled mode" stub
returning 0 -- and the await drove a no-op (`print(asyncio.run(outer(inc)))`
printed the stub text and 0 instead of 2). That stub was the one left in
the stage-1 bootstrap closure dump (the contextlib shim's
`_run_word(w): await w()`), keeping `bootstrap-stage1-transitive` OFF.

The fix: `_await_drive_stmts`/`_async_for_drive_stmts` leave a fresh
await whose callee has callable-word evidence (`_scan_callable_word_vars`:
parameters, their aliases, locals bound from a bare async-def name) as
the ordinary call through the word. The emitter lowers that call to the
runtime fnptr/dyn dispatch (`mojo_fnptr_call_N` / `mojo_dyn_call`
packing for spreads and kwargs -- the same dispatch
`_cpp_dyn_call_expr` packs for on the cpp backend), invoking the word's
`_start` and handing the generic drive loop a real `MojoGenerator *`.

Each case builds and RUNS a real executable through
`test_coro_nested_async_capture._build_and_run` (gcc -fgimple .c + the
A3 stack-switch runtimes), so every assertion is on the program's ACTUAL
stdout, compared against CPython running the same source. The stub
check is asserted per case too: the generated C must carry no weak
"unavailable in compiled mode" definition for the awaited name.

Run:  python3 test_await_callable_param_gimple.py
"""
import os
import sys

os.environ['MOJO_CORO'] = 'stackswitch'

import test_coro_nested_async_capture as H  # noqa: E402
import gimple_codegen  # noqa: E402
from exec_budget import run_captured  # noqa: E402

_PASS = 0
_FAIL = 0


def _cpython_stdout(src: str) -> str:
    """What CPython prints for `src` (the parity bar). The compiled path
    treats a top-level `def main()` as the program ENTRYPOINT, so CPython
    needs the call appended."""
    r = run_captured([sys.executable, '-c', src + "\nmain()\n"])
    if r.returncode != 0:
        raise RuntimeError(f"CPython rejected the case: {r.stderr}")
    return r.stdout


def _has_stub_definition(c_code: str) -> bool:
    return ('__attribute__((weak))' in c_code
            and 'unavailable in compiled mode' in c_code)


def test_case(name: str, src: str):
    global _PASS, _FAIL
    try:
        want = _cpython_stdout(src)
        c_code = gimple_codegen.compile_to_gimple(
            src, do_imports=False, filename='prog.mojo')
        if _has_stub_definition(c_code):
            print(f"FAIL  {name}: generated C carries a weak "
                  f"'unavailable in compiled mode' stub definition")
            _FAIL += 1
            return
        got = H._build_and_run(src, require=())
        if got != want:
            print(f"FAIL  {name}: expected {want!r}, got {got!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def main():
    # Direct callable-valued PARAMETER, fixed argument (the filed shape).
    test_case("await_callable_param_fixed_arg", """\
import asyncio

async def inc(x):
    return x + 1

async def outer(cb):
    y = await cb(1)
    return y

def main():
    print(asyncio.run(outer(inc)))
""")

    # The shim's own shape verbatim: a zero-argument await through a
    # parameter word (`_run_word(w): await w()`), the callback stored and
    # passed as a bare async-def value.
    test_case("await_callable_param_zero_arg_word", """\
import asyncio

async def on_exit():
    print("exited")

async def _run_word(w):
    await w()

async def run_one():
    print("body")
    await _run_word(on_exit)
    print("done")

def main():
    asyncio.run(run_one())
""")

    # Local ALIAS of a parameter (`f = cb; await f()`).
    test_case("await_callable_param_alias", """\
import asyncio

async def inc(x):
    return x + 1

async def outer(cb):
    f = cb
    y = await f(41)
    return y

def main():
    print(asyncio.run(outer(inc)))
""")

    # Word LOCAL bound from a bare async-def name (`w = mul; await w(..)`).
    test_case("await_callable_word_local", """\
import asyncio

async def mul(a, b):
    return a * b

async def run2(a, b):
    w = mul
    r = await w(a, b)
    return r

def main():
    print(asyncio.run(run2(6, 7)))
""")

    # Star args through the word: `await cb(*args, **kwds)` with the
    # packed pair passed IN as ordinary list/dict parameters (the
    # ordinary spread call's `mojo_dyn_call` packing). The cpp twin's
    # variadic-parameter form (`outer(cb, *args, **kwds)` called with
    # varargs from sync code) is NOT used here: in stack-switch mode
    # that call site is broken independently of this fix (measured on
    # the pre-fix tree too -- `__mgco_outer_start` declared with the
    # packed pair but called without the kwargs slot), so it would pin
    # the wrong bug.
    test_case("await_callable_param_star_args", """\
import asyncio

async def add3(a, b, c):
    return a + b + c

async def outer(cb, args, kwds):
    r = await cb(*args, **kwds)
    return r

def main():
    print(asyncio.run(outer(add3, [1, 2, 3], {})))
""")

    # String + int arguments through the word (the AsyncExitStack
    # callback shape): argument kinds must survive the word call.
    test_case("await_callable_param_str_arg", """\
import asyncio

async def on_exit(tag, code):
    print("exited", tag, code)

async def outer(cb):
    await cb("x", 7)

def main():
    asyncio.run(outer(on_exit))
""")

    # Two dynamic awaits in sequence, the second fed by the first's value.
    test_case("two_sequential_dynamic_awaits", """\
import asyncio

async def inc(x):
    return x + 1

async def outer(cb):
    a = await cb(1)
    b = await cb(a)
    return a + b

def main():
    print(asyncio.run(outer(inc)))
""")

    # Regression guard: a DEFINED async callee still constructs via its
    # own `_start` (the evidence gate must not capture every bare name).
    test_case("await_defined_callee_unchanged", """\
import asyncio

async def inc(x):
    return x + 1

async def outer(x):
    y = await inc(x)
    return y

def main():
    print(asyncio.run(outer(41)))
""")

    print(f"\n{_PASS} passed, {_FAIL} failed")
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
