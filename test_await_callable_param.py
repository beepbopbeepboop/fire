"""REAL behavioral test for `await <call through a callable word>` in a
compiled (`MOJO_CORO=cpp`) async function body -- the captured-callback
split's part 2 (its doc was deleted when this file started passing).

The callee is a callable-valued parameter of the compiled unit, a word local
holding one, or an unpacked call word -- exactly `_cpp_dyn_call_expr`'s gate.
The call is packed and dispatched through `mojo_dyn_call` (the one packing
implementation), and the frame word it returns is driven by the type-erased
`_mojoasync_DynAwaiter` that a stored handle (`await c`) uses too.

Each case builds and RUNS a real executable through
`test_gimple_async_runner._build_async_program` (gcc -fgimple .c + g++
-std=c++20 .cpp + the two runtimes, linked with g++), so every assertion is on
the program's ACTUAL stdout, compared against what CPython running the same
source prints. Part 1 (a compiled async function used as a bare VALUE emits
`<base>_start`) is what makes these cases link at all.

Known limitation (documented here, not silently dropped):
`mojo_dyn_call`'s plain-function-pointer route binds positionally and ignores
extra positional arguments past the callee's arity, where CPython raises
TypeError. The star-args case below therefore calls a callee whose arity
matches its arguments, which is exactly the limitation's own boundary.
"""
import os
import subprocess
import sys

from build_config import find_gcc, find_gxx  # noqa: F401  (harness imports them)

# This file exercises the gimple_cpp_* C++20-coroutine backend end to end, so
# pin the C++ path explicitly: the A3 stack-switch backend is the default and
# would compile these bodies into `__mgco_*` trampolines with an EMPTY
# companion .cpp. Same pin, same reason, as test_gimple_async_runner.py.
os.environ.setdefault('MOJO_CORO', 'cpp')

from test_gimple_async_runner import _build_async_program
from exec_budget import RUN_TIMEOUT_S

_PASS = 0
_FAIL = 0


def _cpython_stdout(src: str) -> str:
    """What CPython prints for `src` (the parity bar). Raises if CPython
    itself rejects the source, which would mean the case is not a valid
    program in the first place.

    The compiled path treats a top-level `def main()` as the program
    ENTRYPOINT (it generates the C `main` that calls it), so the source has
    no `main()` call of its own; CPython needs one, appended here only."""
    r = subprocess.run([sys.executable, '-c', src + "\nmain()\n"],
                       capture_output=True, text=True,
                       timeout=RUN_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"CPython rejected the case: {r.stderr}")
    return r.stdout


def test_await_callable_stdout(name: str, src: str):
    """Build and run `src` with MOJO_CORO=cpp; its stdout must equal CPython's
    on the same source."""
    global _PASS, _FAIL
    try:
        want = _cpython_stdout(src)
        exe = _build_async_program(src)
        p = subprocess.run([exe], capture_output=True, timeout=RUN_TIMEOUT_S)
        got = p.stdout.decode()
        if got != want:
            print(f"FAIL  {name}: expected {want!r}, got {got!r} "
                  f"(rc={p.returncode}, stderr={p.stderr[:300]!r})")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def test_await_callable_refused(name: str, src: str, expected_substr: str):
    """A callee the dynamic-call gate cannot claim must still hit the existing
    honest whole-module refusal -- never a guess, never a silent miscompile."""
    global _PASS, _FAIL
    import gimple_codegen
    try:
        gimple_codegen.compile_to_gimple_with_cpp(src)
    except Exception as e:
        if expected_substr in str(e):
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: wrong error: {e}")
            _FAIL += 1
        return
    print(f"FAIL  {name}: expected a refusal containing {expected_substr!r}, "
          "compile_to_gimple_with_cpp succeeded instead")
    _FAIL += 1


def main():
    # ── The three acceptance shapes ─────────────────────────────────────────
    # Direct callable-valued PARAMETER, fixed argument. `inc` flows in as a
    # bare value at the call site (part 1's redirect), the call dispatches
    # through mojo_dyn_call, and the frame it mints is awaited.
    test_await_callable_stdout("await_callable_param_fixed_arg", """\
import asyncio

async def inc(x):
    return x + 1

async def outer(cb):
    y = await cb(1)
    return y

def main():
    print(asyncio.run(outer(inc)))
""")

    # Direct callable-valued parameter, star args: `await cb(*args, **kwds)`
    # through the same packing `mojo_dyn_call` already does for an ordinary
    # call through the word (mojo_args_extend_word / mojo_kwargs_merge_word).
    # The callee's arity matches its arguments -- the documented limitation.
    test_await_callable_stdout("await_callable_param_star_args", """\
import asyncio

async def add3(a, b, c):
    return a + b + c

async def outer(cb, *args, **kwds):
    r = await cb(*args, **kwds)
    return r

def main():
    print(asyncio.run(outer(add3, 1, 2, 3)))
""")

    # Word LOCAL holding a compiled async function (the exit-stack driver
    # shape: `w = make_wrapper(); await w(a, b, c)`).
    test_await_callable_stdout("await_callable_word_local", """\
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

    # ── The awaited callback's return value reaches the awaiting coroutine ──
    test_await_callable_stdout("awaited_value_reaches_caller", """\
import asyncio

async def dbl(x):
    return x * 2

async def outer(cb):
    y = await cb(21)
    return y + 1

def main():
    print(asyncio.run(outer(dbl)))
""")

    # ── Real suspension through the dynamic awaiter ────────────────────────
    # The awaited callee itself suspends on the timer queue, so the caller is
    # suspended by the generic awaiter and resumed by the CALLEE's final
    # awaiter through the promise's `continuation` -- the head view and the
    # scheduling story, not just a frame that completes immediately.
    test_await_callable_stdout("awaited_callee_itself_suspends", """\
import asyncio

async def slow(x):
    await asyncio.sleep(0.02)
    return x + 5

async def outer(cb):
    y = await cb(1)
    return y

def main():
    print(asyncio.run(outer(slow)))
""")

    # Two dynamic awaits in sequence, the second fed by the first's value.
    test_await_callable_stdout("two_sequential_dynamic_awaits", """\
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

    # ── Exception propagation: the awaiter rethrows the callee's pending
    # `_MojoCppExc` into the awaiting coroutine's own try/except, matching
    # CPython's `await` propagating an exception.
    test_await_callable_stdout("awaited_callback_exception_caught", """\
import asyncio

async def boom(x):
    raise ValueError("kaboom")

async def outer(cb):
    try:
        await cb(1)
        return 0
    except ValueError:
        return 7

def main():
    print(asyncio.run(outer(boom)))
""")

    # ── A non-awaitable callee word is a CATCHABLE TypeError, never a garbage
    # frame: the runtime ops registry has no record for the word a plain
    # function returned, and the lowering refuses it with a TypeError tag
    # (the ValueError arm ahead of it pins that the tag is real, not the
    # codegen's lenient untagged-0 routing). CPython evaluates the call
    # first, then refuses to await its result.
    test_await_callable_stdout("non_awaitable_callee_typeerror", """\
import asyncio

async def outer(cb):
    try:
        await cb(1)
        return 0
    except ValueError:
        return 1
    except TypeError:
        return 99

def plain(x):
    return x + 1

def main():
    print(asyncio.run(outer(plain)))
""")

    # ── An unresolvable / non-gate callee keeps the existing honest refusal:
    # `n` is an ordinary int word (not a parameter, not a word local), so the
    # dynamic-call gate declines and the module falls back to interpreting
    # from source instead of emitting a call through an integer.
    test_await_callable_refused("non_gate_callee_still_refused", """\
import asyncio

async def outer():
    n = 1
    y = await n(2)
    return y

def main():
    print(asyncio.run(outer()))
""", "Unsupported shape(s)")

    print(f"\n{_PASS} passed, {_FAIL} failed")
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
