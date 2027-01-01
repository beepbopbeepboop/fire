#!/usr/bin/env python3
"""Runtime unit test for the two hot-path data structures the container
runtime is built on (doc/MEMORY.html sections 10 and 3.A):

  * `_PtrReg`, the pointer-membership table behind mojo_is_registered_list/
    dict/set, tuple and bound-method marking. Every container init/destroy
    pays one add and one discard, so it was rewritten from a general MojoSet
    into a dedicated open-addressing table with backward-shift deletion; this
    checks it against a reference model, including forced collisions and the
    LIFO add/remove of ONE address that a stack-homed container produces.
  * the per-slot element-KINDS side table (`_reg_kinds`), keyed the same way
    but carrying a payload, against the same kind of model. Its delete used
    to clear the slot instead of closing the probe gap, so one list's free
    silently stripped the kinds off every other LIVE list sharing its probe
    cluster — the same shape the container registries' own `_destroy`
    helpers avoid, and the one this table had too (2026-09-30).
  * integer dict keys: canonical-decimal detection, int/string equivalence in both directions, strings that only
    look numeric staying separate, bytes keys staying separate, the `_kw` entry points against a reference model;
  * the Int-key path's fast itoa + block pool and the dict's resize (moves keys, keeps
    insertion order), which the Int-keyed dict benchmark depends on;
  * FLOAT dict keys: `mojo_str_from_double` is the second producer into that same block
    pool, so the rendered key must fit the block the pool hands out (the widest `%.17g`
    spelling is 24 chars, and an undersized block TRUNCATES rather than crashing, making
    such a float a key nothing else can find), whole numbers keep Python's ".0", signed
    zero stays a distinct key, a released key comes back out of the pool, and every float
    round-trips through a real dict;
  * the dict's and set's 8-slot inline first table and the integer key's lazy decimal string: a small stack
    dict/set allocates nothing, growth/pop/copy/iteration/keys stay correct across the boundary;
  * a set round-trip across the inline/growth boundary with BOTH member kinds
    and a tuple: membership, insertion order through every replay, and
    backward-shift deletion keeping the rest's order — the pin for the 24 B
    `_SetSlot` (tag + 32-bit seq beside the two value words, which are NOT a
    union: a tuple's slot keeps its content key beside its word);
  * MojoList's 2-slot inline buffer: growth across the boundary, a stack
    struct that is init'd/destroyed repeatedly, and (under AddressSanitizer,
    when the toolchain has it) that destroy never frees the inline storage;
  * a collection FORCED inside the allocating step of the dict's remove path:
    the conservative root scanner reads ASan-poisoned stack words by design and
    so opts out of instrumentation (`_GC_SCANNER`), and that attribute's
    absence is visible only when a collection runs during an allocation. The
    `gcscan` group forces one instead of waiting for the 1 MB threshold, so
    the ASan variant cannot quietly stop exercising the scanner.

The harness `#include`s fire_runtime.c so it can reach the static `_pr_*`
functions; it is built and run at -O0 and -O2, because the runtime is shipped
at -O2 and an optimization-only bug is exactly what this must not miss.

Every case is written in `assert`, so the whole file is only a test if the
asserts are compiled in — and they were not. `python3-config --cflags` supplies
`-DNDEBUG`, which turned each `assert(...)` into `((void)0)`: every case body
vanished, nothing under test was ever CALLED, and the run printed "ok" and
exited 0. That held on every macOS checkout for as long as this file existed,
which is the failure mode no assertion inside the harness can catch, because
the thing missing is the assertions. `_flags` now strips the flag and
`_asserts_live` proves it at run time with a tripwire.

Turning the asserts on immediately found three things, all of which had been
sitting in this file unnoticed, plus one live runtime bug:

  * `d->used == 4` after popping 2 of 7 keys — the test's own constant was
    wrong; 5 survive.
  * the reference model's key set was not injective (`keyv[0] == keyv[3] == 0`),
    so the model tracked one dict key under two indices and desynchronised,
    presenting as a dict bug. Injectivity is now asserted.
  * 4294967296 in `test_dict_and_itoa`'s `vals[]` segfaulted: an int64 key in
    [2^31, 2^47) is misread as a `char *` and dereferenced. That is the runtime
    bug; it is not fixed, and it is its own group (`boxedstr`) so it is
    reported by name rather than taking the green groups down with it. See
    bugs/RUNTIME_int64_key_above_2gb_dereferenced_as_pointer.md.
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)
from build_config import find_asan_cc, find_gcc  # noqa: E402
from exec_budget import run_captured  # noqa: E402

# CPU budget for each harness RUN, and deliberately NOT the global
# `RUN_CPU_BUDGET_S` (10 s). That default is calibrated for `test_runner.py`,
# whose every case executes in 0.01-0.15 s, so 10 s is ~100x its slowest — but
# this harness's groups are not that cheap, and the default was inherited here
# without ever being measured against them (2027-01-01, `exec_budget.run_captured`
# default at both run sites below).
#
# Measured worst case per group, worst of the three variants (`/usr/bin/time`-
# equivalent CPU seconds, RUSAGE_CHILDREN deltas):
#
#   dict_int_keys   clang -O1 ASan   3.74 s   <- the slowest group in the file
#   dict_int_keys   gcc -O0          2.02 s
#   dict_int_keys   gcc -O2          1.26 s
#   every other group (all 12)       <= 0.30 s
#
# So the file's real worst case is ~27x the 10 s default's *claim* inverted:
# the default leaves only ~2.7x headroom over a group that legitimately needs
# 3.7 s. That is far inside the ~100x margin every other converted file in this
# tree takes (see `test_regression_socket_request_for_member.py`,
# `test_analyzer_build.py`, `test_formal_globals.py` — each defines its own
# `RUN_CPU_S` and states "the global RUN_CPU_BUDGET_S is not raised"), and it is
# why the 2027-01-01 full gate at `3b5057b708` killed this file: under 17
# concurrent jobs the ASan `dict_int_keys` child's CPU time crossed 10 s and
# `RLIMIT_CPU` sent SIGXCPU, which `exec_budget` reports as
# `BudgetExceeded: harness_dict_int_keys_clangO13 burned 10s of CPU`. The same
# file passes 40/40 alone.
#
# 400 s is ~100x the measured 3.74 s worst case, matching this tree's stated
# convention, and still 9x inside `DEFAULT_JOB_TIMEOUT_S` (3600) — so a genuine
# wedge is still caught, just not a healthy group that a loaded machine made
# slower. The bound stays a CPU bound, not a wall clock: a starved child cannot
# reach it, which is the whole point of `exec_budget`'s design.
RUN_CPU_S = 400

HARNESS = r'''
#include "fire_runtime.c"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#define N 4096

/* The container shapes the 2026-12-08 shrink pins, as _Static_assert so they
 * can never be compiled out the way this file's runtime asserts once were
 * (see `_flags`): a wrong shape fails the BUILD, at every optimisation level.
 * A set slot is 24 B — `tag` and the insertion `seq` as two 4-byte fields
 * beside the two value words (which are NOT a union: a tuple's tag-0 slot
 * keeps its content key in `val_s` beside its word in `val_i`, see
 * _set_word_key) — and a list header is 48 B over a TWO-slot inline buffer
 * (40 B, plus the `flags` word that mirrors the kinds and tuple registries),
 * so MojoSet (4 count/pointer words + 8 inline slots) is 224 B. */
_Static_assert(sizeof(_SetSlot) == 24, "set slot is 24 B");
_Static_assert(sizeof(MojoList) == 48, "list header is 48 B");
_Static_assert(MOJO_LIST_INLINE == 2, "list inline buffer is 2 slots");
_Static_assert(sizeof(MojoSet) == 224, "set header + 8 inline slots of 24 B");

static uint64_t model[N]; static int present[N];
static uint64_t addr(int i) { return 0x100000000ULL + (uint64_t)i * 16; }

static void test_ptrreg(void) {
    srand(12345);
    _PtrReg r; memset(&r, 0, sizeof r);
    uint64_t live = 0;
    for (int i = 0; i < N; i++) model[i] = addr(i);
    for (int round = 0; round < 1500000; round++) {
        int i = rand() % N; int op = rand() % 3;
        if (op == 0) { _pr_add(&r, model[i]); if (!present[i]) { present[i]=1; live++; } }
        else if (op == 1) { _pr_del(&r, model[i]); if (present[i]) { present[i]=0; live--; } }
        else { assert(_pr_has(&r, model[i]) == present[i]); }
        if (round % 100000 == 0) {
            for (int k = 0; k < N; k++) assert(_pr_has(&r, model[k]) == present[k]);
            assert(r.used == live);
        }
    }
    for (int k = 0; k < N; k++) assert(_pr_has(&r, model[k]) == present[k]);
    assert(r.used == live);
    _PtrReg c; memset(&c, 0, sizeof c);
    for (int i = 0; i < 2000; i++) _pr_add(&c, addr(i * 256));
    for (int i = 0; i < 2000; i += 2) _pr_del(&c, addr(i * 256));
    for (int i = 0; i < 2000; i++) assert(_pr_has(&c, addr(i * 256)) == (i % 2));
    _PtrReg l; memset(&l, 0, sizeof l);
    for (int i = 0; i < 2000000; i++) {
        _pr_add(&l, addr(7)); assert(_pr_has(&l, addr(7))); _pr_del(&l, addr(7));
    }
    assert(l.used == 0 && !_pr_has(&l, addr(7)));
    /* add is idempotent; deleting an absent key is a no-op; 0 is never stored */
    _PtrReg m; memset(&m, 0, sizeof m);
    _pr_add(&m, addr(1)); _pr_add(&m, addr(1)); assert(m.used == 1);
    _pr_del(&m, addr(2)); assert(m.used == 1);
    _pr_add(&m, 0); assert(m.used == 1 && !_pr_has(&m, 0));
}

/* The per-slot ELEMENT-KINDS side table (`_reg_kinds`), keyed by the live
 * MojoList address like the _PtrReg tables but with a payload. Two of its
 * own properties, both measured: its home function used to be a bare
 * `addr & mask`, and heap MojoLists were 64 bytes apart (sizeof was 56,
 * malloc's size class rounding up), so EVERY row shared one probe cluster —
 * the lists are 48 B (one malloc block) since the `flags` word joined the
 * header, and a 48-byte stride still shares the factor 16 with every
 * power-of-two table, so the multiplicative hash is what keeps the clusters apart and stays required;
 * and its delete cleared the slot instead of closing the probe gap, so one
 * list's free made every later member of the cluster unfindable — a live
 * list silently losing the element kinds that describe it. Checked here
 * against a reference model over forced collisions, plus the exact shape
 * that broke (two colliding lists, one destroyed, the survivor intact). */
static char *test_repr_fn(int64_t v) {
    char *s = (char *)malloc(16);
    snprintf(s, 16, "R%lld", (long long)v);
    return s;
}

/* The kinds registry is keyed by MojoList address, and the runtime's append
 * path sets MOJO_LIST_HAS_KINDS in the list it is handed
 * (_kinds_row_for_write). So every key this test uses must be writable
 * list-shaped memory, as a real list is; a synthetic number would be a
 * wild store. The pool is zero-initialised BSS, and only the addresses are
 * searched, so the pool costs nothing until a row is written into it. */
#define KPOOL (1 << 16)
static MojoList kpool[KPOOL];

static void test_kinds_table(void) {
    enum { M = 512 };
    static uint64_t live[M]; static int present[M];
    static char ktag[M][4];
    for (int i = 0; i < M; i++) { live[i] = (uint64_t)(uintptr_t)&kpool[i];
                                  ktag[i][0] = "dipnsl"[i % 6]; ktag[i][1] = 0; }
    srand(4242);
    int nlive = 0;
    for (int round = 0; round < 400000; round++) {
        int i = rand() % M;
        if (rand() % 3 == 0) {
            _KindRow *r = _kinds_row(live[i]);
            assert((r != NULL) == present[i]);
            if (r) { assert(r->addr == live[i]); assert(r->kinds == ktag[i]); }
        } else if (present[i]) {
            _kinds_forget(live[i]); present[i] = 0; nlive--;
        } else {
            int fresh = 0;
            _KindRow *r = _kinds_row_for_write(live[i], &fresh);
            assert(fresh); assert(r->addr == live[i]); r->kinds = ktag[i];
            present[i] = 1; nlive++;
        }
        if (round % 50000 == 0) {
            for (int k = 0; k < M; k++) {
                _KindRow *r = _kinds_row(live[k]);
                assert((r != NULL) == present[k]);
                if (r) assert(r->kinds == ktag[k]);
            }
            assert((int)_reg_kinds.used == nlive);
        }
    }
    for (int k = 0; k < M; k++) if (present[k]) { _kinds_forget(live[k]); present[k] = 0; nlive--; }
    assert(_reg_kinds.used == 0 && nlive == 0);

    /* A copy of a list whose kinds buffer the row OWNS (any list built by
     * appends) must not share it: freeing the source freed the buffer under
     * the copy, and the self-built compiler read a `str` slot under whatever
     * byte the allocator left there (a 'd' turned a module name into None,
     * about one run in fourteen). */
    MojoList *src = mojo_list_new();
    mojo_list_append_str_kinded(src, "dataclasses");
    MojoList *dst = mojo_list_copy(src);
    assert(mojo_list_get_kinds(dst) != mojo_list_get_kinds(src));
    mojo_list_free(src);
    assert(mojo_list_slot_kind(dst, 0) == 'p');
    mojo_list_free(dst);

    /* The delete, forced. The home function is a multiplicative hash, so two
     * real heap lists no longer collide by construction (that WAS the bug:
     * a bare `addr & mask` put every row in one cluster because malloc handed
     * out 64-byte blocks and sizeof(MojoList) was 56 — the lists are 48 B
     * blocks now, and a 48-byte stride still lands on few distinct
     * homes of a power-of-two table, so the hash is still what the test's
     * collision-avoidance rests on). So the deletion rule
     * cannot be pinned by hoping for a collision — find an address that
     * genuinely shares a home slot with a live row, and require that
     * deleting the FIRST leaves the second findable. With the clear-the-slot
     * delete this asserts and the process aborts; with backward-shift it
     * holds. That is the half of the fix the heap-pair shape above can no
     * longer reach, and it is the half that protects any future home
     * function. */
    /* The table is empty here, so a row sits exactly at its home slot and
     * the first address whose home matches lands immediately after it in the
     * same cluster — which is precisely the layout a clear-the-slot delete
     * strands. */
    assert(_reg_kinds.used == 0 && _reg_kinds.cap >= 64);
    MojoList *p1 = mojo_list_new();
    mojo_list_set_kinds(p1, "dp");
    uint64_t a1 = (uint64_t)(uintptr_t)p1;
    uint64_t a2 = 0;
    for (size_t j = 0; j < KPOOL; j++) {
        uint64_t cand = (uint64_t)(uintptr_t)&kpool[j];
        if (cand != a1 && _kinds_home(cand) == _kinds_home(a1)) { a2 = cand; break; }
    }
    assert(a2 != 0);
    int fresh = 0;
    _kinds_row_for_write(a2, &fresh)->kinds = "nn";
    assert(_reg_kinds.rows[_kinds_home(a1)].addr == a1);
    assert(_reg_kinds.rows[(_kinds_home(a1) + 1) & (_reg_kinds.cap - 1)].addr == a2);
    _kinds_forget(a1);
    _KindRow *after = _kinds_row(a2);
    assert(after != NULL && after->kinds == "nn");
    _kinds_forget(a2);
    mojo_list_free(p1);

    /* The exact failing shape: two colliding lists with kinds, the first
     * destroyed, the second still live and still described. */
    MojoList *x = mojo_list_new(), *y = mojo_list_new();
    mojo_list_append_double(x, 1.5); mojo_list_append_str(x, "aa");
    mojo_list_append_double(y, 9.5); mojo_list_append_str(y, "zz");
    mojo_list_set_kinds(x, "dp"); mojo_list_set_kinds(y, "dp");
    mojo_list_free(x);
    assert(mojo_list_get_kinds(y) && strcmp(mojo_list_get_kinds(y), "dp") == 0);
    assert(mojo_list_slot_kind(y, 0) == 'd' && mojo_list_slot_kind(y, 1) == 'p');
    /* a boxed read of the survivor's float slot really does box */
    int64_t bx = mojo_list_get_boxed(y, 0);
    assert(mojo_is_boxed(bx) && mojo_box_double(bx) == 9.5);
    mojo_list_free(y);
    /* and the row is really gone afterwards, so a reused address starts clean */
    MojoList *z = mojo_list_new();
    assert(mojo_list_get_kinds(z) == NULL);
    mojo_list_append_int(z, 10); mojo_list_append_int(z, 20);
    uint64_t used0 = _reg_kinds.used;
    /* An all-int description is no description: no row, and an int-only
     * list's appends never create one either. */
    mojo_list_set_kinds(z, "ii");
    assert(mojo_list_get_kinds(z) == NULL);
    assert(mojo_list_slot_kind(z, 0) == 'i' && mojo_list_slot_kind(z, 1) == 'i');
    assert(_reg_kinds.used == used0);
    /* A mixed description keeps its row and its bytes. */
    mojo_list_set_kinds(z, "ip");
    assert(mojo_list_get_kinds(z) && strcmp(mojo_list_get_kinds(z), "ip") == 0);
    assert(mojo_list_slot_kind(z, 0) == 'i' && mojo_list_slot_kind(z, 1) == 'p');
    /* Overwriting it with all-int drops the row again. */
    mojo_list_set_kinds(z, "ii");
    assert(mojo_list_get_kinds(z) == NULL);
    assert(_reg_kinds.used == used0);
    /* A kind-changing typed store on an all-int list creates the row, with
     * every earlier slot 'i' and the stored kind at its index. */
    MojoList *w = mojo_list_new();
    mojo_list_append_int(w, 1); mojo_list_append_int(w, 2); mojo_list_append_int(w, 3);
    assert(mojo_list_get_kinds(w) == NULL);
    mojo_list_set_str(w, 2, "s");
    assert(mojo_list_get_kinds(w) && strcmp(mojo_list_get_kinds(w), "iip") == 0);
    assert(mojo_list_slot_kind(w, 0) == 'i' && mojo_list_slot_kind(w, 1) == 'i');
    assert(mojo_list_slot_kind(w, 2) == 'p');
    mojo_list_free(w);
    /* A repr on an all-int list keeps the row (and the repr); the kinds stay
     * NULL, so every slot still reads as an int. */
    MojoList *v = mojo_list_new();
    mojo_list_append_int(v, 7);
    mojo_list_set_elem_repr(v, (void *)test_repr_fn);
    assert(mojo_list_get_kinds(v) == NULL);
    assert(_reg_kinds.used == used0 + 1);
    char *rv = mojo_list_repr_elem(v, 7);
    assert(rv && strcmp(rv, "R7") == 0);
    free(rv);
    assert(mojo_list_slot_kind(v, 0) == 'i');
    mojo_list_free(v);
    assert(_reg_kinds.used == used0);
    mojo_list_free(z);
    /* A plain append onto a list that HAS a kinds row must extend the row by
     * the slot's own kind (the "plain append desyncs the kinds row" bug).
     * Before the fix the row stayed "pp" while the list grew, so the next
     * kinded append wrote its byte past the terminator and every reader
     * (repr, sort, compare) saw slot 2 as an int. */
    MojoList *s = mojo_list_new();
    mojo_list_append_str(s, "a"); mojo_list_append_str(s, "bb");
    mojo_list_set_kinds(s, "pp");
    mojo_list_append_str(s, "ccc");
    assert(mojo_list_get_kinds(s) && strcmp(mojo_list_get_kinds(s), "ppp") == 0);
    assert(mojo_list_slot_kind(s, 2) == 'p');
    mojo_list_append_kinded_int(s, 7);
    assert(mojo_list_get_kinds(s) && strcmp(mojo_list_get_kinds(s), "pppi") == 0);
    assert(mojo_list_slot_kind(s, 3) == 'i');
    mojo_list_append_double(s, 2.5);
    assert(mojo_list_get_kinds(s) && strcmp(mojo_list_get_kinds(s), "pppid") == 0);
    assert(mojo_list_slot_kind(s, 4) == 'd');
    assert(mojo_list_len(s) == 5);
    mojo_list_free(s);
    /* extend copies each slot under THAT slot's kind, not a blanket 'i'
     * (the pydiff ratchet's containers/07 failure). The old shape — every
     * slot through mojo_list_append_int, then the source's whole row laid
     * over the result in one bulk inherit — was wrong in both directions
     * once a plain append kept an existing row in step and an all-int list
     * recorded no row: a dst WITH a row got one 'i' byte per copied slot
     * AND the source's bytes on top (the row ran past the list, every
     * copied slot read 'i', a str slot printed its pointer decimal), and a
     * dst WITHOUT a row got the source's row verbatim, which describes only
     * the SOURCE's slots (`xs = [1]; xs.extend(["z"])` ended with the
     * 1-slot row "p" over 2 slots). */
    MojoList *d1 = mojo_list_new();
    mojo_list_append_int(d1, 1);                       /* no row: all int */
    MojoList *s1 = mojo_list_new();
    mojo_list_append_str(s1, "z");
    mojo_list_set_kinds(s1, "p");
    mojo_list_extend(d1, s1);
    assert(mojo_list_len(d1) == 2);
    assert(mojo_list_get_kinds(d1) && strcmp(mojo_list_get_kinds(d1), "ip") == 0);
    assert(mojo_list_slot_kind(d1, 0) == 'i' && mojo_list_slot_kind(d1, 1) == 'p');
    assert(mojo_list_get_int(d1, 0) == 1);
    mojo_list_free(s1);
    /* A dst that HAS a (shared, pool) row: the copied slots extend it one
     * byte each, the row ends at exactly the list's length, and the shared
     * buffer is copied before it is written. */
    MojoList *d2 = mojo_list_new();
    mojo_list_append_str(d2, "a");
    mojo_list_set_kinds(d2, "p");
    MojoList *s2 = mojo_list_new();
    mojo_list_append_int(s2, 3);
    mojo_list_append_str(s2, "b");
    mojo_list_set_kinds(s2, "ip");
    mojo_list_extend(d2, s2);
    assert(mojo_list_len(d2) == 3);
    assert(mojo_list_get_kinds(d2) && strcmp(mojo_list_get_kinds(d2), "pip") == 0);
    assert(mojo_list_slot_kind(d2, 0) == 'p' && mojo_list_slot_kind(d2, 1) == 'i'
           && mojo_list_slot_kind(d2, 2) == 'p');
    assert(mojo_list_get_int(d2, 1) == 3);
    mojo_list_free(s2);
    /* An int extend onto an int dst stays rowless: the all-int fast path,
     * no allocation — the "no row = all int" invariant survives extend. */
    uint64_t used_e = _reg_kinds.used;
    MojoList *d3 = mojo_list_new();
    mojo_list_append_int(d3, 1);
    MojoList *s3 = mojo_list_new();
    mojo_list_append_int(s3, 2);
    mojo_list_append_int(s3, 3);
    mojo_list_extend(d3, s3);
    assert(mojo_list_len(d3) == 3);
    assert(mojo_list_get_int(d3, 1) == 2 && mojo_list_get_int(d3, 2) == 3);
    assert(mojo_list_get_kinds(d3) == NULL);
    assert(_reg_kinds.used == used_e);
    mojo_list_free(s3);
    /* Self-extend still terminates and doubles, with and without a row. */
    MojoList *d4 = mojo_list_new();
    mojo_list_append_int(d4, 9);
    mojo_list_extend(d4, d4);
    assert(mojo_list_len(d4) == 2);
    assert(mojo_list_get_int(d4, 0) == 9 && mojo_list_get_int(d4, 1) == 9);
    assert(mojo_list_get_kinds(d4) == NULL);
    mojo_list_free(d4);
    MojoList *d5 = mojo_list_new();
    mojo_list_append_int(d5, 1);
    mojo_list_append_str(d5, "s");
    mojo_list_set_kinds(d5, "ip");
    mojo_list_extend(d5, d5);
    assert(mojo_list_len(d5) == 4);
    assert(mojo_list_get_kinds(d5) && strcmp(mojo_list_get_kinds(d5), "ipip") == 0);
    assert(mojo_list_slot_kind(d5, 2) == 'i' && mojo_list_slot_kind(d5, 3) == 'p');
    mojo_list_free(d5);
    /* An EMPTY extend describes nothing: the destination keeps exactly the
     * row it had (the old bulk inherit set the source's row over a dst that
     * copied no slots at all). */
    MojoList *d6 = mojo_list_new();
    mojo_list_append_str(d6, "q");
    mojo_list_set_kinds(d6, "p");
    MojoList *s6 = mojo_list_new();
    mojo_list_extend(d6, s6);
    assert(mojo_list_len(d6) == 1);
    assert(mojo_list_get_kinds(d6) && strcmp(mojo_list_get_kinds(d6), "p") == 0);
    mojo_list_free(s6);
    mojo_list_free(d6);
    /* ...and a dst with NO row stays rowless. */
    MojoList *d7 = mojo_list_new();
    mojo_list_append_int(d7, 4);
    MojoList *s7 = mojo_list_new();
    mojo_list_extend(d7, s7);
    assert(mojo_list_len(d7) == 1);
    assert(mojo_list_get_kinds(d7) == NULL);
    mojo_list_free(s7);
    mojo_list_free(d7);
    mojo_list_free(d3);
    mojo_list_free(d2);
    mojo_list_free(d1);
}

static void test_list_inline(void) {
    for (int n = 0; n <= 40; n++) {
        MojoList st; mojo_list_init(&st);
        MojoList *hp = mojo_list_new();
        assert(st.data == st.inl && st.cap == MOJO_LIST_INLINE);
        assert(mojo_is_registered_list((int64_t)(intptr_t)&st));
        for (int i = 0; i < n; i++) { mojo_list_append_int(&st, i * 7); mojo_list_append_int(hp, i * 7); }
        assert(st.len == n && hp->len == n);
        assert((st.data == st.inl) == (n <= MOJO_LIST_INLINE));
        for (int i = 0; i < n; i++) { assert(st.data[i] == i * 7); assert(hp->data[i] == i * 7); }
        mojo_list_destroy(&st);
        assert(!mojo_is_registered_list((int64_t)(intptr_t)&st));
        mojo_list_free(hp);
        mojo_list_init(&st);              /* the same storage re-init'd, as a loop does */
        assert(st.len == 0 && st.data == st.inl);
        mojo_list_destroy(&st);
    }
}

static void test_dict_and_itoa(void) {
    /* itoa against snprintf at every boundary. A KEPT decimal (mojo_str_from_int)
     * is an ordinary malloc'd string; the TRANSIENT one (mojo_cstr_or_int_str)
     * is a pool block and is the only thing mojo_cstr_or_int_release accepts.
     *
     * Every entry in `vals[]` is an INTEGER, so `mojo_cstr_or_int_str` renders
     * its decimal for ALL of them -- including the ones in the old [2GiB, 2^47)
     * pointer-shaped window (2^32, INT64_MAX). Before the predicate was made
     * sound (a live heap allocation or a registered string, not the range alone),
     * an in-window value came back as the borrowed address itself, and
     * `strcmp(t, "4294967296")` on that return dereferenced the integer 4294967296
     * as a `char *` and segfaulted; the group then pinned that segfault contract
     * (`t == v`) rather than the answer it should have. The sound predicate now
     * answers "integer" for a bare in-window word, so `t` is its decimal, pooled,
     * like every other integer -- which is what the assertion below checks, and
     * which is the same fact the `boxedstr` group checks end to end. (This
     * harness ran with `-DNDEBUG` for its whole life — see `_flags` — so these
     * `strcmp`s were never executed and the segfault below them was never
     * reached.) */
    int64_t vals[] = {0,1,-1,9,10,-10,99,100,12345,-98765,2147483647LL,-2147483648LL,4294967296LL,
                      9223372036854775807LL, (int64_t)(-9223372036854775807LL-1)};
    for (unsigned i = 0; i < sizeof vals / sizeof *vals; i++) {
        char ref[32]; snprintf(ref, sizeof ref, "%lld", (long long)vals[i]);
        char *kept = mojo_str_from_int(vals[i]); assert(strcmp(kept, ref) == 0); free(kept);
        char *t = mojo_cstr_or_int_str(vals[i]);
        /* Every entry here is an INTEGER, so the sound predicate renders its
         * decimal whether or not it sits in the old [2GiB, 2^47) pointer-shaped
         * window -- the in-window values used to come back as the borrowed
         * address itself (the segfault contract); they are now their decimal,
         * pooled, like every other out-of-window integer. */
        assert(strcmp(t, ref) == 0);
        mojo_cstr_or_int_release(vals[i], t);
    }
    /* below the window's floor, and outside it, both spell a decimal */
    for (int64_t v = 0; v < 65536; v += 4093) {
        char ref[32]; snprintf(ref, sizeof ref, "%lld", (long long)v);
        char *t = mojo_cstr_or_int_str(v); assert(strcmp(t, ref) == 0);
        mojo_cstr_or_int_release(v, t);
    }
    /* above its ceiling, likewise. Doubling UP from the boundary, because
     * walking down from it walks straight back into the window these values
     * are excluded from (2^45 is inside [2^31, 2^47)). */
    for (int64_t v = (int64_t)0x0000800000000000ULL; v > 0 && v <= (int64_t)0x4000000000000000LL; v *= 2) {
        char ref[32]; snprintf(ref, sizeof ref, "%lld", (long long)v);
        char *t = mojo_cstr_or_int_str(v); assert(strcmp(t, ref) == 0);
        mojo_cstr_or_int_release(v, t);
    }
    /* a released transient block is the next one handed out */
    char *a = mojo_cstr_or_int_str(42); mojo_cstr_or_int_release(42, a);
    char *b = mojo_cstr_or_int_str(-7); assert(b == a && strcmp(b, "-7") == 0); mojo_cstr_or_int_release(-7, b);
    /* a kept decimal never enters the pool: it is not the block just released */
    char *kept2 = mojo_str_from_int(5); assert(kept2 != a); assert(strcmp(kept2, "5") == 0); free(kept2);
    /* a borrowed boxed string is returned unchanged and never pooled. It is a
     * non-heap buffer (stack), so it is registered the way a codegen literal is,
     * which is the only way the sound predicate can tell it from a bare int. */
    char lit[] = "abc";
    mojo_str_register(lit);
    char *same = mojo_cstr_or_int_str((int64_t)(intptr_t)lit); assert(same == lit);
    mojo_cstr_or_int_release((int64_t)(intptr_t)lit, same);
    char *c = mojo_cstr_or_int_str(1); assert(c != lit); mojo_cstr_or_int_release(1, c);
    /* many keys across several resizes: all present, absent stays absent, insertion order kept */
    MojoDict *d = mojo_dict_new();
    for (int i = 0; i < 5000; i++) { char *k = mojo_cstr_or_int_str(i); mojo_dict_set_int(d, k, i * 3); mojo_cstr_or_int_release(i, k); }
    assert(d->used == 5000);
    for (int i = 0; i < 5000; i++) { char *k = mojo_cstr_or_int_str(i); assert(mojo_dict_contains(d, k)); assert(mojo_dict_get_int(d, k) == i * 3); mojo_cstr_or_int_release(i, k); }
    char *k = mojo_cstr_or_int_str(5001); assert(!mojo_dict_contains(d, k)); mojo_cstr_or_int_release(5001, k);
    MojoList *keys = mojo_dict_keys(d); assert(keys->len == 5000);
    /* The keys here were the TRANSIENT blocks `mojo_cstr_or_int_str` produced,
     * so they are INTEGER-domain slots, and `mojo_dict_keys` hands back each
     * key OBJECT (CPython's contract, see its own comment) -- an int, not its
     * decimal text. Reading one as a string was the stale expectation. */
    for (int i = 0; i < 5000; i++) assert(mojo_list_get_int(keys, i) == i);
    mojo_list_free(keys);
    mojo_dict_free(d);
}

static void test_dict_int_keys(void) {
    /* Which strings are canonical integers (and so live in integer slots). */
    struct { const char *s; int ok; long long v; } tab[] = {
        {"0",1,0},{"5",1,5},{"-12",1,-12},{"9223372036854775807",1,9223372036854775807LL},
        {"-9223372036854775808",1,(long long)(-9223372036854775807LL-1)},
        {"05",0,0},{"+5",0,0},{"-0",0,0},{"",0,0},{"-",0,0},{"5a",0,0},{" 5",0,0},{"5 ",0,0},
        {"9223372036854775808",0,0},{"-9223372036854775809",0,0},{"12345678901234567890",0,0},
        {"00",0,0},{"1.5",0,0},{"0x10",0,0},
    };
    for (unsigned i = 0; i < sizeof tab / sizeof *tab; i++) {
        int64_t v = 0; int ok = _canon_int(tab[i].s, &v);
        assert(ok == tab[i].ok);
        if (ok) assert(v == tab[i].v);
    }
    /* A key's DOMAIN comes from its ORIGIN (`e759e197e`/`9cb78ab7e`, Python's
     * `5 != "5"` rule): an INT key lives in the integer domain, a plain string
     * literal is its own entry even when its text is a decimal, and the two
     * spellings that ARE the integer domain -- `_kw` with a word, and the
     * transient decimal block `mojo_cstr_or_int_str` produced (what the codegen
     * hands over for a non-literal integer index) -- address one entry. */
    MojoDict *d = mojo_dict_new();
    mojo_dict_set_int_kw(d, 5, 50);
    assert(d->used == 1 && mojo_dict_get_int_kw(d, 5) == 50 && mojo_dict_contains_kw(d, 5));
    assert(!mojo_dict_contains(d, "5"));                 /* a literal is the str domain */
    char *ib5 = mojo_cstr_or_int_str(5);                 /* the integer-origin spelling */
    assert(mojo_dict_get_int(d, ib5) == 50 && mojo_dict_contains(d, ib5));
    mojo_dict_set_int(d, ib5, 51);                       /* overwrites that ONE slot */
    mojo_cstr_or_int_release(5, ib5);
    assert(d->used == 1 && mojo_dict_get_int_kw(d, 5) == 51);
    mojo_dict_set_int(d, "5", 55);                       /* the str "5", beside the int */
    assert(d->used == 2 && mojo_dict_get_int(d, "5") == 55 && mojo_dict_get_int_kw(d, 5) == 51);
    /* a str key stays a str key even when it spells a canonical integer */
    mojo_dict_set_int(d, "7", 70);
    assert(d->used == 3 && mojo_dict_get_int(d, "7") == 70 && !mojo_dict_contains_kw(d, 7));
    char *ib7 = mojo_cstr_or_int_str(7);
    assert(!mojo_dict_contains(d, ib7));                 /* the INT slot 7 is empty */
    mojo_cstr_or_int_release(7, ib7);
    /* strings that merely LOOK numeric are their own str keys */
    mojo_dict_set_int(d, "007", 1); mojo_dict_set_int(d, "+7", 2); mojo_dict_set_int(d, "-0", 3);
    assert(d->used == 6);
    assert(mojo_dict_get_int(d, "007") == 1 && mojo_dict_get_int(d, "+7") == 2 && mojo_dict_get_int(d, "-0") == 3);
    assert(!mojo_dict_contains_kw(d, 0) && !mojo_dict_contains_kw(d, 6) && !mojo_dict_contains_kw(d, -7));
    /* a boxed string word goes to the string path. A non-heap buffer (a static
     * array), registered like a codegen literal so the sound predicate routes it
     * to the string path rather than keying it by the decimal of its address. */
    static char abc[] = "abc";
    mojo_str_register(abc);
    mojo_dict_set_int_kw(d, (int64_t)(intptr_t)abc, 99);
    assert(mojo_dict_get_int(d, "abc") == 99 && mojo_dict_get_int_kw(d, (int64_t)(intptr_t)abc) == 99);
    assert(d->used == 7);
    /* bytes keys stay their own domain even when their bytes spell an integer */
    MojoBytes *b5 = mojo_bytes_from_cstr("5");
    mojo_dict_set_bytes_int(d, b5, 555);
    assert(mojo_dict_get_bytes_int(d, b5) == 555 && mojo_dict_get_int_kw(d, 5) == 51);
    assert(d->used == 8);
    /* iteration: an INTEGER slot comes back as the integer OBJECT, a str key as
     * its text, and a BYTES key as its `MojoBytes` OBJECT under kind 's' — the
     * views yield key OBJECTS (CPython prints `[b'5']` where the text spelling
     * said `['5']`; the codegen records the per-slot kinds row so a reader
     * types the slot). */
    MojoList *keys = mojo_dict_keys(d);
    assert(keys->len == 8);
    assert(mojo_list_get_int(keys, 0) == 5);                       /* the int key */
    assert(strcmp(mojo_list_get_str(keys, 1), "5") == 0);
    assert(strcmp(mojo_list_get_str(keys, 2), "7") == 0);
    assert(strcmp(mojo_list_get_str(keys, 3), "007") == 0);
    assert(strcmp(mojo_list_get_str(keys, 4), "+7") == 0);
    assert(strcmp(mojo_list_get_str(keys, 5), "-0") == 0);
    assert(strcmp(mojo_list_get_str(keys, 6), "abc") == 0);
    assert(mojo_list_slot_kind(keys, 7) == MOJO_KIND_BYTES);
    {   /* the SAME `MojoBytes` object the store was given (shared, never copied:
         * bytes are immutable and this runtime has no `mojo_bytes_free`) */
        MojoBytes *kb = (MojoBytes *)(intptr_t)mojo_list_get_int(keys, 7);
        assert(kb == b5 && mojo_bytes_len(kb) == 1 && mojo_bytes_get(kb, 0) == '5');
        int64_t *o7 = mojo_dict_order_indices(d);
        char *kr = mojo_dict_slot_key_repr(d, o7[7]);
        assert(strcmp(kr, "b'5'") == 0);
        free(kr); free(o7);
    }
    mojo_list_free(keys);
    /* pop each domain by its OWN spelling; the rest survive, order kept. */
    assert(mojo_dict_pop_int_kw(d, 5, 0) == 51 && !mojo_dict_contains_kw(d, 5));
    assert(mojo_dict_get_int(d, "5") == 55 && d->used == 7);
    assert(mojo_dict_pop_int(d, "7", 0) == 70 && !mojo_dict_contains(d, "7"));
    assert(mojo_dict_pop_int_kw(d, 12345, -1) == -1);       /* absent: the DEFAULT, not 0 */
    assert(mojo_dict_get_int(d, "007") == 1 && mojo_dict_get_bytes_int(d, b5) == 555 && d->used == 6);
    assert(mojo_dict_pop_int(d, "007", 0) == 1 && d->used == 5);
    assert(mojo_dict_pop_int(d, "+7", 0) == 2 && mojo_dict_pop_int(d, "-0", 0) == 3 && d->used == 3);
    assert(mojo_dict_get_int(d, "abc") == 99 && mojo_dict_get_int(d, "5") == 55
           && mojo_dict_get_bytes_int(d, b5) == 555);
    mojo_dict_free(d);

    /* against a reference model: set/get/contains/pop/setdefault, negatives and extremes */
    enum { M = 3000 };
    static int64_t val[M]; static int present[M];
    int64_t keyv[M];
    /* `(i+1)`, not `i`: with `i` the i%7==0 arm computed -0*1000003 == 0 for
     * i==0, which is ALSO keyv[3] below, so two indices shared one dict key.
     * The model tracks presence per INDEX and the dict keys by VALUE, so the
     * two silently desynchronised and the comparison failed at round 752 with a
     * `contains(0)` disagreement that had nothing to do with the dict. Never
     * checked before 2026-09-30 (the asserts were compiled out; see _flags). */
    for (int i = 0; i < M; i++) keyv[i] = (i % 7 == 0) ? -((int64_t)i + 1) * 1000003
                                       : (i % 11 == 0) ? (int64_t)i * 4294967311LL : (int64_t)i;
    keyv[1] = INT64_MAX; keyv[2] = INT64_MIN + 1; keyv[3] = 0;
    /* the word test: keys that look like pointers would be read as strings, so keep them out of
     * the [2^31, 2^47) window the boxed-string test claims (a documented, pre-existing limit,
     * reported by name as the `boxedstr` group rather than worked around in silence) */
    for (int i = 0; i < M; i++) {
        uint64_t u = (uint64_t)keyv[i];
        if (u >= 0x80000000ULL && u < 0x0000800000000000ULL) keyv[i] = -(int64_t)i - 1;
    }
    /* The model indexes val[]/present[] by index and the dict keys by value, so
     * the key set MUST be injective — and it was not: `i % 7 == 0` gave index 0
     * the key 0, which `keyv[3] = 0` also claims, so the two positions shared
     * one entry and the model reported a phantom key at round 752 of 400,000
     * (`contains(0)` true where the model said absent). Asserted here rather
     * than fixed quietly, because a model with duplicate keys is wrong in a
     * way that reads as a runtime bug. */
    for (int i = 0; i < M; i++)
        for (int j = i + 1; j < M; j++)
            assert(keyv[i] != keyv[j]);
    srand(777);
    MojoDict *m = mojo_dict_new();
    for (int round = 0; round < 400000; round++) {
        int i = rand() % M; int op = rand() % 5;
        if (op == 0) { mojo_dict_set_int_kw(m, keyv[i], round); val[i] = round; present[i] = 1; }
        else if (op == 1) { int64_t r = mojo_dict_pop_int_kw(m, keyv[i], 0); assert(r == (present[i] ? val[i] : 0)); present[i] = 0; }
        else if (op == 2) { assert(mojo_dict_contains_kw(m, keyv[i]) == present[i]); }
        else if (op == 3) { int64_t r = mojo_dict_setdefault_int_kw(m, keyv[i], 42);
                            if (!present[i]) { val[i] = 42; present[i] = 1; assert(r == 42); } else assert(r == val[i]); }
        else { assert(mojo_dict_get_int_kw(m, keyv[i]) == (present[i] ? val[i] : 0)); }
    }
    int64_t live = 0;
    for (int i = 0; i < M; i++) { assert(mojo_dict_contains_kw(m, keyv[i]) == present[i]); live += present[i]; }
    assert(m->used == live);
    mojo_dict_free(m);
}

/* A collection FORCED at the allocating step inside the dict's own remove path.
 *
 * The GC's conservative root scanner reads every word of a root range by
 * design, including the words AddressSanitizer poisons on the machine stack
 * (redzones, alloca guards). Those reads are the mechanism, not a defect, so
 * `_gc_scan_range` opts out of instrumentation with `_GC_SCANNER`. Losing that
 * attribute is invisible to the -O0/-O2 variants: it only shows when a
 * collection runs inside an allocating call, and under the default 1 MB
 * threshold that is a matter of how big the heap happens to get. So the case
 * forces the collection instead of inheriting one, and it forces it at
 * `mojo_dict_pop_int_kw`, the allocating call `_dict_remove_slot` makes.
 * Measured with the attribute removed: the ASan variant aborts here
 * (stack-buffer-underflow in `_gc_scan_range`, from `_gc_mark_roots` <-
 * `_gc_collect` <- `_gc_before_alloc` <- `_dict_remove_slot` <-
 * `mojo_dict_pop_int_kw`) while -O0/-O2 stay green.
 */
static void test_gc_collect_during_dict_pop(void) {
    enum { G = 256 };
    MojoDict *d = mojo_dict_new();
    for (int i = 0; i < G; i++) mojo_dict_set_int_kw(d, i, i * 3 + 1);
    assert(d->used == G);
    /* The collect runs with the dict, its table and the loop's key passages
     * live at once: the roots a conservative scan has to find in this frame. */
    for (int i = 0; i < 64; i++) {
        assert(mojo_dict_pop_int_kw(d, i, 0) == i * 3 + 1);
        mojo_gc_collect_now();
        assert(d->used == G - i - 1);
        assert(mojo_dict_contains_kw(d, i) == 0);
        assert(mojo_dict_get_int_kw(d, i + 1) == (i + 1) * 3 + 1);
    }
    mojo_dict_free(d);
}

static void test_dict_set_inline(void) {
    /* A stack MojoDict keeps its first table inside the struct and, with integer keys, allocates
     * nothing: no table, no key strings (the decimal is built only when read). */
    MojoDict d; mojo_dict_init(&d);
    assert(d.slots == d.inl && d.cap == MOJO_DICT_INLINE);
    for (int i = 0; i < 4; i++) mojo_dict_set_int_kw(&d, 100 + i, i);
    assert(d.slots == d.inl && d.used == 4);
    for (int i = 0; i < MOJO_DICT_INLINE; i++) assert(d.slots[i].key == NULL || d.slots[i].key == _ikey_lazy);
    /* reading keys as text materializes them, once, and they are then owned by the slot */
    MojoList *ks = mojo_dict_keys(&d);
    /* integer slots come back as the integer OBJECT (`mojo_dict_keys`), not text */
    assert(ks->len == 4 && mojo_list_get_int(ks, 0) == 100 && mojo_list_get_int(ks, 3) == 103);
    mojo_list_free(ks);
    char *k0 = mojo_dict_slot_key(&d, 0); (void)k0;
    /* pop inside the inline table keeps the survivors and their order, and stays inline */
    assert(mojo_dict_pop_int_kw(&d, 101, 0) == 1 && d.used == 3 && d.slots == d.inl);
    assert(mojo_dict_get_int_kw(&d, 100) == 0 && mojo_dict_get_int_kw(&d, 102) == 2 && mojo_dict_get_int_kw(&d, 103) == 3);
    /* a copy and an update read integer slots without text */
    MojoDict *cp = mojo_dict_copy(&d);
    assert(cp->used == 3 && mojo_dict_get_int_kw(cp, 102) == 2 && mojo_dict_contains_kw(cp, 103));
    /* the fifth key crosses the half-full mark: the table moves to the heap, entries intact */
    for (int i = 0; i < 6; i++) mojo_dict_set_int_kw(&d, 200 + i, i);
    assert(d.slots != d.inl && d.used == 9);
    for (int i = 0; i < 6; i++) assert(mojo_dict_get_int_kw(&d, 200 + i) == i);
    assert(mojo_dict_get_int_kw(&d, 100) == 0 && mojo_dict_get_int_kw(&d, 103) == 3);
    /* iteration hands back integers and their pairs */
    MojoDictIter *it = mojo_dict_iter_new(&d); int64_t sum = 0;
    while (mojo_dict_iter_next(it)) sum += mojo_dict_iter_key_int(it);
    mojo_dict_iter_free(it);
    assert(sum == 100 + 102 + 103 + 200 + 201 + 202 + 203 + 204 + 205);
    MojoList *pairs = mojo_dict_items_int(&d); assert(pairs->len == 9);
    MojoList *p0 = (MojoList *)(intptr_t)mojo_list_get_int(pairs, 0);
    assert(mojo_list_get_int(p0, 0) == 100 && mojo_list_get_int(p0, 1) == 0);
    mojo_list_free(pairs);
    mojo_dict_destroy(&d);
    mojo_dict_free(cp);
    /* string keys in an inline table, cleared and reused; a heap dict cleared after growth */
    for (int round = 0; round < 3; round++) {
        MojoDict e; mojo_dict_init(&e);
        mojo_dict_set_int(&e, "a", 1); mojo_dict_set_int(&e, "b", 2); mojo_dict_set_int(&e, "7", 3);
        /* "7" is a str literal, so it is the str key "7" -- not int 7 */
        assert(e.slots == e.inl && mojo_dict_get_int(&e, "b") == 2 && mojo_dict_get_int(&e, "7") == 3
               && !mojo_dict_contains_kw(&e, 7));
        assert(mojo_dict_pop_int(&e, "a", 0) == 1 && mojo_dict_pop_int(&e, "7", 0) == 3 && mojo_dict_get_int(&e, "b") == 2);
        mojo_dict_clear(&e); assert(e.used == 0 && !mojo_dict_contains(&e, "b"));
        mojo_dict_set_int(&e, "c", 4); assert(mojo_dict_get_int(&e, "c") == 4);
        mojo_dict_destroy(&e);
    }
    /* the same for a set: ints and strings across the inline boundary, popped, grown, destroyed */
    MojoSet st; mojo_set_init(&st);
    assert(st.slots == st.inl && st.cap == MOJO_SET_INLINE);
    for (int i = 0; i < 4; i++) mojo_set_add_int(&st, i * 10);
    assert(st.slots == st.inl && st.used == 4);
    mojo_set_add_str(&st, "x"); mojo_set_add_str(&st, "y");
    for (int i = 4; i < 40; i++) mojo_set_add_int(&st, i * 10);
    assert(st.slots != st.inl && st.used == 42);
    for (int i = 0; i < 40; i++) assert(mojo_set_contains_int(&st, i * 10));
    assert(mojo_set_contains_str(&st, "x") && mojo_set_contains_str(&st, "y") && !mojo_set_contains_int(&st, 5));
    mojo_set_destroy(&st);
    for (int round = 0; round < 3; round++) {
        MojoSet t; mojo_set_init(&t);
        mojo_set_add_int(&t, 1); mojo_set_add_int(&t, 2);
        assert(t.slots == t.inl && mojo_set_contains_int(&t, 2));
        mojo_set_destroy(&t);
    }
}

/* The set round-trip the 24 B slot needs: ONE set, BOTH member kinds plus a
 * TUPLE, built across the inline->heap boundary and several resizes, then
 * checked for membership AND insertion order. Insertion order is the part a
 * slot-layout change breaks silently: `seq` is what mojo_set_order_indices
 * sorts by and _set_grow's replay must carry it across every rehash, and a
 * tuple's slot is the one shape that holds `val_i` AND `val_s` at once (the
 * content key beside the word) — the shape a val union would have destroyed,
 * which is why the two are separate fields and this checks the word back. */
static void test_set_order_roundtrip(void) {
    /* 20 ints and 20 strings, interleaved: position p even is ints[p/2], odd
     * is strs[p/2]; the tuple goes in last (position 40). The inline table is
     * 8 slots and grows at half full, so the 5th insert leaves the struct and
     * the table resizes 8->16->32->64->128 mid-build: every entry is replayed
     * at least once with its seq and both value fields intact. */
    MojoSet s; mojo_set_init(&s);
    char *strs[20];
    for (int i = 0; i < 20; i++) {
        char buf[16]; snprintf(buf, sizeof buf, "s%d", i);
        strs[i] = strdup(buf);
        mojo_set_add_int(&s, i * 2);
        mojo_set_add_str(&s, strs[i]);
    }
    /* A tuple member: a registered list word, keyed by CONTENT. Two
     * separately-built equal tuples are one element. */
    MojoList *ta = mojo_list_new();
    char *tsa = strdup("x");
    mojo_list_append_str(ta, tsa);
    mojo_list_append_int(ta, 1);
    mojo_mark_as_tuple(ta);
    int64_t wa = (int64_t)(intptr_t)ta;
    mojo_set_add_int(&s, wa);
    assert(s.used == 41 && s.slots != s.inl && s.cap > MOJO_SET_INLINE);
    /* membership, each kind through its own view */
    for (int i = 0; i < 20; i++) {
        assert(mojo_set_contains_int(&s, i * 2));
        assert(mojo_set_contains_str(&s, strs[i]));
    }
    assert(!mojo_set_contains_int(&s, 1) && !mojo_set_contains_str(&s, "s20"));
    MojoList *tb = mojo_list_new();
    char *tsb = strdup("x");
    mojo_list_append_str(tb, tsb);
    mojo_list_append_int(tb, 1);
    mojo_mark_as_tuple(tb);
    /* equal content, different address: the probe matches by the stored key */
    assert(mojo_set_contains_int(&s, (int64_t)(intptr_t)tb));
    mojo_list_free(tb); free(tsb);
    /* insertion order across the whole build, through every replay */
    int64_t *order = mojo_set_order_indices(&s);
    assert(order != NULL);
    for (int p = 0; p < 41; p++) {
        _SetSlot *sl = &s.slots[order[p]];
        if (p == 40) {
            assert(sl->tag == 0 && sl->val_i == wa);
        } else if (p % 2 == 0) {
            assert(sl->tag == 0 && sl->val_i == (int64_t)(p / 2) * 2);
        } else {
            char want[16]; snprintf(want, sizeof want, "s%d", p / 2);
            assert(sl->tag == 1 && strcmp(sl->val_s, want) == 0);
        }
    }
    free(order);
    /* backward-shift deletion keeps the rest's order: remove one int and one
     * string (both the i==3 pair) and the remaining 39 stay in their relative
     * insertion order — the erase moves whole slots, so this also pins that a
     * moved slot carries its seq and both value fields with it. */
    mojo_set_discard_int(&s, 6);
    mojo_set_discard_str(&s, "s3");
    assert(s.used == 39);
    order = mojo_set_order_indices(&s);
    int p = 0;
    for (int i = 0; i < 20; i++) {
        if (i == 3) continue;
        assert(s.slots[order[p]].tag == 0 && s.slots[order[p]].val_i == (int64_t)i * 2); p++;
        assert(s.slots[order[p]].tag == 1 && strcmp(s.slots[order[p]].val_s, strs[i]) == 0); p++;
    }
    assert(s.slots[order[p]].tag == 0 && s.slots[order[p]].val_i == wa); p++;
    assert(p == 39);
    free(order);
    mojo_set_destroy(&s);
    /* ASan's exit leak check: every allocation this group made is released —
     * the set's own copies die with it, the originals and the tuple here. */
    for (int i = 0; i < 20; i++) free(strs[i]);
    mojo_list_free(ta); free(tsa);
}

static void test_dict_float_keys(void) {
    /* The OTHER producer into the transient pool. `mojo_str_from_double`
     * renders a float dict key and hands back a `_INT_STR_BLOCK`-sized block;
     * `mojo_cstr_or_int_release` is what returns it. The pool keeps its free
     * list link in a block's first 8 bytes and hands blocks out with no size of
     * its own, so these two MUST agree on one size -- which is the invariant
     * this exists to pin. It was broken for real: with `_INT_STR_BLOCK` at 24
     * the widest `%.17g` spelling ("-1.2345678901234567e-308", 24 chars + NUL)
     * did not fit, and because the render is a bounded `snprintf` it did not
     * crash -- it TRUNCATED, so such a float became a key no other spelling of
     * that float could find. */
    assert(_INT_STR_BLOCK >= 32);

    /* The spelling IS the key, so pin it: `%.17g`, plus the ".0" that
     * Python's str(float) keeps for a whole number. Every entry is chosen to
     * exercise one arm of that rule; `ref` is computed the same way, so this
     * checks the runtime's rule against itself at the widths, and the two
     * explicit strcmp()s below check the rule itself. */
    double vs[] = {0.0, -0.0, 1.0, -1.0, 0.5, 3.5, 1.0/3.0, 2.0/3.0,
                   123456.789, 123456789.0, 1234567890123456.0, 1e16, 1e17,
                   1e-4, 1e-5, 1e-300, 1e308,
                   -1.2345678901234567e-308,   /* 24 chars: the widest */
                   1.7976931348623157e308,      /* DBL_MAX, 23 chars */
                   2.2250738585072014e-308,     /* DBL_MIN, 23 chars */
                   4.9406564584124654e-324,     /* smallest subnormal */
                   9007199254740992.0};         /* 2^53: 16 chars, no dot */
    for (unsigned i = 0; i < sizeof vs / sizeof *vs; i++) {
        char ref[64];
        snprintf(ref, sizeof ref, "%.17g", vs[i]);
        size_t rn = strlen(ref);
        if (rn && !strpbrk(ref, ".eEnN")) { ref[rn] = '.'; ref[rn+1] = '0'; ref[rn+2] = 0; }
        char *k = mojo_str_from_double(vs[i]);
        assert(k != NULL);
        /* No truncation: the rendered text must be the FULL spelling. This is
         * the assertion that failed at 24 bytes. */
        assert(strcmp(k, ref) == 0);
        assert(strlen(k) + 1 <= _INT_STR_BLOCK);
        /* and it fits the block the pool will hand out, unwritten-past */
        memset(k + strlen(k) + 1, 0, _INT_STR_BLOCK - strlen(k) - 1);
        mojo_cstr_or_int_release(0, k);   /* orig=0: always released, as codegen records it */
    }
    /* the rule itself, spelled out */
    { char *k = mojo_str_from_double(1.0);   assert(strcmp(k, "1.0") == 0); mojo_cstr_or_int_release(0, k); }
    { char *k = mojo_str_from_double(0.5);   assert(strcmp(k, "0.5") == 0); mojo_cstr_or_int_release(0, k); }
    { char *k = mojo_str_from_double(1.0/3.0);
      assert(strcmp(k, "0.33333333333333331") == 0); mojo_cstr_or_int_release(0, k); }
    { char *k = mojo_str_from_double(-1.2345678901234567e-308);
      assert(strlen(k) == 24); assert(strcmp(k, "-1.2345678901234567e-308") == 0);
      mojo_cstr_or_int_release(0, k); }
    /* signed zero stays a DISTINCT key: numerically -0.0 == 0.0, so if the two
     * spellings collided, the two inserts would share a slot. */
    { char *z = mojo_str_from_double(0.0), *nz = mojo_str_from_double(-0.0);
      assert(strcmp(z, "0.0") == 0 && strcmp(nz, "-0.0") == 0 && strcmp(z, nz) != 0);
      mojo_cstr_or_int_release(0, z); mojo_cstr_or_int_release(0, nz); }

    /* The pool hands the released key back: a float-keyed access in a loop must
     * reuse one block, not malloc per access. This also pins that the block the
     * pool returns is still `_INT_STR_BLOCK` bytes -- under ASan a producer that
     * released a smaller block would be caught on the full-width write below. */
    char *first = mojo_str_from_double(0.5); mojo_cstr_or_int_release(0, first);
    for (int i = 0; i < 64; i++) {
        char *k = mojo_str_from_double(0.25 + (double)i);
        assert(k == first);
        memset(k, 'x', _INT_STR_BLOCK);          /* full-width: overrun if undersized */
        k[0] = '0'; k[1] = '.'; k[2] = '2'; k[3] = 0;
        mojo_cstr_or_int_release(0, k);
    }
    assert(_int_str_pool == first);

    /* End to end, through the dict the way the emitted code does: render the
     * key, use it once, release it. Every float must be findable by its own
     * spelling and must not be findable by any other's. */
    MojoDict *d = mojo_dict_new();
    double keys[] = {0.0, -0.0, 1.0, 0.5, 1.0/3.0, -1.2345678901234567e-308,
                     4.9406564584124654e-324, 1.7976931348623157e308};
    for (unsigned i = 0; i < sizeof keys / sizeof *keys; i++) {
        char *k = mojo_str_from_double(keys[i]);
        mojo_dict_set_int(d, k, (int64_t)i + 100);
        mojo_cstr_or_int_release(0, k);
    }
    for (unsigned i = 0; i < sizeof keys / sizeof *keys; i++) {
        char *k = mojo_str_from_double(keys[i]);
        assert(mojo_dict_get_int(d, k) == (int64_t)i + 100);
        mojo_cstr_or_int_release(0, k);
    }
    for (unsigned i = 0; i < sizeof keys / sizeof *keys; i++) {
        for (unsigned j = 0; j < sizeof keys / sizeof *keys; j++) {
            if (i == j) continue;
            char *k = mojo_str_from_double(keys[i]);
            assert(mojo_dict_get_int(d, k) != (int64_t)j + 100);
            mojo_cstr_or_int_release(0, k);
        }
    }
    /* an absent float is absent, and asking costs nothing but a pooled block */
    { char *k = mojo_str_from_double(12345.6789);
      assert(!mojo_dict_contains(d, k)); mojo_cstr_or_int_release(0, k); }
    mojo_dict_free(d);
    /* inf/nan spell like Python's and are not truncated either */
    { char *k = mojo_str_from_double(INFINITY);  assert(strcmp(k, "inf") == 0); mojo_cstr_or_int_release(0, k); }
    { char *k = mojo_str_from_double(-INFINITY); assert(strcmp(k, "-inf") == 0); mojo_cstr_or_int_release(0, k); }
    { char *k = mojo_str_from_double(NAN);       assert(strcmp(k, "nan") == 0); mojo_cstr_or_int_release(0, k); }
}

/* run as `--group boxedstr`, registered as `ptrreg-boxed-str`. Asserts the
 * behaviour the predicate had to earn: an int64_t in the [2^31, 2^47)
 * pointer-shaped window that is not a real pointer is rendered as its decimal,
 * not dereferenced. Before `mojo_boxed_is_str` was made sound (a live heap
 * allocation or a registered string, not the range alone) it accepted the whole
 * window on shape alone, so 2^32 read as a char* and `mojo_cstr_or_int_str`
 * handed it straight to strcmp -- a segfault, measured at -O0, -O2 and under
 * ASan. The discriminator is now positive membership: a bare integer in the
 * window is neither a live allocation nor registered, so it is answered
 * "integer". See the `_reg_str`/`mojo_boxed_is_str` comments in fire_runtime.c. */
static void test_boxed_str_discrimination(void) {
    /* every one of these is an ordinary integer a program may use as a key */
    int64_t big[] = {2147483648LL, 3000000000LL, 4294967296LL,
                     1099511627776LL, 70368744177664LL};
    for (unsigned i = 0; i < sizeof big / sizeof *big; i++) {
        char ref[32]; snprintf(ref, sizeof ref, "%lld", (long long)big[i]);
        /* NOT a string: must be its decimal, and must be pool-backed */
        assert(mojo_boxed_is_str(big[i]) == 0);
        char *t = mojo_cstr_or_int_str(big[i]);
        assert(strcmp(t, ref) == 0);
        mojo_cstr_or_int_release(big[i], t);
        /* and through a real dict, both directions */
        MojoDict *d = mojo_dict_new();
        char *k = mojo_cstr_or_int_str(big[i]);
        mojo_dict_set_int(d, k, 7);
        mojo_cstr_or_int_release(big[i], k);
        char *k2 = mojo_cstr_or_int_str(big[i]);
        assert(mojo_dict_get_int(d, k2) == 7);
        mojo_cstr_or_int_release(big[i], k2);
        mojo_dict_free(d);
    }
}

/* Regression: `acc + n` raised a spurious "unsupported operand type(s) for +:
 * 'int' and 'int'" once a running sum entered a loaded image's address span
 * (the test binary's own read-only data). A plain integer there was classified
 * as a string, because the predicate once accepted any address inside an
 * image. The predicate must answer "integer" for it, and the arithmetic
 * TypeError must name a text operand 'str', not 'int'. */
static void test_image_span_integer_is_not_string(void) {
    static const char unregistered[] = "unregistered rodata literal";
    int64_t as_int = (int64_t)(intptr_t)unregistered;   /* a bare int in the image */
    assert(mojo_boxed_is_str(as_int) == 0);
    assert(mojo_word_is_text(as_int) == 0);
    /* the arithmetic must treat it as an integer: the sum is the plain add */
    assert(mojo_add_words(as_int, 1) == as_int + 1);
    /* and a real string word names as 'str' in the TypeError text */
    char *h = strdup("x");
    assert(strcmp(_mojo_arith_type_error_msg("+", (int64_t)(intptr_t)h, 1),
                  "unsupported operand type(s) for +: 'str' and 'int'") == 0);
    free(h);
}

/* Regression: `mojo_is_tuple` dereferenced its argument's flags word
 * unconditionally, so a word that is not a list allocation at all -- a
 * small integer (an AST node's line number, as `_fwl_collect`'s generic
 * field walk recurses over in the self-hosted compiler), a string
 * literal, a short heap string -- segfaulted (`addr=0xc1`) instead of
 * answering 0. Compiled `isinstance(x, (list, tuple))` evaluates this
 * predicate on every word, so it must be total: answer 0 for anything
 * that is not a live MojoList-sized allocation, and keep answering
 * correctly for real lists and tuples. */
static void test_is_tuple_on_non_list_words(void) {
    assert(mojo_is_tuple((MojoList *)(intptr_t)193) == 0);
    assert(mojo_is_tuple((MojoList *)(intptr_t)0) == 0);
    assert(mojo_is_tuple((MojoList *)(intptr_t)"literal") == 0);
    char *shorty = strdup("x");
    assert(mojo_is_tuple((MojoList *)(intptr_t)shorty) == 0);
    free(shorty);
    MojoList *lst = mojo_list_new();
    assert(mojo_is_tuple(lst) == 0);
    mojo_mark_as_tuple(lst);
    assert(mojo_is_tuple(lst) == 1);
    mojo_list_unmark_tuple(lst);
    assert(mojo_is_tuple(lst) == 0);
}

/* The string predicates must not depend on registration for heap strings, and
 * must still see an unregistered string literal in the image's read-only data
 * as a string. A registry-only rule (the regressed 8016b11a9) answered "not a
 * string" for every heap string nobody registered. */
static void test_str_predicates_heap_and_literal(void) {
    /* a heap string, however short, is a string */
    char *h1 = strdup("x");
    char *h2 = strdup("");
    char *h3 = strdup("a longer heap string");
    assert(mojo_boxed_is_str((int64_t)(intptr_t)h1) == 1);
    assert(mojo_boxed_is_str((int64_t)(intptr_t)h2) == 1);
    assert(mojo_boxed_is_str((int64_t)(intptr_t)h3) == 1);
    /* A literal is a string once it is REGISTERED (the codegen pool is, from a
     * startup constructor). Unregistered, its address is a bare 64-bit integer
     * as far as the predicate can tell, so it is not a string. */
    static const char *lit = "registered literal";
    assert(mojo_boxed_is_str((int64_t)(intptr_t)lit) == 0);
    mojo_str_register((char *)lit);
    assert(mojo_boxed_is_str((int64_t)(intptr_t)lit) == 1);
    /* the tag test is exactly "the allocator's own usable size is >= 8":
     * glibc and macOS round a 2-byte string up, ASan reports the request */
    assert(_mojo_tagged_addr_ok((int64_t)(intptr_t)h1)
           == (MOJO_MALLOC_USABLE_SIZE(h1) >= 8));
    /* a literal is not a heap block, so it never passes the tag test */
    assert(_mojo_tagged_addr_ok((int64_t)(intptr_t)lit) == 0);
    /* a bare integer in the window is in no image and no heap block */
    assert(mojo_boxed_is_str(3000000000LL) == 0);
    free(h1); free(h2); free(h3);
}

/* A CONTAINER used as a dict key keys by its VALUE
 * (CODEGEN_tuple_dict_key_hashed_by_address). This is the runtime
 * half of that fix and it is here rather than only in the gimple runner
 * because two of its properties are invisible to a stdout comparison: the
 * key string must be RELEASABLE (`mojo_cstr_or_int_release` has to tell a
 * content key apart from a pool block, and pooling one would hand it out
 * later as some integer's scratch), and a lookup must not leak. The ASan
 * variant is what would catch either mistake -- a double free, a use of a
 * pooled block, or the +78 B/lookup the walker had before its intermediate
 * buffers were released. */
static void test_dict_container_keys(void) {
    /* two separately-built equal tuples, with the string slot in DIFFERENT
     * buffers -- the whole point: an address-keyed dict misses here, and a
     * key that merely happened to share one string literal would not */
    MojoList *a = mojo_list_new();
    char *sa1 = strdup("alpha");
    mojo_list_append_str(a, sa1);
    mojo_list_append_int(a, 1);
    mojo_mark_as_tuple(a);
    MojoList *b = mojo_list_new();
    char *sb1 = strdup("alpha");
    mojo_list_append_str(b, sb1);
    mojo_list_append_int(b, 1);
    mojo_mark_as_tuple(b);
    assert(a != b);
    int64_t wa = (int64_t)(intptr_t)a, wb = (int64_t)(intptr_t)b;

    char *ka = mojo_cstr_or_int_str(wa);
    char *kb = mojo_cstr_or_int_str(wb);
    /* Python's own spelling, because the key IS that text now */
    assert(strcmp(ka, "('alpha', 1)") == 0);
    assert(strcmp(ka, kb) == 0);

    MojoDict *d = mojo_dict_new();
    mojo_dict_set_int(d, ka, 42);
    assert(mojo_dict_get_int(d, kb) == 42);
    assert(mojo_dict_contains(d, kb));
    /* a MISS must not create an entry -- the growth this bug caused */
    MojoList *m = mojo_list_new();
    char *sm1 = strdup("absent");
    mojo_list_append_str(m, sm1);
    mojo_list_append_int(m, 1);
    mojo_mark_as_tuple(m);
    char *km = mojo_cstr_or_int_str((int64_t)(intptr_t)m);
    assert(!mojo_dict_contains(d, km));
    assert(d->used == 1);
    /* ...and must not leak either: the same key string, rendered and dropped,
     * many times over. */
    for (int i = 0; i < 20000; i++) {
        char *k = mojo_cstr_or_int_str((int64_t)(intptr_t)m);
        mojo_cstr_or_int_release((int64_t)(intptr_t)m, k);
    }
    /* releasing a content key must not put it in the transient pool: the next
     * integer key still gets a block of its own, and the dict is unharmed */
    char *ik = mojo_cstr_or_int_str(5);
    assert(strcmp(ik, "5") == 0);
    mojo_cstr_or_int_release(5, ik);
    assert(mojo_dict_get_int(d, kb) == 42);
    mojo_cstr_or_int_release(wa, ka);
    mojo_cstr_or_int_release(wb, kb);
    mojo_cstr_or_int_release((int64_t)(intptr_t)m, km);

    /* a nested tuple: the inner list must be walked, not addressed, or the two
     * builds below key differently */
    MojoList *inner1 = mojo_list_new();
    char *si1 = strdup("x");
    mojo_list_append_str(inner1, si1);
    mojo_list_append_int(inner1, 0);
    mojo_mark_as_tuple(inner1);
    MojoList *inner2 = mojo_list_new();
    char *si2 = strdup("x");
    mojo_list_append_str(inner2, si2);
    mojo_list_append_int(inner2, 0);
    mojo_mark_as_tuple(inner2);
    MojoList *outer1 = mojo_list_new(), *outer2 = mojo_list_new();
    mojo_list_append_int(outer1, (int64_t)(intptr_t)inner1);
    char *so1 = strdup("y");
    mojo_list_append_str(outer1, so1);
    mojo_mark_as_tuple(outer1);
    mojo_list_append_int(outer2, (int64_t)(intptr_t)inner2);
    char *so2 = strdup("y");
    mojo_list_append_str(outer2, so2);
    mojo_mark_as_tuple(outer2);
    char *o1 = mojo_cstr_or_int_str((int64_t)(intptr_t)outer1);
    char *o2 = mojo_cstr_or_int_str((int64_t)(intptr_t)outer2);
    assert(strcmp(o1, "(('x', 0), 'y')") == 0);
    assert(strcmp(o1, o2) == 0);
    mojo_cstr_or_int_release((int64_t)(intptr_t)outer1, o1);
    mojo_cstr_or_int_release((int64_t)(intptr_t)outer2, o2);

    /* a list with recorded kinds is read through the kinds-aware walker, so a
     * float slot is a float and not its IEEE-754 bit pattern */
    MojoList *mixed = mojo_list_new();
    char *smf = strdup("f");
    mojo_list_append_str(mixed, smf);
    mojo_list_append_double(mixed, 2.5);
    mojo_mark_as_tuple(mixed);
    mojo_list_set_kinds(mixed, "pd");
    char *mk = mojo_cstr_or_int_str((int64_t)(intptr_t)mixed);
    assert(strcmp(mk, "('f', 2.5)") == 0);
    mojo_cstr_or_int_release((int64_t)(intptr_t)mixed, mk);

    /* the empty tuple, and a tuple whose only slot is a string, because both
     * are shapes a slot loop can get wrong at the boundary */
    MojoList *empty = mojo_list_new();
    mojo_mark_as_tuple(empty);
    char *ek = mojo_cstr_or_int_str((int64_t)(intptr_t)empty);
    assert(strcmp(ek, "()") == 0);
    mojo_cstr_or_int_release((int64_t)(intptr_t)empty, ek);
    MojoList *one = mojo_list_new();
    char *sso = strdup("solo");
    mojo_list_append_str(one, sso);
    mojo_mark_as_tuple(one);
    char *ok = mojo_cstr_or_int_str((int64_t)(intptr_t)one);
    assert(strcmp(ok, "('solo',)") == 0);   /* the single-element trailing comma */
    mojo_cstr_or_int_release((int64_t)(intptr_t)one, ok);

    /* The harness runs under ASan, whose leak check runs at exit, so every
     * allocation this group makes is released here: the strdup'd slot strings
     * (mojo_list_append_str stores the pointer it is given and never copies
     * it) and the lists, whose `_reg_list`/`_reg_tuple` entries are removed by
     * mojo_list_destroy -- a stale registration would let a LATER allocation
     * alias a live key, which is the failure this whole doc is about. */
    MojoList *all[] = {a, b, m, inner1, inner2, outer1, outer2, mixed, empty, one};
    for (unsigned i = 0; i < sizeof all / sizeof *all; i++) mojo_list_free(all[i]);
    char *owned[] = {sa1, sb1, sm1, si1, si2, so1, so2, smf, sso};
    for (unsigned i = 0; i < sizeof owned / sizeof *owned; i++) free(owned[i]);
    mojo_dict_free(d);
}

/* `mojo_read_type_tag`/`_safe` read eight bytes at an address and used to
 * return them UNVALIDATED. A `char *` is a valid 8-aligned allocation of at
 * least 8 bytes, so a heap string passed the address guard and its first
 * eight CHARACTERS came back as an "identity" -- and an identity in
 * [2^31, 2^47) is a value every pointer predicate in the runtime accepts, so
 * the dict keyed by it dereferenced an address that was never mapped.
 * Measured on the self-hosted compiler's own AST walk: `type(node)` over a
 * plain `str` field of a node returned the bytes of "print"
 * (0x746e697270) and `_WALK_DATACLASS_CACHE.get(...)` SIGSEGVed
 * (the stage2 empty-dump bug (its doc was deleted with the fix)).
 *
 * A tag is 31 bits by construction (`_struct_type_id` is
 * `h * 31 + c & 2147483647`), so this group pins the shape directly: a real
 * struct's tag comes back, and a string's characters do not. */
typedef struct { int64_t __mojo_type_id; int payload; } TagProbe;

static TagProbe *tag_probe(int64_t tag)
{
    /* malloc'd, deliberately: `_mojo_tagged_addr_ok` requires the address to
     * be a real allocation (`MOJO_MALLOC_USABLE_SIZE >= sizeof(int64_t)`), so
     * a STACK copy of the same struct is refused and answers 0. That is the
     * reader's existing contract, not something this group changes. */
    TagProbe *p = (TagProbe *)malloc(sizeof *p);
    p->__mojo_type_id = tag;
    p->payload = 1;
    return p;
}

static void test_dict_bool_keys(void) {
    /* A Python BOOL key is ONE entry with the integer 1 (`True == 1`, one
     * hash), but the key OBJECT is `True`, and CPython's views yield the
     * object. The slot stores the integer, so it needs the OBJECT flag:
     * without it `{True: 'x'}.keys()` was `[1]` and the repr `{1: 'x'}`.
     * `mojo_bool_str_transient` is the one constructor that says "this key's
     * decimal came from a bool"; the dict records it at slot CREATION. */
    MojoDict *bd = mojo_dict_new();
    char *bt = mojo_bool_str_transient(1);
    assert(_key_is_int_text(bt) && _key_is_bool_text(bt));
    mojo_dict_set_int(bd, bt, 10);
    mojo_dict_key_release(bd, 1, bt);
    assert(bd->used == 1 && mojo_dict_get_int_kw(bd, 1) == 10);
    MojoList *bk = mojo_dict_keys(bd);
    assert(bk->len == 1 && mojo_list_slot_kind(bk, 0) == MOJO_KIND_BOOL);
    assert(mojo_list_get_int(bk, 0) == 1);
    {   int64_t *bo = mojo_dict_order_indices(bd);
        char *rep = mojo_dict_slot_key_repr(bd, bo[0]);
        assert(strcmp(rep, "True") == 0); free(rep); free(bo); }
    MojoList *bi = mojo_dict_items(bd);
    {   MojoList *pair = (MojoList *)(intptr_t)mojo_list_get_int(bi, 0);
        const char *pk = mojo_list_get_kinds(pair);
        assert(pk && pk[0] == MOJO_KIND_BOOL && pk[1] == MOJO_KIND_INT);
        char *pr = mojo_repr_list_kinds(pair, pk);
        assert(strcmp(pr, "(True, 10)") == 0); free(pr); }
    mojo_list_free(bi);
    mojo_list_free(bk);
    /* FIRST key object wins, as CPython's dict keeps it: an int-keyed store
     * over the bool-keyed entry updates the value and leaves `True`. */
    mojo_dict_set_int_kw(bd, 1, 11);
    assert(mojo_dict_get_int_kw(bd, 1) == 11);
    {   int64_t *bo = mojo_dict_order_indices(bd);
        char *rep = mojo_dict_slot_key_repr(bd, bo[0]);
        assert(strcmp(rep, "True") == 0); free(rep); free(bo); }
    mojo_dict_free(bd);
    /* ...and the reverse order keeps the integer: `{1: 'a'}` then `d[True]`. */
    MojoDict *id = mojo_dict_new();
    mojo_dict_set_int_kw(id, 1, 5);
    char *bt2 = mojo_bool_str_transient(1);
    mojo_dict_set_int(id, bt2, 6);
    mojo_dict_key_release(id, 1, bt2);
    assert(id->used == 1 && mojo_dict_get_int_kw(id, 1) == 6);
    {   int64_t *io = mojo_dict_order_indices(id);
        char *rep = mojo_dict_slot_key_repr(id, io[0]);
        assert(strcmp(rep, "1") == 0); free(rep); free(io); }
    /* False is its own object and its own (distinct) key. */
    char *bf = mojo_bool_str_transient(0);
    mojo_dict_set_int(id, bf, 7);
    mojo_dict_key_release(id, 0, bf);
    assert(id->used == 2 && mojo_dict_get_int_kw(id, 0) == 7);
    {   MojoList *ik = mojo_dict_keys(id);
        int64_t *ord = mojo_dict_order_indices(id);
        char *rep = mojo_dict_slot_key_repr(id, ord[1]);
        assert(mojo_list_slot_kind(ik, 1) == MOJO_KIND_BOOL);
        assert(mojo_list_get_int(ik, 1) == 0);
        assert(strcmp(rep, "False") == 0);
        free(rep); free(ord); mojo_list_free(ik); }
    mojo_dict_free(id);
    /* the block pools are SEPARATE: a released bool key's block must never be
     * handed out as an integer key (its bool mark would describe the wrong
     * key). */
    MojoDict *pd = mojo_dict_new();
    char *pb = mojo_bool_str_transient(1);
    mojo_dict_set_int(pd, pb, 1);
    mojo_dict_key_release(pd, 1, pb);       /* `pb` goes to the BOOL pool */
    char *pi = mojo_int_str_transient(1);
    assert(pi != pb && !_key_is_bool_text(pi));
    mojo_cstr_or_int_release(1, pi);
    mojo_dict_free(pd);
    /* a bool key crosses a copy/merge with its object */
    MojoDict *src = mojo_dict_new(), *dst = mojo_dict_new();
    char *cb = mojo_bool_str_transient(1);
    mojo_dict_set_int(src, cb, 3);
    mojo_dict_key_release(src, 1, cb);
    mojo_dict_update(dst, src);
    assert(dst->used == 1 && mojo_dict_get_int_kw(dst, 1) == 3);
    {   int64_t *do_ = mojo_dict_order_indices(dst);
        char *rep = mojo_dict_slot_key_repr(dst, do_[0]);
        assert(strcmp(rep, "True") == 0); free(rep); free(do_); }
    mojo_dict_free(src);
    mojo_dict_free(dst);
}

static void test_type_tag_read(void) {
    /* a real struct: the tag is the caller's own, unchanged */
    TagProbe *probe = tag_probe(0x2A5B3C71LL);
    assert(mojo_read_type_tag((int64_t)(intptr_t)probe) == 0x2A5B3C71LL);
    assert(mojo_read_type_tag_safe((int64_t)(intptr_t)probe) == 0x2A5B3C71LL);
    free(probe);

    /* the same struct through a `calloc`, which is how a probe harness spells
     * one and which zeroes the tag -- 0 is "no tag", which stays 0 */
    TagProbe *zeroed = (TagProbe *)calloc(1, sizeof *zeroed);
    assert(mojo_read_type_tag_safe((int64_t)(intptr_t)zeroed) == 0);
    free(zeroed);

    /* NOT a struct: a heap string whose first eight bytes are a value no tag
     * can be. Before the check this came back as that value, and a caller
     * using it as a key dereferenced it. */
    char *s = (char *)malloc(16);
    memcpy(s, "print\0\0\0", 8);
    assert(mojo_read_type_tag_safe((int64_t)(intptr_t)s) == 0);
    assert(mojo_read_type_tag((int64_t)(intptr_t)s) == 0);
    free(s);

    /* the widest and narrowest tags are both still tags: 1 and 2^31-1 */
    TagProbe *lo = tag_probe(1);
    assert(mojo_read_type_tag_safe((int64_t)(intptr_t)lo) == 1);
    free(lo);
    TagProbe *hi = tag_probe(0x7fffffffLL);
    assert(mojo_read_type_tag_safe((int64_t)(intptr_t)hi) == 0x7fffffffLL);
    free(hi);
    /* and one bit past the range is not a tag: this is the boundary the fix
     * draws, and `2^31` is the value a four-character string can produce */
    TagProbe *over = tag_probe(0x80000000LL);
    assert(mojo_read_type_tag_safe((int64_t)(intptr_t)over) == 0);
    free(over);

    /* the values that were never tags stay 0 -- small scalars, None, and the
     * 31-bit range itself (a tag used as an ADDRESS) */
    assert(mojo_read_type_tag_safe(0) == 0);
    assert(mojo_read_type_tag_safe(1) == 0);
    assert(mojo_read_type_tag_safe(65536) == 0);
    assert(mojo_read_type_tag_safe(0x7fffffffLL) == 0);
}

static void test_box_kinds(void) {
        /* Test the box kind contract for each producer */
        /* mojo_box_from_double(1.5): should return a boxed double with kind 'd' */
        assert(mojo_is_boxed(mojo_box_from_double(1.5)) && mojo_box_double(mojo_box_from_double(1.5)) == 1.5);
        /* mojo_box_from_str("boxed"): should return a boxed string with kind 'p' */
        assert(mojo_is_boxed(mojo_box_from_str("boxed")) && mojo_box_word(mojo_box_from_str("boxed")) == (int64_t)(intptr_t)"boxed");
        /* mojo_box_from_bool(1): should return a boxed int with kind 'i' */
        assert(mojo_is_boxed(mojo_box_from_bool(1)) && mojo_box_int(mojo_box_from_bool(1)) == 1);
        /* mojo_box_none(): should return a boxed None with kind 'n' */
        assert(mojo_is_boxed(mojo_box_none()) && mojo_box_word(mojo_box_none()) == 0);
        /* bare (unboxed) string pointer: should not be boxed */
        int64_t bare = (int64_t)(intptr_t)"bare_string";
        assert(!mojo_is_boxed(bare) && mojo_box_word(bare) == bare);

        /* The per-slot box cache follows the list as it grows: a boxed read creates it at the
         * list's current length, a later append lengthens the list, and a read of the new slot
         * must find a zeroed cache cell (and create its box), never the bytes past the end of the
         * old cache. The sanitizer variant faults on the old behaviour; the plain variants see
         * the garbage as a "box" whenever the neighbouring block is non-zero. */
        const char *s0 = "f", *s1 = "g", *s2 = "h";
        MojoList *grow = mojo_list_new();
        mojo_list_append_str_kinded(grow, s0);
        int64_t g0 = mojo_list_get_boxed(grow, 0);
        assert(mojo_is_boxed(g0) && mojo_box_word(g0) == (int64_t)(intptr_t)s0);
        mojo_list_append_str_kinded(grow, s1);
        mojo_list_append_str_kinded(grow, s2);
        int64_t g2 = mojo_list_get_boxed(grow, 2);
        int64_t g1 = mojo_list_get_boxed(grow, 1);
        assert(mojo_is_boxed(g2) && mojo_box_word(g2) == (int64_t)(intptr_t)s2);
        assert(mojo_is_boxed(g1) && mojo_box_word(g1) == (int64_t)(intptr_t)s1);
        assert(mojo_list_get_boxed(grow, 0) == g0);        /* the earlier box is still the cached one */
        assert(mojo_list_get_boxed(grow, 2) == g2);
        mojo_list_free(grow);
}

int main(int argc, char **argv) {
    const char *only = (argc > 1) ? argv[1] : NULL;
    int ran = 0;
#define GROUP(id, fn) if (!only || strcmp(only, id) == 0) { fn(); ran = 1; }
    GROUP("ptrreg", test_ptrreg)
    GROUP("kinds_table", test_kinds_table)
    GROUP("list_inline", test_list_inline)
    GROUP("dict_and_itoa", test_dict_and_itoa)
    GROUP("dict_int_keys", test_dict_int_keys)
    GROUP("gcscan", test_gc_collect_during_dict_pop)
    GROUP("dict_set_inline", test_dict_set_inline)
    GROUP("set_order", test_set_order_roundtrip)
    GROUP("dict_float_keys", test_dict_float_keys)
    GROUP("dict_container_keys", test_dict_container_keys)
    GROUP("dict_bool_keys", test_dict_bool_keys)
    GROUP("type_tag", test_type_tag_read)
    GROUP("boxedstr", test_boxed_str_discrimination)
    GROUP("boxedstr", test_str_predicates_heap_and_literal)
    GROUP("boxedstr", test_image_span_integer_is_not_string)
    GROUP("boxedstr", test_is_tuple_on_non_list_words)
    GROUP("boxkinds", test_box_kinds)
#undef GROUP
    if (!ran) { fprintf(stderr, "no such group: %s\n", only); return 2; }
    printf("ok\n");
    return 0;
}
'''


def _flags():
    """`python3-config`'s include/link flags, MINUS the ones that silently
    disable or neuter this test.

    `python3-config --cflags` on a Homebrew CPython 3.14 emits
    `-fno-strict-overflow -Wsign-compare -Wunreachable-code -fno-common
     -dynamic -DNDEBUG -g -O3 -Wall`. Four of those are load-bearing bugs for
     a harness whose entire verification IS its asserts:

      - `-DNDEBUG` compiles every `assert(...)` in the harness out of
        existence. The test then passed for every build, including a
        deliberately broken `_kinds_forget` (measured: the assert fires and
        aborts without it, and the test reported `PASS 3 passed` with it).
      - `-O3` comes AFTER the variant's own `-O0`/`-O2` on the command line
        and so overrode it, making the two optimisation-level variants the
        same build — the point of having them.
      - the same is true of any second `-O` flag python might emit, and of
        `-g` in the ASan variant (which supplies its own), so those go too.

    They are dropped from BOTH the compile and the link flag lists (python's
    `--ldflags` carries the same `-DNDEBUG`) rather than worked around, and
    `_asserts_live` below checks the result at run time, so a future flag
    change cannot quietly re-disable the harness.
    """
    def cfg(*a):
        return subprocess.run(["python3-config", *a], capture_output=True, text=True).stdout.split()
    drop = ("-DNDEBUG", "-O3", "-O2", "-O1", "-O0", "-g")
    cflags = [f for f in cfg("--cflags") if f not in drop]
    ldflags = [f for f in cfg("--ldflags", "--embed") if f not in drop]
    return cflags, ldflags


# The harness's entry point (`HARNESS` above), named here because the assert
# tripwire substitutes into it and a substitution that silently matched nothing
# would turn "the asserts are compiled out" into a vacuous PASS.
MAIN_HEAD = "int main(int argc, char **argv) {"


def _asserts_live(tmp, cc):
    """Prove the harness's `assert`s are actually compiled in.

    A test that silently compiles itself away is worse than no test: it reports
    PASS forever. Rather than trust the flag munging above, inject
    `assert(0 && ...)` into the HARNESS's own `main` and require a non-zero
    exit — the harness itself, compiled with the same flags, is the thing that
    has to be checked. If this ever returns "disabled" the whole harness is
    reporting nothing and `ptrreg` should fail loudly rather than pass.

    The injection is keyed on `MAIN_HEAD`, and a harness that no longer contains
    it is reported rather than passed over: "the tripwire did not build" and
    "the tripwire fired" are different answers, and only the second one means
    the asserts are live.
    """
    src = os.path.join(tmp, "harness.c")
    with open(src) as f:
        body = f.read()
    if MAIN_HEAD not in body:
        return (f"the harness has no `{MAIN_HEAD}` to inject the tripwire into, "
                "so nothing was measured")
    trip = os.path.join(tmp, "tripwire.c")
    with open(trip, "w") as f:
        f.write(body.replace(MAIN_HEAD,
                             MAIN_HEAD + ' assert(0 && "tripwire");'))
    cflags, ldflags = _flags()
    exe = os.path.join(tmp, "tripwire")
    b = subprocess.run([cc, "-O0", "-w", "-I", os.path.join(REPO, "runtime"),
                        *cflags, trip, "-o", exe, "-lm", *ldflags],
                       capture_output=True, text=True)
    if b.returncode != 0:
        return "unbuildable: " + b.stderr[-300:]
    r = run_captured([exe], text=True, cpu_s=RUN_CPU_S)
    if r.returncode == 0:
        return ("disabled: the harness's asserts compiled out, so every case "
                "below is a no-op reporting PASS")
    return None


def _build_and_run(tmp, cc, opt, extra=(), group=None):
    tag = "trip" if group is None else group
    exe = os.path.join(tmp, f"harness_{tag}_" + os.path.basename(cc) + opt.replace("-", "") + str(len(extra)))
    cflags, ldflags = _flags()
    cmd = [cc, opt, "-w", "-I", os.path.join(REPO, "runtime"), *cflags, *extra,
           os.path.join(tmp, "harness.c"), "-o", exe, "-lm", *ldflags]
    b = subprocess.run(cmd, capture_output=True, text=True)
    if b.returncode != 0:
        return None, b.stderr[-1500:]
    argv = [exe] + ([group] if group else [])
    r = run_captured(argv, text=True, cpu_s=RUN_CPU_S)
    return r, ""


# The harness's groups. `ptrreg` (the suite test that runs without `--group`)
# covers the twelve always-green groups; `boxedstr` (a bare int64 in the
# pointer-shaped window must render as its decimal, not be dereferenced) is its
# own dedicated suite test, `ptrreg-boxed-str`, so it is named rather than
# folded in. It was the one known-failing group, expect-marked until the sound
# predicate (a live heap allocation or a registered string, not the range alone)
# made it pass; it stays a separate green test so the case that found the bug
# is still the case that guards it.
GREEN_GROUPS = ("ptrreg", "kinds_table", "list_inline", "dict_and_itoa",
                "dict_int_keys", "gcscan", "dict_set_inline", "set_order",
                "dict_float_keys", "dict_container_keys", "dict_bool_keys",
                "type_tag", "boxkinds")
DEDICATED_GROUPS = ("boxedstr",)


def main():
    # `--group NAME` runs exactly one group and is how the suite addresses a
    # single dedicated group, so `ptrreg-boxed-str` is a real measurement of
    # that group rather than of the whole harness.
    only = None
    if len(sys.argv) >= 3 and sys.argv[1] == "--group":
        only = sys.argv[2]
    if only is not None and only not in GREEN_GROUPS + DEDICATED_GROUPS:
        print(f"FAIL  no such group: {only}\n  known: "
              f"{', '.join(GREEN_GROUPS + DEDICATED_GROUPS)}")
        print("Results: 0 passed, 1 failed")
        return 1
    groups = (only,) if only else GREEN_GROUPS

    gcc = find_gcc()
    # The sanitizer build uses the compiler whose ASan runtime RUNS on this
    # machine (`build_config.find_asan_cc`): the MacPorts gcc this project
    # builds with ships no usable ASan runtime, Apple's clang does. It is what
    # catches `free()` of the inline buffer, any out-of-range registry slot and
    # an instrumented read of conservatively scanned stack memory, which
    # -O0/-O2 asserts alone cannot see.
    asan_cc = find_asan_cc()
    # (compiler, opt, extra flags, required).
    #
    # The sanitizer variant is REQUIRED when an ASan-capable compiler exists.
    # It used to be optional, so a sanitizer that could not build or run was
    # reported as `SKIP` and the file still printed PASS -- the one variant
    # that can see that class of defect silently not running is the exact
    # failure this job exists to catch, and a green line over it is worse than
    # no test. A skip is honest only when the capability is ABSENT.
    variants = [(gcc, "-O0", (), True), (gcc, "-O2", (), True)]
    if asan_cc:
        variants.append((asan_cc, "-O1",
                         ("-g", "-fsanitize=address", "-fno-omit-frame-pointer"),
                         True))
    else:
        print("SKIP  -fsanitize=address: no ASan-capable C compiler on PATH")
    passed = failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "harness.c"), "w") as f:
            f.write(HARNESS)
        # First: are the asserts even in the binary? If not, every result below
        # is a lie and there is no point running them.
        bad = _asserts_live(tmp, gcc)
        if bad:
            print(f"FAIL  asserts: {bad}")
            print("Results: 0 passed, 1 failed")
            return 1
        print("PASS  asserts are compiled in (tripwire fired as required)")
        passed += 1
        for g in groups:
            for cc, opt, extra, required in variants:
                label = f"{g} [{' '.join((os.path.basename(cc), opt, *extra))}]"
                r, err = _build_and_run(tmp, cc, opt, extra, group=g)
                if r is None:
                    if not required:
                        print(f"SKIP  {label}: toolchain cannot build it "
                              f"({err.strip().splitlines()[-1] if err.strip() else 'no message'})")
                        continue
                    print(f"FAIL  {label}: harness did not compile\n{err}")
                    failed += 1
                elif r.returncode == 0 and r.stdout.strip() == "ok":
                    print(f"PASS  {label}")
                    passed += 1
                else:
                    print(f"FAIL  {label}: exit {r.returncode}\n{r.stdout[-500:]}\n{r.stderr[-1500:]}")
                    failed += 1
    print(f"Results: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
