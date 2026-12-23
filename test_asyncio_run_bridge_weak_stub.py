#!/usr/bin/env python3
"""CODEGEN_async_bridge_weak_stub_coverage: no weak "unavailable" stub may
be emitted for the asyncio.run bridge names when a module's coro meta is
EMPTY (a C++20-only lowering).

The bridge rewrite (coro.py `_rewrite_asyncio_run_stmts`) emits calls to
`__mojo_async_run_gen` / `__mojo_gen_retval` at module scope for EVERY
`asyncio.run(...)` shape, whether or not the module's own async defs were
lowered by the A3 stack-switch path. When none were (the variadic
`__aexit__` case below is C++20-only), `_coro_meta` is empty, so the
`if _coro_meta or _NATIVE_FUTURE_CLASSES:` gate used to skip
`register()` entirely -- the bridge names never entered
`gen.func_return_types`, the unknown-name path (emit_stmts.py's
`_is_unknown_stmt`) stubbed them with weak
`__attribute__((weak)) int64_t __mojo_async_run_gen (...)` "unavailable
in compiled mode" definitions, and the extern preamble section never
declared them. A weak definition satisfies the executable's own
references at static link, so the program silently printed the stub's
message and exited 0 instead of running the coroutine.

Root fix (this test's subject): `register_async_shims` registers the
await/asyncio.run bridge names unconditionally, so the unknown-name path
never stubs them and the extern preamble always declares them.

Quick check on the generated C for the variadic shape:
  * no `__attribute__((weak))` stub for `__mojo_async_run_gen` /
    `__mojo_gen_retval` (the bug's signature)
  * the extern declarations ARE present (the extern preamble section)

Run: python3 test_asyncio_run_bridge_weak_stub.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple

# The doc's own measured no-trigger shape: `await b.__aexit__(1, 2, 3)`
# over a VARIADIC async def. The variadic `*exc_details` parameter makes
# the async def ineligible for A3 stack-switch lowering (it falls through
# to the gimple_cpp_* C++20 path), so `_coro_meta` is EMPTY while the
# module-scope `asyncio.run(main())` rewrite still emits the two bridge
# calls.
SRC = '''\
import asyncio

class Box:
    async def __aexit__(self, *exc_details):
        n = 0
        for x in exc_details:
            n = n + 1
        return n

async def main():
    b = Box()
    r = await b.__aexit__(1, 2, 3)
    print(r)

asyncio.run(main())
'''

BRIDGE_NAMES = ('__mojo_async_run_gen', '__mojo_gen_retval')


def _weak_stub_for(c_src, name):
    """True when `c_src` contains a weak "unavailable" STUB DEFINITION for
    `name` (the bug's signature), i.e. `__attribute__((weak))` on the same
    logical line as the name's stub body."""
    pat = re.compile(
        r'__attribute__\(\(weak\)\)[^;{]*\b' + re.escape(name) + r'\b[^{]*\{')
    return bool(pat.search(c_src))


def main():
    problems = []
    c_src = compile_to_gimple(SRC, do_imports=False, filename='bridge_variadic.py')

    for name in BRIDGE_NAMES:
        if _weak_stub_for(c_src, name):
            problems.append(
                f'{name}: weak "unavailable in compiled mode" stub emitted '
                f'for a runtime-implemented name (the unknown-name path '
                f'stubbed it because it was never registered)')
        if 'extern' not in c_src or name not in c_src:
            problems.append(
                f'{name}: no extern declaration in the generated C (the '
                f'extern preamble section was not emitted for this module)')
        else:
            # The extern declaration line spelling, for a precise check.
            if not re.search(r'extern\s+\S+\s*' + re.escape(name) + r'\s*\(',
                             c_src):
                problems.append(
                    f'{name}: present in C but not as an extern declaration')

    if problems:
        for p in problems:
            print(f'FAIL  {p}')
        return 1
    print('PASS  asyncio_run_bridge_weak_stub: no weak stub for the two '
          'bridge names on a C++20-only (empty coro meta) module; the extern '
          'preamble declares them')
    return 0


if __name__ == '__main__':
    sys.exit(main())
