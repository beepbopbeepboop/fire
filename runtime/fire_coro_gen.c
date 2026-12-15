/* mojo_coro_gen.c -- the Mojo-facing shim for Layer 1 (gimple_gen_coro.py).

   Everything here takes and returns `int64_t` handles so NO pointer types
   cross the generated-code boundary (the -fgimple C the ordinary codegen
   emits stays clean). Internally these cast to the real MojoCoro * /
   MojoGenerator * and call Layer 2 (mojo_coro.c).

   A generator `fn g(a, b) -> T` is lowered by Layer 1 to:
       fn __mgco_g_body(__c):                 # runs on the coroutine stack
           var a = __mojo_gen_arg(__c, 0)
           var b = __mojo_gen_arg(__c, 1)
           <original body; yield e -> __mojo_coro_yield_i(__c, box e);
                            return e -> __mojo_gen_set_return(__c, box e); return>
       fn __mgco_g_start(a, b) -> Int:  return __mojo_gen_new_2(__mgco_g_body, a, b)
       fn __mgco_g_resume(g) -> Bool:   return __mojo_gen_resume(g, mojo_box_none ())
       fn __mgco_g_value(g)  -> T:      return __mojo_gen_value(g)
       fn __mgco_g_destroy(g):          __mojo_gen_destroy(g)
   and _generator_api[g] points the ordinary for/next/yield-from consumers
   at __mgco_g_{start,resume,value,destroy} exactly as today.
*/
#include "fire_coro.h"
#include "fire_async_runtime.h"

#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

extern int64_t mojo_box_none(void);
extern void mojo_exc_type_set(int64_t);
extern void mojo_exc_msg_set(char *);
extern void mojo_exc_obj_set(void *);
extern void mojo_exc_pending_set(int);
extern void mojo_raise(void);
extern void mojo_exc_value_set(int64_t w);
extern int __mojo_coro_has_return(MojoCoro *c);
extern void mojo_frame_set_resuming(int64_t gen);

/* The generated-code exception frame stack (runtime/fire_runtime.h), needed
   by __mojo_gen_close's local landing pad below. fire_coro.h declares neither,
   and this translation unit deliberately does not include fire_runtime.h (it
   would drag the whole runtime's declarations into a file that only needs a
   handful), so mirror just what is used. MOJO_EXC_STACK_MAX must match
   fire_runtime.h's value. */
#include <setjmp.h>
/* Track this unit's allocations with the collector (the coroutine records and generator
   handles hold the only reference to live values while parked): fire_gc.inc. */
#define MOJO_GC_WEAK_FALLBACK 1
#include "fire_alloc_census.h"
#define MOJO_EXC_STACK_MAX 64
extern jmp_buf _mojo_exc_stack[MOJO_EXC_STACK_MAX];
extern int     _mojo_exc_top;

/* Layer 2 also needs a way to hand a body its stashed args: */
extern void *__mojo_coro_env(MojoCoro *c);   /* defined in mojo_coro.c (added) */
extern void  mojo_cleanup_pad_checkpoint(int lvl, int nc);  /* fire_runtime.c */

#define MOJO_GEN_MAX_ARGS 12

typedef struct MojoGen {
    MojoCoro *coro;
    void    (*body)(int64_t /* coro handle */);
    int64_t   args[MOJO_GEN_MAX_ARGS];
    int       nargs;
    int       is_method;   /* args[0] is a `self`/`cls` pointer passed as arg 2 */
    int64_t   value;      /* last yielded box */
    int64_t   retval;     /* return box once done */
    int       done;
    int       started;
    int       pending_exc;
    int       started_once; /* the body has been entered (its first frame bound to this generator) */
    int64_t   frame;       /* heap frame object handed out as `gi_frame` (0 until asked for) */
    char      kind;        /* result-slot kind recorded by the producing
                              unit's `_start` trampoline via
                              `__mojo_gen_set_kind` -- ALSO mirrored into
                              the registry entry below. The handle field
                              is the copy that survives the exe/dylib
                              duplicate-runtime link (see
                              `__mojo_async_run_ss_value`): both copies
                              allocate this struct with the same layout,
                              so the byte is readable whichever copy's
                              code asks. 0 = not recorded ('i' default). */
} MojoGen;

/* The trampoline Layer 2 actually enters (void(MojoCoro*, void*)); it
   forwards to the Mojo-lowered body with an int64_t coro handle, plus (for
   a generator METHOD) the receiver pointer as a real 2nd argument so the
   ordinary codegen can type `self` as `Struct *`. */
static void
mgen_thunk(MojoCoro *c, void *env)
{
    MojoGen *g = (MojoGen *)env;
    if (g->is_method) {
        ((void (*)(int64_t, void *))g->body)((int64_t)(uintptr_t)c,
                                             (void *)(uintptr_t)g->args[0]);
    } else {
        g->body((int64_t)(uintptr_t)c);
    }
}

/* ── live-handle registry ─────────────────────────────────────────────────
 * `asyncio.run(x)` accepts a NAME this function bound from a coroutine-
 * producing call, and the static inference behind that
 * (`mojo/middle/coro.py`'s `_scan_handle_vars`) deliberately sees only
 * same-module, statically-named callees. The runtime boundary therefore has
 * to be able to answer "that is NOT a coroutine" by itself: without this,
 * `__mojo_async_run_gen` casts whatever int64_t it was handed to
 * `MojoGen *` and reads `->done` out of it — a wild read on a plain integer
 * or a string pointer. With it, the same call raises the ValueError Python
 * raises for `asyncio.run(<not a coroutine>)`.
 *
 * Entries are added by `mgen_new_impl` (the single allocation site) and
 * removed by `__mojo_gen_destroy` (the single free site), so the set
 * describes exactly the live handles and a recycled address can never be
 * mistaken for a stale one.
 *
 * A hand-rolled chained set, not `mojo_set_*`: this translation unit
 * deliberately does not include fire_runtime.h (see the header comment),
 * and the population is tiny (one node per live coroutine handle).
 */
#define MGEN_REG_BUCKETS 1024
/* `kind` is the producing unit's result-slot kind ('i'/'b'/'p'/'d'/'w'/
 * 'g' for an async GENERATOR), recorded at construction by the unit's
 * own `_start` trampoline via `__mojo_gen_set_kind` -- the one place
 * that knows it statically. The cross-backend await-through-value
 * helper (`__mojo_async_run_dyn_value`, fire_async_runtime.cpp) reads
 * it to refuse, loudly, a result kind an int64_t word cannot carry
 * faithfully instead of reinterpret­ing its bits. 0 = never recorded
 * (a handle minted before this field existed, or by a path that does
 * not set it): treated as 'i', the historical default kind. */
typedef struct MGenReg { struct MGenReg *next; int64_t h; char kind; } MGenReg;
static MGenReg *_mgen_reg[MGEN_REG_BUCKETS];

static void
mgen_reg_add(int64_t h)
{
    if (h <= 0) return;
    unsigned b = (unsigned)(((uint64_t)h >> 4) % MGEN_REG_BUCKETS);
    for (MGenReg *p = _mgen_reg[b]; p; p = p->next)
        if (p->h == h) return;
    MGenReg *n = (MGenReg *)malloc(sizeof *n);
    if (!n) return;                     /* a miss means the check below says
                                         * "not a handle": the honest refusal
                                         * path, not a crash */
    n->h = h;
    n->next = _mgen_reg[b];
    _mgen_reg[b] = n;
}

static int
mgen_reg_del(int64_t h)
{
    if (h <= 0) return 0;
    unsigned b = (unsigned)(((uint64_t)h >> 4) % MGEN_REG_BUCKETS);
    MGenReg **pp = &_mgen_reg[b];
    while (*pp) {
        if ((*pp)->h == h) {
            MGenReg *dead = *pp;
            *pp = dead->next;
            free(dead);
            return 1;
        }
        pp = &(*pp)->next;
    }
    return 0;
}

static int
mgen_reg_has(int64_t h)
{
    if (h <= 0) return 0;
    unsigned b = (unsigned)(((uint64_t)h >> 4) % MGEN_REG_BUCKETS);
    for (MGenReg *p = _mgen_reg[b]; p; p = p->next)
        if (p->h == h) return 1;
    return 0;
}

/* Cross-TU face of the registry for the await-through-value helper in
 * fire_async_runtime.cpp: is this word a live stack-switch handle at
 * all, and what result kind did its producing unit record? */
int64_t
__mojo_gen_registered_kind(int64_t h)
{
    if (h <= 0) return 0;
    unsigned b = (unsigned)(((uint64_t)h >> 4) % MGEN_REG_BUCKETS);
    for (MGenReg *p = _mgen_reg[b]; p; p = p->next)
        if (p->h == h) return p->kind ? (int64_t)p->kind : (int64_t)'i';
    return 0;
}

void
__mojo_gen_set_kind(int64_t h, int64_t kind)
{
    if (h <= 0) return;
    ((MojoGen *)(uintptr_t)h)->kind = (char)kind;
    unsigned b = (unsigned)(((uint64_t)h >> 4) % MGEN_REG_BUCKETS);
    for (MGenReg *p = _mgen_reg[b]; p; p = p->next)
        if (p->h == h) { p->kind = (char)kind; return; }
}

extern void mojo_raise_type_error(char *);
extern void __mojo_async_run_gen(int64_t);
extern void __mojo_async_run(MojoCoro *);
extern int64_t mojo_exc_type_get(void);
extern char *mojo_exc_msg_get(void);
extern void *mojo_exc_obj_get(void);
extern int mojo_exc_pending_get(void);
extern int64_t __mojo_gen_resume(int64_t, int64_t);
extern int64_t __mojo_gen_value(int64_t);
extern int64_t __mojo_gen_retval(int64_t);
extern void __mojo_gen_destroy(int64_t);
extern int64_t __mojo_gen_last_yield_was_wd(int64_t);
extern int64_t __mojo_coro_yield_i(int64_t, int64_t);

/* The stack-switch branch of `__mojo_async_run_dyn_value`
 * (fire_async_runtime.cpp): drive handle `h` to completion on the
 * caller's wait-descriptor channel `cvar`, storing its result word in
 * `*out`. Returns 1 when `h` was a stack-switch handle and was driven,
 * 0 when it is not one this copy can prove (the caller then tries the
 * C++ dyn-ops registry, and finally refuses by name). A registered
 * handle whose result kind is not plain int is destroyed and refused
 * with a TypeError here (return -1 is unreachable past the raise).
 *
 * Membership proof, in order: this copy's registry; failing that, the
 * handle's own `kind` byte with the allocation-shape guards (the
 * exe/dylib duplicate-runtime link can register a handle in the OTHER
 * copy's registry -- measured: trampolines bind the executable copy,
 * the async-runtime helper bound the dylib copy, so a registry-only
 * check missed every handle the program itself minted). Handles are
 * calloc'd `MojoGen`s: `coro`/`body` are real pointers, which a heap
 * word that is not a handle (a list/string header) does not satisfy
 * at both fields at once in practice. */
/* The membership proof above, factored for the task-schedule helper
 * below (`__mojo_async_task_schedule_maybe_ss`): the recorded kind
 * for `h`, or 0 when this copy cannot prove `h` is a stack-switch
 * handle. */
static int64_t
ss_handle_kind_proven(int64_t h)
{
    int64_t kind = __mojo_gen_registered_kind(h);
    MojoGen *g = (MojoGen *)(uintptr_t)h;
    if (!kind) {
        if (h < 65536 || ((uintptr_t)h & 7)) return 0;
        if (!g->coro || !g->body) return 0;
        if ((uintptr_t)g->body < 0x100000) return 0;
        kind = g->kind ? (int64_t)g->kind : (int64_t)'i';
        if (kind != 'i' && kind != 'b' && kind != 'p' && kind != 'd'
                && kind != 'w' && kind != 'g')
            return 0;
    }
    return kind;
}

int64_t
__mojo_async_run_ss_value(int64_t cvar, int64_t h, int64_t *out)
{
    int64_t kind = ss_handle_kind_proven(h);
    if (!kind) return 0;
    if (kind == 'g') {
        __mojo_gen_destroy(h);
        mojo_raise_type_error(
            (char *)"object async_generator can't be used in 'await' expression");
        return -1;
    }
    if (kind != 'i') {
        __mojo_gen_destroy(h);
        mojo_raise_type_error(
            (char *)"awaiting a callable value whose result is not a plain int is not supported on this backend");
        return -1;
    }
    while (__mojo_gen_resume(h, mojo_box_none())) {
        if (__mojo_gen_last_yield_was_wd(h))
            __mojo_coro_yield_i(cvar, __mojo_gen_value(h));
    }
    *out = __mojo_gen_retval(h);
    __mojo_gen_destroy(h);
    return 1;
}

/* --- Dyn-ops registration for C++-side awaits of stack-switch handles ---
 * A C++ coroutine awaiting a value that constructs a stack-switch
 * coroutine drives it through the generic DynAwaiter, which needs a
 * `mojo_dyn_async_ops_t` record for the handle. The record's
 * operations are kind-independent (one record per result kind, for
 * the kind tag), so they live here beside the registry they read.
 * Registration itself goes through `mojo_dyn_async_register` in
 * fire_async_runtime.cpp, resolved with dlsym: that TU is absent
 * from pure stack-switch links, and a hard reference broke them
 * (weak-import attributes do not survive this toolchain -- measured).
 * The registry copy that matters is the one in the binary doing the
 * awaiting: a handle minted by a trampoline in this binary registers
 * here, and the DynAwaiter in the same binary looks it up there. */
typedef mojo_dyn_bool_t (*mojo_dyn_bool_fn)(void *);
static mojo_dyn_bool_t
__mojo_gen_dyn_is_done(void *h)
{
    return ((MojoGen *)(uintptr_t)h)->done ? 1 : 0;
}

static int64_t
__mojo_gen_dyn_value(void *h)
{
    return __mojo_gen_retval((int64_t)(intptr_t)h);
}

static void
__mojo_gen_dyn_destroy(void *h)
{
    __mojo_gen_destroy((int64_t)(intptr_t)h);
}

static void
__mojo_gen_dyn_setcont(void *h, void *cont)
{
    (void)h;
    (void)cont;
}

static mojo_dyn_bool_t
__mojo_gen_dyn_take_exc(void *h, int64_t *tid, char **msg, void **obj)
{
    MojoGen *g = (MojoGen *)(uintptr_t)h;
    /* Staged means: THIS handle's drive longjmp'd into
     * `__mojo_async_run_ss_gen`'s pad (which sets `pending_exc`).
     * The global type/msg slots alone are NOT evidence: they are
     * never cleared after a caught raise, so a stale tag from an
     * unrelated earlier catch (measured: Lib/warnings.py's load-time
     * `except ImportError` around the absent `_warnings` accelerator
     * leaves ModuleNotFoundError staged) was read here as this
     * callee's exception -- destroying a merely-parked callee and
     * propagating the stale exc into the awaiting cpp body instead
     * of the "did not complete" refusal, or the real result on a
     * completed drive. The pad also clears the globals on entry, so
     * when `pending_exc` is set they still hold this drive's exc
     * (nothing runs between the pad catch and this call: the
     * DynAwaiter's tail-resume goes straight to `await_resume`). */
    if (!g || !g->pending_exc) return 0;
    g->pending_exc = 0;
    *tid = mojo_exc_type_get();
    *msg = mojo_exc_msg_get();
    *obj = mojo_exc_obj_get();
    mojo_exc_type_set(0);
    mojo_exc_msg_set(0);
    mojo_exc_obj_set(0);
    mojo_exc_pending_set(0);
    return 1;
}

#define MOJO_GEN_DYN_OPS(K) \
    { __mojo_gen_dyn_is_done, __mojo_gen_dyn_value, \
      __mojo_gen_dyn_destroy, __mojo_gen_dyn_setcont, \
      __mojo_gen_dyn_take_exc, (K), 1 }
static const mojo_dyn_async_ops_t __mojo_gen_dyn_ops_i = MOJO_GEN_DYN_OPS('i');
static const mojo_dyn_async_ops_t __mojo_gen_dyn_ops_b = MOJO_GEN_DYN_OPS('b');
static const mojo_dyn_async_ops_t __mojo_gen_dyn_ops_p = MOJO_GEN_DYN_OPS('p');
static const mojo_dyn_async_ops_t __mojo_gen_dyn_ops_d = MOJO_GEN_DYN_OPS('d');
static const mojo_dyn_async_ops_t __mojo_gen_dyn_ops_w = MOJO_GEN_DYN_OPS('w');
static const mojo_dyn_async_ops_t __mojo_gen_dyn_ops_v = MOJO_GEN_DYN_OPS('v');
#undef MOJO_GEN_DYN_OPS

void
__mojo_gen_dyn_register(int64_t h, int64_t kind)
{
    if (h <= 0 || kind == 'g') return;
    static void (*reg_fn)(void *, const mojo_dyn_async_ops_t *) = 0;
    static int reg_tried = 0;
    if (!reg_tried) {
        reg_tried = 1;
        reg_fn = (void (*)(void *, const mojo_dyn_async_ops_t *))
            dlsym(RTLD_DEFAULT, "mojo_dyn_async_register");
    }
    if (!reg_fn) return;
    const mojo_dyn_async_ops_t *rec = &__mojo_gen_dyn_ops_i;
    if (kind == 'b') rec = &__mojo_gen_dyn_ops_b;
    else if (kind == 'p') rec = &__mojo_gen_dyn_ops_p;
    else if (kind == 'd') rec = &__mojo_gen_dyn_ops_d;
    else if (kind == 'w') rec = &__mojo_gen_dyn_ops_w;
    else if (kind == 'v') rec = &__mojo_gen_dyn_ops_v;
    reg_fn((void *)(uintptr_t)h, rec);
}

/* --- Dyn-registry fallback for the SS-side drivers ---
 * `__mojo_async_run_gen` / `__mojo_gen_retval` /
 * `__mojo_async_iscoroutine` below are called from stack-switch .ci
 * bodies (the `asyncio.run(...)` rewrite) on handles that may be
 * C++-coroutine handles in mixed-backend compiles -- the mgen
 * registry alone then answers "not a coroutine" for a real one
 * (measured: ValueError from asyncio.run over a C++-lowered
 * main_async). The dyn registry (fire_async_runtime.cpp) is
 * consulted through dlsym-resolved accessors for the same link
 * reason as the registration above: this TU also links without the
 * async runtime, and a hard reference broke those links. */
typedef const mojo_dyn_async_ops_t *(*mojo_dyn_lookup_fn)(void *);
typedef void (*mojo_sched_ready_fn)(void *);
typedef void (*mojo_sched_run_fn)(void);
static mojo_dyn_lookup_fn p_mojo_dyn_lookup = 0;
static mojo_sched_ready_fn p_mojo_sched_ready = 0;
static mojo_sched_run_fn p_mojo_sched_run = 0;
static int mojo_dyn_tried = 0;

static void
mojo_dyn_resolve(void)
{
    if (mojo_dyn_tried) return;
    mojo_dyn_tried = 1;
    p_mojo_dyn_lookup = (mojo_dyn_lookup_fn)dlsym(RTLD_DEFAULT, "mojo_dyn_async_lookup");
    p_mojo_sched_ready = (mojo_sched_ready_fn)dlsym(RTLD_DEFAULT, "mojo_async_schedule_ready");
    p_mojo_sched_run = (mojo_sched_run_fn)dlsym(RTLD_DEFAULT, "mojo_async_run_until_complete");
}

static const mojo_dyn_async_ops_t *
mojo_dyn_lookup_h(int64_t h)
{
    mojo_dyn_resolve();
    if (!p_mojo_dyn_lookup) return 0;
    return p_mojo_dyn_lookup((void *)(uintptr_t)h);
}

/* Drive one stack-switch handle to completion for a C++ awaiter:
 * the pad containment pattern of `__mojo_gen_close` above, around
 * `__mojo_async_run_gen` (the SS scheduler drives timers/waits
 * internally). An uncaught exception in the body longjmps to THIS
 * pad -- never across the C++ frame that called us -- and stays
 * staged in the global exception state for the caller's take_exc.
 * Returns 1 when the handle completed (exc staged or value ready),
 * 0 when it parked on something the synchronous SS loop drained
 * without finishing (the awaiter then refuses loudly). */
int64_t
__mojo_async_run_ss_gen(int64_t h)
{
    int saved_top = _mojo_exc_top;
    if (saved_top + 1 >= MOJO_EXC_STACK_MAX) return 0;
    _mojo_exc_top = saved_top + 1;
    mojo_cleanup_pad_checkpoint(_mojo_exc_top, 0);
    volatile int done = 0;
    MojoGen *g = (MojoGen *)(uintptr_t)h;
    if (setjmp(_mojo_exc_stack[_mojo_exc_top]) == 0) {
        /* Fresh exc channel for this drive: clear any tag a previously
         * CAUGHT raise left staged in the globals (handlers pop the
         * exc stack but do not clear type/msg/obj -- see
         * `__mojo_gen_dyn_take_exc`). Without this, a stale tag is
         * indistinguishable from this callee's own raise landing in
         * the pad below. */
        mojo_exc_type_set(0);
        mojo_exc_msg_set(0);
        mojo_exc_obj_set(0);
        mojo_exc_pending_set(0);
        /* Bounded alternation: drive the SS scheduler; if the handle
         * parked on something only the C++ scheduler can resolve (a
         * Future a C++ task completes), drain that scheduler once
         * and retry. `__mojo_async_run_gen` cannot be used here: it
         * force-finalizes `done` even for a parked handle, which
         * would read a return value that does not exist yet
         * (measured: silent wrong 0). Driving the coro directly
         * keeps `done` honest; re-scheduling a parked coro for the
         * next round only re-parks it, so the loop bounds itself.
         * Still parked after the last round: return 0 and let the
         * awaiter refuse loudly -- true interleaving needs the two
         * schedulers to share a ready queue (see the bug doc). */
        int round;
        for (round = 0; round < 9; round++) {
            __mojo_async_run(g->coro);
            /* Completion probe: the SS scheduler does not publish
             * `g->done` (only __mojo_gen_resume / run_gen's finalize
             * do -- measured: every round read done=0 for a handle
             * that had in fact returned). A resume call on a DONE
             * coro returns 0 with the return box and no side effect;
             * on a parked coro it advances it one step (a WD yield
             * re-parks it), which the bounded loop absorbs. An exc
             * staged by the body re-raises here into our pad. */
            {
                int64_t out = 0;
                if (__mojo_coro_resume(g->coro, mojo_box_none(), &out) == 0) {
                    g->retval = out;
                    g->done = 1;
                    break;
                }
            }
            if (round == 8) break;
            mojo_dyn_resolve();
            if (!p_mojo_sched_run) break;
            p_mojo_sched_run();
        }
        if (g->done) done = 1;
    } else {
        /* The body's uncaught raise landed in this pad: the handle
         * completed via exception. Mark it per-handle (the caller's
         * `take_exc` gates on `pending_exc`, never on the globals
         * alone) and done, so the awaiter surfaces this exc instead
         * of "did not complete". The globals still hold the exc --
         * nothing runs between here and `take_exc`. */
        if (g) {
            g->pending_exc = 1;
            g->done = 1;
        }
        done = 1;
    }
    _mojo_exc_top = saved_top;
    return done;
}

static int64_t
mgen_new_impl(void (*body)(int64_t), const int64_t *args, int n, int is_method)
{
    MojoGen *g = (MojoGen *)calloc(1, sizeof *g);
    if (!g) return 0;
    g->body      = body;
    g->nargs     = n;
    g->is_method = is_method;
    for (int i = 0; i < n && i < MOJO_GEN_MAX_ARGS; i++) g->args[i] = args[i];
    g->coro = __mojo_coro_new(mgen_thunk, g, 0);
    if (!g->coro) { free(g); return 0; }
    mgen_reg_add((int64_t)(uintptr_t)g);
    return (int64_t)(uintptr_t)g;
}

static int64_t
mgen_new(void (*body)(int64_t), const int64_t *args, int n)
{
    return mgen_new_impl(body, args, n, 0);
}

int64_t __mojo_gen_new_0(int64_t body)
{ return mgen_new((void (*)(int64_t))(uintptr_t)body, 0, 0); }

int64_t __mojo_gen_new_1(int64_t body, int64_t a0)
{ int64_t a[1] = { a0 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 1); }

int64_t __mojo_gen_new_2(int64_t body, int64_t a0, int64_t a1)
{ int64_t a[2] = { a0, a1 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 2); }

int64_t __mojo_gen_new_3(int64_t body, int64_t a0, int64_t a1, int64_t a2)
{ int64_t a[3] = { a0, a1, a2 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 3); }

int64_t __mojo_gen_new_4(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3)
{ int64_t a[4] = { a0, a1, a2, a3 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 4); }

int64_t __mojo_gen_new_5(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4)
{ int64_t a[5] = { a0,a1,a2,a3,a4 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 5); }

int64_t __mojo_gen_new_6(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5)
{ int64_t a[6] = { a0,a1,a2,a3,a4,a5 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 6); }

/* 7..12 argument slots (the compiler's own `_trait_method_requirements`
   takes 8 parameters). Kept in step with MOJO_GEN_MAX_ARGS and with
   `mojo/middle/coro.py::MAX_GEN_SLOTS`, which refuses a larger generator
   instead of emitting a call to a symbol that does not exist. */
int64_t __mojo_gen_new_7(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6)
{ int64_t a[7] = { a0,a1,a2,a3,a4,a5,a6 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 7); }
int64_t __mojo_gen_new_8(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7)
{ int64_t a[8] = { a0,a1,a2,a3,a4,a5,a6,a7 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 8); }
int64_t __mojo_gen_new_9(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7, int64_t a8)
{ int64_t a[9] = { a0,a1,a2,a3,a4,a5,a6,a7,a8 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 9); }
int64_t __mojo_gen_new_10(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7, int64_t a8, int64_t a9)
{ int64_t a[10] = { a0,a1,a2,a3,a4,a5,a6,a7,a8,a9 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 10); }
int64_t __mojo_gen_new_11(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7, int64_t a8, int64_t a9, int64_t a10)
{ int64_t a[11] = { a0,a1,a2,a3,a4,a5,a6,a7,a8,a9,a10 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 11); }
int64_t __mojo_gen_new_12(int64_t body, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7, int64_t a8, int64_t a9, int64_t a10, int64_t a11)
{ int64_t a[12] = { a0,a1,a2,a3,a4,a5,a6,a7,a8,a9,a10,a11 }; return mgen_new((void (*)(int64_t))(uintptr_t)body, a, 12); }

/* Method variants: a0 is the receiver pointer (self/cls), passed to the
   body as a real 2nd argument; a1.. are the ordinary params. */
int64_t __mojo_gen_new_m0(int64_t body, int64_t self)
{ int64_t a[1] = { self }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 1, 1); }

int64_t __mojo_gen_new_m1(int64_t body, int64_t self, int64_t a1)
{ int64_t a[2] = { self, a1 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 2, 1); }

int64_t __mojo_gen_new_m2(int64_t body, int64_t self, int64_t a1, int64_t a2)
{ int64_t a[3] = { self, a1, a2 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 3, 1); }

int64_t __mojo_gen_new_m3(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3)
{ int64_t a[4] = { self, a1, a2, a3 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 4, 1); }

/* Method slots 4..11: MAX_GEN_SLOTS is 12 parameters INCLUDING the
   receiver, so a method generator may ask for m11. Only m0..m3 were
   defined, and a method generator with five or more slots lowered fine
   and then failed at LINK on `__mojo_gen_new_m4` (measured on the
   c-analyzer `Declarations.__find`, 2026-12-01). */
int64_t __mojo_gen_new_m4(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3, int64_t a4)
{ int64_t a[5] = { self, a1, a2, a3, a4 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 5, 1); }
int64_t __mojo_gen_new_m5(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5)
{ int64_t a[6] = { self, a1, a2, a3, a4, a5 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 6, 1); }
int64_t __mojo_gen_new_m6(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6)
{ int64_t a[7] = { self, a1, a2, a3, a4, a5, a6 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 7, 1); }
int64_t __mojo_gen_new_m7(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7)
{ int64_t a[8] = { self, a1, a2, a3, a4, a5, a6, a7 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 8, 1); }
int64_t __mojo_gen_new_m8(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7, int64_t a8)
{ int64_t a[9] = { self, a1, a2, a3, a4, a5, a6, a7, a8 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 9, 1); }
int64_t __mojo_gen_new_m9(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7, int64_t a8, int64_t a9)
{ int64_t a[10] = { self, a1, a2, a3, a4, a5, a6, a7, a8, a9 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 10, 1); }
int64_t __mojo_gen_new_m10(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7, int64_t a8, int64_t a9, int64_t a10)
{ int64_t a[11] = { self, a1, a2, a3, a4, a5, a6, a7, a8, a9, a10 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 11, 1); }
int64_t __mojo_gen_new_m11(int64_t body, int64_t self, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6, int64_t a7, int64_t a8, int64_t a9, int64_t a10, int64_t a11)
{ int64_t a[12] = { self, a1, a2, a3, a4, a5, a6, a7, a8, a9, a10, a11 }; return mgen_new_impl((void (*)(int64_t))(uintptr_t)body, a, 12, 1); }

/* Called from inside the body (via __c) to read a stashed argument. */
int64_t
__mojo_gen_arg(int64_t coro, int64_t idx)
{
    MojoGen *g = (MojoGen *)__mojo_coro_env((MojoCoro *)(uintptr_t)coro);
    if (!g || idx < 0 || idx >= g->nargs) return 0;
    return g->args[idx];
}

/* Same, for a `double`-typed generator parameter: the argument's raw 64
   bits were stashed by a bit-cast at the `<base>_start` call site (see
   gimple_gen_coro.emit_c's arg_fwd), so reinterpret rather than convert.
   Symmetric with __mojo_coro_yield_d / <base>_value's memcpy unbox. */
double
__mojo_gen_arg_d(int64_t coro, int64_t idx)
{
    int64_t b = __mojo_gen_arg(coro, idx);
    double d;
    __builtin_memcpy(&d, &b, sizeof d);
    return d;
}

/* async-generator body: yield e -> is_wd=0, await's wait-descriptor ->
   is_wd=1, on the SAME channel (see mojo_coro.h). The consuming `async
   for` reads back __mojo_gen_last_yield_was_wd(coro) right after a
   resume to tell them apart. */
int64_t
__mojo_gen_yield_tagged(int64_t coro, int64_t val, int64_t is_wd)
{
    return __mojo_coro_yield_tagged((MojoCoro *)(uintptr_t)coro, val, (int)is_wd);
}

/* Takes a MojoGenerator handle (like _resume/_value/_destroy), not a raw
   MojoCoro -- consistent with every other <base>_* consumer entry point. */
int64_t
__mojo_gen_last_yield_was_wd(int64_t genHandle)
{
    MojoGen *g = (MojoGen *)(uintptr_t)genHandle;
    return (g && g->coro) ? __mojo_coro_last_yield_was_wd(g->coro) : 0;
}

/* yield e -- returns the value sent in by the next resume. Typed variants
   so gimple_gen_coro can pass a char* / double straight through without a
   codegen-inserted cast; all funnel to the one int64_t-box yield. */
int64_t
__mojo_coro_yield_i(int64_t coro, int64_t v)
{
    return __mojo_coro_yield((MojoCoro *)(uintptr_t)coro, v);
}

int64_t
__mojo_coro_yield_p(int64_t coro, int64_t v)
{
    return __mojo_coro_yield((MojoCoro *)(uintptr_t)coro, v);
}

int64_t
__mojo_coro_yield_d(int64_t coro, double v)
{
    int64_t bits;
    __builtin_memcpy(&bits, &v, sizeof bits);
    return __mojo_coro_yield((MojoCoro *)(uintptr_t)coro, bits);
}

void
__mojo_gen_set_return(int64_t coro, int64_t v)
{
    __mojo_coro_set_return((MojoCoro *)(uintptr_t)coro, v);
}

/* Typed async result channel (coro.py's _ASYNC_SETRET_SHIM). A `double` or
   `char *` return rides the same int64_t box as an int: bit-cast on the way
   in here, and bit-cast back by the matching __mojo_bits_* reader, so
   the awaiting side gets the value the callee returned, not its integer
   truncation or its pointer printed as a number. */
void
__mojo_gen_set_return_d(int64_t coro, double v)
{
    int64_t bits;
    __builtin_memcpy(&bits, &v, sizeof bits);
    __mojo_coro_set_return((MojoCoro *)(uintptr_t)coro, bits);
}

void
__mojo_gen_set_return_p(int64_t coro, char *v)
{
    __mojo_coro_set_return((MojoCoro *)(uintptr_t)coro, (int64_t)(uintptr_t)v);
}

/* The value a `x = yield <double>` receives. The yield shims all return the
   raw int64_t slot (that is the whole channel), so a DOUBLE-valued
   generator's body has to reinterpret those bits -- the exact inverse of
   `__mojo_coro_yield_d`'s bit-cast on the way out, and the same
   memcpy-unbox idiom `<base>_value` uses for a 'd' generator's yields.
   Without this, `x = yield 1.5` bound x to the raw bit pattern of whatever
   was sent and every later use of x computed on garbage. */
double
__mojo_gen_send_d(int64_t bits)
{
    double d;
    __builtin_memcpy(&d, &bits, sizeof d);
    return d;
}

/* `yield (a, b, ...)` -- box the slots into a MojoList (each stored as its
   raw int64_t bits, exactly the convention _emit_generator_tuple_unpack
   reads back via mojo_list_get_{int,str,...}) and hand the list pointer
   bits to the yield as one int64_t. */
extern void   *mojo_list_new(void);
extern void    mojo_list_append_int(void *, int64_t);
extern void    mojo_list_append_word(void *, int64_t);
extern void    mojo_mark_as_tuple(void *);

/* Each slot goes in through `mojo_list_append_word`: the stored word is the same raw bits
   `mojo_list_append_int` stored, but the slot's KIND is recorded as well (a string pointer, a
   None / bool / float box, a list), so a consumer that reads the yielded tuple dynamically -- a loop
   over the result of a call through a function value, or a generator that re-yields what it was given,
   or `list(gen)` -- spells a None as None and a string as a string instead of as an integer.
   The box is a TUPLE, so it is marked as one (see mojo_mark_as_tuple): without the mark, its repr
   was list brackets, `[[1, 2], 0]` for `([1, 2], 0)`. */
static int64_t
tuple_box(const int64_t *slots, int n)
{
    void *l = mojo_list_new();
    for (int i = 0; i < n; i++) mojo_list_append_word(l, slots[i]);
    mojo_mark_as_tuple(l);
    return (int64_t)(uintptr_t)l;
}

int64_t __mojo_tuple_box_2(int64_t a, int64_t b)
{ int64_t s[2] = { a, b }; return tuple_box(s, 2); }
int64_t __mojo_tuple_box_3(int64_t a, int64_t b, int64_t c)
{ int64_t s[3] = { a, b, c }; return tuple_box(s, 3); }
int64_t __mojo_tuple_box_4(int64_t a, int64_t b, int64_t c, int64_t d)
{ int64_t s[4] = { a, b, c, d }; return tuple_box(s, 4); }
int64_t __mojo_tuple_box_5(int64_t a, int64_t b, int64_t c, int64_t d, int64_t e)
{ int64_t s[5] = { a, b, c, d, e }; return tuple_box(s, 5); }
int64_t __mojo_tuple_box_6(int64_t a, int64_t b, int64_t c, int64_t d, int64_t e, int64_t f)
{ int64_t s[6] = { a, b, c, d, e, f }; return tuple_box(s, 6); }
int64_t __mojo_tuple_box_7(int64_t a, int64_t b, int64_t c, int64_t d, int64_t e, int64_t f, int64_t g)
{ int64_t s[7] = { a, b, c, d, e, f, g }; return tuple_box(s, 7); }
int64_t __mojo_tuple_box_8(int64_t a, int64_t b, int64_t c, int64_t d, int64_t e, int64_t f, int64_t g, int64_t h)
{ int64_t s[8] = { a, b, c, d, e, f, g, h }; return tuple_box(s, 8); }

/* ── tagged nested-tuple slots (cluster B) ───────────────────────────────
 * A generator `yield` whose tuple has a slot that is ITSELF a tuple with a
 * heterogeneous inner shape across sites (Lib/modulefinder.py's
 * `yield "store", (name,)` / `yield "absolute_import", (fromlist, name)` /
 * `yield "relative_import", (level, fromlist, name)`) boxes that inner
 * tuple as a MojoList carrying a runtime TYPE TAG next to each element:
 *
 *     [ tag0, word0, tag1, word1, ... ]        (2*K int64 slots)
 *
 * `word_i` is the element's raw 64-bit representation (int value, pointer,
 * or a double's IEEE bits), `tag_i` names its kind (below). The consumer
 * (`_emit_generator_tuple_unpack` + the tagged unpack path in
 * `_assign_target`) reads a name back via the `mojo_tagged_*` accessor
 * matching that name's own C type, so each per-branch unpack is correct
 * regardless of which yield site produced the value -- the reason plain
 * box-without-tags would silently miscompile. */
/* The tag values live in fire_coro.h now, beside the accessors that hand one
   back, so a caller reading `mojo_tagged_tag_dyn`'s answer has the vocabulary
   in the same declaration.  They were #defined here, which meant the only place
   that said what a tag means was a .c file nothing includes. */

extern void   *mojo_list_new(void);
extern void    mojo_list_append_int(void *, int64_t);
extern int64_t mojo_list_get_int(void *, int64_t);
extern int64_t mojo_list_len(void *);

/* The VALUE-view conversion's append/read-back entry points (see
   mojo_tagged_tuple_unbox below): each one records the slot's kind on the
   list it builds, which is what makes the result an ordinary Python tuple
   rather than a flat word array. */
extern void    mojo_list_append_str_kinded(void *, const char *);
extern void    mojo_list_append_double_kinded(void *, double, char);
extern void    mojo_list_append_kinded(void *, int64_t, char, char);
extern void    mojo_list_append_kinded_none(void *);
extern void    mojo_mark_as_tuple(void *);
extern double  mojo_double_from_bits(int64_t);

static int64_t
tuple_box_tagged(const int64_t *pairs, int k)
{
    void *l = mojo_list_new();
    for (int i = 0; i < k; i++) {
        mojo_list_append_int(l, pairs[2 * i]);      /* tag */
        mojo_list_append_int(l, pairs[2 * i + 1]);  /* word */
    }
    return (int64_t)(uintptr_t)l;
}

int64_t __mojo_tuple_box_tag_1(int64_t t0, int64_t v0)
{ int64_t s[2] = { t0, v0 }; return tuple_box_tagged(s, 1); }
int64_t __mojo_tuple_box_tag_2(int64_t t0, int64_t v0, int64_t t1, int64_t v1)
{ int64_t s[4] = { t0, v0, t1, v1 }; return tuple_box_tagged(s, 2); }
int64_t __mojo_tuple_box_tag_3(int64_t t0, int64_t v0, int64_t t1, int64_t v1, int64_t t2, int64_t v2)
{ int64_t s[6] = { t0, v0, t1, v1, t2, v2 }; return tuple_box_tagged(s, 3); }
int64_t __mojo_tuple_box_tag_4(int64_t t0, int64_t v0, int64_t t1, int64_t v1, int64_t t2, int64_t v2, int64_t t3, int64_t v3)
{ int64_t s[8] = { t0, v0, t1, v1, t2, v2, t3, v3 }; return tuple_box_tagged(s, 4); }
int64_t __mojo_tuple_box_tag_5(int64_t t0, int64_t v0, int64_t t1, int64_t v1, int64_t t2, int64_t v2, int64_t t3, int64_t v3, int64_t t4, int64_t v4)
{ int64_t s[10] = { t0, v0, t1, v1, t2, v2, t3, v3, t4, v4 }; return tuple_box_tagged(s, 5); }
int64_t __mojo_tuple_box_tag_6(int64_t t0, int64_t v0, int64_t t1, int64_t v1, int64_t t2, int64_t v2, int64_t t3, int64_t v3, int64_t t4, int64_t v4, int64_t t5, int64_t v5)
{ int64_t s[12] = { t0, v0, t1, v1, t2, v2, t3, v3, t4, v4, t5, v5 }; return tuple_box_tagged(s, 6); }
int64_t __mojo_tuple_box_tag_7(int64_t t0, int64_t v0, int64_t t1, int64_t v1, int64_t t2, int64_t v2, int64_t t3, int64_t v3, int64_t t4, int64_t v4, int64_t t5, int64_t v5, int64_t t6, int64_t v6)
{ int64_t s[14] = { t0, v0, t1, v1, t2, v2, t3, v3, t4, v4, t5, v5, t6, v6 }; return tuple_box_tagged(s, 7); }
int64_t __mojo_tuple_box_tag_8(int64_t t0, int64_t v0, int64_t t1, int64_t v1, int64_t t2, int64_t v2, int64_t t3, int64_t v3, int64_t t4, int64_t v4, int64_t t5, int64_t v5, int64_t t6, int64_t v6, int64_t t7, int64_t v7)
{ int64_t s[16] = { t0, v0, t1, v1, t2, v2, t3, v3, t4, v4, t5, v5, t6, v6, t7, v7 }; return tuple_box_tagged(s, 8); }

int64_t mojo_double_bits(double d)
{ int64_t w; __builtin_memcpy(&w, &d, 8); return w; }

static int64_t
_tagged_word(int64_t box, int64_t p)
{
    if (p < 0 || 2 * p + 1 >= mojo_list_len((void *)(uintptr_t)box)) return 0;
    return mojo_list_get_int((void *)(uintptr_t)box, 2 * p + 1);
}
static int64_t
_tagged_tag(int64_t box, int64_t p)
{
    if (p < 0 || 2 * p >= mojo_list_len((void *)(uintptr_t)box)) return MOJO_TAG_NONE;
    return mojo_list_get_int((void *)(uintptr_t)box, 2 * p);
}
int64_t mojo_tagged_int(int64_t box, int64_t p)
{ return _tagged_tag(box, p) == MOJO_TAG_INT ? _tagged_word(box, p) : 0; }
int64_t mojo_tagged_word_dyn(int64_t box, int64_t p)
{ return _tagged_word(box, p); }
int64_t mojo_tagged_tag_dyn(int64_t box, int64_t p)
{ return _tagged_tag(box, p); }
char *mojo_tagged_str(int64_t box, int64_t p)
{ return _tagged_tag(box, p) == MOJO_TAG_STR ? (char *)(uintptr_t)_tagged_word(box, p) : NULL; }
int64_t mojo_tagged_list(int64_t box, int64_t p)
{ int64_t t = _tagged_tag(box, p); return (t == MOJO_TAG_LIST) ? _tagged_word(box, p) : 0; }
double mojo_tagged_double(int64_t box, int64_t p)
{
    int64_t t = _tagged_tag(box, p);
    if (t != MOJO_TAG_DOUBLE) return 0.0;
    int64_t w = _tagged_word(box, p);
    double d; __builtin_memcpy(&d, &w, 8);
    return d;
}

/* The Python-VALUE view of a tagged nested-tuple box: a fresh, tuple-marked
   `MojoList *` whose every slot is appended under its OWN kind, so print/repr,
   `len`, indexing, iteration and destructuring all see an ordinary tuple and
   need to know nothing about the `[tag, word, ...]` layout.

   This is the ONE conversion, done where the box is consumed
   (`_emit_generator_tuple_unpack`'s nested-slot arm); the alternative — teaching
   every ordinary tuple consumer about the private layout — is what the flat
   tag list used to leak into, and it printed `[0, 1, 0, 2]` for `(1, 2)`.
   `mojo_tagged_*` stay as the raw accessors for callers that read a box
   element-by-element; this hands back a value they can stop needing.

   Returns the tuple's bits as an int64_t, matching the rest of this seam. */
int64_t
mojo_tagged_tuple_unbox(int64_t box)
{
    void *out = mojo_list_new();
    int64_t pairs = box ? mojo_list_len((void *)(uintptr_t)box) / 2 : 0;
    for (int64_t i = 0; i < pairs; i++) {
        int64_t t = _tagged_tag(box, i);
        int64_t w = _tagged_word(box, i);
        switch (t) {
        case MOJO_TAG_STR:
            mojo_list_append_str_kinded(out, (const char *)(uintptr_t)w);
            break;
        case MOJO_TAG_DOUBLE:
            mojo_list_append_double_kinded(out, mojo_double_from_bits(w), 'i');
            break;
        case MOJO_TAG_LIST:
            /* A nested container travels as its pointer word; the slot's kind
               is what makes the repr recurse into it instead of printing the
               address as a decimal. */
            mojo_list_append_kinded(out, w, 'l' /* MOJO_KIND_LIST */, 'i');
            break;
        case MOJO_TAG_NONE:
            mojo_list_append_kinded_none(out);
            break;
        case MOJO_TAG_INT:
        default:
            mojo_list_append_int(out, w);
            break;
        }
    }
    mojo_mark_as_tuple(out);
    return (int64_t)(uintptr_t)out;
}

/* resume: 1 = produced a value (read via __mojo_gen_value), 0 = done. On an
   uncaught exception in the body, __mojo_coro_resume re-raises here (live
   stack) -- so a 0 return is always genuine exhaustion by the time we see
   it, matching the ordinary consumers' mojo_exc_pending check contract. */
int64_t
__mojo_gen_resume(int64_t gen, int64_t send)
{
    MojoGen *g = (MojoGen *)(uintptr_t)gen;
    if (!g || g->done) return 0;
    extern int64_t mojo_box_none(void);
    if (!g->started) {
        if (send != mojo_box_none()) {
            mojo_exc_type_set(348628165);
            mojo_exc_msg_set((char *)"can't send non-None value to a just-started generator");
            mojo_exc_pending_set(1);
            mojo_raise();
            return 0;
        }
        g->started = 1;
    }
    int64_t out = 0;
    if (!g->started_once) { g->started_once = 1; mojo_frame_set_resuming(gen); }
    int r = __mojo_coro_resume(g->coro, send, &out);
    mojo_frame_set_resuming(0);
    if (r == 1) { g->value = out; return 1; }
    g->retval = out;
    g->done = 1;
    return 0;
}


/* ── gi_frame ─────────────────────────────────────────────────────────────
   The generator's frame object (runtime/fire_runtime.c, mojo_frame_for_gen): a heap record
   naming this generator, refreshed from the frame records the parked coroutine holds. State for
   `frame.clear()`: 0 not started, 1 suspended, 2 running, 3 finished. */
extern int64_t (*_mojo_gen_state_hook)(int64_t);
extern int64_t mojo_frame_for_gen(int64_t gen, int64_t old_word, const char *name, const char *file,
                                  int64_t firstlineno, int64_t lineno);
extern int     mojo_coro_slice_peek(void *snap, const char **name, const char **file, int64_t *first, int64_t *line);
extern void   *__mojo_coro_slice_of(MojoCoro *c);
extern int     __mojo_coro_is_running(MojoCoro *c);

int64_t
__mojo_gen_state(int64_t gen)
{
    MojoGen *g = (MojoGen *)(uintptr_t)gen;
    if (!g || g->done) return 3;
    if (!g->started) return 0;
    return __mojo_coro_is_running(g->coro) ? 2 : 1;
}

int64_t
__mojo_gen_frame(int64_t gen)
{
    MojoGen *g = (MojoGen *)(uintptr_t)gen;
    if (!g || g->done) return 0;        /* an exhausted generator's gi_frame is None */
    const char *name = 0, *file = 0; int64_t first = 0, line = 0;
    if (!mojo_coro_slice_peek(__mojo_coro_slice_of(g->coro), &name, &file, &first, &line))
        name = 0;
    g->frame = mojo_frame_for_gen(gen, g->frame, name, file, first, line);
    _mojo_gen_state_hook = __mojo_gen_state;
    return g->frame;
}


/* A finished generator/coroutine is about to raise StopIteration: attach its `return` value (when
   the body had a valued return) so `ex.value` reads it. Called right after mojo_exc_type_set. */
void
__mojo_gen_stop_value(int64_t gen)
{
    MojoGen *g = (MojoGen *)(uintptr_t)gen;
    if (g && __mojo_coro_has_return(g->coro))
        mojo_exc_value_set(g->retval);
}

int64_t __mojo_gen_value(int64_t gen)
{ MojoGen *g = (MojoGen *)(uintptr_t)gen; return g ? g->value : 0; }

int64_t __mojo_gen_retval(int64_t gen)
{
    if (mgen_reg_has(gen)) {
        MojoGen *g = (MojoGen *)(uintptr_t)gen;
        return g ? g->retval : 0;
    }
    /* A C++-coroutine handle (mixed-backend asyncio.run): its result
     * word lives behind the dyn ops, not in a MojoGen slot. Reading
     * the cast pointer blindly returned promise bytes as the value. */
    {
        const mojo_dyn_async_ops_t *ops = mojo_dyn_lookup_h(gen);
        if (ops) return ops->value_word((void *)(uintptr_t)gen);
    }
    return 0;
}

/* The typed readers for the same channel (see __mojo_gen_set_return_d). They
   take the raw int64_t slot read, so one bit-cast serves every awaiting site
   (__mojo_gen_retval, __mojo_async_await_task, ...). */
double __mojo_bits_d(int64_t bits)
{
    double d;
    __builtin_memcpy(&d, &bits, sizeof d);
    return d;
}

_Bool __mojo_bits_b(int64_t bits)
{ return (_Bool)bits; }

char *__mojo_bits_p(int64_t bits)
{ return (char *)(uintptr_t)bits; }

/* throw(exc) into a suspended generator. */
int64_t
__mojo_gen_throw(int64_t gen, int64_t exc_type, int64_t exc_msg, int64_t exc_obj)
{
    MojoGen *g = (MojoGen *)(uintptr_t)gen;
    if (!g || g->done) return 0;
    int64_t out = 0;
    int r = __mojo_coro_throw(g->coro, exc_type, (char *)(uintptr_t)exc_msg,
                              (void *)(uintptr_t)exc_obj, &out);
    if (r == 1) { g->value = out; return 1; }
    g->retval = out; g->done = 1;
    return 0;
}

/* Drop a coroutine's scheduler-table entries when its handle is
   destroyed/closed (fire_async_sched.c, Option B step 1). Weak: this TU
   also links without fire_async_sched.c (standalone/scaffold links), and
   a hard reference broke those links before (see the dyn-registry note
   above) -- an absent symbol simply skips the forget. */
__attribute__((weak)) extern void __mojo_async_forget_coro(MojoCoro *);

void
__mojo_gen_destroy(int64_t gen)
{
    MojoGen *g = (MojoGen *)(uintptr_t)gen;
    if (!g) return;
    mgen_reg_del(gen);
    if (__mojo_async_forget_coro) __mojo_async_forget_coro(g->coro);
    __mojo_coro_destroy(g->coro);
    free(g);
}

/* close(): throw GeneratorExit into the generator at its suspend point so a
   `try`/`finally` holding a resource in the body runs its cleanup even when
   the generator is abandoned part-way (real Python's `gen.close()`), then
   mark it finished. The GeneratorExit tag is passed in rather than computed
   here because this runtime does not own the exception-tag scheme — the
   codegen does (`_exc_type_id`, a CRC of the class name, so parallel module
   compiles agree; see its own docstring). Using the codegen's tag (rather
   than this file's own MOJO_TAG_GENERATOREXIT) is what lets a compiled
   `except GeneratorExit:` handler actually match it.
   Returns 1 if the body yielded AGAIN instead of exiting, which real Python
   reports as "RuntimeError: generator ignored GeneratorExit"; the caller
   decides what to do about it. The handle itself is NOT freed: close() ends
   the generator, it does not invalidate the caller's reference to it — the
   same distinction __mojo_gen_destroy (a real free) draws. */
extern void mojo_exc_type_set(int64_t);
extern void mojo_exc_msg_set(char *);
/* `mojo_raise` itself is declared further down with the exception-tag block;
 * C needs it before first use, so forward-declare it here too (a repeated
 * `extern` declaration of the same function is legal C). */
extern void mojo_raise(void);
extern void mojo_exc_msg_set(char *);
extern void mojo_exc_obj_set(void *);
extern void mojo_exc_pending_set(int);

int64_t
__mojo_gen_close(int64_t gen, int64_t ge_type)
{
    MojoGen *g = (MojoGen *)(uintptr_t)gen;
    if (!g || g->done) return 0;
    /* A LOCAL landing pad around the injection. close() is an ordinary,
       non-exceptional way to end a generator: real Python swallows the
       GeneratorExit it throws in, and so must this. Without the pad the
       body's unwind longjmps straight past the caller and a program with
       no `except GeneratorExit` dies with an unhandled-exception abort
       (verified: the cleanup ran, then "Unhandled exception:" and a
       non-zero exit). The frame is pushed exactly the way generated
       try/except code pushes one (`_mojo_exc_top` bump + setjmp), and
       popped again on both the normal and the unwind path. */
    int saved_top = _mojo_exc_top;
    if (saved_top + 1 >= MOJO_EXC_STACK_MAX) return 0;
    _mojo_exc_top = saved_top + 1;
    /* Like every other level, the pad must own a CURRENT checkpoint, or a
       raise landing here would unwind with a stale one (the trampoline's
       pad records its own; see mojo_cleanup_pad_checkpoint). */
    mojo_cleanup_pad_checkpoint(_mojo_exc_top, 0);
    volatile int64_t ignored = 0;
    if (setjmp(_mojo_exc_stack[_mojo_exc_top]) == 0) {
        int64_t out = 0;
        int r = __mojo_coro_throw(g->coro, ge_type, (char *)0, (void *)0, &out);
        ignored = (r == 1) ? 1 : 0;
    }
    _mojo_exc_top = saved_top;
    /* The unwind left the GeneratorExit in the global exception state;
     * clear it so nothing downstream mistakes it for a live exception. */
    mojo_exc_type_set(0);
    mojo_exc_msg_set(0);
    mojo_exc_obj_set(0);
    mojo_exc_pending_set(0);
    /* The throw resumed the coro out of any park, so scheduler entries
       naming it (a futwait/taskwait recorded before close) are stale:
       drop them visibly to every copy sharing the tables -- a later
       wakeup must never ready_push this coro behind the caller's back.
       (A coro that yielded again under GeneratorExit is likewise no
       longer parked on whatever it awaited when close() found it.) */
    if (__mojo_async_forget_coro) __mojo_async_forget_coro(g->coro);
    g->done = 1;
    return ignored;
}

/* "Detached async" (bugs/hard/CODEGEN_coro_detached_async_take_handle.md):
   the stack-switch equivalent of mojo_coro_resume_generic (runtime/
   mojo_async_runtime.cpp) -- a `void (*)(int64_t)` resume primitive that
   drives a coroutine ONE resume step, matching the signature
   AsyncRT_DeviceContext_enqueueHostFunction(Range) (runtime/
   mojo_async_runtime.h) expects for its resume_fn argument. Substituted in
   for `_coro_resume_fn` by gimple_codegen.py's BUILTIN_VALUE_MAP override
   when MOJO_CORO=stackswitch (gimple_gen_coro.py); `__mojo_gen_destroy`
   above already has the exact `void (*)(int64_t)` shape needed for
   `_coro_destroy_fn` as-is, so no separate wrapper is needed for that one.
   Callers of this path only ever hand it a coroutine whose body has no
   internal suspension point of its own (device_context.mojo's `wrapper()`
   closures, gated by gimple_gen_coro's ordinary async eligibility -- no
   `await` in the body), so one resume() always drives it to completion,
   same honesty argument as the cpp-path stub. */
void
__mojo_gen_resume_once(int64_t gen)
{
    /* A plain resume: the just-started check in `__mojo_gen_resume` refuses
       anything other than the shared None box (a raw 0 is the integer 0). */
    (void)__mojo_gen_resume(gen, mojo_box_none());
}

/* Nested-async mutable closure capture (bugs/hard/CODEGEN_coro_nested_
   async_closure_capture.md) -- v0: a plain int64_t heap box, one malloc'd
   cell per captured outer local. Handles are plain int64_t (never a raw
   pointer type), matching every other cross-boundary handle in this file,
   so the -fgimple-compiled enclosing function and coroutine body can both
   pass the handle around as an ordinary scalar. No free() -- the box's
   lifetime is exactly one call of the enclosing (ordinary) function, and
   this is a small, bounded, deliberate leak for v0 (same simplification
   this codegen already accepts for other short-lived handles); a real
   lifetime-tracked free is future work, not required for correctness of
   the captured VALUE. */
int64_t
__mojo_box_new_i64(int64_t init)
{
    int64_t *p = (int64_t *)malloc(sizeof(int64_t));
    if (p) *p = init;
    return (int64_t)(uintptr_t)p;
}

int64_t
__mojo_box_get_i64(int64_t box)
{
    return box ? *(int64_t *)(uintptr_t)box : 0;
}

void
__mojo_box_set_i64(int64_t box, int64_t v)
{
    if (box) *(int64_t *)(uintptr_t)box = v;
}

/* Typed variants of the nested-async capture box (Increment C): a captured
   outer local that is a `Float64`/`Float32` (double cell) or a
   `String`/`StringLiteral` (char * cell). The HANDLE stays a plain int64_t
   (the malloc'd cell address) exactly like the i64 box, so the hidden
   trailing param threading is unchanged; only the element type differs. */
int64_t
__mojo_box_new_d(double init)
{
    double *p = (double *)malloc(sizeof(double));
    if (p) *p = init;
    return (int64_t)(uintptr_t)p;
}

double
__mojo_box_get_d(int64_t box)
{
    return box ? *(double *)(uintptr_t)box : 0.0;
}

void
__mojo_box_set_d(int64_t box, double v)
{
    if (box) *(double *)(uintptr_t)box = v;
}

int64_t
__mojo_box_new_p(char *init)
{
    char **p = (char **)malloc(sizeof(char *));
    if (p) *p = init;
    return (int64_t)(uintptr_t)p;
}

char *
__mojo_box_get_p(int64_t box)
{
    return box ? *(char **)(uintptr_t)box : (char *)0;
}

void
__mojo_box_set_p(int64_t box, char *v)
{
    if (box) *(char **)(uintptr_t)box = v;
}

/* ── async def / await bridge (runtime/mojo_async_sched.c) ────────────── */
#include "fire_wd.h"

extern uint64_t __mojo_async_now_ns(void);
extern void     __mojo_async_run(MojoCoro *c);
extern void     __mojo_async_run_until_complete(void);
extern void     __mojo_async_task_register(MojoCoro *coro, int64_t genHandle);
extern int      __mojo_async_task_is_registered(int64_t genHandle);

/* `create_task(f(...))`: f() already built the MojoGen handle; enqueue its
   coroutine onto the shared scheduler ready queue so sibling tasks run
   concurrently (bugs/COMPILE_FAIL_asyncio_queues.md gap 3). */
void
__mojo_async_task_schedule(int64_t genHandle)
{
    MojoGen *g = (MojoGen *)(uintptr_t)genHandle;
    if (!g || !g->coro || g->done) return;
    __mojo_async_task_register(g->coro, genHandle);
}


/* Called by the scheduler (mojo_async_sched.c finalize_task) when a
   registered task coroutine runs off the end: publish its result onto the
   MojoGen handle so a subsequent __mojo_async_await_task / __mojo_gen_retval
   reads it. */
void
__mojo_gen_finalize(int64_t genHandle, int64_t retbox)
{
    MojoGen *g = (MojoGen *)(uintptr_t)genHandle;
    if (!g || g->done) return;
    g->retval = retbox;
    g->done = 1;
}

/* `await asyncio.sleep(secs)` -- called from inside a lowered async body
   with its own __c; suspends until secs have elapsed. */
void
__mojo_async_await_sleep(int64_t coro, double secs)
{
    uint64_t wake = __mojo_async_now_ns() + (uint64_t)(secs * 1e9);
    __mojo_coro_yield_tagged((MojoCoro *)(uintptr_t)coro, mojo_wd_make(MOJO_WD_SLEEP, (int64_t)wake), 1);
}

/* `await asyncio.sock_recv(fd)` -- reads ONE byte once fd is readable,
   matching the existing cpp-path _mojoasync_SockRecvAwaiter exactly:
   returns the byte value on success, -1 on EOF (peer closed), -2 on a
   real read error. */
int64_t
__mojo_async_await_sock_recv(int64_t coro, int64_t fd)
{
    __mojo_coro_yield_tagged((MojoCoro *)(uintptr_t)coro, mojo_wd_make(MOJO_WD_READ, fd), 1);
    unsigned char c;
    ssize_t n = read((int)fd, &c, 1);
    if (n == 1) return (int64_t)c;
    if (n == 0) return (int64_t)-1;
    return (int64_t)-2;
}

/* `asyncio.iscoroutine(x)` / `asyncio.isawaitable(x)` — the same question
 * `__mojo_async_run_gen` asks before it drives anything, as a predicate of its
 * own so the source can ask it too. The check is the registry lookup, not the
 * cast: a value that is not a live handle is 0, which is CPython's own answer
 * for `iscoroutine`, and there is no reinterpreting of an arbitrary int64_t
 * into a `MojoGen *` to get there (nothing is read out of it).
 *
 * This is what makes `if asyncio.iscoroutine(result): asyncio.run(result)` --
 * the idiom `Android/android.py` writes -- mean what it says. Before it, the
 * predicate had no lowering at all and answered `False` for a value that
 * really was a coroutine, so the guard the source wrote evaluated backwards:
 * silent, exit 0, no diagnostic. */
_Bool
__mojo_async_iscoroutine(int64_t genHandle)
{
    if (mgen_reg_has(genHandle)) return 1;
    /* A C++-coroutine handle is a coroutine too (mixed-backend
     * `asyncio.iscoroutine(x)` over a C++-lowered async def's result
     * answered False here, inverting the guard's meaning). */
    return mojo_dyn_lookup_h(genHandle) ? 1 : 0;
}

/* `asyncio.run(f())`'s bridge: genHandle is the MojoGenerator f() already
   constructed (via the ordinary __mgco_f_start call, routed there because
   f is registered in _generator_api). Drive its underlying MojoCoro to
   completion through the scheduler, then make the handle's own bookkeeping
   agree (so a subsequent __mojo_gen_retval(genHandle) reads the right
   value) -- __mojo_async_run resumes the raw MojoCoro directly (bypassing
   MojoGen's own resume/value tracking, which only matters for the
   intermediate wait-descriptor forwarding, not the final result: the body
   itself already stored the real return box on the MojoCoro via
   __mojo_gen_set_return -> __mojo_coro_set_return). */
void
__mojo_async_run_gen(int64_t genHandle)
{
    MojoGen *g = (MojoGen *)(uintptr_t)genHandle;
    /* Coroutine-or-not, decided HERE rather than trusted from the caller.
     * `asyncio.run(x)` lowers to this call for a bare call AND for a name
     * the enclosing function bound from a coroutine-producing call; the
     * static inference for the second form (`_scan_handle_vars`) covers
     * same-module, statically-named callees only, so this is the half that
     * makes the whole bridge safe rather than merely usually-right. Before
     * the live-handle registry existed, a non-handle integer or string
     * pointer was cast straight to `MojoGen *` and `g->done` read out of
     * arbitrary memory. Python's own answer for a non-coroutine argument is
     * `ValueError: a coroutine was expected`; match it, so a program that
     * passes the wrong thing fails the same way on both paths. */
    if (!mgen_reg_has(genHandle)) {
        /* Mixed-backend handle: a C++-coroutine handle (registered in
         * the dyn registry, not this one) driven from stack-switch
         * code -- `asyncio.run(cpp_async_fn())` in a default-backend
         * program. Drive it on its own scheduler synchronously; its
         * exception is staged back into the SS exception state and
         * re-raised here, so the SS caller's handler sees it exactly
         * as an SS body's own raise. The dyn record stays registered
         * afterwards (the caller's __mojo_gen_retval reads through
         * it), matching the mgen path's no-destroy ownership. */
        const mojo_dyn_async_ops_t *ops = mojo_dyn_lookup_h(genHandle);
        if (ops && !ops->is_stackswitch && p_mojo_sched_ready && p_mojo_sched_run) {
            void *hv = (void *)(uintptr_t)genHandle;
            p_mojo_sched_ready(hv);
            p_mojo_sched_run();
            {
                int64_t tid = 0;
                char *msg = 0;
                void *obj = 0;
                if (ops->take_exc(hv, &tid, &msg, &obj)) {
                    mojo_exc_type_set(tid);
                    mojo_exc_msg_set(msg);
                    mojo_exc_obj_set(obj);
                    mojo_exc_pending_set(1);
                    mojo_raise();
                    return;
                }
            }
            if (!ops->is_done(hv)) {
                mojo_raise_type_error(
                    (char *)"awaited coroutine did not complete");
                return;
            }
            return;
        }
        /* 663468903 == gimple_codegen's `_exc_type_id('ValueError')` --
           `_crc32_str("ValueError") & 0x7fffffff`. Spelled as the number
           because this file cannot call the codegen's own hash, and the
           value has to match exactly for a compiled `except ValueError:` to
           catch this. Same convention as the MOJO_EXC_TAG_* block below. */
        mojo_exc_type_set(663468903);
        mojo_exc_msg_set("a coroutine was expected");
        mojo_raise();
        return;
    }
    if (g->done) return;
    if (__mojo_async_task_is_registered(genHandle)) {
        /* Eagerly scheduled at create_task() time -- it is already on the
           scheduler's ready queue. Just drain the loop (which also drives
           every sibling task); finalize_task publishes g->retval/g->done. */
        __mojo_async_run_until_complete();
    } else {
        __mojo_async_run(g->coro);
    }
    if (!g->done) {
        g->retval = __mojo_coro_return_value(g->coro);
        g->done = 1;
    }
}

/* `await <task>` where <task> came from create_task(): the task coroutine
   was scheduled onto the ready queue at creation. Park this coroutine on
   it (MOJO_WD_TASK, payload = the task's MojoCoro* bits) until the
   scheduler's finalize_task publishes its result. Returns the task's
   return box. */
int64_t
__mojo_async_await_task(int64_t coro, int64_t genHandle)
{
    MojoGen *g = (MojoGen *)(uintptr_t)genHandle;
    if (!g) return 0;
    while (!g->done) {
        __mojo_coro_yield_tagged((MojoCoro *)(uintptr_t)coro,
                                 mojo_wd_make(MOJO_WD_TASK,
                                              (int64_t)(uintptr_t)g->coro), 1);
    }
    return g->retval;
}

/* ── Awaitable protocol: Future / Event handles ───────────────────────────
   The real asyncio suspension primitive: an allocatable handle with a
   waiter list. `await <future>` parks the current coroutine on the handle
   (MOJO_WD_FUTURE wait-descriptor -- the scheduler does NOT reschedule it);
   `future.set_result(v)` / `event.set()` from ANY other coroutine (or from
   ordinary synchronous code, e.g. Queue.put_nowait waking a blocked
   getter) records the result and schedules every parked waiter back onto
   the scheduler's ready queue. All handles are plain int64_t, like every
   other cross-boundary handle in this file.

   Event is the same object with result unused: it stays "done" once set
   (so a wait() after set() returns immediately), and clear() re-arms it. */
extern void __mojo_async_notify_future(int64_t future_handle);

/* Exception-class tags -- must match GimpleGen._exc_type_id
   (`(zlib.crc32(b"Name") & 0x7fffffff) or 1`). */
#define _MOJO_EXC_TAG_EXCEPTION       2100825294
#define _MOJO_EXC_TAG_CANCELLEDERROR   760980751

extern void    mojo_exc_type_set(int64_t);
extern void    mojo_exc_msg_set(char *);
extern void    mojo_raise(void);

typedef struct MojoFutureCB {
    int64_t              cb;      /* callback handle (see __mojo_future_invoke_callback) */
    int64_t              tag;     /* 0 = bare fn ptr, 1 = MojoBoundMethod* / closure */
    struct MojoFutureCB *next;
} MojoFutureCB;

/* Prefix mirror of runtime/fire_runtime.h's MojoBoundMethod -- a method or
   capturing closure referenced as a value: { fn, self, boxes, nboxes }. This
   TU only reads fn and self (the leading fields, same layout), so it needs
   neither the trailing box list nor the whole runtime header. */
typedef struct { void *fn; void *self; } MojoCoroBoundMethod;

typedef struct MojoFuture {
    int          done;           /* resolved: result OR exception OR cancelled */
    int          cancelled;
    int          has_exc;
    int64_t      result;
    int64_t      exc_type;       /* _exc_type_id tag, when has_exc */
    char        *exc_msg;
    MojoFutureCB *callbacks;     /* done-callback list, LIFO; fired on resolve */
    /* C++-side waiters (`await fut` in a cpp body parks the awaiting
     * coroutine_handle here via `__mojo_future_park_waiter`; resolve
     * schedules each back on the cpp ready queue). The SS side parks
     * via WD_FUTURE + the shared futwait table instead and never
     * touches this list. `magic` stamps every allocation from
     * `__mojo_future_new` so the cpp DynAwaiter can tell a future
     * handle word from a coroutine handle word (the two word
     * families share the int64_t channel at `await <value>` sites). */
    int64_t     *waiters;
    int          nwaiters;
    int          waiters_cap;
    uint32_t     magic;
} MojoFuture;

#define MOJO_FUTURE_MAGIC 0x4D4F4646u /* 'MOJO' */

/* Invoke one recorded done-callback, dispatching on the handle-kind `tag`
   the codegen emitted alongside it (gimple_gen_coro._done_callback_tag /
   gimple_gen_methods._future_callback_tag):

     tag 0 -- bare C function pointer: a top-level `def cb(fut)` passed by
       name, or a non-capturing nested closure. Both lower to a
       `_funcptr_<csym>` / `void *` value; call it `((void(*)(int64_t))h)
       (fut)`, matching asyncio's `callback(fut)` signature.

     tag 1 -- MojoBoundMethod* : a bound method `self.on_done`, or a
       capturing closure (env carried as `self`). Lowered via
       `mojo_bound_method_new(fn, self)`; invoke as `fn(self, fut)` -- the
       same "self, then N ordinary args" convention every compiled method
       uses, i.e. runtime/fire_runtime.h's mojo_bound_method_call_1.

   A NULL / obviously-non-pointer handle is ignored. */
void
__mojo_future_invoke_callback(int64_t cb, int64_t tag, int64_t future_handle)
{
    if (cb <= 0xffff) return;
    if (tag == 1) {
        MojoCoroBoundMethod *bm = (MojoCoroBoundMethod *)(uintptr_t)cb;
        ((int64_t (*)(void *, int64_t))bm->fn)(bm->self, future_handle);
        return;
    }
    void (*fn)(int64_t) = (void (*)(int64_t))(uintptr_t)cb;
    fn(future_handle);
}

static void
future_fire_callbacks(int64_t h, MojoFuture *f)
{
    MojoFutureCB *cb = f->callbacks;
    f->callbacks = NULL;
    while (cb) {
        MojoFutureCB *nx = cb->next;
        __mojo_future_invoke_callback(cb->cb, cb->tag, h);
        free(cb);
        cb = nx;
    }
}

/* Common resolution path for set_result / set_exception / cancel: wake
   every parked awaiter first (so it is on the ready queue), then run the
   done-callbacks. SS waiters wake through the shared futwait table
   (`__mojo_async_notify_future`); cpp waiters (coroutine_handle
   addresses parked by the cpp DynAwaiter) are scheduled back on the
   cpp ready queue through the same dlsym-resolved
   `mojo_async_schedule_ready` the SS-side drivers use -- the copy
   that matters is the awaiting coroutine's own, which the
   RTLD_DEFAULT order returns first. */
static void
future_resolve(int64_t h, MojoFuture *f)
{
    __mojo_async_notify_future(h);
    if (f->nwaiters > 0) {
        int64_t *waiters = f->waiters;
        int n = f->nwaiters;
        f->waiters = NULL;
        f->nwaiters = 0;
        f->waiters_cap = 0;
        mojo_dyn_resolve();
        if (p_mojo_sched_ready) {
            int i;
            for (i = 0; i < n; i++)
                p_mojo_sched_ready((void *)(uintptr_t)waiters[i]);
        }
        free(waiters);
    }
    future_fire_callbacks(h, f);
}

int64_t
__mojo_future_new(void)
{
    MojoFuture *f = (MojoFuture *)calloc(1, sizeof *f);
    if (f) f->magic = MOJO_FUTURE_MAGIC;
    return (int64_t)(uintptr_t)f;
}

/* Is `h` a future handle word? Alignment + size floor first (the
 * usual small-int/string-word guards), then the allocation magic.
 * Reading the magic through a foreign-but-mapped word is the same
 * accepted risk as the SS handle shape proof in
 * `__mojo_async_run_ss_value` (documented there); a word that is
 * not a future simply fails the magic check. */
int64_t
__mojo_future_is_handle(int64_t h)
{
    MojoFuture *f;
    if (h < 65536 || (h & 7)) return 0;
    f = (MojoFuture *)(uintptr_t)h;
    return f->magic == MOJO_FUTURE_MAGIC;
}

/* Park a cpp coroutine (its coroutine_handle address) on this future:
 * `future_resolve` schedules it back when the future resolves. */
void
__mojo_future_park_waiter(int64_t h, int64_t waiter)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    if (!f || f->done || !waiter) return;
    if (f->nwaiters >= f->waiters_cap) {
        int cap = f->waiters_cap ? f->waiters_cap * 2 : 4;
        int64_t *nw = (int64_t *)realloc(f->waiters, (size_t)cap * sizeof(int64_t));
        if (!nw) return;
        f->waiters = nw;
        f->waiters_cap = cap;
    }
    f->waiters[f->nwaiters++] = waiter;
}

/* The cpp awaiter's read side (see `__mojo_async_await_future` for the
 * SS twin): on a resolved future, hand back the result word and
 * report a pending exception through the out-params (exc_type 0 =
 * none; a cancelled future reports the CancelledError tag with an
 * empty message, exactly as the SS await re-raises it). */
int64_t
__mojo_future_wait_result(int64_t h, int64_t *exc_type, char **exc_msg)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    *exc_type = 0;
    *exc_msg = NULL;
    if (!f) return 0;
    if (f->cancelled) {
        *exc_type = _MOJO_EXC_TAG_CANCELLEDERROR;
        *exc_msg = (char *)"";
        return 0;
    }
    if (f->has_exc) {
        *exc_type = f->exc_type;
        *exc_msg = f->exc_msg;
        return 0;
    }
    return f->result;
}

int64_t
__mojo_future_done(int64_t h)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    return f && f->done;
}

int64_t
__mojo_future_result(int64_t h)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    return f ? f->result : 0;
}

void
__mojo_future_set_result(int64_t h, int64_t val)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    if (!f || f->done) return;
    f->done   = 1;
    f->result = val;
    /* Wake every top-level coroutine the scheduler parked on this handle
       (it re-drives its await chain, which re-enters __mojo_async_await_
       future -> now f->done -> returns the result). */
    future_resolve(h, f);
}

/* (1) exception slot -- `fut.set_exception(Exc("msg"))` / `fut.exception()`.
   The codegen hook lowers the argument the same way `raise` does: an
   exception-class name to its _exc_type_id tag, a string message to a
   char*. `exception()` returns the tag (truthy when an exception is set),
   0 otherwise. `await fut` re-raises it on the awaiting coroutine's own
   stack (see __mojo_async_await_future). */
void
__mojo_future_set_exception(int64_t h, int64_t exc_type, char *msg)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    if (!f || f->done) return;
    f->done     = 1;
    f->has_exc  = 1;
    f->exc_type = exc_type ? exc_type : _MOJO_EXC_TAG_EXCEPTION;
    f->exc_msg  = msg;
    future_resolve(h, f);
}

int64_t
__mojo_future_exception(int64_t h)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    return (f && f->has_exc) ? f->exc_type : 0;
}

/* (2) cancelled state -- `fut.cancel()` / `fut.cancelled()` /
   `fut.set_running_or_notify_cancel()`. cancel() resolves the future
   (returns 1 if it took effect, 0 if it was already resolved);
   `await fut` on a cancelled future raises CancelledError. */
int64_t
__mojo_future_cancel(int64_t h)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    if (!f || f->done) return 0;
    f->done      = 1;
    f->cancelled = 1;
    future_resolve(h, f);
    return 1;
}

int64_t
__mojo_future_cancelled(int64_t h)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    return f && f->cancelled;
}

/* asyncio semantics: False if the future was cancelled (caller must abort),
   True otherwise. */
int64_t
__mojo_future_set_running_or_notify_cancel(int64_t h)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    return f && !f->cancelled;
}

/* (3) done-callback list -- `fut.add_done_callback(cb)` /
   `fut.remove_done_callback(cb)`. Callbacks fire (LIFO) on resolution via
   future_fire_callbacks; `tag` records the callable-value kind -- see
   __mojo_future_invoke_callback for the invocation contract. */
void
__mojo_future_add_done_callback(int64_t h, int64_t cb, int64_t tag)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    if (!f) return;
    if (f->done) { __mojo_future_invoke_callback(cb, tag, h); return; }
    MojoFutureCB *node = (MojoFutureCB *)calloc(1, sizeof *node);
    node->cb   = cb;
    node->tag  = tag;
    node->next = f->callbacks;
    f->callbacks = node;
}

/* Identity for removal is the handle value only: `tag` is accepted for a
   uniform 3-arg shim signature but callbacks with the same `cb` are the
   same registration regardless of tag. */
int64_t
__mojo_future_remove_done_callback(int64_t h, int64_t cb, int64_t tag)
{
    (void)tag;
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    if (!f) return 0;
    int removed = 0;
    MojoFutureCB **pp = &f->callbacks;
    while (*pp) {
        if ((*pp)->cb == cb) {
            MojoFutureCB *d = *pp;
            *pp = d->next;
            free(d);
            removed++;
        } else {
            pp = &(*pp)->next;
        }
    }
    return removed;
}

/* `await <future>` / `await <event>.wait()` -- called from inside a lowered
   async body with its own __c. Returns the future's result box (0 for an
   Event). If the handle is already done, returns immediately with no
   suspension (matching asyncio). Otherwise forwards a MOJO_WD_FUTURE
   wait-descriptor (payload = the handle) upward -- through every enclosing
   await drive loop, exactly like a SLEEP/READ descriptor -- until it
   reaches mojo_async_sched.c, which records (handle -> outermost coro). */
int64_t
__mojo_async_await_future(int64_t coro, int64_t h)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    if (!f) return 0;
    while (!f->done) {
        __mojo_coro_yield_tagged((MojoCoro *)(uintptr_t)coro,
                                 mojo_wd_make(MOJO_WD_FUTURE, h), 1);
    }
    /* Resolved by cancel() / set_exception() -> re-raise on THIS
       coroutine's stack (its body's landing pad catches it, exactly as if
       the body had executed a `raise`). */
    if (f->cancelled) {
        mojo_exc_type_set(_MOJO_EXC_TAG_CANCELLEDERROR);
        mojo_exc_msg_set((char *)"");
        mojo_raise();
    }
    if (f->has_exc) {
        mojo_exc_type_set(f->exc_type);
        mojo_exc_msg_set(f->exc_msg ? f->exc_msg : (char *)"");
        mojo_raise();
    }
    return f->result;
}

/* Event is a Future whose result is ignored and which latches. */
int64_t __mojo_event_new(void)            { return __mojo_future_new(); }
void    __mojo_event_set(int64_t h)       { __mojo_future_set_result(h, 1); }
int64_t __mojo_event_is_set(int64_t h)    { return __mojo_future_done(h); }
void    __mojo_event_clear(int64_t h)
{
    MojoFuture *f = (MojoFuture *)(uintptr_t)h;
    if (f) { f->done = 0; f->result = 0; }
}
int64_t __mojo_async_await_event_wait(int64_t coro, int64_t h)
{
    return __mojo_async_await_future(coro, h);
}

/* Runtime dispatch for `await <held handle>` in a stack-switch body
 * (coro.py's future/task arms): the static choice between
 * `__mojo_async_await_future` and `__mojo_async_await_task` keys on
 * whether the name was bound by a literal `create_task(...)` in the
 * same body, so a task handle bound any other way (returned from a
 * cpp closure factory, stored in a field) was misread as a
 * MojoFuture -- garbage `cancelled` bits raising a spurious
 * CancelledError (measured a20n490 cross-task SS shape). Positive
 * proofs only, in order: the future allocation magic, then the SS
 * handle proof `__mojo_async_run_ss_value` drives under; anything
 * else is the loud TypeError CPython answers for a non-awaitable,
 * never a guessed read of the word's bytes. */
int64_t
__mojo_async_await_held(int64_t coro, int64_t h)
{
    if (__mojo_future_is_handle(h))
        return __mojo_async_await_future(coro, h);
    if (ss_handle_kind_proven(h))
        return __mojo_async_await_task(coro, h);
    mojo_raise_type_error(
        (char *)"object is not awaitable: held handle is neither a future nor a task");
    return 0;
}
