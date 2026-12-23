#!/usr/bin/env python3
"""Regression: `asyncio.run(main())` at module scope drove an uninitialised
pointer and failed with "a coroutine was expected".

The bridge's temp was a module-level VarDecl. The module-global pre-scan
recorded its store as a `_root_globals` field while `_toplevel` declared a
separate local and read that, so the driver received garbage. Each case is a
whole program; the compiled binary's stdout must equal what CPython prints for
the same source, and the expectation comes from running CPython on that source.

A second defect lives in the same shape and is why this file is registered:
the module-scope temp is a `_<mod>_toplevel` GLOBAL of type `MojoGenerator *`,
and the globals struct was emitted before the section that introduced that
typedef, so the unit was rejected with `unknown type name 'MojoGenerator'`.
`plain_main` alone did not reproduce it (a bare `print` needs no `_<h>` temp);
a case with an `await` in `main` does. Both cases below fail to BUILD before
the typedef is hoisted into the root preamble, and both print CPython's answer
after.

A third defect is why every case is built TWICE, once per pipeline. `fire.py
build` prefers the linked pipeline (driver.compile_program) and falls back to
the INLINE pipeline (fire.build_executable) when the driver raises an internal
error — the shape gate 288caa85c6's red rode, because the link-mode build was
broken at that commit and every build fell back. The inline pipeline's
mixed-backend `asyncio.run` rewrite calls `__mojo_async_run_gen` /
`__mojo_gen_retval`, whose only real implementations live in
runtime/fire_coro_gen.c — linked by build_executable's A3 stack-switch gate,
which keyed on `__mgco_` / `__mojo_coro_yield_i` / `__mojo_gen_throw` alone.
The variadic case's .ci carries NONE of those three (measured), so the
runtime was never linked, the unknown-name path's weak "unavailable in
compiled mode" stub for the same calls was the only definition in the link,
and a weak definition satisfies the executable's own references at static
link: the program printed
`__mojo_async_run_gen: unavailable in compiled mode__mojo_gen_retval:
unavailable in compiled mode` and exited 0 — a silent wrong answer. The gate
now also fires on the two bridge names, the strong definitions win over the
weak stubs, and both pipelines print CPython's answer. The inline pass below
is the regression pin for that: it fails before the gate widening and passes
after.
"""
import contextlib
import io
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

CASES = {
    "plain_main": '''\
import asyncio

async def main():
    print(7)

asyncio.run(main())
''',
    "variadic_aexit_awaited_in_main": '''\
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
''',
    # The minimal repro for the declaration-order defect: `main` awaits
    # another coroutine, so the rewrite materialises a handle temp that the
    # module-global pre-scan promotes to a `MojoGenerator *` field.
    "awaited_coroutine_in_main": '''\
import asyncio

async def doubled(n):
    return n * 2

async def main():
    v = await doubled(21)
    print("v", v)

asyncio.run(main())
''',
}


def cpython_stdout(src):
    r = subprocess.run([sys.executable, '-c', src], capture_output=True, text=True)
    return r.stdout


def build_link(drv, exe):
    """The DEFAULT pipeline: `fire.py build` (link mode, inline fallback)."""
    b = subprocess.run([sys.executable, os.path.join(HERE, 'fire.py'), 'build', drv, '-o', exe],
                       capture_output=True, text=True)
    return b.returncode == 0 and os.path.exists(exe), (b.stdout + b.stderr)[-1500:]


def build_inline(drv, exe):
    """The INLINE pipeline itself (fire.build_executable), not via the CLI:
    the fallback shape the linked pipeline's internal-error path takes. The
    A3 stack-switch runtime gate inside it is what the bridge names had to
    be added to."""
    import fire
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        ok = fire.build_executable(drv, open(drv).read(), output=exe,
                                   opt_flag='-O2', debug_flag='', quiet=True,
                                   auto_gpu=False, gpu_target=None)
    return bool(ok) and os.path.exists(exe), (out.getvalue() + err.getvalue())[-1500:]


PIPELINES = (('linked', build_link), ('inline', build_inline))


def main():
    tmp = os.path.join(HERE, '.tmp')
    os.makedirs(tmp, exist_ok=True)
    failures = 0
    for name, src in CASES.items():
        drv = os.path.join(tmp, f'asyncio_run_{name}.py')
        with open(drv, 'w') as f:
            f.write(src)
        for pipe, build in PIPELINES:
            exe = os.path.join(tmp, f'asyncio_run_{pipe}_{name}')
            # A binary left by an earlier run must not stand in for this build.
            if os.path.exists(exe):
                os.remove(exe)
            ok, detail = build(drv, exe)
            if not ok:
                print(f'FAIL {name} [{pipe}]: build\n', detail)
                failures += 1
                continue
            run = subprocess.run([exe], capture_output=True, text=True)
            want = cpython_stdout(src)
            if run.returncode != 0 or run.stdout != want:
                print(f'FAIL {name} [{pipe}]: stdout {run.stdout!r} (exit {run.returncode}), '
                      f'CPython {want!r}')
                if run.stderr:
                    print(run.stderr[-500:])
                failures += 1
                continue
            print(f'PASS {name} [{pipe}]')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())