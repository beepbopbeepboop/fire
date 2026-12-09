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

The bug doc's step 2 (the companion-side spelling of the same value) is
pinned at the bottom: an async function read as a value INSIDE another
compiled async body used to emit `f = _root_globals.known_cb;` (a field
the module-globals mirror does not even emit for a function), so the
companion `.cpp` did not compile at all.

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

    # The bug doc's step 2: a compiled async function read as a VALUE
    # inside another compiled async body (`f = known_cb`). The body used
    # to emit `f = _root_globals.known_cb;` — a module-globals field the
    # mirror does not carry, and the bare csym is defined nowhere — so the
    # companion `.cpp` failed to compile. It now answers the
    # `<base>_start` word, deferred through `@@FNVALUE` and resolved at
    # assembly, so the source order of the two async functions does not
    # matter. Build+run: the value is returned out of the async body and
    # checked non-zero, i.e. it really is the frame-constructing entry
    # point (the same non-zero check part 1 applies to the value on the C
    # side), not a globals slot or a dangling symbol.
    _run_case("coroutine_body_async_fn_value_builds_and_runs", """\
import asyncio

async def known_cb():
    return 7

async def caller():
    f = known_cb
    return f

def main():
    x = asyncio.run(caller())
    print(x != 0)
""")

    # Compile-text pins for the same shape. Check BOTH source orders: with
    # `known_cb` first the async registration already exists when
    # `caller`'s unit is emitted, and with it last it does not — the
    # placeholder must be resolved from the FINAL registrations at
    # assembly either way. No `_root_globals.<asyncfn>` read, and the
    # stored word is the `<base>_start` entry.
    def _coroutine_body_value_reads_start(src):
        import gimple_codegen
        _c, _cpp = gimple_codegen.compile_to_gimple_with_cpp(src)
        ok_word = 'f = (int64_t)(intptr_t)(void *)_mojoasync_known_cb_start;' in _cpp
        ok_no_global = '_root_globals.known_cb' not in _cpp
        return ok_word and ok_no_global, _cpp

    _fwd_src = """\
async def known_cb(x):
    return x

async def caller(x):
    f = known_cb
    return x
"""
    _rev_src = """\
async def caller(x):
    f = known_cb
    return x

async def known_cb(x):
    return x
"""
    for _name, _src in (("coroutine_body_async_fn_value_targets_start",
                         _fwd_src),
                        ("coroutine_body_async_fn_value_forward_reference",
                         _rev_src)):
        try:
            _ok, _cpp = _coroutine_body_value_reads_start(_src)
            _detail = "" if _ok else (
                "companion .cpp does not store the _start word (or still "
                "reads _root_globals.known_cb)")
        except Exception as e:
            _ok, _detail = False, f"compile failed: {e}"
        check(_name, _ok, _detail)

    # The same read for an async function NESTED in an ordinary function
    # (`_nested_async_api`): the bare name is neither a module global nor
    # a registered top-level async function, and used to lower to a
    # literal `(int64_t)0`. Compile-text only: driving a nested async
    # function through `asyncio.run(...)` is a separate, pre-existing
    # limitation (`asyncio.run` takes a parameter-less compiled async
    # function), so the redirect itself is what is checked.
    _nested_src = """\
def outer():
    async def nested_cb(x):
        return x

    async def caller(x):
        f = nested_cb
        return x
"""
    try:
        _not_c, _not_cpp = gimple_codegen.compile_to_gimple_with_cpp(_nested_src)
        _nok = ('f = (int64_t)(intptr_t)(void *)'
                '_mojoasync_outer_nested_cb_start;' in _not_cpp
                and '_root_globals.nested_cb' not in _not_cpp)
        _ndetail = "" if _nok else "nested async value in a coroutine body " \
            "does not target _mojoasync_outer_nested_cb_start"
    except Exception as e:
        _nok, _ndetail = False, f"compile failed: {e}"
    check("nested_async_fn_value_in_coroutine_body_targets_start",
          _nok, _ndetail)

    # An async GENERATOR read as a value inside a compiled async body
    # (`a = agen`): the same `_root_globals.agen` misspelling the plain
    # async arm above fixed, because agen registrations live in
    # `_async_gen_api` (not `_async_api`) and their value word is the
    # `int64_t <base>_start(...)` constructor, not the plain-async
    # `MojoAsync *` one. Build+run: the word is returned out of the
    # async body and checked non-zero, i.e. it really is the
    # frame-constructing entry point.
    _run_case("coroutine_body_async_gen_value_builds_and_runs", """\
import asyncio

async def agen(x):
    yield x

async def caller():
    a = agen
    return a

def main():
    x = asyncio.run(caller())
    print(x != 0)
""")

    # Compile-text pins for the same shape, BOTH source orders (the
    # placeholder is resolved from the FINAL registrations, and the
    # extern must come from the async-generator refs block, which
    # spells `int64_t <base>_start (<name> <ctype>, ...)`).
    def _coroutine_body_agen_value_reads_start(src):
        import gimple_codegen
        _c, _cpp = gimple_codegen.compile_to_gimple_with_cpp(src)
        ok_word = 'a = (int64_t)(intptr_t)(void *)_mojoasyncgen_agen_start;' in _cpp
        ok_no_global = '_root_globals.agen' not in _cpp
        ok_extern = 'extern "C" int64_t _mojoasyncgen_agen_start (int64_t x);' in _cpp
        return ok_word and ok_no_global and ok_extern, _cpp

    _agen_fwd_src = """\
async def agen(x):
    yield x

async def caller():
    a = agen
    return 1
"""
    _agen_rev_src = """\
async def caller():
    a = agen
    return 1

async def agen(x):
    yield x
"""
    for _name, _src in (("coroutine_body_async_gen_value_targets_start",
                         _agen_fwd_src),
                        ("coroutine_body_async_gen_value_forward_reference",
                         _agen_rev_src)):
        try:
            _ok, _cpp = _coroutine_body_agen_value_reads_start(_src)
            _detail = "" if _ok else (
                "companion .cpp does not store the agen _start word "
                "(or still reads _root_globals.agen, or lacks the "
                "int64_t agen extern)")
        except Exception as e:
            _ok, _detail = False, f"compile failed: {e}"
        check(_name, _ok, _detail)

    # The same read for an async generator NESTED in an ordinary
    # function: registered under its bare name in `_async_gen_api`, so
    # the same redirect answers. Compile-text only, for the same
    # `asyncio.run` limitation as the nested plain-async case above.
    _nested_agen_src = """\
def outer():
    async def agen(x):
        yield x

    async def caller(x):
        f = agen
        return x
"""
    try:
        _not_c, _not_cpp = gimple_codegen.compile_to_gimple_with_cpp(_nested_agen_src)
        _nok = ('f = (int64_t)(intptr_t)(void *)'
                '_mojoasyncgen_agen_start;' in _not_cpp
                and '_root_globals.agen' not in _not_cpp)
        _ndetail = "" if _nok else "nested async generator value in a " \
            "coroutine body does not target _mojoasyncgen_agen_start"
    except Exception as e:
        _nok, _ndetail = False, f"compile failed: {e}"
    check("nested_async_gen_value_in_coroutine_body_targets_start",
          _nok, _ndetail)

    # The same value on the C side: an async generator used as an
    # ordinary function value in an ordinary function. It used to fall
    # through `_callable_value_symbol` (agen is in neither `_async_api`
    # nor `func_return_types` under its own name) to a literal 0, and
    # where a `_funcptr_` static WAS emitted it initialised from the
    # bare csym, defined nowhere. Build+run through `apply`: calling
    # the value constructs the async generator frame via
    # `_mojoasyncgen_agen_start`, whose handle word is non-zero. This
    # module has NO plain async function, so it also pins the C-side
    # `extern int64_t <base>_start(...)` declaration being emitted for
    # an agen-only module (the `_funcptr_` initializer needs it).
    _run_case("ordinary_async_gen_as_value_builds_and_runs", """\
async def agen(x):
    yield x

def apply(fn, v):
    return fn(v)

def main():
    print(apply(agen, 3) != 0)
""")

    # The same value read inside an async GENERATOR body (`f = agen`
    # in `agen2`): an agen body is a compiled coroutine body too, but
    # `_gen_cpp_async_generator_unit` never established the per-unit
    # `_cpp_declared`/`_cpp_func_scope_decls` context the plain-async
    # and generator emitters both set, so the `@@FNVALUE` arm (gated
    # on `_cpp_declared is not None`) never fired and the body emitted
    # a bare `f = agen;` for a never-declared `f`. Build+run: the
    # value is read in the agen body, the yielded word is driven out
    # through `async for`, and prints 1.
    _run_case("async_gen_value_in_async_gen_body_builds_and_runs", """\
import asyncio

async def agen(x):
    yield x

async def agen2(y):
    f = agen
    yield 1 if f != 0 else 0

async def consume():
    total = 0
    async for v in agen2(3):
        total = v
    return total

def main():
    print(asyncio.run(consume()))
""", want='1')

    # The same missing per-unit context dropped EVERY local
    # declaration and module-global read in an agen body (`x = G + y`
    # emitted `x = ...` with no `int64_t x;` and a bare `G`). Pin the
    # general plumbing, not just the function-value arm: build+run
    # prints 42.
    _run_case("async_gen_body_local_and_global_builds_and_runs", """\
import asyncio

G = 41

async def agen(y):
    x = G + y
    yield x

async def consume():
    total = 0
    async for v in agen(1):
        total = v
    return total

def main():
    print(asyncio.run(consume()))
""", want='42')

    # A plain async function read as a value inside an agen body hits
    # the same missing context (the plain-async value arm is gated on
    # `_cpp_declared` too). Compile-text pin.
    _agen_body_plain_src = """\
async def known_cb(x):
    return x

async def agen(y):
    f = known_cb
    yield y
"""
    try:
        _pb_c, _pb_cpp = gimple_codegen.compile_to_gimple_with_cpp(
            _agen_body_plain_src)
        _pb_ok = ('f = (int64_t)(intptr_t)(void *)'
                  '_mojoasync_known_cb_start;' in _pb_cpp
                  and 'f = known_cb;' not in _pb_cpp)
        _pb_detail = "" if _pb_ok else "plain async value in an async " \
            "generator body does not target _mojoasync_known_cb_start"
    except Exception as e:
        _pb_ok, _pb_detail = False, f"compile failed: {e}"
    check("plain_async_value_in_async_gen_body_targets_start",
          _pb_ok, _pb_detail)

    # A NON-word async generator (yields a `char *`, so no
    # `<base>_start` value constructor exists — see `_async_value_api`)
    # read as a value in a coroutine body used to resolve through the
    # ordinary-function fallthrough to its bare csym, defined nowhere:
    # the companion .cpp LINKED-failed with undefined `_agen_...`.
    # It must refuse the whole module honestly instead (the same
    # cannot-compile shape a direct non-word agen call gets), so the
    # importer falls back to interpreting from source.
    try:
        gimple_codegen.compile_to_gimple_with_cpp("""\
async def agen(x):
    yield "hi"

async def caller():
    a = agen
    return 1
""")
        _nw_ok, _nw_detail = False, "compiled without refusing a " \
            "non-word async generator read as a value"
    except RuntimeError as e:
        _nw_ok = 'cannot compile module' in str(e) and 'agen' in str(e)
        _nw_detail = "" if _nw_ok else f"refusal does not name the " \
            f"cannot-compile shape: {e}"
    except Exception as e:
        _nw_ok, _nw_detail = False, f"wrong exception type: {e!r}"
    check("nonword_async_gen_value_in_coroutine_body_refused",
          _nw_ok, _nw_detail)

    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        raise SystemExit(1)


if __name__ == '__main__':
    run_tests()
