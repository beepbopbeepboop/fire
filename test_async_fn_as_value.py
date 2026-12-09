"""Regression test: a compiled async function used as a bare VALUE.

Bug (the contextlib `_exit_wrapper` captured-callback split, part 1 — a
compiled async function used as a bare value had no defined symbol): a
reference to a compiled async function's name used as a value (passed as
an argument, returned, stored) emitted

    static void * _funcptr_known_cb_9f63a2 = (void *)known_cb_9f63a2;

where `known_cb_9f63a2` has NO definition anywhere — an async function's
only emitted bodies live in the companion .cpp as `_mojoasync_*` units, so
`gcc -fgimple` died with "'known_cb_9f63a2' undeclared here (not in a
function)". The generator path already redirected such a bare csym to its
`<base>_start` entry point (`gen_module`'s `_funcptr_target`); the async
registration maps (`_async_api`, `_nested_async_api`,
`_async_closure_api`) were not scanned, and
`calls_shared._callable_value_symbol` did not recognise nested/closure
async names at all (they are not in `func_return_types`), so those fell
through to a literal `0`.

This pins `MOJO_CORO=cpp` and builds+runs (via
`test_gimple_async_runner._build_async_program`, the same harness the
async runner uses):

  * the top-level repro from the bug doc — build succeeds, exit 0, and
    the handle word is non-zero: calling the value through
    `mojo_fnptr_call_N` now invokes `_mojoasync_known_cb_start`, which
    mints a real `MojoAsync *` frame handle. The non-zero check is
    printed (`True`) rather than the raw word, because `apply`'s inferred
    return type for a param-call is a string-ish word type and `print`
    of it spills the pointer bytes — measured: the GENERATOR analogue
    (`print(apply(genfn, 3))` over a supported generator, whose value
    redirect has worked all along) prints the same raw bytes, so an
    async value behaving identically is exactly the parity this bug
    asks for. CPython prints a coroutine repr for the same source; this
    part only proves the value is a real frame, not CPython-equal output
    (awaiting the handle is parts 2/3 of the split).
  * the same shape with the async function NESTED inside an ordinary
    function (`_nested_async_api` redirect arm), also built and run.
  * a struct-method-nested async closure used as a return value
    (`_async_closure_api` redirect arm), asserted on the generated C: the
    `_funcptr_` initializer must target the unit's `_start` symbol. This
    one is compile-text only because the enclosing method's inferred
    return type for a function value is a separate, pre-existing typing
    question — the redirect itself is what this bug is about.

Run: `python3 test_async_fn_as_value.py`
"""
import os
import subprocess

# Pin the C++20-coroutine backend explicitly, before importing anything
# that compiles: since doc/COROUTINE.html §5.5's cutover the stack-switch
# (A3) backend is the default and emits no companion .cpp at all. Mirrors
# test_gimple_async_runner.py's own pin (importing it below applies the
# same setdefault; spelling it here too keeps this file correct if the
# import order ever changes).
os.environ.setdefault('MOJO_CORO', 'cpp')

from exec_budget import RUN_TIMEOUT_S
from test_gimple_async_runner import _build_async_program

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


def _run_case(name, src, want='True'):
    """Build `src` to a real executable and run it; assert exit 0 and
    stdout exactly `want` (default `True`) — the program prints
    `apply(fn, v) != 0`, i.e. the word `mojo_fnptr_call_N` handed back
    from invoking the async value is a non-zero `MojoAsync *` frame
    handle minted by its `_start` entry (see the module docstring for
    why the word itself is not printed raw)."""
    try:
        exe = _build_async_program(src)
    except Exception as e:
        check(name, False, f"build failed: {e}")
        return
    try:
        r = subprocess.run([exe], capture_output=True, text=True,
                           timeout=RUN_TIMEOUT_S)
    except Exception as e:
        check(name, False, f"run failed: {e}")
        return
    out = r.stdout.strip()
    check(name, r.returncode == 0 and out == want,
          f"rc={r.returncode} stdout={out!r} stderr={r.stderr.strip()[:300]!r}")


def run_tests():
    # The bug doc's repro, verbatim: a top-level compiled async function
    # passed as a bare value and called through a plain parameter.
    _run_case("top_level_async_fn_as_value", """\
async def known_cb(x):
    return x

def apply(fn, v):
    return fn(v)

def main():
    print(apply(known_cb, 3) != 0)
""")

    # The same shape with the async function nested inside an ordinary
    # top-level function (no captures): registered in `_nested_async_api`
    # and scoped-pushed into `_async_api` only while the enclosing body
    # compiles, so the emission-time redirect must scan `_nested_async_api`
    # itself.
    _run_case("nested_async_fn_as_value", """\
def outer():
    async def nested_cb(x):
        return x
    def apply2(fn, v):
        return fn(v)
    print(apply2(nested_cb, 4) != 0)

def main():
    outer()
""")

    # Struct-method-nested async closure (`_async_closure_api` arm):
    # used as a bare return value inside its enclosing method. Assert on
    # the generated C that the `_funcptr_` static is initialised from the
    # unit's `_start` entry point — the symbol that actually exists — and
    # not from the bare csym, which is defined nowhere.
    import gimple_codegen
    src = """\
struct CbWrap:
    def make(self):
        async def exit_wrapper(x):
            return x
        return exit_wrapper

def main():
    print(CbWrap().make())
"""
    try:
        c_code, _cpp_code = gimple_codegen.compile_to_gimple_with_cpp(src)
        ok = '(void *)_mojoasync_CbWrap_make_exit_wrapper_start;' in c_code
        detail = "" if ok else "no _funcptr_ initializer targets " \
            "_mojoasync_CbWrap_make_exit_wrapper_start in generated C"
    except Exception as e:
        ok, detail = False, f"compile failed: {e}"
    check("method_nested_async_closure_as_value_redirects_to_start",
          ok, detail)

    # Generator-signature default that IS a compiled async function (the
    # bug doc's step 1). The generator's `__attribute__((constructor))`
    # signature registration stored the bare csym of `known_cb` as the
    # default word — a symbol defined nowhere, so the link failed. Now the
    # word is the `_mojoasync_known_cb_start` entry, and calling the
    # generator VALUE by keyword (`fn(x=7)`) consumes the default `f`
    # without touching the bare csym. Build+run, output checked against
    # CPython's (`7`, one yielded value).
    _gen_default_src = """\
async def known_cb(x):
    return x

def g(x, f=known_cb):
    yield x

def run(fn):
    for v in fn(x=7):
        print(v)

def main():
    run(g)
"""
    _run_case("generator_async_fn_default_builds_and_runs",
              _gen_default_src, want='7')

    # Compile-text pin for the same shape: the signature word is the
    # `_start` entry, not the bare csym (which is what the link needed).
    import re as _re
    try:
        _c_code, _cpp_code = gimple_codegen.compile_to_gimple_with_cpp(_gen_default_src)
        _ok = bool(_re.search(
            r'_df\[1\] = \(int64_t\)\(intptr_t\)\(void \*\)_mojoasync_known_cb_start;',
            _cpp_code))
        _detail = "" if _ok else "generator sig default does not target " \
            "_mojoasync_known_cb_start in the companion .cpp"
    except Exception as e:
        _ok, _detail = False, f"compile failed: {e}"
    check("generator_async_fn_default_targets_start", _ok, _detail)

    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        raise SystemExit(1)


if __name__ == '__main__':
    run_tests()
