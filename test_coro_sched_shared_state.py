"""test_coro_sched_shared_state.py -- Option B step 1 (shared scheduler
state, bugs/focus/COMPILE_FAIL_Lib_contextlib... round 6 plan): the
executable and libmojostdlib.dylib each link a copy of
runtime/fire_async_sched.c, and every copy's tables (ready queue,
futwaits, taskwaits, timers, reactor regs) must be ONE MojoSchedState
published via dlsym -- otherwise a wakeup landed by one copy is
invisible to the copy driving the other scheduler (the measured
cross-scheduler parking wall).

Two-image harness at the C level (no gimple): this test compiles
fire_async_sched.c TWICE -- once into the exe, once into a .dylib --
parks a coroutine on a Future in the EXE copy's drive, then calls the
DYLIB copy's __mojo_async_notify_future through dlopen/dlsym. Only a
shared futwait+ready state lets the exe copy's run loop resume the
parked coro afterwards (value 42). Pre-hoist this prints FAIL (the
dylib copy's futwait table is empty and its ready queue is its own).
Second check: __mojo_async_forget_coro (the destroy/close-path drop)
removes a park so a later notify cannot resume the forgotten coro.

Run:  python3 test_coro_sched_shared_state.py
"""
import os
import platform
import subprocess
import sys
import tempfile

from build_config import find_gcc
from exec_budget import COMPILE_TIMEOUT_S, LINK_TIMEOUT_S, run_captured

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(HERE, 'runtime')
GCC = find_gcc()

_CTX = (os.path.join(RUNTIME_DIR, 'fire_coro_ctx_aarch64.S')
        if platform.machine() in ('arm64', 'aarch64')
        else os.path.join(RUNTIME_DIR, 'fire_coro_ctx_generic.c'))
_SCHED = os.path.join(RUNTIME_DIR, 'fire_async_sched.c')
_CORO = os.path.join(RUNTIME_DIR, 'fire_coro.c')
_GEN = os.path.join(RUNTIME_DIR, 'fire_coro_gen.c')
_RUNTIME = os.path.join(RUNTIME_DIR, 'fire_runtime.c')
# fire_runtime.c owns __mojo_exc_stack/__mojo_exc_top (fire_coro.c's
# trampoline references them); fire_coro_gen.c is the sched.c consumers'
# usual companion. Both copies carry the same set, as exe and
# libmojostdlib.dylib do in a real program.
_COPY_SRCS = [_SCHED, _CORO, _GEN, _RUNTIME, _CTX]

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


_MAIN_C = r"""
#include <stdio.h>
#include <stdint.h>
#include <dlfcn.h>
#include "fire_coro.h"
#include "fire_wd.h"

extern void __mojo_async_run(MojoCoro *c);
extern void __mojo_async_run_until_complete(void);
extern void __mojo_async_notify_future(int64_t fut);
extern void __mojo_async_forget_coro(MojoCoro *c);

static int g_resumed;
static void body_wait(MojoCoro *c, void *env)
{
    (void)env;
    __mojo_coro_yield(c, mojo_wd_make(MOJO_WD_FUTURE, 777));
    g_resumed = 1;
    __mojo_coro_set_return(c, 42);
}

static int g_forgot_resumed;
static void body_forgot(MojoCoro *c, void *env)
{
    (void)env;
    __mojo_coro_yield(c, mojo_wd_make(MOJO_WD_FUTURE, 888));
    g_forgot_resumed = 1;
    __mojo_coro_set_return(c, 9);
}

int main(int argc, char **argv)
{
    if (argc < 2) return 2;
    void *h = dlopen(argv[1], RTLD_NOW | RTLD_GLOBAL);
    if (!h) { printf("FAIL dlopen: %s\n", dlerror()); return 1; }
    void (*other_notify)(int64_t) =
        (void (*)(int64_t))dlsym(h, "__mojo_async_notify_future");
    if (!other_notify) { printf("FAIL dlsym notify\n"); return 1; }

    /* 1: park in THIS copy, notify from the OTHER copy's TU. */
    MojoCoro *c = __mojo_coro_new(body_wait, NULL, 0);
    __mojo_async_run(c);
    if (g_resumed) { printf("FAIL resumed during park\n"); return 1; }
    other_notify(777);
    __mojo_async_run_until_complete();
    if (!g_resumed || __mojo_coro_return_value(c) != 42) {
        printf("FAIL cross-copy notify did not wake "
               "(resumed=%d)\n", g_resumed);
        return 1;
    }
    printf("PASS cross-copy notify wakes parked coro (value=42)\n");
    __mojo_coro_destroy(c);

    /* 2: forget drops the park; a later notify must not resume it. */
    MojoCoro *c2 = __mojo_coro_new(body_forgot, NULL, 0);
    __mojo_async_run(c2);
    __mojo_async_forget_coro(c2);
    __mojo_async_notify_future(888);
    __mojo_async_run_until_complete();
    if (g_forgot_resumed) { printf("FAIL forgotten coro resumed\n"); return 1; }
    printf("PASS forget_coro blocks wakeup\n");
    __mojo_coro_destroy(c2);

    printf("ALLPASS\n");
    return 0;
}
"""


def _compile(cmd, what):
    r = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"{what} failed: {r.stderr}")


def test_shared_state_two_copies():
    wd = tempfile.mkdtemp(prefix='mojo_sched_shared_')
    # Copy B: the "other image" (stands in for libmojostdlib.dylib).
    lib = os.path.join(wd, 'libcopy.dylib')
    # dynamic_lookup on Darwin: the dylib copy's own weak/undefined
    # references (e.g. __mojo_gen_finalize when the gen layer is absent)
    # bind at load time from the global scope, as they would in the
    # real exe/dylib pair.
    dl = ['-undefined', 'dynamic_lookup'] if sys.platform == 'darwin' else []
    _compile([GCC, '-shared', '-fPIC', '-w', *dl,
              f'-I{RUNTIME_DIR}', '-o', lib, *_COPY_SRCS],
             'dylib copy build')
    # Copy A + main: the "exe copy".
    main_c = os.path.join(wd, 'main.c')
    with open(main_c, 'w') as f:
        f.write(_MAIN_C)
    exe = os.path.join(wd, 'prog.exe')
    link = [GCC, f'-I{RUNTIME_DIR}', '-w', '-o', exe, main_c, *_COPY_SRCS]
    if sys.platform != 'darwin':
        link.append('-ldl')
    _compile(link, 'exe copy build')
    os.chmod(exe, 0o755)
    r = run_captured([exe, lib])
    check('cross-copy futwait wakeup (Option B shared state)',
          r.returncode == 0 and 'ALLPASS' in r.stdout
          and 'PASS cross-copy notify' in r.stdout,
          f'rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr!r}')
    check('forget_coro drops a park across the shared tables',
          'PASS forget_coro blocks wakeup' in r.stdout,
          f'stdout={r.stdout!r}')


def run_all():
    try:
        test_shared_state_two_copies()
    except Exception as e:
        check('two-copy shared-state harness builds and runs', False, str(e)[:500])
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
