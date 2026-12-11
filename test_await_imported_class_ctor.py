"""Constructing an IMPORTED stdlib class inside a compiled coroutine body
(MOJO_CORO=cpp), and awaiting its async methods across the module boundary.

The residual of the contextlib exit-wrapper bug (a coroutine awaiting a
CAPTURED callable, resolved by the contextlib host shim in
runtime/host_shims/contextlib.mojo, registered in module_loader.py's
`_HOST_SHIM_SOURCES`): a coroutine that does
`AsyncExitStack()` with `AsyncExitStack` imported from `contextlib` used to be
refused with

    call to unresolved callee 'AsyncExitStack(...)' is not supported in a
    compiled generator/coroutine body

because the call resolved to neither a builtin, a same-module function, a
same-module struct constructor, nor a declared callable-value local. The
same-module constructor case is already supported; this test covers the
cross-module one, end to end through the production pipeline shape:

* `do_imports=True` compilation, so the shim module is inlined as its own
  linked object (handed back through `link_objects_out`, the way fire.py's
  build does it) instead of being stubbed opaquely;
* `async with AsyncExitStack()` in the root coroutine, whose `__aexit__` is
  DEFINED in the shim module and awaited from the root's own TU — composed
  through the shim's extern "C" `_start` + DynAwaiter, since the typed
  `{base}_Awaiter{{base}_impl(...).h}` spelling names a `static` unit that
  only exists in the defining TU;
* `push_async_callback(on_exit, "x", 7)`: the callback/argument evidence
  crosses shim -> nested `_run` -> root-defined `on_exit`, whose parameters
  must come out `(char * tag, int64_t code)`, not `(int64_t, int64_t)` —
  measured as `exited 4303105520 7` before the callsite-kind scan learned
  to attribute instance-method calls in a closure module.

The shared harness in test_gimple_async_runner.py compiles with
`do_imports=False` and never links sibling objects, so it structurally
cannot express this program; hence the local builder below, mirroring
fire.py's link-mode shape. Each expected output is what CPython prints for
the same program.

Run:  python3 test_await_imported_class_ctor.py
"""

import os
import subprocess
import tempfile

os.environ['MOJO_CORO'] = 'cpp'

import test_gimple_async_runner as R
from exec_budget import run_captured

_PASS = 0
_FAIL = 0


def _build_and_run_imported(mojo_src: str) -> str:
    """Compile `mojo_src` with imports inlined as linked sibling objects the
    way `fire.py build` does (`do_imports=True` + `link_objects_out`), build
    the .c/.cpp pair, link the sibling objects with the runtimes, run, and
    return stdout."""
    sibling_objs: list = []
    c_code, cpp_code = R.gimple_codegen.compile_to_gimple_with_cpp(
        mojo_src, do_imports=True, filename='prog.mojo',
        link_objects_out=sibling_objs)
    if not cpp_code:
        raise RuntimeError(
            "expected a non-empty generated .cpp — this source doesn't "
            "actually contain a Step-B-supported async function")

    wd = tempfile.mkdtemp(prefix='mojo_async_imported_')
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

    gcc = R.find_gcc()
    gxx = R.find_gxx()

    r = subprocess.run([gcc, '-fgimple', f'-I{R.RUNTIME_DIR}', '-c', '-o', c_o, c_path],
                       capture_output=True, text=True, timeout=R.COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"gcc -fgimple compile of .c failed: {r.stderr}")

    r = subprocess.run([gxx, '-std=c++20', f'-I{R.RUNTIME_DIR}', '-c', '-o', async_o, cpp_path],
                       capture_output=True, text=True, timeout=R.COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"g++ compile of .cpp failed: {r.stderr}")

    r = subprocess.run([gcc, f'-I{R.RUNTIME_DIR}', '-c', '-o', runtime_o, R.RUNTIME_C],
                       capture_output=True, text=True, timeout=R.COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"gcc compile of fire_runtime.c failed: {r.stderr}")

    r = subprocess.run([gxx, '-std=c++20', f'-I{R.RUNTIME_DIR}', '-c', '-o', async_runtime_o, R.ASYNC_RUNTIME_CPP],
                       capture_output=True, text=True, timeout=R.COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"g++ compile of fire_async_runtime.cpp failed: {r.stderr}")

    r = R.fire.link_executable(
        [c_o, async_o, runtime_o, async_runtime_o] + sibling_objs, exe, cxx=True)
    if r.returncode != 0:
        raise RuntimeError(f"link_executable(cxx=True) failed: {r.stderr}")

    os.chmod(exe, 0o755)
    # A run is CPU-bounded (exec_budget.run_captured), not wall-clocked: a
    # wall `timeout=` on the run is the pattern test_gimple_async_runner's
    # `_run_children_are_cpu_bounded` pin forbids.
    return run_captured([exe]).stdout


def run_tests():
    global _PASS, _FAIL
    name = "imported AsyncExitStack constructed in coroutine body"
    try:
        out = _build_and_run_imported("""
import asyncio
from contextlib import AsyncExitStack

async def on_exit(tag, code):
    print("exited", tag, code)

async def run_one():
    async with AsyncExitStack() as stack:
        stack.push_async_callback(on_exit, "x", 7)
        print("body")

def main():
    asyncio.run(run_one())
""")
        if out == "body\nexited x 7\n":
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected {'body\\nexited x 7\\n'!r}, got {out!r}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1

    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        raise SystemExit(1)


if __name__ == '__main__':
    run_tests()
