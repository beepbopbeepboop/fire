"""Regression: a stack-switch-lowered module-level `async def` awaited from a
C++-bridged protocol unit links (the contextlib host shim, link-inline mode).

`runtime/host_shims/contextlib.mojo`'s `AsyncExitStack.__aexit__` awaits the
module-level `async def _run_word(w)`.  Under the default MIXED backend
`__aexit__` is stack-switch-lowered, and the protocol bridge ALSO generates
its C++20 coroutine unit (for `async with` tag dispatch).  That unit spelled
`await _run_word(w)` as the typed `__mgco_<mod>__run_word_Awaiter{...}`, but a
stack-switch unit has no C++ Awaiter/impl -- only the extern "C" `_start`.
g++ refused the whole companion unit ("'__mgco_..._Awaiter' was not declared
in this scope"), which dropped every nested closure's `_make_closure` with it
and the program died at link with undefined
`__mojoasync_AsyncExitStack_push_async_callback__run_make_closure` (this broke
`python3 fire.py build fire.py` on host python 3.15, which imports contextlib).

Fix: cpp_core._cpp_async_api_is_foreign treats an `__mgco_` base as foreign,
so the await composes through `{base}_start` + DynAwaiter.

Run:  python3 test_regress_codegen_ss_callee_awaited_from_cpp_bridge.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SHIM = os.path.join(HERE, 'runtime', 'host_shims', 'contextlib.mojo')

MAIN = '''import shimcl
s = shimcl.AsyncExitStack()
d = shimcl.AsyncContextDecorator()
print("ok")
'''


def main() -> int:
    wd = tempfile.mkdtemp(prefix='mojo_ss_callee_bridge_')
    with open(SHIM) as f:
        shim = f.read()
    with open(os.path.join(wd, 'shimcl.mojo'), 'w') as f:
        f.write(shim)
    mp = os.path.join(wd, 'prog.py')
    with open(mp, 'w') as f:
        f.write(MAIN)
    out = os.path.join(wd, 'prog.out')
    r = subprocess.run([sys.executable, os.path.join(HERE, 'fire.py'), 'build',
                        mp, '-o', out], capture_output=True, text=True,
                       timeout=900)
    log = (r.stdout or '') + (r.stderr or '')
    bad = ('was not declared in this scope' in log
           or 'failed to compile link-mode inline-module' in log
           or 'Undefined symbols' in log)
    if r.returncode != 0 or bad:
        print(f'FAIL  shim builds+links (rc={r.returncode})\n{log[-1500:]}')
        return 1
    run = subprocess.run([out], capture_output=True, text=True, timeout=60)
    if run.returncode != 0 or run.stdout.strip() != 'ok':
        print(f'FAIL  shim program runs rc={run.returncode} out={run.stdout!r}')
        return 1
    print('PASS  SS-lowered async callee awaited from the cpp bridge links and runs')
    return 0


if __name__ == '__main__':
    sys.exit(main())
