#!/usr/bin/env python3
"""The boxed-string predicate's contract for literals in loaded images, and a
speed guard on the classification path.

History: BUG-2026-036 (game tree) made the predicate's image test a memoized
table of each image's non-executable `__TEXT` ranges, so an unregistered
literal in any loaded image counted as a string. That fallback was the root
cause of the `acc + n` TypeError (a bare integer inside an image's address span
was classified as text), and 46ba37587 removed it together with the table. The
contract is now:

  * a string literal is a string once REGISTERED (`mojo_str_register`; the
    codegen literal pool registers from a startup constructor);
  * an UNREGISTERED address is a bare integer, wherever it lies, including
    inside the harness's own image or a dylib loaded later.

A small C harness is linked against the real runtime/fire_runtime.c and
asserts, one line each:

  1. an unregistered literal in the HARNESS's image is NOT a string;
  2. the same literal IS a string once registered;
  3. a function's address (image __text) is NOT a string;
  4. a strdup'd heap string is a string (the live-allocation arm);
  5. a bare integer in the [2GiB, 2^47) pointer window is NOT a string;
  6. a registered list is NOT a string;
  7. a literal inside a dylib dlopen'd after the runtime is in use is NOT a
     string until it is registered, and IS one right after — registration is
     visible immediately, with no cached table to go stale;
  8. the dylib's literal is the expected one (sanity for step 7).

Then a SPEED GUARD: 4M classifications of a pointer-window integer. The
per-call dyld walk this replaced cost ~2.5-5 us each (10-20 s total); the
current path is a few registry lookups. The budget catches any reintroduced
per-call image walk.

Every assertion prints one line; the Python side compares the whole output.
Skipped (not failed) when no C compiler is available.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

HARNESS = r'''
#include <stdio.h>
#include <string.h>
#include <dlfcn.h>
#include <time.h>
#include "fire_runtime.h"

/* The helper dylib's exported probe: the address of a literal in ITS OWN
 * __TEXT (hand-written C, never registered by the harness). */
const char *helper_lit(void) { static const char s[] = "helper-dylib-literal"; return s; }

int main(int argc, char **argv)
{
    /* 1. an unregistered literal in the harness image: an integer */
    static const char unreg[] = "harness-unregistered-literal";
    printf("harness_unreg %d\n", mojo_boxed_is_str((int64_t)(intptr_t)unreg));
    /* 2. the same literal, once registered (the codegen pool's path) */
    mojo_str_register((char *)unreg);
    printf("harness_reg %d\n", mojo_boxed_is_str((int64_t)(intptr_t)unreg));
    /* 3. a function address: __text, never a string */
    printf("func_ptr %d\n",
           mojo_boxed_is_str((int64_t)(intptr_t)(void *)&printf));
    /* 4. heap string */
    char *h = strdup("heap-string");
    printf("heap_str %d\n", mojo_boxed_is_str((int64_t)(intptr_t)h));
    /* 5. bare integer in the pointer window: not a string */
    printf("big_int %d\n", mojo_boxed_is_str((int64_t)3000000000LL));
    /* 6. registered list: not a string */
    MojoList *l = mojo_list_new();
    mojo_list_append_int(l, 1);
    printf("list %d\n", mojo_boxed_is_str((int64_t)(intptr_t)l));
    /* 7./8. a dylib loaded after the runtime is in use */
    const char *dylib = argv[1];
    void *handle = dlopen(dylib, RTLD_NOW);
    if (!handle) { printf("dlopen FAIL %s\n", dlerror()); return 1; }
    const char *(*probe)(void) = (const char *(*)(void))dlsym(handle, "helper_lit");
    if (!probe) { printf("dlsym FAIL\n"); return 1; }
    const char *lit = probe();
    printf("helper_lit_src_eq %d\n", strcmp(lit, "helper-dylib-literal") == 0);
    printf("dylib_unreg %d\n", mojo_boxed_is_str((int64_t)(intptr_t)lit));
    mojo_str_register((char *)lit);
    printf("dylib_reg %d\n", mojo_boxed_is_str((int64_t)(intptr_t)lit));
    free(h);
    /* SPEED GUARD: 4M classifications of a pointer-window integer. */
    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    volatile int64_t sink = 0;
    for (int i = 0; i < 4000000; i++)
        sink += mojo_boxed_is_str((int64_t)3000000000LL);
    clock_gettime(CLOCK_MONOTONIC, &t1);
    double ms = (t1.tv_sec - t0.tv_sec) * 1000.0
              + (t1.tv_nsec - t0.tv_nsec) / 1e6;
    printf("timing_ms %.1f\n", ms);
    return 0;
}
'''

HELPER = r'''
const char *helper_lit(void) { static const char s[] = "helper-dylib-literal"; return s; }
'''

EXPECTED = ['harness_unreg 0',
            'harness_reg 1',
            'func_ptr 0',
            'heap_str 1',
            'big_int 0',
            'list 0',
            'helper_lit_src_eq 1',
            'dylib_unreg 0',
            'dylib_reg 1']

# Speed guard: 4M pointer-window classifications. The per-call dyld walk this
# guards against cost ~2.5-5 us each (10-20 s); the current path is a handful
# of registry lookups (tens of ms). 4 s leaves a wide margin over the fixed
# path and still fails a reintroduced per-call image walk.
TIMING_BUDGET_MS = 4000.0


def main():
    cc = shutil.which('gcc-15') or shutil.which('gcc') or shutil.which('clang')
    if not cc:
        print('SKIP: no C compiler')
        return 0
    tmp = tempfile.mkdtemp(prefix='rt_imgmemo_')
    try:
        harness = os.path.join(tmp, 'harness.c')
        helper_c = os.path.join(tmp, 'helper.c')
        helper_dy = os.path.join(tmp, 'helper.dylib')
        exe = os.path.join(tmp, 'harness')
        with open(harness, 'w') as f:
            f.write(HARNESS)
        with open(helper_c, 'w') as f:
            f.write(HELPER)
        rt = os.path.join(HERE, 'runtime', 'fire_runtime.c')
        inc = ['-I', os.path.join(HERE, 'runtime')]
        r = subprocess.run([cc, '-O1', *inc, '-o', helper_dy,
                            '-dynamiclib', helper_c],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print(f'FAIL: helper dylib build\n{r.stderr[-800:]}')
            return 1
        r = subprocess.run([cc, '-O1', *inc, '-o', exe, harness, rt],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print(f'FAIL: harness build\n{r.stderr[-800:]}')
            return 1
        r = subprocess.run([exe, helper_dy], capture_output=True, text=True)
        # One assertion per line; the lines after the verdicts are the timing.
        got = r.stdout.strip().splitlines()
        verdicts, timing = got[:len(EXPECTED)], got[len(EXPECTED):]
        if r.returncode != 0 or verdicts != EXPECTED:
            print(f'FAIL: exit {r.returncode}\ngot:      {verdicts}\n'
                  f'expected: {EXPECTED}')
            if r.stderr:
                print(r.stderr[-500:])
            return 1
        ms = None
        for line in timing:
            if line.startswith('timing_ms '):
                ms = float(line.split()[1])
        if ms is None:
            print(f'FAIL: no timing_ms line in {timing!r}')
            return 1
        if ms >= TIMING_BUDGET_MS:
            print(f'FAIL: 4M classifications took {ms:.0f} ms '
                  f'(budget {TIMING_BUDGET_MS:.0f} ms) — the classification '
                  f'path is walking images per call again (BUG-2026-036)')
            return 1
        print(f'PASS static-image-memo (9/9, timing {ms:.1f} ms)')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
