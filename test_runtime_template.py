#!/usr/bin/env python3
"""test_runtime_template.py -- the PEP 750 Template/Interpolation runtime, built
as C and RUN.

What is pinned, and why the C level is the right level
------------------------------------------------------
The gimple lowering of a t-string calls ONE runtime entry point,
`mojo_template_build_simple`, and hands it the evaluated interpolation values as
a `void **` plus the template text with `{N}` markers. The runtime is therefore
the thing that decides which VALUE goes with which marker.

The builder used to treat the marker's NUMBER as an index into the value arrays:

    interp->value = values ? values[placeholder_num] : NULL;
    if (placeholder_num < count) { ...create interpolation... }

That is only true when every interpolation reaches the runtime. The lowering
FOLDS an interpolation at compile time when it can (`t"a {1 + 1} b {x}"` becomes
the literal `"a 2 b {x}"`), so the surviving markers keep their ORIGINAL
numbers while the arrays are compacted. With `t"a {1+1} b {x} tail"` the
lowering emits `"a 2 b {1} tail"`, `count` is 1, and the array element is
index 0:

  * `placeholder_num` (1) is used to read `values[1]` -- past the end of an
    array of length 1, so the interpolation's VALUE is garbage; and
  * `1 < count` is false, so no interpolation is built at all and the
    `interpolations[]` slot is left UNINITIALIZED. `mojo_template_free` then
    reads that slot and frees two garbage pointers.

The last part is memory corruption, and no lowering-level test would see it:
the struct is opaque to Mojo source, so the compiled program never looks inside
it -- it just corrupts the heap later. The deterministic half is the
self-documenting shape (`t"x={x=}"`), which the lowering passes as `"x=x="` with
one value and no marker at all: the builder's "count mismatch" fallback then
returns a Template with ZERO interpolations, silently discarding the value.

The fix makes the marker a POSITION IN TEXT ORDER, not an array index: the Nth
`{digits}` marker in the text takes `values[N]`, and values with no marker are
still stored (in order, after the text) rather than dropped, so the interpolation
array is always fully initialized and `mojo_template_free` is always safe.

`test_formal_doc_truth.py`-style rules do not apply here; this is the same
pattern as `test_runtime_re.py` (build a C unit against the runtime, RUN it).

Run: python3 test_runtime_template.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from exec_budget import COMPILE_TIMEOUT_S, RUN_TIMEOUT_S

RUNTIME_DIR = os.path.join(HERE, 'runtime')
RUNTIME_C = os.path.join(RUNTIME_DIR, 'fire_runtime.c')

PROGRAM_SRC = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "fire_runtime.h"

static int failures = 0;

static void check(int ok, const char *what) {
    if (!ok) {
        printf("FAIL  %s\n", what);
        failures++;
    }
}

/* The gap case below reads an `interpolations[]` slot the buggy builder never
 * wrote. Make that slot DETERMINISTICALLY non-zero before the call: hand the
 * allocator a freed block of exactly one pointer that has been poisoned, so a
 * buggy builder's `malloc(count * sizeof(void *))` reuses it and the slot reads
 * 0xABAB... instead of whatever a fresh page happens to contain. Without this
 * the bug's manifestation depends on the allocator's mood. */
static void poison_pointer_sized_slot(void) {
    unsigned char *p = (unsigned char *)malloc(sizeof(void *));
    if (p) {
        memset(p, 0xAB, sizeof(void *));
        free(p);
    }
}

int main(void) {
    /* Unbuffered: the pre-fix failure below is a SEGV inside
     * mojo_template_free, and a buffered stdout would lose every FAIL line
     * printed before it. */
    setvbuf(stdout, NULL, _IONBF, 0);

    /* ── 1. mojo_interpolation_new: the struct, with owned copies ─────────── */
    char expr[] = "x + 1";
    char spec[] = ">10";
    MojoTStrInterpolation *ip =
        mojo_interpolation_new((void *)(intptr_t)42, expr, 'r', spec);
    check(ip != NULL, "mojo_interpolation_new returns a struct");
    if (ip) {
        expr[0] = 'X';              /* must not disturb the stored copy */
        spec[0] = '<';
        check(ip->value == (void *)(intptr_t)42, "interpolation value");
        check(strcmp(ip->expression, "x + 1") == 0,
              "interpolation expression is copied");
        check(ip->conversion == 'r', "interpolation conversion");
        check(strcmp(ip->format_spec, ">10") == 0,
              "interpolation format spec is copied");
    }

    /* ── 2. mojo_template_new: the arrays API from the doc ────────────────── */
    char *strings[2] = {(char *)"hello ", (char *)"!"};
    MojoTStrInterpolation *interps[1] = {ip};
    MojoTStrTemplate *t = mojo_template_new(strings, interps, 1);
    check(t != NULL, "mojo_template_new returns a struct");
    if (t) {
        check(mojo_template_count(t) == 1, "template_new count");
        check(strcmp(mojo_template_strings(t)[0], "hello ") == 0,
              "template_new strings[0]");
        check(strcmp(mojo_template_strings(t)[1], "!") == 0,
              "template_new strings[1]");
        check(mojo_template_interpolations(t)[0] == ip,
              "template_new takes the interpolation (count+1 strings / count interps)");
        mojo_template_free(t);      /* owns `ip` and the strings it copied */
    } else {
        free(ip->expression);
        free(ip->format_spec);
        free(ip);
    }

    /* ── 2b. mojo_template_new with count == 0: one literal, no
     *         interpolations (the `t"plain"` shape), and the arrays-API
     *         error/ownership path for a zero-length interpolation array. ── */
    char *plain_strings[1] = {(char *)"plain"};
    MojoTStrTemplate *t0 = mojo_template_new(plain_strings, NULL, 0);
    check(t0 != NULL, "mojo_template_new (count 0) returns a struct");
    if (t0) {
        check(mojo_template_count(t0) == 0, "template_new count-0 count");
        check(strcmp(mojo_template_strings(t0)[0], "plain") == 0,
              "template_new count-0 strings[0]");
        check(mojo_template_interpolations(t0) == NULL,
              "template_new count-0 has no interpolation array");
        mojo_template_free(t0);
    }

    /* ── 3. build_simple, the contiguous shapes it always got right ───────── */
    void *vals[2];
    vals[0] = (void *)(intptr_t)7;
    vals[1] = (void *)(intptr_t)8;
    char *exprs[2] = {(char *)"a", (char *)"b"};
    char convs[2] = {0, 's'};
    char *specs[2] = {(char *)"", (char *)">3"};
    MojoTStrTemplate *t2 = mojo_template_build_simple(
        (char *)"x={0} y={1} z", 2, vals, exprs, convs, specs);
    check(t2 != NULL, "build_simple returns a struct");
    if (t2) {
        check(mojo_template_count(t2) == 2, "build_simple count=2");
        check(strcmp(mojo_template_strings(t2)[0], "x=") == 0,
              "build_simple strings[0]");
        check(strcmp(mojo_template_strings(t2)[1], " y=") == 0,
              "build_simple strings[1]");
        check(strcmp(mojo_template_strings(t2)[2], " z") == 0,
              "build_simple strings[2]");
        check(mojo_template_interpolations(t2)[0]->value == vals[0],
              "build_simple interp 0 value");
        check(strcmp(mojo_template_interpolations(t2)[0]->expression, "a") == 0,
              "build_simple interp 0 expression");
        check(mojo_template_interpolations(t2)[1]->value == vals[1],
              "build_simple interp 1 value");
        check(mojo_template_interpolations(t2)[1]->conversion == 's',
              "build_simple interp 1 conversion");
        check(strcmp(mojo_template_interpolations(t2)[1]->format_spec, ">3") == 0,
              "build_simple interp 1 format spec");
        mojo_template_free(t2);
    }

    /* ── 4. REGRESSION: a folded interpolation leaves the marker NUMBER out
     *        of step with the ARRAY INDEX.  `t"a {1+1} b {x} tail"` is
     *        lowered as text "a 2 b {1} tail" (verified with
     *        compile_to_gimple) with ONE runtime value; the value is element 0
     *        and the marker is the SECOND interpolation's original number. ── */
    poison_pointer_sized_slot();
    MojoTStrTemplate *gap = mojo_template_build_simple(
        (char *)"a 2 b {1} tail", 1, vals, exprs, convs, specs);
    check(gap != NULL, "build_simple (folded marker) returns a struct");
    if (gap) {
        check(mojo_template_count(gap) == 1, "folded-marker count");
        check(strcmp(mojo_template_strings(gap)[0], "a 2 b ") == 0,
              "folded-marker strings[0]");
        check(strcmp(mojo_template_strings(gap)[1], " tail") == 0,
              "folded-marker strings[1]");
        MojoTStrInterpolation *gi = mojo_template_interpolations(gap)[0];
        check(gi != NULL, "folded-marker interpolation slot is initialized");
        if (gi) {
            check(gi->value == vals[0],
                  "folded-marker value[0] is the first RUNTIME value");
            check(strcmp(gi->expression, "a") == 0,
                  "folded-marker expression[0]");
        }
        mojo_template_free(gap);    /* unsafe before the fix: frees garbage */
    }

    /* ── 5. A self-documenting interpolation (`t"x={x=}"`) arrives with the
     *        `x=` prefix in the TEXT and no marker at all. The value must not
     *        be dropped: a Template with count 0 loses the interpolation. ── */
    MojoTStrTemplate *doc = mojo_template_build_simple(
        (char *)"x=x=", 1, vals, exprs, convs, specs);
    check(doc != NULL, "build_simple (no marker) returns a struct");
    if (doc) {
        check(mojo_template_count(doc) == 1,
              "no-marker template keeps its interpolation");
        check(strcmp(mojo_template_strings(doc)[0], "x=x=") == 0,
              "no-marker template keeps the literal text");
        check(mojo_template_interpolations(doc)[0]->value == vals[0],
              "no-marker template keeps the value");
        mojo_template_free(doc);
    }

    /* ── 6. count == 0: a plain t-string is one literal, no interpolations. ─ */
    MojoTStrTemplate *plain = mojo_template_build_simple(
        (char *)"plain", 0, NULL, NULL, NULL, NULL);
    check(plain != NULL, "build_simple (count 0) returns a struct");
    if (plain) {
        check(mojo_template_count(plain) == 0, "count-0 template count");
        check(strcmp(mojo_template_strings(plain)[0], "plain") == 0,
              "count-0 template strings[0]");
        mojo_template_free(plain);
    }

    if (failures) {
        printf("%d template runtime check(s) FAILED\n", failures);
        return 1;
    }
    printf("PASS  template runtime: structs, constructors, accessors, "
           "marker ordering\n");
    return 0;
}
'''


def main() -> int:
    td = tempfile.mkdtemp(prefix='template_runtime_')
    c_path = os.path.join(td, 'template_runtime_test.c')
    rt_o = os.path.join(td, 'fire_runtime.o')
    exe = os.path.join(td, 'template_runtime_test')
    with open(c_path, 'w') as f:
        f.write(PROGRAM_SRC)
    gcc = find_gcc()
    r = subprocess.run([gcc, '-O0', f'-I{RUNTIME_DIR}', '-c', '-o', rt_o,
                        RUNTIME_C],
                       capture_output=True, text=True,
                       timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        print('FAIL  runtime/fire_runtime.c does not build:')
        print(r.stderr[:4000])
        return 1
    r = subprocess.run([gcc, '-O0', f'-I{RUNTIME_DIR}', '-o', exe,
                        c_path, rt_o, '-lm'],
                       capture_output=True, text=True,
                       timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        print('FAIL  template runtime driver does not build:')
        print(r.stderr[:4000])
        return 1
    r = subprocess.run([exe], capture_output=True, text=True,
                       timeout=RUN_TIMEOUT_S)
    sys.stdout.write(r.stdout)
    if r.returncode != 0:
        if r.returncode < 0:
            print(f'FAIL  template runtime driver died with signal {-r.returncode}')
        elif not r.stdout.strip():
            print(f'FAIL  template runtime driver exited {r.returncode}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
