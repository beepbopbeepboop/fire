#!/usr/bin/env python3
"""Regression for BUG-2026-036 (game tree): the boxed-string check's image
test was a per-call dyld walk (~5.2 µs per dynamic word op on address-shaped
operands), now a memoized table of each image's non-executable `__TEXT`
ranges (`_mojo_img_ranges` in runtime/fire_runtime.c).

The memoization must not change ANY verdict, and must stay fresh across a
dlopen (the dylib paths load images after launch). A small C harness is
linked against the real runtime/fire_runtime.c and asserts:

  1. a string literal in the HARNESS's own image (__TEXT,__cstring,
     unregistered — hand-written C) is a string: the table hits the main
     executable's non-code ranges;
  2. a function's address (image __text) is NOT a string: executable-section
     exclusion survived the complement computation;
  3. a strdup'd heap string is a string (the live-allocation arm, unchanged);
  4. a bare integer in the [2GiB, 2^47) pointer window is NOT a string
     (the sound-membership rule the image test serves);
  5. a registered list is NOT a string;
  6. FRESHNESS: a literal inside a dylib dlopen'd AFTER the table was first
     built is still a string — the `_dyld_image_count()` change triggers a
     rebuild. Step 1's call built the table before the dlopen, so this is
     exactly the stale-table failure mode.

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

static const char helper_lit_src[] = "helper-dylib-literal";

/* The helper dylib's exported probe: the address of a literal in ITS OWN
 * __TEXT (unregistered — hand-written C, so only the image test can see
 * it). */
const char *helper_lit(void) { return helper_lit_src; }

int main(int argc, char **argv)
{
    /* 1. the harness image's own literal (builds the table on first call) */
    printf("harness_lit %d\n", mojo_boxed_is_str((int64_t)(intptr_t)"harness-literal"));
    /* 2. a function address: __text, excluded from the table */
    printf("func_ptr %d\n",
           mojo_boxed_is_str((int64_t)(intptr_t)(void *)&printf));
    /* 3. heap string */
    char *h = strdup("heap-string");
    printf("heap_str %d\n", mojo_boxed_is_str((int64_t)(intptr_t)h));
    /* 4. bare integer in the pointer window: not a string */
    printf("big_int %d\n", mojo_boxed_is_str((int64_t)3000000000LL));
    /* 5. registered list: not a string */
    MojoList *l = mojo_list_new();
    mojo_list_append_int(l, 1);
    printf("list %d\n", mojo_boxed_is_str((int64_t)(intptr_t)l));
    /* 6. freshness: dlopen AFTER the table exists, classify its literal */
    const char *dylib = argv[1];
    void *handle = dlopen(dylib, RTLD_NOW);
    if (!handle) { printf("dlopen FAIL %s\n", dlerror()); return 1; }
    const char *(*probe)(void) = (const char *(*)(void))dlsym(handle, "helper_lit");
    if (!probe) { printf("dlsym FAIL\n"); return 1; }
    const char *lit = probe();
    printf("helper_lit_src_eq %d\n", strcmp(lit, helper_lit_src) == 0);
    printf("helper_lit %d\n", mojo_boxed_is_str((int64_t)(intptr_t)lit));
    free(h);
    /* 7. SPEED GUARD (BUG-2026-036): 4M classifications of a pointer-window
     * integer. Each one reaches the image test; the pre-memoization walk
     * cost ~2.5-5 µs each (10-20 s total), the memoized table ~15 ns
     * (measured: ~30 ms total). The Python side allows 1.5 s: a 50x margin
     * over the fixed path, and the broken path fails it by 3x even at the
     * walk's cheapest measured per-call cost. */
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
static const char helper_lit_src[] = "helper-dylib-literal";
const char *helper_lit(void) { return helper_lit_src; }
'''

EXPECTED = ['harness_lit 1',
            'func_ptr 0',
            'heap_str 1',
            'big_int 0',
            'list 0',
            'helper_lit_src_eq 1',
            'helper_lit 1']

# BUG-2026-036 speed guard: 4M pointer-window classifications. The
# pre-memoization per-call dyld walk  cost ~2.5-5 µs each (10-20 s); the
# memoized table ~15 ns (~60 ms). 4 s is a 60x margin over the fixed path
# and still fails the broken path by 3x.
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
        # Compare line by line (stdout is one assertion per line); the last
        # line is the speed guard's measurement.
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
                  f'(budget {TIMING_BUDGET_MS:.0f} ms) — the image test is '
                  f'walking dyld per call again (BUG-2026-036)')
            return 1
        print(f'PASS static-image-memo (7/7, timing {ms:.1f} ms)')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())