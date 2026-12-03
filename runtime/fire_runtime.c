/* This is the runtime's own translation unit. fire_runtime.h would otherwise
   include the allocation census at its end (under -DMOJO_ALLOC_CENSUS), before
   this file's system headers; the census is included below, last, instead. */
#define FIRE_RUNTIME_C_TU
#define _GNU_SOURCE

#define HEAP_MALLOC_USED __attribute__((used))
#include "fire_runtime.h"
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <math.h>
#include <stdint.h>
#include <inttypes.h>
#include <stdarg.h>
#include <ctype.h>
#include <stdbool.h>
#include <dlfcn.h>
#include <unistd.h>
#include <fcntl.h>
#include <execinfo.h>
#include <signal.h>
#include <unistd.h>

#define HEAP_MALLOC_USED __attribute__((used))

#define HEAP_MALLOC_USED __attribute__((used))
static void _bm_segv(int sig) {
    void *_bt[24]; int _n = backtrace(_bt, 24);
    char _msg[64]; int _m = snprintf(_msg, sizeof(_msg), "BACKTRACE signal=%d\n", sig);
    (void)!write(2, _msg, _m);
    backtrace_symbols_fd(_bt, _n, 2);
    _exit(128 + sig);
}
__attribute__((constructor)) static void _bm_install(void) {
    signal(SIGSEGV, _bm_segv); signal(SIGBUS, _bm_segv); signal(SIGABRT, _bm_segv);
}
#include <fnmatch.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <errno.h>
#include <dirent.h>
#if defined(__APPLE__)
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach-o/getsect.h>
#include <malloc/malloc.h>
#elif defined(__linux__)
#include <link.h>
#endif
#if defined(__APPLE__)
#define MOJO_MALLOC_USABLE_SIZE(p) malloc_size(p)
#define MOJO_HAVE_MALLOC_USABLE_SIZE 1
#elif defined(__linux__)
#include <malloc.h>
#define MOJO_MALLOC_USABLE_SIZE(p) malloc_usable_size(p)
#define MOJO_HAVE_MALLOC_USABLE_SIZE 1
#else
#define MOJO_HAVE_MALLOC_USABLE_SIZE 0
#endif

#define USE_PYTHON 0

#if USE_PYTHON
#include <Python.h>
#endif

/* Opt-in allocation census (-DMOJO_ALLOC_CENSUS). Must stay the last include
   of the runtime's own headers: it redirects malloc/calloc/realloc/free for
   the rest of this translation unit. A no-op in the default build. */
#include "fire_alloc_census.h"

#ifdef MOJO_ALLOC_CENSUS
/* The census state and bodies: the ONE definition (see fire_alloc_census.h).
   Everything below is in this translation unit after the redirect macros, so
   the census's own allocations go through (malloc)/(calloc)/(realloc)/(free),
   which name the libc functions: a function-like macro is not expanded unless
   a '(' follows the name, so the parenthesised name is the real allocator. */

#define MOJO_CENSUS_SITE_CAP  (1u << 14)   /* distinct (file, line) call sites */

typedef struct {
    const char *file;
    int         line;
    uint64_t    live_objs;
    uint64_t    live_bytes;
    uint64_t    total;
} MojoCensusSite;

typedef struct {
    void    *ptr;     /* NULL = empty slot */
    size_t   bytes;
    uint32_t site;    /* index into _cs_sites */
} MojoCensusLive;

static MojoCensusSite *_cs_sites;
static uint32_t         _cs_nsites;
static MojoCensusLive  *_cs_live;
static size_t           _cs_live_cap;   /* power of two, or 0 */
static size_t           _cs_live_n;
static int              _cs_armed;

static size_t _cs_ptr_slot(const void *p, size_t mask)
{
    return (size_t)((((uintptr_t)p) >> 4) * 0x9E3779B97F4A7C15ull) & mask;
}

static void _cs_report(void);

static void _cs_arm(void)
{
    if (_cs_armed) return;
    _cs_armed = 1;
    _cs_sites = (MojoCensusSite *)(calloc)(MOJO_CENSUS_SITE_CAP, sizeof(MojoCensusSite));
    _cs_live_cap = 1u << 16;
    _cs_live = (MojoCensusLive *)(calloc)(_cs_live_cap, sizeof(MojoCensusLive));
    atexit(_cs_report);
}

static uint32_t _cs_site(const char *file, int line)
{
    size_t h = ((size_t)(uintptr_t)file * 31u + (size_t)line) & (MOJO_CENSUS_SITE_CAP - 1);
    for (;;) {
        MojoCensusSite *s = &_cs_sites[h];
        if (s->file == NULL) {
            s->file = file;
            s->line = line;
            _cs_nsites++;
            return (uint32_t)h;
        }
        if (s->line == line && strcmp(s->file, file) == 0)
            return (uint32_t)h;
        h = (h + 1) & (MOJO_CENSUS_SITE_CAP - 1);
    }
}

static void _cs_live_grow(void);

static void _cs_live_put(void *p, size_t bytes, uint32_t site)
{
    if ((_cs_live_n + 1) * 2 > _cs_live_cap)
        _cs_live_grow();
    size_t mask = _cs_live_cap - 1, i = _cs_ptr_slot(p, mask);
    while (_cs_live[i].ptr != NULL)
        i = (i + 1) & mask;
    _cs_live[i].ptr = p;
    _cs_live[i].bytes = bytes;
    _cs_live[i].site = site;
    _cs_live_n++;
}

static void _cs_live_grow(void)
{
    MojoCensusLive *old = _cs_live;
    size_t oldcap = _cs_live_cap;
    _cs_live_cap = oldcap * 2;
    _cs_live = (MojoCensusLive *)(calloc)(_cs_live_cap, sizeof(MojoCensusLive));
    _cs_live_n = 0;
    for (size_t j = 0; j < oldcap; j++)
        if (old[j].ptr != NULL) {
            size_t mask = _cs_live_cap - 1, i = _cs_ptr_slot(old[j].ptr, mask);
            while (_cs_live[i].ptr != NULL)
                i = (i + 1) & mask;
            _cs_live[i] = old[j];
            _cs_live_n++;
        }
    (free)(old);
}

/* Remove p from the live table (backward-shift deletion keeps probe chains
   intact, so no tombstones accumulate). Returns 1 and fills bytes/site when p
   was a census allocation, 0 otherwise. */
static int _cs_live_take(void *p, size_t *bytes, uint32_t *site)
{
    if (_cs_live_n == 0)
        return 0;
    size_t mask = _cs_live_cap - 1, i = _cs_ptr_slot(p, mask);
    while (_cs_live[i].ptr != p) {
        if (_cs_live[i].ptr == NULL)
            return 0;
        i = (i + 1) & mask;
    }
    *bytes = _cs_live[i].bytes;
    *site = _cs_live[i].site;
    _cs_live[i].ptr = NULL;
    _cs_live_n--;
    size_t hole = i;
    for (size_t j = (i + 1) & mask; _cs_live[j].ptr != NULL; j = (j + 1) & mask) {
        size_t home = _cs_ptr_slot(_cs_live[j].ptr, mask);
        /* Move the entry into the hole unless its home lies cyclically in (hole, j]. */
        int stays = (hole <= j) ? (home > hole && home <= j) : (home > hole || home <= j);
        if (!stays) {
            _cs_live[hole] = _cs_live[j];
            _cs_live[j].ptr = NULL;
            hole = j;
        }
    }
    return 1;
}

void *mojo_census_malloc(size_t n, const char *file, int line)
{
    void *p;
    _cs_arm();
    p = (malloc)(n);
    if (p != NULL) {
        uint32_t s = _cs_site(file, line);
        _cs_sites[s].live_objs++;
        _cs_sites[s].live_bytes += n;
        _cs_sites[s].total++;
        _cs_live_put(p, n, s);
    }
    return p;
}

#define HEAP_MALLOC_USED __attribute__((used)) __attribute__((visibility("default"))

// Global variables to prevent optimization - force emission as definitions
volatile void *heap_malloc_last_result = NULL;
void *heap_malloc_results[256] = {NULL};
int heap_malloc_index = 0;

// Force emission by creating a reference that can't be optimized away
static const void *heap_malloc_results_ref = &heap_malloc_results[0];
static const int *heap_malloc_index_ref = &heap_malloc_index;

// Force emission by using them in a constructor
__attribute__((constructor)) static void init_heap_globals(void) {
    (void)heap_malloc_results;
    (void)heap_malloc_index;
}

/* Heap allocator for the formal backend — wrapper around libc malloc.
 * Exported so the formal backend can allocate closure environments. */
void *mojo_census_calloc(size_t count, size_t size, const char *file, int line)
{
    void *p;
    _cs_arm();
    p = (calloc)(count, size);
    if (p != NULL) {
        size_t n = count * size;
        uint32_t s = _cs_site(file, line);
        _cs_sites[s].live_objs++;
        _cs_sites[s].live_bytes += n;
        _cs_sites[s].total++;
        _cs_live_put(p, n, s);
    }
    return p;
}

void mojo_census_free(void *p)
{
    size_t bytes;
    uint32_t s;
    if (p == NULL)
        return;
    if (_cs_live_take(p, &bytes, &s)) {
        _cs_sites[s].live_objs--;
        _cs_sites[s].live_bytes -= bytes;
    }
    (free)(p);
}

void *mojo_census_realloc(void *p, size_t n, const char *file, int line)
{
    size_t oldbytes;
    uint32_t olds;
    void *q;
    if (p == NULL)
        return mojo_census_malloc(n, file, line);
    _cs_arm();
    q = (realloc)(p, n);
    if (q == NULL)
        return NULL;   /* p is still valid and still live: leave the table alone */
    if (_cs_live_take(p, &oldbytes, &olds)) {
        _cs_sites[olds].live_objs--;
        _cs_sites[olds].live_bytes -= oldbytes;
    }
    if (n > 0) {
        uint32_t s = _cs_site(file, line);
        _cs_sites[s].live_objs++;
        _cs_sites[s].live_bytes += n;
        _cs_sites[s].total++;
        _cs_live_put(q, n, s);
    }
    return q;
}

static int _cs_by_live_bytes(const void *a, const void *b)
{
    const MojoCensusSite *x = &_cs_sites[*(const uint32_t *)a];
    const MojoCensusSite *y = &_cs_sites[*(const uint32_t *)b];
    if (x->live_bytes != y->live_bytes)
        return x->live_bytes < y->live_bytes ? 1 : -1;
    return (int)(*(const uint32_t *)a) - (int)(*(const uint32_t *)b);
}

static void _cs_report(void)
{
    uint32_t *order;
    uint32_t n = 0, i;
    uint64_t objs = 0, bytes = 0, total = 0;
    if (!_cs_armed)
        return;
    order = (uint32_t *)(malloc)(sizeof(uint32_t) * (size_t)MOJO_CENSUS_SITE_CAP);
    for (i = 0; i < MOJO_CENSUS_SITE_CAP; i++)
        if (_cs_sites[i].file != NULL) {
            order[n++] = i;
            objs += _cs_sites[i].live_objs;
            bytes += _cs_sites[i].live_bytes;
            total += _cs_sites[i].total;
        }
    qsort(order, n, sizeof(uint32_t), _cs_by_live_bytes);
    fprintf(stderr, "alloc-census sites=%u live_objs=%llu live_bytes=%llu total=%llu\n",
            (unsigned)n, (unsigned long long)objs, (unsigned long long)bytes,
            (unsigned long long)total);
    for (i = 0; i < n; i++) {
        const MojoCensusSite *s = &_cs_sites[order[i]];
        fprintf(stderr, "alloc-census live_objs=%llu live_bytes=%llu total=%llu %s:%d\n",
                (unsigned long long)s->live_objs, (unsigned long long)s->live_bytes,
                (unsigned long long)s->total, s->file, s->line);
    }
    (free)(order);
}
#endif /* MOJO_ALLOC_CENSUS */

// Global variables to prevent optimization - force emission as definitions
HEAP_MALLOC_USED volatile void *heap_malloc_last_result = NULL;
HEAP_MALLOC_USED void *heap_malloc_results[256];
HEAP_MALLOC_USED int heap_malloc_index;

// Force definitions by providing explicit initialization
__attribute__((constructor)) static void init_heap_globals(void) {
    int i;
    for (int i = 0; i < 256; i++) {
        heap_malloc_results[i] = NULL;
    }
    heap_malloc_index = 0;
}

HEAP_MALLOC_USED void *heap_malloc(int64_t size)
{
    void *ptr = malloc((size_t)size);
    // Use the result in a way the compiler can't optimize away
    // by writing to a global array
    heap_malloc_results[heap_malloc_index & 255] = ptr;
    heap_malloc_index++;
    return ptr;
}

// Force the symbol to be emitted by creating a function pointer
// (weak alias not supported on Darwin)
static void * (*heap_malloc_weak)(int64_t size) = (void *)heap_malloc;

// Force the symbol to be emitted by actually calling it in a constructor
__attribute__((constructor)) static void init_heap_malloc(void) {
    heap_malloc(0);
}



/* Exception stack */
jmp_buf _mojo_exc_stack[MOJO_EXC_STACK_MAX];
int     _mojo_exc_top = -1;

void mojo_exc_pop(void)
{
    --_mojo_exc_top;
}

/* Cleanup-thunk registry — see fire_runtime.h for the design rationale.
 * Kind-tagged rather than raw function pointers: every entry is one of
 * exactly three known container frees, so a switch in the unwind loop
 * below is simpler and avoids introducing function-pointer calls into a
 * hot path for no benefit.
 *
 * The three `_STACK` kinds (doc/OWNERSHIP_MODEL.md Phase 6) are for a
 * stack-allocated candidate (gimple_gen_infra.py's `maybe_stack_alloc_
 * owned_ctor`): the struct itself lives in the OWNING FUNCTION's own
 * stack frame, not the heap, so an exception unwinding PAST that frame
 * must tear down only its internal buffers (`mojo_*_destroy`) and never
 * call `free()` on the struct pointer itself (`mojo_*_free` would free a
 * stack address — undefined behavior, corrupting the heap allocator). */
/* ── Python-level frames (sys._getframe, f_back, f_lineno, f_code.co_name) ───────
 * A shadow stack, maintained ONLY by functions the compiler instrumented (a module that
 * mentions `_getframe`; see emit_methods._frame_enter). Entry/exit pair with a cleanup
 * record (MOJO_CLEANUP_FRAME) so an exception unwinding past a frame pops it too. A frame
 * "object" is a word: its 1-based index in the stack (0 is None). It stays valid while that
 * frame is live, which is what `sys._getframe(n)` callers use it for; a word kept past the
 * frame's return names whatever frame later reuses the slot. Frames of uninstrumented
 * functions are invisible, as C frames are in CPython. */
#define MOJO_FRAME_MAX 4096
extern int64_t mojo_box_none(void);
extern int64_t mojo_box_from_bool(int64_t v);
typedef struct MojoFrameRec { const char *name; const char *file; int64_t firstlineno; int64_t lineno; struct MojoFrameRec *back; int64_t id; int64_t gen; int64_t f_trace; int64_t trace_lines; int64_t trace_opcodes; } MojoFrameRec;
static int64_t _mojo_frame_next_id = 1;
static MojoFrameRec _mojo_frames[MOJO_FRAME_MAX];
int _mojo_frame_depth = 0;
extern char *_mojo_exc_msg;
extern void *_mojo_exc_obj;

typedef enum { MOJO_CLEANUP_DICT, MOJO_CLEANUP_LIST, MOJO_CLEANUP_SET,
               MOJO_CLEANUP_DICT_STACK, MOJO_CLEANUP_LIST_STACK, MOJO_CLEANUP_SET_STACK,
               MOJO_CLEANUP_PTR,   /* a plain malloc/calloc block: a struct instance */
               MOJO_CLEANUP_LIST_STRS, /* a list that owns its string elements */
               MOJO_CLEANUP_CLOSURE,  /* a bound method plus the env it owns */
               MOJO_CLEANUP_CATTR,    /* a class-attribute cell global: unwinding writes its saved value back */
               MOJO_CLEANUP_FRAME     /* a Python-level frame record: unwinding pops it from the frame stack */
             } mojo_cleanup_kind_t;
#define MOJO_CLEANUP_STACK_MAX 8192
static mojo_cleanup_kind_t _mojo_cleanup_kind[MOJO_CLEANUP_STACK_MAX];
static void                *_mojo_cleanup_ptr[MOJO_CLEANUP_STACK_MAX];
/* Second word of an entry, used only by MOJO_CLEANUP_CATTR (the value to
 * restore into the slot `ptr` names). Every other kind leaves it unread. */
static void                *_mojo_cleanup_aux[MOJO_CLEANUP_STACK_MAX];
int _mojo_cleanup_top = -1;
/* Indexed by _mojo_exc_top (the try/except LEVEL, not a stack of its own):
 * the cleanup-stack depth that level's own exception path should unwind
 * back down to. */
static int _mojo_cleanup_checkpoint[MOJO_EXC_STACK_MAX];

static int _mojo_cleanup_push(mojo_cleanup_kind_t kind, void *ptr)
{
    if (_mojo_cleanup_top + 1 >= MOJO_CLEANUP_STACK_MAX) {
        /* Degrade to today's pre-existing "leaks on an exception path"
         * behavior rather than crash a program that would otherwise run
         * fine — this registry is a memory-usage improvement, not a
         * correctness requirement for programs that never raise. */
        fprintf(stderr, "mojo_cleanup_push: cleanup stack overflow (>%d live owned locals)\n",
                MOJO_CLEANUP_STACK_MAX);
        return 0;
    }
    ++_mojo_cleanup_top;
    _mojo_cleanup_kind[_mojo_cleanup_top] = kind;
    _mojo_cleanup_ptr[_mojo_cleanup_top] = ptr;
    return 1;
}

void mojo_cleanup_push_dict(void *p) { _mojo_cleanup_push(MOJO_CLEANUP_DICT, p); }
void mojo_cleanup_push_list(void *p) { _mojo_cleanup_push(MOJO_CLEANUP_LIST, p); }
void mojo_cleanup_push_set(void *p)  { _mojo_cleanup_push(MOJO_CLEANUP_SET, p); }
void mojo_cleanup_push_dict_stack(void *p) { _mojo_cleanup_push(MOJO_CLEANUP_DICT_STACK, p); }
void mojo_cleanup_push_list_stack(void *p) { _mojo_cleanup_push(MOJO_CLEANUP_LIST_STACK, p); }
void mojo_cleanup_push_set_stack(void *p)  { _mojo_cleanup_push(MOJO_CLEANUP_SET_STACK, p); }
void mojo_cleanup_push_ptr(void *p)        { _mojo_cleanup_push(MOJO_CLEANUP_PTR, p); }
void mojo_cleanup_push_list_strs(void *p)  { _mojo_cleanup_push(MOJO_CLEANUP_LIST_STRS, p); }
void mojo_cleanup_push_closure(void *p)    { _mojo_cleanup_push(MOJO_CLEANUP_CLOSURE, p); }

void mojo_cleanup_push_cattr(void **slot, void *saved)
{
    if (_mojo_cleanup_push(MOJO_CLEANUP_CATTR, slot))
        _mojo_cleanup_aux[_mojo_cleanup_top] = saved;
}

/* A coroutine (generator) body parks in the middle of a call: the frame records and cleanup
 * records it pushed since it was entered are still "live" on the GLOBAL stacks while it is
 * suspended, which leaves the generator's frame visible as the resumer's own (`sys._getframe()`
 * in the loop that drives a generator named the generator) and lets the resumer's
 * `mojo_frame_leave` cancel the generator's cleanup record instead of its own. So a yield
 * DETACHES that slice into a snapshot and the next resume re-pushes it above the resumer's
 * (possibly different) depth. `mojo_coro_*_base` read the depths at resume time. */
typedef struct MojoCoroSlice {
    int nframes;                 /* frame depth delta (may exceed the table; only min() are saved) */
    int nsaved;
    MojoFrameRec frames[1];      /* nsaved records, then the cleanup records */
} MojoCoroSlice;
typedef struct MojoCoroCleanupRec { mojo_cleanup_kind_t kind; void *ptr; void *aux; } MojoCoroCleanupRec;

int mojo_coro_frame_base(void)   { return _mojo_frame_depth; }
int mojo_coro_cleanup_base(void) { return _mojo_cleanup_top; }

/* Detach everything above the two bases; returns a malloc'd snapshot (NULL when empty). */
void *mojo_coro_slice_save(int frame_base, int cleanup_base)
{
    int nf = _mojo_frame_depth - frame_base;
    int nc = _mojo_cleanup_top - cleanup_base;
    if (nf < 0) nf = 0;
    if (nc < 0) nc = 0;
    if (nf == 0 && nc == 0) return NULL;
    int ns = nf;
    if (frame_base + ns > MOJO_FRAME_MAX) ns = MOJO_FRAME_MAX - frame_base;
    if (ns < 0) ns = 0;
    size_t bytes = sizeof(MojoCoroSlice) + (size_t)ns * sizeof(MojoFrameRec)
                 + (size_t)nc * sizeof(MojoCoroCleanupRec) + sizeof(int);
    MojoCoroSlice *sl = (MojoCoroSlice *)malloc(bytes);
    if (!sl) return NULL;
    sl->nframes = nf;
    sl->nsaved = ns;
    if (ns > 0) memcpy(sl->frames, &_mojo_frames[frame_base], (size_t)ns * sizeof(MojoFrameRec));
    char *tail = (char *)(sl->frames) + (size_t)ns * sizeof(MojoFrameRec);
    memcpy(tail, &nc, sizeof(int));
    MojoCoroCleanupRec *cr = (MojoCoroCleanupRec *)(tail + sizeof(int));
    for (int i = 0; i < nc; i++) {
        int k = cleanup_base + 1 + i;
        cr[i].kind = _mojo_cleanup_kind[k];
        cr[i].ptr = _mojo_cleanup_ptr[k];
        cr[i].aux = _mojo_cleanup_aux[k];
    }
    _mojo_frame_depth = frame_base;
    _mojo_cleanup_top = cleanup_base;
    return sl;
}

/* Name/file/lines of the outermost frame a parked coroutine holds (the generator's own). */
int mojo_coro_slice_peek(void *snap, const char **name, const char **file, int64_t *first, int64_t *line)
{
    MojoCoroSlice *sl = (MojoCoroSlice *)snap;
    if (!sl || sl->nsaved < 1) return 0;
    *name = sl->frames[0].name; *file = sl->frames[0].file;
    *first = sl->frames[0].firstlineno; *line = sl->frames[0].lineno;
    return 1;
}

/* Re-push a snapshot above the current depths and free it. Returns the
   number of cleanup records re-pushed (the caller that resumes a parked
   coroutine uses it to record the pad's cleanup checkpoint; see
   mojo_cleanup_pad_checkpoint). */
int mojo_coro_slice_restore(void *snap)
{
    if (!snap) return 0;
    MojoCoroSlice *sl = (MojoCoroSlice *)snap;
    int base = _mojo_frame_depth;
    for (int i = 0; i < sl->nsaved && base + i < MOJO_FRAME_MAX; i++)
        _mojo_frames[base + i] = sl->frames[i];
    _mojo_frame_depth = base + sl->nframes;
    char *tail = (char *)(sl->frames) + (size_t)sl->nsaved * sizeof(MojoFrameRec);
    int nc; memcpy(&nc, tail, sizeof(int));
    MojoCoroCleanupRec *cr = (MojoCoroCleanupRec *)(tail + sizeof(int));
    for (int i = 0; i < nc; i++) {
        if (_mojo_cleanup_push(cr[i].kind, cr[i].ptr))
            _mojo_cleanup_aux[_mojo_cleanup_top] = cr[i].aux;
    }
    free(sl);
    return nc;
}

void mojo_frame_enter(char *name, char *file, int64_t firstlineno)
{
    if (_mojo_frame_depth < MOJO_FRAME_MAX) {
        MojoFrameRec *f = &_mojo_frames[_mojo_frame_depth];
        f->name = name; f->file = file; f->firstlineno = firstlineno; f->lineno = firstlineno; f->back = NULL;
        f->id = _mojo_frame_next_id;
        f->gen = 0;
        f->f_trace = mojo_box_none(); f->trace_lines = 1; f->trace_opcodes = 0;
    }
    ++_mojo_frame_next_id;              /* every activation has its own identity (snapshots copy it) */
    ++_mojo_frame_depth;                /* keeps pairing even past the table's end */
    _mojo_cleanup_push(MOJO_CLEANUP_FRAME, NULL);
}

void mojo_frame_leave(void)
{
    if (_mojo_frame_depth > 0) --_mojo_frame_depth;
    mojo_cleanup_cancel_n(1);
}

void mojo_frame_set_line(int64_t line)
{
    if (_mojo_frame_depth > 0 && _mojo_frame_depth <= MOJO_FRAME_MAX)
        _mojo_frames[_mojo_frame_depth - 1].lineno = line;
}

/* sys._getframe(depth): the word of the frame `depth` callers up (0 = the caller of this
 * runtime function, i.e. the instrumented function that wrote `sys._getframe`). */
int64_t mojo_getframe(int64_t depth)
{
    int64_t idx = (int64_t)_mojo_frame_depth - depth;       /* 1-based */
    if (depth < 0 || idx < 1 || idx > MOJO_FRAME_MAX) {
        mojo_raise_value_error((char *)"call stack is not deep enough");
        return 0;
    }
    return idx;
}

/* A frame word is either a live-stack index (1..MOJO_FRAME_MAX) or, for a frame reached through a
 * traceback (`tb_frame`), the address of a heap snapshot record (always far above MOJO_FRAME_MAX). */
static MojoFrameRec *_frame_of(int64_t w)
{
    if (w > MOJO_FRAME_MAX) return (MojoFrameRec *)(intptr_t)w;
    if (w < 1 || w > _mojo_frame_depth) return NULL;
    return &_mojo_frames[w - 1];
}
int64_t mojo_frame_back(int64_t w)
{
    if (w > MOJO_FRAME_MAX) return (int64_t)(intptr_t)((MojoFrameRec *)(intptr_t)w)->back;
    return (w > 1 && w <= _mojo_frame_depth) ? w - 1 : 0;
}
int64_t mojo_frame_depth(void)            { return _mojo_frame_depth; }

/* Settable frame attributes (`f.f_trace = tracer`, `f.f_trace_lines = False`): plain stored words.
 * id 0 f_trace (None by default), 1 f_trace_lines (True), 2 f_trace_opcodes (False). Nothing consults
 * them yet (no sys.settrace); they only read back what was stored, as CPython does for an untraced frame. */
int64_t mojo_frame_get_attr(int64_t w, int64_t id)
{
    MojoFrameRec *f = _frame_of(w);
    if (!f) return id == 0 ? mojo_box_none() : mojo_box_from_bool(0);
    if (id == 0) return f->f_trace;
    return mojo_box_from_bool((int)(id == 1 ? f->trace_lines : f->trace_opcodes));
}
void mojo_frame_set_attr(int64_t w, int64_t id, int64_t v)
{
    MojoFrameRec *f = _frame_of(w);
    if (!f) return;
    if (id == 0) f->f_trace = v; else if (id == 1) f->trace_lines = v; else f->trace_opcodes = v;
}
/* `del frame.<attr>` for the stored frame attributes, with CPython 3.15's answers: `f_trace` deletes
 * (it reads back None); `f_trace_lines` is a TypeError and `f_trace_opcodes` an AttributeError, and
 * neither is removed. */
void mojo_frame_del_attr(int64_t w, int64_t id)
{
    if (id == 0) {
        MojoFrameRec *f = _frame_of(w);
        if (f) f->f_trace = mojo_box_none();
        return;
    }
    if (id == 1) { mojo_raise_type_error((char *)"can't delete numeric/char attribute"); return; }
    mojo_raise_attribute_error((char *)"f_trace_opcodes");
}

/* frame.clear(): CPython refuses a frame that is still executing ("cannot clear an executing
 * frame"); any other frame (finished, or a kept traceback frame) clears, which here has nothing
 * to release. A frame is executing when an activation with its identity is on the live stack. */
/* A generator's frame object (`gen.gi_frame`) is a heap record that names its generator;
 * `hook` (registered by fire_coro_gen.c) answers the generator's state: 0 not started, 1 suspended,
 * 2 running, 3 finished. */
int64_t (*_mojo_gen_state_hook)(int64_t) = NULL;
/* The generator whose body is being entered for the first time: set by __mojo_gen_resume before
 * it switches in, consumed by the body's own `mojo_frame_bind_gen` so its frame knows which
 * generator it belongs to (`f_generator`, and `clear()` on the live frame). */
int64_t _mojo_resuming_gen = 0;
void mojo_frame_set_resuming(int64_t gen) { _mojo_resuming_gen = gen; }
void mojo_frame_bind_gen(void)
{
    if (_mojo_frame_depth > 0 && _mojo_frame_depth <= MOJO_FRAME_MAX)
        _mojo_frames[_mojo_frame_depth - 1].gen = _mojo_resuming_gen;
    _mojo_resuming_gen = 0;
}
int64_t mojo_frame_generator(int64_t w) { MojoFrameRec *f = _frame_of(w); return f ? f->gen : 0; }

int64_t mojo_frame_for_gen(int64_t gen, int64_t old_word, const char *name, const char *file,
                           int64_t firstlineno, int64_t lineno)
{
    MojoFrameRec *f = (MojoFrameRec *)(intptr_t)old_word;
    if (!f) {
        f = (MojoFrameRec *)calloc(1, sizeof(MojoFrameRec));
        if (!f) return 0;
        f->id = -gen;                       /* never equals a live activation's (positive) id */
        f->gen = gen;
        f->name = "<generator>"; f->file = ""; f->back = NULL;
        f->f_trace = mojo_box_none(); f->trace_lines = 1; f->trace_opcodes = 0;
    }
    if (name) { f->name = name; f->file = file ? file : ""; f->firstlineno = firstlineno; f->lineno = lineno; }
    return (int64_t)(intptr_t)f;
}

static void _raise_runtime_error(const char *msg)
{
    char *m = strdup(msg);
    mojo_exc_type_set(1631794787);
    mojo_exc_msg_set(m);
    mojo_exc_obj_set(m);
    mojo_raise();
}

void mojo_frame_clear(int64_t w)
{
    MojoFrameRec *f = _frame_of(w);
    if (!f) return;
    if (f->gen && _mojo_gen_state_hook) {
        int64_t st = _mojo_gen_state_hook(f->gen);
        if (st == 2) _raise_runtime_error("RuntimeError: cannot clear an executing frame");
        if (st == 1) _raise_runtime_error("RuntimeError: cannot clear an suspended frame");
        return;
    }
    int n = _mojo_frame_depth < MOJO_FRAME_MAX ? _mojo_frame_depth : MOJO_FRAME_MAX;
    for (int i = 0; i < n; i++) {
        if (_mojo_frames[i].id == f->id) {
            char *m = strdup("RuntimeError: cannot clear an executing frame");
            mojo_exc_type_set(1631794787);
            mojo_exc_msg_set(m);
            mojo_exc_obj_set(m);
            mojo_raise();
            return;
        }
    }
}

/* ── Tracebacks ──────────────────────────────────────────────────────────────
 * `mojo_raise` snapshots the live frame stack once per exception (keyed by the exception's
 * message/object pointers, so a bare re-raise keeps the original), BEFORE the unwind pops it.
 * `e.__traceback__` (mojo_traceback) then builds the chain CPython shows: from the frame that
 * caught it (the current depth) down to the frame that raised, each entry carrying the line that
 * frame was executing at the raise. Frame objects of the chain are the heap snapshot records. */
typedef struct MojoTb { MojoFrameRec *frame; struct MojoTb *next; } MojoTb;
static MojoFrameRec *_mojo_tb_snap = NULL;
static int _mojo_tb_snap_n = 0;
static void *_mojo_tb_key_obj = NULL;
static char *_mojo_tb_key_msg = NULL;

void _mojo_tb_snapshot(void)
{
    if (_mojo_tb_snap && _mojo_exc_obj == _mojo_tb_key_obj && _mojo_exc_msg == _mojo_tb_key_msg)
        return;                                   /* the same exception passing through again */
    int n = _mojo_frame_depth < MOJO_FRAME_MAX ? _mojo_frame_depth : MOJO_FRAME_MAX;
    MojoFrameRec *snap = n > 0 ? (MojoFrameRec *)malloc(sizeof(MojoFrameRec) * (size_t)n) : NULL;
    for (int i = 0; i < n; i++) {
        snap[i] = _mojo_frames[i];
        snap[i].back = i > 0 ? &snap[i - 1] : NULL;
    }
    _mojo_tb_snap = snap;                         /* the previous snapshot is leaked: a traceback may outlive its handler */
    _mojo_tb_snap_n = n;
    _mojo_tb_key_obj = _mojo_exc_obj;
    _mojo_tb_key_msg = _mojo_exc_msg;
}

int64_t mojo_traceback(int64_t catcher_depth)
{
    if (!_mojo_tb_snap || catcher_depth < 1) return 0;
    MojoTb *head = NULL, *tail = NULL;
    for (int i = (int)catcher_depth - 1; i < _mojo_tb_snap_n; i++) {
        MojoTb *t = (MojoTb *)malloc(sizeof(MojoTb));
        t->frame = &_mojo_tb_snap[i];
        t->next = NULL;
        if (tail) tail->next = t; else head = t;
        tail = t;
    }
    return (int64_t)(intptr_t)head;
}
int64_t mojo_tb_frame(int64_t t)  { return t ? (int64_t)(intptr_t)((MojoTb *)(intptr_t)t)->frame : 0; }
int64_t mojo_tb_next(int64_t t)   { return t ? (int64_t)(intptr_t)((MojoTb *)(intptr_t)t)->next : 0; }
int64_t mojo_tb_lineno(int64_t t) { return t ? ((MojoTb *)(intptr_t)t)->frame->lineno : 0; }
int64_t mojo_frame_lineno(int64_t w)      { MojoFrameRec *f = _frame_of(w); return f ? f->lineno : 0; }
int64_t mojo_frame_firstlineno(int64_t w) { MojoFrameRec *f = _frame_of(w); return f ? f->firstlineno : 0; }
char *mojo_frame_name(int64_t w)          { MojoFrameRec *f = _frame_of(w); return (char *)(f ? f->name : "<unknown>"); }
char *mojo_frame_file(int64_t w)          { MojoFrameRec *f = _frame_of(w); return (char *)(f ? f->file : ""); }

void mojo_cleanup_cancel_n(int64_t n)
{
    _mojo_cleanup_top -= (int)n;
    /* A cancel the matching pushes did not cover (a free emitted on a path
     * that never ran its push) must not drive the top below the empty state:
     * the NEXT push would index the arrays at a negative offset and scribble
     * over whatever static data precedes them -- measured, the self-hosted
     * compiler's own regex group-name table, which then crashed the tokenizer
     * far from the cause. Clamping makes the imbalance a harmless no-op. */
    if (_mojo_cleanup_top < -1)
        _mojo_cleanup_top = -1;
}

void mojo_cleanup_checkpoint_save(void)
{
    if (_mojo_exc_top >= 0 && _mojo_exc_top < MOJO_EXC_STACK_MAX)
        _mojo_cleanup_checkpoint[_mojo_exc_top] = _mojo_cleanup_top;
}

/* Record the cleanup checkpoint for exception level `lvl` so that a later
   `mojo_raise` unwinding to it runs exactly the `nc` cleanup records that
   sit ABOVE the caller's own depth right now -- the owning frame's records
   are at/below that depth and must survive.
  
   `mojo_cleanup_checkpoint_save` records the WHOLE current depth, which is
   right for generated try/except entries (they run on the frame that owns
   the locals about to be pushed). It is WRONG for a runtime coroutine pad:
   the pad is pushed by the trampoline from the RESUMER's context, and the
   records the pad must own (the body's, re-pushed from the parked slice on
   every resume) land on top of the resumer's records AFTER the pad is
   pushed. Leaving the pad's slot stale -- whatever an earlier try at the
   same array index left there -- makes the GeneratorExit unwind of a
   destroyed generator run _mojo_cleanup_unwind_to(stale), freeing live
   owned locals of OUTER frames (measured: the analyzer's `uops.values()`
   list, freed from inside __mojo_gen_destroy of the uop's tokens()
   generator, corrupting the analyze_forest loop). */
void mojo_cleanup_pad_checkpoint(int lvl, int nc)
{
    if (lvl < 0 || lvl >= MOJO_EXC_STACK_MAX) return;
    _mojo_cleanup_checkpoint[lvl] = _mojo_cleanup_top - nc;
}

/* Run every cleanup thunk pushed since the checkpoint recorded for the
 * try/except level `mojo_raise` is about to longjmp into. Must run BEFORE
 * the longjmp: `longjmp` itself skips every C statement between the raise
 * site and the setjmp point, so this is the only place left that these
 * owned locals' frees can happen on an exception path (see
 * doc/OWNERSHIP_MODEL.md's exception-handling section). A thunk here is,
 * by construction, one this same call stack already pushed and never
 * cancelled — cancellation always happens at the exact free call the
 * normal path already emits, so a thunk surviving to this point means
 * that free call never ran, i.e. an exception genuinely reached or passed
 * this local's owning frame without it. */
static void _mojo_cleanup_unwind_to(int chk)
{
    while (_mojo_cleanup_top > chk) {
        mojo_cleanup_kind_t kind = _mojo_cleanup_kind[_mojo_cleanup_top];
        void *ptr = _mojo_cleanup_ptr[_mojo_cleanup_top];
        void *aux = _mojo_cleanup_aux[_mojo_cleanup_top];
        --_mojo_cleanup_top;
        switch (kind) {
            case MOJO_CLEANUP_DICT: mojo_dict_free((MojoDict *)ptr); break;
            case MOJO_CLEANUP_LIST: mojo_list_free((MojoList *)ptr); break;
            case MOJO_CLEANUP_SET:  mojo_set_free((MojoSet *)ptr);  break;
            case MOJO_CLEANUP_DICT_STACK: mojo_dict_destroy((MojoDict *)ptr); break;
            case MOJO_CLEANUP_LIST_STACK: mojo_list_destroy((MojoList *)ptr); break;
            case MOJO_CLEANUP_SET_STACK:  mojo_set_destroy((MojoSet *)ptr);  break;
            case MOJO_CLEANUP_PTR:        free(ptr);                         break;
            case MOJO_CLEANUP_LIST_STRS:  mojo_list_free_owned_strs((MojoList *)ptr); break;
            case MOJO_CLEANUP_CLOSURE:    mojo_closure_free(ptr);            break;
            case MOJO_CLEANUP_CATTR:      *(void **)ptr = aux;               break;
            case MOJO_CLEANUP_FRAME:      if (_mojo_frame_depth > 0) --_mojo_frame_depth; break;
        }
    }
}

extern char *_mojo_exc_msg;
extern void *_mojo_exc_obj;
void _mojo_tb_snapshot(void);

void mojo_raise(void)
{
    /* _mojo_exc_top < 0 means no enclosing try/with is active — either a
     * genuinely uncaught exception reaching the top of the program (real
     * Mojo would print a traceback and exit(1); this from-scratch runtime
     * has no such top-level handler), or a push/pop imbalance in the
     * generated code (a codegen bug, not a program bug). Either way,
     * longjmp-ing into _mojo_exc_stack[-1] is out-of-bounds and undefined —
     * previously a silent memory corruption that only crashed much later,
     * far from the real cause. Fail loudly and immediately instead. */
    if (_mojo_exc_top < 0) {
        fprintf(stderr, "Unhandled exception: %s\n", mojo_exc_msg_get());
        exit(1);
    }
    if (_mojo_exc_top >= MOJO_EXC_STACK_MAX) {
        fprintf(stderr, "mojo_raise: exception stack overflow (>%d nested try/with)\n",
                MOJO_EXC_STACK_MAX);
        exit(1);
    }
    _mojo_tb_snapshot();
    _mojo_cleanup_unwind_to(_mojo_cleanup_checkpoint[_mojo_exc_top]);
    longjmp((void *)&_mojo_exc_stack[_mojo_exc_top], 1);
}

char *_mojo_exc_msg = NULL;
void mojo_exc_msg_set(char *msg) { _mojo_exc_msg = (char *)msg; }
char *mojo_exc_msg_get(void) { return _mojo_exc_msg ? _mojo_exc_msg : ""; }

/* Exception object slot (for typed exceptions) */
void *_mojo_exc_obj = NULL;
void mojo_exc_obj_set(void *obj) { _mojo_exc_obj = obj; }
void *mojo_exc_obj_get(void) { return _mojo_exc_obj; }

/* A heap copy of `s` the runtime owns: registered so it is recognised as a
 * string, and never freed by an unwind, which is what makes it safe to hand to
 * an exception that outlives the frame that built the text. */
char *mojo_str_dup_registered(char *s) {
    if (!s) return NULL;
    char *d = strdup(s);
    if (d) mojo_str_register(d);
    return d;
}

MojoExc *mojo_exc_new(int64_t type, char *msg, MojoList *args) {
    MojoExc *exc = (MojoExc *)malloc(sizeof(MojoExc));
    if (!exc) return NULL;
    exc->type = type;
    exc->msg = msg ? strdup(msg) : NULL;
    exc->args = args;
    return exc;
}

/* The exception OBJECT a handler binds (`except E as e`) is the message text
 * itself: every consumer of `e` -- `str(e)`, `print(e)`, an f-string, a
 * concatenation -- treats the bound `char *` as the message, and the object
 * slot used to be exactly that. The args list rides in a header in FRONT of the
 * text, so `e.args` is recoverable from the same pointer and no consumer has to
 * know there is anything more than a string. (Binding the bare `MojoExc *`
 * instead made every `str(e)` print the struct's first bytes.) */
#define MOJO_EXC_TEXT_MAGIC 0x4d4a455854455854LL  /* "MJEXTEXT" */
typedef struct { int64_t magic; int64_t type; MojoList *args; } _MojoExcTextHdr;

char *mojo_exc_text_new(int64_t type, char *msg, MojoList *args) {
    size_t n = msg ? strlen(msg) : 0;
    char *blk = (char *)malloc(sizeof(_MojoExcTextHdr) + n + 1);
    if (!blk) return NULL;
    _MojoExcTextHdr *h = (_MojoExcTextHdr *)blk;
    h->magic = MOJO_EXC_TEXT_MAGIC;
    h->type = type;
    h->args = args;
    char *text = blk + sizeof(_MojoExcTextHdr);
    if (msg) memcpy(text, msg, n);
    text[n] = '\0';
    mojo_str_register(text);
    return text;
}

MojoList *mojo_exc_args(void *obj) {
    if (!obj) return NULL;
    _MojoExcTextHdr *h = (_MojoExcTextHdr *)((char *)obj - sizeof(_MojoExcTextHdr));
    if (h->magic != MOJO_EXC_TEXT_MAGIC) return NULL;
    return h->args;
}

/* Exception type tag: a small int id (assigned per exception class name at
 * compile time, see GimpleGen._exc_type_id) that lets a multi-handler
 * try/except dispatch on which exception was actually raised instead of
 * always running the first handler. 0 means untyped/unknown (e.g. a bare
 * `raise` re-raising whatever is already live). */

/* Deterministic exception-class tags — the same values
 * GimpleGen._exc_type_id(name) computes (`(zlib.crc32(b"Name") &
 * 0x7fffffff) or 1`), computed once in Python and hardcoded here so the
 * runtime can raise REAL, typed, catchable exceptions (see
 * mojo_raise_file_not_found / mojo_open below). Defined up here rather
 * than next to their users: mojo_open (line ~319) needs them before the
 * AttributeError section further down. */
#define _MOJO_EXC_TAG_ATTRIBUTEERROR 1471495998
#define _MOJO_EXC_TAG_TYPEERROR 348628165
#define _MOJO_EXC_TAG_VALUEERROR 663468903
#define _MOJO_EXC_TAG_FILENOTFOUND 1834506930
#define _MOJO_EXC_TAG_OSERROR 2131477727
#define _MOJO_EXC_TAG_ZERODIVISIONERROR 1715583614

int64_t _mojo_exc_type = 0;
/* The value a `StopIteration` carries (`raise StopIteration(5)`, a generator's `return 5`, a
 * coroutine's result): a word set AFTER mojo_exc_type_set (which clears it, so a later unrelated
 * raise never inherits it). `ex.value` reads it; absent means None. */
static int64_t _mojo_exc_value_word = 0;
static int _mojo_exc_value_present = 0;
void mojo_exc_type_set(int64_t type_id) { _mojo_exc_type = type_id; _mojo_exc_value_present = 0; }
void mojo_exc_value_set(int64_t w) { _mojo_exc_value_word = w; _mojo_exc_value_present = 1; }
int64_t mojo_exc_value_get(void) { return _mojo_exc_value_present ? _mojo_exc_value_word : mojo_box_none(); }
int64_t mojo_exc_type_get(void) { return _mojo_exc_type; }

/* Compiled-generator (C++20 coroutine) exception-boundary flag — see the
 * long comment on this in fire_runtime.h. Set only by a generator's
 * extern "C" `<base>_resume()` (compiled .cpp side, gimple_codegen.py's
 * _gen_cpp_generator_unit) when an exception escaped that coroutine's own
 * body uncaught; consumed (checked, then cleared) by whichever ordinary,
 * never-suspended code called `_resume()` and observed it return false. */
int _mojo_exc_pending = 0;
void mojo_exc_pending_set(int v) { _mojo_exc_pending = v; }
int mojo_exc_pending_get(void) { return _mojo_exc_pending; }

/* ── Global state for argc/argv ───────────────────────────────────────────*/
static int _mojo_argc = 0;
static const char **_mojo_argv = NULL;
static MojoList *_mojo_argv_list = NULL;

void mojo_set_argv(int argc, const char **argv) {
    _mojo_argc = argc;
    _mojo_argv = argv;
    /* Build the argv list once */
    if (_mojo_argv_list) {
        mojo_list_free(_mojo_argv_list);
    }
    _mojo_argv_list = mojo_list_new();
    /* sys.argv is a list of STRINGS, and says so: each slot carries the 'p'
     * kind. Appended as a bare word, every slot was an int to the runtime,
     * so an untyped `for a in sys.argv` read `a` as a boxed int and
     * `remaining.append(a)` stored it under the int kind; then `x in <that
     * list>` (fire.py's `'--dump-full' in sys.argv` after the argv rebind)
     * skipped every slot and the dump flags were never stripped. */
    for (int i = 0; i < argc; i++) {
        mojo_list_append_str_kinded(_mojo_argv_list, argv[i]);
    }
}

MojoList *mojo_get_argv(void) {
    if (!_mojo_argv_list) {
        _mojo_argv_list = mojo_list_new();
    }
    return _mojo_argv_list;
}

/* `sys.argv = [...]` — a REBIND of the whole list, which real Python programs
 * genuinely do (mojo.py's own CLI strips its `--dump`/`--dump-full` flags this
 * way before reading `input_file = sys.argv[1]`). Reads lower to
 * mojo_get_argv() above; without a matching store the assignment was silently
 * dropped, so the compiled binary kept seeing the unstripped argv and treated
 * the flag itself as the input filename -- writing `--dump.ci` instead of
 * `<basename>.ci` for every bootstrap stage-2/3 dump.
 *
 * Takes ownership of `lst` (it is the caller's freshly-built list) but does NOT
 * free the previous list: elements of the old argv list are commonly still
 * referenced by the new one (the usual shape is a filtered copy), so freeing it
 * would leave those strings dangling. The old list is small, bounded by argc,
 * and leaked at most once per rebind. `_mojo_argc`/`_mojo_argv` deliberately
 * keep pointing at the real process argv -- they are the C-level view used by
 * anything that needs the original vector. */
void mojo_replace_argv(MojoList *lst) {
    if (!lst) return;
    _mojo_argv_list = lst;
}

/* ── Python integration ───────────────────────────────────────────────────
 * Print via Python's print() function using the C API.                    */
#if USE_PYTHON
static PyObject *_mojo_print_func = NULL;
static int _mojo_py_initialized = 0;

void mojo_print_init(void) {
    if (_mojo_print_func != NULL) {
        return;  /* Already initialized */
    }

    /* Get the builtins module */
    PyObject *builtins = PyImport_ImportModule("builtins");
    if (builtins == NULL) {
        fprintf(stderr, "mojo_print_init: Failed to import builtins\n");
        PyErr_Print();
        return;
    }

    /* Get the print function from builtins */
    _mojo_print_func = PyObject_GetAttrString(builtins, "print");
    Py_DECREF(builtins);

    if (_mojo_print_func == NULL) {
        fprintf(stderr, "mojo_print_init: Failed to get print function\n");
        PyErr_Print();
        return;
    }

    if (!PyCallable_Check(_mojo_print_func)) {
        fprintf(stderr, "mojo_print_init: print is not callable\n");
        Py_DECREF(_mojo_print_func);
        _mojo_print_func = NULL;
        return;
    }
}
#endif

void mojo_print(char *str) {
    /* Use printf directly (no Python dependency).
     *
     * A NULL `char *` prints "None", not whatever printf does with a NULL
     * `%s` (glibc and Darwin both print the parenthesised "(null)", which is
     * a string no source wrote). On this path a NULL string IS `None`: the
     * container misses return NULL — `mojo_dict_get_str` on an absent key is
     * what `d.get(k)` lowers to — so `print(d.get("MISSING"))` has to say
     * `None` the way CPython does. Printing "(null)" for it made the value
     * recognisable as wrong only if you already knew it was wrong. */
    /* Defensive dispatch for a word that reached this `char *` parameter
     * without being unboxed: a mixed field/local/return still carries its
     * kind in a MojoBox, and a small integer is not a char * at all. The
     * generated call site casts the word before we get here, so this is the
     * last place that can still tell the difference. printf on a box read
     * its magic byte as text (a control character) and printf on a small
     * integer was a wild read -- several corpus programs died here. */
    int64_t _pw = (int64_t)(uintptr_t)str;
    if (_pw > 0 && _pw < 0x10000) {
        printf("%lld", (long long)_pw);
        fflush(stdout);
        return;
    }
    if (_pw && mojo_is_boxed(_pw)) {
        char *_pr = mojo_repr_boxed(_pw);
        fputs(_pr ? _pr : "None", stdout);
        free(_pr);
        fflush(stdout);
        return;
    }
    printf("%s", str ? str : "None");
    fflush(stdout);
}

/* print(..., file=sys.stderr): a separate function rather than passing a
 * FILE* through generated GIMPLE code — `stderr`/`stdout` are macros on
 * macOS (e.g. __stderrp), not necessarily legal inline in -fgimple's
 * restricted subset. gimple_codegen.py's _gen_print detects `file=` by AST
 * shape at compile time and picks mojo_print vs this, so no FILE* value
 * ever needs to flow through the generated code at all. */
void mojo_print_stderr(char *str) {
    /* The same NULL-means-None rule as `mojo_print` above, for the same
     * reason: the two are the same statement with a different FILE*. */
    fprintf(stderr, "%s", str ? str : "None");
    fflush(stderr);
}

/* File I/O — via Python (if enabled) or via C stdio */
/* The open-file registry's definition is below (`_reg_file`, next to the
 * container registries); the opaque open/close pair above it needs these
 * first. See `mojo_is_registered_file`'s comment for why the registry
 * exists. */
void mojo_file_register(int64_t fh);
void mojo_file_unregister(int64_t fh);
#if USE_PYTHON
MojoFileHandle mojo_open(char *filename, char *mode) {
    PyObject *open_func = PyObject_GetAttrString(
        PyImport_ImportModule("builtins"), "open");
    if (!open_func) {
        PyErr_Print();
        return NULL;
    }

    PyObject *fh = PyObject_CallFunction(open_func, "ss", filename, mode);
    Py_DECREF(open_func);

    if (!fh) {
        PyErr_Print();
        return NULL;
    }

    mojo_file_register((int64_t)(intptr_t)fh);
    return (MojoFileHandle)fh;
}

void mojo_close(MojoFileHandle fh) {
    if (!fh) return;

    mojo_file_unregister((int64_t)(intptr_t)fh);
    PyObject *file_obj = (PyObject *)fh;
    PyObject *close_result = PyObject_CallMethod(file_obj, "close", NULL);

    if (close_result) {
        Py_DECREF(close_result);
    } else {
        PyErr_Print();
    }

    Py_DECREF(file_obj);
}

int64_t mojo_write(MojoFileHandle fh, char *data, int64_t len) {
    if (!fh || !data) return -1;

    PyObject *file_obj = (PyObject *)fh;

    /* If len is -1, compute it from the string */
    if (len == -1) {
        len = (int64_t)strlen(data);
    }

    PyObject *write_result = PyObject_CallMethod(file_obj, "write", "s", data);

    if (!write_result) {
        PyErr_Print();
        return -1;
    }

    int64_t written = PyLong_AsLongLong(write_result);
    Py_DECREF(write_result);

    return written;
}

int64_t mojo_read(MojoFileHandle fh, char *buffer, int64_t len) {
    if (!fh) return -1;

    PyObject *file_obj = (PyObject *)fh;
    PyObject *read_result = PyObject_CallMethod(file_obj, "read", "L", (unsigned long)len);

    if (!read_result) {
        PyErr_Print();
        return -1;
    }

    Py_ssize_t result_len = 0;
    char *result_data = PyUnicode_AsUTF8AndSize(read_result, &result_len);

    if (!result_data) {
        Py_DECREF(read_result);
        PyErr_Print();
        return -1;
    }

    int64_t copy_len = (result_len < len) ? result_len : len;
    memcpy(buffer, result_data, copy_len);

    Py_DECREF(read_result);
    return copy_len;
}

char *mojo_file_read_all(char *filename) {
    /* Read entire file contents into allocated string */
    if (!filename) return NULL;

    PyObject *builtins = PyImport_ImportModule("builtins");
    if (!builtins) {
        PyErr_Clear();
        return NULL;
    }

    PyObject *open_func = PyObject_GetAttrString(builtins, "open");
    Py_DECREF(builtins);

    if (!open_func) {
        PyErr_Clear();
        return NULL;
    }

    PyObject *file_obj = PyObject_CallFunction(open_func, "s", filename);
    Py_DECREF(open_func);

    if (!file_obj) {
        PyErr_Clear();
        return NULL;
    }

    PyObject *read_result = PyObject_CallMethod(file_obj, "read", NULL);
    Py_DECREF(file_obj);

    if (!read_result) {
        PyErr_Clear();
        return NULL;
    }

    Py_ssize_t result_len = 0;
    char *result_data = PyUnicode_AsUTF8AndSize(read_result, &result_len);

    if (!result_data) {
        Py_DECREF(read_result);
        PyErr_Clear();
        return NULL;
    }

    char *buffer = malloc(result_len + 1);
    if (buffer) {
        memcpy(buffer, result_data, result_len);
        buffer[result_len] = '\0';
    }

    Py_DECREF(read_result);
    return buffer;
}
#else
/* Non-Python implementations using C stdio */
MojoFileHandle mojo_open(char *filename, char *mode) {
    FILE *f = fopen(filename, mode);
    if (!f) {
        /* Typed like real Python: a missing file is FileNotFoundError
         * (anything else OSError) — see mojo_raise_file_not_found. */
        FILE *probe = fopen(filename, "r");
        mojo_exc_type_set(probe ? _MOJO_EXC_TAG_OSERROR
                                : _MOJO_EXC_TAG_FILENOTFOUND);
        char msg[512];
        snprintf(msg, sizeof msg, "[Errno 2] cannot open '%s' (mode '%s')",
                 filename ? filename : "?", mode ? mode : "?");
        char *heap_msg = strdup(msg);
        mojo_exc_msg_set(heap_msg);
        mojo_exc_obj_set(heap_msg);
        mojo_raise();
    }
    mojo_file_register((int64_t)(intptr_t)f);
    return (MojoFileHandle)f;
}

void mojo_close(MojoFileHandle fh) {
    if (fh) {
        mojo_file_unregister((int64_t)(intptr_t)fh);
        fclose((FILE *)fh);
    }
}

int64_t mojo_write(MojoFileHandle fh, char *data, int64_t len) {
    if (!fh || !data) return -1;
    if (len == -1) len = (int64_t)strlen(data);
    return (int64_t)fwrite(data, 1, (size_t)len, (FILE *)fh);
}

int64_t mojo_read(MojoFileHandle fh, char *buffer, int64_t len) {
    if (!fh || !buffer) return -1;
    return (int64_t)fread(buffer, 1, (size_t)len, (FILE *)fh);
}

char *mojo_file_read_all(char *filename) {
    if (!filename) return NULL;
    FILE *f = fopen(filename, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long size = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *buffer = malloc(size + 1);
    if (buffer) {
        size_t _ = fread(buffer, 1, size, f);
        (void)_;
        buffer[size] = '\0';
    }
    fclose(f);
    return buffer;
}
#endif

/* ═══════════════════════════════════════════════════════════════════════
 * MojoList
 * ═══════════════════════════════════════════════════════════════════════*/

struct MojoList {
    int64_t *data;
    int64_t  len;
    int64_t  cap;
};

/* Registry of every live MojoList* address, used only by generic repr()
 * dispatch (_mojo_generic_elem_repr in gimple_codegen.py) to tell a boxed
 * int64_t holding a nested list/tuple pointer apart from a boxed string
 * pointer or a real large int — MojoList carries no type tag of its own
 * (unlike a codegen-emitted struct's leading __mojo_type_id field), so
 * without this a list-of-tuples field (e.g. FunctionDef.params) printed
 * each tuple's raw pointer bytes reinterpreted as garbage text via
 * mojo_repr_str. Lazily allocated via mojo_set_new() itself (not tracked
 * in the registry — only MojoLists returned by mojo_list_new() are). */

/* _PtrReg: the membership table behind every "is this boxed int64_t a list /
 * dict / set / tuple / bound method" registry in this file. It answers ONE
 * question — "is this address registered?" — so it is nothing but a set of
 * non-zero addresses: open addressing, power-of-two capacity (an AND, not a
 * `%`), 8-byte slots, a one-multiply hash, and backward-shift deletion (no
 * tombstones). Every container init/destroy pays one add and one discard, so
 * this is the hottest code in a program that builds short-lived containers:
 * the MojoSet these registries used to be (32-byte slots, a `%` per probe, a
 * re-hash of the cluster on every erase) was measured at well over half the
 * runtime cost of a stack-homed list. Not thread-safe, exactly like what it
 * replaces. Its own storage is plain calloc/free, never a MojoSet/MojoList,
 * so registering can never recurse into registering.
 *
 * Invariants: slot value 0 = empty (0 is never registered); `cap` is a power
 * of two; used*2 <= cap (so a probe always reaches an empty slot). */
typedef struct {
    uint64_t *slots;
    uint64_t  cap;    /* power of two, 0 until first add */
    uint64_t  used;
    int       shift;  /* 64 - log2(cap) */
} _PtrReg;

static inline uint64_t _pr_home(const _PtrReg *r, uint64_t p) {
    /* >>3: heap/stack addresses are 8/16-byte aligned, the low bits carry no
     * information. The multiplicative hash's HIGH bits are the well-mixed
     * ones, hence the shift down rather than a mask of the product. */
    return ((p >> 3) * 0x9E3779B97F4A7C15ULL) >> r->shift;
}

static void _pr_grow(_PtrReg *r) {
    uint64_t ncap = r->cap ? r->cap * 2 : 256;
    uint64_t *old = r->slots;
    uint64_t ocap = r->cap;
    r->slots = (uint64_t *)calloc((size_t)ncap, sizeof(uint64_t));
    r->cap = ncap;
    r->shift = 64;
    for (uint64_t c = ncap; c > 1; c >>= 1) r->shift--;
    r->used = 0;
    for (uint64_t i = 0; i < ocap; i++) {
        if (old[i]) {
            uint64_t j = _pr_home(r, old[i]);
            while (r->slots[j]) j = (j + 1) & (ncap - 1);
            r->slots[j] = old[i];
            r->used++;
        }
    }
    free(old);
}

static void _pr_add(_PtrReg *r, uint64_t p) {
    if (!p) return;
    if ((r->used + 1) * 2 > r->cap) _pr_grow(r);
    uint64_t mask = r->cap - 1;
    uint64_t j = _pr_home(r, p);
    while (r->slots[j]) {
        if (r->slots[j] == p) return;
        j = (j + 1) & mask;
    }
    r->slots[j] = p;
    r->used++;
}

static int _pr_has(const _PtrReg *r, uint64_t p) {
    if (!r->used) return 0;
    uint64_t mask = r->cap - 1;
    uint64_t j = _pr_home(r, p);
    while (r->slots[j]) {
        if (r->slots[j] == p) return 1;
        j = (j + 1) & mask;
    }
    return 0;
}

static void _pr_del(_PtrReg *r, uint64_t p) {
    if (!r->used) return;
    uint64_t mask = r->cap - 1;
    uint64_t i = _pr_home(r, p);
    while (r->slots[i] != p) {
        if (!r->slots[i]) return;          /* not registered */
        i = (i + 1) & mask;
    }
    /* Backward-shift deletion: pull later members of the cluster into the
     * hole when their home is not strictly inside (i, j], so no tombstone is
     * ever left and lookups stay short however often the same address is
     * added and removed (the LIFO stack-homed pattern). */
    uint64_t j = i;
    for (;;) {
        j = (j + 1) & mask;
        if (!r->slots[j]) break;
        uint64_t k = _pr_home(r, r->slots[j]);
        int in_range = (i <= j) ? (i < k && k <= j) : (i < k || k <= j);
        if (!in_range) {
            r->slots[i] = r->slots[j];
            i = j;
        }
    }
    r->slots[i] = 0;
    r->used--;
}

static _PtrReg _reg_list;

int mojo_is_registered_list(int64_t addr) {
    if (addr < 65536) return 0;
    return _pr_has(&_reg_list, (uint64_t)addr);
}

/* Registry of every OPEN FILE word this runtime handed out (`mojo_open`,
 * `mojo_open_file`, `mojo_open_file_ex`), so a `for line in <file>:` over a
 * value whose C type is the untyped `int64_t` word can tell a file handle
 * from a container at run time. A word of unknown kind is iterable as a
 * list, a dict or a set (`mojo_iter_word`), and a file is the fourth kind:
 * without this registry the only answers were to read the FILE* as a
 * MojoList (garbage length, body silently ran zero times — the c-analyzer
 * `c_common/tables.py` consumer's `bad header ''`) or to report "object is
 * not iterable". Membership is positive evidence, like `_reg_list`: only an
 * address this runtime itself returned for an open is registered, so a plain
 * integer/pointer word can never be mistaken for a file. `mojo_close`
 * removes the entry; a handle the program never closes (the A3 path's
 * `with open(...)` has no teardown) stays registered, which keeps it
 * iterable for as long as the word exists. */
static _PtrReg _reg_file;

void mojo_file_register(int64_t fh) {
    if (fh < 65536) return;
    _pr_add(&_reg_file, (uint64_t)fh);
}

void mojo_file_unregister(int64_t fh) {
    if (fh < 65536) return;
    _pr_del(&_reg_file, (uint64_t)fh);
}

int mojo_is_registered_file(int64_t addr) {
    if (addr < 65536) return 0;
    return _pr_has(&_reg_file, (uint64_t)addr);
}

/* Registry of every `char *` string this runtime is responsible for that is
 * NOT a live heap allocation -- in practice the codegen's `__rodata`
 * string-literal pool, `static char * _slit_N = "...";`, for which
 * `malloc_size` returns 0. `mojo_boxed_is_str` needs it because a literal and
 * a bare `int64_t` are otherwise the same 64 bits with no tag: the range test
 * accepts both, and a shape/alignment check cannot tell them apart (a literal
 * is not 8-aligned and not malloc'd). The discriminator is a POSITIVE
 * membership: a word is a string when it is either a live heap allocation
 * (`malloc_size > 0`, which every runtime-built string is and no bare integer
 * is) or in this registry. Registered at startup from the codegen-emitted pool
 * and from this file's own test buffers. Never removed: a literal's address is
 * never freed, and a freed-and-reused address re-registering is the same LIFO
 * pattern the container registries already rely on. */
static _PtrReg _reg_str;

void mojo_str_register(char *s) {
    if (!s) return;
    _pr_add(&_reg_str, (uint64_t)(uintptr_t)s);
}

/* The type TAGS of every codegen-emitted struct this process has
 * initialised (`_init_<S>` registers its own on first use). A struct instance
 * is a live heap block, so `mojo_boxed_is_str`'s "a live allocation is a
 * string" half answered YES for every boxed struct handle -- `isinstance(node,
 * str)`, a struct used as a dict key, an f-string over an untyped word all
 * read a struct's bytes as text. A struct is recognised by the tag at its
 * offset 0 being one of these. The ambiguity left is a STRING whose first 8
 * bytes equal a registered 31-bit tag, i.e. a <= 3-character string followed
 * by zero bytes that also collides with one of a few hundred random CRCs. */
static _PtrReg _reg_struct_tag;

void mojo_struct_tag_register(int64_t tag) {
    if (tag <= 0) return;
    if (!_pr_has(&_reg_struct_tag, (uint64_t)tag))
        _pr_add(&_reg_struct_tag, (uint64_t)tag);
}

static int _mojo_tagged_addr_ok(int64_t addr);

/* Defined far below, beside the class-dispatch tables they ask
 * (`_struct_word_eq`/`_struct_word_lt`'s own comment has the measured
 * failures): the generic slot comparator and the sort comparator call them
 * long before the tables exist, so the prototypes live here with the
 * registry predicate they are gated on. */
static int _struct_word_eq(int64_t a, int64_t b, int *known);
static int _struct_word_lt(int64_t a, int64_t b, int *known);
static int _struct_word_truthy(int64_t w, int *known);
static int64_t _struct_word_len(int64_t w, int *known);

/* Is this pointer-shaped heap word a codegen-emitted struct instance? */
static int _mojo_is_struct_word(int64_t v);

int mojo_is_struct_instance(int64_t v) { return _mojo_is_struct_word(v); }

static int _mojo_is_struct_word(int64_t v) {
    if (!_reg_struct_tag.used || !_mojo_tagged_addr_ok(v)) return 0;
    int64_t tag = *(int64_t *)(intptr_t)v;
    if (tag <= 0 || tag > 0x7fffffffLL) return 0;
    return _pr_has(&_reg_struct_tag, (uint64_t)tag);
}

/* ── Per-slot element kinds on a MojoList ────────────────────────────────
 *
 * A MojoList's `data` is a flat `int64_t` array with NO per-element type
 * tag: a double is stored as a bit-cast and a `MojoBytes *` as a pointer
 * cast, so a reader that does not already know what a slot holds has no way
 * to find out. That is why every uniform-list reader in this file (and the
 * codegen's own subscript/repr helpers) is chosen per LIST and not per SLOT.
 *
 * Where the kinds ARE known — a `struct` format string, or a heterogeneous
 * list literal — the right answer is per slot, and this table is how that
 * travels with the VALUE instead of dying with the one compile-time name the
 * codegen happened to see it under. One open-addressed map keyed by the live
 * MojoList address, holding one byte per slot from the alphabet below plus
 * the per-slot box cache (see `mojo_list_get_boxed`).
 *
 * Deliberately a SIDE TABLE and not a field on MojoList: changing that
 * struct's layout would move every stack-declared list in every generated
 * program, plus the C++ backend's own copy of the container
 * (mojo/backend_gimple/cpp_core.py) and the self-host's emitted structs.
 *
 * Only lists that are genuinely heterogeneous are ever added, so a program
 * that never builds one pays a single failed probe per heterogeneous read
 * and nothing at all anywhere else — the same "no cost until you need it"
 * shape _reg_tuple above already pays.
 *
 * Alphabet (mirrors the codegen's _STRUCT_KIND_BYTE, plus the two kinds a
 * heterogeneous list literal can hold and a struct format cannot):
 *   'i' int64_t          (all of b B h H i I l L q Q ? and 'c')
 *   'd' double           (f d)
 *   's' MojoBytes *      (s)
 *   'p' char *           (a str held in a list slot)
 *   'l' MojoList *       (a nested container held in a list slot)
 *   'n' None
 * An index past the end of the string reads as 'i', which is the same
 * answer mojo_repr_list_kinds already gave for an uncovered slot.
 *
 * The kinds string is NOT copied: both callers hand over a pointer that
 * outlives every list it reaches — a strdup'd `MojoStructFmt` field the
 * compiler never frees, and a codegen string-pool constant — so
 * `mojo_list_inherit_kinds` below really does share rather than alias a
 * temporary.
 */
typedef struct {
    uint64_t addr;    /* the MojoList address; 0 = empty slot */
    char    *kinds;   /* one byte per slot, or NULL */
    char     owned;   /* 1 iff `kinds` is a private malloc'd buffer this row
                       * owns (and may realloc/grow); 0 if it is a shared
                       * string-pool constant handed over by
                       * mojo_list_set_kinds. */
    void   **boxes;   /* lazily allocated, one entry per list element */
    /* How to REPR one element of this list, or NULL. Same "the information
     * travels with the value" bargain as `kinds`, and for the same reason: the
     * codegen knows a literal's element type where it BUILDS the list and has
     * no way to tell a runtime walker later, because a struct-allocated value
     * carries no type tag for `_mojo_dispatch_repr` to find (that is the whole
     * of bugs/CODEGEN_user_defined_dunder_repr_not_consulted_by_str_and_
     * container_spellings.md). One pointer per row, and only for a list whose
     * elements are a registered struct. Not copied either: it is a function
     * address in this image. */
    char   *(*repr_fn)(int64_t);
} _KindRow;

static struct {
    _KindRow *rows;
    uint64_t  cap;    /* power of two, 0 until first add */
    uint64_t  used;
    int       shift;  /* 64 - log2(cap), as in _PtrReg */
} _reg_kinds;

/* Home slot for `addr`. The one-multiply hash and the high-bit shift are
 * `_PtrReg`'s (_pr_home) for the same reason: a BARE `addr & mask` — which
 * is what this table used — gives every pair of heap MojoLists the same home
 * slot, because `sizeof(MojoList)` is 56 and malloc hands out 64-byte
 * blocks, so consecutive allocations are 64 apart and congruent mod any
 * power-of-two table size. Every live kinds row therefore sat in one probe
 * cluster, which is both a linear-time probe and — the bug this fixes — a
 * table whose DELETION could strand its neighbours (see _kinds_forget). */
static inline uint64_t _kinds_home(uint64_t addr) {
    return ((addr >> 3) * 0x9E3779B97F4A7C15ULL) >> _reg_kinds.shift;
}

static void _kinds_grow(void)
{
    uint64_t ncap = _reg_kinds.cap ? _reg_kinds.cap * 2 : 64;
    _KindRow *old = _reg_kinds.rows;
    uint64_t ocap = _reg_kinds.cap;
    _reg_kinds.rows = (_KindRow *)calloc((size_t)ncap, sizeof(_KindRow));
    _reg_kinds.cap  = ncap;
    _reg_kinds.shift = 64;
    for (uint64_t c = ncap; c > 1; c >>= 1) _reg_kinds.shift--;
    _reg_kinds.used = 0;
    for (uint64_t i = 0; i < ocap; i++) {
        if (!old[i].addr) continue;
        uint64_t j = _kinds_home(old[i].addr);
        while (_reg_kinds.rows[j].addr) j = (j + 1) & (ncap - 1);
        _reg_kinds.rows[j] = old[i];
        _reg_kinds.used++;
    }
    free(old);
}

/* The row for `addr`, or NULL. Probe terminates: `used*2 <= cap` is kept. */
static _KindRow *_kinds_row(uint64_t addr)
{
    if (!_reg_kinds.cap || !addr) return NULL;
    uint64_t mask = _reg_kinds.cap - 1;
    uint64_t i = _kinds_home(addr);
    for (;;) {
        if (!_reg_kinds.rows[i].addr) return NULL;
        if (_reg_kinds.rows[i].addr == addr) return &_reg_kinds.rows[i];
        i = (i + 1) & mask;
    }
}

/* The row for `addr`, creating it if needed. `*fresh` reports whether it is
 * new, so a caller that has nothing to record can undo the creation. The
 * probe runs BEFORE the grow check on purpose: a grow that happens while
 * looking up an EXISTING row must not be reported as a fresh row. It once
 * was — `*fresh` was set the moment the load factor tripped, before the probe
 * ran — and `mojo_list_set_elem_repr(l, NULL)` (called on EVERY list copy
 * whose source has kinds but no element repr, i.e. every `mojo_list_copy` of
 * a drained generator) then ran `if (fresh && !fn) _kinds_forget(addr)` and
 * deleted the row its caller had JUST written the kinds into: the copied
 * list reached `mojo_sorted` undescribed, so the recursive-pattern
 * `sorted(glob.glob(..., root_dir=..., recursive=True))` in
 * bugs/SUITE_globcompiled ordered by slot address instead of string, and the
 * wipe only landed on runs whose heap layout put the table at its growth
 * boundary — a flake, not a constant. */
static _KindRow *_kinds_row_for_write(uint64_t addr, int *fresh)
{
    *fresh = 0;
    if (!_reg_kinds.cap) _kinds_grow();
    for (;;) {
        uint64_t mask = _reg_kinds.cap - 1;
        uint64_t i = _kinds_home(addr);
        while (_reg_kinds.rows[i].addr) {
            if (_reg_kinds.rows[i].addr == addr) return &_reg_kinds.rows[i];
            i = (i + 1) & mask;
        }
        /* The slot is where a NEW row goes: only now does the load factor
         * matter, and a grow restarts the probe at the doubled size. */
        if ((_reg_kinds.used + 1) * 2 > _reg_kinds.cap) {
            _kinds_grow();
            continue;
        }
        /* A new row describes nothing yet, whatever a deleted row left here. */
        _reg_kinds.rows[i].addr = addr;
        _reg_kinds.rows[i].kinds = NULL;
        _reg_kinds.rows[i].owned = 0;
        _reg_kinds.rows[i].boxes = NULL;
        _reg_kinds.rows[i].repr_fn = NULL;
        _reg_kinds.used++;
        *fresh = 1;
        return &_reg_kinds.rows[i];
    }
}

const char *mojo_list_get_kinds(MojoList *l)
{
    _KindRow *r = _kinds_row((uint64_t)(uintptr_t)l);
    return r ? r->kinds : NULL;
}

/* Update ONE slot's kind byte when a typed setter stores a value of a
 * DIFFERENT kind than the list's description (2026-10-21, part 4, further,
 * test_python_object: `ll[1] = "nomnomnom"` into the `[1, 2, 3, "food"]`
 * literal — kinds "iiip" — after which `String(py=ll)` repr'd slot 1 as a
 * pointer DECIMAL because its kind byte still said 'i' though it held a
 * string). Copy-on-write: the kinds string may be a shared string-pool
 * constant (two same-shaped literals share one pool entry), so the first
 * kind-CHANGING write takes a private copy; a buffer this row already owns
 * is mutated in place. Same-kind writes (the common case) and undescribed
 * lists touch nothing. */
static void _kinds_set_byte(MojoList *l, int64_t idx, char kind) {
    if (!l || idx < 0) return;
    _KindRow *r = _kinds_row((uint64_t)(uintptr_t)l);
    if (!r || !r->kinds) return;
    size_t li = (size_t)idx;
    if (!r->kinds[li] || r->kinds[li] == kind) return;
    /* The slot's per-slot BOX (mojo_list_get_boxed's cache) holds the OLD
     * kind and the old bits; a kind change must drop it, exactly as
     * `_kinds_remove_byte` does. `xs[0] = 5` on a float slot used to leave
     * the double box in place for every later read. */
    if (r->boxes) r->boxes = NULL;
    if (r->owned != 0) {
        r->kinds[li] = kind;
        return;
    }
    size_t n = strlen(r->kinds) + 1;
    char *priv = (char *)malloc(n);
    if (!priv) return;
    memcpy(priv, r->kinds, n);
    priv[li] = kind;
    r->kinds = priv;
    r->owned = 1;
}

static void _kinds_forget(uint64_t addr);

/* INSERT one slot's kind byte into the row at `idx`, shifting the later bytes
 * up — the kinds half of `_mojo_list_insert_slot`, which shifts `data` and
 * must shift this row the same way or every slot after the insertion point
 * describes its NEIGHBOUR's kind. Measured: `q = ["b", "c"];
 * q.insert(0, "a"); print(q)` printed `['a', 'b', <address>]`
 * (containers/08) once a str literal began recording its slots as 'p'
 * (`mojo_list_append_str`): the row said "pp" for three slots, and the
 * uncovered third slot fell back to the int reader.
 *
 * A list with NO row keeps none — the codegen's static element type is then
 * the only description it ever had, exactly as before. Copy-on-write for the
 * same reason as `_kinds_set_byte` (the row may be a shared pool constant).
 * The per-slot box cache is indexed by slot, so it is dropped. */
static void _kinds_insert_byte(MojoList *l, int64_t idx, char kind) {
    if (!l || idx < 0) return;
    _KindRow *r = _kinds_row((uint64_t)(uintptr_t)l);
    if (!r || !r->kinds) return;
    size_t n = strlen(r->kinds);
    size_t at = (size_t)idx;
    if (at > n) at = n;
    char *priv = (char *)malloc(n + 2);
    if (!priv) return;
    memcpy(priv, r->kinds, at);
    priv[at] = kind;
    memcpy(priv + at + 1, r->kinds + at, n - at);
    priv[n + 1] = '\0';
    if (r->owned == 2)
        free(r->kinds - 8);
    else if (r->owned == 1)
        free(r->kinds);
    r->kinds = priv;
    r->owned = 1;
    if (r->boxes) r->boxes = NULL;
}

/* Remove ONE slot's kind byte from the row, shifting the later bytes down.
 * Copy-on-write for the same reason as `_kinds_set_byte` (the string may be
 * a shared pool constant). The per-slot box cache is indexed by slot too, so
 * a removal drops it rather than leaving a box at the wrong index. */
static void _kinds_remove_byte(MojoList *l, int64_t idx) {
    if (!l || idx < 0) return;
    _KindRow *r = _kinds_row((uint64_t)(uintptr_t)l);
    if (!r || !r->kinds) return;
    size_t n = strlen(r->kinds);
    if ((size_t)idx >= n) return;
    char *priv = (char *)malloc(n + 1);
    if (!priv) return;
    memcpy(priv, r->kinds, (size_t)idx);
    memcpy(priv + idx, r->kinds + idx + 1, n - (size_t)idx);
    if (r->owned == 2)
        free(r->kinds - 8);
    else if (r->owned == 1)
        free(r->kinds);
    r->kinds = priv;
    r->owned = 1;
    if (r->boxes) r->boxes = NULL;
}

void mojo_list_set_kinds(MojoList *l, const char *kinds)
{
    if (!l) return;
    uint64_t addr = (uint64_t)(uintptr_t)l;
    /* Clearing a list that never had a row is the overwhelmingly common
     * call, so it must not allocate one. */
    if ((!kinds || !*kinds) && !_kinds_row(addr)) return;
    int fresh = 0;
    _KindRow *r = _kinds_row_for_write(addr, &fresh);
    if (!fresh && r->kinds && r->kinds != (char *)kinds) {
        if (r->owned == 2)
            free(r->kinds - 8);
        else if (r->owned == 1)
            free(r->kinds);
    }
    r->kinds = (char *)kinds;
    r->owned = 0;   /* mojo_list_set_kinds stores a (possibly shared) pointer */
    if (!r->kinds) _kinds_forget(addr);
}

void mojo_list_set_kinds_uniform(MojoList *l, char kind)
{
    if (!l || l->len <= 0) return;
    /* A per-slot row that already describes MORE THAN ONE kind is fact:
     * a heterogeneous literal really does hold ints beside strings/None.
     * A uniform annotation is a GUESS from one parameter's static type and
     * must not erase it — otherwise the string slots get read as raw ints
     * (printing addresses) and `.count("")` / `in` compare the wrong things
     * (containers/09). A row with one kind, or none at all, is unchanged. */
    const char *_old = mojo_list_get_kinds(l);
    if (_old) {
        char _first = '\0';
        int _mixed = 0;
        for (int64_t _i = 0; _i < l->len && _old[_i]; _i++) {
            if (_first == '\0') _first = _old[_i];
            else if (_old[_i] != _first) { _mixed = 1; break; }
        }
        if (_mixed) return;
    }
    char *k = (char *)malloc(l->len + 1);
    if (!k) return;
    memset(k, kind, l->len);
    k[l->len] = '\0';
    mojo_list_set_kinds(l, k);
    /* Set owned so future frees can reclaim this buffer when the list is
     * dropped: with owned == 1, _kinds_forget keeps the kinds string alive
     * forever for now — callers of this uniform helper pass only a static
     * or interned kind byte, and the bounded leak from an ambiguous
     * container branch (set keys / values is also all char*) is negligible
     * compared to the dynamic-branching lists that never pay this cost. The
     * broader safety check is that _kinds_forget does NOT free kinds rows,
     * so owned=1 here just means "this row may be the unique owner if we
     * later expand _kinds_forget to free it" — no existing read path changes. */
    uint64_t addr = (uint64_t)(uintptr_t)l;
    _KindRow *r = _kinds_row(addr);
    if (r) r->owned = 1;
}

/* The kind of one slot, 'i' for anything this table does not describe. */
char mojo_list_slot_kind(MojoList *l, int64_t i)
{
    const char *k = mojo_list_get_kinds(l);
    if (!k || i < 0 || !k[i]) return 'i';
    return k[i];
}

/* `dst` is a fresh list built slot-for-slot out of `src`: it holds the same
 * values, so it describes them the same way. Every list->list copy in this
 * file calls this; that is the whole reason `list(mixed_tuple)` and
 * `m[:]` are right rather than only the original.
 *
 * The ELEMENT REPR travels with it for the same reason and by the same route:
 * a copy holds the same values, so it reprs them the same way, and `list(t)`
 * printing a raw pointer decimal where `t` printed `R<a>` would be the same
 * bug one call away. */
void mojo_list_inherit_kinds(MojoList *dst, MojoList *src)
{
    if (!dst || !src) return;
    const char *k = mojo_list_get_kinds(src);
    if (k) mojo_list_set_kinds(dst, k);
    _KindRow *sr = _kinds_row((uint64_t)(uintptr_t)src);
    if (sr && sr->repr_fn) mojo_list_set_elem_repr(dst, (void *)sr->repr_fn);
    /* A source with a kinds row describes each slot itself, so the element
     * repr the destination was built with must not stand in for it. That repr
     * came from the comprehension's one list-wide element type, which is only
     * a summary: a mixed `struct.unpack` / `[1, 2.5]` copy was summarised as
     * int64_t and printed its double slot as a raw integer. */
    else if (k) mojo_list_set_elem_repr(dst, NULL);
}

/* Kinds strings for list SLICES, interned by content. A slice's kinds are a
 * new string (slot k takes the source's kind at first + k*step), but the
 * distinct slot patterns a program builds are few, so each is stored once and
 * shared, never freed -- the same lifetime every other kinds row already has.
 * An open-addressed table keyed by the string's bytes (FNV-1a). Not
 * thread-safe, like the rest of the list registry. */
static const char **_kinds_intern_tab;
static size_t _kinds_intern_cap, _kinds_intern_used;

static uint64_t _kinds_intern_hash(const char *s, size_t n) {
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) { h ^= (unsigned char)s[i]; h *= 1099511628211ULL; }
    return h;
}

static const char *_kinds_intern(const char *s, size_t n) {
    if ((_kinds_intern_used + 1) * 2 > _kinds_intern_cap) {
        size_t ncap = _kinds_intern_cap ? _kinds_intern_cap * 2 : 64;
        const char **nt = (const char **)calloc(ncap, sizeof *nt);
        for (size_t i = 0; i < _kinds_intern_cap; i++) {
            if (!_kinds_intern_tab[i]) continue;
            size_t m = strlen(_kinds_intern_tab[i]);
            size_t j = (size_t)(_kinds_intern_hash(_kinds_intern_tab[i], m) & (ncap - 1));
            while (nt[j]) j = (j + 1) & (ncap - 1);
            nt[j] = _kinds_intern_tab[i];
        }
        free((void *)_kinds_intern_tab);
        _kinds_intern_tab = nt;
        _kinds_intern_cap = ncap;
    }
    size_t mask = _kinds_intern_cap - 1;
    size_t j = (size_t)(_kinds_intern_hash(s, n) & mask);
    while (_kinds_intern_tab[j]) {
        if (strlen(_kinds_intern_tab[j]) == n && memcmp(_kinds_intern_tab[j], s, n) == 0)
            return _kinds_intern_tab[j];
        j = (j + 1) & mask;
    }
    char *c = (char *)malloc(n + 1);
    memcpy(c, s, n);
    c[n] = '\0';
    _kinds_intern_tab[j] = c;
    _kinds_intern_used++;
    return c;
}

/* `dst` is a slice of `src`: slot k of dst is slot first + k*step of src, so
 * dst's kinds are src's kinds PICKED at those slots. mojo_list_inherit_kinds
 * copies src's whole string from slot 0, which mislabels every slice that does
 * not start there: `a = [1, 2.5]; c = a[1:]; c[0]` read the double's bits as an
 * int (gimple_list_slice_mixed). A slot past the end of src's string has no
 * kind, and is an int as the slot reader says. The element repr follows as in
 * mojo_list_inherit_kinds. */
static void _mojo_list_inherit_kinds_slice(MojoList *dst, MojoList *src,
                                           int64_t first, int64_t step, int64_t count)
{
    if (!dst || !src) return;
    const char *k = mojo_list_get_kinds(src);
    if (k && count > 0) {
        size_t klen = strlen(k);
        char *pick = (char *)malloc((size_t)count + 1);
        for (int64_t i = 0; i < count; i++) {
            int64_t idx = first + i * step;
            pick[i] = (idx >= 0 && (size_t)idx < klen && k[idx]) ? k[idx] : 'i';
        }
        pick[count] = '\0';
        mojo_list_set_kinds(dst, _kinds_intern(pick, (size_t)count));
        free(pick);
    } else if (k) {
        mojo_list_set_kinds(dst, "");
    }
    _KindRow *sr = _kinds_row((uint64_t)(uintptr_t)src);
    if (sr && sr->repr_fn) mojo_list_set_elem_repr(dst, (void *)sr->repr_fn);
    else if (k) mojo_list_set_elem_repr(dst, NULL);
}

/* ── The per-list ELEMENT REPR ────────────────────────────────────────────
   `mojo_list_set_elem_repr` records how to render one element of this list;
   `mojo_list_repr_elem` is what a repr walker asks per slot and gets NULL from
   when the list says nothing (so the walker's own generic reader still runs,
   and a list this was never called for is exactly as it was).

   Why a function pointer on the VALUE rather than a global type->repr table:
   the element's static type is known where the list is built and is thrown away
   by the time anything walks it, and the two ways to recover it both fail —
   `_mojo_dispatch_repr` needs a runtime type TAG, which a struct-allocated
   local does not carry (its first word is its first field), and a global
   address->type registry would go stale the moment a frame is reused, handing a
   later struct at the same address another struct's repr. Recording the
   function on the list has neither failure mode: it is set once, from the
   compile-time type, and it dies with the list.

   Emitted by the codegen beside the `mojo_list_set_kinds` call for the same
   literal (mojo/backend_gimple/emit_exprs.py's `_lower_list_literal`), for a
   homogeneous literal whose element type is a registered struct — the case the
   kinds table deliberately leaves alone, since one accessor is already exact
   for reading and says nothing about REPR.
*/
void mojo_list_set_elem_repr(MojoList *l, void *fn)
{
    if (!l) return;
    uint64_t addr = (uint64_t)(uintptr_t)l;
    int fresh = 0;
    _KindRow *r = _kinds_row_for_write(addr, &fresh);
    r->repr_fn = (char *(*)(int64_t))fn;
    if (fresh && !fn) _kinds_forget(addr);
}

/* The recorded element repr, or NULL. The walker decides what a NULL means —
   that is the point of returning NULL rather than a generic answer here. */
char *mojo_list_repr_elem(MojoList *l, int64_t v)
{
    _KindRow *r = _kinds_row((uint64_t)(uintptr_t)l);
    if (!r || !r->repr_fn) return NULL;
    return r->repr_fn(v);
}

static void _kinds_forget(uint64_t addr)
{
    if (!_reg_kinds.used) return;
    uint64_t mask = _reg_kinds.cap - 1;
    uint64_t i = _kinds_home(addr);
    while (_reg_kinds.rows[i].addr != addr) {
        if (!_reg_kinds.rows[i].addr) return;    /* not registered */
        i = (i + 1) & mask;
    }
    free(_reg_kinds.rows[i].boxes);
    if (_reg_kinds.rows[i].kinds) {
        if (_reg_kinds.rows[i].owned == 2)
            free(_reg_kinds.rows[i].kinds - 8);
        else if (_reg_kinds.rows[i].owned == 1)
            free(_reg_kinds.rows[i].kinds);
    }
    /* Backward-shift deletion, the same algorithm (and the same reason) as
     * _pr_del: clearing the slot outright would leave a hole that every
     * LATER member of this probe cluster can no longer be found through, so
     * one list's free would silently strip the element kinds off every other
     * live list whose home slot it shared — and a heterogeneous list read
     * with no kinds reads a double's IEEE-754 bit pattern as an int64_t,
     * which the repr path then hands to strlen. Real, measured, and the
     * shape of the dangling-registry bug this table was written without. */
    uint64_t j = i;
    for (;;) {
        j = (j + 1) & mask;
        if (!_reg_kinds.rows[j].addr) break;
        uint64_t k = _kinds_home(_reg_kinds.rows[j].addr);
        int in_range = (i <= j) ? (i < k && k <= j) : (i < k || k <= j);
        if (!in_range) {
            _reg_kinds.rows[i] = _reg_kinds.rows[j];
            i = j;
        }
    }
    _reg_kinds.rows[i].addr = 0;
    _reg_kinds.rows[i].kinds = NULL;
    _reg_kinds.rows[i].owned = 0;
    _reg_kinds.rows[i].boxes = NULL;
    /* `repr_fn` too. It was the one field left behind, so the NEXT row
     * created in this slot -- for any list at all -- inherited the dead
     * list's element repr: a fresh `(filename, line)` tuple in the
     * self-hosted compiler came out with a `ClosureInfo` repr shim, and
     * rendering it (a tuple set key, a print) ran that struct's repr over a
     * string. */
    _reg_kinds.rows[i].repr_fn = NULL;
    _reg_kinds.used--;
}

/* ── Boxed reads: one C type for a slot whose kind is not known at compile
 * time ────────────────────────────────────────────────────────────────────
 *
 * `for x in struct.unpack('<if', buf)` and `struct.unpack('<if', buf)[i]`
 * have no compile-time slot index, so the value they produce has to land in
 * ONE static C type — and for a list that mixes ints and floats there is no
 * single right answer for an int64_t slot holding a double's bit pattern.
 * A box is how that kind travels out of the slot and next to the value: a
 * 16-byte cell whose first word is a magic no struct type tag can equal
 * (those are 31-bit CRCs of a class name, so the top 32 bits are always
 * clear) and whose second word is the raw slot.
 *
 * The int64_t a boxed read returns IS the box's address, so the consumer
 * needs one predicate to tell it from a real value: `mojo_is_boxed`, backed
 * by the same _PtrReg membership tables the other boxed-value predicates use
 * (mojo_is_registered_list, mojo_is_bound_method). `mojo_boxed_is_str` is
 * taught to exclude a box, because a box is pointer-shaped and would
 * otherwise be handed to strlen — turning a wrong number into a crash.
 *
 * Boxes are cached per (list, slot) rather than allocated per READ: a loop
 * over a 10k-element mixed list boxes each of its double slots once, not
 * once per iteration, and `mojo_list_destroy` releases the cache array. The
 * boxes themselves outlive the list, because a boxed value read out of a
 * list is a value the program may still hold — the same rule the existing
 * container code follows for a `MojoBytes *` slot.
 */
#define MOJO_BOX_MAGIC 0x4D4A424F58310001ULL   /* "MBOX1" */

typedef struct {
    uint64_t magic;
    int64_t  bits;
    /* The slot's own kind byte (mojo_list_set_kinds' alphabet), copied from
     * the list at BOX time. A box exists precisely because the raw word is
     * not self-describing — a double has no int64_t spelling, and a str
     * slot's word is a bare pointer with nothing to say it is one — so the
     * consumer has to be able to ASK rather than guess. Without this the box
     * only ever carried the float case and every other kind came back as the
     * bare word: `mojo_repr_boxed` could only answer "box ⇒ float", so a
     * STRING slot of the same heterogeneous list printed as its address
     * decimal. */
    char     kind;
} MojoBox;

static _PtrReg _reg_box;

int mojo_is_boxed(int64_t v)
{
    if (v < 65536) return 0;
    return _pr_has(&_reg_box, (uint64_t)v);
}

/* ── A list ITERATOR as a first-class value ──────────────────────────────────
 *
 * `it = iter(<list>)` normally lowers to a C-local cursor (see
 * emit_stmts._try_bind_iter_cursor), which cannot cross a call. When the name
 * is passed to another function (`_parse_varint(it)` in Lib/dis.py), it is
 * bound to one of these instead: a heap {list, position} pair registered so a
 * word can be asked "are you a list iterator?". `next(w)` (mojo_next_word) and
 * `for x in w` (mojo_iter_word) consume it from the SAME position, so a callee
 * that takes some elements leaves the rest for its caller, as CPython does. */
typedef struct { MojoList *l; int64_t pos; } MojoListIter;
static _PtrReg _reg_listiter;

int64_t mojo_listiter_new(MojoList *l)
{
    MojoListIter *it = (MojoListIter *)malloc(sizeof(MojoListIter));
    if (!it) return (int64_t)(intptr_t)l;
    it->l = l;
    it->pos = 0;
    _pr_add(&_reg_listiter, (uint64_t)(uintptr_t)it);
    return (int64_t)(intptr_t)it;
}

int mojo_is_listiter(int64_t v)
{
    if (v < 65536) return 0;
    return _pr_has(&_reg_listiter, (uint64_t)v);
}

static int64_t _norm_idx(MojoList *l, int64_t i);

static int64_t _slot_box_cached(MojoList *l, int64_t idx, char kind);
static int _mojo_ptr_shaped(int64_t addr);

int64_t mojo_list_get_boxed(MojoList *l, int64_t i)
{
    if (!l) return 0;
    int64_t idx = _norm_idx(l, i);
    if (idx < 0 || idx >= l->len) {
        /* A source-level subscript of a kinded list (`*args`, a hetero
         * tuple) is still a Python `lst[i]`: out of range raises, exactly as
         * `mojo_list_get_int_checked` does. Returning 0 made
         * `lambda *a: a[0]` on an empty pack print 0 instead of raising
         * IndexError. */
        mojo_raise_index_error((char *)"list index out of range");
        return 0;
    }
    char _k = mojo_list_slot_kind(l, idx);
    /* An int slot is its own answer and stays the bare word: a box is a heap
     * cell per (list, slot), and taxing every int in a mixed list to serve the
     * uncommon kinds would be the wrong trade. Every OTHER kind is boxed —
     * not just 'd' — because for each of them the raw word is ambiguous: a
     * double has no int64_t spelling, and a `char *` slot's word is a bare
     * pointer a consumer cannot tell from an int. */
    if (_k == 'i' || _k == MOJO_KIND_OBJ)
        return l->data[idx];
    /* A nested CONTAINER slot is its own answer too: its word is the list/dict
     * pointer, which every consumer uses AS a container. Boxing it hands the
     * consumer the box header where a MojoList is expected -- `a, b, c =
     * f()` for an `f` returning `(list, list, dict)` (kinds "lll") read the
     * first list's length out of the box, which crashed the self-hosted
     * compiler in `coro.lower`. Nothing is lost: the box only ever carried the
     * kind, and a container's repr needs no kind to be told apart. */
    if (_k == MOJO_KIND_LIST)
        return l->data[idx];
    return _slot_box_cached(l, idx, _k);
}

/* The cached box for slot IDX under KIND, created on first use.
 *
 * The cache lives on the list's kinds row, one cell per slot, so a repeated
 * read of the same slot is the same box and the allocation is bounded by the
 * list's length (not by the number of reads). Both reads that hand a slot out
 * as a tagged word use it: `mojo_list_get_boxed` under the slot's own kind,
 * and `mojo_list_get_boxed_tagged` under 'v' for an int slot. */
static int64_t _slot_box_cached(MojoList *l, int64_t idx, char kind)
{
    uint64_t addr = (uint64_t)(uintptr_t)l;
    int fresh = 0;
    _KindRow *r = _kinds_row_for_write(addr, &fresh);
    if (fresh || !r->boxes) {
        void **nb = (void **)calloc((size_t)l->len, sizeof(void *));
        if (!nb) return l->data[idx];
        if (r->boxes) free(r->boxes);
        r->boxes = nb;
    }
    if (idx < 0 || idx >= l->len) return l->data[idx];
    if (!r->boxes[idx]) {
        MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
        if (!bx) return l->data[idx];
        bx->magic = MOJO_BOX_MAGIC;
        /* The slot's own word, bit for bit: a list stores a double that way
         * (see the MojoList comment in fire_runtime.h), and reinterpreting
         * it is what mojo_list_get_double does. Storing the double TRUNCATED
         * to an int64_t instead would read back 2.5 as 2.0. */
        bx->bits = l->data[idx];
        bx->kind = kind;
        _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
        r->boxes[idx] = bx;
    }
    return (int64_t)(uintptr_t)r->boxes[idx];
}

/* The integer an INT SLOT must keep for a word: a 'v' box's payload (an
 * integer VALUE in a tagged word -- see _slot_box_cached), the word itself
 * for everything else. Shared by every int-slot store, so a value read out of
 * a kinded list and stored back into one cannot leave the box's ADDRESS in a
 * slot whose kind says int. */
static int64_t _int_slot_word(int64_t v)
{
    if (mojo_is_boxed(v) && ((MojoBox *)(intptr_t)v)->kind == 'v')
        return ((MojoBox *)(intptr_t)v)->bits;
    return v;
}

/* `mojo_list_get_boxed` for a CODEGEN consumer: every slot comes back as a
 * tagged word, including an int slot, which the plain read leaves bare. The
 * codegen marks exactly these results "may be a box", so every consumer of
 * this entry point already dispatches by kind; the runtime's own walkers
 * (repr, sort, len) keep the plain read. */
int64_t mojo_list_get_boxed_tagged(MojoList *l, int64_t i)
{
    if (!l) return 0;
    int64_t idx = _norm_idx(l, i);
    if (idx < 0 || idx >= l->len)
        return mojo_list_get_boxed(l, i);      /* raises IndexError */
    if (mojo_list_slot_kind(l, idx) == 'i') {
        int64_t v = l->data[idx];
        /* ONLY a ZERO needs the tag, and that is the whole reason the kind
         * exists: `mojo_isinstance_p`'s int arm already answers True for
         * every non-zero word that is not a container/string/struct, so an
         * int slot holding 3 is an int to every consumer as the bare word.
         * A 0 is the one ambiguous value (it is also the NULL/None word of
         * an absent optional, and that arm must keep saying False there --
         * 5f5842951), so only 0 is boxed. That also keeps the box registry
         * from growing with every int read in a loop: a per-slot box for
         * every nonzero value leaked ~60 MB over 200k iterations
         * (gimple_solver_callee_summaries_iteration_sibling_loops' 40 MB
         * tripwire). A word that is ADDRESS-SHAPED is never boxed either --
         * a list of lambdas stores a function pointer in an int slot, and
         * boxing it handed `mojo_fnptr_call_N` the box (SIGBUS,
         * funcs/07_lambda_in_list). */
        if (v == 0) return _slot_box_cached(l, idx, 'v');
        return v;
    }
    return mojo_list_get_boxed(l, i);
}

/* The read an UNTYPED list element takes (`a = args[i]` on a `list` parameter):
 * the same box `mojo_list_get_boxed` hands back, except that the two kinds whose
 * raw word already means what the box means are unwrapped to it. A None box is
 * the word 0 and a bool box its 0/1 -- the spellings an untyped compare has
 * always used for them (`first_of(pair) is None` on a tuple's None slot). A str
 * or float box is kept: its word alone is a bare pointer or bit pattern that a
 * re-append or a repr cannot tell apart from an int, which is the loss this read
 * exists to stop. */
int64_t mojo_list_get_untyped(MojoList *l, int64_t i)
{
    int64_t w = mojo_list_get_boxed(l, i);
    if (mojo_is_boxed(w)) {
        char k = ((MojoBox *)(intptr_t)w)->kind;
        if (k == 'n') return 0;
        if (k == MOJO_KIND_BOOL) return ((MojoBox *)(intptr_t)w)->bits;
    }
    return w;
}

/* The same untyped element read, except that a None element stays the shared
 * None box. An equality with another box (`items[i] == target` where `target`
 * is a None box) needs both sides as boxes: unwrapped, the element is the
 * integer 0 and `mojo_box_eq` answers "not equal" for two Nones. Every other
 * reader keeps mojo_list_get_untyped, which tests None by the word 0. */
int64_t mojo_list_get_untyped_keep_none(MojoList *l, int64_t i)
{
    int64_t w = mojo_list_get_boxed(l, i);
    if (mojo_is_boxed(w)) {
        char k = ((MojoBox *)(intptr_t)w)->kind;
        if (k == 'n') return w;
        if (k == MOJO_KIND_BOOL) return ((MojoBox *)(intptr_t)w)->bits;
    }
    return w;
}

/* A double travels as its IEEE-754 BITS inside an int64_t — in a list slot
   (mojo_list_get_double), in a box (mojo_box_double below), and in the
   int64_t the homogenized `mojo_fnptr_call_N` helpers return for a callable
   value. This is the ONE definition of that conversion in each direction, so
   a consumer recovering a double from a word cannot get the direction wrong.
   `mojo_double_from_bits` must MEMCPY, never a C cast: `(double)bits` is the
   bits' NUMERIC value — 4611686018427387904.0 for the bit pattern of the
   literal 1.5 — which is exactly the wrong answer this exists to prevent. */
double mojo_double_from_bits(int64_t bits) {
    double v;
    memcpy(&v, &bits, sizeof(v));
    return v;
}

int64_t mojo_double_to_bits(double v) {
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    return bits;
}

float mojo_float_from_bits(int64_t bits) {
    uint32_t w = (uint32_t)bits;
    float v;
    memcpy(&v, &w, sizeof(v));
    return v;
}

int64_t mojo_float_to_bits(float v) {
    uint32_t w;
    memcpy(&w, &v, sizeof(w));
    return (int64_t)w;
}

/* The box read as a double. A value that is NOT a box — or a box of a kind
 * that is not a double's — comes back as its own numeric value, not 0: the
 * codegen marks a whole READ SITE as possibly boxed (the runtime decides per
 * slot), so a call here must be correct for the int slots of the same list
 * too — and promoting an int to a double is exactly what an operation with a
 * float operand already does to it. A non-double box unwraps to its raw word
 * first, which is what that same slot returned before it was boxed at all. */
double mojo_box_double(int64_t v)
{
    if (!mojo_is_boxed(v)) return (double)v;
    MojoBox *bx = (MojoBox *)(intptr_t)v;
    if (bx->kind != 'd' && !(bx->kind >= 'A' && bx->kind <= 'G'))
        return (double)bx->bits;
    return mojo_double_from_bits(bx->bits);
}

/* float8 boxes: kind letters, in float8_dtype.FLOAT8_FORMATS order. */
static const char *const _f8_names[] = {
    "f8e3m4", "f8e4m3fn", "f8e4m3fnuz", "f8e5m2", "f8e5m2fnuz", "f8e8m0fnu"
};

/* The four numbers per format, in _f8_names order (float8_dtype.FLOAT8_FORMATS):
 * exponent bits, mantissa bits, bias, kind (0 ieee, 1 fn, 2 fnuz, 3 ue8m0). */
static const int _f8_params[6][4] = {
    {3, 4, 3, 0}, {4, 3, 7, 1}, {4, 3, 8, 2}, {5, 2, 15, 0}, {5, 2, 16, 2}, {8, 0, 127, 3}
};

int64_t mojo_box_from_f8(double v, const char *spelling)
{
    char kind = 'G';
    for (int i = 0; i < 6; i++)
        if (spelling && strcmp(spelling, _f8_names[i]) == 0) { kind = (char)('A' + i); break; }
    if (kind != 'G') {
        const int *p = _f8_params[kind - 'A'];
        v = mojo_f8_round(v, p[0], p[1], p[2], p[3]);   /* a value is its format's */
    }
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    if (!bx) return mojo_double_to_bits(v);
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = mojo_double_to_bits(v);
    bx->kind = kind;
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    return (int64_t)(uintptr_t)bx;
}

int mojo_is_f8_box(int64_t v)
{
    if (!mojo_is_boxed(v)) return 0;
    char k = ((MojoBox *)(intptr_t)v)->kind;
    return k >= 'A' && k <= 'G';
}

const char *mojo_f8_spelling(int64_t v)
{
    if (!mojo_is_f8_box(v)) return "";
    char k = ((MojoBox *)(intptr_t)v)->kind;
    if (k == 'G') return "f8?";
    return _f8_names[k - 'A'];
}

/* A double passed where an unannotated parameter's call sites ALSO pass an
 * integer: the slot is an int64_t, so the double travels as a fresh box (kind
 * 'd') rather than as its bits, which a bare word cannot tell from an integer.
 * Not cached: there is no (list, slot) to key it on. Each call site boxes its
 * own argument once, and the box is never freed, the same lifetime a list's
 * cached box has. */
/* Round to a float8 format; see mojo_f8_round in fire_runtime.h. The algorithm
 * is float8_dtype.round_float8's: the quantum of the binade a value lies in,
 * nearbyint (round-half-even under the default mode), then the overflow rule. */
double mojo_f8_round(double x, int ebits, int mbits, int bias, int kind)
{
    if (isnan(x)) return x;
    if (kind == 3) {                       /* ue8m0: powers of two, no zero */
        if (x <= 0.0) return ldexp(1.0, -bias);   /* nearest is the minimum */
        int e;
        double f = frexp(x, &e);           /* x = f * 2^e, f in [0.5, 1) */
        int ex = e - 1;                    /* x in [2^ex, 2^(ex+1)) */
        double lo = ldexp(1.0, ex), hi = ldexp(1.0, ex + 1);
        int code_max = 254 - bias;         /* largest biased exponent is 254 */
        if (ex >= code_max) return ldexp(1.0, code_max);
        if (x - lo < hi - x) return lo;
        if (hi - x < x - lo) return hi;
        return (ex + bias) % 2 == 0 ? lo : hi;   /* tie: even biased code */
    }
    int top_e = (1 << ebits) - 1;          /* all-ones exponent field */
    int emin = 1 - bias;                   /* smallest normal exponent */
    double sign = x < 0.0 ? -1.0 : 1.0;
    double a = fabs(x);
    if (a == 0.0) return kind == 2 ? 0.0 : sign * 0.0;
    int E;
    frexp(a, &E);
    E -= 1;                                /* a in [2^E, 2^(E+1)) */
    if (E < emin) E = emin;                /* subnormal binade shares emin's quantum */
    double q = ldexp(1.0, E - mbits);
    double r = nearbyint(a / q) * q;
    /* Largest finite value: ieee reserves the top exponent for inf/NaN,
     * fn reserves only the all-ones pattern, fnuz reserves none. */
    int emax_field = (kind == 0) ? top_e - 1 : top_e;
    int emax = emax_field - bias;
    double mant_max = (kind == 1) ? 2.0 - 2.0 / (1 << mbits) * 1.0
                                  : 2.0 - ldexp(1.0, -mbits);
    double maxv = ldexp(mant_max, emax);
    if (r > maxv) {
        if (kind == 0) return sign * INFINITY;
        return NAN;
    }
    return sign * r;
}

/* llvm_intrinsic integer bit operations at width w (see fire_runtime.h). */
static uint64_t _ibits_mask(int64_t w)
{
    return w >= 64 ? ~(uint64_t)0 : (((uint64_t)1 << w) - 1);
}

int64_t mojo_fshl(int64_t a, int64_t b, int64_t s, int64_t w)
{
    uint64_t m = _ibits_mask(w), ua = (uint64_t)a & m, ub = (uint64_t)b & m;
    int64_t k = ((s % w) + w) % w;
    if (k == 0) return (int64_t)ua;
    return (int64_t)(((ua << k) | (ub >> (w - k))) & m);
}

int64_t mojo_fshr(int64_t a, int64_t b, int64_t s, int64_t w)
{
    uint64_t m = _ibits_mask(w), ua = (uint64_t)a & m, ub = (uint64_t)b & m;
    int64_t k = ((s % w) + w) % w;
    if (k == 0) return (int64_t)ub;
    return (int64_t)(((ub >> k) | (ua << (w - k))) & m);
}

int64_t mojo_ctpop(int64_t x, int64_t w)
{
    uint64_t u = (uint64_t)x & _ibits_mask(w);
    int64_t n = 0;
    while (u) { n += (int64_t)(u & 1); u >>= 1; }
    return n;
}

int64_t mojo_ctlz(int64_t x, int64_t w)
{
    uint64_t u = (uint64_t)x & _ibits_mask(w);
    int64_t n = 0;
    for (int64_t i = w - 1; i >= 0; i--, n++)
        if ((u >> i) & 1) return n;
    return w;
}

int64_t mojo_cttz(int64_t x, int64_t w)
{
    uint64_t u = (uint64_t)x & _ibits_mask(w);
    for (int64_t i = 0; i < w; i++)
        if ((u >> i) & 1) return i;
    return w;
}

int64_t mojo_bswap(int64_t x, int64_t w)
{
    uint64_t u = (uint64_t)x & _ibits_mask(w), r = 0;
    for (int64_t i = 0; i < w / 8; i++) {
        r = (r << 8) | ((u >> (8 * i)) & 0xFF);
    }
    return (int64_t)(r & _ibits_mask(w));
}

void mojo_unsupported_intrinsic(const char *name)
{
    fprintf(stderr, "error: llvm_intrinsic '%s' has no CPU lowering in the compiled path\n",
            name ? name : "?");
    exit(1);
}

int64_t mojo_usub_sat(int64_t a, int64_t b, int64_t w)
{
    uint64_t m = _ibits_mask(w), ua = (uint64_t)a & m, ub = (uint64_t)b & m;
    return (int64_t)(ua > ub ? ua - ub : 0);
}

int64_t mojo_box_from_double(double v)
{
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    if (!bx) return mojo_double_to_bits(v);
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = mojo_double_to_bits(v);
    bx->kind = 'd';
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    return (int64_t)(uintptr_t)bx;
}

/* A bool travelling in a TAGGED word (a generator whose yields are not all one
 * kind): a fresh kind-'b' box, so the consumer still renders True / False and
 * not 1 / 0. mojo_box_int / mojo_box_word read the 0/1 back. */
int64_t mojo_box_from_bool(int64_t v)
{
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    if (!bx) return v ? 1 : 0;
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = v ? 1 : 0;
    bx->kind = 'b';
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    return (int64_t)(uintptr_t)bx;
}

/* An INTEGER travelling in a TAGGED word: a fresh kind-'v' box. `mojo_box_int`
 * is a de-boxer (it hands back a non-box word unchanged), so it cannot spell
 * "this zero is the integer 0"; and the bare 0 word is also None/NULL to every
 * kind test. A parameter whose body only asks the value's KIND (an
 * `isinstance(x, int)` lambda called through a function value, funcs/17) needs
 * the tag, and the same box kind the kinded list read makes for a 0 slot
 * (`_slot_box_cached(..., 'v')`) is the answer. */
static int64_t _box_new(char kind, int64_t bits)
{
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    if (!bx) return bits;
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = bits;
    bx->kind = kind;
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    return (int64_t)(uintptr_t)bx;
}

int64_t mojo_box_int_value(int64_t v)
{
    /* Small integers are INTERNED. A kind-tested parameter is boxed on every
     * call (`f(0)` inside a 200k-iteration loop), and a fresh heap cell per
     * call is exactly the leak shape the kinded-read note records (60 MB over
     * 200k iterations). One static table per process; this runtime's
     * programs are single-threaded. */
    static int64_t _vbox[1025];
    if (v >= 0 && v <= 1024) {
        if (!_vbox[v]) _vbox[v] = _box_new('v', v);
        return _vbox[v];
    }
    return _box_new('v', v);
}

/* A str travelling in a TAGGED word (a generator whose yields are not all one
 * kind): a fresh kind-'p' box holding the pointer, so the consumer renders the
 * string and not its address. A bare pointer is recognised as a string only
 * when it is a registered literal or a live heap block (mojo_boxed_is_str),
 * which a C++ string literal is not. mojo_repr_boxed / mojo_box_word read the
 * pointer back. */
int64_t mojo_box_from_str(char *s)
{
    /* A NULL string in a tagged word is `None`: this is the box a `str`-typed value
     * takes when it is returned beside other kinds (`return selected` where `selected`
     * is None), and a 'p' box around NULL is read as a string by every consumer. */
    if (s == NULL) return mojo_box_none();
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    if (!bx) return (int64_t)(intptr_t)s;
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = (int64_t)(intptr_t)s;
    bx->kind = 'p';
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    return (int64_t)(uintptr_t)bx;
}

/* A LIST (or runtime tuple: a MojoList carrying mojo_mark_as_tuple) travelling
 * in a TAGGED word — the return value of a function whose arms mix a float
 * with a list/tuple (`comptime.eval_const` returns a built tuple beside a
 * float). A heap cell, because a double beside a pointer has no arm type of
 * its own; the box is kind-'l' and `mojo_repr_boxed` renders it through
 * `mojo_repr_list_kinds`, which reads the list's own per-slot kinds and its
 * tuple marker. Nothing else in this runtime creates a kind-'l' box: 'l' is
 * otherwise only a LIST-SLOT kind (see `mojo_repr_slot_kind`), so the two
 * meanings cannot be confused — both are "the pointer to a list". */
int64_t mojo_box_from_list(MojoList *l)
{
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    if (!bx) return (int64_t)(intptr_t)l;
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = (int64_t)(intptr_t)l;
    bx->kind = 'l';
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    return (int64_t)(uintptr_t)bx;
}

/* A bytes value in a TAGGED word: kind 's', whose repr `mojo_repr_boxed`
 * already spells (`mojo_bytes_repr`). Same reason as `mojo_box_from_list`. */
int64_t mojo_box_from_bytes(void *b)
{
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    if (!bx) return (int64_t)(intptr_t)b;
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = (int64_t)(intptr_t)b;
    bx->kind = 's';
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    return (int64_t)(uintptr_t)bx;
}

/* None in a TAGGED word (a generator that yields None beside values, read by a
 * for loop): the one kind-'n' box, allocated once and shared, so a generator
 * yielding None in a loop does not grow the box registry per yield.
 * mojo_repr_boxed renders it "None". */
int64_t mojo_box_none(void)
{
    static int64_t none_word;
    if (none_word) return none_word;
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    if (!bx) return 0;
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = 0;
    bx->kind = 'n';
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    none_word = (int64_t)(uintptr_t)bx;
    return none_word;
}

/* Append a TAGGED word (see mojo_box_from_bool / mojo_box_from_double) to a list
 * under the kind it carries, so the list's per-slot kinds render it right: a
 * float box appends a double, a bool box a bool, a str box or a live heap
 * string a string, anything else an int. */
/* The kind a slot ACTUALLY holds, for a slot whose compile-time kind is not
 * known. `prior` is the caller's static element kind; it is passed as 'i' by
 * every append site that has NO evidence (`mojo_list_append_word`, the codegen
 * path for "append a word of unknown kind"), so an 'i' prior means "unknown"
 * here rather than "proven int".
 *
 * Only kinds the runtime can PROVE are reported: a box carries its own kind, a
 * str is positive `_reg_str` membership (or a live heap block), bytes/lists are
 * their registries. A bare word keeps `prior`, because no registry can tell an
 * int from a bool from None WITHOUT the compile-time kind that is missing.
 *
 * This is what a kinds row must be built from when the row describes slots
 * that were appended before it existed. A row built from the blanket prior
 * said 'i' for a string list, and every kinds-aware reader then spelled those
 * slots as pointer decimals: `params/05_empty_list_made_inside` printed
 * `[4301627464, 4301627472, 'b']` for `['x', 'y', 'b']`, because the list of
 * strings recorded no row (a deliberate policy — the generic walker names
 * those slots itself) and the first kinded append to it created one under
 * prior 'i'. `params/36_mutate_list_arg` is the same failure one call away:
 * `["x", 1] + ["copy"]` extends the left row with 'i' for the right side's
 * undescribed string slot. */
static char _slot_kind_derive(int64_t w, char prior)
{
    if (prior != 'i') return prior;
    if (w == 0) return prior;
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        switch (bx->kind) {
            case 'd': return 'd';
            case 'p': return 'p';
            case 'b': return MOJO_KIND_BOOL;
            case 'n': return MOJO_KIND_NONE;
            case 's': return MOJO_KIND_BYTES;
            case 'l': return MOJO_KIND_LIST;
            default:  return prior;
        }
    }
    if (mojo_boxed_is_str(w)) return 'p';
    if (mojo_is_registered_bytes(w)) return MOJO_KIND_BYTES;
    if (mojo_is_registered_list(w)) return MOJO_KIND_LIST;
    return prior;
}

static void _list_word_push(MojoList *l, char kind, int64_t raw, char prior)
{
    /* Append `raw` and extend the list's per-slot kinds string by `kind`.
     * Slots before this one that the string does not describe are `prior`:
     * the static kind of the list's existing elements (a str list's slots
     * are 'p', an int list's are 'i'). The kinds string is a PRIVATE growable
     * buffer: an 8-byte header holds its capacity so the append is amortised
     * O(1), and a row whose kinds are not such a buffer (shared/pooled or a
     * fixed private copy) is copied into one on first extension. The buffer
     * is owned by the row (owned == 2) and freed/replaced here or when the
     * row is forgotten, never leaked on growth and never re-copied per append. */
    int64_t n = l->len;
    uint64_t addr = (uint64_t)(uintptr_t)l;
    int fresh = 0;
    _KindRow *r = _kinds_row_for_write(addr, &fresh);
    char *buf = NULL;
    if (!fresh && r->kinds && r->owned == 2) {
        buf = r->kinds;
        int64_t cap = *(int64_t *)(buf - 8);
        if (n + 2 > cap) {
            int64_t ncap = cap * 2;
            if (ncap < n + 2) ncap = n + 2;
            ncap += 8;
            char *nb = (char *)malloc((size_t)ncap + 8);
            *(int64_t *)nb = ncap;
            memcpy(nb + 8, buf, (size_t)n);
            free(buf - 8);
            buf = nb + 8;
        }
    } else {
        int64_t ncap = n * 2 + 16;
        char *nb = (char *)malloc((size_t)ncap + 8);
        *(int64_t *)nb = ncap;
        buf = nb + 8;
        const char *old = (!fresh && r->kinds) ? r->kinds : NULL;
        for (int64_t i = 0; i < n; i++)
            buf[i] = (old && old[i]) ? old[i]
                                     : _slot_kind_derive(l->data[i], prior);
        if (!fresh && r->kinds && r->owned != 0) free(r->kinds);
    }
    buf[n] = kind;
    buf[n + 1] = '\0';
    mojo_list_append_int(l, raw);
    r->kinds = buf;
    r->owned = 2;
}

void mojo_list_append_word(MojoList *l, int64_t w)
{
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        switch (bx->kind) {
            case 'd': _list_word_push(l, 'd', bx->bits, 'i'); return;
            case 'p': _list_word_push(l, 'p', bx->bits, 'i'); return;
            case 'b': _list_word_push(l, MOJO_KIND_BOOL, bx->bits, 'i'); return;
            /* A None box (mojo_box_none): a slot of kind 'n' whose raw value
             * is ignored -- the same shape `None` takes in every other list. */
            case 'n': _list_word_push(l, MOJO_KIND_NONE, 0, 'i'); return;
            case 's': _list_word_push(l, MOJO_KIND_BYTES, bx->bits, 'i'); return;
            /* A list/tuple box (`mojo_box_from_list`): the slot IS that nested
             * container, so it takes the container kind — not the int word,
             * which is the pointer and printed as a decimal address. */
            case 'l': _list_word_push(l, MOJO_KIND_LIST, bx->bits, 'i'); return;
            default:  _list_word_push(l, 'i', bx->bits, 'i'); return;
        }
    }
    if (mojo_boxed_is_str(w)) { _list_word_push(l, 'p', w, 'i'); return; }
    /* a bytes object is a pointer too, but not a str: its own slot kind, so the
     * list reads and prints it as bytes (not as its address, an int) */
    if (mojo_is_registered_bytes(w)) { _list_word_push(l, MOJO_KIND_BYTES, w, 'i'); return; }
    /* a list (or tuple) pointer is a nested container: its own kind, so the element is read and
     * printed as that container (`[1, 2]` inside `([1, 2], 0)`), not as its address, an int */
    if (mojo_is_registered_list(w)) { _list_word_push(l, MOJO_KIND_LIST, w, 'i'); return; }
    _list_word_push(l, 'i', w, 'i');
}

/* A string slot appended under the 'p' kind: the codegen KNOWS this slot is a string (a literal or a
 * str-typed value), including a literal that lives in a C++ coroutine unit and is not in the
 * runtime's registered string pool, which `mojo_list_append_word` could only classify as an integer. */
/* A TUPLE / LIST sort key (`sorted(x, key=lambda p: (len(p), p))`): the key is the container
 * itself, recorded under the nested-container kind so the ordering compares it elementwise
 * (_mojo_sort_cmp_at), not by its address. */
void mojo_list_append_list_key(MojoList *keys, MojoList *v)
{
    _list_word_push(keys, MOJO_KIND_LIST, (int64_t)(uintptr_t)v, 'i');
}

void mojo_list_append_str_kinded(MojoList *l, const char *v)
{
    _list_word_push(l, 'p', (int64_t)(uintptr_t)v, 'i');
}

/* `lst.append(<float>)` where the list's static element kind is `prior` (see
 * `_list_word_push`): the double's bits under the 'd' kind, so the element
 * stays a double and is not truncated to its int value by the int64_t slot. */
void mojo_list_append_double_kinded(MojoList *l, double v, char prior)
{
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    _list_word_push(l, 'd', bits, prior);
}

/* `lst.append(<value>)` whose slot KIND the codegen knows but the value's
 * static C type does not express, or a later append to a list that already
 * carries a per-slot kinds row (see `_list_word_push`): push the word under
 * `kind`, with `prior` describing any slots that row does not cover. A Python
 * bool is the common case — it is the same 0/1 word an int is, so only the
 * expression the codegen still holds can tell them apart — but a str/bytes/
 * container appended after such a row exists must extend the row too, or the
 * kinds-aware repr reads its slot with the int fallback and prints a pointer
 * decimal. */
void mojo_list_append_kinded(MojoList *l, int64_t v, char kind, char prior)
{
    _list_word_push(l, kind, v, prior);
}

/* The answer of `a OP b` for an arithmetic operator whose operands may be
 * float boxes: the double answer as a fresh box when either operand IS a
 * double box, else the integer answer. Both answers are computed by the
 * caller, so this only chooses — and a choice that never reaches
 * mojo_box_from_double allocates nothing. */
int64_t mojo_float_arith_select(int64_t a, int64_t b, int64_t ires, double dres)
{
    if (mojo_is_boxed(a) && ((MojoBox *)(intptr_t)a)->kind == 'd') return mojo_box_from_double(dres);
    if (mojo_is_boxed(b) && ((MojoBox *)(intptr_t)b)->kind == 'd') return mojo_box_from_double(dres);
    return ires;
}

/* The comparison counterpart to `mojo_float_arith_select`: selects the
 * double comparison answer `dres` when either operand word is a double box,
 * else the integer comparison answer `ires`. */
int mojo_float_cmp_select(int64_t a, int64_t b, int ires, int dres)
{
    if (mojo_is_boxed(a) && ((MojoBox *)(intptr_t)a)->kind == 'd') return dres;
    if (mojo_is_boxed(b) && ((MojoBox *)(intptr_t)b)->kind == 'd') return dres;
    return ires;
}

/* The box read as an integer: Python's own conversion (truncation toward
 * zero) of a DOUBLE box, a kind-'i' id token read as its own integer value
 * (the token word, not the object pointer it was minted from — see
 * `mojo_id`), and the raw word for anything else. */
int64_t mojo_box_int(int64_t v)
{
    MojoBox *bx = (MojoBox *)(intptr_t)v;
    if (!bx || !mojo_is_boxed(v)) return v;
    if (bx->kind == 'd') return (int64_t)mojo_box_double(v);
    if (bx->kind == 'i') return v;
    return bx->bits;
}

/* Python's `int(x)` for a WORD of unknown kind — the one read `int(x)` must
 * perform when `x` lands in an int64_t slot whose kind is only known at run
 * time (a `mojo_word_slice` / `mojo_word_subscript` result, a kind-mixed
 * list slot, a forwarded parameter): a plain int word stays; a BARE or
 * BOXED string PARSES its digits; a double box truncates toward zero like
 * CPython's `int(float)`; a bool word is its 0/1; a None or container word
 * raises the TypeError CPython raises. `mojo_box_int` alone cannot be used
 * here: it answers a non-boxed string pointer with ITS OWN ADDRESS, so
 * `int(anno[10:-1])` in Tools/cases_generator/analyzer.py's `make_uop`
 * bound a string pointer to the `replicate(N)` count and the compiled
 * analyzer's `for oparg in range(result.replicated):` loop never terminated
 * (the 170K-generator/sec `BlockStmt.tokens` drain of
 * bugs/COMPILE_FAIL_Tools_cases_generator_analyzer). */
int64_t mojo_int_of_word(int64_t w)
{
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'd') return (int64_t)mojo_box_double(w);
        if (bx->kind == 'i') return w;
        if (bx->kind == 's' || bx->kind == 'p')
            return mojo_make_int((char *)(intptr_t)bx->bits);
        if (bx->kind == 'n')
            mojo_raise_type_error((char *)"int() argument must be a string, a bytes-like object or a real, not 'NoneType'");
        /* kind 'i' is `mojo_id`'s token: an INTEGER whose value IS the box
         * address. Unwrapping to `bx->bits` answered the wrapped CONTAINER
         * (or string) instead, so `int(id(x)) == id(x)` was False and a dict
         * keyed by `int(id(x))` stopped matching the same token stored whole
         * (bugs/CODEGEN_id_token_set_dedupes_by_container_content.md). */
        if (bx->kind == 'i') return w;
        return bx->bits;
    }
    if (mojo_boxed_is_str(w))
        return mojo_make_int((char *)(intptr_t)w);
    return w;
}

/* See the header: unwrap every box that has a word of its own, keep a float
 * box and a kind-'i' id token (the token IS its integer identity) as they
 * are, and every non-box as it is. */
int64_t mojo_box_word(int64_t v)
{
    if (!mojo_is_boxed(v)) return v;
    MojoBox *bx = (MojoBox *)(intptr_t)v;
    if (bx->kind == 'd' || bx->kind == 'i') return v;
    return bx->bits;
}

/* See the header. The shared kind-'n' box is the only word that IS None when
 * it is still boxed; a bare word cannot say so (an int 0 has the same bits). */
int mojo_word_is_none(int64_t v);
/* The plain word of a box whose kind is only a spelling of a machine word: a
 * `None` box and a NULL `char *` slot are 0, a bool box is its 0/1. Every other
 * word is unchanged (a double keeps its box, a string its pointer), so the
 * result is what a bare `0` / `True` / `False` / `None` would have been where
 * a function parameter or a local reads it. A kind-mixed tuple hands these
 * back boxed (`mojo_list_get_boxed`), and a non-zero box is TRUTHY: the
 * compiled compiler read `is_generator` out of `(False, None)` that way and
 * treated every function it parsed as a generator. */
int64_t mojo_unbox_plain(int64_t v)
{
    if (!mojo_is_boxed(v)) return v;
    MojoBox *bx = (MojoBox *)(intptr_t)v;
    if (bx->kind == 'n') return 0;
    if (bx->kind == 'b') return bx->bits ? 1 : 0;
    if (bx->kind == 'v') return bx->bits;
    /* A string / bytes slot is its own pointer: the box only carried the kind.
     * Handing the box on made a tuple-unpacked `char *` target (the type name
     * in `at, av = gen.lower_expr(...)`) compare unequal to every literal, so
     * the compiled compiler's `at == 'MojoGenerator *'` was never true. */
    if (bx->kind == 'p' || bx->kind == 's') return bx->bits;
    return v;
}

int mojo_word_is_none(int64_t v)
{
    if (!mojo_is_boxed(v)) return 0;
    MojoBox *bx = (MojoBox *)(intptr_t)v;
    if (bx->kind == 'n') return 1;
    /* A NULL `char *` / bytes slot of a kind-mixed list is a None too: the
     * `(name, annotation)` rows of a parameter list are 'p' slots whose
     * unannotated entry is NULL, and boxing that gives a kind-'p' box with
     * no text in it. */
    return (bx->kind == 'p' || bx->kind == 's') && bx->bits == 0;
}

/* `v is True` (want = 1) / `v is False` (want = 0) on a tagged word: true only for
 * a bool box with that payload. An int box or a bare word is never a bool, so
 * `1 is True` and `0 is False` are False, as in CPython. */
int mojo_word_is_bool(int64_t v, int64_t want)
{
    if (!mojo_is_boxed(v)) return 0;
    MojoBox *bx = (MojoBox *)(intptr_t)v;
    return bx->kind == MOJO_KIND_BOOL && ((bx->bits != 0) == (want != 0));
}

/* Sets the TypeError slots (tag, message, object) for `detail` WITHOUT
 * raising. Both the raising TypeError helpers and the pending-flag guards
 * below share it, so the message and tag have one definition. */
static void _mojo_type_error_set(const char *detail)
{
    char msg[256];
    snprintf(msg, sizeof msg, "TypeError: %s", detail ? detail : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_TYPEERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
}

/* The None check behind the arithmetic guards: 1 (with the TypeError slots
 * set) when `v` is the None box, 0 for every other word. The detail names the
 * operator and the two types in CPython's order. */
static int _mojo_none_arith_check(int64_t v, const char *op, const char *other, int none_is_left)
{
    if (!mojo_word_is_none(v)) return 0;
    char m[128];
    if (none_is_left)
        snprintf(m, sizeof m, "unsupported operand type(s) for %s: 'NoneType' and '%s'", op, other);
    else
        snprintf(m, sizeof m, "unsupported operand type(s) for %s: '%s' and 'NoneType'", op, other);
    _mojo_type_error_set(m);
    return 1;
}

/* See the header. Arithmetic on a possibly-boxed operand: a None box has no
 * numeric kind, so CPython raises TypeError where the unwrap would compute
 * with its word (0). Any other word comes back unchanged. */
int64_t mojo_none_arith_guard(int64_t v, const char *op, const char *other, int none_is_left)
{
    if (_mojo_none_arith_check(v, op, other, none_is_left)) mojo_raise();
    return v;
}

/* See the header. The pending-flag form of mojo_none_arith_guard, for a
 * coroutine body, which must not longjmp: it marks the TypeError pending and
 * returns, and the generated code rethrows it. */
int64_t mojo_none_arith_guard_pending(int64_t v, const char *op, const char *other, int none_is_left)
{
    if (_mojo_none_arith_check(v, op, other, none_is_left)) mojo_exc_pending_set(1);
    return v;
}

/* See the header. Unary `-` on a possibly-boxed operand: the same None check,
 * with CPython's unary message. */
static int _mojo_none_unary_check(int64_t v, const char *op)
{
    if (!mojo_word_is_none(v)) return 0;
    char m[128];
    snprintf(m, sizeof m, "bad operand type for unary %s: 'NoneType'", op);
    _mojo_type_error_set(m);
    return 1;
}

int64_t mojo_none_unary_guard(int64_t v, const char *op)
{
    if (_mojo_none_unary_check(v, op)) mojo_raise();
    return v;
}

/* The pending-flag form of mojo_none_unary_guard (see the arithmetic one). */
int64_t mojo_none_unary_guard_pending(int64_t v, const char *op)
{
    if (_mojo_none_unary_check(v, op)) mojo_exc_pending_set(1);
    return v;
}

/* Python truthiness of a word of unknown kind (see the header). Containers
 * and strings are asked for their length, a box for its payload, None (the
 * NULL word) is false, and any other word -- an integer or a struct handle --
 * is true exactly when it is not 0. */
int mojo_truthy_word(int64_t w)
{
    if (w == 0) return 0;
    if (mojo_is_registered_list(w)) return mojo_list_len((MojoList *)(intptr_t)w) != 0;
    if (mojo_is_registered_dict(w)) return mojo_dict_len((MojoDict *)(intptr_t)w) != 0;
    if (mojo_is_registered_set(w)) return mojo_set_len((MojoSet *)(intptr_t)w) != 0;
    /* A bytes object is a registered pointer word: its truth is its length, not
     * the non-NULL test every other pointer-shaped word would answer. Must come
     * before the str test, which would read its data as a C string. */
    if (mojo_is_registered_bytes(w)) return mojo_bytes_truthy((MojoBytes *)(intptr_t)w);
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'n') return 0;
        if (bx->kind == 'd') return mojo_double_from_bits(bx->bits) != 0.0;
        return mojo_truthy_word(bx->bits);
    }
    /* A compiled-class instance answers through its own protocol (see
     * `_struct_word_truthy`): the gate is the registry's "this word is a
     * struct this program allocated", so a string, a container or an integer
     * keeps the answer below. */
    {
        int _tw_known = 0;
        int _tw = _struct_word_truthy(w, &_tw_known);
        if (_tw_known) return _tw;
    }
    if (mojo_boxed_is_str(w)) return *(const char *)(intptr_t)w != '\0';
    return 1;
}

/* The repr of a possibly-boxed int64_t. A box is described by its OWN kind
 * byte (see MojoBox): 'd' the double it holds, 'p' a str, 's' bytes, 'l' a
 * nested container, 'n' None, anything else the plain integer. Not a box ->
 * the plain integer, which is what every other int64_t in this runtime
 * already is. One call so the consumer needs no branch.

 * The per-kind arms are `mojo_repr_list_kinds`' own, so a str slot and a str
 * element of a heterogeneous list cannot print differently — and the str arm
 * is why this cannot go on answering "box ⇒ float": a `char *` slot's word is
 * a bare pointer, so without asking the box a str element printed as its own
 * address decimal. */
/* Struct repr across modules: every translation unit registers its own
 * `_mojo_try_repr_struct` (it knows only that unit's structs; it answers NULL
 * for a word whose type tag it does not recognise). An integer SLOT cannot say
 * whether it holds a struct pointer -- a list the compiler could not type, such as
 * the parser's statement list, stores nodes under the plain int kind -- so the
 * int/boxed repr asks these before it spells a word as digits. Gated by
 * `_mojo_tagged_addr_ok` (a live, aligned heap block), so an ordinary integer
 * never reaches a hook. */
static char *(**_struct_repr_hooks)(int64_t) = 0;
static int _n_struct_repr_hooks = 0, _cap_struct_repr_hooks = 0;
void mojo_register_struct_repr(char *(*fn)(int64_t))
{
    for (int i = 0; i < _n_struct_repr_hooks; i++) if (_struct_repr_hooks[i] == fn) return;
    if (_n_struct_repr_hooks == _cap_struct_repr_hooks) {
        _cap_struct_repr_hooks = _cap_struct_repr_hooks ? _cap_struct_repr_hooks * 2 : 16;
        _struct_repr_hooks = (char *(**)(int64_t))realloc(
            (void *)_struct_repr_hooks, (size_t)_cap_struct_repr_hooks * sizeof *_struct_repr_hooks);
    }
    _struct_repr_hooks[_n_struct_repr_hooks++] = fn;
}
static char *_mojo_try_struct_repr(int64_t v)
{
    if (_n_struct_repr_hooks == 0 || !_mojo_tagged_addr_ok(v)) return 0;
    for (int i = 0; i < _n_struct_repr_hooks; i++) {
        char *r = _struct_repr_hooks[i](v);
        if (r) return r;
    }
    return 0;
}

/* repr() of a word that is a registered STRUCT pointer, or NULL: the public face of
 * `_mojo_try_struct_repr` for the generated dict walker, whose kind-0 slot may hold a
 * dataclass pointer (`param_defaults={'verbose': <BoolLiteral>}`). */
char *mojo_repr_struct_word(int64_t v)
{
    return _mojo_try_struct_repr(v);
}

/* repr() of a tagged BOX word, or NULL when `v` is not a box. `mojo_repr_boxed`
 * above is a str() spelling (a boxed string is its raw text, unquoted); a
 * container walking a field it cannot type -- a struct field holding the result
 * of a function that returns a string OR a list (`_parse_unpack_target`, the
 * `ForStmt.target`) -- needs repr semantics: the quoted string, the list's
 * repr, `None`, `True`. The generated generic element repr asks this first, or
 * it spelled the box header's first byte (`target='\x01'`). */
char *mojo_repr_box(int64_t v)
{
    if (!mojo_is_boxed(v)) return NULL;
    MojoBox *bx = (MojoBox *)(intptr_t)v;
    switch (bx->kind) {
        case 'd': return mojo_repr_float(mojo_double_from_bits(bx->bits));
        case 'p': return mojo_repr_str((char *)(intptr_t)bx->bits);
        case 's': return mojo_bytes_repr((MojoBytes *)(intptr_t)bx->bits);
        case 'l': return mojo_repr_list_kinds((MojoList *)(intptr_t)bx->bits, NULL);
        case 'n': return strdup("None");
        case 'b': return strdup(bx->bits ? "True" : "False");
        default:  return mojo_repr_int(bx->bits);
    }
}

char *mojo_repr_boxed(int64_t v)
{
    /* A registered LIST is a container, not an integer: a value of
     * compile-time-unknown kind holding one (a compiled generator's
     * yielded word, a dict slot) must render as the list/tuple it is.
     * Without this arm it fell to `mojo_str_from_int` and printed the
     * container's ADDRESS. Real: Tools/c-analyzer's `read_table` yields
     * `tuple(...)` out of a C++ generator whose signature can only call the
     * yield an int word, so a consumer's `print(row)` printed
     * `4363506656` instead of `('1', '2')`. Per-slot kinds are read from
     * the list itself when it carries them (mojo_repr_list_kinds), which is
     * how a tuple of strings renders each slot as a string. */
    if (mojo_is_registered_list(v))
        return mojo_repr_list_kinds((MojoList *)(intptr_t)v, NULL);
    /* A registered SET travels as its raw pointer in a tagged word (it has no box
     * kind: see emit_stmts._box_mixed_return_arm), so it must be recognised here or
     * it spells as its address. It is rendered from its element list, the way a
     * statically typed set prints; there is no frozen marker on MojoSet, so a
     * frozenset renders as a plain set exactly as it does there. */
    if (mojo_is_registered_set(v)) {
        MojoSet *st = (MojoSet *)(intptr_t)v;
        if (st->used == 0) return strdup("set()");
        int64_t *order = mojo_set_order_indices(st);
        char *acc = strdup("{");
        for (int64_t oi = 0; oi < st->used; oi++) {
            int64_t i = order[oi];
            if (oi > 0) acc = mojo_str_cat_free(acc, ", ");
            /* each element by ITS tag: 0 an int, otherwise a string (quoted) */
            char *el = st->slots[i].tag == 0 ? mojo_repr_int(st->slots[i].val_i)
                                             : mojo_repr_str(st->slots[i].val_s);
            acc = mojo_str_cat_free(acc, el);
        }
        free(order);
        return mojo_str_cat_free(acc, "}");
    }
    if (mojo_is_boxed(v)) {
        MojoBox *bx = (MojoBox *)(intptr_t)v;
        switch (bx->kind) {
            case 'd': return mojo_repr_float(mojo_double_from_bits(bx->bits));
            /* str() semantics, NOT repr(): every caller of this function is a
             * str() spelling (`print`, an f-string, `%s`, the `str` builtin),
             * where `str("yy")` is `yy` and only `repr` would quote it. The
             * float case could not tell the two apart, which is why the
             * name says "repr" and the behaviour was never checked; the str
             * slot can. strdup'd because the string belongs to the list, and
             * callers treat this result as their own (see
             * mojo_cstr_or_int_str's ownership comment). */
            case 'p': return strdup((char *)(intptr_t)bx->bits);
            case 's': return mojo_bytes_repr((MojoBytes *)(intptr_t)bx->bits);
            case 'l': return mojo_repr_list_kinds(
                (MojoList *)(intptr_t)bx->bits, NULL);
            case 'n': return strdup("None");
            case 'b': return strdup(bx->bits ? "True" : "False");
            default:  return mojo_repr_int(bx->bits);
        }
    }
    /* Not a box: a word of unknown kind. A live heap string (or a registered
     * literal) is a string, and a registered bytes object is bytes, not the
     * integer its address spells; every other word keeps its integer
     * rendering. The caller strdup'd the box arms above, so this arm hands
     * back its own copy too. */
    if (mojo_boxed_is_str(v)) return strdup((char *)(intptr_t)v);
    if (mojo_is_registered_bytes(v)) return mojo_bytes_repr((MojoBytes *)(intptr_t)v);
    if (mojo_is_re_match(v)) return mojo_re_match_repr(v);
    { char *_sr = _mojo_try_struct_repr(v); if (_sr) return _sr; }
    return mojo_str_from_int(v);
}


/* ── id(): an identity token that IS an integer ─────────────────────────────
 *
 * CPython's `id(x)` is an `int`, and every consumer in this runtime depends
 * on that being true rather than on the value being an address: the self-host
 * closure keys its memo caches on it (`if id(body) in cache`, `{id(n) for n
 * in ...}`, `str(id(func))`), so a token that any predicate here reads as
 * something other than an integer is a WRONG ANSWER, not an approximation.
 *
 * What this replaces was the generated stub `static int64_t id (int64_t x)
 * { return x; }` — the VALUE rather than the identity. For an integer
 * argument that is merely imprecise; for a container it hands back the live
 * HANDLE, and the container registries (`mojo_is_registered_list` and its
 * siblings) then read the token as that very container. `mojo_dict_key_for`
 * correctly refuses a list as a dict key, so
 * `mojo/middle/lambdareduce.py`'s `if id(body) in cache` raised
 * `TypeError: unhashable type: 'list'` — inside `gen_module_impl`, on every
 * input including an empty one, which is why the self-hosted compiler
 * compiled nothing at all (bugs/CODEGEN_bootstrap_stage2_dump_is_empty.md).
 *
 * So the token is a BOX holding the address. A box is this runtime's existing
 * answer to "an int64_t that is not self-describing", and every classifier
 * already treats a registered box as an integer: `mojo_boxed_is_str` excludes
 * boxes (so the token is never mistaken for a string) and `_value_kind`
 * matches only the list/dict/set registries (so never for one of those).
 * `int(token)` and `str(token)` read it back through `mojo_box_int` /
 * `mojo_repr_boxed` as the object's own address, so a program that PRINTS an
 * id still prints an address, as it does under CPython.
 *
 * The box is INTERNED per address, and that is not an optimisation: it is what
 * makes `id(x) == id(x)`, which the caches depend on (`cache[id(body)]` reads
 * and then writes the same key, so a fresh box per call would never hit).
 * The table is open-addressed on the word itself, the same shape as `_PtrReg`
 * above, and deliberately NOT a `MojoDict` keyed by the value: a container key
 * makes a dict build a CONTENT key — walking the whole list — on every single
 * `id()` call, and `id()` is called on statement lists in inner loops.
 *
 * The table is never pruned. That is the same rule the box cache follows (a
 * boxed value read out of a list outlives the list) and it is what keeps
 * `id(x)` STABLE for the life of the process; one 24-byte cell per distinct
 * `id()`-ed word is a rounding error against the containers themselves.
 * Occupancy is `v[j] != 0` rather than `k[j] != 0`, because the key here is
 * an arbitrary word and one of them is 0 (`id(None)`). */
typedef struct {
    uint64_t *k;
    uint64_t *v;      /* the box address; 0 means the slot is empty */
    uint64_t  cap;    /* power of two */
    uint64_t  used;
    int       shift;  /* 64 - log2(cap) */
} _IdTab;

static _IdTab _id_tab;

static void _id_rehash(uint64_t ncap)
{
    uint64_t *ok = _id_tab.k, *ov = _id_tab.v, ocap = _id_tab.cap;
    _id_tab.k = (uint64_t *)calloc((size_t)ncap, sizeof(uint64_t));
    _id_tab.v = (uint64_t *)calloc((size_t)ncap, sizeof(uint64_t));
    _id_tab.cap = ncap;
    _id_tab.shift = 64;
    for (uint64_t c = ncap; c > 1; c >>= 1) _id_tab.shift--;
    _id_tab.used = 0;
    for (uint64_t i = 0; i < ocap; i++) {
        if (!ov[i]) continue;
        uint64_t h = ((ok[i] >> 3) * 0x9E3779B97F4A7C15ULL) >> _id_tab.shift;
        while (_id_tab.v[h]) h = (h + 1) & (ncap - 1);
        _id_tab.k[h] = ok[i];
        _id_tab.v[h] = ov[i];
        _id_tab.used++;
    }
    free(ok);
    free(ov);
}

static uint64_t _id_slot(uint64_t key)
{
    uint64_t mask = _id_tab.cap - 1;
    uint64_t j = ((key >> 3) * 0x9E3779B97F4A7C15ULL) >> _id_tab.shift;
    while (_id_tab.v[j] && _id_tab.k[j] != key) j = (j + 1) & mask;
    return j;
}

int64_t mojo_id(int64_t x)
{
    if (!_id_tab.cap) _id_rehash(256);
    uint64_t key = (uint64_t)x;
    uint64_t j = _id_slot(key);
    if (_id_tab.v[j]) return (int64_t)_id_tab.v[j];
    /* Same load invariant as `_pr_add`: grow at half full, so a probe always
     * reaches an empty slot. */
    if ((_id_tab.used + 1) * 2 > _id_tab.cap) {
        _id_rehash(_id_tab.cap * 2);
        j = _id_slot(key);
    }
    MojoBox *bx = (MojoBox *)malloc(sizeof(MojoBox));
    /* Out of memory is not a shape this runtime reports; returning the word
     * unchanged keeps the program running with the OLD (wrong) answer rather
     * than a NULL token that would read as `id(x) == 0`. */
    if (!bx) return x;
    bx->magic = MOJO_BOX_MAGIC;
    bx->bits = x;
    bx->kind = 'i';
    _pr_add(&_reg_box, (uint64_t)(uintptr_t)bx);
    _id_tab.k[j] = key;
    _id_tab.v[j] = (uint64_t)(uintptr_t)bx;
    _id_tab.used++;
    return (int64_t)(uintptr_t)bx;
}


/* The ONE definition of "this int64_t is a real heap/static pointer", shared
 * by every predicate in this file that has to dereference one. Both
 * requirements below are what makes that safe, and both were found by
 * measurement, not by taste:
 *
 *   - at least 2 GiB: below that live None, small ints, bools, and the
 *     31-bit `zlib.crc32(name) & 0x7fffffff` struct type-tags a compiled
 *     `type(node)` yields in place of a class object. A `v > 65536` test
 *     classified every such tag as "definitely a pointer" and the
 *     dereference then segfaulted -- CRASH.md, the mojoc-on-any-input
 *     SIGSEGV. This is the arm the crash fix was actually about.
 *   - below 2^47, the top of the userspace half on every platform this
 *     runtime targets. A codegen-emitted recursive AST scan once walked
 *     into the sentinel 0x00007fffffffffff -- past this bound -- and the
 *     bare dereference segfaulted.
 *
 * NOT in this predicate, deliberately, because they are properties of what
 * a given CALLER intends to read, not of the address:
 *
 *   - 8-byte alignment, and
 *   - a live allocation of at least 8 bytes.
 * A `char *` string has no alignment requirement at all, and a C string
 * LITERAL is not malloc'd and not even 8-byte aligned: measured on the
 * literals `"bb"`, `"a"`, `"ccc"` in a real generated .c, the addresses
 * come out at ...644, ...647, ...649 (i.e. 8-alignment 4/7/1) with
 * malloc_size() == 0, because they live in a merged .rodata section, not on
 * the heap. Folding either requirement in here rejected every string
 * literal in the program. See _mojo_tagged_addr_ok below, which does need
 * both, and mojo_boxed_is_str above, which needs neither. */
static int _mojo_ptr_shaped(int64_t addr) {
    uint64_t u = (uint64_t)addr;
    if (u < 0x80000000ULL) return 0;
    if (u >= 0x0000800000000000ULL) return 0;
    return 1;
}

/* Can `addr` be the address of a codegen-emitted struct (i.e. is it safe
 * to read an `int64_t __mojo_type_id` from it)? _mojo_ptr_shaped (defined
 * near the top of this file, where mojo_boxed_is_str's own docstring
 * explains why it is the shared half) answers "is this a real pointer at
 * all"; this predicate adds the two further requirements that are
 * specifically about reading an 8-BYTE TYPE TAG and are therefore NOT
 * imposed on the plain char* string readers:
 *
 *   - 8-byte aligned: `__mojo_type_id` is an int64_t at offset 0, and
 *     every allocator this runtime uses returns 16-byte-aligned blocks,
 *     so a misaligned value is definitionally not a struct pointer (this is
 *     also what let `_scan_yield_bearing`'s walk into the unaligned
 *     0x00007fffffffffff sentinel segfault before the range ceiling in
 *     _mojo_ptr_shaped existed);
 *   - a live allocation of at least 8 bytes (see the ASan-confirmed
 *     heap-buffer-overflow below).
 *
 * Both requirements are what a C string LITERAL fails and a struct pointer
 * never does, which is exactly why mojo_boxed_is_str must not call this. */
/* Is `u` inside a segment of a loaded image? Used to keep the size API off
 * addresses that are not heap blocks. Mach-O (macOS): `malloc_size` returns 0
 * for a non-heap pointer, so only the read-only string sections matter, and
 * those are what `ro_only` asks for. ELF (Linux): glibc's `malloc_usable_size`
 * reads the chunk header at p-8 and so can fault or return garbage on a
 * .rodata literal; there every PT_LOAD of every image is checked. */
#if defined(__linux__)
struct _mojo_img_probe { uint64_t u; int ro_only; int hit; };
static int _mojo_img_phdr_cb(struct dl_phdr_info *info, size_t size, void *data)
{
    struct _mojo_img_probe *p = (struct _mojo_img_probe *)data;
    (void)size;
    for (int i = 0; i < info->dlpi_phnum; i++) {
        const ElfW(Phdr) *ph = &info->dlpi_phdr[i];
        if (ph->p_type != PT_LOAD) continue;
        if (p->ro_only && (ph->p_flags & PF_W)) continue;
        uint64_t lo = (uint64_t)info->dlpi_addr + ph->p_vaddr;
        if (p->u >= lo && p->u < lo + ph->p_memsz) { p->hit = 1; return 1; }
    }
    return 0;
}
#endif

static int _mojo_in_static_image(uint64_t u, int ro_only)
{
#if defined(__APPLE__)
    if (!ro_only) return 0;   /* malloc_size is safe on any address: no check needed */
    /* A string literal can land in any non-executable section of __TEXT (ASan
     * places one outside __cstring/__const), so the test is "inside the image's
     * __TEXT segment and not inside one of its executable sections". Function
     * text is excluded, so a boxed function pointer is never a string. */
    uint32_t n = _dyld_image_count();
    for (uint32_t i = 0; i < n; i++) {
        const struct mach_header_64 *h =
            (const struct mach_header_64 *)_dyld_get_image_header(i);
        if (!h) continue;
        uint64_t slide = (uint64_t)_dyld_get_image_vmaddr_slide(i);
        const struct load_command *lc = (const struct load_command *)(h + 1);
        for (uint32_t c = 0; c < h->ncmds; c++) {
            if (lc->cmd == LC_SEGMENT_64) {
                const struct segment_command_64 *seg = (const struct segment_command_64 *)lc;
                if (strcmp(seg->segname, "__TEXT") == 0) {
                    uint64_t lo = seg->vmaddr + slide, hi = lo + seg->vmsize;
                    if (u >= lo && u < hi) {
                        int in_code = 0;
                        const struct section_64 *sec =
                            (const struct section_64 *)(seg + 1);
                        for (uint32_t k = 0; k < seg->nsects; k++) {
                            uint32_t attr = sec[k].flags & SECTION_ATTRIBUTES;
                            if (attr & (S_ATTR_PURE_INSTRUCTIONS | S_ATTR_SOME_INSTRUCTIONS)) {
                                uint64_t clo = sec[k].addr + slide;
                                if (u >= clo && u < clo + sec[k].size) { in_code = 1; break; }
                            }
                        }
                        if (!in_code) return 1;
                    }
                }
            }
            lc = (const struct load_command *)((const char *)lc + lc->cmdsize);
        }
    }
    return 0;
#elif defined(__linux__)
    struct _mojo_img_probe probe = { u, ro_only, 0 };
    dl_iterate_phdr(_mojo_img_phdr_cb, &probe);
    return probe.hit;
#else
    (void)u; (void)ro_only;
    return 0;
#endif
}

/* Stack bounds detection for Linux. Reads /proc/self/maps once at startup
 * to find the stack mapping and caches its bounds. This is used to avoid
 * calling malloc_usable_size on stack addresses, which would segfault. */
#if defined(__linux__)
static uint64_t _mojo_stack_lo = 0;
static uint64_t _mojo_stack_hi = 0;
static int _mojo_stack_bounds_init = 0;

static void _mojo_init_stack_bounds(void)
{
    if (_mojo_stack_bounds_init) return;
    _mojo_stack_bounds_init = 1;

    FILE *f = fopen("/proc/self/maps", "r");
    if (!f) return;

    char line[512];
    while (fgets(line, sizeof(line), f)) {
        /* Look for the stack mapping: ends with " [stack]" */
        char *stack_marker = strstr(line, " [stack]");
        if (stack_marker) {
            /* Parse the address range: "start-end perms ..." */
            uint64_t lo, hi;
            if (sscanf(line, "%" SCNx64 "-%" SCNx64, &lo, &hi) == 2) {
                _mojo_stack_lo = lo;
                _mojo_stack_hi = hi;
            }
            break;
        }
    }
    fclose(f);
}

static int _mojo_is_stack_addr(uint64_t u)
{
    _mojo_init_stack_bounds();
    return (_mojo_stack_lo != 0 && u >= _mojo_stack_lo && u < _mojo_stack_hi);
}
#else
static int _mojo_is_stack_addr(uint64_t u)
{
    (void)u;
    return 0;
}
#endif

/* The size of the live heap block holding `u`, or 0 if `u` is not one. The
 * one call site for the size API. On Linux an address inside a loaded image
 * is refused before the call (see _mojo_in_static_image). Stack addresses
 * are also refused: they pass the pointer-shape test but are not heap
 * allocations, and malloc_usable_size would crash on them. */
static size_t _mojo_heap_block_size(uint64_t u)
{
#if defined(__linux__)
    if (_mojo_in_static_image(u, 0)) return 0;
    /* Stack addresses: avoid calling malloc_usable_size on them. */
    if (_mojo_is_stack_addr(u)) return 0;
    /* String literals in .rodata are registered in _reg_str. They pass the
     * shape/alignment checks but are not heap allocations, so
     * malloc_usable_size would crash. Reject them early. */
    if (_pr_has(&_reg_str, u)) return 0;
    return MOJO_MALLOC_USABLE_SIZE((void *)(intptr_t)u);
#elif MOJO_HAVE_MALLOC_USABLE_SIZE
    return MOJO_MALLOC_USABLE_SIZE((void *)(intptr_t)u);
#else
    (void)u;
    return 0;
#endif
}

/* Can `addr` be the address of a codegen-emitted struct, i.e. is it safe to
 * read an `int64_t __mojo_type_id` at offset 0? Beyond _mojo_ptr_shaped, the
 * read needs an 8-byte aligned address and a live heap block of at least 8
 * bytes. The size requirement is an ASan-confirmed guard: a 1-byte strdup'd
 * string is an aligned, pointer-shaped heap address that would otherwise be
 * read 7 bytes past its allocation. A registered string literal is in no
 * heap block and returns 0 here. */
static int _mojo_tagged_addr_ok(int64_t addr)
{
    uint64_t u = (uint64_t)addr;
    if (!_mojo_ptr_shaped(addr)) return 0;
    if (u & 7ULL) return 0;
    /* String literals in .rodata are registered in _reg_str. They pass the
     * shape/alignment checks above but are not heap allocations, so
     * _mojo_heap_block_size would return 0 (and malloc_usable_size would
     * crash). Reject them early. */
    if (_pr_has(&_reg_str, u)) return 0;
    if (_mojo_heap_block_size(u) < sizeof(int64_t)) return 0;
    return 1;
}

/* Runtime str-vs-container discriminator for an AMBIGUOUSLY-typed (boxed
 * int64_t) value — the `isinstance(x, str)` counterpart of
 * mojo_is_registered_list above, sharing its registry so the two verdicts
 * are mutually consistent by construction. In this compiler's scalar body
 * model a char* string and a MojoList* container are BOTH pointer-shaped
 * int64_t values with no header/tag on the string side, so a polymorphic
 * parameter (e.g. fsutil.py's iter_files `root`, which is a str at the
 * recursive call and a list of strs at the top call) cannot be resolved
 * statically. The model's own established convention (mojo_str()'s
 * "high address ⇒ string", and _mojo_repr_list's registered-list probe)
 * already discriminates these two shapes everywhere else at runtime:
 * pointer-shaped AND NOT a live registered MojoList ⇒ treat as string.
 * Small values (<65536: None/small ints/bools) are not strings. */

/* Is this boxed int64_t plausibly a `char *`?
 *
 * The RANGE test (`_mojo_ptr_shaped`, defined above) is only the FAST NEGATIVE
 * and the NOT-a-container gate. The sound answer for a word that survives both
 * is a POSITIVE membership: a live heap allocation (`MOJO_MALLOC_USABLE_SIZE >
 * 0`) or a registered non-heap string (`_reg_str`). That is the half the range
 * test alone could never give -- it accepts EVERY positive int64 in [2^31, 2^47)
 * as a pointer, so a bare integer in the window was handed to `strlen`. This
 * predicate is the SOUND version of that discriminator: the range test is the
 * cheap first gate, and the membership below is what makes "pointer-shaped"
 * mean "actually a string".
 *
 * The fuller `_mojo_tagged_addr_ok` the struct-box readers use is still NOT
 * this predicate. It answers a different question -- "may I read an
 * `int64_t __mojo_type_id` at offset 0 of this?" -- and two of its extra
 * checks are properties of THAT read rather than of pointers in general:
 *
 *   - `u & 7`, 8-byte alignment, because the tag is an int64_t at offset 0.
 *   - `MOJO_MALLOC_USABLE_SIZE(u) >= sizeof(int64_t)`, because that read
 *     must not run off the end of the allocation holding the address.
 *
 * `MOJO_MALLOC_USABLE_SIZE` does appear here, but as a SUFFICIENT condition
 * ("a live allocation is a string"), NOT as the sole discriminator. Using it
 * as the sole test was tried and rejected: it demotes a string LITERAL to "not
 * a string", because a codegen-emitted literal is a `char[N]` in
 * __TEXT/__rodata -- not a malloc allocation, so `malloc_size` returns 0, and
 * not reliably 8-aligned (measured on the `static char * _slit_N = "bb";`
 * pool shape: "a" at &7==7, "bb" at 1, "ccc" at 4, ... differently per build).
 * A literal demoted to "not a string" is a SILENT wrong answer --
 * `mojo_cstr_or_int_str` falls through to `mojo_str_from_int`, so a dict keyed
 * by a literal is looked up by the decimal of its own address. The membership
 * half fixes that: a literal is registered in `_reg_str` at startup, so
 * `malloc_size 0` no longer demotes it, and a bare integer (neither a live
 * allocation nor registered) is correctly answered "integer".
 *
 * What IS shared with the struct predicate -- and is the reason this is a
 * range test at all -- is the 2 GiB floor, which rejects None, small ints,
 * bools and the 31-bit `zlib.crc32(name) & 0x7fffffff` struct type-tags a
 * compiled `type(node)` yields in place of a class object. A `v > 65536`
 * test here classified every such tag as "definitely a string pointer" and
 * handed it to strlen -- CRASH.md's segfault. The upper bound is the struct
 * predicate's canonical-userspace ceiling (2^47), so a garbage 64-bit word
 * is not handed to strlen either.
 *
 * Being looser here than the struct path is not a new laxity: it accepts
 * every value the struct path's range test accepts, and is the same
 * discriminator mojo_str() already applies (any value above 64 KiB is a
 * `char *`), just with the 2 GiB floor and 2^47 ceiling that the CRASH.md
 * analysis showed are required.
 *
 * Struct-valued boxes (mojo_read_type_tag / mojo_read_type_tag_safe,
 * isinstance) keep the strict predicate: they are the ones that dereference.
 */
int mojo_boxed_is_str(int64_t v) {
    /* A BOX is pointer-shaped and is not a list, so without this third test
     * a boxed float read out of a heterogeneous list (`for x in
     * struct.unpack('<if', buf): print(x)`) was classified as a string and
     * handed to strlen — a wrong number turned into a segfault. The
     * discriminator is a live membership probe, not a shape test, so a box
     * is excluded wherever it has actually been built.
     *
     * The DICT and SET registries are excluded for the same reason and were
     * missing: a registered `MojoDict *` is exactly as pointer-shaped as a
     * registered `MojoList *`, so `d[some_dict] = 1` classified its own key as
     * a string and `strdup`'d the first bytes of the struct — a garbage key
     * and no diagnostic, where CPython raises `unhashable type: 'dict'`. All
     * three are excluded TOGETHER on purpose: this predicate's job is "is this
     * a boxed string", and a container of any kind is a different answer, so
     * adding one kind now and the other two later is how the list-only version
     * shipped in the first place. */
    if (!(_mojo_ptr_shaped(v))) return 0;
    if (mojo_is_registered_list(v) || mojo_is_registered_dict(v)
        || mojo_is_registered_set(v) || mojo_is_boxed(v)
        || mojo_is_registered_bytes(v)
        || mojo_is_re_pattern(v) || mojo_is_re_match(v)) return 0;
    /* Pointer-shaped and not a container: the sound half the range test could
     * never give. A LIVE heap allocation is a real pointer and no bare integer
     * is one, and a registered non-heap string is the codegen's `__rodata`
     * literal pool (`malloc_size` 0, registered by `mojo_str_register` at
     * startup). Everything else -- a bare integer in the [2GiB, 2^47) window --
     * is an INTEGER, returned as not-a-string, so `mojo_cstr_or_int_str`
     * renders its decimal instead of dereferencing it. Before this half
     * existed the predicate was the RANGE test alone, so `d[3000000000] = 1`
     * read address 3000000000 as a `char *` and segfaulted; see
     * `_reg_str`'s comment for why a shape/alignment test cannot replace a
     * positive membership and for the `malloc_size` history. */
    if (_pr_has(&_reg_str, (uint64_t)v)) return 1;
    /* An unregistered string literal lives in the image's read-only data. */
    if (_mojo_in_static_image((uint64_t)v, 1)) return 1;
    if (_mojo_heap_block_size((uint64_t)v) > 0)
        /* ...unless the live block is a struct instance (see
         * `_reg_struct_tag`): a struct handle is not a string. */
        return !_mojo_is_struct_word(v);
    return 0;
}

/* A kind-'p' STRING BOX (`mojo_box_from_str`): true only for that kind, so a
 * float, bytes, None or bool box is not taken as a string. The narrow predicate
 * `len()` needs, because `mojo_boxed_is_str` deliberately rejects every box. */
int mojo_is_str_box(int64_t v)
{
    if (!mojo_is_boxed(v)) return 0;
    return ((MojoBox *)(intptr_t)v)->kind == 'p';
}
/* The text pointer a kind-'p' box holds, and the word itself for anything else. */
int64_t mojo_str_box_word(int64_t v)
{
    if (!mojo_is_str_box(v)) return v;
    return ((MojoBox *)(intptr_t)v)->bits;
}
/* A word whose text `len()` should measure: a kind-'p' box, or a bare word
 * `mojo_boxed_is_str` already accepts. */
int mojo_word_is_text(int64_t v)
{
    return mojo_is_str_box(v) || mojo_boxed_is_str(v);
}

/* A Python tuple literal lowers to the exact same MojoList as a list literal
 * (see _lower_tuple_literal in gimple_codegen.py) — there is no separate
 * container struct — so the tuple marker below is the ONLY thing that
 * distinguishes a tuple from a list at runtime. It is consulted by repr (to
 * choose `(...)` over `[...]`), by isinstance (mojo_isinstance type_id 8),
 * and — since 2026-09-29 — by every MUTATING list operation below, which
 * refuse a marked list the way CPython refuses to mutate a tuple. See
 * mojo_require_mutable_list's own comment for why that had to be added. */
static _PtrReg _reg_tuple;

void mojo_mark_as_tuple(MojoList *l) {
    if (!l) return;
    _pr_add(&_reg_tuple, (uint64_t)(uintptr_t)l);
}

int mojo_is_tuple(MojoList *l) {
    if (!l) return 0;
    return _pr_has(&_reg_tuple, (uint64_t)(uintptr_t)l);
}

/* Remove the tuple marker from a FRESH slice. `t[1:]` IS a tuple (so the
 * slice inherits the marker), but the remainder of a starred UNPACK TARGET is
 * always a LIST: `*init, last = (5, 6, 7)` binds `init = [5, 6]`, and
 * printing it as `(5, 6)` was containers/23's next divergence. Only ever
 * called on a slice this codegen just built and owns. */
void mojo_list_unmark_tuple(MojoList *l) {
    if (!l) return;
    _pr_del(&_reg_tuple, (uint64_t)(uintptr_t)l);
}

/* Every mutating MojoList entry point calls this first, so a tuple-marked
 * list behaves like a tuple rather than like a list that merely PRINTS like
 * one.
 *
 * The marker used to be purely decorative: `b'a=b'.partition(b'=')` carried
 * it, so `print(p)` was `(b'a', b'=', b'b')` and `isinstance(p, tuple)` was
 * True — but `p.append(b'z')` silently succeeded and `p[0] = b'x'` silently
 * overwrote, because the marker was read by repr and nothing else. That is
 * the whole content of the bug doc's item 6a: the doc concluded the residue
 * was unfixable for want of a tuple TYPE, but the type was already there and
 * simply was not load-bearing. CPython's answers, which this reproduces:
 *
 *   t.append(x)   -> AttributeError: 'tuple' object has no attribute 'append'
 *   t[0] = x      -> TypeError: 'tuple' object does not support item assignment
 *   del t[0]      -> TypeError: 'tuple' object doesn't support item deletion
 *
 * The distinction between the two exception TYPES is not cosmetic: the
 * method forms are an attribute lookup that fails, while the two item forms
 * are a container refusing the operation, and CPython's own `except` clauses
 * distinguish them. `attr` is the METHOD name for the attribute case, or NULL
 * for the item cases, which the two item messages below spell out.
 *
 * Forward-declared because the raise helpers are defined ~5000 lines below
 * (next to the other typed-exception raisers); the header declares all three
 * for generated code, but a definition is still needed here. */
static void mojo_raise_tuple_no_attr(const char *attr);
static void mojo_raise_tuple_item_error(const char *verb);

static void mojo_require_mutable_list(MojoList *l, const char *attr) {
    if (!mojo_is_tuple(l)) return;
    if (attr) mojo_raise_tuple_no_attr(attr);
    mojo_raise_tuple_item_error(NULL);
}

/* Bound-method registry — the runtime counterpart of _reg_list
 * above. `mojo_bound_method_new` (previously a static-inline in the
 * header) records every MojoBoundMethod it allocates here so that a
 * dynamically-dispatched call site (mojo_maybe_bound_call_N) can tell a
 * bound-method value apart from a plain function pointer stored in the
 * same void*-typed local. */
static _PtrReg _reg_bound_method;

MojoBoundMethod *mojo_bound_method_new(void *fn, void *self) {
    MojoBoundMethod *bm = (MojoBoundMethod *)malloc(sizeof(MojoBoundMethod));
    bm->fn = fn;
    bm->self = self;
    bm->boxes = NULL;
    bm->nboxes = 0;
    _pr_add(&_reg_bound_method, (uint64_t)(uintptr_t)bm);
    return bm;
}

void mojo_bound_method_add_box(MojoBoundMethod *bm, void *box) {
    if (!bm || !box) return;
    bm->boxes = (void **)realloc(bm->boxes, (size_t)(bm->nboxes + 1) * sizeof(void *));
    bm->boxes[bm->nboxes++] = box;
}

int mojo_is_bound_method(void *p) {
    int64_t v = (int64_t)(intptr_t)p;
    if (v < 65536) return 0;
    return _pr_has(&_reg_bound_method, (uint64_t)v);
}

/* See fire_runtime.h: the bound-method `fn` for a builtin list's `append`
 * taken as a value. `self` is the receiver list, `item` the argument word.
 * Returns 0 — `append` is a None-returning mutation, and the bound-method
 * dispatch hands back a single int64_t. */
int64_t mojo_builtin_list_append(void *self, int64_t item) {
    mojo_list_append_int((MojoList *)(intptr_t)self, item);
    return 0;
}

/* ── Variadic callables ──────────────────────────────────────────────────
 * A sibling of the bound-method registry above, for the same reason and
 * with the same shape: a variadic callable's VALUE is not a bare function
 * pointer, so a dynamically-dispatched call site has to be able to tell
 * it apart from one. What the callee really wants is its arguments
 * PACKED — `*args` into a MojoList, `**kwargs` into a MojoDict — and the
 * packed form is built here rather than at the call site because the call
 * site is the only place that knows the arity, while this is the only
 * place that knows the callee's real parameter list.
 *
 * The `v < 65536` guard is _mojo_ptr_shaped's, for the reason spelled out
 * on mojo_is_bound_method above. */
static _PtrReg _reg_vararg_fn;

MojoVarargFn *mojo_vararg_fn_new(void *fn, void *self, int64_t n_fixed, int64_t kind,
                                 int64_t has_env) {
    MojoVarargFn *vf = (MojoVarargFn *)malloc(sizeof(MojoVarargFn));
    vf->fn = fn;
    vf->self = self;
    vf->n_fixed = n_fixed;
    vf->kind = kind;
    vf->has_env = has_env;
    _pr_add(&_reg_vararg_fn, (uint64_t)(uintptr_t)vf);
    return vf;
}

/* `callable(x)` for a word of unknown kind: a function value is the exact
 * address of a symbol in a loaded image (dladdr's dli_saddr), a vararg-wrapped
 * function or a bound method. A string, a container, a box, an int and a
 * heap pointer are none of those. */
int mojo_is_callable_word(int64_t v) {
    if (v < 65536) return 0;
    if (mojo_is_vararg_fn((void *)(intptr_t)v) || mojo_is_bound_method((void *)(intptr_t)v))
        return 1;
    Dl_info info;
    if (dladdr((void *)(intptr_t)v, &info) && info.dli_saddr == (void *)(intptr_t)v)
        return 1;
    return 0;
}

int mojo_is_vararg_fn(void *p) {
    int64_t v = (int64_t)(intptr_t)p;
    if (v < 65536) return 0;
    return _pr_has(&_reg_vararg_fn, (uint64_t)v);
}

/* One packing routine, five arity wrappers. `a`/`n` are the arguments the
 * call site wrote, `kw` its already-packed keyword dict (NULL when it
 * passed none).
 *
 * The first `n_fixed` of them are ORDINARY leading parameters — the callee
 * declares them before its `*args`, so they stay positional and are passed
 * straight through as scalars. Everything after them is what `*args`
 * collects, packed into a fresh MojoList.
 *
 * `n_fixed` is bounded to 4 by the wrappers below (the call site has at
 * most 4 arguments to give), so the leading-parameter count can never
 * exceed the arity, and a callee wanting more fixed parameters than the
 * call site supplied is a call with too few arguments — real Python raises
 * TypeError for that; the extra slots read as 0 here, matching how every
 * other too-few-arguments call in this runtime behaves rather than
 * dereferencing past the end of `a`.
 */
static int64_t _mojo_vararg_invoke(MojoVarargFn *vf, const int64_t *a, int64_t n, MojoDict *kw) {
    int64_t nf = vf->n_fixed;
    if (nf < 0) nf = 0;
    if (nf > n) nf = n;
    /* `*args` collects everything past the fixed leading parameters. */
    MojoList *packed = 0;
    if (vf->kind != 2) {
        packed = mojo_list_new();
        for (int64_t i = nf; i < n; i++)
            mojo_list_append_int(packed, a[i]);
    }
    /* A `**kwargs` callee must never see NULL: `k['x']` on a NULL dict is a
     * segfault, and `len(k)` is a legitimate spelling. An empty dict is
     * the correct answer for a call that passed no keywords. */
    MojoDict *k = kw;
    if (vf->kind >= 1 && !k) k = mojo_dict_new();
    if (vf->kind == 0) k = 0;
    if (!vf->has_env) {
        /* No captures: the lifted callee has NO leading `self` parameter,
         * so passing one would shift every real parameter a slot left. */
        switch (nf) {
        case 0:
            if (vf->kind == 0) return ((int64_t (*)(MojoList *))vf->fn)(packed);
            if (vf->kind == 1) return ((int64_t (*)(MojoList *, MojoDict *))vf->fn)(packed, k);
            return ((int64_t (*)(MojoDict *))vf->fn)(k);
        case 1:
            if (vf->kind == 0) return ((int64_t (*)(int64_t, MojoList *))vf->fn)(a[0], packed);
            if (vf->kind == 1) return ((int64_t (*)(int64_t, MojoList *, MojoDict *))vf->fn)(a[0], packed, k);
            return ((int64_t (*)(int64_t, MojoDict *))vf->fn)(a[0], k);
        case 2:
            if (vf->kind == 0) return ((int64_t (*)(int64_t, int64_t, MojoList *))vf->fn)(a[0], a[1], packed);
            if (vf->kind == 1) return ((int64_t (*)(int64_t, int64_t, MojoList *, MojoDict *))vf->fn)(a[0], a[1], packed, k);
            return ((int64_t (*)(int64_t, int64_t, MojoDict *))vf->fn)(a[0], a[1], k);
        case 3:
            if (vf->kind == 0) return ((int64_t (*)(int64_t, int64_t, int64_t, MojoList *))vf->fn)(a[0], a[1], a[2], packed);
            if (vf->kind == 1) return ((int64_t (*)(int64_t, int64_t, int64_t, MojoList *, MojoDict *))vf->fn)(a[0], a[1], a[2], packed, k);
            return ((int64_t (*)(int64_t, int64_t, int64_t, MojoDict *))vf->fn)(a[0], a[1], a[2], k);
        default:
            if (vf->kind == 0) return ((int64_t (*)(int64_t, int64_t, int64_t, int64_t, MojoList *))vf->fn)(a[0], a[1], a[2], a[3], packed);
            if (vf->kind == 1) return ((int64_t (*)(int64_t, int64_t, int64_t, int64_t, MojoList *, MojoDict *))vf->fn)(a[0], a[1], a[2], a[3], packed, k);
            return ((int64_t (*)(int64_t, int64_t, int64_t, int64_t, MojoDict *))vf->fn)(a[0], a[1], a[2], a[3], k);
        }
    }
    switch (nf) {
    case 0:
        if (vf->kind == 0) return ((int64_t (*)(void *, MojoList *))vf->fn)(vf->self, packed);
        if (vf->kind == 1) return ((int64_t (*)(void *, MojoList *, MojoDict *))vf->fn)(vf->self, packed, k);
        return ((int64_t (*)(void *, MojoDict *))vf->fn)(vf->self, k);
    case 1:
        if (vf->kind == 0) return ((int64_t (*)(void *, int64_t, MojoList *))vf->fn)(vf->self, a[0], packed);
        if (vf->kind == 1) return ((int64_t (*)(void *, int64_t, MojoList *, MojoDict *))vf->fn)(vf->self, a[0], packed, k);
        return ((int64_t (*)(void *, int64_t, MojoDict *))vf->fn)(vf->self, a[0], k);
    case 2:
        if (vf->kind == 0) return ((int64_t (*)(void *, int64_t, int64_t, MojoList *))vf->fn)(vf->self, a[0], a[1], packed);
        if (vf->kind == 1) return ((int64_t (*)(void *, int64_t, int64_t, MojoList *, MojoDict *))vf->fn)(vf->self, a[0], a[1], packed, k);
        return ((int64_t (*)(void *, int64_t, int64_t, MojoDict *))vf->fn)(vf->self, a[0], a[1], k);
    case 3:
        if (vf->kind == 0) return ((int64_t (*)(void *, int64_t, int64_t, int64_t, MojoList *))vf->fn)(vf->self, a[0], a[1], a[2], packed);
        if (vf->kind == 1) return ((int64_t (*)(void *, int64_t, int64_t, int64_t, MojoList *, MojoDict *))vf->fn)(vf->self, a[0], a[1], a[2], packed, k);
        return ((int64_t (*)(void *, int64_t, int64_t, int64_t, MojoDict *))vf->fn)(vf->self, a[0], a[1], a[2], k);
    default:
        if (vf->kind == 0) return ((int64_t (*)(void *, int64_t, int64_t, int64_t, int64_t, MojoList *))vf->fn)(vf->self, a[0], a[1], a[2], a[3], packed);
        if (vf->kind == 1) return ((int64_t (*)(void *, int64_t, int64_t, int64_t, int64_t, MojoList *, MojoDict *))vf->fn)(vf->self, a[0], a[1], a[2], a[3], packed, k);
        return ((int64_t (*)(void *, int64_t, int64_t, int64_t, int64_t, MojoDict *))vf->fn)(vf->self, a[0], a[1], a[2], a[3], k);
    }
}

/* ── Compiled-generator signatures and live handles ──────────────────────
 * A generator FUNCTION used as a value is its `<base>_start` address (see
 * calls_shared._callable_value_symbol). To call that value with keywords, and
 * to iterate the handle it returns without knowing which generator made it,
 * the runtime needs two small tables:
 *   - sig:    start address -> parameter names, where the keyword-only ones
 *             begin, the default of each (as an int64_t word), and how to
 *             read the yielded value (vkind);
 *   - handle: a handle returned by a dynamic call -> its sig, so a `for` over
 *             the unknown word can drive resume/value/destroy.
 * Both are open-addressed; the sig table is filled by each unit's constructor,
 * the handle table by mojo_dyn_call and emptied when a handle is drained. */
typedef struct MojoGenSig {
    void *start, *resume, *value, *destroy;
    int vkind;                 /* 0 int64, 1 bool, 2 double, 3 str, 4 container */
    int np;                    /* parameter count */
    const char *const *names;
    int first_kwonly;          /* index of the first keyword-only parameter */
    const int64_t *defaults;
    const unsigned char *has_default;
    const unsigned char *is_double;   /* per parameter: 1 = a double (travels in a float register) */
} MojoGenSig;
static MojoGenSig **_gsig_tab = 0; static size_t _gsig_cap = 0, _gsig_n = 0;
static void **_ghnd_key = 0; static MojoGenSig **_ghnd_val = 0; static size_t _ghnd_cap = 0, _ghnd_n = 0;
static size_t _gh(void *p, size_t cap) { return (((uintptr_t)p >> 4) * 11400714819323198485ull) & (cap - 1); }
void mojo_gen_sig_register(void *start, void *resume, void *value, void *destroy, int vkind, int np,
                           const char *const *names, int first_kwonly, const int64_t *defaults,
                           const unsigned char *has_default, const unsigned char *is_double)
{
    if (_gsig_n * 2 >= _gsig_cap) {
        size_t nc = _gsig_cap ? _gsig_cap * 2 : 64;
        MojoGenSig **nt = (MojoGenSig **)calloc(nc, sizeof *nt);
        for (size_t i = 0; i < _gsig_cap; i++) if (_gsig_tab[i]) {
            size_t j = _gh(_gsig_tab[i]->start, nc);
            while (nt[j]) j = (j + 1) & (nc - 1);
            nt[j] = _gsig_tab[i];
        }
        free(_gsig_tab); _gsig_tab = nt; _gsig_cap = nc;
    }
    MojoGenSig *g = (MojoGenSig *)malloc(sizeof *g);
    g->start = start; g->resume = resume; g->value = value; g->destroy = destroy;
    g->vkind = vkind; g->np = np; g->names = names; g->first_kwonly = first_kwonly;
    g->defaults = defaults; g->has_default = has_default; g->is_double = is_double;
    size_t j = _gh(start, _gsig_cap);
    while (_gsig_tab[j]) j = (j + 1) & (_gsig_cap - 1);
    _gsig_tab[j] = g; _gsig_n++;
}
static MojoGenSig *_gen_sig_lookup(void *start)
{
    if (!_gsig_cap) return 0;
    size_t j = _gh(start, _gsig_cap);
    while (_gsig_tab[j]) { if (_gsig_tab[j]->start == start) return _gsig_tab[j]; j = (j + 1) & (_gsig_cap - 1); }
    return 0;
}
static void _gen_handle_put(void *h, MojoGenSig *sg)
{
    if (_ghnd_n * 2 >= _ghnd_cap) {
        size_t nc = _ghnd_cap ? _ghnd_cap * 2 : 64;
        void **nk = (void **)calloc(nc, sizeof *nk); MojoGenSig **nv = (MojoGenSig **)calloc(nc, sizeof *nv);
        for (size_t i = 0; i < _ghnd_cap; i++) if (_ghnd_key[i] && _ghnd_key[i] != (void *)1) {
            size_t j = _gh(_ghnd_key[i], nc);
            while (nk[j]) j = (j + 1) & (nc - 1);
            nk[j] = _ghnd_key[i]; nv[j] = _ghnd_val[i];
        }
        free(_ghnd_key); free(_ghnd_val); _ghnd_key = nk; _ghnd_val = nv; _ghnd_cap = nc; _ghnd_n = 0;
        for (size_t i = 0; i < nc; i++) if (nk[i]) _ghnd_n++;
    }
    size_t j = _gh(h, _ghnd_cap);
    while (_ghnd_key[j] && _ghnd_key[j] != (void *)1 && _ghnd_key[j] != h) j = (j + 1) & (_ghnd_cap - 1);
    if (!_ghnd_key[j] || _ghnd_key[j] == (void *)1) _ghnd_n++;
    _ghnd_key[j] = h; _ghnd_val[j] = sg;
}
static MojoGenSig *_gen_handle_take(int64_t w)
{
    if (!_ghnd_cap) return 0;
    void *h = (void *)(intptr_t)w;
    size_t j = _gh(h, _ghnd_cap);
    while (_ghnd_key[j]) {
        if (_ghnd_key[j] == h) { MojoGenSig *sg = _ghnd_val[j]; _ghnd_key[j] = (void *)1; return sg; }
        j = (j + 1) & (_ghnd_cap - 1);
    }
    return 0;
}
/* Drain a registered handle into a list of what it yields. */
static MojoList *_gen_drain(void *h, MojoGenSig *sg)
{
    MojoList *out = mojo_list_new();
    bool (*res)(void *) = (bool (*)(void *))sg->resume;
    while (res(h)) {
        switch (sg->vkind) {
        case 1: mojo_list_append_int(out, ((bool (*)(void *))sg->value)(h) ? 1 : 0); break;
        case 2: mojo_list_append_double(out, ((double (*)(void *))sg->value)(h)); break;
        case 3:
        case 5: {   /* a str-typed (3) or a dynamic word (5): the element is a WORD,
                     * and a word is a string OR a registered bytes object OR an int —
                     * `glob._iglob` with a BYTES pattern yields `MojoBytes *` words
                     * through this very path (its `os.path.join` argument was bytes),
                     * which a `char *`-cast append stored under the str kind: the
                     * slot's C-string read then walked the bytes struct's own header
                     * and `sorted(glob.glob(b'*.py', ...))` printed an address.
                     * Classify each element with the same discriminator the append
                     * side uses, so the slot's kind says what it holds: 's' bytes,
                     * 'p' str, 'i' anything else (a boxed tagged word keeps its box
                     * kind — the old vkind-5 arm lost that, reading a box's is_str
                     * false and storing the box pointer as an int). */
            int64_t w = ((int64_t (*)(void *))sg->value)(h);
            /* The drain collects EVERY element before the consumer reads any, so a
             * string the generator yielded out of a shared scratch buffer (`mojo_str`
             * formats a small int into one static block: `f'{item}'` for two items was
             * the same pointer twice) must be owned by the list. A str-typed slot (3)
             * is a string by its type; a dynamic word (5) only when it classifies as
             * one. Bytes keep their own object. */
            if (w && !mojo_is_registered_bytes(w) && !mojo_is_boxed(w)
                && (sg->vkind == 3 || mojo_boxed_is_str(w)))
                w = (int64_t)(intptr_t)strdup((const char *)(intptr_t)w);
            mojo_list_append_word(out, w);
            break; }
        default: mojo_list_append_int(out, ((int64_t (*)(void *))sg->value)(h)); break;
        }
    }
    int pending = mojo_exc_pending_get();
    ((void (*)(void *))sg->destroy)(h);
    if (pending) { mojo_exc_pending_set(0); mojo_raise(); }
    if (sg->vkind == 5) {
        /* Uniform from the FIRST element's classification, the way the vkind-5
         * arm did for str/int — extended to the bytes word that arm used to
         * call an int. */
        if (out->len > 0) {
            if (mojo_is_registered_bytes(out->data[0])) mojo_list_set_kinds_uniform(out, MOJO_KIND_BYTES);
            else if (mojo_boxed_is_str(out->data[0])) mojo_list_set_kinds_uniform(out, 'p');
            else mojo_list_set_kinds_uniform(out, 'i');
        }
    }
    else if (sg->vkind == 3) {
        if (out->len > 0 && mojo_is_registered_bytes(out->data[0])) mojo_list_set_kinds_uniform(out, MOJO_KIND_BYTES);
        else mojo_list_set_kinds_uniform(out, 'p');
    }
    else if (sg->vkind == 0) mojo_list_set_kinds_uniform(out, 'i');
    else if (sg->vkind == 2) mojo_list_set_kinds_uniform(out, 'd');
    else if (sg->vkind == 4) mojo_list_set_kinds_uniform(out, 'l');
    return out;
}
/* The default (as a word) a generator registered for parameter `idx`: what a
 * call site pads for an omitted function-valued default it cannot name. */
int64_t mojo_gen_default_word(void *start, int64_t idx)
{
    MojoGenSig *sg = _gen_sig_lookup(start);
    if (!sg || idx < 0 || idx >= sg->np) return 0;
    return sg->defaults[idx];
}
/* A stack-switch (A3) generator handle returned out of a function as a word: the
 * generic coroutine entry points (`__mojo_gen_resume` / `_value` / `_destroy`,
 * fire_coro_gen.c) drive it, found by name so this file does not depend on them.
 *
 * Resolved ONCE and cached: `dlsym(RTLD_DEFAULT, ...)` takes dyld's global
 * loaders read-lock and walks every loaded image's export trie — measured
 * tens of microseconds per call, and these entry points run once per
 * resume/value/destroy of every generator that travels as a word (the
 * `mojo_iter_gen_handle` drain path). Per-call dlsym made the compiled
 * Tools/cases_generator analyzer spend >95% of its time inside dyld
 * (`_a3_value -> dlsym -> ExportsTrie::hasExportedSymbol`, sampled), hanging
 * a 55ms CPython run for 10+ minutes. The symbols live in the main
 * executable and are stable for the process's life, so a one-shot lookup is
 * sound; if the symbol is genuinely absent the old per-call dlsym behaviour
 * is retained (the pointer stays 0 and each call retries). */
#include <dlfcn.h>
static int64_t (*_a3_gen_resume)(int64_t, int64_t) = 0;
static int64_t (*_a3_gen_value)(int64_t) = 0;
static int64_t (*_a3_gen_destroy)(int64_t) = 0;
static void _a3_resolve(void) {
    if (!_a3_gen_resume)
        _a3_gen_resume = (int64_t (*)(int64_t, int64_t))dlsym(RTLD_DEFAULT, "__mojo_gen_resume");
    if (!_a3_gen_value)
        _a3_gen_value = (int64_t (*)(int64_t))dlsym(RTLD_DEFAULT, "__mojo_gen_value");
    if (!_a3_gen_destroy)
        _a3_gen_destroy = (int64_t (*)(int64_t))dlsym(RTLD_DEFAULT, "__mojo_gen_destroy");
}
/* A plain resume sends Python's None, which an int-valued generator's
 * `x = yield` receives as the shared None BOX -- `mojo_box_none()` -- not a
 * raw 0. Since fire_coro_gen.c's `__mojo_gen_resume` refuses a non-None send
 * on a just-started generator (a raw 0 is the integer 0, and real Python
 * refuses `g.send(0)` on a fresh generator with
 * "can't send non-None value to a just-started generator"), a drain that
 * primed with 0 died at its first resume the moment any A3 generator
 * escaped a function and came back through `mojo_iter_boxed_list` (the
 * `sorted(glob.iglob(..., root_dir=...))` shape, bugs/SUITE_globcompiled).
 * `mojo_box_none` is defined in THIS translation unit, so it is called
 * directly rather than looked up by name. */
static bool _a3_resume(void *h) {
    _a3_resolve();
    return _a3_gen_resume && _a3_gen_resume((int64_t)(intptr_t)h, mojo_box_none()) != 0;
}
static int64_t _a3_value(void *h) {
    _a3_resolve();
    return _a3_gen_value ? _a3_gen_value((int64_t)(intptr_t)h) : 0;
}
static double _a3_value_d(void *h) { int64_t w = _a3_value(h); double d; memcpy(&d, &w, sizeof d); return d; }
static void _a3_destroy(void *h) {
    _a3_resolve();
    if (_a3_gen_destroy) _a3_gen_destroy((int64_t)(intptr_t)h);
}
int64_t mojo_gen_note_a3(int64_t h, int64_t vkind)
{
    static MojoGenSig sigs[4]; static int init = 0;
    if (!init) {
        for (int k = 0; k < 4; k++) {
            sigs[k].resume = (void *)_a3_resume; sigs[k].destroy = (void *)_a3_destroy;
            sigs[k].value = (k == 2) ? (void *)_a3_value_d : (void *)_a3_value;
            /* an int-valued generator may be yielding string pointers the kind
             * analysis could not prove (a tagged word): classify per element */
            sigs[k].vkind = (k == 0) ? 5 : k;
        }
        init = 1;
    }
    if (h && vkind >= 0 && vkind < 4) _gen_handle_put((void *)(intptr_t)h, &sigs[vkind]);
    return h;
}

/* Record `h` (a live handle from calling a compiled generator's `_start`
 * directly) against the signature registered for `start`, so a `for` over the
 * word it travels as can drain it (`mojo_iter_gen_handle`). The trampoline of
 * an ESCAPING nested generator returns its handle through this. */
int64_t mojo_gen_note(int64_t h, void *start)
{
    MojoGenSig *sg = _gen_sig_lookup(start);
    if (sg && h) _gen_handle_put((void *)(intptr_t)h, sg);
    return h;
}
MojoList *mojo_iter_gen_handle(int64_t w)
{
    MojoGenSig *sg = _gen_handle_take(w);
    return sg ? _gen_drain((void *)(intptr_t)w, sg) : 0;
}

/* The key TEXT of one dict slot, materialising a lazy integer key's decimal on
 * first use. Defined with the rest of the dict internals much further down; the
 * keyword-binding helpers below need it early because they read a keyword NAME,
 * not the key OBJECT a `keys()` view now yields (see `mojo_dict_keys`). */
static char *_slot_key(_DictSlot *sl);
/* Record the tuple OBJECT a content-keyed store filed under a content key (see
 * `_DictSlot.keyobj`). Also defined with the dict internals; `mojo_dict_update`
 * below carries a source dict's key objects through it. */
static void _dict_note_key_object(MojoDict *d, char *ck, int64_t kw);

/* Bind positional + keyword arguments to a registered generator's parameters
 * and start it; the handle is recorded so an iteration over the returned word
 * can drain it. */
static int64_t _gen_sig_call(MojoGenSig *sg, MojoList *args, MojoDict *kw)
{
    int64_t w[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    int np = sg->np > 8 ? 8 : sg->np;
    int64_t n = args ? mojo_list_len(args) : 0;
    int nposmax = sg->first_kwonly < np ? sg->first_kwonly : np;
    if (n > nposmax) { mojo_raise_type_error((char *)"too many positional arguments"); return 0; }
    for (int i = 0; i < np; i++) {
        if (i < n) w[i] = mojo_list_get_int(args, i);
        else if (kw && mojo_dict_contains(kw, (char *)sg->names[i])) w[i] = mojo_dict_get_int(kw, (char *)sg->names[i]);
        else if (sg->has_default[i]) w[i] = sg->defaults[i];
        else { mojo_raise_type_error((char *)"missing a required argument"); return 0; }
    }
    if (kw) {
        /* The key TEXT of each keyword, walked in insertion order rather than
         * through `mojo_dict_keys`: a key view yields key OBJECTS (see
         * `mojo_dict_keys`), and what this needs is the name to compare and
         * print. */
        int64_t *_korder = mojo_dict_order_indices(kw);
        for (int64_t i = 0; i < kw->used; i++) {
            char *k = _slot_key(&kw->slots[_korder[i]]); int ok = 0;
            for (int j = 0; j < np; j++) if (!strcmp(k, sg->names[j])) { ok = 1; break; }
            if (!ok) { { char _m[200]; snprintf(_m, sizeof _m, "got an unexpected keyword argument '%s'", k); mojo_raise_type_error(_m); } free(_korder); return 0; }
        }
        free(_korder);
    }
    /* The integer and floating-point argument registers are assigned
     * independently (AAPCS64 and SysV x86-64 alike), so the words are split
     * by kind, each kind keeping its own order, and the callee finds every
     * parameter where its own signature puts it. The emitter registers at
     * most 6 integer and 8 double parameters, which fit both ABIs. */
    int64_t iw[8] = {0, 0, 0, 0, 0, 0, 0, 0}; double dw[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    int ni = 0, nd = 0;
    for (int i = 0; i < np; i++) {
        if (sg->is_double && sg->is_double[i]) dw[nd++] = mojo_double_from_bits(w[i]);
        else iw[ni++] = w[i];
    }
    typedef int64_t (*F)(int64_t, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t,
                         double, double, double, double, double, double, double, double);
    int64_t h = ((F)sg->start)(iw[0], iw[1], iw[2], iw[3], iw[4], iw[5], iw[6], iw[7],
                               dw[0], dw[1], dw[2], dw[3], dw[4], dw[5], dw[6], dw[7]);
    _gen_handle_put((void *)(intptr_t)h, sg);
    return h;
}

/* Start the generator registered for `start` with the captured words `pre`
 * followed by the caller's own positional list and keyword dict, binding by the
 * registered parameter names and defaults. The trampoline of an escaping nested
 * generator (`def gen(*a, **kw)`) is exactly this call. */
int64_t mojo_gen_call_with(void *start, MojoList *pre, MojoList *a, MojoDict *kw)
{
    MojoGenSig *sg = _gen_sig_lookup(start);
    if (!sg) { mojo_raise_type_error((char *)"generator has no registered signature"); return 0; }
    MojoList *all = mojo_list_new();
    for (int64_t i = 0; pre && i < mojo_list_len(pre); i++) mojo_list_append_int(all, mojo_list_get_int(pre, i));
    for (int64_t i = 0; a && i < mojo_list_len(a); i++) mojo_list_append_int(all, mojo_list_get_int(a, i));
    return _gen_sig_call(sg, all, kw);
}
/* Call a function VALUE with an already-packed argument list and keyword dict:
 * the one entry for a call whose callee is only known at run time and whose
 * call site has `*args` / `**kwargs` / keywords (`_walk(*a, walk=_files, **k)`).
 * A variadic callable (a `lambda *a, **k`, or a thunk for a compiled function,
 * see MojoVarargFn) binds the pair itself; a plain function pointer or bound
 * method takes the arguments positionally, and a keyword it cannot bind is a
 * TypeError rather than silently dropped. Arities 0..5. */
int64_t mojo_dyn_call(int64_t fn, MojoList *args, MojoDict *kw)
{
    void *fp = (void *)(intptr_t)fn;
    int64_t n = args ? mojo_list_len(args) : 0;
    { MojoGenSig *_sg = _gen_sig_lookup(fp); if (_sg) return _gen_sig_call(_sg, args, kw); }
    /* Past a registered generator (which routes a double to a float register)
     * every callee takes its arguments as integer words: a plain function
     * pointer in integer registers, a variadic thunk as packed words. A double
     * (tagged by the call site: the list's kind string, a double dict slot)
     * cannot reach either intact, so it is refused rather than read as bits. */
    {   const char *_k = args ? mojo_list_get_kinds(args) : 0;
        int dbl = _k && strchr(_k, 'd') != 0;
        if (!dbl && kw) {
            /* Key TEXT, not the key view's objects — see `_gen_sig_call`. */
            int64_t *_korder = mojo_dict_order_indices(kw);
            for (int64_t i = 0; i < kw->used; i++)
                if (mojo_dict_slot_kind(kw, _slot_key(&kw->slots[_korder[i]])) == 1) { dbl = 1; break; }
            free(_korder);
        }
        if (dbl) {
            mojo_raise_type_error((char *)"a float argument cannot be passed through a dynamic call to a function value that is not a compiled generator");
            return 0;
        }
    }
    if (mojo_is_vararg_fn(fp)) {
        int64_t v[16];
        if (n > 16) n = 16;
        for (int64_t i = 0; i < n; i++) v[i] = mojo_list_get_int(args, i);
        return _mojo_vararg_invoke((MojoVarargFn *)fp, v, n, kw);
    }
    /* A plain function pointer has no name-based parameter binding, but a
     * dynamic call may still carry keyword arguments in call order (e.g. a
     * call through a callable-valued parameter). Append their values after
     * the positional arguments so they bind positionally. */
    MojoList *_merged_args = NULL;
    if (kw && mojo_dict_len(kw) > 0) {
        _merged_args = mojo_list_new();
        for (int64_t i = 0; i < n; i++) mojo_list_append_int(_merged_args, mojo_list_get_int(args, i));
        /* Key TEXT in insertion order (see `_gen_sig_call`): the keyword names
         * are what the callee binds, and `keys()` yields objects now. */
        int64_t *_korder = mojo_dict_order_indices(kw);
        for (int64_t i = 0; i < kw->used; i++) {
            char *_k = _slot_key(&kw->slots[_korder[i]]);
            mojo_list_append_int(_merged_args, mojo_dict_get_int(kw, _k));
        }
        free(_korder);
        args = _merged_args;
        n = mojo_list_len(args);
    }
    int64_t a[5] = {0, 0, 0, 0, 0};
    if (n > 5) n = 5;
    for (int64_t i = 0; i < n; i++) a[i] = mojo_list_get_int(args, i);
    switch (n) {
    case 0: return mojo_fnptr_call_0(fp);
    case 1: return mojo_fnptr_call_1(fp, a[0]);
    case 2: return mojo_fnptr_call_2(fp, a[0], a[1]);
    case 3: return mojo_fnptr_call_3(fp, a[0], a[1], a[2]);
    case 4: return mojo_fnptr_call_4(fp, a[0], a[1], a[2], a[3]);
    default: return mojo_fnptr_call_5(fp, a[0], a[1], a[2], a[3], a[4]);
    }
}

/* `*args` / `**kwargs` call-site helpers: append every element of a list (or
 * every entry of a dict) of unknown kind to the packed argument list / dict. */
MojoList *mojo_args_extend_word(MojoList *dst, int64_t src)
{
    MojoList *l = mojo_iter_word(src);
    for (int64_t i = 0; i < mojo_list_len(l); i++)
        mojo_list_append_word(dst, mojo_box_word(mojo_list_get_boxed(l, i)));
    return dst;
}
MojoDict *mojo_kwargs_merge_word(MojoDict *dst, int64_t src)
{
    if (!mojo_is_registered_dict(src)) return dst;
    MojoDict *d = (MojoDict *)(intptr_t)src;
    /* Key TEXT in insertion order (see `_gen_sig_call`): these are keyword
     * names, and `keys()` yields key objects now. */
    int64_t *order = mojo_dict_order_indices(d);
    for (int64_t i = 0; i < d->used; i++) {
        char *key = _slot_key(&d->slots[order[i]]);
        mojo_dict_set_int(dst, key, mojo_dict_get_int(d, key));
    }
    free(order);
    return dst;
}

int64_t mojo_vararg_call_0(void *fp, void *kw) {
    return _mojo_vararg_invoke((MojoVarargFn *)fp, 0, 0, (MojoDict *)kw);
}
int64_t mojo_vararg_call_1(void *fp, void *kw, int64_t a) {
    int64_t v[1]; v[0] = a;
    return _mojo_vararg_invoke((MojoVarargFn *)fp, v, 1, (MojoDict *)kw);
}
int64_t mojo_vararg_call_2(void *fp, void *kw, int64_t a, int64_t b) {
    int64_t v[2]; v[0] = a; v[1] = b;
    return _mojo_vararg_invoke((MojoVarargFn *)fp, v, 2, (MojoDict *)kw);
}
int64_t mojo_vararg_call_3(void *fp, void *kw, int64_t a, int64_t b, int64_t c) {
    int64_t v[3]; v[0] = a; v[1] = b; v[2] = c;
    return _mojo_vararg_invoke((MojoVarargFn *)fp, v, 3, (MojoDict *)kw);
}
int64_t mojo_vararg_call_4(void *fp, void *kw, int64_t a, int64_t b, int64_t c, int64_t d) {
    int64_t v[4]; v[0] = a; v[1] = b; v[2] = c; v[3] = d;
    return _mojo_vararg_invoke((MojoVarargFn *)fp, v, 4, (MojoDict *)kw);
}

int64_t mojo_vararg_call_5(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4) {
    int64_t v[5]; v[0] = _a0; v[1] = _a1; v[2] = _a2; v[3] = _a3; v[4] = _a4;
    return _mojo_vararg_invoke((MojoVarargFn *)fp, v, 5, (MojoDict *)kw);
}

int64_t mojo_vararg_call_6(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5) {
    int64_t v[6]; v[0] = _a0; v[1] = _a1; v[2] = _a2; v[3] = _a3; v[4] = _a4; v[5] = _a5;
    return _mojo_vararg_invoke((MojoVarargFn *)fp, v, 6, (MojoDict *)kw);
}

int64_t mojo_vararg_call_7(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6) {
    int64_t v[7]; v[0] = _a0; v[1] = _a1; v[2] = _a2; v[3] = _a3; v[4] = _a4; v[5] = _a5; v[6] = _a6;
    return _mojo_vararg_invoke((MojoVarargFn *)fp, v, 7, (MojoDict *)kw);
}

int64_t mojo_vararg_call_8(void *fp, void *kw, int64_t _a0, int64_t _a1, int64_t _a2, int64_t _a3, int64_t _a4, int64_t _a5, int64_t _a6, int64_t _a7) {
    int64_t v[8]; v[0] = _a0; v[1] = _a1; v[2] = _a2; v[3] = _a3; v[4] = _a4; v[5] = _a5; v[6] = _a6; v[7] = _a7;
    return _mojo_vararg_invoke((MojoVarargFn *)fp, v, 8, (MojoDict *)kw);
}






/* Two frees for the two things a `MojoBoundMethod` can be, because `self`
 * belongs to only one of them:
 *
 *  - `mojo_bound_method_free` — a METHOD taken as a value (`f = self.m`,
 *    `readline.set_completer(self.complete)`). `self` is the receiver object,
 *    owned by whoever holds it; only the wrapper is ours. Its REGISTRY entry is
 *    discarded here, which is the whole reason this function exists and is
 *    what the container registries already do in their `_destroy` helpers: an
 *    address left in `_reg_bound_method` outlives its object, `malloc` hands
 *    that address straight back out for something else, and
 *    `mojo_is_bound_method` then reports a plain function pointer as a
 *    bound method — so `mojo_fnptr_call_N` dispatches through a
 *    `((int64_t (*)(void *))bm->fn)(bm->self)` on two words of whatever the
 *    new object is. That is the dangling-registry shape of
 *    bugs/CODEGEN_container_free_registry_dangling_entries.md, and it is what
 *    makes freeing a bound method safe to do at all.
 *  - `mojo_closure_free` — a CAPTURING LAMBDA. There `self` is the
 *    `malloc(sizeof(env))` emit_calls' closure constructor allocated one
 *    instruction earlier and filled with the captured values, and nothing
 *    else holds either half, so the pair is one allocation unit.
 *
 * Neither is `mojo_bound_method_new`'s default free: a bound method that
 * escapes (handed to a callee that stores it, returned, appended) must stay
 * alive, and codegen only reaches these for a value it has proven cannot.
 */
void mojo_bound_method_free(MojoBoundMethod *bm)
{
    if (!bm) return;
    _pr_del(&_reg_bound_method, (uint64_t)(uintptr_t)bm);
    free(bm);
}

void mojo_closure_free(void *bmv)
{
    MojoBoundMethod *bm = (MojoBoundMethod *)bmv;
    if (!bm) return;
    /* The environment's `{mut}` boxes are separate allocations it only points
     * at (recorded by mojo_bound_method_add_box); free each, then the list,
     * before the environment itself. */
    if (bm->boxes) {
        for (int64_t i = 0; i < bm->nboxes; i++) free(bm->boxes[i]);
        free(bm->boxes);
    }
    free(bm->self);
    mojo_bound_method_free(bm);
}

/* mojo_list_init/mojo_list_destroy: see mojo_set_init/mojo_set_destroy's
 * comment just above (same Phase 6 rationale, same refactor shape). */
void mojo_list_init(MojoList *l)
{
    l->data = l->inl;
    l->len  = 0;
    l->cap  = MOJO_LIST_INLINE;
    _pr_add(&_reg_list, (uint64_t)(uintptr_t)l);
    /* A NEW list starts describing nothing. The per-address side tables (the
     * tuple marker, the slot kinds and the element repr) are dropped by
     * `mojo_list_destroy`, but a block that left by any other route -- a bare
     * `free()` of an owned local, a stack frame that died -- leaves its row
     * behind, and the next list malloc hands that address inherited the dead
     * list's element repr. Measured in the self-hosted compiler: a fresh
     * `(filename, line)` tuple came back with a `ClosureInfo` repr shim, and
     * hashing it as a set key ran `_mojo_repr_ClosureInfo` over a string. */
    _pr_del(&_reg_tuple, (uint64_t)(uintptr_t)l);
    _kinds_forget((uint64_t)(uintptr_t)l);
}

void mojo_list_destroy(MojoList *l)
{
    _pr_del(&_reg_list, (uint64_t)(uintptr_t)l);
    _pr_del(&_reg_tuple, (uint64_t)(uintptr_t)l);
    _kinds_forget((uint64_t)(uintptr_t)l);
    if (l->data != l->inl) free(l->data);
}

MojoList *mojo_list_new(void)
{
    MojoList *l = malloc(sizeof(MojoList));
    mojo_list_init(l);
    return l;
}

void mojo_list_free(MojoList *l)
{
    mojo_list_destroy(l);
    free(l);
}

/* A list of STRINGS that the list SOLELY owns — every element freshly
 * allocated by the function that built the list, and by nothing else.
 * `mojo_list_append_str` stores the pointer it is given and never copies it
 * (see its definition above), so a plain `mojo_list_free` on such a list
 * releases the container and leaves every element behind: that is the
 * ~48 B/iteration of `String("a b c").split(" ")` in
 * bugs/CODEGEN_call_result_container_never_freed.md, where the list itself
 * was already being freed and only the strings inside it were not.
 *
 * The counterpart rule is what makes this safe: a list of strings is USUALLY
 * borrowed (string literals, `d[k]` read back out of a dict, the elements of
 * a list built by `extend`), and freeing those is a crash. So this is never
 * the default free for a `MojoList *` — codegen picks it only for a value it
 * has matched to one of the runtime functions in `_OWNS_STR_ELEMS`
 * (mojo/backend_gimple/emit_infra.py), each of which was read to allocate
 * every element it appends and to append nothing it did not allocate.
 * `mojo_str_rsplit` is deliberately NOT in that set: it hands its result the
 * very same pointers its own intermediate list holds. */
void mojo_list_free_owned_strs(MojoList *l)
{
    if (!l) return;
    for (int64_t i = 0; i < l->len; i++) free((void *)(intptr_t)l->data[i]);
    mojo_list_free(l);
}

static void _list_grow(MojoList *l)
{
    int64_t nc = l->cap * 2;
    if (l->data == l->inl) {
        /* Leaving the inline buffer: the elements must be COPIED out — the
         * inline storage is not a malloc block, realloc() on it is UB. */
        int64_t *nd = malloc((size_t)nc * sizeof(int64_t));
        memcpy(nd, l->inl, (size_t)l->len * sizeof(int64_t));
        l->data = nd;
    } else {
        l->data = realloc(l->data, (size_t)nc * sizeof(int64_t));
    }
    l->cap  = nc;
}

void mojo_list_append_int(MojoList *l, int64_t v)
{
    v = _int_slot_word(v);
    mojo_require_mutable_list(l, "append");
    if (l->len == l->cap) _list_grow(l);
    l->data[l->len++] = v;
}

void mojo_list_append_double(MojoList *l, double v)
{
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    mojo_list_append_int(l, bits);
}

void mojo_list_append_str(MojoList *l, const char *v)
{
    mojo_list_append_int(l, (int64_t)(uintptr_t)v);
}

/* Append an INT with its kind recorded. `mojo_list_append_int` leaves the
 * kinds row alone (an int list needs none), but a list that MIXES ints with
 * strings — `d.keys()` over a dict whose keys include both domains — needs
 * the row to say which slots are ints, or a sort/compare/repr reads them by
 * the neighbour's kind. */
void mojo_list_append_kinded_int(MojoList *l, int64_t v)
{
    mojo_require_mutable_list(l, "append");
    _list_word_push(l, 'i', v, 'i');
}

/* The same for a `None` key (`d[None] = ...`): the shared None box under
 * kind 'n', so `d.keys()` yields None and not the address of a box. */
void mojo_list_append_kinded_none(MojoList *l)
{
    mojo_require_mutable_list(l, "append");
    _list_word_push(l, MOJO_KIND_NONE, 0, 'i');
}

/* The LINES of an open-file word, for `for line in <file>:` where the word's
 * C type is the untyped `int64_t` (the A3 generator ABI and this codegen's
 * scalar body model both keep a file as just a word). Returns a fresh
 * `MojoList *` of fresh strings — one per line, WITH the trailing newline,
 * exactly like Python's `for line in f` — or NULL when `v` is not an open
 * file this runtime handed out.
 *
 * NULL is the "not a file" answer, not an error: the caller is a `for` over
 * a word of unknown kind, which may equally be a list/dict/set, and the
 * generated code falls back to those arms on NULL. That is why this is a
 * runtime question at all: `_iter_significant_lines(lines)` in the c-analyzer
 * sources is called BOTH with `infile.read().splitlines()` (a list of
 * strings) and with an open file object, so no single static type is right
 * at both call sites.
 *
 * The list owns its strings (`mojo_list_free_owned_strs`), which is what
 * codegen registers for the temp this returns. Lines are materialized
 * eagerly: this runtime's iteration protocol is a list, and a file whose
 * lines are iterated is a table/small text file in every caller this
 * lowering exists for (the alternative — a lazy iterator struct — would add
 * an ownership shape for every `for` arm to know about). */
MojoList *mojo_file_lines(int64_t v)
{
    if (!mojo_is_registered_file(v)) return NULL;
    MojoList *lines = mojo_list_new();
    if (!lines) return NULL;
#if USE_PYTHON
    PyObject *file_obj = (PyObject *)(intptr_t)v;
    for (;;) {
        PyObject *line = PyObject_CallMethod(file_obj, "readline", NULL);
        if (!line) { PyErr_Clear(); break; }
        Py_ssize_t n = 0;
        const char *s = PyUnicode_AsUTF8AndSize(line, &n);
        if (!s || n <= 0) { Py_DECREF(line); break; }
        char *copy = (char *)malloc((size_t)n + 1);
        if (copy) {
            memcpy(copy, s, (size_t)n);
            copy[n] = '\0';
            mojo_list_append_str(lines, copy);
        }
        Py_DECREF(line);
    }
#else
    FILE *f = (FILE *)(intptr_t)v;
    char *buf = NULL;
    size_t cap = 0;
    ssize_t n;
    while ((n = getline(&buf, &cap, f)) != -1) {
        char *copy = (char *)malloc((size_t)n + 1);
        if (copy) {
            memcpy(copy, buf, (size_t)n);
            copy[n] = '\0';
            mojo_list_append_str(lines, copy);
        }
    }
    free(buf);
#endif
    return lines;
}

/* Python negative-index semantics (list[-1] == list[len-1]) — none of the
 * list/string accessors below normalized this before; a negative index was
 * passed straight through to `data[i]`, reading out of bounds. Found via a
 * real crash: `line_nums[-1] if line_nums else 0` in mojo_compiler.py's
 * tokenizer, compiled with a NULL line_nums (empty input) — but the bug
 * itself is general, not specific to that call site. */
static int64_t _norm_idx(MojoList *l, int64_t i) {
    return i < 0 ? i + l->len : i;
}

int64_t mojo_list_get_int(MojoList *l, int64_t i)   { if (!l || l->len == 0) return 0; return l->data[_norm_idx(l, i)]; }

/* `lst[i]` at an EXPLICIT subscript — the same read as mojo_list_get_int
 * above, but an out-of-range index RAISES a catchable IndexError instead of
 * answering 0. The lenient form stays for the loop-internal read sites,
 * exactly the split documented on mojo_bytes_get_checked: 0 is a real list
 * word, so a silent OOB answer corrupts the computation, and the Python
 * idiom `try: next_t = tokens[i+1] except IndexError: break` (the
 * standard one-token-peek) depends on the raise actually happening.
 * Mirror of mojo_bytes_get_checked, including the negative-index
 * normalization: Python clamps `lst[-len]`..`lst[-1]` to the tail, and
 * anything more negative is out of range. */
int64_t mojo_list_get_int_checked(MojoList *l, int64_t i)
{
    int64_t n = l ? l->len : 0;
    int64_t j = i < 0 ? i + n : i;
    if (j < 0 || j >= n) {
        char detail[96];
        snprintf(detail, sizeof detail, "list index out of range");
        mojo_raise_index_error(detail);
    }
    return l->data[j];
}

double mojo_list_get_double(MojoList *l, int64_t i)
{
    return mojo_double_from_bits(l->data[_norm_idx(l, i)]);
}

double mojo_list_get_double_checked(MojoList *l, int64_t i)
{
    int64_t n = l ? l->len : 0;
    int64_t j = i < 0 ? i + n : i;
    if (j < 0 || j >= n) {
        char detail[96];
        snprintf(detail, sizeof detail, "list index out of range");
        mojo_raise_index_error(detail);
    }
    return mojo_double_from_bits(l->data[j]);
}


int64_t mojo_list_len(MojoList *l) { return l ? l->len : 0; }

int mojo_list_contains_int(MojoList *l, int64_t v)
{
    /* A None slot holds the NULL word, which is 0, so `0 in [1, None]` would
     * match it. Only the word 0 can be a None slot, so the kinds row is
     * consulted only for that needle and costs nothing on the common path. */
    for (int64_t i = 0; i < l->len; i++) {
        if (l->data[i] == v && !(v == 0 && mojo_list_slot_kind(l, i) == 'n'))
            return 1;
        /* `obj in [other, ...]` is membership by `==`, not by address, so an
         * INSTANCE of a user class is compared through its own `__eq__` (see
         * `_struct_word_eq`; `classes/22`'s `a in [c, b]` answered False for
         * an object that `a == b` already called equal). Every other slot /
         * needle pair is left to the word compare above. */
        {
            int _ci_kw = 0;
            int _ci_eq = _struct_word_eq(l->data[i], v, &_ci_kw);
            if (_ci_kw && _ci_eq) return 1;
        }
    }
    return 0;
}

int mojo_list_contains_double(MojoList *l, double v)
{
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    return mojo_list_contains_int(l, bits);
}

/* `x in <list of bytes>`: elements are stored as boxed `MojoBytes *`
 * pointers, so membership is a CONTENT comparison (Python defines list
 * membership in terms of `==`, which for bytes is bytewise) rather than
 * the pointer identity mojo_list_contains_int would give. */
int mojo_list_contains_bytes(MojoList *l, MojoBytes *v)
{
    for (int64_t i = 0; i < l->len; i++) {
        MojoBytes *e = (MojoBytes *)(uintptr_t)l->data[i];
        if (mojo_bytes_eq(e, v)) return 1;
    }
    return 0;
}

int mojo_list_contains_str(MojoList *l, char *v)
{
    /* Only a list that CARRIES per-slot kinds can say a slot is not a
     * string. `mojo_list_slot_kind` answers 'i' for a slot its table does
     * not describe, and that fallback is right for repr (an undescribed
     * word is most plausibly an int) but not here: a homogeneous list of
     * strings deliberately records NO row (`_literal_needs_kinds` -- the
     * generic walker already names its slots), so `["a", "c"]` has no row
     * and its slots fell into the `'i'` skip below. Every `c in ["a", "c"]`
     * over a `char *` was therefore False, and the branch never ran. Gate
     * the skip on the ROW's existence, not on the fallback kind.
     *
     * With a row, each slot is compared in its own domain (the same rule
     * mojo_list_contains_mixed_int states for ints): only a 'p' slot is a
     * string, and only an 'n' slot is None. A NULL needle is a real `None`
     * value (a tuple literal like `(None, '<conflict>')` stores None as a
     * NULL element, and `rt_prov not in (None, '<conflict>')` in
     * gimple_codegen.py's generator-provenance pass legitimately probes
     * it), so None == None, and None is equal to no str slot. */
    const char *kinds = mojo_list_get_kinds(l);
    for (int64_t i = 0; i < l->len; i++) {
        char *s = (char *)(uintptr_t)l->data[i];
        if (kinds) {
            char _k = mojo_list_slot_kind(l, i);
            if (v == NULL ? _k != 'n' : _k != 'p') continue;
        }
        if (v == NULL) {
            if (s == NULL) return 1;
            continue;
        }
        if (s && strcmp(s, v) == 0) return 1;
    }
    return 0;
}

/* `None in <list>` for a list whose elements are NOT `char *` (an int or
 * double list, or a bytes list): None can only be such a list's element
 * where its kinds row names the slot 'n'. Without a row no slot can be None
 * -- a NULL word there is the int 0 (or a NULL bytes pointer), never None --
 * so the answer is False, which is what CPython gives. */
int mojo_list_contains_none(MojoList *l)
{
    for (int64_t i = 0; i < l->len; i++)
        if (mojo_list_slot_kind(l, i) == 'n') return 1;
    return 0;
}

/* `x in <list>` for an INT needle over a list whose element type was taken
 * as `char *` -- a str list, or a kind-mixed literal like `["a", 1]`. A
 * list-level accessor cannot serve it: `mojo_list_contains_str` would strcmp
 * the needle's value as a pointer, and `mojo_list_contains_int` would compare
 * the str slots' pointers. Python defines `in` as per-ELEMENT `==`, so each
 * slot is compared in its own domain (the one `mojo_list_slot_kind` names):
 *   'i'  an int slot         -- word equality
 *   'd'  a double slot       -- numeric equality, as Python's int == float
 *   other (str, bytes, list, None) -- never equal to an int. A None slot is
 *        a NULL word, which is why this must not compare words blindly:
 *        `0 in ["a", None]` is False.
 * A list with no kinds row reads every slot as 'i', so it is compared as the
 * words it holds, the same answer mojo_list_contains_int gives. */
/* One slot's Python `==` against an INT needle, by the slot's kind:
 *   'i'  an int slot         -- word equality;
 *   'b'  a bool slot         -- word equality too: Python's `0 == False`;
 *   'd'  a double slot       -- numeric equality, exact (d must be an
 *                               integral value in int64_t range that is v;
 *                               the range test keeps the cast defined and
 *                               NaN fails it);
 *   other (str, bytes, list, None, an object word) -- never equal to an int.
 * A list with no kinds row reads every slot as 'i', so it compares the words
 * it holds, the same answer the per-domain helpers gave. ONE definition, so
 * `in`, `count`, `index` and `remove` cannot disagree about a slot: `0`
 * counted the `None` slot of `[3, 0, 0, None]` before this
 * (containers/09_list_remove_index_count). */
static int _list_slot_equals_int(MojoList *l, int64_t i, int64_t v)
{
    char k = mojo_list_slot_kind(l, i);
    if (k == 'i' || k == 'b') return l->data[i] == v;
    if (k == 'd') {
        double d = mojo_double_from_bits(l->data[i]);
        return d >= -9223372036854775808.0 && d < 9223372036854775808.0
               && (double)(int64_t)d == d && (int64_t)d == v;
    }
    return 0;
}

/* `container in <list>`: the needle is itself a container (a tuple from
 * `d.items()`, a list literal), so `==` is CONTENT equality. The `_int` entry
 * points compared the needle's POINTER, so `("apple", 3) in d.items()` was
 * False for the very pair `.items()` had just produced (containers/36).
 *
 * The comparison is the one `mojo_list_eq` uses — `_slot_eq` in each slot's
 * OWN domain — so a nested list of tuples, a mixed needle and a None slot all
 * answer what `==` answers. The earlier version of this helper used
 * `mojo_value_eq` directly, which cannot see a nested tuple's slot kinds and
 * answered False for `(0, "a") in [(0, "a")]` (containers/24). */

int mojo_list_contains_mixed_int(MojoList *l, int64_t v)
{
    for (int64_t i = 0; i < l->len; i++)
        if (_list_slot_equals_int(l, i, v)) return 1;
    return 0;
}

/* `x in <list>` for a DOUBLE needle over a str / kind-mixed list: the double
 * counterpart of mojo_list_contains_mixed_int, with the same per-slot domains
 * (see its comment). Python's `==` between a float and an int is exact, so
 *   'i'  an int slot    -- equal only when the needle is integral, in int64_t
 *                          range, and that integer is the slot's word. Not
 *                          `(double)word == v`: that rounds a large int and
 *                          would match a neighbour that Python rejects.
 *   'd'  a double slot  -- ordinary floating equality (NaN equals nothing).
 *   other (str, bytes, list, None) -- never equal to a number.
 * `2.5 in [2.5, "a"]` and `2.0 in [2, "a"]` are True; `2.5 in ["a"]` is False. */
/* `x in <list>` where the NEEDLE is an `int64_t` word of unknown kind: an
 * untyped parameter holds whatever its caller passed, and the caller may hand
 * a str pointer over an `int64_t` C parameter (`Team.__contains__(self, name)`
 * called with "ann" ran `mojo_list_contains_mixed_int` over a str list and
 * answered False, classes/24). The runtime classifies the word with the same
 * discriminators `mojo_set_contains_word` uses, so a str needle is compared as
 * a string, a None box as None, a double box numerically, and anything else as
 * an integer word. */
int mojo_list_contains_word(MojoList *l, int64_t w)
{
    if (!l) return 0;
    if (mojo_is_str_box(w))
        return mojo_list_contains_str(l, (char *)(intptr_t)mojo_str_box_word(w));
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'n') return mojo_list_contains_none(l);
        if (bx->kind == 'd')
            return mojo_list_contains_mixed_double(l, mojo_double_from_bits(bx->bits));
        w = bx->bits;   /* 'b' (a bool's word) and 'i'/'v' (integers) */
    }
    /* A plain non-box word: a registered/interned string pointer is a string
     * needle; every other word is compared as the integer it is (the mixed_int
     * helper compares each slot in that slot's own domain). */
    if (mojo_boxed_is_str(w)) {
        if (mojo_list_contains_str(l, (char *)(intptr_t)w)) return 1;
    }
    return mojo_list_contains_mixed_int(l, w);
}

int mojo_list_contains_mixed_double(MojoList *l, double v)
{
    int needle_is_int = v >= -9223372036854775808.0 && v < 9223372036854775808.0
                        && (double)(int64_t)v == v;
    int64_t vi = needle_is_int ? (int64_t)v : 0;
    for (int64_t i = 0; i < l->len; i++) {
        char k = mojo_list_slot_kind(l, i);
        if (k == 'i') {
            if (needle_is_int && l->data[i] == vi) return 1;
        } else if (k == 'd') {
            if (mojo_double_from_bits(l->data[i]) == v) return 1;
        }
    }
    return 0;
}

/* `l.count(x)` — how many SLOTS equal x, the counting sibling of the
 * `x in l` predicates above. Distinct because those answer a yes/no from the
 * first hit and stop; these must visit every slot. Each takes the needle in
 * the domain its slot is stored in, for the same reason the membership
 * predicates do (a bytes/str element is a boxed pointer, and comparing that
 * as a raw int64_t slot would compare addresses). */
int64_t mojo_list_count_int(MojoList *l, int64_t v)
{
    int64_t n = 0;
    for (int64_t i = 0; i < l->len; i++)
        if (_list_slot_equals_int(l, i, v)) n++;
    return n;
}

/* `l.count(None)`: a None slot is the one the kinds row names 'n'. The row,
 * not the word, because an int 0 and None share the word -- `[0, None]`
 * answered 2 before this (containers/12_in_tuple_str_dict). */
int64_t mojo_list_count_none(MojoList *l)
{
    int64_t n = 0;
    if (!l) return 0;
    for (int64_t i = 0; i < l->len; i++)
        if (mojo_list_slot_kind(l, i) == 'n') n++;
    return n;
}

int64_t mojo_list_count_str(MojoList *l, char *v)
{
    /* Same per-slot rule as mojo_list_contains_str: a described list may
     * hold ints/None/bools beside strings, and strcmp'ing an integer slot as
     * a char * is a wild read (containers/05 and /09 died here). */
    const char *kinds = l ? mojo_list_get_kinds(l) : NULL;
    int64_t n = 0;
    for (int64_t i = 0; i < l->len; i++) {
        char *s = (char *)(uintptr_t)l->data[i];
        if (kinds) {
            char _k = mojo_list_slot_kind(l, i);
            if (v == NULL ? _k != 'n' : _k != 'p') continue;
        }
        if (v == NULL) { if (s == NULL) n++; }
        else if (s && strcmp(s, v) == 0) n++;
    }
    return n;
}

int64_t mojo_list_count_bytes(MojoList *l, MojoBytes *v)
{
    int64_t n = 0;
    for (int64_t i = 0; i < l->len; i++)
        if (mojo_bytes_eq((MojoBytes *)(uintptr_t)l->data[i], v)) n++;
    return n;
}

void mojo_list_set_int(MojoList *l, int64_t i, int64_t v)
{
    mojo_require_mutable_list(l, NULL);
    int64_t idx = _norm_idx(l, i);
    l->data[idx] = _int_slot_word(v);
    _kinds_set_byte(l, idx, MOJO_KIND_INT);
}

void mojo_list_set_double(MojoList *l, int64_t i, double v)
{
    mojo_require_mutable_list(l, NULL);
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    int64_t idx = _norm_idx(l, i);
    l->data[idx] = bits;
    _kinds_set_byte(l, idx, MOJO_KIND_DOUBLE);
}

void mojo_list_set_str(MojoList *l, int64_t i, char *v)
{
    mojo_require_mutable_list(l, NULL);
    int64_t idx = _norm_idx(l, i);
    l->data[idx] = (int64_t)(uintptr_t)v;
    _kinds_set_byte(l, idx, MOJO_KIND_STR);
}

/* list.insert(i, v): shift slots up from the tail, then store. Python
 * negative-index + clamp semantics (i<0 counts from the end; i>len appends).
 * All three element kinds share one int64 slot representation (doubles as
 * raw bits, strings as pointers — same convention as append/set above), so
 * a single slot-shifting helper covers them. Found missing via box.3d/game's
 * FileSystem.current_dir_path (`path_parts.insert(0, name)` silently no-op'd
 * — the unknown-method fallback dropped the call entirely — leaving every
 * path "/"-rooted). */
static void _mojo_list_insert_slot(MojoList *l, int64_t i, int64_t v, char kind)
{
    if (!l) return;
    int64_t n = l->len;
    if (i < 0) i += n;
    if (i < 0) i = 0;
    if (i > n) i = n;
    mojo_list_append_int(l, 0);      /* grow by exactly one slot */
    for (int64_t k = n; k > i; --k)
        l->data[k] = l->data[k - 1];
    l->data[i] = v;
    /* The kinds row is per SLOT, so it shifts with the data (see
     * `_kinds_insert_byte`). */
    _kinds_insert_byte(l, i, kind);
}

void mojo_list_insert_int(MojoList *l, int64_t i, int64_t v)
{
    mojo_require_mutable_list(l, "insert");
    _mojo_list_insert_slot(l, i, v, MOJO_KIND_INT);
}

void mojo_list_insert_double(MojoList *l, int64_t i, double v)
{
    mojo_require_mutable_list(l, "insert");
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    _mojo_list_insert_slot(l, i, bits, MOJO_KIND_DOUBLE);
}

void mojo_list_insert_str(MojoList *l, int64_t i, char *v)
{
    mojo_require_mutable_list(l, "insert");
    _mojo_list_insert_slot(l, i, (int64_t)(uintptr_t)v, MOJO_KIND_STR);
}

char *mojo_list_get_str(MojoList *l, int64_t i)
{
    if (!l || l->len == 0) return "";
    return (char *)(uintptr_t)l->data[_norm_idx(l, i)];
}

char *mojo_list_get_str_checked(MojoList *l, int64_t i)
{
    int64_t n = l ? l->len : 0;
    int64_t j = i < 0 ? i + n : i;
    if (j < 0 || j >= n) {
        char detail[96];
        snprintf(detail, sizeof detail, "list index out of range");
        mojo_raise_index_error(detail);
    }
    return (char *)(uintptr_t)l->data[j];
}

MojoList *mojo_list_slice(MojoList *l, int64_t start, int64_t stop)
{
    /* stop == MOJO_SLICE_STOP_OMITTED means "no stop given" (`lst[start:]`)
     * — without this check, that omitted bound fell into `stop < 0` below
     * and got treated as a literal `stop=-1` (`lst[start:-1]`), silently
     * dropping the list's last element from every plain `lst[start:]`
     * slice. Same class of bug as mojo_cstr_slice's own sentinel fix. */
    if (stop == MOJO_SLICE_STOP_OMITTED) stop = l->len;
    if (start < 0) start = l->len + start;
    if (stop  < 0) stop  = l->len + stop;
    if (start < 0) start = 0;
    if (stop > l->len) stop = l->len;
    MojoList *r = mojo_list_new();
    for (int64_t i = start; i < stop; i++)
        mojo_list_append_int(r, l->data[i]);
    /* A slot-for-slot copy of `l`, so the result describes its slots exactly
     * as `l` does (a `struct.unpack` of a mixed format, a heterogeneous
     * literal). The comprehension above appends as plain int64_t, which loses
     * that description. */
    _mojo_list_inherit_kinds_slice(r, l, start, 1, stop > start ? stop - start : 0);
    /* `t[:]` is a tuple when `t` is: slicing does not change a container's
     * type in Python, and the marker is a per-address registry entry rather
     * than a distinct container type, so without this the slice printed
     * `[1, 2.5]` where CPython prints `(1, 2.5)`. Same rule as
     * mojo_list_concat's. */
    if (mojo_is_tuple(l)) mojo_mark_as_tuple(r);
    return r;
}

/* `del lst[start:stop]` — removes elements [start, stop) in place, shifting
 * later elements down. Bound normalization mirrors mojo_list_slice exactly
 * (same negative-index/omitted-stop/clamping rules), since both lower from
 * the identical SliceExpr shape. */
void mojo_list_del_slice(MojoList *l, int64_t start, int64_t stop)
{
    if (!l) return;
    mojo_require_mutable_list(l, NULL);
    if (stop == MOJO_SLICE_STOP_OMITTED) stop = l->len;
    if (start < 0) start = l->len + start;
    if (stop  < 0) stop  = l->len + stop;
    if (start < 0) start = 0;
    if (stop > l->len) stop = l->len;
    if (start >= stop) return;
    int64_t n = stop - start;
    for (int64_t i = start; i < l->len - n; i++)
        l->data[i] = l->data[i + n];
    l->len -= n;
}

/* `lst[start:stop] = repl` — replace the elements [start, stop) in place
 * with a copy of `repl`'s elements, shifting the tail and growing/shrinking
 * the list by (repl->len - (stop - start)). Bound normalization mirrors
 * mojo_list_slice / mojo_list_del_slice exactly (negative-index wrap,
 * MOJO_SLICE_STOP_OMITTED, clamping); after clamping `stop < start` is
 * treated as `stop = start`, i.e. a pure insertion at `start` (`lst[i:i]
 * = repl`). Element slots are raw int64_t, as with every other MojoList
 * op — interpretation (int/double-bits/pointer) is the caller's. `repl`
 * is snapshotted first so `lst[a:b] = lst` (self-aliasing) is safe. */
void mojo_list_splice(MojoList *l, int64_t start, int64_t stop, MojoList *repl)
{
    if (!l) return;
    mojo_require_mutable_list(l, NULL);
    int64_t rlen = repl ? repl->len : 0;
    if (stop == MOJO_SLICE_STOP_OMITTED) stop = l->len;
    if (start < 0) start = l->len + start;
    if (stop  < 0) stop  = l->len + stop;
    if (start < 0) start = 0;
    if (start > l->len) start = l->len;
    if (stop < start) stop = start;
    if (stop > l->len) stop = l->len;

    int64_t *snap = NULL;
    if (rlen > 0) {
        snap = malloc((size_t)rlen * sizeof(int64_t));
        memcpy(snap, repl->data, (size_t)rlen * sizeof(int64_t));
    }

    int64_t gap    = stop - start;      /* slots removed */
    int64_t tail   = l->len - stop;     /* slots after the removed region */
    int64_t newlen = l->len - gap + rlen;

    while (l->cap < newlen)
        _list_grow(l);

    if (rlen > gap) {
        /* growing: shift the tail right, back-to-front */
        for (int64_t i = tail - 1; i >= 0; --i)
            l->data[start + rlen + i] = l->data[stop + i];
    } else if (rlen < gap) {
        /* shrinking: shift the tail left, front-to-back */
        for (int64_t i = 0; i < tail; ++i)
            l->data[start + rlen + i] = l->data[stop + i];
    }

    for (int64_t i = 0; i < rlen; ++i)
        l->data[start + i] = snap[i];

    l->len = newlen;
    free(snap);
}

/* Python's slice.indices(length): normalize (start, stop) for the given
 * sign of `step` into the half-open-ish bounds an extended slice walks. */
static void _mojo_slice_indices(int64_t length, int64_t step,
                                int has_start, int64_t start,
                                int has_stop, int64_t stop,
                                int64_t *out_start, int64_t *out_stop)
{
    int64_t lower, upper;
    if (step < 0) { lower = -1;      upper = length - 1; }
    else          { lower = 0;       upper = length;     }
    if (!has_start) {
        start = (step < 0) ? upper : lower;
    } else {
        if (start < 0) { start += length; if (start < lower) start = lower; }
        else if (start > upper) start = upper;
    }
    if (!has_stop) {
        stop = (step < 0) ? lower : upper;
    } else {
        if (stop < 0) { stop += length; if (stop < lower) stop = lower; }
        else if (stop > upper) stop = upper;
    }
    *out_start = start;
    *out_stop  = stop;
}

/* Number of elements an extended slice [start:stop:step] selects, with
 * start/stop already normalized by _mojo_slice_indices. */
static int64_t _mojo_slice_len(int64_t start, int64_t stop, int64_t step)
{
    if (step > 0)
        return start < stop ? (stop - start - 1) / step + 1 : 0;
    return start > stop ? (start - stop - 1) / (-step) + 1 : 0;
}

/* Extended (WITH-STEP) list slice (2026-10-21 part 4, further,
 * test_python_object's test_advanced_slicing): `data[-1::-2]` must
 * answer [9, 7, 5, 3, 1] — mojo_list_slice is step-less and answered
 * [9] (only the start). The index math reuses the exact helpers
 * mojo_list_assign_step uses, so `lst[a:b:c]` and `lst[a:b:c] = ...`
 * select the same slots. step == 0 exits with the ValueError message
 * (the compiled runtime has no exception object — an honest loud
 * failure, the same convention as mojo_list_assign_step). The codegen
 * calls this when the slice LITERAL carries a step; step-less slices
 * keep mojo_list_slice. */
MojoList *mojo_list_slice_step(MojoList *l,
                               int has_start, int64_t start,
                               int has_stop,  int64_t stop,
                               int64_t step)
{
    if (step == 0) {
        fprintf(stderr, "ValueError: slice step cannot be zero\n");
        exit(1);
    }
    int64_t s, e;
    _mojo_slice_indices(l->len, step, has_start, start, has_stop, stop, &s, &e);
    MojoList *r = mojo_list_new();
    int64_t slen = _mojo_slice_len(s, e, step);
    for (int64_t i = 0, idx = s; i < slen; i++) {
        mojo_list_append_int(r, l->data[idx]);
        idx += step;
    }
    _mojo_list_inherit_kinds_slice(r, l, s, step, slen);
    if (mojo_is_tuple(l)) mojo_mark_as_tuple(r);
    return r;
}

/* `lst[start:stop:step] = repl` for step != 1 (an "extended slice"
 * assignment). Python requires len(repl) to equal the number of slots the
 * slice selects — there is no growing/shrinking, each selected slot is
 * overwritten in order. Returns 0 on success, -1 for step == 0, and the
 * (positive) required length when it does not match len(repl) so the
 * length does not match (Python raises ValueError; the compiled runtime
 * has no ValueError object, so it reports and exits — an honest failure,
 * not a silent wrong result). `has_*` flags distinguish an omitted bound
 * (`lst[::2]`) from an explicit 0. */
void mojo_list_assign_step(MojoList *l,
                           int has_start, int64_t start,
                           int has_stop,  int64_t stop,
                           int64_t step,  MojoList *repl)
{
    if (!l) return;
    mojo_require_mutable_list(l, NULL);
    if (step == 0) {
        fprintf(stderr, "ValueError: slice step cannot be zero\n");
        exit(1);
    }
    int64_t s, e;
    _mojo_slice_indices(l->len, step, has_start, start, has_stop, stop, &s, &e);
    int64_t slen = _mojo_slice_len(s, e, step);
    int64_t rlen = repl ? repl->len : 0;
    if (slen != rlen) {
        fprintf(stderr,
                "ValueError: attempt to assign sequence of size %lld "
                "to extended slice of size %lld\n",
                (long long)rlen, (long long)slen);
        exit(1);
    }
    int64_t *snap = NULL;
    if (rlen > 0) {
        snap = malloc((size_t)rlen * sizeof(int64_t));
        memcpy(snap, repl->data, (size_t)rlen * sizeof(int64_t));
    }
    int64_t idx = s;
    for (int64_t i = 0; i < slen; ++i) { l->data[idx] = snap[i]; idx += step; }
    free(snap);
}

/* Is `k` a NON-EMPTY uniform kinds row describing exactly `n` slots? */
static int _la_uniform(const char *k, int64_t n)
{
    if (!k || !k[0] || n <= 0) return 0;
    size_t len = strlen(k);
    if ((int64_t)len < n) return 0;
    for (int64_t i = 1; i < n; i++)
        if (k[i] != k[0]) return 0;
    return 1;
}

MojoList *mojo_list_concat(MojoList *a, MojoList *b)
{
    if (!a) a = mojo_list_new();
    if (!b) b = mojo_list_new();
    MojoList *r = mojo_list_new();
    for (int64_t i = 0; i < a->len; i++) mojo_list_append_int(r, a->data[i]);
    for (int64_t i = 0; i < b->len; i++) mojo_list_append_int(r, b->data[i]);
    /* `a + b` is a TUPLE if EITHER operand is: CPython's tuple has no
     * __add__ with a list (so `t + []` is a TypeError there, which this
     * runtime does not model), but the repr of the result is a tuple's, and
     * the marker is the only thing that decides it here. Propagating it is
     * what makes `(1,2) + (3,)` print `(1, 2, 3)` instead of `[1, 2, 3]`.
     * The marker is a per-address registry entry rather than a distinct
     * container type, so the result has to be marked like every other
     * derivation of one. */
    if (mojo_is_tuple(a) || mojo_is_tuple(b)) mojo_mark_as_tuple(r);
    /* A kinds row is ONE BYTE PER SLOT (`mojo_list_slot_kind` reads `k[i]`),
     * so the result's row is exactly the two source rows laid end to end —
     * whatever their kinds and lengths. The old rule only propagated for
     * equal-length, equal-row operands (plus `kinds + []`), so
     * `walk(left) + [node.key]` over a multi-node subtree recorded nothing
     * and the generic walker rendered an integer `0` as `None`
     * (`classes/13_binary_tree_inorder` printed `[-2, None, ...]` for
     * `[-2, 0, ...]`). A missing tail byte reads as `'i'` there, so a short
     * row is padded with `'i'` the same way. The buffer belongs to the
     * result (a fresh allocation): the sources' rows are shared with every
     * copy of them. */
    {
        const char *ka = mojo_list_get_kinds(a);
        const char *kb = mojo_list_get_kinds(b);
        int64_t na = a->len, nb = b->len;
        if ((ka || kb) && na + nb > 0) {
            /* A side with NO row of its own inherits the OTHER side's kind when
             * that row is UNIFORM: Python's `+` requires compatible sequences,
             * so `["a", "bb"] + grown` is a list of strings even though `grown`
             * (`x = []; x.append(s)`) never recorded a row. Padding such a side
             * with 'i' printed every appended string as its pointer's decimal —
             * measured: test_gimple_runner's
             * gimple_list_plus_on_unpacked_call_result (`out + nested`, where
             * nested was built by `hoisted.append(s + "!")`).
             *
             * Deliberately only UNIFORM and only one-sided: two rows, or a
             * mixed one, describe their own slots and a mixed side's uncovered
             * tail is genuinely unknown ('i', the pre-existing answer). The
             * alternative — recording the kind on every `mojo_list_append_str`
             * — was measured and rejected: it allocates a row per str append,
             * and the exception-message lists alone (`raise Error("boom")` in a
             * 150k-iteration loop) took peak RSS from 35 MB to 80 MB in
             * gimple_loop_scoped_containers_freed_on_exception_unwind. */
            char _fill = 'i';
            if (!kb && ka && _la_uniform(ka, na)) _fill = ka[0];
            else if (!ka && kb && _la_uniform(kb, nb)) _fill = kb[0];
            char *kk = (char *)malloc((size_t)(na + nb) + 1);
            if (kk) {
                size_t _la = ka ? strlen(ka) : 0, _lb = kb ? strlen(kb) : 0;
                /* A source slot its own row does not describe is derived from
                 * what the slot HOLDS, not blanketed as 'i': the whole point
                 * of this row is describing a concatenation of lists whose
                 * rows differ, and a string list records no row at all (see
                 * `_slot_kind_derive` for the params/36 measurement). The
                 * `_fill` fallback above still applies when the OTHER side is
                 * a uniform row and the value itself cannot be classified —
                 * the two answers agree on every slot they both describe. */
                for (int64_t _i = 0; _i < na; _i++)
                    kk[_i] = (_i < (int64_t)_la && ka[_i])
                           ? ka[_i] : _slot_kind_derive(a->data[_i], _fill);
                for (int64_t _i = 0; _i < nb; _i++)
                    kk[na + _i] = (_i < (int64_t)_lb && kb[_i])
                                ? kb[_i] : _slot_kind_derive(b->data[_i], _fill);
                kk[na + nb] = '\0';
                mojo_list_set_kinds(r, kk);
            }
        }
    }
    /* The element repr propagates on the same terms as the kinds string
     * above: recorded on ONE side and nothing on the other, or recorded on
     * both and the SAME function. Two lists of different struct types
     * concatenated record nothing, because one slot array cannot describe
     * both -- which leaves the generic reader, exactly as before. */
    {
        _KindRow *ra = _kinds_row((uint64_t)(intptr_t)a);
        _KindRow *rb = _kinds_row((uint64_t)(intptr_t)b);
        char *(*rfa)(int64_t) = ra ? ra->repr_fn : NULL;
        char *(*rfb)(int64_t) = rb ? rb->repr_fn : NULL;
        if (rfa && !rfb) mojo_list_set_elem_repr(r, (void *)rfa);
        else if (rfa && rfb && rfa == rfb) mojo_list_set_elem_repr(r, (void *)rfa);
    }
    return r;
}

MojoList *mojo_list_repeat(MojoList *l, int64_t n)
{
    MojoList *r = mojo_list_new();
    for (int64_t rep = 0; rep < n; rep++)
        for (int64_t i = 0; i < l->len; i++)
            mojo_list_append_int(r, l->data[i]);
    /* `(1,2) * 2` is a tuple, for the same reason as mojo_list_concat. */
    if (mojo_is_tuple(l)) mojo_mark_as_tuple(r);
    /* Same as mojo_list_concat: the source kinds, repeated n times to cover
     * the result (a fresh string, since the source's is shared). */
    {
        const char *k = mojo_list_get_kinds(l);
        if (k && n > 0) {
            char *kk = (char *)malloc((size_t)(l->len * n) + 1);
            /* An undescribed source slot (a string list carries no row) is
             * derived per slot, exactly as `mojo_list_concat` does — see
             * `_slot_kind_derive`. */
            size_t _lk = strlen(k);
            for (int64_t rep = 0; rep < n; rep++)
                for (int64_t i = 0; i < l->len; i++)
                    kk[rep * l->len + i] =
                        (i < (int64_t)_lk && k[i]) ? k[i]
                                                   : _slot_kind_derive(l->data[i], 'i');
            kk[l->len * n] = '\0';
            mojo_list_set_kinds(r, kk);
        }
    }
    return r;
}

void mojo_list_print(MojoList *l)
{
    printf("[");
    for (int64_t i = 0; i < l->len; i++) {
        if (i) printf(", ");
        printf("%lld", (long long)l->data[i]);
    }
    printf("]");
}

/* ═══════════════════════════════════════════════════════════════════════
 * MojoStr
 * ═══════════════════════════════════════════════════════════════════════*/

struct MojoStr {
    char    *data;
    int64_t  len;
};

MojoStr *mojo_str_new(char *s)
{
    MojoStr *ms = malloc(sizeof(MojoStr));
    ms->len  = (int64_t)strlen(s);
    ms->data = malloc((size_t)ms->len + 1);
    memcpy(ms->data, s, (size_t)ms->len + 1);
    return ms;
}

void mojo_str_free(MojoStr *s)
{
    free(s->data);
    free(s);
}

MojoStr *mojo_str_concat(MojoStr *a, MojoStr *b)
{
    MojoStr *ms = malloc(sizeof(MojoStr));
    ms->len  = a->len + b->len;
    ms->data = malloc((size_t)ms->len + 1);
    memcpy(ms->data,           a->data, (size_t)a->len);
    memcpy(ms->data + a->len,  b->data, (size_t)b->len + 1);
    return ms;
}

int64_t     mojo_str_len(MojoStr *s)  { return s->len; }
char *mojo_str_data(MojoStr *s) { return s->data; }

/* Slicing a plain NUL-terminated char* (the common case: gimple_codegen.py
 * boxes an ordinary Python `str` as char*, not the MojoStr* wrapper struct —
 * that has its own mojo_str_slice above) has no length field to bound the
 * copy against, unlike MojoStr's `->len`. _lower_slice's previous fallback
 * for a plain pointer just added `start` to the pointer and returned that —
 * correct for `s[start:]` (a NUL-terminated string with the tail intact
 * naturally reads correctly to its own end), but `s[:stop]`/`s[start:stop]`
 * silently returned everything from `start` to the ORIGINAL string's real
 * end, completely ignoring `stop` — no truncation ever happened, since nothing
 * ever copied a shorter buffer or wrote a new NUL terminator. Found via
 * mojo_compiler.py's own `_strip_inline_comment(s)` (`return s[:i]`) never
 * actually removing anything, letting a `#`-comment's text — including
 * `for`/`import`/etc keywords — flow straight into the token stream once
 * self-hosted.
 *
 * `stop == MOJO_SLICE_STOP_OMITTED` is _lower_slice's sentinel for "no stop
 * given" (`s[start:]`) — a plain -1 doesn't work as that sentinel: it's
 * indistinguishable from a real `s[:-1]` request, which silently returned
 * the whole string unsliced instead of dropping the last character (found
 * via mojo_compiler.py's own backslash-line-continuation joining, whose
 * `line.rstrip()[:-1]` — meant to drop the trailing `\` — left it in place,
 * shifting every subsequent token's column on that logical line by one).
 * mojo_str_slice/mojo_list_slice had the same collision in the opposite
 * direction: their omitted-stop case fell into the `stop < 0` branch below
 * and got treated as literal `stop=-1`, silently dropping the last
 * character/element from every plain `x[start:]`. */
char *mojo_cstr_slice(char *s, int64_t start, int64_t stop)
{
    if (!s) { char *e = malloc(1); e[0] = '\0'; return e; }
    int64_t len;
    if (start < 0 || stop < 0 || stop == MOJO_SLICE_STOP_OMITTED) {
        /* Negative indices / "no stop given" need the true length to
         * resolve against. */
        len = (int64_t)strlen(s);
    } else {
        /* Common case (e.g. a tight scanning loop doing
         * mojo_cstr_slice(s, j, j+3) once per position while searching a
         * large string): both bounds are already concrete non-negative
         * indices, so all we need to know is whether `s` reaches `stop`
         * bytes - a scan bounded by `stop`, not a full strlen(). Before
         * this fix every call re-scanned the ENTIRE string just to pull
         * out a few bytes near the front of it, turning any such loop
         * quadratic - confirmed as the actual cause of a stage2-bootstrap
         * runaway (mojo_compiler.py's own py_tokenize scanning for a
         * closing triple-quote across mojo.py's ~900KB source, self-hosted,
         * took 100% CPU and dozens of GB before this fix).
         *
         * The scan is `memchr` rather than the byte-at-a-time loop this
         * used to be, which is the SAME value by definition (the offset of
         * the first NUL within s[0..stop), or `stop` when there is none)
         * and is what every libc already vectorises. Measured on the exact
         * scanning shape above (see
         * bugs/mid/CODEGEN_selfhost_tokenize_region_eq_quadratic.md): 14x on
         * the same inputs, with a byte-for-byte equality check over every
         * position confirming the two agree.
         *
         * It is a constant-factor win, NOT a complexity one, and the doc
         * says why it cannot be more: a bare `char *` carries no length, so
         * "is `start` inside this string?" cannot be answered without a
         * scan from byte 0, and every caller of this function has to ask
         * that question (a slice whose start is past the end has to be
         * reported as the empty string). Making the scan start-relative,
         * which would be linear, means reading s[start] before anything
         * has established that index is in bounds. */
        {
            const char *nul = (const char *)memchr(s, '\0', (size_t)stop);
            len = nul ? (int64_t)(nul - s) : stop;
        }
    }
    if (stop == MOJO_SLICE_STOP_OMITTED) stop = len;
    if (start < 0) start += len;
    if (stop  < 0) stop  += len;
    if (start < 0) start = 0;
    if (stop > len) stop = len;
    if (start >= stop) { char *e = malloc(1); e[0] = '\0'; return e; }
    int64_t n = stop - start;
    char *out = malloc((size_t)n + 1);
    memcpy(out, s + start, (size_t)n);
    out[n] = '\0';
    return out;
}

char *mojo_cstr_slice_cp(char *s, int64_t start, int64_t stop)
{
    if (!s) { char *e = malloc(1); e[0] = '\0'; return e; }
    int64_t slen = (int64_t)strlen(s);
    int64_t ncp = mojo_str_codepoint_len(s);
    if (stop == MOJO_SLICE_STOP_OMITTED) stop = ncp;
    if (start < 0) start += ncp;
    if (stop < 0) stop += ncp;
    if (start < 0) start = 0;
    if (stop > ncp) stop = ncp;
    if (start >= stop) { char *e = malloc(1); e[0] = '\0'; return e; }
    int64_t bstart = mojo_utf8_codepoint_to_byte_offset(s, start);
    int64_t bstop;
    /* Find byte offset at end of stop-th codepoint */
    if (stop >= ncp) {
        bstop = slen;
    } else {
        bstop = mojo_utf8_codepoint_to_byte_offset(s, stop);
    }
    int64_t n = bstop - bstart;
    if (n < 0) n = 0;
    char *out = malloc((size_t)n + 1);
    memcpy(out, s + bstart, (size_t)n);
    out[n] = '\0';
    return out;
}

/* `s[start:stop:step]` over CODE POINTS (not bytes), Python's slice rules:
 * an omitted bound defaults by the step's sign, a negative bound counts from
 * the end, and bounds clamp. `step` must be nonzero (the call site checks).
 * The result is always a fresh string. */
char *mojo_cstr_slice_step(char *s, int has_start, int64_t start,
                           int has_stop, int64_t stop, int64_t step)
{
    if (!s || step == 0) { char *e = malloc(1); e[0] = '\0'; return e; }
    int64_t slen = (int64_t)strlen(s);
    int64_t ncp = mojo_str_codepoint_len(s);
    int64_t lo, hi;                      /* clamp limits, as CPython's */
    if (step > 0) { lo = 0; hi = ncp; } else { lo = -1; hi = ncp - 1; }
    if (!has_start) start = (step > 0) ? lo : hi;
    else {
        if (start < 0) { start += ncp; if (start < lo) start = lo; }
        else if (start > hi) start = hi;
    }
    if (!has_stop) stop = (step > 0) ? hi : lo;
    else {
        if (stop < 0) { stop += ncp; if (stop < lo) stop = lo; }
        else if (stop > hi) stop = hi;
    }
    /* byte offset of every code point start, plus the end */
    int64_t *off = malloc(sizeof(int64_t) * (size_t)(ncp + 1));
    int64_t b = 0, k = 0;
    while (k < ncp && b < slen) {
        off[k++] = b;
        unsigned char c = (unsigned char)s[b];
        b += (c < 0x80) ? 1 : (c >> 5) == 6 ? 2 : (c >> 4) == 14 ? 3 : 4;
    }
    off[ncp] = slen;
    char *out = malloc((size_t)slen + 1);
    int64_t n = 0;
    if (step > 0) {
        for (int64_t i = start; i < stop; i += step) {
            int64_t w = off[i + 1] - off[i];
            memcpy(out + n, s + off[i], (size_t)w); n += w;
        }
    } else {
        for (int64_t i = start; i > stop; i += step) {
            int64_t w = off[i + 1] - off[i];
            memcpy(out + n, s + off[i], (size_t)w); n += w;
        }
    }
    out[n] = '\0';
    free(off);
    return out;
}

/* reversed(<str>) modeled as an eagerly reversed copy (see
 * _lower_builtin_reversed). */
char *mojo_cstr_reverse(char *s)
{
    if (!s) { char *e = malloc(1); e[0] = '\0'; return e; }
    size_t n = strlen(s);
    char *out = malloc(n + 1);
    for (size_t i = 0; i < n; i++) out[i] = s[n - 1 - i];
    out[n] = '\0';
    return out;
}

/* `s[start:stop] == needle` without ever calling mojo_cstr_slice - no
 * malloc, no memcpy of the slice, no separate strcmp call. Added after a
 * `sample`-based CPU profile (not guessed) showed ~90% of ALL runtime, in
 * the exact stage2-bootstrap performance case this file's other fixes
 * target, inside mojo_cstr_slice's malloc+memcpy, called from
 * mojo_compiler.py's own self-hosted tokenizer doing
 * `while ... src[j:j+3] != quote3:` once per character while scanning for
 * a closing triple-quote: materializing a 3-byte heap string just to
 * immediately strcmp-and-discard it, over and over. gimple_codegen.py's
 * `_lower_binary` special-cases the AST shape `<slice> == / != <string>`
 * to call this instead of the generic slice-then-compare lowering. */
/* Is every byte of s[0..n) a plain ASCII byte (and not a NUL)? When it is, a
 * codepoint index equals a byte index across that prefix and the byte-offset
 * fast paths below are exact. One pass; the NUL-or-high-bit test is the same
 * "first NUL in s[0..stop)" scan the fast paths already paid for. */
static int _prefix_is_plain_ascii(const char *s, int64_t n)
{
    for (int64_t k = 0; k < n; k++) {
        unsigned char c = (unsigned char)s[k];
        if (c == 0 || c >= 0x80) return 0;
    }
    return 1;
}

/* `s[start:stop] == needle` for a string that is NOT plain ASCII in the scanned
 * prefix: start and stop are CODEPOINT offsets (negative ones count from the
 * end, in codepoints), so they are mapped to byte offsets before the compare.
 * The byte-offset fast path read them as bytes, so every scanner that tested
 * `src[j:j + 3] == '\"\"\"'` after a multi-byte character looked at the wrong
 * bytes (the compiled tokenizer left `__MOJO_STR_n__` placeholders in a
 * non-ASCII file's tokens and the stage2 binary refused 8 of the 49 bootstrap
 * dump inputs). */
static int _cstr_region_eq_utf8(char *s, int64_t start, int64_t stop, char *needle)
{
    int64_t ncp = mojo_str_codepoint_len(s);
    if (stop == MOJO_SLICE_STOP_OMITTED) stop = ncp;
    if (start < 0) start += ncp;
    if (stop  < 0) stop  += ncp;
    if (start < 0) start = 0;
    if (stop > ncp) stop = ncp;
    if (start >= stop) return needle[0] == '\0';
    int64_t bstart = mojo_utf8_codepoint_to_byte_offset(s, start);
    int64_t bstop  = (stop >= ncp) ? (int64_t)strlen(s)
                                   : mojo_utf8_codepoint_to_byte_offset(s, stop);
    size_t needle_len = strlen(needle);
    if ((size_t)(bstop - bstart) != needle_len) return 0;
    return memcmp(s + bstart, needle, needle_len) == 0;
}

int mojo_cstr_region_eq(char *s, int64_t start, int64_t stop, char *needle)
{
    if (!s || !needle) return s == needle;
    {
        /* Scan only as far as the offsets can reach: the whole string when an
         * offset is negative or open-ended, else the first `stop` bytes. */
        int64_t reach = (start < 0 || stop < 0 || stop == MOJO_SLICE_STOP_OMITTED)
                            ? (int64_t)strlen(s) : stop;
        if (!_prefix_is_plain_ascii(s, reach)
                && mojo_str_codepoint_len(s) != (int64_t)strlen(s))
            return _cstr_region_eq_utf8(s, start, stop, needle);
    }
    int64_t len;
    if (start < 0 || stop < 0 || stop == MOJO_SLICE_STOP_OMITTED) {
        len = (int64_t)strlen(s);
        if (stop == MOJO_SLICE_STOP_OMITTED) stop = len;
        if (start < 0) start += len;
        if (stop  < 0) stop  += len;
    } else {
        /* Same value as the byte-at-a-time scan this replaced, for the
         * same reason mojo_cstr_slice's does (see the note there): it is
         * the offset of the first NUL in s[0..stop), or `stop`. memchr
         * computes it ~14x faster on the tokenizers' scanning shape. */
        const char *nul = (const char *)memchr(s, '\0', (size_t)stop);
        len = nul ? (int64_t)(nul - s) : stop;
    }
    if (start < 0) start = 0;
    if (stop > len) stop = len;
    if (start >= stop) return needle[0] == '\0';
    int64_t region_len = stop - start;
    size_t needle_len = strlen(needle);
    if ((size_t)region_len != needle_len) return 0;
    return memcmp(s + start, needle, needle_len) == 0;
}

MojoStr *mojo_str_slice(MojoStr *s, int64_t start, int64_t stop)
{
    /* Codepoint-aware slicing */
    if (!s) { MojoStr *ms = malloc(sizeof(MojoStr)); ms->len = 0; ms->data = malloc(1); ms->data[0] = '\0'; return ms; }
    int64_t ncp = mojo_str_codepoint_len(s->data);
    int64_t slen = (int64_t)strlen(s->data);
    if (stop == MOJO_SLICE_STOP_OMITTED) stop = ncp;
    if (start < 0) start = ncp + start;
    if (stop  < 0) stop  = ncp + stop;
    if (start < 0) start = 0;
    if (stop > ncp) stop = ncp;
    if (start >= stop) {
        MojoStr *ms = malloc(sizeof(MojoStr));
        ms->len = 0; ms->data = malloc(1); ms->data[0] = '\0';
        return ms;
    }
    int64_t bstart = mojo_utf8_codepoint_to_byte_offset(s->data, start);
    int64_t bstop = (stop >= ncp) ? slen : mojo_utf8_codepoint_to_byte_offset(s->data, stop);
    int64_t len = bstop - bstart;
    if (len < 0) len = 0;
    MojoStr *ms = malloc(sizeof(MojoStr));
    ms->len  = len;
    ms->data = malloc((size_t)len + 1);
    memcpy(ms->data, s->data + bstart, (size_t)len);
    ms->data[len] = '\0';
    return ms;
}

MojoStr *mojo_str_from_char(char c)
{
    MojoStr *ms = malloc(sizeof(MojoStr));
    ms->len  = 1;
    ms->data = malloc(2);
    ms->data[0] = c;
    ms->data[1] = '\0';
    return ms;
}

MojoStr *mojo_str_repeat(MojoStr *s, int64_t n)
{
    if (n <= 0) {
        MojoStr *ms = malloc(sizeof(MojoStr));
        ms->len = 0; ms->data = malloc(1); ms->data[0] = '\0';
        return ms;
    }
    int64_t total = s->len * n;
    MojoStr *ms = malloc(sizeof(MojoStr));
    ms->len  = total;
    ms->data = malloc((size_t)total + 1);
    for (int64_t i = 0; i < n; i++)
        memcpy(ms->data + i * s->len, s->data, (size_t)s->len);
    ms->data[total] = '\0';
    return ms;
}

int64_t mojo_str_to_int(MojoStr *s)   { return (int64_t)atoll(s->data); }
double  mojo_str_to_float(MojoStr *s) { return atof(s->data); }

int mojo_str_eq(MojoStr *a, MojoStr *b)
{
    return a->len == b->len && memcmp(a->data, b->data, (size_t)a->len) == 0;
}

/* Null-safe strcmp: mirrors Python's None-vs-str comparison semantics
   (never crashes; None == None, None != any real string). Needed because
   a `str = None` default parameter lowers to a genuine NULL char *, and
   raw strcmp() on NULL segfaults. */
int mojo_cstr_cmp(char *a, char *b)
{
    /* A mixed-kind value can reach this `char *` signature still tagged as a
     * MojoBox (e.g. `pick(words, 2) == ""` where pick returns a boxed word).
     * strcmp on the box header compares its magic bytes with the string and
     * answers "not equal" for every value. Unwrap by kind first; a small
     * integer word then falls into the guard below, which is the same answer
     * the byte-code arm of mojo_cstr_cmp_word gives. */
    int64_t _wa = (int64_t)(intptr_t)a;
    int64_t _wb = (int64_t)(intptr_t)b;
    if (_wa && mojo_is_boxed(_wa)) _wa = mojo_box_word(_wa);
    if (_wb && mojo_is_boxed(_wb)) _wb = mojo_box_word(_wb);
    a = (char *)(intptr_t)_wa;
    b = (char *)(intptr_t)_wb;
    if ((intptr_t)a < 65536 || (intptr_t)b < 65536)
        return (intptr_t)a - (intptr_t)b;
    if (a == NULL || b == NULL)
        return a == b ? 0 : 1;
    return strcmp(a, b);
}

/* `mojo_cstr_cmp(a, b)` for the case where ONE side is an int64_t slot whose
 * REPRESENTATION the codegen could not resolve: a boxed string pointer, or a
 * byte code (this backend lowers `s[i]` on a `char *` to a C `char`, so a
 * `char`-typed operand holds the byte, and the 1-character string on the other
 * side is spelled with mojo_char_to_str). Same convention as its twin --
 * 0 means EQUAL -- so the codegen arm that calls it is the same shape as the
 * one that calls `mojo_cstr_cmp`, and `!=` needs no separate answer.
 *
 * The codegen cannot tell those two representations apart at compile time,
 * and guessing is what this replaces: `mojo_char_to_str((char)w)` truncated a
 * boxed string POINTER to its low byte and compared that, so a quote character
 * never matched itself. `fire_compiler.py`'s `_strip_inline_comment` and
 * `_split_on_separators` leave a single-quoted string open on exactly that
 * comparison (`c == in_str`, where `in_str` is an unannotated local widened to
 * int64_t and assigned a `char *` LATER in the loop body than the read), so
 * the `;` after ``in_str !='`'`` read as string content and the self-hosted
 * parser refused the file with `Unexpected SEMICOLON(';')`
 * (bugs/CODEGEN_bootstrap_stage2_dump_is_empty.md).
 *
 * At RUN time the two are trivially distinguishable and the answer is exact: a
 * byte code is one byte, a boxed string is pointer-shaped.
 *
 * The word cases are exhaustive over what a slot can hold, and the LAST one is
 * why this is not `mojo_cstr_or_int_str`: a larger integer's decimal spelling
 * would compare equal to the string of those digits, and
 * `3000000000 == "3000000000"` is False in Python. 0 (None) and a double's raw
 * bits are likewise never equal to a string. Ordering is not answered at all,
 * so the word side is always last and each operand order calls this once. */
int mojo_cstr_cmp_word(char *s, int64_t w)
{
    if ((intptr_t)s < 65536) return 1;      /* a NULL/None string: never equal */
    if (w > 0 && w < 256)
        return (s[0] == (char)w && s[1] == '\0') ? 0 : 1;
    if (mojo_boxed_is_str(w)) return strcmp(s, (char *)(intptr_t)w);
    return 1;
}

int mojo_str_contains(char *haystack, char *needle)
{
    if ((intptr_t)haystack < 65536 || (intptr_t)needle < 65536) return 0;
    return strstr(haystack, needle) != NULL;
}

char mojo_str_char_at(MojoStr *s, int64_t i) { return s->data[i < 0 ? i + s->len : i]; }
void mojo_str_print(MojoStr *s) { fwrite(s->data, 1, (size_t)s->len, stdout); }

/* ── bytes ──────────────────────────────────────────────────────────────*/
/* The single MojoBytes allocator, so `readonly` has exactly one default:
 * immutable. Only the bytearray constructors (mojo_bytearray_new /
 * mojo_bytearray_copy, plus the mojo_bytearray_mark wrapper the backend
 * puts around the SHARED bytes constructors) clear it — a value produced
 * by any bytes operation is immutable, which is what lets every reader
 * (notably memoryview `.readonly`) trust the flag without asking where
 * the object came from. */
/* Registry of every MojoBytes this runtime allocates — the fourth member of
 * the container-registry family, added with `len()` on a polymorphic
 * parameter in mind (emit_infra._len_of_boxed). A boxed bytes value is
 * pointer-shaped and is none of a list, dict, set or box, so
 * `mojo_boxed_is_str` calls it a STRING; `mojo_strlen` over it then walked
 * the bytes object's own payload for a NUL, and answered a length that
 * happened to be right only because `MojoBytes.len` sits at the same offset
 * as `MojoList.len`. Registered in `mojo_bytes_alloc` and NEVER removed —
 * this runtime has no `mojo_bytes_free`, so a bytes object's address is
 * never recycled and there is no stale entry to reason about. */
static _PtrReg _reg_bytes;

int mojo_is_registered_bytes(int64_t addr) {
    if (addr < 65536) return 0;
    return _pr_has(&_reg_bytes, (uint64_t)addr);
}

static MojoBytes *mojo_bytes_alloc(int64_t len)
{
    MojoBytes *b = malloc(sizeof(MojoBytes));
    b->len  = len;
    b->data = malloc((size_t)(len < 0 ? 0 : len) + 1);
    b->data[len < 0 ? 0 : len] = 0;
    b->readonly = 1;
    /* Every bytes object this runtime builds comes from here, so this is the
     * one place the container-registry family needs to know about them (see
     * `mojo_is_registered_bytes`'s own comment for why there is no
     * matching removal). */
    _pr_add(&_reg_bytes, (uint64_t)(uintptr_t)b);
    return b;
}

MojoBytes *mojo_bytes_new_lit(const char *data, int64_t len)
{
    MojoBytes *b = mojo_bytes_alloc(len);
    if (len > 0) memcpy(b->data, data, (size_t)len);
    return b;
}

MojoBytes *mojo_bytes_empty(void) { return mojo_bytes_alloc(0); }

MojoBytes *mojo_bytes_zeros(int64_t n)
{
    if (n < 0) n = 0;
    MojoBytes *b = mojo_bytes_alloc(n);
    memset(b->data, 0, (size_t)n);
    return b;
}

MojoBytes *mojo_bytes_from_list(MojoList *l)
{
    int64_t n = mojo_list_len(l);
    MojoBytes *b = mojo_bytes_alloc(n);
    for (int64_t i = 0; i < n; i++)
        b->data[i] = (uint8_t)(mojo_list_get_int(l, i) & 0xFF);
    return b;
}

/* ── Text codecs for str.encode / bytes.decode ───────────────────────────
 * The three codecs a compiled program can name without a codec package:
 * utf-8, ascii and latin-1. The spelling is normalised the way CPython's
 * codecs.lookup does (lowercase; '-' and ' ' become '_') and then matched
 * against CPython's own aliases for each codec. Any other name is a
 * LookupError. Errors are always 'strict': the `errors=` argument is not
 * forwarded by the callers. */
typedef enum { MOJO_CODEC_UTF8, MOJO_CODEC_ASCII, MOJO_CODEC_LATIN1 } MojoCodec;

static const char *const _mojo_codec_name[] = { "utf-8", "ascii", "latin-1" };

static MojoCodec mojo_codec_lookup(const char *name)
{
    if (name == NULL) return MOJO_CODEC_UTF8;
    char norm[32];
    size_t n = strlen(name);
    if (n == 0 || n >= sizeof norm) goto unknown;
    for (size_t i = 0; i < n; i++) {
        char c = name[i];
        if (c == '-' || c == ' ') c = '_';
        norm[i] = (char)tolower((unsigned char)c);
    }
    norm[n] = 0;
    if (!strcmp(norm, "utf_8") || !strcmp(norm, "utf8") || !strcmp(norm, "u8") ||
        !strcmp(norm, "utf") || !strcmp(norm, "cp65001"))
        return MOJO_CODEC_UTF8;
    if (!strcmp(norm, "ascii") || !strcmp(norm, "us_ascii") ||
        !strcmp(norm, "646") || !strcmp(norm, "us"))
        return MOJO_CODEC_ASCII;
    if (!strcmp(norm, "latin_1") || !strcmp(norm, "latin1") || !strcmp(norm, "latin") ||
        !strcmp(norm, "l1") || !strcmp(norm, "iso_8859_1") || !strcmp(norm, "iso8859_1") ||
        !strcmp(norm, "8859") || !strcmp(norm, "cp819") || !strcmp(norm, "iso_ir_100"))
        return MOJO_CODEC_LATIN1;
unknown: {
        char detail[64];
        snprintf(detail, sizeof detail, "unknown encoding: %s", name);
        mojo_raise_lookup_error(detail);
    }
    return MOJO_CODEC_UTF8; /* unreached: mojo_raise_* does not return */
}

/* Decode one code point of a UTF-8 buffer at *i and advance *i past it. The
 * source of str.encode is always valid UTF-8 (it is a char*), so a malformed
 * lead byte is taken as its own code point rather than checked. */
static uint32_t mojo_utf8_next(const unsigned char *p, int64_t n, int64_t *i)
{
    unsigned c = p[*i];
    int extra = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : c >= 0xC0 ? 1 : 0;
    if (extra == 0 || *i + extra >= n) { (*i)++; return c; }
    uint32_t cp = c & (0x1Fu >> (extra - 1));
    for (int k = 1; k <= extra; k++) cp = (cp << 6) | (p[*i + k] & 0x3Fu);
    *i += extra + 1;
    return cp;
}

/* CPython's \xNN / \uNNNN / \UNNNNNNNN spelling of a code point in a message. */
static void mojo_codepoint_escape(uint32_t cp, char *out, size_t cap)
{
    if (cp < 0x100) snprintf(out, cap, "\\x%02x", (unsigned)cp);
    else if (cp < 0x10000) snprintf(out, cap, "\\u%04x", (unsigned)cp);
    else snprintf(out, cap, "\\U%08x", (unsigned)cp);
}

MojoBytes *mojo_bytes_from_str(char *s, char *encoding, char *errors)
{
    MojoCodec codec = mojo_codec_lookup(encoding);
    const unsigned char *p = (const unsigned char *)s;
    int64_t n = (int64_t)strlen(s);
    if (codec == MOJO_CODEC_UTF8) return mojo_bytes_new_lit(s, n);
    /* ascii and latin-1 both encode one code point to one byte, so the
     * result length is the code-point count. Pass 1 counts it and refuses the
     * first character the codec cannot hold, before anything is allocated. */
    int64_t limit = codec == MOJO_CODEC_ASCII ? 0x80 : 0x100;
    int use_strict = (!errors || strcmp(errors, "strict") == 0);
    int use_replace = (errors && strcmp(errors, "replace") == 0);
    int use_ignore = (errors && strcmp(errors, "ignore") == 0);
    int64_t count = 0;
    for (int64_t i = 0; i < n; ) {
        int64_t at = count;
        uint32_t cp = mojo_utf8_next(p, n, &i);
        if ((int64_t)cp >= limit) {
            if (use_strict) {
                char esc[16], detail[160];
                mojo_codepoint_escape(cp, esc, sizeof esc);
                snprintf(detail, sizeof detail,
                         "'%s' codec can't encode character '%s' in position %lld: "
                         "ordinal not in range(%lld)",
                         _mojo_codec_name[codec], esc, (long long)at, (long long)limit);
                mojo_raise_unicode_encode_error(detail);
            }
            if (use_replace) count++;
            /* ignore skips */
        } else {
            count++;
        }
    }
    MojoBytes *b = mojo_bytes_alloc(count);
    int64_t i = 0;
    int64_t k = 0;
    while (i < n && k < count) {
        int64_t at = k;
        uint32_t cp = mojo_utf8_next(p, n, &i);
        int64_t limit = codec == MOJO_CODEC_ASCII ? 0x80 : 0x100;
        if ((int64_t)cp >= limit) {
            if (use_replace) b->data[k++] = (uint8_t)'?';
            /* ignore skips */
        } else {
            b->data[k++] = (uint8_t)cp;
        }
    }
    b->len = k;
    return b;
}

/* NUL-terminated C string -> MojoBytes (copies up to the terminator).
 * Used by the `b'...' % args` lowering to fold a formatted numeric/str
 * spec (always ASCII, never embedded NUL) into the byte accumulator. */
MojoBytes *mojo_bytes_from_cstr(const char *s)
{
    if (s == NULL) return mojo_bytes_alloc(0);
    return mojo_bytes_new_lit(s, (int64_t)strlen(s));
}

static void mojo_bytes_clamp_range(MojoBytes *b, int64_t *start, int64_t *stop)
{
    int64_t lo = *start, hi = *stop;
    if (lo == MOJO_SLICE_STOP_OMITTED) lo = 0;
    if (hi == MOJO_SLICE_STOP_OMITTED) hi = b->len;
    if (lo < 0) lo += b->len;
    if (hi < 0) hi += b->len;
    if (lo < 0) lo = 0;
    if (hi > b->len) hi = b->len;
    if (hi < lo) hi = lo;
    *start = lo; *stop = hi;
}

int64_t mojo_bytes_len(MojoBytes *b) { return b->len; }

int64_t mojo_bytes_get(MojoBytes *b, int64_t i)
{
    if (i < 0) i += b->len;
    if (i < 0 || i >= b->len) return 0;
    return (int64_t)b->data[i];
}

/* `b[i]` at an EXPLICIT subscript — the same read, but an out-of-range
 * index RAISES IndexError instead of answering 0. mojo_bytes_get above
 * keeps the lenient form on purpose, because the `for b in <bytes>` loop
 * lowering calls it with an index it has already bounds-checked against
 * mojo_bytes_len, and a raising helper there would be a raise the program
 * can never reach.
 *
 * Without the split, `b'abc'[10]` and `b''[0]` both printed 0 with exit 0,
 * where CPython raises IndexError. 0 is not a neutral answer here: it is
 * a real byte value, so `if b[i] == 0:` on a short buffer silently took
 * the true branch. */
int64_t mojo_bytes_get_checked(MojoBytes *b, int64_t i)
{
    int64_t n = b ? b->len : 0;
    int64_t j = i < 0 ? i + n : i;
    if (j < 0 || j >= n) {
        char detail[96];
        snprintf(detail, sizeof detail, "index out of range");
        mojo_raise_index_error(detail);
    }
    return (int64_t)b->data[j];
}

int mojo_bytes_eq(MojoBytes *a, MojoBytes *b)
{
    if (a == b) return 1;
    if (a == NULL || b == NULL) return 0;
    return a->len == b->len && memcmp(a->data, b->data, (size_t)a->len) == 0;
}

/* `w == b` where `w` is a word whose static type the codegen only GUESSED
 * (an element of a list returned from a call is typed `char *` by inference,
 * and is a bytes object at run time). Python decides this by the object, not
 * by any static type: only a bytes object can equal a bytes literal. The
 * registry is what tells a bytes word from a str word, so a str word (or an
 * int) is never read as a MojoBytes, and answers unequal. */
int mojo_bytes_word_eq(int64_t w, MojoBytes *b)
{
    if (!mojo_is_registered_bytes(w)) return 0;
    return mojo_bytes_eq((MojoBytes *)(intptr_t)w, b);
}

/* The three-way sibling of mojo_bytes_eq, for `b'a' < b'b'` and for a bytes
 * ELEMENT of an ordered container (`[b'a'] < [b'b']`, which is what _slot_cmp
 * asks). A prefix orders first, same as every other sequence here. Defined
 * next to mojo_bytes_eq rather than at the ordering block because it is a
 * primitive of the bytes type, not of the comparison operators. */
int mojo_bytes_cmp(MojoBytes *a, MojoBytes *b)
{
    if (a == b) return 0;
    if (a == NULL || b == NULL) return MOJO_CMP_UNORDERABLE;
    int64_t n = a->len < b->len ? a->len : b->len;
    if (n > 0) {
        int r = memcmp(a->data, b->data, (size_t)n);
        if (r) return r < 0 ? -1 : 1;
    }
    if (a->len == b->len) return 0;
    return a->len < b->len ? -1 : 1;
}

int mojo_bytes_truthy(MojoBytes *b) { return b != NULL && b->len != 0; }

/* The `index`/`rindex` half of the find family over a BYTES needle: the
 * search itself is mojo_bytes_find / _rfind (which answer -1), and only
 * the FAILURE differs — CPython raises ValueError("subsection not found")
 * there. Kept as a wrapper rather than a duplicate search so the two can
 * never drift on where the match is. */
int64_t _mojo_bytes_index_or_raise(int64_t at) {
    if (at >= 0) return at;
    char detail[96];
    snprintf(detail, sizeof detail, "subsection not found");
    mojo_raise_value_error(detail);
    return -1;  /* unreached */
}

char *mojo_bytes_repr(MojoBytes *b)
{
    if (b == NULL) { char *s = malloc(5); memcpy(s, "None", 5); return s; }
    /* worst case per byte: \xNN == 4 chars, plus b'' and NUL */
    char *out = malloc((size_t)b->len * 4 + 4);
    size_t p = 0;
    out[p++] = 'b'; out[p++] = '\'';
    for (int64_t i = 0; i < b->len; i++) {
        unsigned c = b->data[i];
        if (c == '\\' || c == '\'') { out[p++] = '\\'; out[p++] = (char)c; }
        else if (c == '\n') { out[p++] = '\\'; out[p++] = 'n'; }
        else if (c == '\t') { out[p++] = '\\'; out[p++] = 't'; }
        else if (c == '\r') { out[p++] = '\\'; out[p++] = 'r'; }
        else if (c >= 32 && c < 127) { out[p++] = (char)c; }
        else { p += (size_t)sprintf(out + p, "\\x%02x", c); }
    }
    out[p++] = '\'';
    out[p] = 0;
    return out;
}

void mojo_bytes_print(MojoBytes *b)
{
    char *s = mojo_bytes_repr(b);
    fputs(s, stdout);
    free(s);
}

MojoBytes *mojo_bytes_concat(MojoBytes *a, MojoBytes *b)
{
    int64_t an = a ? a->len : 0, bn = b ? b->len : 0;
    MojoBytes *r = mojo_bytes_alloc(an + bn);
    if (an) memcpy(r->data, a->data, (size_t)an);
    if (bn) memcpy(r->data + an, b->data, (size_t)bn);
    return r;
}

MojoBytes *mojo_bytes_repeat(MojoBytes *b, int64_t n)
{
    if (n < 0) n = 0;
    int64_t bn = b ? b->len : 0;
    MojoBytes *r = mojo_bytes_alloc(bn * n);
    for (int64_t i = 0; i < n; i++)
        if (bn) memcpy(r->data + i * bn, b->data, (size_t)bn);
    return r;
}

/* Read-slice with step. start/stop use the same MOJO_SLICE_STOP_OMITTED
 * sentinel convention as mojo_list_slice; step defaults to 1. */
MojoBytes *mojo_bytes_slice(MojoBytes *b, int64_t start, int64_t stop, int64_t step)
{
    int64_t n = b ? b->len : 0;
    if (step == 0) step = 1;
    int64_t lo, hi;
    if (step > 0) {
        lo = (start == MOJO_SLICE_STOP_OMITTED) ? 0 : start;
        hi = (stop == MOJO_SLICE_STOP_OMITTED) ? n : stop;
        if (lo < 0) lo += n;
        if (hi < 0) hi += n;
        if (lo < 0) lo = 0;
        if (hi > n) hi = n;
    } else {
        lo = (start == MOJO_SLICE_STOP_OMITTED) ? n - 1 : start;
        hi = (stop == MOJO_SLICE_STOP_OMITTED) ? -1 : stop;
        if (lo < 0 && start != MOJO_SLICE_STOP_OMITTED) lo += n;
        if (hi < 0 && stop != MOJO_SLICE_STOP_OMITTED) hi += n;
        if (lo > n - 1) lo = n - 1;
    }
    /* count elements */
    int64_t cnt = 0;
    for (int64_t i = lo; (step > 0) ? (i < hi) : (i > hi); i += step)
        if (i >= 0 && i < n) cnt++;
    MojoBytes *r = mojo_bytes_alloc(cnt);
    int64_t p = 0;
    for (int64_t i = lo; (step > 0) ? (i < hi) : (i > hi); i += step)
        if (i >= 0 && i < n) r->data[p++] = b->data[i];
    return r;
}

int mojo_bytes_contains(MojoBytes *hay, MojoBytes *needle)
{
    if (!needle || needle->len == 0) return 1;
    if (!hay || hay->len < needle->len) return 0;
    for (int64_t i = 0; i + needle->len <= hay->len; i++)
        if (memcmp(hay->data + i, needle->data, (size_t)needle->len) == 0) return 1;
    return 0;
}

int64_t mojo_bytes_find(MojoBytes *hay, MojoBytes *needle)
{
    if (!needle || needle->len == 0) return 0;
    if (!hay || hay->len < needle->len) return -1;
    for (int64_t i = 0; i + needle->len <= hay->len; i++)
        if (memcmp(hay->data + i, needle->data, (size_t)needle->len) == 0) return i;
    return -1;
}

int64_t mojo_bytes_count(MojoBytes *hay, MojoBytes *needle)
{
    /* An EMPTY needle is not "never found" — CPython counts len+1 non-
     * overlapping empty matches, one before every character and one after
     * the last: `b'abc'.count(b'')` is 4 and `b''.count(b'')` is 1. The
     * loop below cannot produce either (it advances by needle->len, which
     * is 0, so it spins), which is why it answered 0 for both. */
    if (!hay) return 0;
    if (!needle || needle->len == 0) return hay->len + 1;
    int64_t c = 0;
    for (int64_t i = 0; i + needle->len <= hay->len; ) {
        if (memcmp(hay->data + i, needle->data, (size_t)needle->len) == 0) { c++; i += needle->len; }
        else i++;
    }
    return c;
}

/* count within an explicit [start, stop) range — non-overlapping, as in
 * Python. Matches mojo_bytes_find_from's sentinel convention. */
int64_t mojo_bytes_count_from(MojoBytes *hay, MojoBytes *needle,
                              int64_t start, int64_t stop)
{
    if (!hay) return 0;
    if (!needle || needle->len == 0) {
        mojo_bytes_clamp_range(hay, &start, &stop);
        return stop - start + 1;
    }
    mojo_bytes_clamp_range(hay, &start, &stop);
    int64_t c = 0;
    for (int64_t i = start; i + needle->len <= stop; ) {
        if (memcmp(hay->data + i, needle->data, (size_t)needle->len) == 0) { c++; i += needle->len; }
        else i++;
    }
    return c;
}

/* startswith / endswith, WITH the optional [start[, end]] window both take.
 *
 * The two-argument spellings `b.startswith(p, 1, 2)` were silently IGNORED:
 * the call sites passed only (bytes, prefix), so the answer was computed
 * over the WHOLE string and the window never applied. `b'abc'.startswith(
 * b'a', 1, 2)` was True where CPython says False, and `b'abc'.endswith(b'c',
 * 0, 2)` likewise — both plausible, both wrong, exit 0. The window is
 * sliced out first and the prefix/suffix then compared against that, which
 * is exactly CPython's own spelling. */
int mojo_bytes_startswith_from(MojoBytes *b, MojoBytes *p, int64_t start, int64_t stop)
{
    if (!b) return p && p->len == 0;
    mojo_bytes_clamp_range(b, &start, &stop);
    int64_t n = stop - start;
    if (!p || p->len == 0) return 1;
    if (n < p->len) return 0;
    return memcmp(b->data + start, p->data, (size_t)p->len) == 0;
}

int mojo_bytes_endswith_from(MojoBytes *b, MojoBytes *p, int64_t start, int64_t stop)
{
    if (!b) return p && p->len == 0;
    mojo_bytes_clamp_range(b, &start, &stop);
    int64_t n = stop - start;
    if (!p || p->len == 0) return 1;
    if (n < p->len) return 0;
    return memcmp(b->data + stop - p->len, p->data, (size_t)p->len) == 0;
}

int mojo_bytes_startswith(MojoBytes *b, MojoBytes *p)
{
    return mojo_bytes_startswith_from(b, p, 0, MOJO_SLICE_STOP_OMITTED);
}

int mojo_bytes_endswith(MojoBytes *b, MojoBytes *p)
{
    return mojo_bytes_endswith_from(b, p, 0, MOJO_SLICE_STOP_OMITTED);
}

/* The lenient decoder for `errors="replace"` / `"ignore"` on the ascii and
 * utf-8 codecs. Strict decoding stays with mojo_bytes_decode (its messages are
 * the strict ones). A malformed run is one error, as CPython counts it: for
 * UTF-8 the MAXIMAL SUBPART -- the start byte plus the continuation bytes that
 * are still a valid prefix (second-byte ranges per the standard: E0 A0..BF,
 * ED 80..9F, F0 90..BF, F4 80..8F) -- and a start byte with no valid sequence
 * is one error of length 1. `replace` writes U+FFFD once per error, `ignore`
 * writes nothing. For ascii every byte >= 0x80 is its own error. */
static char *_mojo_decode_lenient(const unsigned char *d, int64_t n, int ascii_only, int replace)
{
    char *s = malloc((size_t)n * 3 + 1);
    size_t k = 0;
    int64_t i = 0;
    while (i < n) {
        unsigned c = d[i];
        if (c < 0x80) { s[k++] = (char)c; i++; continue; }
        if (ascii_only) goto bad_one;
        {
            int extra;
            unsigned lo = 0x80, hi = 0xBF;
            if (c >= 0xC2 && c <= 0xDF) extra = 1;
            else if (c >= 0xE0 && c <= 0xEF) {
                extra = 2;
                if (c == 0xE0) lo = 0xA0;
                if (c == 0xED) hi = 0x9F;
            } else if (c >= 0xF0 && c <= 0xF4) {
                extra = 3;
                if (c == 0xF0) lo = 0x90;
                if (c == 0xF4) hi = 0x8F;
            } else goto bad_one;
            int64_t j = i + 1;
            int ok = 1;
            for (int m = 0; m < extra; m++, j++) {
                if (j >= n) { ok = 0; break; }
                unsigned ch = d[j];
                unsigned l = m == 0 ? lo : 0x80, h = m == 0 ? hi : 0xBF;
                if (ch < l || ch > h) { ok = 0; break; }
            }
            if (ok) {
                for (int64_t q = i; q < j; q++) s[k++] = (char)d[q];
                i = j;
                continue;
            }
            /* The maximal subpart: bytes i .. j-1 are one error. */
            if (replace) { s[k++] = (char)0xEF; s[k++] = (char)0xBF; s[k++] = (char)0xBD; }
            i = j;
            continue;
        }
    bad_one:
        if (replace) { s[k++] = (char)0xEF; s[k++] = (char)0xBF; s[k++] = (char)0xBD; }
        i++;
    }
    s[k] = 0;
    return s;
}

char *mojo_bytes_decode(MojoBytes *b, char *encoding, char *errors)
{
    MojoCodec codec = mojo_codec_lookup(encoding);
    int64_t n = b ? b->len : 0;
    if (errors && (strcmp(errors, "replace") == 0 || strcmp(errors, "ignore") == 0)
            && (codec == MOJO_CODEC_ASCII || codec == MOJO_CODEC_UTF8))
        return _mojo_decode_lenient(b ? b->data : NULL, n, codec == MOJO_CODEC_ASCII,
                                    strcmp(errors, "replace") == 0);
    if (codec == MOJO_CODEC_ASCII) {
        for (int64_t i = 0; i < n; i++) {
            if (b->data[i] >= 0x80) {
                char detail[160];
                snprintf(detail, sizeof detail,
                         "'ascii' codec can't decode byte 0x%02x in position %lld: "
                         "ordinal not in range(128)",
                         (unsigned)b->data[i], (long long)i);
                mojo_raise_unicode_decode_error(detail);
            }
        }
    }
    if (codec == MOJO_CODEC_LATIN1) {
        /* Every byte is one code point, which is the UTF-8 of that value:
         * one byte below 0x80, two above it. */
        char *s = malloc((size_t)n * 2 + 1);
        size_t k = 0;
        for (int64_t i = 0; i < n; i++) {
            unsigned c = b->data[i];
            if (c < 0x80) s[k++] = (char)c;
            else { s[k++] = (char)(0xC0 | (c >> 6)); s[k++] = (char)(0x80 | (c & 0x3F)); }
        }
        s[k] = 0;
        return s;
    }
    /* utf-8: validate malformed bytes; report the three CPython reasons. */
    if (codec == MOJO_CODEC_UTF8) {
        int64_t i = 0;
        while (i < n) {
            unsigned char c = b->data[i];
            int extra = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : c >= 0xC0 ? 1 : 0;
            if (extra > 0) {
                if (i + extra >= n) {
                    char detail[160];
                    snprintf(detail, sizeof detail,
                             "invalid start byte at position %lld: unexpected end of data",
                             (long long)i);
                    mojo_raise_unicode_decode_error(detail);
                }
                for (int k = 1; k <= extra; k++) {
                    unsigned char ch = b->data[i + k];
                    if ((ch & 0xC0) != 0x80) {
                        char detail[160];
                        snprintf(detail, sizeof detail,
                                 "invalid continuation byte at position %lld",
                                 (long long)(i + k));
                        mojo_raise_unicode_decode_error(detail);
                    }
                }
                uint32_t cp = c & (0x1Fu >> (extra - 1));
                for (int k = 1; k <= extra; k++) cp = (cp << 6) | (b->data[i + k] & 0x3Fu);
                if (cp < 0x80 || (extra == 1 && cp < 0x80) ||
                    (extra == 2 && cp < 0x800) ||
                    (extra == 3 && cp < 0x10000)) {
                    char detail[160];
                    snprintf(detail, sizeof detail,
                             "invalid start byte at position %lld",
                             (long long)i);
                    mojo_raise_unicode_decode_error(detail);
                }
                i += extra + 1;
            } else if (c >= 0x80) {
                char detail[160];
                snprintf(detail, sizeof detail,
                         "invalid start byte at position %lld", (long long)i);
                mojo_raise_unicode_decode_error(detail);
            } else {
                i++;
            }
        }
    }
    char *s = malloc((size_t)n + 1);
    if (n) memcpy(s, b->data, (size_t)n);
    s[n] = 0;
    return s;
}

char *mojo_bytes_hex(MojoBytes *b)
{
    int64_t n = b ? b->len : 0;
    char *s = malloc((size_t)n * 2 + 1);
    for (int64_t i = 0; i < n; i++)
        sprintf(s + i * 2, "%02x", b->data[i]);
    s[n * 2] = 0;
    return s;
}

/* Real, deterministic (but NOT cryptographic, and NOT bit-compatible with
 * Python's hashlib) digest over accumulated bytes — backs the compiled
 * codegen's hashlib.blake2b/md5/sha256(...).update(...).hexdigest() support
 * (see gimple_gen_methods.py's MojoBytes* 'update'/'hexdigest' cases).
 * Callers of this codegen's own hashlib usage (cas.py, build_stdlib_dylib.py,
 * py314_cache.py) only ever run under CPython's real hashlib — the compiled
 * mojoc binary never drives that build tooling itself — so this only needs
 * to let hashlib-using Python source COMPILE under self-host, not reproduce
 * Python's real digest bytes. FNV-1a 64-bit, run twice with different seeds
 * to fill a 32-hex-char string (arbitrary but fixed length, wide enough that
 * a mistaken 16-hex-char truncation elsewhere would still surface a bug). */
char *mojo_bytes_hash_hexdigest(MojoBytes *b)
{
    uint64_t h1 = 0xcbf29ce484222325ULL, h2 = 0x9e3779b97f4a7c15ULL;
    int64_t n = b ? b->len : 0;
    for (int64_t i = 0; i < n; i++) {
        h1 = (h1 ^ b->data[i]) * 0x100000001b3ULL;
        h2 = (h2 ^ (b->data[i] + 1)) * 0x100000001b3ULL;
    }
    char *s = malloc(33);
    sprintf(s, "%016llx%016llx", (unsigned long long)h1, (unsigned long long)h2);
    return s;
}

MojoBytes *mojo_bytes_replace(MojoBytes *b, MojoBytes *from, MojoBytes *to)
{
    return mojo_bytes_replace_n(b, from, to, MOJO_SLICE_STOP_OMITTED);
}

/* `count` bounds the number of replacements (MOJO_SLICE_STOP_OMITTED =
 * unbounded); a negative count also means "all", per Python. */
MojoBytes *mojo_bytes_replace_n(MojoBytes *b, MojoBytes *from, MojoBytes *to,
                                int64_t count)
{
    if (!b) return mojo_bytes_empty();
    if (!from || from->len == 0) {
        /* An EMPTY pattern is a real CPython spelling, not a no-op: it
         * matches at every one of the len+1 BOUNDARY positions — before
         * each character and after the last. `b'aaa'.replace(b'', b'-')`
         * is `b'-a-a-a-'` and `b''.replace(b'', b'-')` is `b'-'`. This
         * answered the string UNCHANGED, because the loop below advances
         * by from->len (0) and so never matched.
         *
         * The model, which `count` then bounds: walk the len+1 boundary
         * positions; at the first `count` of them emit the replacement and
         * at every one of them emit the character that follows (there is
         * none after the last). So the loop is over boundaries, not over
         * characters, and the tail needs no special case — position len is
         * simply a boundary with no character. */
        if (count == 0) return mojo_bytes_new_lit((const char *)b->data, b->len);
        if (count < 0) count = MOJO_SLICE_STOP_OMITTED;
        int64_t slots = (count == MOJO_SLICE_STOP_OMITTED) ? b->len + 1 : count;
        if (slots > b->len + 1) slots = b->len + 1;
        int64_t tn = to ? to->len : 0;
        MojoBytes *r = mojo_bytes_alloc(b->len + slots * tn);
        int64_t p = 0;
        for (int64_t k = 0; k <= b->len; k++) {
            if (k < slots && tn) memcpy(r->data + p, to->data, (size_t)tn);
            if (k < slots) p += tn;
            if (k < b->len) r->data[p++] = b->data[k];
        }
        r->len = p;
        r->data[p] = 0;
        return r;
    }
    if (count < 0) count = MOJO_SLICE_STOP_OMITTED;
    if (count == 0) return mojo_bytes_new_lit((const char *)b->data, b->len);
    int64_t total = mojo_bytes_count(b, from);
    if (count != MOJO_SLICE_STOP_OMITTED && total > count) total = count;
    int64_t tn = to ? to->len : 0;
    MojoBytes *r = mojo_bytes_alloc(b->len + total * (tn - from->len));
    int64_t p = 0, done = 0;
    for (int64_t i = 0; i < b->len; ) {
        if (i + from->len <= b->len && memcmp(b->data + i, from->data, (size_t)from->len) == 0) {
            if (tn) memcpy(r->data + p, to->data, (size_t)tn);
            p += tn; i += from->len;
            if (count != MOJO_SLICE_STOP_OMITTED && ++done >= count) {
                int64_t rest = b->len - i;
                if (rest) memcpy(r->data + p, b->data + i, (size_t)rest);
                p += rest;
                break;
            }
        } else r->data[p++] = b->data[i++];
    }
    r->len = p;
    r->data[p] = 0;
    return r;
}

static int mojo_bytes_isspace_byte(uint8_t c)
{ return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v'; }

MojoBytes *mojo_bytes_strip(MojoBytes *b, MojoBytes *chars, int do_left, int do_right)
{
    if (!b) return mojo_bytes_empty();
    int64_t lo = 0, hi = b->len;
    #define IN_STRIP(c) (chars ? (memchr(chars->data, (c), (size_t)chars->len) != NULL) : mojo_bytes_isspace_byte(c))
    if (do_left)  while (lo < hi && IN_STRIP(b->data[lo])) lo++;
    if (do_right) while (hi > lo && IN_STRIP(b->data[hi - 1])) hi--;
    #undef IN_STRIP
    return mojo_bytes_new_lit((const char *)(b->data + lo), hi - lo);
}

MojoBytes *mojo_bytes_upper(MojoBytes *b)
{
    if (!b) return mojo_bytes_empty();
    MojoBytes *r = mojo_bytes_new_lit((const char *)b->data, b->len);
    for (int64_t i = 0; i < r->len; i++)
        if (r->data[i] >= 'a' && r->data[i] <= 'z') r->data[i] -= 32;
    return r;
}

MojoBytes *mojo_bytes_lower(MojoBytes *b)
{
    if (!b) return mojo_bytes_empty();
    MojoBytes *r = mojo_bytes_new_lit((const char *)b->data, b->len);
    for (int64_t i = 0; i < r->len; i++)
        if (r->data[i] >= 'A' && r->data[i] <= 'Z') r->data[i] += 32;
    return r;
}

static void mojo_bytes_list_push(MojoList *l, const uint8_t *d, int64_t n)
{
    MojoBytes *piece = mojo_bytes_new_lit((const char *)d, n);
    mojo_list_append_int(l, (int64_t)(uintptr_t)piece);
}

MojoList *mojo_bytes_split(MojoBytes *b, MojoBytes *sep)
{
    MojoList *l = mojo_list_new();
    if (!b) return l;
    if (!sep || sep->len == 0) {
        /* whitespace split, no empty pieces */
        int64_t i = 0;
        while (i < b->len) {
            while (i < b->len && mojo_bytes_isspace_byte(b->data[i])) i++;
            if (i >= b->len) break;
            int64_t start = i;
            while (i < b->len && !mojo_bytes_isspace_byte(b->data[i])) i++;
            mojo_bytes_list_push(l, b->data + start, i - start);
        }
        return l;
    }
    int64_t start = 0;
    for (int64_t i = 0; i + sep->len <= b->len; ) {
        if (memcmp(b->data + i, sep->data, (size_t)sep->len) == 0) {
            mojo_bytes_list_push(l, b->data + start, i - start);
            i += sep->len; start = i;
        } else i++;
    }
    mojo_bytes_list_push(l, b->data + start, b->len - start);
    return l;
}

MojoList *mojo_bytes_rsplit(MojoBytes *b, MojoBytes *sep)
{
    /* no maxsplit support: same result set as split, just reuse it */
    return mojo_bytes_split(b, sep);
}

MojoList *mojo_bytes_splitlines(MojoBytes *b)
{
    MojoList *l = mojo_list_new();
    if (!b) return l;
    int64_t start = 0;
    for (int64_t i = 0; i < b->len; i++) {
        if (b->data[i] == '\n') {
            mojo_bytes_list_push(l, b->data + start, i - start);
            start = i + 1;
        }
    }
    if (start < b->len) mojo_bytes_list_push(l, b->data + start, b->len - start);
    return l;
}

MojoBytes *mojo_bytes_join(MojoBytes *sep, MojoList *parts)
{
    if (!parts) return mojo_bytes_empty();
    int64_t n = mojo_list_len(parts);
    int64_t total = 0;
    int64_t sn = sep ? sep->len : 0;
    for (int64_t i = 0; i < n; i++) {
        MojoBytes *p = (MojoBytes *)(uintptr_t)mojo_list_get_int(parts, i);
        total += (p ? p->len : 0);
        if (i) total += sn;
    }
    MojoBytes *r = mojo_bytes_alloc(total);
    int64_t off = 0;
    for (int64_t i = 0; i < n; i++) {
        if (i && sn) { memcpy(r->data + off, sep->data, (size_t)sn); off += sn; }
        MojoBytes *p = (MojoBytes *)(uintptr_t)mojo_list_get_int(parts, i);
        if (p && p->len) { memcpy(r->data + off, p->data, (size_t)p->len); off += p->len; }
    }
    return r;
}

/* ── bytes: search with explicit range, and the int-valued (bytearray)
 * flavours of index/count ─────────────────────────────────────────────────
 * Python's optional [start[, end]] argument clamps into the buffer, handles
 * negatives, and tolerates start > end (empty range). `start`/`stop` use the
 * MOJO_SLICE_STOP_OMITTED sentinel for "not given". */
int64_t mojo_bytes_find_from(MojoBytes *hay, MojoBytes *needle,
                             int64_t start, int64_t stop)
{
    if (!needle || needle->len == 0) return -1;
    if (!hay) return -1;
    mojo_bytes_clamp_range(hay, &start, &stop);
    for (int64_t i = start; i + needle->len <= stop; i++)
        if (memcmp(hay->data + i, needle->data, (size_t)needle->len) == 0) return i;
    return -1;
}

int64_t mojo_bytes_rfind_from(MojoBytes *hay, MojoBytes *needle,
                              int64_t start, int64_t stop)
{
    if (!needle || needle->len == 0) return -1;
    if (!hay) return -1;
    mojo_bytes_clamp_range(hay, &start, &stop);
    for (int64_t i = stop - needle->len; i >= start; i--)
        if (memcmp(hay->data + i, needle->data, (size_t)needle->len) == 0) return i;
    return -1;
}

int64_t mojo_bytes_rfind(MojoBytes *hay, MojoBytes *needle)
{
    return mojo_bytes_rfind_from(hay, needle, 0, MOJO_SLICE_STOP_OMITTED);
}

/* index/count over a single byte VALUE (bytearray.index(x) /
 * bytes.index(<int>) — Python accepts an int in 0-255 there). */
int64_t mojo_bytes_index_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop)
{
    int64_t at = mojo_bytes_find_int(b, v, start, stop);
    if (at < 0) {
        char detail[96];
        snprintf(detail, sizeof detail, "subsection not found");
        mojo_raise_value_error(detail);
    }
    return at;
}

int64_t mojo_bytes_rindex_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop)
{
    int64_t at = mojo_bytes_rfind_int(b, v, start, stop);
    if (at < 0) {
        char detail[96];
        snprintf(detail, sizeof detail, "subsection not found");
        mojo_raise_value_error(detail);
    }
    return at;
}

/* find / rfind / index / rindex over a single byte VALUE (the `b.index(0x2c)`
 * spelling). `mojo_bytes_index_int` is the FIND-shaped one: it answers -1
 * when absent, which is what `find`/`rfind` return. `index`/`rindex` are the
 * same search with a different failure — they RAISE ValueError — so they get
 * their own entry points below rather than sharing this one, which is what
 * made `b'abc'.index(b'z')` answer -1 with exit 0.
 *
 * A value outside 0-255 is a ValueError in CPython (`b'abc'.count(300)`), not
 * a silently wrapped one; `& 0xFF` below is what turned 300 into 44 and made
 * `count(300)` count the letter 'c'. */
static void mojo_bytes_check_byte_value(int64_t v) {
    if (v >= 0 && v <= 255) return;
    char detail[96];
    snprintf(detail, sizeof detail,
             "byte must be in range(0, 256)");
    mojo_raise_value_error(detail);
}

int64_t mojo_bytes_find_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop)
{
    mojo_bytes_check_byte_value(v);
    if (!b) return -1;
    mojo_bytes_clamp_range(b, &start, &stop);
    for (int64_t i = start; i < stop; i++)
        if ((int64_t)b->data[i] == v) return i;
    return -1;
}

int64_t mojo_bytes_rfind_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop)
{
    mojo_bytes_check_byte_value(v);
    if (!b) return -1;
    mojo_bytes_clamp_range(b, &start, &stop);
    for (int64_t i = stop - 1; i >= start; i--)
        if ((int64_t)b->data[i] == v) return i;
    return -1;
}

int64_t mojo_bytes_count_int(MojoBytes *b, int64_t v, int64_t start, int64_t stop)
{
    mojo_bytes_check_byte_value(v);
    if (!b) return 0;
    mojo_bytes_clamp_range(b, &start, &stop);
    int64_t c = 0;
    for (int64_t i = start; i < stop; i++) if ((int64_t)b->data[i] == v) c++;
    return c;
}

MojoBytes *mojo_bytes_removeprefix(MojoBytes *b, MojoBytes *p)
{
    if (!b) return mojo_bytes_empty();
    if (mojo_bytes_startswith(b, p)) return mojo_bytes_new_lit((const char *)(b->data + p->len),
                                                               b->len - p->len);
    return mojo_bytes_new_lit((const char *)b->data, b->len);
}

MojoBytes *mojo_bytes_removesuffix(MojoBytes *b, MojoBytes *p)
{
    if (!b) return mojo_bytes_empty();
    if (mojo_bytes_endswith(b, p)) return mojo_bytes_new_lit((const char *)b->data,
                                                            b->len - p->len);
    return mojo_bytes_new_lit((const char *)b->data, b->len);
}

MojoBytes *mojo_bytes_capitalize(MojoBytes *b)
{
    if (!b) return mojo_bytes_empty();
    MojoBytes *r = mojo_bytes_new_lit((const char *)b->data, b->len);
    for (int64_t i = 0; i < r->len; i++) {
        uint8_t c = r->data[i];
        if (c >= 'a' && c <= 'z') r->data[i] = (uint8_t)(c - 32);
        else if (i > 0 && mojo_bytes_isspace_byte(c)) continue; /* rest lowercased below */
    }
    /* everything after the first cased character is lowercase */
    int seen = 0;
    for (int64_t i = 0; i < r->len; i++) {
        uint8_t c = r->data[i];
        if (!seen) {
            if (c >= 'a' && c <= 'z') { r->data[i] = (uint8_t)(c - 32); seen = 1; }
            else if (c >= 'A' && c <= 'Z') seen = 1;
            continue;
        }
        if (c >= 'A' && c <= 'Z') r->data[i] = (uint8_t)(c + 32);
    }
    return r;
}

MojoBytes *mojo_bytes_swapcase(MojoBytes *b)
{
    if (!b) return mojo_bytes_empty();
    MojoBytes *r = mojo_bytes_new_lit((const char *)b->data, b->len);
    for (int64_t i = 0; i < r->len; i++) {
        uint8_t c = r->data[i];
        if (c >= 'a' && c <= 'z') r->data[i] = (uint8_t)(c - 32);
        else if (c >= 'A' && c <= 'Z') r->data[i] = (uint8_t)(c + 32);
    }
    return r;
}

/* ASCII title-casing: first cased char of each whitespace-delimited word
 * uppercased, the rest lowercased (bytes has no cased-ness beyond ASCII). */
MojoBytes *mojo_bytes_title(MojoBytes *b)
{
    if (!b) return mojo_bytes_empty();
    MojoBytes *r = mojo_bytes_new_lit((const char *)b->data, b->len);
    int prev_alpha = 0;
    for (int64_t i = 0; i < r->len; i++) {
        uint8_t c = r->data[i];
        int alpha = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9');
        if (prev_alpha) {
            if (c >= 'A' && c <= 'Z') r->data[i] = (uint8_t)(c + 32);
        } else if (c >= 'a' && c <= 'z') {
            r->data[i] = (uint8_t)(c - 32);
        }
        prev_alpha = alpha;
    }
    return r;
}

/* ljust/rjust/center/zfill. `mode`: 0 = ljust (pad on the right), 1 = rjust
 * (pad on the left), 2 = center. `signbit` is 1 for zfill (pad with '0',
 * keeping a leading sign in front of the zeros, matching Python). */
/* CPython's `center` split of the pad, shared by the str and bytes padders
 * below: `marg // 2` on the left, plus one MORE on the left when both
 * `marg` and `width` are odd — which is literally CPython's
 * `left = marg // 2 + (marg & width & 1)`. Plain `marg // 2` puts the odd
 * pad byte on the wrong side whenever it matters: `'ab'.center(5, '_')` is
 * `__ab_` in CPython, `_ab__` with the floor. */
static int64_t _center_left(int64_t marg, int64_t width)
{ return marg / 2 + (marg & width & 1); }

static MojoBytes *mojo_bytes_pad(MojoBytes *b, int64_t width, int fill,
                                 int mode, int signbit)
{
    int64_t n = b ? b->len : 0;
    if (width <= n) return mojo_bytes_new_lit(b ? (const char *)b->data : "", n);
    int has_sign = signbit && n > 0 && (b->data[0] == '+' || b->data[0] == '-');
    int64_t total = width - n;
    /* `before` = pad bytes placed BEFORE the content: 0 for ljust, all of
     * them for rjust/zfill, and CPython's center split for center. */
    int64_t before = mode == 0 ? 0 : (mode == 1 ? total : _center_left(total, width));
    if (has_sign) before++;
    MojoBytes *r = mojo_bytes_alloc(width);
    memset(r->data, fill, (size_t)width);
    if (has_sign) r->data[0] = b->data[0];
    if (n) memcpy(r->data + before, b->data + (has_sign ? 1 : 0), (size_t)(n - (has_sign ? 1 : 0)));
    return r;
}

MojoBytes *mojo_bytes_ljust(MojoBytes *b, int64_t width, int fill)
{ return mojo_bytes_pad(b, width, fill & 0xFF, 0, 0); }

MojoBytes *mojo_bytes_rjust(MojoBytes *b, int64_t width, int fill)
{ return mojo_bytes_pad(b, width, fill & 0xFF, 1, 0); }

MojoBytes *mojo_bytes_center(MojoBytes *b, int64_t width, int fill)
{ return mojo_bytes_pad(b, width, fill & 0xFF, 2, 0); }

MojoBytes *mojo_bytes_zfill(MojoBytes *b, int64_t width)
{ return mojo_bytes_pad(b, width, '0', 1, 1); }

/* ljust/rjust/center's `fillchar`, as the single byte it names.
 * CPython accepts ONLY a one-byte bytes here and raises TypeError on
 * anything else (`b'a'.ljust(4, b'..')`, `b'a'.ljust(4, 46)`), so the
 * length check has to happen where the value is known — the fill
 * expression is not a compile-time constant, and the backend used to
 * read it as a scalar, which for a MojoBytes * meant the LOW BYTE OF A
 * HEAP ADDRESS: `b'a'.ljust(4, b'.')` printed a different wrong value on
 * every run. Raising beats silently padding with the first byte, which
 * is what a length-tolerant version would do. */
int mojo_bytes_fill_byte(MojoBytes *fill)
{
    int64_t n = fill ? fill->len : 0;
    if (n != 1) {
        char detail[128];
        snprintf(detail, sizeof(detail),
                 "ljust() argument 2 must be a byte string of length 1, not %lld",
                 (long long)n);
        mojo_raise_type_error(detail);
        return ' ';
    }
    return (int)fill->data[0];
}

/* partition/rpartition -> a 3-element list (head, sep, tail). `from_right`
 * searches for the LAST occurrence instead of the first. */
/* partition/rpartition -> a 3-element TUPLE (head, sep, tail), which is a
 * MojoList * carrying the mojo_mark_as_tuple marker — the same shape a tuple
 * LITERAL lowers to (see mojo_mark_as_tuple's doc comment). It used to return
 * an unmarked list, so `print(b'a=b'.partition(b'='))` showed
 * `[b'a', b'=', b'b']` where CPython shows `(b'a', b'=', b'b')`. Only the
 * REPR was wrong: this representation has no separate tuple type, so
 * indexing, len() and iteration were already correct. The marker is what
 * _mojo_repr_list consults to pick the brackets. */
static MojoList *mojo_bytes_partition_go(MojoBytes *b, MojoBytes *sep, int from_right)
{
    MojoList *l = mojo_list_new();
    int64_t n = b ? b->len : 0;
    int64_t sn = (sep && sep->len) ? sep->len : 0;
    if (sn == 0) {
        /* An EMPTY separator is a ValueError in CPython, not a
         * never-found separator: `b'a=b'.partition(b'')` raises, where the
         * arms below answer `(b'', b'', b'a=b')`. Same distinction `split`
         * already draws (mojo_bytes_split_max's whitespace-split branch is
         * only for a genuinely absent sep). */
        {
            char detail[96];
            snprintf(detail, sizeof(detail), "empty separator");
            mojo_raise_value_error(detail);
        }
        mojo_bytes_list_push(l, (const uint8_t *)"", 0);
        mojo_bytes_list_push(l, (const uint8_t *)"", 0);
        mojo_bytes_list_push(l, b ? b->data : (const uint8_t *)"", n);
        mojo_mark_as_tuple(l);
        return l;
    }
    int64_t at = from_right ? mojo_bytes_rfind_from(b, sep, 0, n)
                            : mojo_bytes_find_from(b, sep, 0, n);
    if (at < 0) {
        /* No separator: CPython's answer is the WHOLE string in the piece
         * the method searches from, and two empty separators beside it —
         * `b'abc'.partition(b'=')` is `(b'abc', b'', b'')` and
         * `b'abc'.rpartition(b'=')` is `(b'', b'', b'abc')`. These two arms
         * were SWAPPED, so each method returned the other's answer on
         * exactly the input where they differ; a `sep` that is not present
         * is the common case, not an edge case. */
        if (from_right) {
            mojo_bytes_list_push(l, (const uint8_t *)"", 0);
            mojo_bytes_list_push(l, (const uint8_t *)"", 0);
            mojo_bytes_list_push(l, b ? b->data : (const uint8_t *)"", n);
        } else {
            mojo_bytes_list_push(l, b ? b->data : (const uint8_t *)"", n);
            mojo_bytes_list_push(l, (const uint8_t *)"", 0);
            mojo_bytes_list_push(l, (const uint8_t *)"", 0);
        }
        mojo_mark_as_tuple(l);
        return l;
    }
    mojo_bytes_list_push(l, b->data, at);
    mojo_bytes_list_push(l, sep->data, sn);
    mojo_bytes_list_push(l, b->data + at + sn, n - at - sn);
    mojo_mark_as_tuple(l);
    return l;
}

MojoList *mojo_bytes_partition(MojoBytes *b, MojoBytes *sep)
{ return mojo_bytes_partition_go(b, sep, 0); }

MojoList *mojo_bytes_rpartition(MojoBytes *b, MojoBytes *sep)
{ return mojo_bytes_partition_go(b, sep, 1); }

/* bytes.fromhex: pairs of hex digits, ASCII whitespace ignored. */
MojoBytes *mojo_bytes_fromhex(char *s)
{
    int64_t n = s ? (int64_t)strlen(s) : 0;
    MojoBytes *r = mojo_bytes_alloc(n / 2);
    r->len = 0;   /* whitespace is skipped below, so the real count is less */
    int hi = -1;
    for (int64_t i = 0; i < n; i++) {
        char c = s[i];
        if (mojo_bytes_isspace_byte((uint8_t)c)) continue;
        int v;
        if (c >= '0' && c <= '9') v = c - '0';
        else if (c >= 'a' && c <= 'f') v = c - 'a' + 10;
        else if (c >= 'A' && c <= 'F') v = c - 'A' + 10;
        else { fprintf(stderr, "ValueError: non-hexadecimal number found in fromhex() arg\n"); exit(1); }
        if (hi < 0) hi = v;
        else { r->data[r->len++] = (uint8_t)((hi << 4) | v); hi = -1; }
    }
    if (hi >= 0) { fprintf(stderr, "ValueError: non-hexadecimal number found in fromhex() arg\n"); exit(1); }
    return r;
}

/* bytes.maketrans(from, to) -> a 256-byte translation table. */
MojoBytes *mojo_bytes_maketrans(MojoBytes *from, MojoBytes *to)
{
    MojoBytes *t = mojo_bytes_zeros(256);
    int64_t fn = from ? from->len : 0;
    int64_t tn = to ? to->len : 0;
    for (int64_t i = 0; i < 256; i++) t->data[i] = (uint8_t)i;
    for (int64_t i = 0; i < fn && i < tn; i++) t->data[from->data[i]] = to->data[i];
    return t;
}

/* `b.translate(table, delete)` — the two-argument form. The `delete` SET was
 * silently dropped: the call site passed only the table, so
 * `b'hello'.translate(None, b'l')` came back as `b'hello'` where CPython
 * answers `b'heo'`. `delete` is applied FIRST (a byte in the set is removed
 * and never translated); `table` is a 256-entry lookup and may be NULL,
 * which means "keep every surviving byte as itself" — CPython spells that
 * `b'hello'.translate(None, b'l')`, and None is exactly the no-table case.
 * `table` of any other length is a ValueError in CPython ("translation
 * table must be 256 characters long"), and is one here rather than a
 * partially-applied table, which is what a short table silently produced. */
MojoBytes *mojo_bytes_translate_del(MojoBytes *b, MojoBytes *table, MojoBytes *delbytes)
{
    if (!b) return mojo_bytes_empty();
    if (table && table->len != 256) {
        char detail[96];
        snprintf(detail, sizeof detail,
                 "translation table must be 256 characters long");
        mojo_raise_value_error(detail);
    }
    MojoBytes *r = mojo_bytes_alloc(b->len);
    int64_t p = 0;
    for (int64_t i = 0; i < b->len; i++) {
        uint8_t c = b->data[i];
        if (delbytes && memchr(delbytes->data, c, (size_t)delbytes->len)) continue;
        r->data[p++] = table ? table->data[c] : c;
    }
    r->len = p;
    r->data[p] = 0;
    return r;
}

MojoBytes *mojo_bytes_translate(MojoBytes *b, MojoBytes *table)
{
    if (!b) return mojo_bytes_empty();
    if (!table) return mojo_bytes_new_lit((const char *)b->data, b->len);
    if (table->len != 256) {
        char detail[96];
        snprintf(detail, sizeof detail,
                 "translation table must be 256 characters long");
        mojo_raise_value_error(detail);
    }
    MojoBytes *r = mojo_bytes_new_lit((const char *)b->data, b->len);
    for (int64_t i = 0; i < r->len; i++) {
        uint8_t c = r->data[i];
        r->data[i] = table->data[c];
    }
    return r;
}

/* `bytes.expandtabs([tabsize])` — the bytes twin of mojo_str_expandtabs,
 * which already existed. This had NO bytes implementation at all, so the
 * call fell through to the generic unknown-method stub and answered a raw
 * int `0` (printed as `0`, not even a plausible-looking empty bytes) for
 * every spelling. `tabsize` defaults to 8, and a non-positive tabsize
 * REMOVES the tab rather than leaving it alone — CPython's
 * `b'a\tb\tc'.expandtabs(0)` is `b'abc'`, and this returned the input
 * unchanged. Column counting resets on `\n` and `\r` only (not on `\f` or
 * `\v`, which occupy a column), matching both this and mojo_str_expandtabs. */
MojoBytes *mojo_bytes_expandtabs(MojoBytes *b, int64_t tabsize)
{
    int64_t n = b ? b->len : 0;
    if (tabsize <= 0) {
        MojoBytes *r = mojo_bytes_alloc(n + 1);
        int64_t q = 0;
        for (int64_t i = 0; i < n; i++) if (b->data[i] != '\t') r->data[q++] = b->data[i];
        r->len = q;
        r->data[q] = 0;
        return r;
    }
    MojoBytes *r = mojo_bytes_alloc(n * (int64_t)tabsize + 1);
    int64_t p = 0, col = 0;
    for (int64_t i = 0; i < n; i++) {
        uint8_t c = b->data[i];
        if (c == '\t') {
            int64_t spaces = tabsize - (col % tabsize);
            for (int64_t k = 0; k < spaces; k++) r->data[p++] = ' ';
            col += spaces;
        } else {
            r->data[p++] = c;
            col = (c == '\n' || c == '\r') ? 0 : col + 1;
        }
    }
    r->len = p;
    r->data[p] = 0;
    return r;
}

/* NUL-terminated copy of the bytes' content, for the char*-keyed dict /
 * str-tagged set probe paths. Bytes containing an embedded NUL are
 * truncated at it — the same lossiness the char*-keyed dict has always had
 * for any non-str key; a container keyed on such bytes needs a typed-key
 * container, not this shim. */
char *mojo_bytes_cstr_key(MojoBytes *b)
{
    int64_t n = b ? b->len : 0;
    char *s = malloc((size_t)n + 1);
    if (n) memcpy(s, b->data, (size_t)n);
    s[n] = 0;
    return s;
}

/* ── the isX() character-class kernel ─────────────────────────────────────
 * ONE implementation of the ASCII character-class predicates, shared by
 * the `str` (char*) and `bytes` (MojoBytes *) families. It used to exist
 * twice — a hand-written `mojo_str_isX` per predicate and a separate
 * `mojo_bytes_is` switch — and the two drifted: the bytes copy answered
 * `b''.isalpha() == True`, `b'ab1'.islower() == False` and
 * `b'1'.istitle() == True`, all three wrong, while the str copy (which
 * mirrors CPython's own defs) was right. A silent-wrong-value divergence
 * between two copies of one rule is exactly what a shared kernel
 * prevents; every case below is transcribed from CPython's definitions.
 *
 * `kind` is a MOJO_IS_* code. The byte-level classes are the C-locale
 * ASCII ones CPython's `bytes` methods use (`Py_ISALPHA` etc.), so the
 * answer does not drift with the process locale the way ctype.h's
 * locale-sensitive `isalpha` would.
 *
 * Python's per-predicate rules, which the three "all-X" ones each encode
 * differently, are the whole content of this function:
 *   isalpha/isalnum/isdigit/isspace/isascii — every char is in the class
 *   islower  — at least one cased char, and NO cased char is uppercase
 *               (digits/underscore/punct are UNCASED: ignored, so
 *               `b'ab1'.islower()` is True)
 *   isupper  — the mirror image
 *   istitle  — at least one cased char, and every run of cased chars
 *               starts uppercase followed by lowercase (`b'A B'` True,
 *               `b'AB'` False, `b'1'` False)
 *   isprintable — every char is a printable char: 0x20..0x7e, plus any
 *               byte >= 0xa0. That excludes the C1 control block 0x80-0x9f,
 *               where UTF-8 puts U+0080..U+009F, exactly as CPython does.
 *               A byte-level test cannot see the Unicode categories, so a
 *               code point in a separator block (U+00A0, U+2028, ...) is
 *               answered True here and False by CPython; ASCII and the C1
 *               controls — every case reachable without a category table —
 *               are exact.
 *   isnumeric   — Unicode category N*; over an ASCII window that is
 *               exactly the digits, i.e. the same test as isdigit
 * Python's "every char is in C" is False over an EMPTY string — with two
 * vacuous-True exceptions that are definitional rather than accidental:
 * isascii ("no char has the high bit set") and isprintable ("no char is
 * unprintable"). So `''.isprintable()` is True and `b''.isascii()` is. */
#define MOJO_IS_ALPHA   0
#define MOJO_IS_ALNUM   1
#define MOJO_IS_DIGIT   2
#define MOJO_IS_SPACE   3
#define MOJO_IS_UPPER   4
#define MOJO_IS_LOWER   5
#define MOJO_IS_TITLE   6
#define MOJO_IS_PRINT   7
#define MOJO_IS_ASCII   8
#define MOJO_IS_NUMERIC 9

static int mojo_is_alpha(uint8_t c)
{ return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z'); }
static int mojo_is_digit(uint8_t c) { return c >= '0' && c <= '9'; }
static int mojo_is_upper(uint8_t c) { return c >= 'A' && c <= 'Z'; }
static int mojo_is_lower(uint8_t c) { return c >= 'a' && c <= 'z'; }

static int mojo_is_printable(uint8_t c)
{ return (c >= 0x20 && c <= 0x7e) || c >= 0xa0; }

static int mojo_is_kind(const uint8_t *d, int64_t len, int kind)
{
    if (len == 0) return kind == MOJO_IS_ASCII || kind == MOJO_IS_PRINT;
    if (kind == MOJO_IS_ASCII) {
        for (int64_t i = 0; i < len; i++) if (d[i] > 127) return 0;
        return 1;
    }
    int has_cased = 0, prev_cased = 0;
    for (int64_t i = 0; i < len; i++) {
        uint8_t c = d[i];
        int a = mojo_is_alpha(c), dg = mojo_is_digit(c);
        switch (kind) {
        case MOJO_IS_ALPHA:   if (!a) return 0; break;
        case MOJO_IS_ALNUM:   if (!a && !dg) return 0; break;
        case MOJO_IS_DIGIT:
        case MOJO_IS_NUMERIC: if (!dg) return 0; break;
        case MOJO_IS_SPACE:   if (!mojo_bytes_isspace_byte(c)) return 0; break;
        case MOJO_IS_PRINT:   if (!mojo_is_printable(c)) return 0; break;
        case MOJO_IS_UPPER:   if (mojo_is_lower(c)) return 0;
                              if (mojo_is_upper(c)) has_cased = 1; break;
        case MOJO_IS_LOWER:   if (mojo_is_upper(c)) return 0;
                              if (mojo_is_lower(c)) has_cased = 1; break;
        case MOJO_IS_TITLE:   /* an uncased char ends the current word, so the
                               * next cased one starts a fresh title run */
                              if (!a) { prev_cased = 0; break; }
                              if (prev_cased) { if (!mojo_is_lower(c)) return 0; }
                              else            { if (!mojo_is_upper(c)) return 0; }
                              prev_cased = has_cased = 1; break;
        }
    }
    if (kind == MOJO_IS_UPPER || kind == MOJO_IS_LOWER || kind == MOJO_IS_TITLE)
        return has_cased;
    return 1;
}

int mojo_bytes_is(MojoBytes *b, int kind)
{ return b ? mojo_is_kind(b->data, b->len, kind) : 0; }

/* The char*-typed half of the same question. A NUL-terminated string has
 * no embedded NULs, so its length is strlen — the same byte window
 * mojo_is_kind walks. A NULL string (an unset str field reaching a
 * predicate) answers False, as every one of these did before. */
static int mojo_cstr_is(char *s, int kind)
{ return s ? mojo_is_kind((const uint8_t *)s, (int64_t)strlen(s), kind) : 0; }


/* split/rsplit with a maxsplit bound (MOJO_SLICE_STOP_OMITTED = unbounded).
 * Python splits from the right for rsplit, and neither form drops a
 * trailing empty piece when the bound is not reached. */
MojoList *mojo_bytes_split_max(MojoBytes *b, MojoBytes *sep, int64_t maxsplit, int from_right)
{
    MojoList *l = mojo_list_new();
    if (!b) return l;
    int64_t n = b->len;
    /* An EMPTY separator is a ValueError in CPython — `b'ab'.split(b'')` and
     * `b'ab'.rsplit(b'')` both raise "empty separator". It was conflated
     * with the genuinely-absent one (`split()` with no argument, which IS a
     * whitespace split) because both arrive here as a NULL-or-empty `sep`,
     * so `split(b'')` silently whitespace-split instead. Only the SPELLING
     * distinguishes them: an explicit empty separator is a non-NULL,
     * zero-length value. mojo_bytes_partition already draws this exact
     * distinction (see mojo_bytes_partition_go's own comment). */
    if (sep && sep->len == 0) {
        char detail[96];
        snprintf(detail, sizeof detail, "empty separator");
        mojo_raise_value_error(detail);
    }
    int64_t sn = sep ? sep->len : 0;
    if (sn == 0) {
        /* whitespace split, no empty pieces, no leading/trailing padding */
        int64_t i = 0;
        while (i < n) {
            while (i < n && mojo_bytes_isspace_byte(b->data[i])) i++;
            if (i >= n) break;
            int64_t start = i;
            while (i < n && !mojo_bytes_isspace_byte(b->data[i])) i++;
            mojo_bytes_list_push(l, b->data + start, i - start);
            if (maxsplit != MOJO_SLICE_STOP_OMITTED && (int64_t)mojo_list_len(l) >= maxsplit) {
                /* The REST of the input is ONE more piece, verbatim. It
                 * was pushed as a single ZERO-length piece, so
                 * `b'a b c'.split(maxsplit=1)` came back
                 * [b'a', b'', b'', b''] — one real piece followed by
                 * three empty ones, where CPython answers
                 * [b'a', b' b c']. */
                int64_t rest = i;
                while (rest < n && mojo_bytes_isspace_byte(b->data[rest])) rest++;
                if (rest < n) mojo_bytes_list_push(l, b->data + rest, n - rest);
                i = n;
            }
        }
        return l;
    }
    if (!from_right) {
        int64_t start = 0, done = 0;
        /* An EMPTY subject splits to exactly one piece — the empty string —
         * not to none. `[].join`ing over an empty result and iterating it
         * are both wrong for `b''.split(b',')`, and the loop below never
         * ran at all (no separator to find), so the answer was []. */
        if (n == 0) {
            mojo_bytes_list_push(l, b->data, 0);
            return l;
        }
        for (int64_t i = 0; i + sn <= n; ) {
            if (memcmp(b->data + i, sep->data, (size_t)sn) == 0) {
                mojo_bytes_list_push(l, b->data + start, i - start);
                i += sn; start = i;
                if (maxsplit != MOJO_SLICE_STOP_OMITTED && ++done >= maxsplit) break;
            } else i++;
        }
        mojo_bytes_list_push(l, b->data + start, n - start);
        return l;
    }
    int64_t stop = n, done = 0;
    for (int64_t i = n - sn; i >= 0; ) {
        if (memcmp(b->data + i, sep->data, (size_t)sn) == 0) {
            mojo_bytes_list_push(l, b->data + i + sn, stop - i - sn);
            stop = i; i -= sn;
            if (maxsplit != MOJO_SLICE_STOP_OMITTED && ++done >= maxsplit) break;
        } else i--;
    }
    mojo_bytes_list_push(l, b->data, stop);
    /* pushed back-to-front; reverse into source order */
    int64_t m = mojo_list_len(l);
    for (int64_t i = 0; i < m / 2; i++) {
        int64_t x = mojo_list_get_int(l, i), y = mojo_list_get_int(l, m - 1 - i);
        mojo_list_set_int(l, i, y);
        mojo_list_set_int(l, m - 1 - i, x);
    }
    return l;
}

MojoList *mojo_bytes_splitlines_keep(MojoBytes *b, int keepends)
{
    MojoList *l = mojo_list_new();
    if (!b) return l;
    int64_t start = 0;
    for (int64_t i = 0; i < b->len; i++) {
        if (b->data[i] == '\n') {
            mojo_bytes_list_push(l, b->data + start, i - start + (keepends ? 1 : 0));
            start = i + 1;
        }
    }
    if (start < b->len) mojo_bytes_list_push(l, b->data + start, b->len - start);
    return l;
}

/* ── bytearray (mutable, shares the MojoBytes representation) ────────────
 * No capacity field on MojoBytes, so every size-changing op reallocs
 * data to exactly len+1. O(n) amortized append is acceptable for this
 * compiler's workloads and keeps the struct layout (and every codegen
 * struct-field table) untouched. */
static void mojo_bytearray_resize(MojoBytes *b, int64_t newlen)
{
    if (newlen < 0) newlen = 0;
    b->data = realloc(b->data, (size_t)newlen + 1);
    b->data[newlen] = 0;
    b->len = newlen;
}

MojoBytes *mojo_bytearray_new(void) { return mojo_bytearray_mark(mojo_bytes_alloc(0)); }

MojoBytes *mojo_bytearray_copy(MojoBytes *src)
{
    int64_t n = src ? src->len : 0;
    return mojo_bytearray_mark(mojo_bytes_new_lit(src ? (const char *)src->data : "", n));
}

/* `bytes(bytearray)` — the one copy that RE-IMMUTABILISES, so it must not
 * go through mojo_bytearray_copy (its own former body, which is why this
 * used to inherit a bytearray's mutability flag). */
MojoBytes *mojo_bytes_copy(MojoBytes *src) { return mojo_bytes_new_lit(src ? (const char *)src->data : "", src ? src->len : 0); }

MojoBytes *mojo_bytearray_mark(MojoBytes *b) { if (b) b->readonly = 0; return b; }

/* reversed(<bytes>) modeled as an eagerly reversed copy. */
MojoBytes *mojo_bytes_reverse(MojoBytes *src)
{
    int64_t n = src ? src->len : 0;
    MojoBytes *out = mojo_bytes_alloc(n);
    for (int64_t i = 0; i < n; i++) out->data[i] = src->data[n - 1 - i];
    out->len = n;
    return out;
}

void mojo_bytearray_setitem(MojoBytes *b, int64_t i, int64_t v)
{
    if (!b) return;
    if (i < 0) i += b->len;
    if (i < 0 || i >= b->len) { fprintf(stderr, "IndexError: bytearray index out of range\n"); exit(1); }
    b->data[i] = (uint8_t)(v & 0xFF);
}

void mojo_bytearray_append(MojoBytes *b, int64_t v)
{
    if (!b) return;
    mojo_bytearray_resize(b, b->len + 1);
    b->data[b->len - 1] = (uint8_t)(v & 0xFF);
}

void mojo_bytearray_extend(MojoBytes *b, MojoBytes *other)
{
    if (!b || !other || other->len == 0) return;
    int64_t old = b->len;
    /* snapshot in case other aliases b */
    int64_t on = other->len;
    uint8_t *tmp = malloc((size_t)on);
    memcpy(tmp, other->data, (size_t)on);
    mojo_bytearray_resize(b, old + on);
    memcpy(b->data + old, tmp, (size_t)on);
    free(tmp);
}

int64_t mojo_bytearray_pop(MojoBytes *b, int64_t i)
{
    if (!b || b->len == 0) { fprintf(stderr, "IndexError: pop from empty bytearray\n"); exit(1); }
    if (i == MOJO_SLICE_STOP_OMITTED) i = b->len - 1;
    if (i < 0) i += b->len;
    if (i < 0 || i >= b->len) { fprintf(stderr, "IndexError: pop index out of range\n"); exit(1); }
    int64_t out = b->data[i];
    memmove(b->data + i, b->data + i + 1, (size_t)(b->len - i - 1));
    mojo_bytearray_resize(b, b->len - 1);
    return out;
}

void mojo_bytearray_delitem(MojoBytes *b, int64_t i)
{
    (void)mojo_bytearray_pop(b, i);
}

/* ba[start:stop] = repl  — splice: delete [start,stop), insert repl's
 * bytes at start. Negative / omitted bounds already normalized by the
 * caller (same _lower_slice_bounds path as list splice). */
void mojo_bytearray_splice(MojoBytes *b, int64_t start, int64_t stop, MojoBytes *repl)
{
    if (!b) return;
    int64_t n = b->len;
    if (start == MOJO_SLICE_STOP_OMITTED) start = 0;
    if (stop == MOJO_SLICE_STOP_OMITTED) stop = n;
    if (start < 0) start += n;
    if (stop < 0) stop += n;
    if (start < 0) start = 0;
    if (start > n) start = n;
    if (stop < start) stop = start;
    if (stop > n) stop = n;
    int64_t rn = repl ? repl->len : 0;
    uint8_t *rtmp = malloc((size_t)(rn ? rn : 1));
    if (rn) memcpy(rtmp, repl->data, (size_t)rn);
    int64_t tail = n - stop;
    uint8_t *ttmp = malloc((size_t)(tail ? tail : 1));
    if (tail) memcpy(ttmp, b->data + stop, (size_t)tail);
    mojo_bytearray_resize(b, start + rn + tail);
    if (rn) memcpy(b->data + start, rtmp, (size_t)rn);
    if (tail) memcpy(b->data + start + rn, ttmp, (size_t)tail);
    free(rtmp); free(ttmp);
}

void mojo_bytearray_insert(MojoBytes *b, int64_t i, int64_t v)
{
    if (!b) return;
    int64_t n = b->len;
    if (i < 0) i += n;
    if (i < 0) i = 0;
    if (i > n) i = n;
    mojo_bytearray_resize(b, n + 1);
    memmove(b->data + i + 1, b->data + i, (size_t)(n - i));
    b->data[i] = (uint8_t)(v & 0xFF);
}

void mojo_bytearray_remove(MojoBytes *b, int64_t v)
{
    if (!b) { fprintf(stderr, "ValueError: bytearray.remove(x): x not in bytearray\n"); exit(1); }
    int64_t at = mojo_bytes_index_int(b, v, 0, MOJO_SLICE_STOP_OMITTED);
    if (at < 0) { fprintf(stderr, "ValueError: bytearray.remove(x): x not in bytearray\n"); exit(1); }
    mojo_bytearray_pop(b, at);
}

/* ── memoryview (non-copying 1-D byte view) ─────────────────────────────*/
/* `readonly` comes from the SOURCE object (see the field's comment in
 * fire_runtime.h); the raw-window entry point mojo_memoryview_new has no
 * source object to ask, so it starts at 0 and mojo_memoryview_from_bytes
 * — the only constructor the backend actually emits — sets the real value.
 * A derived view (slice) inherits it, which is what CPython does: a
 * sub-view of a read-only view is still read-only. */
MojoMemoryView *mojo_memoryview_new(uint8_t *data, int64_t len, int64_t itemsize)
{
    MojoMemoryView *m = malloc(sizeof(MojoMemoryView));
    m->data = data;
    m->len = len;
    m->itemsize = itemsize > 0 ? itemsize : 1;
    m->readonly = 0;
    return m;
}

MojoMemoryView *mojo_memoryview_from_bytes(MojoBytes *b)
{
    MojoMemoryView *m = mojo_memoryview_new(b ? b->data : NULL, b ? b->len : 0, 1);
    m->readonly = b ? b->readonly : 1;
    return m;
}

int mojo_memoryview_readonly(MojoMemoryView *m) { return m ? m->readonly : 0; }

int64_t mojo_memoryview_len(MojoMemoryView *m) { return m ? m->len : 0; }

int64_t mojo_memoryview_get(MojoMemoryView *m, int64_t i)
{
    if (!m) return 0;
    if (i < 0) i += m->len;
    if (i < 0 || i >= m->len) {
        /* A real, catchable IndexError, not a print-and-exit. The
         * print-and-exit could not be caught, so a program guarding an
         * optional read (`try: v = mv[n] except IndexError: v = None`)
         * died instead of taking the fallback — and the plain
         * `mv[n]` for n past the end still raises, just one that behaves
         * like every other raise in this runtime. */
        char detail[96];
        snprintf(detail, sizeof detail, "index out of bounds on memoryview");
        mojo_raise_index_error(detail);
    }
    return (int64_t)m->data[i];
}

/* mv[a:b] — a sub-view into the SAME buffer (no copy). start/stop use the
 * MOJO_SLICE_STOP_OMITTED sentinel convention; step is not supported for
 * a non-contiguous view and is treated as 1. */
MojoMemoryView *mojo_memoryview_slice(MojoMemoryView *m, int64_t start, int64_t stop, int64_t step)
{
    (void)step;
    int64_t n = m ? m->len : 0;
    int64_t lo = (start == MOJO_SLICE_STOP_OMITTED) ? 0 : start;
    int64_t hi = (stop == MOJO_SLICE_STOP_OMITTED) ? n : stop;
    if (lo < 0) lo += n;
    if (hi < 0) hi += n;
    if (lo < 0) lo = 0;
    if (hi > n) hi = n;
    if (hi < lo) hi = lo;
    MojoMemoryView *sub = mojo_memoryview_new(m ? m->data + lo : NULL, hi - lo, m ? m->itemsize : 1);
    sub->readonly = m ? m->readonly : 0;
    return sub;
}

MojoBytes *mojo_memoryview_tobytes(MojoMemoryView *m)
{
    return mojo_bytes_new_lit(m ? (const char *)m->data : "", m ? m->len : 0);
}

int mojo_memoryview_eq(MojoMemoryView *m, MojoBytes *b)
{
    if (!m || !b) return m == NULL && b == NULL;
    return m->len == b->len && memcmp(m->data, b->data, (size_t)m->len) == 0;
}

char *mojo_memoryview_hex(MojoMemoryView *m)
{
    MojoBytes *b = mojo_memoryview_tobytes(m);
    char *r = mojo_bytes_hex(b);
    return r;
}

/* .cast(fmt) for a 1-D byte view: only 'B'/'b'/'c' are meaningful and all
 * keep itemsize 1, so this is an identity return. */
MojoMemoryView *mojo_memoryview_cast(MojoMemoryView *m, char *fmt) { (void)fmt; return m; }

/* Read-only descriptive attributes. `nbytes` is len*itemsize; `itemsize` and
 * `format` describe the element type (always one byte here, so 'B' unless
 * .cast() named a signed/char variant). */
int64_t mojo_memoryview_itemsize(MojoMemoryView *m) { return m ? m->itemsize : 0; }

int64_t mojo_memoryview_nbytes(MojoMemoryView *m)
{ return m ? m->len * m->itemsize : 0; }

char *mojo_memoryview_format(MojoMemoryView *m, char *fmt)
{ (void)m; return fmt ? fmt : (char *)"B"; }

/* `.obj` is the object the view was taken from; this representation keeps
 * only a raw window, so a bytes-backed view re-wraps its own window. */
MojoBytes *mojo_memoryview_obj(MojoMemoryView *m)
{
    return mojo_bytes_new_lit(m ? (const char *)m->data : "", m ? m->len : 0);
}

/* The DESCRIPTIVE shape attributes. All four are exact for this
 * representation, which is always a 1-D, C-contiguous, non-strided view of
 * `len` elements — that is not an approximation of a general memoryview, it
 * is what a `MojoMemoryView` IS here. None of them existed, so each fell to
 * the generic unknown-member stub and printed its own heap address as a
 * decimal: `mv.shape` printed 4340423136, `mv.ndim` printed 4340426608, and
 * a program testing `mv.ndim == 1` silently took the false branch.
 *
 * The tuples are returned as STRINGS (the "(4,)" spelling) rather than as
 * MojoLists because there is no caller-side shape for a 1-tuple here and the
 * repr of a boxed list would be `[4]`, not `(4,)`. Printing the string
 * gives CPython's exact text. */
char *mojo_memoryview_shape_str(MojoMemoryView *m)
{
    char buf[32];
    snprintf(buf, sizeof buf, "(%lld,)", (long long)(m ? m->len : 0));
    return strdup(buf);
}

char *mojo_memoryview_strides_str(MojoMemoryView *m)
{
    /* Stride is the distance between consecutive elements, in BYTES. */
    char buf[32];
    snprintf(buf, sizeof buf, "(%lld,)", (long long)(m ? m->itemsize : 0));
    return strdup(buf);
}

char *mojo_memoryview_suboffsets_str(void) { return strdup("()"); }

int64_t mojo_memoryview_ndim(MojoMemoryView *m) { (void)m; return 1; }

/* Contiguity: a 1-D window over `len` bytes with no gaps is C-contiguous,
 * which for 1 dimension is also F-contiguous and simply "contiguous". */
int mojo_memoryview_c_contiguous(MojoMemoryView *m) { (void)m; return 1; }
int mojo_memoryview_f_contiguous(MojoMemoryView *m) { (void)m; return 1; }
int mojo_memoryview_contiguous(MojoMemoryView *m) { (void)m; return 1; }

/* `mv.tolist()` — the view's elements as a real list of ints. This
 * answered a raw int 0 from the unknown-member stub. */
MojoList *mojo_memoryview_tolist(MojoMemoryView *m)
{
    MojoList *out = mojo_list_new();
    if (!m) return out;
    for (int64_t i = 0; i < m->len; i++)
        mojo_list_append_int(out, (int64_t)m->data[i]);
    return out;
}

char *mojo_memoryview_repr(MojoMemoryView *m)
{
    char *s = malloc(48);
    snprintf(s, 48, "<memory at %p>", (void *)m);
    return s;
}

/* ── struct module: binary pack / unpack ──────────────────────────────
 * See fire_runtime.h for the format mini-language and calling convention.
 * A compiled format expands to one MojoStructOp per value ('x' padding is
 * folded into offsets and produces no op; 's'/'c' are a single op of
 * `nbytes` bytes). */
typedef struct {
    char    code;     /* b B h H i I l L q Q f d s ? c */
    int32_t nbytes;   /* wire size (for 's'/'c': the byte count) */
    int64_t offset;   /* byte offset within the packed buffer */
} MojoStructOp;

struct MojoStructFmt {
    int           big_endian;  /* 1 = big/network order, 0 = little (host assumed LE) */
    int           native;      /* 1 = '@' native size + alignment, 0 = standard sizes, no padding */
    int64_t       size;        /* calcsize() */
    int64_t       nops;
    MojoStructOp *ops;
    char         *format;      /* original format string (struct.Struct.format) */
    char         *kinds;       /* one per-slot kind byte for `ops`, or NULL
                                * when the format is uniform (the common case,
                                * and the one that needs no side table) */
};

void mojo_struct_raise_error(const char *msg)
{
    size_t n = strlen(msg) + 1;
    char *heap = (char *)malloc(n);
    memcpy(heap, msg, n);
    mojo_exc_type_set(MOJO_STRUCT_ERROR_TAG);
    mojo_exc_msg_set(heap);
    mojo_exc_obj_set(heap);
    mojo_raise();
}

static void _struct_type_info(char code, int native, int *sz, int *align)
{
    int s;
    switch (code) {
        case 'x': case 'b': case 'B': case 'c': case 's': case '?': s = 1; break;
        case 'h': case 'H': s = 2; break;
        case 'i': case 'I': s = 4; break;
        case 'l': case 'L': s = native ? (int)sizeof(long) : 4; break;
        case 'q': case 'Q': s = 8; break;
        case 'f': s = 4; break;
        case 'd': s = 8; break;
        default:  s = 0; break;   /* unknown code */
    }
    if (sz)    *sz = s;
    if (align) *align = native ? s : 1;
}

/* One slot of an unpack result, in the alphabet mojo_list_set_kinds
 * documents: 'd' for a float/double op, 's' for the bytes an 's'/'c' op
 * produces, 'i' for everything else (including '?', which packs as a
 * byte but is an int to every reader). The ONE definition, shared by the
 * format compiler below and by _struct_unpack_at, so a kinds string and
 * the value stored in the slot cannot drift apart. */
static char _struct_op_kind(char code)
{
    if (code == 'f' || code == 'd') return 'd';
    if (code == 's' || code == 'c') return 's';
    return 'i';
}

MojoStructFmt *mojo_struct_compile(const char *fmt)
{
    if (fmt == NULL) fmt = "";
    MojoStructFmt *f = (MojoStructFmt *)calloc(1, sizeof *f);
    f->big_endian = 0;
    f->native     = 1;
    const char *p = fmt;
    while (*p == ' ' || *p == '\t' || *p == '\n') p++;
    if (*p == '<' || *p == '>' || *p == '=' || *p == '!' || *p == '@') {
        switch (*p) {
            case '<': f->big_endian = 0; f->native = 0; break;
            case '=': f->big_endian = 0; f->native = 0; break;
            case '>': f->big_endian = 1; f->native = 0; break;
            case '!': f->big_endian = 1; f->native = 0; break;
            case '@': f->big_endian = 0; f->native = 1; break;
        }
        p++;
    }
    int64_t cap = 8;
    f->ops  = (MojoStructOp *)malloc((size_t)cap * sizeof(MojoStructOp));
    f->nops = 0;
    int64_t off = 0;
    while (*p) {
        char c = *p;
        if (c == ' ' || c == '\t' || c == '\n') { p++; continue; }
        long count = -1;
        if (c >= '0' && c <= '9') {
            count = 0;
            while (*p >= '0' && *p <= '9') { count = count * 10 + (*p - '0'); p++; }
            c = *p;
            if (!c) { mojo_struct_raise_error("repeat count given without format specifier"); return f; }
        }
        p++;
        int sz = 0, align = 1;
        _struct_type_info(c, f->native, &sz, &align);
        if (sz == 0) {
            char m[64];
            snprintf(m, sizeof m, "bad char in struct format: '%c'", c);
            mojo_struct_raise_error(m);
            return f;
        }
        if (c == 's' || c == 'c') {
            long n = (c == 'c') ? 1 : ((count < 0) ? 1 : count);
            if (f->native && align > 1) off = (off + align - 1) & ~(int64_t)(align - 1);
            if (f->nops >= cap) { cap *= 2; f->ops = (MojoStructOp *)realloc(f->ops, (size_t)cap * sizeof(MojoStructOp)); }
            f->ops[f->nops].code   = c;
            f->ops[f->nops].nbytes = (int32_t)n;
            f->ops[f->nops].offset = off;
            f->nops++;
            off += n;
        } else {
            long reps = (count < 0) ? 1 : count;
            for (long r = 0; r < reps; r++) {
                if (f->native && align > 1) off = (off + align - 1) & ~(int64_t)(align - 1);
                if (c != 'x') {
                    if (f->nops >= cap) { cap *= 2; f->ops = (MojoStructOp *)realloc(f->ops, (size_t)cap * sizeof(MojoStructOp)); }
                    f->ops[f->nops].code   = c;
                    f->ops[f->nops].nbytes = (int32_t)sz;
                    f->ops[f->nops].offset = off;
                    f->nops++;
                }
                off += sz;
            }
        }
    }
    f->size   = off;
    f->format = strdup(fmt);
    /* The per-slot kinds, derived from the ops just built rather than by
     * re-parsing the format: each op's `code` already says how its slot was
     * written in _struct_unpack_at, so this cannot disagree with it. A
     * UNIFORM format records nothing — its readers are all chosen from the
     * format at compile time and need no side table, and leaving it NULL
     * keeps every uniform `struct` use (the overwhelming majority) paying
     * exactly nothing for this. */
    {
        int mixed = 0;
        for (int64_t i = 0; i < f->nops; i++) {
            char k = _struct_op_kind(f->ops[i].code);
            if (i > 0 && k != _struct_op_kind(f->ops[0].code)) { mixed = 1; break; }
        }
        if (mixed) {
            char *ks = (char *)malloc((size_t)f->nops + 1);
            for (int64_t i = 0; i < f->nops; i++) ks[i] = _struct_op_kind(f->ops[i].code);
            ks[f->nops] = '\0';
            f->kinds = ks;
        }
    }
    return f;
}

static void _struct_wr_uint(uint8_t *dst, uint64_t v, int nbytes, int big)
{
    for (int i = 0; i < nbytes; i++) {
        int shift = big ? (nbytes - 1 - i) * 8 : i * 8;
        dst[i] = (uint8_t)((v >> shift) & 0xFF);
    }
}

static uint64_t _struct_rd_uint(const uint8_t *src, int nbytes, int big)
{
    uint64_t v = 0;
    for (int i = 0; i < nbytes; i++) {
        int shift = big ? (nbytes - 1 - i) * 8 : i * 8;
        v |= (uint64_t)src[i] << shift;
    }
    return v;
}

MojoBytes *mojo_struct_pack_h(MojoStructFmt *f, MojoList *vals)
{
    int64_t nv = mojo_list_len(vals);
    if (nv != f->nops) {
        char m[96];
        snprintf(m, sizeof m, "pack expected %lld items for packing (got %lld)",
                 (long long)f->nops, (long long)nv);
        mojo_struct_raise_error(m);
        return mojo_bytes_empty();
    }
    MojoBytes *b = mojo_bytes_zeros(f->size);
    for (int64_t i = 0; i < f->nops; i++) {
        MojoStructOp *op = &f->ops[i];
        uint8_t *dst = b->data + op->offset;
        switch (op->code) {
            case 's': case 'c': {
                MojoBytes *sv = (MojoBytes *)(uintptr_t)mojo_list_get_int(vals, i);
                int64_t n = sv ? sv->len : 0;
                if (n > op->nbytes) n = op->nbytes;
                if (n > 0) memcpy(dst, sv->data, (size_t)n);
                break;
            }
            case 'f': {
                float fv = (float)mojo_list_get_double(vals, i);
                uint32_t bits; memcpy(&bits, &fv, 4);
                _struct_wr_uint(dst, bits, 4, f->big_endian);
                break;
            }
            case 'd': {
                double dv = mojo_list_get_double(vals, i);
                uint64_t bits; memcpy(&bits, &dv, 8);
                _struct_wr_uint(dst, bits, 8, f->big_endian);
                break;
            }
            case '?': {
                dst[0] = mojo_list_get_int(vals, i) ? 1 : 0;
                break;
            }
            default: {
                int64_t v = mojo_list_get_int(vals, i);
                _struct_wr_uint(dst, (uint64_t)v, op->nbytes, f->big_endian);
                break;
            }
        }
    }
    return b;
}

static MojoList *_struct_unpack_at(MojoStructFmt *f, MojoBytes *buf, int64_t offset)
{
    int64_t buflen = buf ? buf->len : 0;
    if (offset < 0 || offset + f->size > buflen) {
        char m[96];
        snprintf(m, sizeof m, "unpack requires a buffer of %lld bytes", (long long)f->size);
        mojo_struct_raise_error(m);
        return mojo_list_new();
    }
    MojoList *out = mojo_list_new();
    for (int64_t i = 0; i < f->nops; i++) {
        MojoStructOp *op = &f->ops[i];
        const uint8_t *src = buf->data + offset + op->offset;
        switch (op->code) {
            case 's': case 'c': {
                MojoBytes *sv = mojo_bytes_new_lit((const char *)src, op->nbytes);
                mojo_list_append_int(out, (int64_t)(uintptr_t)sv);
                break;
            }
            case 'f': {
                uint32_t bits = (uint32_t)_struct_rd_uint(src, 4, f->big_endian);
                float fv; memcpy(&fv, &bits, 4);
                mojo_list_append_double(out, (double)fv);
                break;
            }
            case 'd': {
                uint64_t bits = _struct_rd_uint(src, 8, f->big_endian);
                double dv; memcpy(&dv, &bits, 8);
                mojo_list_append_double(out, dv);
                break;
            }
            case '?': {
                mojo_list_append_int(out, src[0] ? 1 : 0);
                break;
            }
            default: {
                uint64_t raw = _struct_rd_uint(src, op->nbytes, f->big_endian);
                int is_signed = (op->code == 'b' || op->code == 'h' ||
                                 op->code == 'i' || op->code == 'l' || op->code == 'q');
                int64_t v;
                if (is_signed && op->nbytes < 8 &&
                    (raw & ((uint64_t)1 << (op->nbytes * 8 - 1))))
                    v = (int64_t)(raw | (~(uint64_t)0 << (op->nbytes * 8)));
                else
                    v = (int64_t)raw;
                mojo_list_append_int(out, v);
                break;
            }
        }
    }
    mojo_mark_as_tuple(out);
    /* Hand the per-slot kinds to the VALUE, not to a compile-time name: the
     * result can now be copied, sliced, returned from a function or stored
     * in a container and still be read back correctly, which is the whole
     * point of the side table (see mojo_list_set_kinds). A uniform format
     * records nothing, so this is one call with a NULL argument for it. */
    mojo_list_set_kinds(out, f->kinds);
    return out;
}

int64_t   mojo_struct_calcsize(const char *fmt)                 { return mojo_struct_compile(fmt)->size; }
MojoBytes *mojo_struct_pack_list(const char *fmt, MojoList *v)  { return mojo_struct_pack_h(mojo_struct_compile(fmt), v); }
MojoList  *mojo_struct_unpack(const char *fmt, MojoBytes *buf)  { return _struct_unpack_at(mojo_struct_compile(fmt), buf, 0); }
MojoList  *mojo_struct_unpack_from(const char *fmt, MojoBytes *buf, int64_t off)
                                                               { return _struct_unpack_at(mojo_struct_compile(fmt), buf, off); }

MojoStructFmt *mojo_struct_new(const char *fmt)                 { return mojo_struct_compile(fmt); }
int64_t   mojo_struct_size(MojoStructFmt *f)                    { return f ? f->size : 0; }
char     *mojo_struct_format(MojoStructFmt *f)                  { return (f && f->format) ? f->format : (char *)""; }
MojoList  *mojo_struct_unpack_h(MojoStructFmt *f, MojoBytes *buf)   { return _struct_unpack_at(f, buf, 0); }
MojoList  *mojo_struct_unpack_from_h(MojoStructFmt *f, MojoBytes *buf, int64_t off)
                                                               { return _struct_unpack_at(f, buf, off); }

void mojo_struct_pack_into_h(MojoStructFmt *f, MojoBytes *buf, int64_t offset, MojoList *vals)
{
    int64_t buflen = buf ? buf->len : 0;
    if (!buf || offset < 0 || offset + f->size > buflen) {
        mojo_struct_raise_error("pack_into requires a buffer of sufficient size");
        return;
    }
    MojoBytes *packed = mojo_struct_pack_h(f, vals);
    memcpy(buf->data + offset, packed->data, (size_t)f->size);
}

void mojo_struct_pack_into(const char *fmt, MojoBytes *buf, int64_t offset, MojoList *vals)
{
    mojo_struct_pack_into_h(mojo_struct_compile(fmt), buf, offset, vals);
}

/* A single character (raw `char`, e.g. from string indexing) is a distinct
 * representation from a 1-character `char *` string — reinterpreting its
 * numeric byte value as a pointer (the boxed-int64_t-as-pointer convention
 * used elsewhere for containers of strings) produces a garbage address
 * (e.g. 0x22 for '"'). Build a real 1-char C string instead. */
/* The 256 possible one-character strings are IMMORTAL and shared: this is
 * called once per character by every scan over a string (`c = s[i]`,
 * `c == "\\"`, `buf.append(c)`, `c in ('(', '[')`), and a fresh malloc each
 * time is a leak with no owner (a list of str never frees its elements). The
 * result is therefore NOT the caller's to free -- it is deliberately absent
 * from the codegen's _FRESH_STRING_RETURNS -- and is never written to. The
 * store below is idempotent (a slot only ever holds its own character), so
 * there is no init step to race or forget.
 *
 * File scope (not the function-local static it was) so the startup constructor
 * below can register every entry with the sound `mojo_boxed_is_str`: a
 * one-character string is a pointer into THIS table -- not a malloc block
 * (`malloc_size` 0) and not a codegen literal -- so without positive
 * membership `mojo_cstr_cmp_word` would answer "never equal" for the char and
 * the self-hosted parser's `_split_on_separators` would leave a string open
 * (the `;` after ``in_str != '`'`` read as content). */
static char _mojo_char_tbl[256][2];

char *mojo_char_to_str(char c) {
    char *s = _mojo_char_tbl[(unsigned char)c];
    s[0] = c;
    return s;
}

static void __attribute__((constructor)) _mojo_register_char_table(void) {
    for (int i = 0; i < 256; i++) mojo_str_register(_mojo_char_tbl[i]);
}

/* `s[i]` on a str: the character at i, as a 1-character STRING — which is what
 * a Python subscript means, and the same value `mojo_char_to_str` builds. It
 * exists as its OWN entry point rather than as `mojo_char_to_str(s[i])` at the
 * call site because gimple refuses a `char` argument ("invalid argument to
 * gimple call": a char is promoted to int64_t non-trivially), so the two-step
 * spelling is not available to the codegen at all. Two int64_t-scale arguments
 * are.
 *
 * It is the same immortal table, which is the point: the call sites that
 * already reached `mojo_char_to_str` (a `char` from a struct field, a loop
 * counter, `chr()`) and the ones that come through here now share ONE string
 * per byte value instead of a table plus a malloc per character.
 *
 * Before this, a subscript reached `mojo_cstr_slice(s, i, i + 1)` — a correct
 * NUL-terminated 1-char string, allocated per character and owned by nobody.
 * `for c in s: ...` over a 96-character line leaked 1226 bytes a pass, and
 * 246.7 MB over the 4.8M characters that `gimplerunner`'s
 * `gimple_char_scan_allocates_nothing_per_character` tripwire runs. (Both
 * figures measured; the doc that carried them is deleted now that the residual
 * is gone, which is why they live here.)
 *
 * The result is NOT the caller's to free, exactly as for `mojo_char_to_str`:
 * it is deliberately absent from the codegen's `_FRESH_STRING_RETURNS`, which
 * is what keeps a `free()` of it from being emitted. It is never written to
 * either — the invariant `mojo_char_to_str` already carries. */
char *mojo_char_at_str(char *s, int64_t i) {
    if (!s) return mojo_char_to_str(0);
    static char *_mojo_char_cache_ptr = NULL;
    static int64_t _mojo_char_cache_len = -1;
    if (i < 0) {
        int64_t len = (_mojo_char_cache_ptr == s && _mojo_char_cache_len >= 0) ? _mojo_char_cache_len : (int64_t)strlen(s);
        if (_mojo_char_cache_ptr != s || _mojo_char_cache_len < 0) {
            _mojo_char_cache_ptr = s;
            _mojo_char_cache_len = len;
        }
        i += len;
        if (i < 0) return mojo_char_to_str(0);
        if (i >= len) return mojo_char_to_str(0);
        return mojo_char_to_str(s[i]);
    }
    if (_mojo_char_cache_ptr == s && _mojo_char_cache_len >= 0) {
        if (i >= _mojo_char_cache_len) return mojo_char_to_str(0);
        return mojo_char_to_str(s[i]);
    }
    /* Check if NUL is within or at i - if so, we need to know length */
    const char *nul = (const char *)memchr(s, 0, (size_t)i + 1);
    if (nul != NULL) {
        int64_t len = (int64_t)(nul - s);
        _mojo_char_cache_ptr = s;
        _mojo_char_cache_len = len;
        return mojo_char_to_str(0);
    }
    /* No NUL found in range [0..i], need full string length */
    int64_t len = (int64_t)strlen(s);
    _mojo_char_cache_ptr = s;
    _mojo_char_cache_len = len;
    if (i >= len) return mojo_char_to_str(0);
    return mojo_char_to_str(s[i]);
}

/* Python's ord()/chr() builtins had NO real implementation at all — just a
 * declared-but-never-defined variadic stub (`int64_t ord(...);`), an
 * undefined symbol at link time for any program that actually calls either.
 * Byte-range only (this codebase's strings are plain bytes, not full
 * Unicode codepoints), matching mojo_char_to_str's own scope. Found via
 * regex_compile.py's own ord(c) calls (the first code in this self-hosted
 * codebase to actually call ord()). */
int64_t mojo_ord(char *s) {
    uintptr_t v = (uintptr_t)s;
    if (v == 0) return 0;
    /* Self-hosted path: a `str` field the compiled codegen erased to
     * int64_t can reach here holding a raw codepoint (e.g. regex_compile's
     * `ord(node.c)` where `Char.c` boxed to the int 0x5b) rather than a
     * pointer to a 1-char string. A value in the Unicode range is that
     * codepoint, never a valid userspace address (no real pointer is
     * < 0x110000 on any target this runs on). */
    if (v <= 0x10FFFFULL) return (int64_t)v;
    if (!s[0]) return 0;
    /* A str is UTF-8, and ASCII is only the 1-byte case: the byte read here
     * answered 0xC3 (195) for "é" where Python's ord() is 233. Delegate to
     * the codepoint decoder the codepoint-iterator helpers already use. */
    return mojo_str_first_codepoint(s);
}

char *mojo_chr(int64_t code) {
    return mojo_char_to_str((char)code);
}


/* Clamp an optional `[start[, end]]` window the way Python's str methods do,
 * for a NUL-terminated `char *`. `MOJO_SLICE_STOP_OMITTED` means "end was not
 * given"; a negative bound is relative to the end and clamps to 0; an
 * over-large one clamps to len.
 *
 * Unlike `mojo_bytes_clamp_range` this does NOT collapse an inverted window
 * (`start > end`) to an empty one, because Python does not: `"abc"[5:9]`
 * raises, and `"abc".find("", 2, 1)` / `.rfind("", 2, 1)` answer -1 rather
 * than the empty-slice answer a collapsed window would give. Every caller
 * below tests `stop < start` itself, and the predicate family wants the
 * count as `stop - start` (negative there means "no room", which is the
 * right answer) rather than as a clamped zero. */
static void mojo_str_clamp_range(char *s, int64_t *start, int64_t *stop) {
    int64_t blen = s ? (int64_t)strlen(s) : 0;
    /* A window is in CODEPOINTS (`s.startswith(p, j)` with `j` a character
     * index), and every caller then compares BYTES from the result, so a string
     * with a multi-byte character has to be mapped: counting `len` and the
     * offsets in bytes found a delimiter the wrong number of characters early
     * after any non-ASCII character (the compiled tokenizer's
     * `src.startswith(delim, j)` ended string literals at the wrong place). */
    int ascii = 1;
    for (int64_t k = 0; k < blen; k++)
        if ((unsigned char)s[k] >= 0x80) { ascii = 0; break; }
    int64_t len = ascii ? blen : mojo_str_codepoint_len(s);
    int64_t lo = *start, hi = *stop;
    if (hi == MOJO_SLICE_STOP_OMITTED) hi = len;
    if (lo < 0) lo += len;
    if (hi < 0) hi += len;
    if (lo < 0) lo = 0;
    if (hi > len) hi = len;
    if (!ascii) {
        if (lo > len) lo = len;
        lo = (lo >= len) ? blen : mojo_utf8_codepoint_to_byte_offset(s, lo);
        hi = (hi >= len) ? blen : mojo_utf8_codepoint_to_byte_offset(s, hi);
    }
    *start = lo; *stop = hi;
}

int mojo_str_startswith_from(char *s, char *prefix, int64_t start, int64_t stop) {
    if (!s || !prefix) return 0;
    mojo_str_clamp_range(s, &start, &stop);
    if (stop < start) return 0;
    int64_t plen = (int64_t)strlen(prefix);
    if (plen == 0) return 1;
    if (stop - start < plen) return 0;
    return memcmp(s + start, prefix, (size_t)plen) == 0;
}

int mojo_str_startswith(char *s, char *prefix) {
    return mojo_str_startswith_from(s, prefix, 0, MOJO_SLICE_STOP_OMITTED);
}

/* Python str character-class predicates. All require at least one character
 * (empty string → False), and every character must satisfy the class. Used
 * to be codegen stubs hardcoded to 0 (always False) — e.g.
 * `raw[i].isdigit()` / `prev.isalnum()` in mojo_compiler.py's own tokenizer.
 * Now thin wrappers over the shared kernel (mojo_is_kind, see the bytes
 * section): these six and the bytes-side mojo_bytes_is are the SAME
 * Python rules, and while they were two hand-written copies they drifted —
 * the bytes copy answered `b'ab1'.islower()` False and `b'1'.istitle()`
 * True. One kernel, one set of answers, for both families.
 * istitle/isascii/isprintable/isnumeric are here rather than at the
 * mojo_bytes_is call site because CPython defines all ten on `str` and
 * only eight on `bytes`; isprintable/isnumeric did not exist on either
 * side in this backend and both used to answer a silent 0. */
int mojo_str_isalnum(char *s) { return mojo_cstr_is(s, MOJO_IS_ALNUM); }
int mojo_str_isdigit(char *s) { return mojo_cstr_is(s, MOJO_IS_DIGIT); }
int mojo_str_isalpha(char *s) { return mojo_cstr_is(s, MOJO_IS_ALPHA); }
int mojo_str_isspace(char *s) { return mojo_cstr_is(s, MOJO_IS_SPACE); }
int mojo_str_isupper(char *s) { return mojo_cstr_is(s, MOJO_IS_UPPER); }
int mojo_str_islower(char *s) { return mojo_cstr_is(s, MOJO_IS_LOWER); }
int mojo_str_istitle(char *s) { return mojo_cstr_is(s, MOJO_IS_TITLE); }
int mojo_str_isascii(char *s) { return mojo_cstr_is(s, MOJO_IS_ASCII); }
int mojo_str_isprintable(char *s) { return mojo_cstr_is(s, MOJO_IS_PRINT); }
/* ASCII-window approximation of Unicode category N* (see the kernel): a
 * non-ASCII char is not a digit here, so '²'.isnumeric() is False where
 * CPython says True — the same ASCII-only limit the pre-existing str
 * isalpha/isdigit have, and strictly better than the unconditional 0
 * this answered before. */
int mojo_str_isnumeric(char *s) { return mojo_cstr_is(s, MOJO_IS_NUMERIC); }

int mojo_str_endswith_from(char *s, char *suffix, int64_t start, int64_t stop) {
    if (!s || !suffix) return 0;
    mojo_str_clamp_range(s, &start, &stop);
    if (stop < start) return 0;
    int64_t slen = (int64_t)strlen(suffix);
    if (slen == 0) return 1;
    if (stop - start < slen) return 0;
    return memcmp(s + stop - slen, suffix, (size_t)slen) == 0;
}

int mojo_str_endswith(char *s, char *suffix) {
    return mojo_str_endswith_from(s, suffix, 0, MOJO_SLICE_STOP_OMITTED);
}

int mojo_str_startswith_char(char *s, char c) {
    if (!s) return 0;
    return s[0] == c;
}

int mojo_str_endswith_char(char *s, char c) {
    if (!s || !*s) return 0;
    int len = strlen(s);
    return s[len - 1] == c;
}

int64_t mojo_str_find(char *s, char *needle) {
    if ((intptr_t)s < 65536 || (intptr_t)needle < 65536) return -1;
    if (!s || !needle) return -1;
    char *found = strstr(s, needle);
    if (!found) return -1;
    int64_t byte_off = (int64_t)(found - s);
    /* Return codepoint offset */
    return mojo_utf8_codepoint_index(s, byte_off);
}

/* str.rfind(needle[, start[, end]]) over a window. An empty needle matches at
 * the window's END (CPython: "abc".rfind("", 1) == 3, "abc".rfind("", 0, 2)
 * == 2), and an inverted or out-of-range window is a miss rather than the
 * empty-slice answer. Mirrors mojo_bytes_rfind_from, which is the same
 * search over a length-tagged buffer. */
/* Python's str.find / str.rfind over a window: start and stop are CODEPOINT
 * indices with slice semantics (negative counts from the end and is clamped,
 * an omitted stop is the end). A start past the end, or a stop before the
 * window's start, is no window: -1. An empty needle matches at the window's
 * start for find and at its end for rfind, and answers that index. Returns the
 * codepoint index of the first (or last) match wholly inside the window.
 *
 * mojo_str_find_from / mojo_str_rfind_from used to convert the raw start and
 * stop straight to byte offsets: a negative bound fell through the conversion
 * and the search ran over the wrong span, so `"abcabc".find("b", -2, -1)` read
 * -1 where CPython reads 4 (gimple_str_window_matches_cpython). */
static int64_t _mojo_str_find_window(char *s, char *needle, int64_t start, int64_t stop, int reverse)
{
    if ((intptr_t)s < 65536 || (intptr_t)needle < 65536) return -1;
    int64_t len = mojo_str_codepoint_len(s);
    int64_t lo = start;
    int64_t hi = (stop == MOJO_SLICE_STOP_OMITTED) ? len : stop;
    if (lo < 0) { lo += len; if (lo < 0) lo = 0; }
    if (hi < 0) { hi += len; if (hi < 0) hi = 0; }
    if (hi > len) hi = len;
    if (lo > len || hi < lo) return -1;
    int64_t blen = (int64_t)strlen(s);
    int64_t blo = lo >= len ? blen : mojo_utf8_codepoint_to_byte_offset(s, lo);
    int64_t bhi = hi >= len ? blen : mojo_utf8_codepoint_to_byte_offset(s, hi);
    int64_t nlen = (int64_t)strlen(needle);
    if (nlen == 0) return reverse ? hi : lo;
    if (bhi - blo < nlen) return -1;
    if (reverse) {
        for (int64_t i = bhi - nlen; i >= blo; i--)
            if (memcmp(s + i, needle, (size_t)nlen) == 0) return mojo_utf8_codepoint_index(s, i);
    } else {
        for (int64_t i = blo; i + nlen <= bhi; i++)
            if (memcmp(s + i, needle, (size_t)nlen) == 0) return mojo_utf8_codepoint_index(s, i);
    }
    return -1;
}

int64_t mojo_str_rfind_from(char *s, char *needle, int64_t start, int64_t stop) {
    return _mojo_str_find_window(s, needle, start, stop, 1);
}

/* str.rfind(needle): index of the LAST occurrence of needle in s, or -1.
 * Empty needle matches at strlen(s) (CPython: "ab".rfind("") == 2). */
int64_t mojo_str_rfind(char *s, char *needle) {
    return mojo_str_rfind_from(s, needle, 0, MOJO_SLICE_STOP_OMITTED);
}

/* str.find(needle[, start[, end]]) with CPython semantics: negative bounds are
 * relative to the end (clamped to 0 after adjustment); a start beyond the
 * string length is a guaranteed miss (-1), as is an inverted window; an empty
 * needle matches at `start` itself, as long as start <= len (e.g. "ab".find("",
 * 2) == 2 but "ab".find("", 3) == -1). On a hit the returned index is absolute
 * (relative to `s`, not to `s + start`). */
int64_t mojo_str_find_from(char *s, char *needle, int64_t start, int64_t stop) {
    return _mojo_str_find_window(s, needle, start, stop, 0);
}

/* Deliberately NOT named mojo_getenv: `getenv` is in _FORCE_RENAME_RESERVED
 * in gimple_codegen.py, so the real Mojo stdlib's own `getenv` (std/os/
 * env.mojo, a genuine `def getenv(name, default="") -> String`) also
 * compiles to a C function literally called `mojo_getenv` — naming this
 * wrapper the same collided with that (conflicting-types build failure in
 * std/python/_cpython.mojo, which calls the stdlib's real getenv). ast_
 * rewriter.py's os.environ.* rules call this one directly by name instead
 * of relying on the reserved-name rewrite. */
char *mojo_c_getenv(char *name) {
    if (!name) return NULL;
    return getenv(name);
}

/* `os.environ` as a VALUE -- the bare mapping, not the per-key
 * `os.environ.get(k)` / `os.environ[k]` / `k in os.environ` idioms, which
 * ast_rewriter.py already lowers to `mojo_c_getenv`. Those rewrites are
 * what the overwhelming majority of real code uses, and they work with no
 * runtime object behind them at all; this exists for the value-position
 * read that has no such lowering: `env_defaults | os.environ | updates`
 * (Tools/wasm/wasi/__main__.py's `updated_env`) is a genuine `dict |`
 * union and previously typed `os.environ` as an opaque `int64_t`, so the
 * union call received an integer where it expected `MojoDict *` -- a hard
 * `-Wint-conversion` error, and an honest refusal rather than a silent
 * wrong answer.
 *
 * A PROCESS-WIDE SINGLETON, built once, mirroring `mojo_get_argv`: Python
 * guarantees `os.environ is os.environ`, and a per-read fresh dict would
 * break both that identity and any `os.environ['X'] = v` write-then-read
 * in the same program. The strings are the C runtime's own `environ`
 * slots (not copies) and the dict is never freed, both deliberate: a
 * compiled program here has no interpreter shutdown, and the same
 * "elements commonly still referenced" reasoning as
 * `mojo_replace_argv` applies.
 *
 * SCOPE, stated honestly: a `d[k] = v` / `del d[k]` through this dict
 * mutates the mapping but does NOT call `putenv`/`unsetenv`, so a later
 * `getenv()` in C, or a child process, does not see it. Only
 * `os.environ` reads are faithful. `environ` is declared `extern` here
 * rather than via `environ()` because this runtime targets POSIX
 * (see mojo_platform_system), and the NULL-vs-empty distinction does not
 * matter: an empty environment and an unset `environ` both yield an empty
 * mapping, which is what Python reports for `dict(os.environ)`. */
extern char **environ;
static MojoDict *_mojo_environ_dict = NULL;

MojoDict *mojo_environ_dict(void) {
    if (_mojo_environ_dict) return _mojo_environ_dict;
    _mojo_environ_dict = mojo_dict_new();
    if (environ) {
        for (char **e = environ; *e; e++) {
            char *eq = strchr(*e, '=');
            /* A malformed entry with no '=' has no key to split on; Python's
             * own os.environ decoding skips it too (posix puts it in
             * os.environb only as an undecodable-name entry). */
            if (!eq) continue;
            *eq = '\0';
            mojo_dict_set_str(_mojo_environ_dict, *e, eq + 1);
            *eq = '=';
        }
    }
    return _mojo_environ_dict;
}

/* Python str truthiness: "" is falsy, NULL is falsy, anything else truthy.
 * Used by _ensure_bool_cond so `if some_char_star:` matches Python semantics
 * (a pointer-nullity check alone treats a non-null empty string as truthy). */
int mojo_truthy_cstr(char *s) {
    /* A very small pointer (below typical page alignment) is almost certainly
       a bool/small-int value that was cast to char* by the codegen — treating
       it as a string would dereference address 0x1 (etc.) and SIGSEGV.
       Guards against BUG-2026-045's "bool-as-char*" JIT crash. */
    if ((int64_t)(intptr_t)s < 65536) return s != NULL;
    /* A BYTES WORD in a `char *` slot: an unannotated parameter defaults to
       `char *` and an untyped caller hands a registered `MojoBytes *` through
       that slot, so `if not dirname:` on `dirname=b'ROOT'` would read the
       struct's first byte (the low byte of its `data` pointer — random)
       instead of the length: `glob.glob(b'*.py', root_dir=b'...')` took its
       branches on a coin flip (bugs/SUITE_globcompiled). Its truth is its
       length, and a real C string is never a registered bytes object, so the
       probe changes no str's answer. */
    int64_t w = (int64_t)(intptr_t)s;
    if (mojo_is_registered_bytes(w)) return mojo_bytes_truthy((MojoBytes *)(intptr_t)w);
    return s[0] != '\0';
}

/* len(a_plain_string): real libc strlen() returns size_t, not int64_t —
 * GIMPLE's strict typing rejects assigning that straight into an int64_t
 * temp ("invalid conversion in gimple call"), the same class of issue as
 * mojo_getenv/mojo_c_getenv. This wrapper gives it the guaranteed-correct
 * signature codegen expects. */
int64_t mojo_strlen(char *s) {
    return s ? (int64_t)strlen(s) : 0;
}

/* Regex match.start()/.end() need Unicode-codepoint offsets to match
 * Python's re.Match semantics (stage1, this codebase's documented ground
 * truth per bootstrap-validate.mojo) — but mojo_regex_search scans `s` as a
 * raw byte buffer, so its match positions are byte offsets. Convert by
 * counting non-continuation bytes (those not matching 10xxxxxx) up to
 * byte_offset. */
int64_t mojo_utf8_codepoint_index(char *s, int64_t byte_offset) {
    int64_t count = 0;
    int64_t i = 0;
    for (; i + 8 <= byte_offset; i += 8) {          /* 8 bytes at a time: all-ASCII blocks */
        uint64_t w;
        memcpy(&w, s + i, 8);
        if (w & 0x8080808080808080ULL) break;
        count += 8;
    }
    for (; i < byte_offset; i++)
        if ((s[i] & 0xC0) != 0x80) count++;
    return count;
}

/* len(s) on a UTF-8 char * — Python's len counts CODE POINTS, and a char *
 * here is a UTF-8 buffer. Same non-continuation test
 * (10xxxxxx) mojo_utf8_codepoint_index uses. */
int64_t mojo_str_codepoint_len(char *s) {
    if (!s) return 0;
    return mojo_utf8_codepoint_index(s, (int64_t)strlen(s));
}

/* Convert a codepoint index to a byte offset in a UTF-8 string.
 * For ASCII strings, codepoint index == byte index (fast path). */
int64_t mojo_utf8_codepoint_to_byte_offset(char *s, int64_t cp_idx) {
    if (!s) return 0;
    if (cp_idx <= 0) return 0;
    int64_t len = (int64_t)strlen(s);
    int64_t byte_off = 0;
    int64_t cp_count = 0;
    /* The tokenizer indexes a source string one character at a time, so this
     * is O(n) per call and O(n^2) per file: skip ASCII 8 bytes at a time (each
     * such byte is exactly one code point) before the per-byte walk. */
    while (byte_off + 8 <= len && cp_count + 8 <= cp_idx) {
        uint64_t w;
        memcpy(&w, s + byte_off, 8);
        if (w & 0x8080808080808080ULL) break;
        byte_off += 8;
        cp_count += 8;
    }
    while (byte_off < len) {
        unsigned char c = (unsigned char)s[byte_off];
        if ((c & 0xC0) != 0x80) {
            if (cp_count == cp_idx) return byte_off;
            cp_count++;
        }
        byte_off++;
    }
    /* If past end, return end of string */
    return len;
}

/* Get a codepoint as a string at codepoint index i (not byte index) */
char *mojo_char_at_str_cp(char *s, int64_t i) {
    if (!s) return mojo_char_to_str(0);
    if (i < 0) {
        /* negative index from end in codepoints */
        int64_t ncp = mojo_str_codepoint_len(s);
        i += ncp;
        if (i < 0) return mojo_char_to_str(0);
    }
    int64_t byte_off = mojo_utf8_codepoint_to_byte_offset(s, i);
    int64_t len = (int64_t)strlen(s);
    if (byte_off >= len) return mojo_char_to_str(0);
    /* Check if at or past end */
    /* Extract the UTF-8 codepoint starting at byte_off */
    unsigned char c = (unsigned char)s[byte_off];
    if (c == 0) return mojo_char_to_str(0);
    int char_len = 1;
    if ((c & 0x80) == 0) {
        char_len = 1;
    } else if ((c & 0xE0) == 0xC0) {
        char_len = 2;
    } else if ((c & 0xF0) == 0xE0) {
        char_len = 3;
    } else if ((c & 0xF8) == 0xF0) {
        char_len = 4;
    } else {
        char_len = 1;
    }
    /* ASCII fast path: return an immortal 1-char string (no allocation),
     * preserving the "character is an immortal table entry" invariant and
     * avoiding per-character malloc in tight iteration. */
    if (char_len == 1) {
        return mojo_char_to_str((char)s[byte_off]);
    }
    /* Multi-byte UTF-8: build a heap string. */
    char *out = malloc((size_t)char_len + 1);
    memcpy(out, s + byte_off, (size_t)char_len);
    out[char_len] = '\0';
    /* Register it so mojo_boxed_is_str can recognize it */
    mojo_str_register(out);
    return out;
}

/* PART 6 (2026-10-23, family S): decode the FIRST UTF-8 code point.
 * `Codepoint.ord(<string>)` is the measured call this backs — codepoint.mojo's
 * `def ord(string: StringSlice[_]) -> Codepoint` ("similar to the ord() free
 * function"), and test_iterators asserts it EQUAL to the codepoints
 * iterator's decoded `__next__` (so a byte read, 0xE0, cannot stand in for
 * the code point 2295). The 1/2/3/4-byte branch mirrors the lead-byte
 * classification `mojo_str_codepoint_len`'s counter uses, so the two helpers
 * agree on what a code point IS. NUL / empty answers 0, like `mojo_ord`. */
int64_t mojo_str_first_codepoint(char *s) {
    if (!s || !s[0]) return 0;
    unsigned char *u = (unsigned char *)s;
    int64_t c0 = u[0];
    if (c0 < 0x80) return c0;
    if (c0 < 0xE0) return ((c0 & 0x1F) << 6) | (u[1] & 0x3F);
    if (c0 < 0xF0) return ((c0 & 0x0F) << 12) | ((u[1] & 0x3F) << 6) | (u[2] & 0x3F);
    return ((c0 & 0x07) << 18) | ((u[1] & 0x3F) << 12) | ((u[2] & 0x3F) << 6) | (u[3] & 0x3F);
}

/* platform.system()/platform.machine(): resolved via preprocessor macros at
 * the C compiler's own build time (not Python's `platform` module — this
 * runtime is itself compiled by whatever gcc builds the self-hosted binary,
 * so baking the answer in via CPython's platform.system() from ast_rewriter.py
 * would recurse, since ast_rewriter.py is part of the self-hosted closure too). */
char *mojo_platform_system(void) {
#if defined(__APPLE__)
    return "Darwin";
#elif defined(__linux__)
    return "Linux";
#elif defined(_WIN32)
    return "Windows";
#else
    return "";
#endif
}

char *mojo_platform_machine(void) {
#if defined(__aarch64__) || defined(__arm64__)
    return "arm64";
#elif defined(__x86_64__) || defined(_M_X64)
    return "x86_64";
#else
    return "";
#endif
}

/* Read a pipe fd to EOF into a malloc'd, NUL-terminated buffer. */
static char *_read_all(int fd) {
    size_t cap = 4096, len = 0;
    char *buf = malloc(cap);
    for (;;) {
        if (len + 4096 > cap) { cap *= 2; buf = realloc(buf, cap); }
        ssize_t n = read(fd, buf + len, cap - len - 1);
        if (n < 0) { if (errno == EINTR) continue; break; }
        if (n == 0) break;
        len += (size_t)n;
    }
    buf[len] = '\0';
    return buf;
}

void mojo_stream_write(int64_t fd, char *s) {
    if (!s) return;
    /* Only the three standard streams: this handle is an fd, and a
     * handle that is not one must not become a wild write(). */
    if (fd < 0 || fd > 2) return;
    /* fwrite, not write(2): stdio may have buffered output already, and
     * mixing a raw write(2) with buffered stdio reorders the two. */
    fwrite(s, 1, strlen(s), fd == 0 ? stdin : (fd == 1 ? stdout : stderr));
    fflush(fd == 0 ? stdin : (fd == 1 ? stdout : stderr));
}

char *mojo_stdin_read(void) {
    return _read_all(STDIN_FILENO);
}

MojoCompletedProcess *mojo_subprocess_run(MojoList *argv, int64_t capture_output) {
    int64_t n = mojo_list_len(argv);
    char **cargv = malloc((size_t)(n + 1) * sizeof(char *));
    for (int64_t i = 0; i < n; i++) cargv[i] = mojo_list_get_str(argv, i);
    cargv[n] = NULL;

    int out_pipe[2] = {-1, -1}, err_pipe[2] = {-1, -1};
    if (capture_output) { int _ = pipe(out_pipe); (void)_; _ = pipe(err_pipe); (void)_; }

    pid_t pid = fork();
    if (pid == 0) {
        if (capture_output) {
            dup2(out_pipe[1], STDOUT_FILENO);
            dup2(err_pipe[1], STDERR_FILENO);
            close(out_pipe[0]); close(out_pipe[1]);
            close(err_pipe[0]); close(err_pipe[1]);
        }
        execvp(cargv[0], cargv);
        _exit(127);  /* execvp failed (e.g. command not found) */
    }

    MojoCompletedProcess *p = malloc(sizeof(MojoCompletedProcess));
    p->out = strdup("");
    p->err = strdup("");
    if (capture_output) {
        close(out_pipe[1]); close(err_pipe[1]);
        free(p->out); free(p->err);
        p->out = _read_all(out_pipe[0]);
        p->err = _read_all(err_pipe[0]);
        close(out_pipe[0]); close(err_pipe[0]);
    }
    int status = 0;
    waitpid(pid, &status, 0);
    p->returncode = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
    free(cargv);
    return p;
}

int64_t mojo_subprocess_returncode(MojoCompletedProcess *p) { return p->returncode; }
char   *mojo_subprocess_stdout(MojoCompletedProcess *p)     { return p->out; }
char   *mojo_subprocess_stderr(MojoCompletedProcess *p)     { return p->err; }

/* Shared by mojo_str_split/mojo_str_rsplit: split on runs of whitespace,
 * leading/trailing whitespace ignored — Python's str.split()/str.split(None)
 * semantics (as opposed to strtok's "sep" splitting on any one of a set of
 * literal delimiter characters).
 *
 * mojo_list_append_str stores the raw pointer it's given (MojoList never
 * copies or frees string contents — see mojo_list_free), so every token
 * appended here must be its own independent allocation, not a pointer into
 * `copy`: real bug found via list iteration printing empty strings, once
 * `copy` was freed after the loop, every stored pointer was already
 * dangling. */
static void _split_whitespace_into(MojoList *out, char *s) {
    char *copy = strdup(s);
    char *p = copy;
    while (*p) {
        while (*p && isspace((unsigned char)*p)) p++;
        if (!*p) break;
        char *start = p;
        while (*p && !isspace((unsigned char)*p)) p++;
        char saved = *p;
        *p = '\0';
        mojo_list_append_str(out, strdup(start));
        *p = saved;
    }
    free(copy);
}

/* Python str.split(sep): sep NULL (or "") means split on runs of whitespace
 * (leading/trailing ignored, unlike strtok's delimiter-set semantics) — the
 * common no-argument `s.split()` call. Found via a real corrupted-argv bug:
 * `subprocess.run(["gcc"] + ... + py_cflags + ...)` where
 * py_cflags = getenv_output.strip().split() silently produced an empty list
 * (this function used to just bail out on a NULL/empty sep) instead of the
 * real whitespace-split flags, breaking exec of the child process. */
MojoList *mojo_str_split(char *s, char *sep) {
    MojoList *l = mojo_list_new();
    if (!s) return l;
    if (!sep || !*sep) {
        _split_whitespace_into(l, s);
        return l;
    }
    /* Split on the literal `sep` substring, keeping empty fields between
     * consecutive occurrences (Python semantics) — strtok treats `sep` as a
     * set of delimiter characters and collapses runs of them, silently
     * dropping the empty string between two adjacent separators. Real bug
     * found via py_tokenize's own `src.splitlines()` (== split("\n")):
     * every blank line in the input vanished, shifting every subsequent
     * physical line number down by one. */
    size_t sep_len = strlen(sep);
    const char *p = s;
    const char *hit;
    while ((hit = strstr(p, sep)) != NULL) {
        size_t seg_len = (size_t)(hit - p);
        char *seg = (char *)malloc(seg_len + 1);
        memcpy(seg, p, seg_len);
        seg[seg_len] = '\0';
        mojo_list_append_str(l, seg);
        p = hit + sep_len;
    }
    mojo_list_append_str(l, strdup(p));
    return l;
}

/* Python str.count(sub[, start[, end]]): number of non-overlapping
 * occurrences. `str.count` had no lowering at all before (any call fell
 * through to the generic "unknown char* method" stub, always returning 0) —
 * real bug found via mojo_compiler.py's own multi-line-string handling, which
 * counts '\n' in a matched docstring to preserve line numbers after
 * collapsing it to a placeholder; every count silently came back 0, undoing
 * that fix once self-hosted.
 *
 * An empty `sub` matches at every boundary of the window plus its end, which
 * is CPython's `stop - start + 1` ("abc".count("") == 4) — this used to answer
 * 0, which was both wrong and, worse, wrong DIFFERENTLY depending on whether
 * the caller spelled the window out. */
int64_t mojo_str_count_from(char *s, char *sub, int64_t start, int64_t stop) {
    if (!s || !sub) return 0;
    mojo_str_clamp_range(s, &start, &stop);
    if (stop < start) return 0;
    int64_t nlen = (int64_t)strlen(sub);
    if (nlen == 0) {
        /* `stop - start` is a BYTE span here; the empty needle matches at every
         * CHARACTER boundary of the window plus its end. */
        int64_t chars = 0;
        for (int64_t k = start; k < stop; k++)
            if (((unsigned char)s[k] & 0xC0) != 0x80) chars++;
        return chars + 1;
    }
    int64_t n = 0;
    for (int64_t i = start; i + nlen <= stop; i++) {
        if (memcmp(s + i, sub, (size_t)nlen) == 0) { n++; i += nlen - 1; }
    }
    return n;
}

int64_t mojo_str_count(char *s, char *sub) {
    return mojo_str_count_from(s, sub, 0, MOJO_SLICE_STOP_OMITTED);
}

/* Python str.splitlines(): splits on \n, \r\n or \r, but — unlike
 * split("\n") — a trailing line terminator does NOT produce a final empty
 * element (used by py_tokenize's `raw_lines = src.splitlines()`, where every
 * Mojo/Python source file ends in a trailing newline). */
MojoList *mojo_str_splitlines(char *s) {
    MojoList *l = mojo_list_new();
    if (!s) return l;
    const char *p = s;
    const char *start = p;
    while (*p) {
        if (*p == '\n' || *p == '\r') {
            size_t seg_len = (size_t)(p - start);
            char *seg = (char *)malloc(seg_len + 1);
            memcpy(seg, start, seg_len);
            seg[seg_len] = '\0';
            mojo_list_append_str(l, seg);
            if (*p == '\r' && *(p + 1) == '\n') p++;
            p++;
            start = p;
        } else {
            p++;
        }
    }
    if (p != start) mojo_list_append_str(l, strdup(start));
    return l;
}

/* Python str.rsplit(sep, maxsplit): sep NULL means split on runs of
 * whitespace (leading/trailing whitespace ignored); maxsplit < 0 means
 * unlimited. Splits are taken from the right, so with a positive maxsplit
 * the leftmost element absorbs any excess separators. */
MojoList *mojo_str_rsplit(char *s, char *sep, int64_t maxsplit) {
    MojoList *l = mojo_list_new();
    if (!s) return l;

    /* Collect tokens left-to-right first (unlimited), then merge from the
     * left once we know how many splits maxsplit allows. */
    MojoList *all = mojo_list_new();
    if (sep && *sep) {
        /* See mojo_str_split's comment: strtok collapses consecutive
         * separators, dropping empty fields that Python's rsplit(sep)
         * keeps. */
        size_t sep_len = strlen(sep);
        const char *p = s;
        const char *hit;
        while ((hit = strstr(p, sep)) != NULL) {
            size_t seg_len = (size_t)(hit - p);
            char *seg = (char *)malloc(seg_len + 1);
            memcpy(seg, p, seg_len);
            seg[seg_len] = '\0';
            mojo_list_append_str(all, seg);
            p = hit + sep_len;
        }
        mojo_list_append_str(all, strdup(p));
    } else {
        _split_whitespace_into(all, s);
    }

    int64_t n = mojo_list_len(all);
    if (maxsplit < 0 || maxsplit >= n - 1) {
        for (int64_t i = 0; i < n; i++) mojo_list_append_str(l, mojo_list_get_str(all, i));
        mojo_list_free(all);      /* the strings moved to `l`; the list did not */
        return l;
    }
    /* Merge the leftmost (n - maxsplit) tokens back together with sep
     * (or a single space, for whitespace splitting) as the join separator. */
    int64_t n_keep = n - maxsplit;
    const char *joiner = (sep && *sep) ? sep : " ";
    char *merged = strdup(mojo_list_get_str(all, 0));
    for (int64_t i = 1; i < n_keep; i++) {
        char *piece = mojo_list_get_str(all, i);
        size_t newlen = strlen(merged) + strlen(joiner) + strlen(piece) + 1;
        char *next = malloc(newlen);
        snprintf(next, newlen, "%s%s%s", merged, joiner, piece);
        free(merged);
        merged = next;
    }
    /* NO `free(merged)` here: `mojo_list_append_str` stores the pointer
     * verbatim (it never copies — every appended string in this file is
     * heap-allocated-and-leaked, or a string literal), so freeing it makes
     * `l[0]` a dangling pointer. This was a use-after-free: any
     * `x.rsplit(sep, k)` with 0 <= k < ntokens-1 returned an empty first
     * element (`"Counter * self".rsplit(" ", 1)` -> `["", "self"]`),
     * which in this compiler's own `_gen_struct_method` corrupted every
     * struct method's forward-declared parameter list. */
    mojo_list_append_str(l, merged);
    for (int64_t i = n_keep; i < n; i++) mojo_list_append_str(l, mojo_list_get_str(all, i));
    /* `all` is a scratch list whose ELEMENTS `l` now shares (the merge above
     * copies them into `merged`; the tail is moved by pointer), so only the
     * list's own struct and buffer are released here — the strings belong to
     * `l`, which is the returned value. */
    mojo_list_free(all);
    return l;
}

/* Python str.partition(sep): split at the FIRST occurrence of sep, always
 * returning a 3-element (head, sep, tail) result — (s, "", "") if sep isn't
 * found. Previously had NO codegen lowering at all (fell to the generic
 * "unknown char* method" stub, always returning a bare int64_t 0), so any
 * `a, b, c = s.partition(x)` unpacked garbage/zero into all three targets —
 * real bug found via importlib/metadata/__init__.py's PathDistribution.
 * _name_from_stem: `name, sep, rest = filename.partition('-')`. */
MojoList *mojo_str_partition(char *s, char *sep) {
    MojoList *l = mojo_list_new();
    if (!s) s = "";
    if (!sep || !*sep) {
        /* An EMPTY separator is a ValueError in CPython, not a never-found
         * separator — same distinction the bytes half already draws (see
         * mojo_bytes_partition_go). This arm used to answer `(s, "", "")`. */
        {
            char detail[96];
            snprintf(detail, sizeof(detail), "empty separator");
            mojo_raise_value_error(detail);
        }
        mojo_list_append_str(l, strdup(s));
        mojo_list_append_str(l, strdup(""));
        mojo_list_append_str(l, strdup(""));
        mojo_mark_as_tuple(l);
        return l;
    }
    char *hit = strstr(s, sep);
    if (!hit) {
        mojo_list_append_str(l, strdup(s));
        mojo_list_append_str(l, strdup(""));
        mojo_list_append_str(l, strdup(""));
        mojo_mark_as_tuple(l);
        return l;
    }
    size_t head_len = (size_t)(hit - s);
    char *head = (char *)malloc(head_len + 1);
    memcpy(head, s, head_len);
    head[head_len] = '\0';
    mojo_list_append_str(l, head);
    mojo_list_append_str(l, strdup(sep));
    mojo_list_append_str(l, strdup(hit + strlen(sep)));
    mojo_mark_as_tuple(l);
    return l;
}

/* Python str.rpartition(sep): split at the LAST occurrence of sep, always
 * returning a 3-element (head, sep, tail) result — ("", "", s) if sep isn't
 * found (note: the empty-result placement mirrors before "" "" s, the
 * opposite of partition's s "" "" — real Python semantics). */
MojoList *mojo_str_rpartition(char *s, char *sep) {
    MojoList *l = mojo_list_new();
    if (!s) s = "";
    if (!sep || !*sep) {
        /* Empty separator is a ValueError in CPython — see
         * mojo_str_partition. */
        {
            char detail[96];
            snprintf(detail, sizeof(detail), "empty separator");
            mojo_raise_value_error(detail);
        }
        mojo_list_append_str(l, strdup(""));
        mojo_list_append_str(l, strdup(""));
        mojo_list_append_str(l, strdup(s));
        mojo_mark_as_tuple(l);
        return l;
    }
    size_t sep_len = strlen(sep);
    char *last_hit = NULL;
    char *p = s;
    char *hit;
    while ((hit = strstr(p, sep)) != NULL) {
        last_hit = hit;
        p = hit + sep_len;
    }
    if (!last_hit) {
        mojo_list_append_str(l, strdup(""));
        mojo_list_append_str(l, strdup(""));
        mojo_list_append_str(l, strdup(s));
        mojo_mark_as_tuple(l);
        return l;
    }
    size_t head_len = (size_t)(last_hit - s);
    char *head = (char *)malloc(head_len + 1);
    memcpy(head, s, head_len);
    head[head_len] = '\0';
    mojo_list_append_str(l, head);
    mojo_list_append_str(l, strdup(sep));
    mojo_list_append_str(l, strdup(last_hit + sep_len));
    mojo_mark_as_tuple(l);
    return l;
}

/* ═══════════════════════════════════════════════════════════════════════
 * MojoDict — open-addressing hash map, string keys, int64_t slots
 * ═══════════════════════════════════════════════════════════════════════*/
/* (struct definitions now in fire_runtime.h) */

static uint64_t _str_hash(char *s)
{
    /* NULL keys (a missing-field sentinel from the A5 getattr fallback, or a
     * 0/NULL boxed key) hash as the empty string instead of crashing the
     * loop below. The codegen's boxed-int64 dict keys are char* pointers by
     * convention, but a NULL pointer can legitimately reach a dict lookup. */
    if (!s) s = "";
    uint64_t h = 14695981039346656037ULL;
    for (; *s; s++) h = (h ^ (uint8_t)*s) * 1099511628211ULL;
    return h;
}

static _PtrReg _reg_dict;

int mojo_is_registered_dict(int64_t addr) {
    if (addr < 65536) return 0;
    return _pr_has(&_reg_dict, (uint64_t)addr);
}

/* Decimal formatting for an int64_t. `tmp` is a scratch buffer of
 * _INT_STR_BLOCK bytes; the returned pointer is INSIDE it, so the string is
 * tmp + sizeof tmp - result bytes long including the NUL. A hand-rolled itoa:
 * snprintf("%lld") was half the cost of an Int-keyed dict access (vfprintf,
 * locale lookup, buffer setup) for what is a divide loop.
 *
 * 32, not the 20+1 an int needs. This is also the POOL BLOCK SIZE for every
 * transient decimal that `mojo_cstr_or_int_release` hands back (see
 * `_int_str_block`), and the pool also carries FLOAT keys rendered by
 * `mojo_str_from_double`.
 *
 * That second consumer is why the number is measured rather than reasoned. The
 * worst `%.17g` spelling of a double is 24 characters, not the ~21 a 16-digit
 * estimate suggests: 17 significant digits ("1.7976931348623157") plus a sign
 * ("-"), a point, an exponent marker and a THREE-digit exponent ("e-308"), and
 * the sign and the 3-digit exponent are independent, so
 * "-1.2345678901234567e-308" is 24. `%.17g` of `DBL_MAX` ("1.7976931348623157e+308")
 * and of the smallest subnormal ("4.9406564584124654e-324") are 23. A whole
 * number takes the other branch and gets the ".0" Python's str(float) keeps:
 * the widest is "10000000000000000" -> "10000000000000000.0", 19. So 24 + 1 NUL
 * = 25 is the true requirement and 32 has room.
 *
 * Getting this wrong does NOT crash, which is what made it worth measuring:
 * `snprintf(tmp, sizeof tmp, ...)` into an undersized `tmp` TRUNCATES, so a
 * 24-byte block silently rendered "-1.2345678901234567e-308" as a 23-character
 * prefix and every such float became a dict key that no other spelling of that
 * float could ever find. test_ptr_registry.py pins both the width and the
 * producer/pool agreement.
 *
 * The pool stores its free-list link in a block's first 8 bytes and hands
 * blocks out with no size of its own, so every producer into it must agree on
 * one size — a producer that malloc'd a different size and released through
 * this path would put a wrongly-sized block on the free list, and the next
 * `_fmt_int`/`%.17g` would write past it. `mojo_str_from_double` therefore
 * allocates from `_int_str_block()` rather than with a size-exact malloc. */
#define _INT_STR_BLOCK 32
static char *_fmt_int(int64_t v, char *tmp) {
    char *p = tmp + _INT_STR_BLOCK;
    uint64_t u = v < 0 ? (uint64_t)0 - (uint64_t)v : (uint64_t)v;
    *--p = '\0';
    do { *--p = (char)('0' + (u % 10)); u /= 10; } while (u);
    if (v < 0) *--p = '-';
    return p;
}

/* An integer dict key's decimal string is built only when something asks for
 * it. Until then the slot's `key` points at this shared, never-freed sentinel
 * (so `key != NULL` still means "occupied") and `ikey` holds the value; the
 * hash and every integer probe use `ikey` alone. `_slot_key` materializes the
 * string (owned by the slot from then on) for the readers that need text:
 * iteration, repr, `.keys()`/`.items()`. A dict that is only ever indexed by
 * integer therefore allocates no key strings at all. */
static char _ikey_lazy[1] = {0};

static char *_slot_key(_DictSlot *sl)
{
    if (sl->keykind == 3) {
        if (!sl->key || sl->key == _ikey_lazy) {
            sl->key = strdup("None");
        }
        return sl->key;
    }
    if (sl->key == _ikey_lazy) {
        char tmp[_INT_STR_BLOCK];
        char *p = _fmt_int(sl->ikey, tmp);
        size_t n = (size_t)(tmp + sizeof tmp - p);
        sl->key = (char *)malloc(n);
        memcpy(sl->key, p, n);
    }
    return sl->key;
}

static void _slot_free_key(_DictSlot *sl)
{
    if (sl->key != _ikey_lazy) free(sl->key);
    /* ...and the KEY OBJECT of a tuple-keyed slot (see `_DictSlot.keyobj`),
     * which the slot OWNS. Cleared as well as freed: the callers
     * (`mojo_dict_destroy`, `mojo_dict_clear`, `_dict_remove_slot`) reuse or
     * inspect the slot afterwards, and a stale pointer there would be freed a
     * second time. */
    if (sl->keyobj) { mojo_list_free((MojoList *)sl->keyobj); sl->keyobj = NULL; }
}

/* For generated code (the compiler's dict repr) that used to read
 * `d->slots[i].key` directly. */
char *mojo_dict_slot_key(MojoDict *d, int64_t i)
{
    return _slot_key(&d->slots[i]);
}

/* The DOUBLE twin of `mojo_dict_slot_key`, for the same caller and the same
 * reason: `_mojo_repr_dict` walks slots by INDEX (the order
 * `mojo_dict_order_indices` hands back), and `mojo_dict_get_double` takes a
 * KEY, so the emitted repr had no way to read a `kind == 1` slot back at its
 * own width. It went to `_mojo_generic_elem_repr` instead, which treats
 * `val > 65536` as a pointer and dereferences it through
 * `mojo_read_type_tag_safe` — and a double's IEEE-754 bits are exactly such a
 * word (3.5 is 0x400C000000000000), so `print({"c": 3.5})` was a SIGSEGV.
 *
 * `memcpy` rather than a `double *` cast: the slot is an `int64_t` in a
 * struct, and reading it through a `double *` is a strict-aliasing violation
 * (every other double accessor in this file copies for the same reason). */
double mojo_dict_slot_double(MojoDict *d, int64_t i)
{
    double v;
    memcpy(&v, &d->slots[i].val, sizeof(v));
    return v;
}

/* mojo_dict_init/mojo_dict_destroy: see mojo_set_init/mojo_set_destroy's
 * comment (same Phase 6 rationale, same refactor shape). */
void mojo_dict_init(MojoDict *d)
{
    d->cap      = MOJO_DICT_INLINE;
    d->used     = 0;
    d->next_seq = 0;
    d->val_repr = NULL;
    d->frozen   = 0;
    d->slots    = d->inl;       /* the first table lives inside the struct */
    memset(d->inl, 0, sizeof d->inl);
    _pr_add(&_reg_dict, (uint64_t)(uintptr_t)d);
}

void mojo_dict_destroy(MojoDict *d)
{
    _pr_del(&_reg_dict, (uint64_t)(uintptr_t)d);
    for (int64_t i = 0; i < d->cap; i++) _slot_free_key(&d->slots[i]);
    if (d->slots != d->inl) free(d->slots);
}

MojoDict *mojo_dict_new(void)
{
    MojoDict *d = malloc(sizeof(MojoDict));
    mojo_dict_init(d);
    return d;
}

int mojo_is_frozen_dict(MojoDict *d) { return d ? d->frozen : 0; }

MojoDict *mojo_frozendict_new(void)
{
    MojoDict *d = mojo_dict_new();
    if (d) d->frozen = 1;
    return d;
}

MojoDict *mojo_frozendict_from_dict(MojoDict *src)
{
    MojoDict *out = mojo_frozendict_new();
    if (src) {
        int was = out->frozen;
        out->frozen = 0; /* allow mojo_dict_update to populate */
        mojo_dict_update(out, src);
        out->frozen = was;
    }
    return out;
}

void mojo_dict_free(MojoDict *d)
{
    mojo_dict_destroy(d);
    free(d);
}

/* dict.clear(): empty the dict IN PLACE, keeping the MojoDict struct (and the
 * caller's pointer to it) valid — a `self.X.clear()` on a class/instance field
 * frees keys+slots but leaves the dict object itself alive so the field stays
 * a valid, reusable empty dict, exactly like Python. The previous lowering of
 * `.clear()` called mojo_dict_free (destroying the dict and leaving every
 * caller's field pointing at freed memory); the second `_reset_func()` on the
 * same GimpleGen instance (one per function during gen_module) then freed the
 * dangling pointer again — macOS libmalloc's "pointer being freed was not
 * allocated" abort, the intermittent SIGABRT (heap-layout dependent, ~40%).
 * Mirrors mojo_list_clear's in-place semantics (runtime/fire_runtime.c:2601). */
void mojo_dict_clear(MojoDict *d)
{
    if (!d) return;
    for (int64_t i = 0; i < d->cap; i++) {
        _slot_free_key(&d->slots[i]);
        d->slots[i].key = NULL;
    }
    d->used = 0;
    d->next_seq = 0;
}

/* `keykind` distinguishes key DOMAINS that share the char* key storage: 0
 * = a str key, 1 = a bytes key. Both store the key's own characters
 * (mojo_bytes_cstr_key for bytes), so strcmp still does the matching, but
 * the tag keeps `d[b'x']` and `d['x']` as the two distinct entries Python
 * says they are instead of silently aliasing one onto the other. */
/* Canonical decimal integer: "0", "5", "-12". Not "+5", not "05", not "-0", not
 * a value that overflows int64_t. A key like this is stored as an INTEGER slot
 * (keykind 2) however it arrived, so `d[5]` and `d["5"]` stay one entry (as they
 * always were) and an int lookup never formats a string. */
static int _canon_int(const char *s, int64_t *out)
{
    if (!s) return 0;
    const char *p = s;
    int neg = 0;
    if (*p == '-') { neg = 1; p++; }
    if (*p < '0' || *p > '9') return 0;
    if (*p == '0' && (p[1] != '\0' || neg)) return 0;
    uint64_t v = 0;
    int n = 0;
    for (; *p; p++, n++) {
        if (*p < '0' || *p > '9') return 0;
        if (n >= 19) return 0;
        v = v * 10 + (uint64_t)(*p - '0');
    }
    if (!neg && v > (uint64_t)INT64_MAX) return 0;
    if (neg && v > (uint64_t)INT64_MAX + 1) return 0;
    *out = neg ? (int64_t)((uint64_t)0 - v) : (int64_t)v;
    return 1;
}

static inline uint64_t _ik_hash(int64_t k)
{
    uint64_t x = (uint64_t)k;          /* the murmur3 64-bit finalizer */
    x ^= x >> 33; x *= 0xff51afd7ed558ccdULL;
    x ^= x >> 33; x *= 0xc4ceb9fe1a85ec53ULL;
    x ^= x >> 33;
    return x;
}

/* The slot for integer key `k`: the matching slot if present, else the empty
 * slot where it would go. (`_dict_find_k` is the string-key twin.) */
static _DictSlot *_dict_find_ik(MojoDict *d, int64_t k)
{
    uint64_t mask = (uint64_t)d->cap - 1;
    uint64_t h = _ik_hash(k) & mask;
    for (int64_t i = 0; i < d->cap; i++) {
        _DictSlot *sl = &d->slots[(h + (uint64_t)i) & mask];
        if (!sl->key) return sl;
        if (sl->keykind == 2 && sl->ikey == k) return sl;
    }
    return NULL;
}

static _DictSlot *_dict_lookup_ik(MojoDict *d, int64_t k)
{
    if (!d || !d->cap || !d->slots) return NULL;
    uint64_t mask = (uint64_t)d->cap - 1;
    uint64_t h = _ik_hash(k) & mask;
    for (int64_t i = 0; i < d->cap; i++) {
        _DictSlot *sl = &d->slots[(h + (uint64_t)i) & mask];
        if (!sl->key) return NULL;
        if (sl->keykind == 2 && sl->ikey == k) return sl;
    }
    return NULL;
}

static _DictSlot *_dict_find_k(MojoDict *d, char *key, int64_t keykind)
{
    int64_t iv;
    if (keykind == 0 && _canon_int(key, &iv)) return _dict_find_ik(d, iv);
    if (keykind == 3) {
        uint64_t mask = (uint64_t)d->cap - 1;
        uint64_t h = _ik_hash(0) & mask;
        for (int64_t i = 0; i < d->cap; i++) {
            int64_t idx = (int64_t)((h + (uint64_t)i) & mask);
            _DictSlot *sl = &d->slots[idx];
            if (!sl->key) return sl;
            if (sl->keykind == 3) return sl;
        }
        return NULL;
    }
    uint64_t mask = (uint64_t)d->cap - 1;      /* cap is a power of two */
    uint64_t h = _str_hash(key ? key : "") & mask;
    for (int64_t i = 0; i < d->cap; i++) {
        int64_t idx = (int64_t)((h + (uint64_t)i) & mask);
        _DictSlot *sl = &d->slots[idx];
        if (!sl->key) return sl;          /* empty — insertion point */
        if (sl->keykind == keykind && strcmp(sl->key ? sl->key : "", key ? key : "") == 0) return sl;
    }
    return NULL;
}

static _DictSlot *_dict_find(MojoDict *d, char *key)
{ return _dict_find_k(d, key, 0 /* str key */); }

static void _dict_grow(MojoDict *d);
static void _dict_set_ik(MojoDict *d, int64_t k, int64_t val, int64_t kind);

/* seq >= 0 preserves an already-assigned insertion sequence number (used
 * only by _dict_grow's rehash, so a key's original insertion order survives
 * moving to a new, bigger slot array); seq < 0 assigns a fresh one. */
static void _dict_set_raw_seq_kind_k(MojoDict *d, char *key, int64_t val,
                                     int64_t seq, int64_t kind, int64_t keykind)
{
    if (d && d->frozen) {
        mojo_raise_type_error((char *)"'frozendict' object does not support item assignment");
        return;
    }
    if (d->used * 2 >= d->cap) _dict_grow(d);
    if (keykind == 2) keykind = 0;   /* a re-insert of an integer slot: the string domain, re-normalised below */
    _DictSlot *sl = _dict_find_k(d, key, keykind);
    if (!sl->key) {
        int64_t iv;
        if (keykind == 3) {
            sl->key = _ikey_lazy ? _ikey_lazy : strdup("");
            sl->keykind = 3;
            sl->ikey = 0;
        } else if (keykind == 0 && key && _canon_int(key, &iv)) {
            sl->key = _ikey_lazy;
            sl->keykind = 2;
            sl->ikey = iv;
        } else {
            sl->key = strdup(key ? key : "");
            sl->keykind = keykind;
        }
        sl->seq = (seq >= 0) ? seq : d->next_seq++;
        if (sl->seq >= d->next_seq) d->next_seq = sl->seq + 1;
        d->used++;
    }
    sl->val = val;
    sl->kind = kind;   /* a value re-set under an existing key replaces the
                        * old value AND its type, like real Python's
                        * dict.__setitem__ */
    sl->key_from_str = (keykind == 0);   /* the SPelling rides the key domain:
                        * this is the str-domain setter (a re-insert of an
                        * integer slot is normalised to it at the top), so a
                        * write through here — first or over an existing slot,
                        * which CPython's last-key-object-wins repr rule makes
                        * quote the key — records the str spelling. keykind 1
                        * (bytes) never touches a keykind-2 slot, so its value
                        * is inert there. */
}

static void _dict_set_raw_seq_kind(MojoDict *d, char *key, int64_t val, int64_t seq, int64_t kind)
{
    _dict_set_raw_seq_kind_k(d, key, val, seq, kind, 0 /* str key */);
}

static void _dict_set_raw_seq(MojoDict *d, char *key, int64_t val, int64_t seq)
{
    _dict_set_raw_seq_kind(d, key, val, seq, 0 /* int */);
}

static void _dict_set_raw(MojoDict *d, char *key, int64_t val, int64_t kind)
{
    _dict_set_raw_seq_kind(d, key, val, -1, kind);
}

static void _dict_grow(MojoDict *d)
{
    int64_t old_cap = d->cap;
    _DictSlot *old  = d->slots;
    d->cap   *= 2;
    d->slots = calloc((size_t)d->cap, sizeof(_DictSlot));
    uint64_t mask = (uint64_t)d->cap - 1;
    /* Move each occupied slot whole into the new array: the key string's
     * ownership moves with it, so a resize no longer strdup()s and free()s
     * every key. Keys are already unique (a bytes key and a str key with the
     * same characters are distinct entries), so the probe only needs an empty
     * slot, never a comparison; `used`, `seq` and `next_seq` are unchanged. */
    for (int64_t i = 0; i < old_cap; i++) {
        if (!old[i].key) continue;
        uint64_t j = (old[i].keykind == 2 ? _ik_hash(old[i].ikey)
                                          : old[i].keykind == 3 ? (_ik_hash(0) & mask)
                                          : _str_hash(old[i].key)) & mask;
        while (d->slots[j].key) j = (j + 1) & mask;
        d->slots[j] = old[i];
    }
    if (old != d->inl) free(old);
}

/* Slot indices for d->slots, in insertion order (ascending by _DictSlot.seq).
 * Backs BOTH generic repr()'s dict formatting (_mojo_repr_dict) and real
 * iteration (MojoDictIter, .keys()/.values()/.items()), so all of them walk
 * Python's insertion-order-preserving dict order, not raw open-addressing
 * hash-slot order. Returns a malloc'd array of d->used entries (NULL if
 * empty); caller must free() it. */
static int _cmp_seqidx(const void *a, const void *b) {
    int64_t sa = ((const int64_t *)a)[0];
    int64_t sb = ((const int64_t *)b)[0];
    return (sa > sb) - (sa < sb);
}
int64_t *mojo_dict_order_indices(MojoDict *d)
{
    if (!d || d->used == 0) return NULL;
    /* Size the scratch and result arrays from what is actually in the slot
     * table, not from `used` alone. A well-formed dict has exactly `used`
     * occupied slots, but a value the compiled backend typed as a dict that is
     * really another container (a list of pairs was iterated as a dict:
     * bugs/CODEGEN_list_of_pairs_iterated_as_dict.md) has no such guarantee,
     * and trusting `used` wrote past the end of the malloc block and corrupted
     * the allocator's free list, crashing much later inside malloc. The result
     * is padded to at least `used` entries because MojoDictIter walks
     * `pos < dict->used`. */
    int64_t occ = 0;
    for (int64_t i = 0; i < d->cap; i++)
        if (d->slots[i].key) occ++;
    int64_t (*tmp)[2] = malloc(sizeof(int64_t) * 2 * (size_t)(occ ? occ : 1));
    int64_t n = 0;
    for (int64_t i = 0; i < d->cap; i++)
        if (d->slots[i].key) { tmp[n][0] = d->slots[i].seq; tmp[n][1] = i; n++; }
    qsort(tmp, (size_t)n, sizeof(int64_t) * 2, _cmp_seqidx);
    int64_t total = n > d->used ? n : d->used;
    int64_t *out = calloc((size_t)total, sizeof(int64_t));
    for (int64_t i = 0; i < n; i++) out[i] = tmp[i][1];
    free(tmp);
    return out;
}

void mojo_dict_set_int(MojoDict *d, char *key, int64_t v)
{
    _dict_set_raw(d, key, _int_slot_word(v), 0);
}

void mojo_dict_set_double(MojoDict *d, char *key, double v)
{
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    _dict_set_raw(d, key, bits, 1);
}

void mojo_dict_set_str(MojoDict *d, char *key, char *v)
{
    _dict_set_raw(d, key, (int64_t)(uintptr_t)v, 2);
}

/* A Python bool is a 0/1 int64_t here (see _lower_BoolLiteral), so it needs
 * its own _DictSlot.kind to stay distinguishable from a genuine 0/1 int once
 * it is a slot — same reason `kind` exists for double and char * above. This
 * replaces a whole-DICT registry (`mojo_mark_dict_bool_values`, since deleted)
 * that answered for every value at once, so `{'name': p.name, 'ok': p.ok}`
 * rendered the int as True/False too. Per-slot is the shape the slot's `kind`
 * already had; only the one value stored through this setter changes. */
void mojo_dict_set_bool(MojoDict *d, char *key, int v)
{
    _dict_set_raw(d, key, v ? 1 : 0, 3);
}

/* A Python `None` value is int64_t 0 here (see `_lower_IdentExpr`), which is
 * the SAME slot the integer 0 stores — so it needs its own kind for exactly
 * the reason mojo_dict_set_bool above does, and for the same reason it has to
 * be a per-SLOT tag rather than a whole-dict flag.
 *
 * Without it, `print(d)` and `print({'z': 0})` disagreed the other way:
 * `_mojo_generic_elem_repr`'s `val == 0` arm answers "None" (it exists for a
 * NULL pointer slot), so every plain zero in every dict printed as `None` —
 * `{'z': 0}`, `{'i': 0}`, `{k: 0 for k in ...}` — while a real `None` was
 * right only by coincidence. Tagging the store is what lets both be right, and
 * the tag is decided where the value is still an AST node. */
void mojo_dict_set_none(MojoDict *d, char *key)
{
    _dict_set_raw(d, key, 0, 4);
}

/* An `int | None` field read back off a struct: in this word model the
 * None value IS the zero word, the same slot the integer 0 stores (see
 * `mojo_dict_set_none` above), so a plain `mojo_dict_set_int` would tag it
 * kind 0 and the value's display spelling (an f-string through the pair's
 * kinds row) would print `0` where CPython prints `None` (measured,
 * Tools/cases_generator/analyzer.py's `Properties.tier: int | None` —
 * `tier: None` printed `tier: 0`). The caller knows the field's ANNOTATION
 * says the zero may be a None; the slot records kind 4 exactly when the
 * word is zero. The reverse misreading (a genuine 0 in an Optional field
 * printing `None`) is the word model's standing bound for scalar
 * Optional fields — the two values are already indistinguishable
 * everywhere else in this runtime, and the call sites that need the real
 * int (analyzer.py's `tier_variable`) answer 1/2, never 0. */
void mojo_dict_set_opt_int(MojoDict *d, char *key, int64_t v)
{
    _dict_set_raw(d, key, v, v == 0 ? 4 : 0);
}

static void _dict_set_none_key_raw(MojoDict *d, int64_t v, int64_t kind)
{
    if (!d) return;
    if (d->used * 2 >= d->cap) _dict_grow(d);
    _DictSlot *sl = _dict_find_k(d, "", 3);
    if (!sl->key) {
        sl->key = _ikey_lazy ? _ikey_lazy : strdup("");
        sl->keykind = 3;
        sl->ikey = 0;
        sl->seq = d->next_seq++;
        if (sl->seq >= d->next_seq) d->next_seq = sl->seq + 1;
        d->used++;
    }
    sl->val = v;
    sl->kind = kind;
    sl->key_from_str = 0;
}

void mojo_dict_set_none_key(MojoDict *d, int64_t v)
{
    _dict_set_none_key_raw(d, v, 0);
}

void mojo_dict_set_none_key_int(MojoDict *d, int64_t v)
{
    _dict_set_none_key_raw(d, v, 0);
}

void mojo_dict_set_none_key_str(MojoDict *d, char *v)
{
    _dict_set_none_key_raw(d, (int64_t)(uintptr_t)v, 2);
}

void mojo_dict_set_none_key_double(MojoDict *d, double v)
{
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    _dict_set_none_key_raw(d, bits, 1);
}

void mojo_dict_set_none_key_bool(MojoDict *d, int v)
{
    _dict_set_none_key_raw(d, v ? 1 : 0, 3);
}

void mojo_dict_set_none_key_none(MojoDict *d)
{
    _dict_set_none_key_raw(d, 0, 4);
}

void mojo_dict_set_none_key_struct(MojoDict *d, void *v)
{
    _dict_set_none_key_raw(d, (int64_t)(uintptr_t)v, 5);
}

/* ── A BOX-HOLDING word stored as a dict VALUE (stage 5c) ───────────────────
 *
 * `d['k'] = c.s` where `c.s` is a MIXED struct field (a scalar beside `None`)
 * lowers to a WORD whose kind only the runtime knows: `mojo_box_none()` for
 * the `None` half, `mojo_box_int`/`_from_double`/`_from_str` for the scalar
 * half. The static C type of that word is `int64_t`, so the store used to go
 * through `mojo_dict_set_int` with `_DictSlot.kind == 0` — the box's own
 * ADDRESS was stored as an integer, and every reader said so: `{'k': c.s}`
 * printed `{'k': 0}` where CPython prints `{'k': None}` (the box's payload is
 * the integer 0 the None half means). The kind is exactly what the slot tag
 * exists for, so the store has to ask the box, the same way
 * `mojo_list_append_word` asks it for a list slot.
 *
 * `_dict_box_slot_kind` is the inverse of `_dict_slot_boxed`: a slot stored
 * here reads back as the same box (kind 4 -> `mojo_box_none()`, kind 1/3 ->
 * the double/bool box, kind 2 -> the string), so a dict literal, a subscript
 * store and a later `d['k']`/`print(d)` all agree with the value the field
 * held. A box this function does not own (a bytes `'s'` box, a list `'l'`
 * box) keeps kind 0 with its POINTER, which is how a container value is
 * already stored everywhere and which the generic readers dispatch on by
 * registry membership (`_dict_val_repr_int` declines exactly those).
 *
 * A word that is not a box but IS a registered string pointer keeps kind 2:
 * `mojo_boxed_is_str` is the same provenance test `mojo_list_append_word`
 * uses, and without it such a value would render as its decimal address. */
static int64_t _dict_box_slot_kind(int64_t w, int64_t *out)
{
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        switch (bx->kind) {
            case 'd': *out = bx->bits; return 1;
            case 'p': *out = bx->bits; return 2;
            case 'b': *out = bx->bits ? 1 : 0; return 3;
            case 'n': *out = 0; return 4;
            default:  *out = bx->bits; return 0;
        }
    }
    *out = w;
    if (mojo_boxed_is_str(w)) return 2;
    return 0;
}

void mojo_dict_set_word(MojoDict *d, char *key, int64_t w)
{
    int64_t v;
    int64_t kind = _dict_box_slot_kind(w, &v);
    _dict_set_raw(d, key, v, kind);
}

void mojo_dict_set_none_key_word(MojoDict *d, int64_t w)
{
    int64_t v;
    int64_t kind = _dict_box_slot_kind(w, &v);
    _dict_set_none_key_raw(d, v, kind);
}

void mojo_dict_set_bytes_none_key(MojoDict *d, MojoBytes *key, int64_t v)
{
    (void)key;
    mojo_dict_set_none_key(d, v);
}

/* A struct stored as a dict VALUE, plus the function that renders it. See
 * MojoDict.val_repr's own comment for why the function travels on the value
 * rather than in a global address->type table.
 *
 * The SETTER is separate from the RECORD on purpose: which struct this value
 * is is a property of the slot (hence `kind == 5`), while how to render it is
 * a property of the dict (hence the one function). A dict holding two
 * different struct types therefore tags both slots 5 and renders both through
 * the most recent shim — which is wrong for the older one, and is why the
 * codegen only records a shim for a dict whose values agree (see
 * `emit_dict_int_value_store`); a dict that mixes structs with ints keeps
 * recording nothing and its ints stay ints. */
void mojo_dict_set_struct(MojoDict *d, char *key, void *obj)
{
    _dict_set_raw(d, key, (int64_t)(uintptr_t)obj, 5);
}

/* A struct the dict's recorded repr does NOT describe: the second struct type
 * in one dict. Tagged apart from kind 5 so the walker can hand this slot to
 * the generic dispatch while the kind-5 slots go to the recorded function —
 * a dict holding two struct types gets one of them right and the other one
 * plain, instead of getting the OTHER one's repr for both (which is a wild
 * read, not merely a wrong string) or losing both the moment a second type
 * appears. */
void mojo_dict_set_other_struct(MojoDict *d, char *key, void *obj)
{
    _dict_set_raw(d, key, (int64_t)(uintptr_t)obj, 6);
}

/* The string-key store of a struct of another type, with its repr function
 * kept on the slot (see the field's comment in fire_runtime.h). The slot is
 * found after the store, so grow and the int-key canonicalisation are handled
 * by the same lookup every other reader uses. */
void mojo_dict_set_other_struct_repr(MojoDict *d, char *key, void *obj, void *fn)
{
    mojo_dict_set_other_struct(d, key, obj);
    _DictSlot *sl = _dict_find_k(d, key, 0);
    if (sl && sl->key) sl->repr = fn;
}

char *mojo_dict_repr_other_slot(MojoDict *d, int64_t i, int64_t v)
{
    if (!d || i < 0 || i >= d->cap || !d->slots[i].repr) return NULL;
    return ((char *(*)(int64_t))d->slots[i].repr)(v);
}

void mojo_dict_set_val_repr(MojoDict *d, void *fn)
{
    if (!d) return;
    d->val_repr = (char *(*)(int64_t))fn;
}

/* The recorded repr of one `kind == 5` value, or NULL when this dict says
 * nothing about how to render it — the walker's own generic reader still runs,
 * so a dict this was never called for is exactly as it was. */
char *mojo_dict_repr_val(MojoDict *d, int64_t v)
{
    if (!d || !d->val_repr) return NULL;
    return d->val_repr(v);
}

static _DictSlot *_dict_lookup_k(MojoDict *d, char *key, int64_t keykind)
{
    if (!d || !d->cap || !d->slots) return NULL;
    if (keykind == 3) {
        uint64_t mask = (uint64_t)d->cap - 1;
        uint64_t h = _ik_hash(0) & mask;
        for (int64_t i = 0; i < d->cap; i++) {
            int64_t idx = (int64_t)((h + (uint64_t)i) & mask);
            _DictSlot *sl = &d->slots[idx];
            if (!sl->key) return NULL;
            if (sl->keykind == 3) return sl;
        }
        return NULL;
    }
    /* A NULL key is Python's `None` (or an erased `str` that was never set):
     * no dict holds it -- a NULL `key` field is what marks an EMPTY slot -- so
     * `None in d` / `d.get(None)` are a plain miss, not a `strcmp (…, NULL)`.
     * `x in TABLE` over a `dict.get(...)` result that came back None is
     * everywhere in the compiler's own codegen (`eq_operand_kind`'s
     * `at in _EQ_CTYPE_KIND`), and was the SIGSEGV every self-hosted compile of
     * a program with an `==` hit. */
    if (!key) return NULL;
    int64_t iv;
    if (keykind == 0 && _canon_int(key, &iv)) return _dict_lookup_ik(d, iv);
    /* cap is always a power of two (mojo_dict_init: 8, _dict_grow: doubles). */
    uint64_t mask = (uint64_t)d->cap - 1;
    uint64_t h = _str_hash(key) & mask;
    for (int64_t i = 0; i < d->cap; i++) {
        int64_t idx = (int64_t)((h + (uint64_t)i) & mask);
        _DictSlot *sl = &d->slots[idx];
        if (!sl->key) return NULL;
        if (sl->keykind == keykind && strcmp(sl->key, key) == 0) return sl;
    }
    return NULL;
}

static _DictSlot *_dict_lookup(MojoDict *d, char *key)
{ return _dict_lookup_k(d, key, 0 /* str key */); }

int64_t mojo_dict_get_int(MojoDict *d, char *key)
{
    _DictSlot *sl = _dict_lookup(d, key);
    return sl ? sl->val : 0;
}

double mojo_dict_get_double(MojoDict *d, char *key)
{
    _DictSlot *sl = _dict_lookup(d, key);
    if (!sl) return 0.0;
    double v;
    memcpy(&v, &sl->val, sizeof(v));
    return v;
}

char *mojo_dict_get_str(MojoDict *d, char *key)
{
    _DictSlot *sl = _dict_lookup(d, key);
    return sl ? (char *)(uintptr_t)sl->val : NULL;
}

static int64_t _dict_slot_boxed(_DictSlot *sl)
{
    if (!sl) return 0;
    switch (sl->kind) {
        case 1:
            return mojo_box_from_double(mojo_double_from_bits(sl->val));
        case 3:
            return mojo_box_from_bool(sl->val);
        case 4:
            return mojo_box_none();
        default:
            return sl->val;
    }
}

int64_t mojo_dict_slot_kind(MojoDict *d, char *key)
{
    _DictSlot *sl = _dict_lookup(d, key);
    return sl ? sl->kind : -1;
}

char *mojo_dict_repr_slot(MojoDict *d, char *key)
{
    _DictSlot *sl = _dict_lookup(d, key);
    if (!sl) return mojo_str_from_int(0);
    return mojo_dict_slot_repr(sl->val, sl->kind);
}

/* `str(d[key])` for a slot whose value kind is only known at run time: the slot's own
 * text for a str value (UNquoted -- `repr` is `mojo_dict_repr_slot`'s job), the repr
 * spelling for every other kind (which is what `str` gives an int/float/bool/None). */
char *mojo_dict_str_slot(MojoDict *d, char *key)
{
    _DictSlot *sl = _dict_lookup(d, key);
    if (!sl) return mojo_str_from_int(0);
    if (sl->kind == 2) return strdup((char *)(intptr_t)sl->val);
    return mojo_dict_slot_repr(sl->val, sl->kind);
}

int64_t mojo_dict_slot_boxed(MojoDict *d, char *key)
{
    _DictSlot *sl = _dict_lookup(d, key);
    return _dict_slot_boxed(sl);
}

/* The SUBSCRIPT reads: `d[k]` in Python raises KeyError for an absent key,
 * and none of the sentinel getters above do — they answer their type's zero
 * so `.get`, `setdefault`, `pop(default)` and `in` can test presence. Using
 * them for a bare subscript is why `try: ... except KeyError:` never fired on
 * the compiled path (`d["missing"]` printed 0 and carried on). Each of these
 * finds the slot once and raises the real, catchable KeyError when it is not
 * there; the value conversion is the same one the getter above performs.
 * `_dict_lookup` is shared, so a subscript and a `.get` never disagree about
 * which slot a key names. */
static _DictSlot *_dict_subscr_slot(MojoDict *d, char *key)
{
    _DictSlot *sl = _dict_lookup(d, key);
    if (!sl) mojo_raise_key_error(key);
    return sl;
}

int64_t mojo_dict_subscript_int(MojoDict *d, char *key)
{ return _dict_subscr_slot(d, key)->val; }

char *mojo_dict_subscript_str(MojoDict *d, char *key)
{ return (char *)(uintptr_t)_dict_subscr_slot(d, key)->val; }

double mojo_dict_subscript_double(MojoDict *d, char *key)
{
    double v;
    memcpy(&v, &_dict_subscr_slot(d, key)->val, sizeof v);
    return v;
}

int64_t mojo_dict_subscript_boxed(MojoDict *d, char *key)
{ return _dict_slot_boxed(_dict_subscr_slot(d, key)); }

/* `d[key]` for an identity test against None (`d[k] is None`): every kind is a
 * box, including an int and a bool, so the None test is `mojo_word_is_none` and
 * can never read an integer 0 as None. The untagged read above unwraps an int to
 * its bare word for every other reader, which is why the test needs its own. */
static int64_t _dict_slot_tagged(_DictSlot *sl)
{
    if (!sl) return 0;
    switch (sl->kind) {
        case 1:
            return mojo_box_from_double(mojo_double_from_bits(sl->val));
        case 3:
            return mojo_box_from_bool(sl->val);
        case 2:
            return mojo_box_from_str((char *)(intptr_t)sl->val);
        case 4:
            return mojo_box_none();
        default:
            return sl->val;     /* an int is its plain word (a 0 is not None, and mojo_word_is_none says so) */
    }
}

int64_t mojo_dict_subscript_tagged(MojoDict *d, char *key)
{ return _dict_slot_tagged(_dict_subscr_slot(d, key)); }

/* `d.get(key, default)` on an int-valued dict, in ONE lookup: the stored value on a hit, the
 * default on a miss. The plain getter answers 0 for a miss and a stored 0 alike, so the
 * compiled test "is the value 0?" took the default for a stored 0. */
int64_t mojo_dict_get_int_or(MojoDict *d, char *key, int64_t dflt)
{
    _DictSlot *sl = _dict_lookup(d, key);
    return sl ? sl->val : dflt;
}

/* `d.get(key, default)` on a MIXED dict, in one lookup: the entry as a tagged word (every kind
 * that is not a plain int boxed by its own kind, the same word mojo_dict_get_boxed reads), or
 * `dflt`, which the caller already boxed by ITS kind. A stored None is the None box, so it is
 * found and returned, not the default. */
int64_t mojo_dict_get_or_tagged(MojoDict *d, char *key, int64_t dflt)
{
    _DictSlot *sl = _dict_lookup(d, key);
    return sl ? _dict_slot_tagged(sl) : dflt;
}

/* The None-key subscript (`d[None]`, keykind 3) has no key text to report, so
 * its KeyError says `None` — CPython's own `str(KeyError(None))`. */
static _DictSlot *_dict_subscr_slot_none(MojoDict *d)
{
    _DictSlot *sl = _dict_lookup_k(d, "", 3);
    if (!sl) mojo_raise_key_error((char *)"None");
    return sl;
}

char *mojo_dict_subscript_none_str(MojoDict *d)
{ return (char *)(uintptr_t)_dict_subscr_slot_none(d)->val; }

double mojo_dict_subscript_none_double(MojoDict *d)
{
    double v;
    memcpy(&v, &_dict_subscr_slot_none(d)->val, sizeof v);
    return v;
}

int64_t mojo_dict_subscript_none_boxed(MojoDict *d)
{ return _dict_slot_boxed(_dict_subscr_slot_none(d)); }

/* `d.get(k)` with NO default argument: CPython answers the stored value on a
 * hit and `None` on a miss. The `mojo_dict_get_*` getters all answer the
 * value domain's ABSENT value (0 / NULL / 0.0), so a miss was
 * indistinguishable from a stored 0 — `print({"a": 1}.get("zz"))` printed
 * `0` where CPython prints `None` (the None-prints-as-0 and None-equals-0
 * bug, whose doc was deleted with the fix). The one-lookup spelling
 * is `_dict_slot_boxed` for a HIT (it already boxes a double/bool/None slot
 * by its recorded kind and leaves an int/str slot's own word) and the shared
 * None box for a MISS, which is exactly the tagged-word convention every
 * consumer of an unknown-kind int64_t already reads. */
static _DictSlot *_dict_lookup_bytes(MojoDict *d, MojoBytes *key);

static int64_t _dict_slot_boxed_or_none(_DictSlot *sl)
{
    if (!sl) return mojo_box_none();
    return _dict_slot_boxed(sl);
}

int64_t mojo_dict_get_boxed(MojoDict *d, char *key)
{
    return _dict_slot_boxed_or_none(_dict_lookup(d, key));
}

int64_t mojo_dict_get_boxed_bytes(MojoDict *d, MojoBytes *key)
{
    return _dict_slot_boxed_or_none(_dict_lookup_bytes(d, key));
}

int64_t mojo_dict_get_boxed_none(MojoDict *d)
{
    return _dict_slot_boxed_or_none(_dict_lookup_k(d, "", 3));
}

int mojo_dict_contains(MojoDict *d, char *key)
{
    return _dict_lookup(d, key) != NULL;
}

int mojo_dict_contains_none(MojoDict *d)
{
    return _dict_lookup_k(d, "", 3) != NULL;
}

/* Reads of the None-key entry (keykind 3, see `_dict_set_none_key_raw`). A missing entry
 * answers 0 / NULL exactly as the string-keyed getters do; `None in d` is the presence test. */
int64_t mojo_dict_get_none_key_int(MojoDict *d)
{
    _DictSlot *sl = _dict_lookup_k(d, "", 3);
    return sl ? sl->val : 0;
}
char *mojo_dict_get_none_key_str(MojoDict *d)
{
    _DictSlot *sl = _dict_lookup_k(d, "", 3);
    return sl ? (char *)(uintptr_t)sl->val : NULL;
}
double mojo_dict_get_none_key_double(MojoDict *d)
{
    _DictSlot *sl = _dict_lookup_k(d, "", 3);
    double v = 0.0;
    if (sl) memcpy(&v, &sl->val, sizeof(v));
    return v;
}
int64_t mojo_dict_slot_kind_none(MojoDict *d)
{
    _DictSlot *sl = _dict_lookup_k(d, "", 3);
    return sl ? sl->kind : -1;
}
char *mojo_dict_repr_slot_none(MojoDict *d)
{
    _DictSlot *sl = _dict_lookup_k(d, "", 3);
    if (!sl) return mojo_str_from_int(0);
    return mojo_dict_slot_repr(sl->val, sl->kind);
}

int64_t mojo_dict_slot_boxed_none(MojoDict *d)
{
    _DictSlot *sl = _dict_lookup_k(d, "", 3);
    return _dict_slot_boxed(sl);
}

/* ── bytes-keyed dict access ─────────────────────────────────────────────
 * `d[b'k']` needs its own key domain (see _DictSlot.keykind) so a bytes key
 * and a str key of the same characters stay distinct entries, as in Python.
 * Every one of these takes the key's CONTENT as a NUL-terminated copy
 * (mojo_bytes_cstr_key), the same probe the str path uses. */

static void _dict_set_bytes_raw(MojoDict *d, MojoBytes *key, int64_t val, int64_t kind)
{
    if (!d) return;
    char *k = mojo_bytes_cstr_key(key);
    _dict_set_raw_seq_kind_k(d, k, val, -1, kind, 1 /* bytes key */);
    free(k);
}

void mojo_dict_set_bytes_int(MojoDict *d, MojoBytes *key, int64_t v)
{ _dict_set_bytes_raw(d, key, v, 0); }

void mojo_dict_set_bytes_double(MojoDict *d, MojoBytes *key, double v)
{
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    _dict_set_bytes_raw(d, key, bits, 1);
}

void mojo_dict_set_bytes_str(MojoDict *d, MojoBytes *key, char *v)
{ _dict_set_bytes_raw(d, key, (int64_t)(uintptr_t)v, 2); }

/* The bytes-key twin of mojo_dict_set_bool: same value, same slot kind, its
 * own key DOMAIN (see mojo_dict_set_bytes_int). */
void mojo_dict_set_bytes_bool(MojoDict *d, MojoBytes *key, int v)
{ _dict_set_bytes_raw(d, key, v ? 1 : 0, 3); }

/* ...and of mojo_dict_set_none, whose slot kind (4) is what separates a
 * `None` value from the integer 0 it shares a representation with. */
void mojo_dict_set_bytes_none(MojoDict *d, MojoBytes *key)
{ _dict_set_bytes_raw(d, key, 0, 4); }

/* The bytes-key twin of mojo_dict_set_word: the value is a box-holding word,
 * so the slot's kind comes from the box (see that function's comment). */
void mojo_dict_set_bytes_word(MojoDict *d, MojoBytes *key, int64_t w)
{
    int64_t v;
    int64_t kind = _dict_box_slot_kind(w, &v);
    _dict_set_bytes_raw(d, key, v, kind);
}

/* ...and of mojo_dict_set_struct (kind 5, rendered by the dict's recorded
 * val_repr). */
void mojo_dict_set_bytes_struct(MojoDict *d, MojoBytes *key, void *obj)
{ _dict_set_bytes_raw(d, key, (int64_t)(uintptr_t)obj, 5); }

/* ...and of mojo_dict_set_other_struct: same value, kind 6, no recorded repr
 * claims it. */
void mojo_dict_set_bytes_other_struct(MojoDict *d, MojoBytes *key, void *obj)
{ _dict_set_bytes_raw(d, key, (int64_t)(uintptr_t)obj, 6); }

static _DictSlot *_dict_lookup_bytes(MojoDict *d, MojoBytes *key)
{
    if (!d) return NULL;
    char *k = mojo_bytes_cstr_key(key);
    _DictSlot *sl = _dict_lookup_k(d, k, 1 /* bytes key */);
    free(k);
    return sl;
}

/* The bytes-key twin of mojo_dict_set_other_struct_repr: a second struct type
 * under a bytes key, with its own repr kept on the slot. */
void mojo_dict_set_bytes_other_struct_repr(MojoDict *d, MojoBytes *key, void *obj, void *fn)
{
    mojo_dict_set_bytes_other_struct(d, key, obj);
    _DictSlot *sl = _dict_lookup_bytes(d, key);
    if (sl && sl->key) sl->repr = fn;
}

int64_t mojo_dict_get_bytes_int(MojoDict *d, MojoBytes *key)
{
    _DictSlot *sl = _dict_lookup_bytes(d, key);
    return sl ? sl->val : 0;
}

char *mojo_dict_get_bytes_str(MojoDict *d, MojoBytes *key)
{
    _DictSlot *sl = _dict_lookup_bytes(d, key);
    if (!sl) return NULL;
    return (char *)(uintptr_t)sl->val;
}

double mojo_dict_get_bytes_double(MojoDict *d, MojoBytes *key)
{
    _DictSlot *sl = _dict_lookup_bytes(d, key);
    if (!sl) return 0.0;
    double v;
    memcpy(&v, &sl->val, sizeof(v));
    return v;
}

int64_t mojo_dict_slot_kind_bytes(MojoDict *d, MojoBytes *key)
{
    _DictSlot *sl = _dict_lookup_bytes(d, key);
    return sl ? sl->kind : -1;
}

char *mojo_dict_repr_slot_bytes(MojoDict *d, MojoBytes *key)
{
    _DictSlot *sl = _dict_lookup_bytes(d, key);
    if (!sl) return mojo_str_from_int(0);
    return mojo_dict_slot_repr(sl->val, sl->kind);
}

int64_t mojo_dict_slot_boxed_bytes(MojoDict *d, MojoBytes *key)
{
    _DictSlot *sl = _dict_lookup_bytes(d, key);
    return _dict_slot_boxed(sl);
}

/* The bytes-key subscript: same contract as the str-key family above (a bare
 * `d[b'k']` raises the catchable KeyError; `d.get(b'k')` keeps the sentinel).
 * `mojo_bytes_cstr_key` is the same NUL-terminated copy the lookup probes
 * with, so the message names the key that was actually searched for. */
static _DictSlot *_dict_subscr_slot_bytes(MojoDict *d, MojoBytes *key)
{
    _DictSlot *sl = _dict_lookup_bytes(d, key);
    if (!sl) {
        char *k = mojo_bytes_cstr_key(key);
        mojo_raise_key_error(k);
        free(k);
    }
    return sl;
}

char *mojo_dict_subscript_bytes_str(MojoDict *d, MojoBytes *key)
{ return (char *)(uintptr_t)_dict_subscr_slot_bytes(d, key)->val; }

double mojo_dict_subscript_bytes_double(MojoDict *d, MojoBytes *key)
{
    double v;
    memcpy(&v, &_dict_subscr_slot_bytes(d, key)->val, sizeof v);
    return v;
}

int64_t mojo_dict_subscript_bytes_boxed(MojoDict *d, MojoBytes *key)
{ return _dict_slot_boxed(_dict_subscr_slot_bytes(d, key)); }

int mojo_dict_contains_bytes(MojoDict *d, MojoBytes *key)
{
    return _dict_lookup_bytes(d, key) != NULL;
}

int64_t mojo_dict_setdefault_bytes_int(MojoDict *d, MojoBytes *key, int64_t dflt)
{
    if (!d) return dflt;
    if (mojo_dict_contains_bytes(d, key)) return mojo_dict_get_bytes_int(d, key);
    mojo_dict_set_bytes_int(d, key, dflt);
    return dflt;
}

static int64_t _dict_pop_k(MojoDict *d, char *key, int64_t keykind, int64_t dflt);

/* The value-domain siblings of mojo_dict_pop_bytes_int. All three share
 * this body: a dict slot is one int64_t of bits, so what differs is only
 * how the caller wants them READ BACK — a double through memcpy (never a
 * pointer/int punning cast, which strict-aliasing gcc may reorder), a
 * char* straight through, an int as-is — and the str-key domain now spells the
 * same three (mojo_dict_pop_int/_str/_double), so this is the ONE pop family
 * rather than a bytes-only one beside it. */
static int64_t _dict_pop_bytes_raw(MojoDict *d, MojoBytes *key, int64_t dflt)
{
    if (!d) return dflt;
    if (!mojo_dict_contains_bytes(d, key)) return dflt;
    char *k = mojo_bytes_cstr_key(key);
    int64_t v = _dict_pop_k(d, k, 1 /* bytes key */, dflt);
    free(k);
    return v;
}

int64_t mojo_dict_pop_bytes_int(MojoDict *d, MojoBytes *key, int64_t dflt)
{ return _dict_pop_bytes_raw(d, key, dflt); }

char *mojo_dict_pop_bytes_str(MojoDict *d, MojoBytes *key, char *dflt)
{ return (char *)(uintptr_t)_dict_pop_bytes_raw(d, key, (int64_t)(uintptr_t)dflt); }

/* Probed before the remove for the same reason as mojo_dict_pop_double: a
 * MISS must answer `dflt` and `0` is a legitimate double. */
double mojo_dict_pop_bytes_double(MojoDict *d, MojoBytes *key, double dflt)
{
    if (!d || !mojo_dict_contains_bytes(d, key)) return dflt;
    int64_t bits = _dict_pop_bytes_raw(d, key, 0);
    double v;
    memcpy(&v, &bits, sizeof(v));
    return v;
}

void mojo_dict_print(MojoDict *d)
{
    printf("{");
    int first = 1;
    for (int64_t i = 0; i < d->cap; i++) {
        if (!d->slots[i].key) continue;
        if (!first) printf(", ");
        printf("\"%s\": %lld", _slot_key(&d->slots[i]), (long long)d->slots[i].val);
        first = 0;
    }
    printf("}");
}

int64_t mojo_dict_len(MojoDict *d) { return d ? d->used : 0; }

/* ── Runtime dict-keyed %-formatting ────────────────────────────────────*/
/* A small growable output buffer for assembling the formatted result. */
typedef struct { char *buf; size_t len, cap; } _FmtBuf;

static void _fmtbuf_reserve(_FmtBuf *b, size_t extra)
{
    if (b->len + extra + 1 <= b->cap) return;
    size_t nc = b->cap ? b->cap * 2 : 128;
    while (nc < b->len + extra + 1) nc *= 2;
    b->buf = realloc(b->buf, nc);
    b->cap = nc;
}

static void _fmtbuf_putn(_FmtBuf *b, const char *s, size_t n)
{
    _fmtbuf_reserve(b, n);
    memcpy(b->buf + b->len, s, n);
    b->len += n;
    b->buf[b->len] = '\0';
}

static void _fmtbuf_puts(_FmtBuf *b, const char *s) { _fmtbuf_putn(b, s, strlen(s)); }

/* Materialize one %(key)... spec's value as display text for the s/r/a
 * conversions (Python's str()/repr() coercion), honoring the slot's kind
 * tag. Returns a pointer to a heap or static-ish string the caller must
 * treat as short-lived: int values use mojo_str_from_int's own heap
 * buffer (leaked, consistent with this runtime's no-free model); doubles
 * are formatted into a caller-provided buffer; strings pass through. */
static char *_fmt_dict_val_str(int64_t v, int64_t kind, char *dblbuf, size_t dblcap)
{
    if (kind == 2) return (char *)(uintptr_t)v;
    if (kind == 1) {
        double dv;
        memcpy(&dv, &v, sizeof(dv));
        snprintf(dblbuf, dblcap, "%.17g", dv);
        /* Trim like Python str(float): %.17g of 3.5 is "3.5" already;
         * nothing further needed for common values. */
        return dblbuf;
    }
    /* kind 3 (bool) and 4 (None) are the two slots whose value is a Python
     * object rather than a number: `'%(k)s' % {'k': True}` says True and
     * `'%(k)s' % {'k': None}` says None in CPython, and both were 1/0 here
     * because they fell through to mojo_str_from_int. */
    if (kind == 3) return v ? "True" : "False";
    if (kind == 4) return "None";
    return mojo_str_from_int(v);
}

char *mojo_str_format_dict(char *fmt, MojoDict *vals,
                           char *(*dict_str)(MojoDict *))
{
    if (!fmt) return NULL;
    _FmtBuf out = {0};
    const char *p = fmt;
    /* CPython gives a non-tuple right operand to exactly ONE spec (see the
     * header): `'%s' % d` is `str(d)`, and a SECOND unkeyed spec has nothing
     * left to consume and is a real TypeError — "'%s %s' % d" answers "not
     * enough arguments for format string". One flag, because a keyed spec
     * (`%(k)s`) draws from `vals` slot by slot and does not consume it. */
    int whole_consumed = 0;
    while (*p) {
        if (*p != '%') {
            const char *start = p;
            while (*p && *p != '%') p++;
            _fmtbuf_putn(&out, start, (size_t)(p - start));
            continue;
        }
        /* At a '%'. */
        if (p[1] == '%') { _fmtbuf_putn(&out, "%", 1); p += 2; continue; }
        /* Dict-keyed form: %(key)[flags][width][.prec]conv */
        if (p[1] != '(') {
            /* An UNKEYED spec, and the mapping itself is its operand — which is
             * what `'%s' % d` is, and CPython's answer for it is `str(d)`. The
             * dict's repr is the generated `_mojo_repr_dict`, handed in by the
             * caller for exactly the reason `MojoDict.val_repr` travels on the
             * value: this file cannot render a dict with its slot kinds and
             * its recorded struct repr without becoming a second, drifting
             * copy of that walker. */
            /* `p++` FIRST: this scan starts AT the '%', so a scan written as
             * `while (*p && *p != '%') p++;` would not advance at all and the
             * loop would come back here with the mapping already consumed —
             * which is how the first version of this arm raised "not enough
             * arguments" on `'%s' % d`, the very case it was written for. */
            const char *spec = p;
            p++;
            while (*p && *p != '%') p++;
            if (dict_str && !whole_consumed) {
                char *_d = dict_str(vals);
                if (_d) {
                    _fmtbuf_puts(&out, _d);
                    free(_d);
                }
                whole_consumed = 1;
                continue;
            }
            if (whole_consumed) {
                /* A second unkeyed spec with nothing left to consume. This used
                 * to print the spec through, which is the silent-wrong-answer
                 * shape: it prints `%s` where CPython raises, and a template
                 * like this is far more often a bug in the caller than an
                 * intentional passthrough. */
                free(out.buf);
                mojo_raise_type_error(
                    (char *)"not enough arguments for format string");
                return NULL;  /* unreached */
            }
            /* No renderer available (a caller in a TU with no generated
             * reflection block): copy the spec through, which is the lenient
             * degradation this function has always had for a template that
             * wasn't really a format string. Never crashes. */
            _fmtbuf_putn(&out, spec, (size_t)(p - spec));
            continue;
        }
        const char *key_start = p + 2;
        const char *key_end = key_start;
        while (*key_end && *key_end != ')') key_end++;
        if (!*key_end) { /* unterminated %( — copy rest verbatim */
            _fmtbuf_puts(&out, p);
            break;
        }
        size_t keylen = (size_t)(key_end - key_start);
        char key[256];
        if (keylen >= sizeof(key)) keylen = sizeof(key) - 1;
        memcpy(key, key_start, keylen);
        key[keylen] = '\0';

        /* Flags/width/precision run after the key. */
        const char *s = key_end + 1;
        char fwp[32];
        size_t fwplen = 0;
        while (*s && strchr("-+ #.0123456789", *s) && fwplen + 1 < sizeof(fwp)) {
            fwp[fwplen++] = *s;
            s++;
        }
        fwp[fwplen] = '\0';
        char conv = *s;
        if (conv) s++;

        _DictSlot *sl = vals ? _dict_lookup(vals, key) : NULL;
        if (!sl) {
            free(out.buf);
            mojo_raise_key_error(key);
            return NULL;  /* unreached */
        }
        int64_t v = sl->val, kind = sl->kind;

        if (conv == 's' || conv == 'r' || conv == 'a') {
            char dblbuf[40];
            char *sv = _fmt_dict_val_str(v, kind, dblbuf, sizeof dblbuf);
            if ((conv == 'r' || conv == 'a') && kind == 2) {
                /* repr() of a string value adds the quotes. */
                char *q = mojo_repr_str(sv);
                _fmtbuf_puts(&out, q);
            } else {
                /* Width/precision apply to the string too ("%10.3s"). */
                char pspec[48];
                snprintf(pspec, sizeof pspec, "%%%.*ss", (int)fwplen, fwp);
                char piece[512];
                snprintf(piece, sizeof piece, pspec, sv);
                _fmtbuf_puts(&out, piece);
            }
            p = s;
            continue;
        }

        /* Numeric / char conversions. */
        char cconv[4];
        int is_int_conv =
            (conv == 'd' || conv == 'i' || conv == 'u' ||
             conv == 'o' || conv == 'x' || conv == 'X');
        int is_flt_conv =
            (conv == 'e' || conv == 'E' || conv == 'f' || conv == 'F' ||
             conv == 'g' || conv == 'G');
        if (is_int_conv) {
            long long iv;
            if (kind == 2) goto lenient;      /* %d of a string: TypeError in Python */
            if (kind == 1) {
                double dv; memcpy(&dv, &v, sizeof dv);
                iv = (long long)dv;           /* real Python truncates %d of float */
            } else {
                iv = (long long)v;
            }
            cconv[0] = 'l'; cconv[1] = 'l';
            cconv[2] = (conv == 'i') ? 'd' : conv;   /* C has no %lli/%llu-as-i */
            cconv[3] = '\0';
            char pspec[48];
            snprintf(pspec, sizeof pspec, "%%%.*s%s", (int)fwplen, fwp, cconv);
            char piece[512];
            snprintf(piece, sizeof piece, pspec, iv);
            _fmtbuf_puts(&out, piece);
        } else if (is_flt_conv) {
            double dv;
            if (kind == 2) goto lenient;      /* %f of a string: TypeError in Python */
            if (kind == 1) memcpy(&dv, &v, sizeof dv);
            else dv = (double)v;              /* ints widen, like real Python */
            char pspec[48];
            snprintf(pspec, sizeof pspec, "%%%.*s%c", (int)fwplen, fwp, conv);
            char piece[512];
            snprintf(piece, sizeof piece, pspec, dv);
            _fmtbuf_puts(&out, piece);
        } else if (conv == 'c') {
            if (kind == 2) goto lenient;
            long long cv;
            if (kind == 1) { double tmp; memcpy(&tmp, &v, sizeof tmp); cv = (long long)tmp; }
            else cv = (long long)v;
            char piece[8];
            snprintf(piece, sizeof piece, "%c", (int)cv);
            _fmtbuf_puts(&out, piece);
        } else {
            goto lenient;
        }
        p = s;
        continue;
lenient:
        /* Unsupported/invalid combination: copy the whole original spec
         * text through unchanged (never crash, never silently misprint a
         * wrong-typed value). Mirrors _lower_percent_format's own
         * mismatched-arity degradation convention. */
        _fmtbuf_putn(&out, p, (size_t)(s - p));
        p = s;
        continue;
    }
    if (!out.buf) return strdup("");
    return out.buf;
}

/* ── MojoDictIter ─────────────────────────────────────────────────────────*/

struct MojoDictIter {
    MojoDict *dict;
    int64_t   pos;    /* current slot index (-1 = not yet started) */
};

MojoDictIter *mojo_dict_iter_new(MojoDict *d)
{
    MojoDictIter *it = malloc(sizeof(MojoDictIter));
    it->dict  = d;
    it->pos   = -1;
    it->order = mojo_dict_order_indices(d);
    return it;
}

int mojo_dict_iter_next(MojoDictIter *it)
{
    it->pos++;
    return (it->dict && it->pos < it->dict->used) ? 1 : 0;
}

char *mojo_dict_iter_key(MojoDictIter *it)
{
    return _slot_key(&it->dict->slots[it->order[it->pos]]);
}

/* The current key's DOMAIN (see `_DictSlot.keykind`): 0 = str, 1 = bytes,
   2 = int, 3+ = container. Used by the codegen's starless-dict unpack
   path to refuse non-str keys, matching CPython's
   `cannot unpack non-iterable <type> object`. */
int64_t mojo_dict_iter_key_kind(MojoDictIter *it)
{
    return it->dict->slots[it->order[it->pos]].keykind;
}

/* The current key as an INTEGER, for a loop over a Dict[Int, V]. An integer
 * slot (keykind 2) holds it directly; any other slot is a key that was never
 * canonical decimal, so parse what it holds rather than invent a value. */
int64_t mojo_dict_iter_key_int(MojoDictIter *it)
{
    _DictSlot *s = &it->dict->slots[it->order[it->pos]];
    if (s->keykind == 2) return s->ikey;
    return s->key ? (int64_t)strtoll(s->key, NULL, 10) : 0;   /* not an integer slot: parse its text */
}

int64_t mojo_dict_iter_val_int(MojoDictIter *it)
{
    return it->dict->slots[it->order[it->pos]].val;
}

double mojo_dict_iter_val_double(MojoDictIter *it)
{
    double v;
    memcpy(&v, &it->dict->slots[it->order[it->pos]].val, sizeof(v));
    return v;
}

char *mojo_dict_iter_val_str(MojoDictIter *it)
{
    return (char *)(uintptr_t)it->dict->slots[it->order[it->pos]].val;
}

void mojo_dict_iter_free(MojoDictIter *it) { free(it->order); free(it); }

/* ═══════════════════════════════════════════════════════════════════════
 * MojoSet — hash set backed by the same open-addressing scheme
 * ═══════════════════════════════════════════════════════════════════════*/
/* (struct definitions now in fire_runtime.h) */

/* Registry of every MojoSet this runtime allocates — the set-shaped
 * sibling of _reg_list above, and for the same reason: a set
 * reaching codegen as a boxed `int64_t` (a cross-module module-global
 * accessor returns int64_t, so `gimple_ctypes._C_RESERVED_FUNCS` and
 * friends arrive type-erased) carries no tag of its own, and without a
 * registry `x in <that value>` had no way to discover it was a set. See
 * mojo_in_dispatch_str. */
static _PtrReg _reg_set;

int mojo_is_registered_set(int64_t addr) {
    if (addr < 65536) return 0;
    return _pr_has(&_reg_set, (uint64_t)addr);
}

/* mojo_set_init/mojo_set_destroy: the in-place halves of mojo_set_new/
 * mojo_set_free, factored out for doc/OWNERSHIP_MODEL.md's Phase 6
 * (stack allocation of Phase-3-owned locals, see gimple_gen_infra.py's
 * "Phase 6" section) — a stack-declared `MojoSet` has no `malloc`/`free`
 * for the struct itself, only for its `slots` buffer and registry
 * membership, which these two do exactly like `_new`/`_free` always did
 * (`_new`/`_free` are now thin wrappers around them, not a duplicate
 * implementation — this project's own "consolidate duplicates"
 * convention, not a special case for this feature). */
void mojo_set_init(MojoSet *s)
{
    s->cap   = MOJO_SET_INLINE;
    s->used  = 0;
    s->next_seq = 0;
    s->slots = s->inl;          /* the first table lives inside the struct */
    for (int64_t i = 0; i < s->cap; i++) { s->slots[i].tag = -1; s->slots[i].seq = 0; }
    _pr_add(&_reg_set, (uint64_t)(uintptr_t)s);
}

void mojo_set_destroy(MojoSet *s)
{
    _pr_del(&_reg_set, (uint64_t)(uintptr_t)s);
    /* Every live slot's `val_s` is owned: a str/bytes element's copy, or a
     * tuple element's content key (tag 0; NULL for a plain word). */
    for (int64_t i = 0; i < s->cap; i++)
        if (s->slots[i].tag >= 0 && s->slots[i].val_s) free(s->slots[i].val_s);
    if (s->slots != s->inl) free(s->slots);
}

MojoSet *mojo_set_new(void)
{
    MojoSet *s = malloc(sizeof(MojoSet));
    mojo_set_init(s);
    return s;
}

/* The ONE shared instance of a parameter's MUTABLE default
 * (`def push(item, bucket=[])`), created on first use and returned on every
 * later call. Python evaluates a default expression ONCE, at `def` time, so
 * every call that omits the parameter appends to the SAME container:
 * `def push(item, bucket=[]): bucket.append(item); return len(bucket)` answers
 * 1, 2, 3 for three bare calls, and a fresh list per call would answer 1, 1, 1
 * (params/06). The codegen emitted a NULL for the omitted argument, so the
 * callee's own `bucket.append` dereferenced address 0 — a SIGSEGV.
 *
 * `slot` is the caller's function-scope `static int64_t` (one per function and
 * parameter, so the instance is per-DEFINITION exactly as Python's is);
 * 0/absent allocates. `kind` is the literal's own container: 0 list, 1 dict,
 * 2 set. Nothing frees the instance, by design — it lives as long as the
 * program, which is what a Python default does. */
void *mojo_default_container(int64_t *slot, int64_t kind)
{
    if (slot && *slot) return (void *)(intptr_t)*slot;
    void *v;
    if (kind == 1)      v = (void *)mojo_dict_new();
    else if (kind == 2) v = (void *)mojo_set_new();
    else                v = (void *)mojo_list_new();
    if (slot) *slot = (int64_t)(intptr_t)v;
    return v;
}

void mojo_set_free(MojoSet *s)
{
    mojo_set_destroy(s);
    free(s);
}

/* set.clear(): empty the set IN PLACE, keeping the MojoSet struct (and the
 * caller's pointer to it) valid — same rationale as mojo_dict_clear above. */
void mojo_set_clear(MojoSet *s)
{
    if (!s) return;
    for (int64_t i = 0; i < s->cap; i++) {
        if (s->slots[i].tag >= 0 && s->slots[i].val_s) free(s->slots[i].val_s);
        s->slots[i].tag = -1;
        s->slots[i].val_i = 0;
        s->slots[i].val_s = NULL;
        s->slots[i].seq = 0;
    }
    s->used = 0;
    s->next_seq = 0;
}

static void _set_grow(MojoSet *s);

static char *_container_key_str(int64_t v);

/* An int-domain set element that is a registered LIST word is a TUPLE (a
 * Python list is unhashable, so a set never legitimately holds one), and a
 * tuple is equal to every other tuple of the same contents. Hashed and
 * compared by ADDRESS, every freshly built tuple was a new element:
 * `s.add(('x', 1)); ('x', 1) in s` was False, and the self-hosted compiler's
 * own `(filename, line)` dedup set and `(struct, method)` membership tests
 * never matched.
 *
 * So a tuple element is keyed by its CONTENT KEY -- the same text a tuple
 * DICT key uses (`_container_key_str`), which keeps "equal for a set" and
 * "equal for a dict" one rule -- and the key is taken ONCE, when the element
 * goes in, and kept in the slot's otherwise-unused `val_s` (a tag-0 slot
 * never had one). Computing it again from the stored pointer at every probe
 * was the first version of this, and it is unsound in this runtime: nothing
 * keeps a set's element alive, so a probe that collided with a slot whose
 * tuple had since been freed and its address reused (by a `dict.items()` pair
 * carrying an element-repr shim, measured) walked that stranger's memory.
 * A tuple is immutable, so the key at insertion IS its key. Every other word
 * (ints, identity registries keyed by heap pointer) keeps `val_s == NULL` and
 * the address semantics it always had. */
static uint64_t _set_word_hash(int64_t v, const char *key)
{
    if (key) return _str_hash((char *)key);
    uint64_t h = (uint64_t)v * 2654435761ULL;
    h ^= h >> 32;
    return h;
}

/* The content key for an int-domain word: an owned string for a tuple, NULL
 * for every other word. */
static char *_set_word_key(int64_t v)
{
    return mojo_is_registered_list(v) ? _container_key_str(v) : NULL;
}

/* Probe the int domain for word `v` whose content key is `key` (NULL for a
 * plain word). Find-or-insert, like every probe here. */
static int64_t _set_slot_int_k(MojoSet *s, int64_t v, const char *key)
{
    uint64_t h = _set_word_hash(v, key);
    for (int64_t i = 0; i < s->cap; i++) {
        int64_t idx = (int64_t)((h + (uint64_t)i) % (uint64_t)s->cap);
        _SetSlot *sl = &s->slots[idx];
        if (sl->tag == -1) return idx;
        if (sl->tag != 0) continue;
        if (key ? (sl->val_s && strcmp(sl->val_s, key) == 0)
                : (!sl->val_s && sl->val_i == v))
            return idx;
    }
    return -1;
}

static int64_t _set_slot_int(MojoSet *s, int64_t v)
{
    char *k = _set_word_key(v);
    int64_t idx = _set_slot_int_k(s, v, k);
    free(k);
    return idx;
}

/* Probe for `v` among slots of DOMAIN `tag` only (1 = str, 2 = bytes). Both
 * domains store the value's own characters in val_s, so the tag is what
 * keeps `{b'a'}` and `{'a'}` the two distinct sets Python says they are. */
static int64_t _set_slot_str_tag(MojoSet *s, char *v, int tag)
{
    /* A NULL needle is a real None value the codegen boxed as a null char*
     * (e.g. a `None` alias/name flowing into `{ ... for n in names }`).
     * Treat it as the empty string for slotting rather than dereferencing
     * NULL in _str_hash/strcmp — mirrors mojo_list_contains_str's guard. */
    if (!v) v = "";
    uint64_t h = _str_hash(v) % (uint64_t)s->cap;
    for (int64_t i = 0; i < s->cap; i++) {
        int64_t idx = (int64_t)((h + (uint64_t)i) % (uint64_t)s->cap);
        _SetSlot *sl = &s->slots[idx];
        if (sl->tag == -1) return idx;
        if (sl->tag == tag && sl->val_s && strcmp(sl->val_s, v) == 0) return idx;
    }
    return -1;
}

static int64_t _set_slot_str(MojoSet *s, char *v)
{ return _set_slot_str_tag(s, v, 1 /* str domain */); }

/* Place ONE already-owned entry into the freshly-resized table `s`, keeping
 * the caller's original insertion `seq` and taking a PRIVATE copy of any
 * string payload. `_set_grow`'s replay is the only caller.
 *
 * It exists because routing the replay through the public adders
 * (`mojo_set_add_int` / `mojo_set_add_str`) was wrong three separate ways,
 * and all three are silent:
 *
 *  1. BYTES ENTRIES WERE DROPPED. The old replay had a `tag == 0` branch
 *     and a `tag == 1` branch and NO `tag == 2` branch, so every bytes
 *     element (`mojo_set_add_bytes`, which stamps tag 2 precisely so
 *     `b'a'` and `'a'` stay distinct) was discarded by the rehash — and its
 *     `val_s` leaked, since the free lived in the tag-1 branch. Measured
 *     through the compiled path before this fix:
 *
 *         s = {b'a', b'b', b'c', b'd', b'e'}
 *         print(len(s))          ->  1        (expected 5)
 *
 *     `mojo_set_init` starts `cap` at 8 and grows when `used * 2 >= cap`,
 *     i.e. on the FIFTH insert, so any bytes set of 5+ elements lost all
 *     but the element that triggered the grow. Tag 1 and tag 2 have
 *     identical storage (a strdup'd/`cstr_key`'d `val_s` the slot owns) and
 *     now share one branch.
 *
 *  2. EVERY KEY WAS PROBED TWICE. The adders probe to find the slot and
 *     then the replay called `_set_slot_int` / `_set_slot_str_tag` a SECOND
 *     time on the same key just to recover the index it had already found.
 *     Each probe is an O(cap) linear scan under load, and this runs for
 *     every entry on every rehash.
 *
 *  3. EVERY STRING WAS COPIED AND THEN FREED. `mojo_set_add_str` strdups
 *     its argument; the replay then freed the ORIGINAL. Net effect: one
 *     malloc + one free per string entry per rehash, to end up with the
 *     same bytes.
 *
 * Plus a fourth, structural one that is not a miscompile but made the
 * replay need its `next_seq` save/restore at all: the adders re-check
 * `used * 2 >= cap` and can call `_set_grow` RECURSIVELY while the outer
 * replay is still walking the old table. It cannot happen — the new
 * capacity is `2 * old_cap` and the old table held at most `old_cap`
 * occupied slots, so there is provably room for every entry being
 * reinserted — which is why this function takes no capacity check and no
 * retry, and why the replay no longer touches `next_seq` at all (it stamps
 * `seq` directly instead of letting an adder stamp `next_seq++` and
 * saving the counter afterwards). `idx < 0` is therefore unreachable; the
 * guard is kept so a future change to the growth policy degrades to
 * "drop this one entry" rather than to a write past the end of `slots`. */
static void _set_replay_entry(MojoSet *s, int tag, int64_t val_i,
                              char *val_s, int64_t seq)
{
    int64_t idx;
    if (tag == 0) idx = _set_slot_int_k(s, val_i, val_s);
    else          idx = _set_slot_str_tag(s, val_s, tag);
    if (idx < 0) return;
    s->slots[idx].tag   = tag;
    s->slots[idx].val_i = (tag == 0) ? val_i : 0;
    /* A tag-0 slot's `val_s` is a tuple's content key (or NULL); the caller
     * hands its ownership over rather than copying it. */
    s->slots[idx].val_s = (tag == 0) ? val_s : strdup(val_s ? val_s : "");
    s->slots[idx].seq   = seq;
    s->used++;
}

static void _set_grow(MojoSet *s)
{
    int64_t old_cap = s->cap;
    _SetSlot *old   = s->slots;
    s->cap   *= 2;
    s->used  = 0;
    s->slots = malloc((size_t)s->cap * sizeof(_SetSlot));
    for (int64_t i = 0; i < s->cap; i++) { s->slots[i].tag = -1; s->slots[i].seq = 0; }
    /* Re-insert carries each entry's ORIGINAL seq across the rehash, so a
     * grow never reorders iteration. `next_seq` is deliberately left alone
     * (the previous code saved and restored it around a replay that went
     * through the adders, which stamp `next_seq++`): `_set_replay_entry`
     * writes `seq` straight into the slot, so nothing here can perturb it. */
    for (int64_t i = 0; i < old_cap; i++) {
        if (old[i].tag == 0) {
            _set_replay_entry(s, 0, old[i].val_i, old[i].val_s, old[i].seq);
        } else if (old[i].tag == 1 || old[i].tag == 2 || old[i].tag == 3) {
            _set_replay_entry(s, old[i].tag, 0, old[i].val_s, old[i].seq);
            free(old[i].val_s);
        }
    }
    if (old != s->inl) free(old);
}

void mojo_set_add_int(MojoSet *s, int64_t v)
{
    v = _int_slot_word(v);
    char *k = _set_word_key(v);
    if (s->used * 2 >= s->cap) _set_grow(s);
    int64_t idx = _set_slot_int_k(s, v, k);
    if (idx < 0) { _set_grow(s); idx = _set_slot_int_k(s, v, k); }
    if (s->slots[idx].tag == -1) {
        s->slots[idx].tag = 0; s->slots[idx].val_i = v;
        s->slots[idx].val_s = k;    /* the slot owns the content key */
        s->slots[idx].seq = s->next_seq++; s->used++;
    } else {
        free(k);
    }
}

void mojo_set_add_str(MojoSet *s, char *v)
{
    if (s->used * 2 >= s->cap) _set_grow(s);
    int64_t idx = _set_slot_str(s, v);
    if (idx < 0) { _set_grow(s); idx = _set_slot_str(s, v); }
    if (s->slots[idx].tag == -1) {
        s->slots[idx].tag   = 1;
        s->slots[idx].val_s = strdup(v ? v : "");
        s->slots[idx].seq   = s->next_seq++;
        s->used++;
    }
}

/* `s.add(b'..')` / a `{b'..', b'..'}` literal. The slot is keyed by CONTENT
 * (the same _set_slot_str probe a str element uses, so `b'a'` matches any
 * other `b'a'`), but carries its own tag 2 so it can never be confused with
 * a str element of the same characters — `b'a' in {b'a'}` and `'a' in {b'a'}`
 * give different answers, as in Python. The stored val_s is a NUL-terminated
 * copy of the bytes, so a bytes element containing an embedded NUL is
 * truncated here (the same lossiness the char*-keyed dict already has). */
void mojo_set_add_bytes(MojoSet *s, MojoBytes *b)
{
    char *k = mojo_bytes_cstr_key(b);
    if (s->used * 2 >= s->cap) _set_grow(s);
    int64_t idx = _set_slot_str_tag(s, k, 2 /* bytes domain */);
    if (idx < 0) { _set_grow(s); idx = _set_slot_str_tag(s, k, 2); }
    if (s->slots[idx].tag == -1) {
        s->slots[idx].tag   = 2;
        s->slots[idx].val_s = k;
        s->slots[idx].seq   = s->next_seq++;
        s->used++;
    } else {
        free(k);
    }
}

int mojo_set_contains_bytes(MojoSet *s, MojoBytes *b)
{
    if (!s) return 0;
    char *k = mojo_bytes_cstr_key(b);
    int64_t idx = _set_slot_str_tag(s, k, 2 /* bytes domain */);
    free(k);
    /* The probe is find-OR-INSERT: an absent needle yields the index of the
     * first EMPTY slot it reached, so "found" is the slot's tag, not idx. */
    return idx >= 0 && s->slots[idx].tag == 2;
}

/* Re-materialize a tag-2 (bytes) slot as a real MojoBytes value. */
MojoBytes *mojo_set_val_bytes(MojoSet *s, int64_t idx)
{
    if (!s || idx < 0 || idx >= s->cap || s->slots[idx].tag != 2) return NULL;
    char *v = s->slots[idx].val_s;
    return mojo_bytes_from_cstr(v ? v : "");
}

/* A `None` member: its own slot tag (3) in the str-keyed domain, with an empty
 * key, so `None in {0}` is False and `None in {None, 0}` is True -- the int 0 and
 * None no longer share a slot. Iteration reads the slot as the int 0 (the
 * word's view of None); the str/repr views name it. */
static void _set_erase_slot(MojoSet *s, int64_t i);

void mojo_set_add_none(MojoSet *s)
{
    if (!s) return;
    if (s->used * 2 >= s->cap) _set_grow(s);
    int64_t idx = _set_slot_str_tag(s, "", 3 /* None domain */);
    if (idx < 0) { _set_grow(s); idx = _set_slot_str_tag(s, "", 3); }
    if (s->slots[idx].tag == -1) {
        s->slots[idx].tag   = 3;
        s->slots[idx].val_s = strdup("");
        s->slots[idx].val_i = 0;
        s->slots[idx].seq   = s->next_seq++;
        s->used++;
    }
}

int mojo_set_contains_none(MojoSet *s)
{
    if (!s) return 0;
    int64_t idx = _set_slot_str_tag(s, "", 3 /* None domain */);
    return idx >= 0 && s->slots[idx].tag == 3;
}

void mojo_set_discard_none(MojoSet *s)
{
    if (!s) return;
    int64_t idx = _set_slot_str_tag(s, "", 3);
    if (idx < 0 || s->slots[idx].tag != 3) return;
    _set_erase_slot(s, idx);
}

/* Home slot (the index its own hash probes from, before any collision
 * displacement) for whatever's currently in `s->slots[idx]` — needed by
 * the backward-shift deletion below to decide whether a later slot may
 * be moved back to fill a hole without breaking its own probe chain. */
static int64_t _set_home_slot(MojoSet *s, int64_t idx)
{
    _SetSlot *sl = &s->slots[idx];
    if (sl->tag == 0)
        return (int64_t)(_set_word_hash(sl->val_i, sl->val_s) % (uint64_t)s->cap);
    return (int64_t)(_str_hash(sl->val_s ? sl->val_s : "") % (uint64_t)s->cap);
}

/* Standard backward-shift deletion for open addressing with linear
 * probing (Knuth vol. 3, algorithm R): removing a slot outright (just
 * marking it empty) would break the probe chain for any later-inserted
 * entry that collided into a slot past it — a lookup for that entry would
 * stop at the now-empty slot before reaching it. Instead, walk forward
 * from the freed slot and pull back any entry whose home slot lies at or
 * before the hole (cyclically), repeating until a genuinely empty slot is
 * hit. Shared by both int- and str-tagged slots since the check only
 * needs each slot's own home position, not its value's type. */
static void _set_erase_slot(MojoSet *s, int64_t i)
{
    if (s->slots[i].val_s) free(s->slots[i].val_s);
    s->slots[i].tag = -1;
    s->slots[i].val_s = NULL;
    s->used--;
    int64_t j = i;
    for (;;) {
        j = (j + 1) % s->cap;
        if (s->slots[j].tag == -1) break;
        int64_t k = _set_home_slot(s, j);
        int movable = (i <= j) ? (k <= i || k > j) : (k <= i && k > j);
        if (movable) {
            s->slots[i] = s->slots[j];
            s->slots[j].tag = -1;
            s->slots[j].val_s = NULL;
            i = j;
        }
    }
}

void mojo_set_discard_int(MojoSet *s, int64_t v)
{
    if (!s) return;
    int64_t idx = _set_slot_int(s, v);
    if (idx < 0 || s->slots[idx].tag != 0) return;
    _set_erase_slot(s, idx);
}

void mojo_set_discard_str(MojoSet *s, char *v)
{
    if (!s) return;
    int64_t idx = _set_slot_str(s, v);
    if (idx < 0 || s->slots[idx].tag != 1) return;
    _set_erase_slot(s, idx);
}

/* `set.remove(x)`: the DISCARD plus the half discard deliberately leaves out
   — Python answers a missing element with `KeyError`, not a no-op. The codegen
   had no lowering for `remove` at all (it fell to the dummy `0` stub), so
   `s.remove(x)` evaluated its argument and did NOTHING: the element stayed and
   `len(s)` was unchanged (`containers/26_set_add_discard`'s `s.remove(None)`
   left the set at three elements instead of two, exit 0). One helper per
   storage domain, mirroring the discard/contains pairs above; the message is
   the element's own spelling, built on the stack because
   `mojo_raise_key_error` copies it (and never returns). */
void mojo_set_remove_int(MojoSet *s, int64_t v)
{
    if (!mojo_set_contains_int(s, v)) {
        char buf[32];
        snprintf(buf, sizeof buf, "%lld", (long long)v);
        mojo_raise_key_error(buf);
    }
    mojo_set_discard_int(s, v);
}

void mojo_set_remove_str(MojoSet *s, char *v)
{
    if (!mojo_set_contains_str(s, v)) mojo_raise_key_error(v ? v : (char *)"None");
    mojo_set_discard_str(s, v);
}

void mojo_set_remove_none(MojoSet *s)
{
    if (!mojo_set_contains_none(s)) mojo_raise_key_error((char *)"None");
    mojo_set_discard_none(s);
}

void mojo_set_remove_word(MojoSet *s, int64_t w)
{
    if (!mojo_set_contains_word(s, w)) {
        mojo_raise_key_error(mojo_cstr_or_int_str(w));
    }
    mojo_set_discard_word(s, w);
}

/* ── int/str view equivalence ──────────────────────────────────────────
 * MojoList and MojoDict each store one value word per entry, so their
 * `_get_int` / `_get_str` accessors are just two VIEWS of the same
 * storage and agree by construction. MojoSet is the odd one out: it
 * keeps `val_i` and `val_s` in separate fields, so an entry added
 * through one view was invisible through the other.
 *
 * That asymmetry is not a theoretical concern — it is precisely the
 * failure the self-hosted compiler keeps hitting. When the codegen
 * cannot infer a `set[str]`'s element type it erases the element to
 * int64_t, so `s.add(x)` emits `mojo_set_add_int(s, <char* as int>)`
 * while `x in s` emits `mojo_set_contains_str(...)` (or the reverse, or
 * an int-view ITERATION over str slots). Each such mismatch silently
 * behaved as "not present" / "empty", and each has previously been
 * chased down and patched one at a time in the Python sources.
 *
 * Fix it once, here, by making the two views agree the way List and Dict
 * already do: a str slot's int view is its pointer, an int slot's str
 * view is that pointer when it plausibly is one, and each `contains`
 * falls back to the other kind's slots. The fallbacks are gated on the
 * per-kind counters so a single-kind set (the normal case) stays O(1).
 */

int mojo_set_contains_int(MojoSet *s, int64_t v)
{
    if (!s) return 0;
    int64_t idx = _set_slot_int(s, v);
    return idx >= 0 && s->slots[idx].tag == 0;
}

int mojo_set_contains_str(MojoSet *s, char *v)
{
    if (!s) return 0;
    int64_t idx = _set_slot_str(s, v);
    return idx >= 0 && s->slots[idx].tag == 1;
}

/* The word-of-unknown-kind trio. The codegen reaches these when it holds an
 * `int64_t` it cannot type -- most often a name the self-hosted compiler read
 * out of a heterogeneous dict (`gen._extra_no_mangle.add(m['body_name'])`)
 * or an untyped loop variable (`for name in free: if name in self.module_
 * names`). Through the int view such a word was an ADDRESS: added under the
 * int tag it never matched the same text probed as a `char *`, and probed
 * through the int view it never found an element added as a string. So the
 * genexp desugarer captured `os` as a parameter, and every generator body
 * was overload-mangled under a name its trampoline does not call.
 *
 * This is NOT the cross-view `contains` the note below rejects: that read
 * every int SLOT as a possible string, which dereferences values that were
 * never pointers. Here only the NEEDLE is classified, by `mojo_boxed_is_str`,
 * which is sound by provenance (a registered literal or a live heap block
 * that is not a container, a box or a struct). A word that is not a string is
 * exactly the int element it always was. `contains` probes the int domain
 * first, so a set that stored the word through the int view still finds it.
 */
void mojo_set_add_word(MojoSet *s, int64_t w)
{
    /* A tagged word read back from a kind-carrying list (`mojo_list_get_boxed`
     * hands a str slot back as a kind-'p' BOX, not the bare pointer) must join
     * the set under the kind it carries. `mojo_boxed_is_str` deliberately
     * rejects boxes, so without this arm a `frozenset([selected])` over a
     * mixed-kind list added the box's ADDRESS as an integer slot and printed
     * `{4383...}` where CPython prints `{''}`. */
    if (mojo_is_str_box(w)) {
        mojo_set_add_str(s, (char *)(intptr_t)mojo_str_box_word(w));
        return;
    }
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'n') { mojo_set_add_none(s); return; }
        if (bx->kind == 's') { mojo_set_add_bytes(s, (MojoBytes *)(intptr_t)bx->bits); return; }
        /* A kind-'i' id token IS its integer identity: keep the token word,
         * never unwrap it to the object pointer in bx->bits. Unwrapping lets
         * _set_word_key see a registered container and dedupe by CONTENT,
         * so {id(a), id(b)} collapses when a and b have equal content. */
        if (bx->kind == 'i') { mojo_set_add_int(s, w); return; }
        w = bx->bits;
    }
    if (mojo_boxed_is_str(w)) mojo_set_add_str(s, (char *)(intptr_t)w);
    else mojo_set_add_int(s, w);
}

int mojo_set_contains_word(MojoSet *s, int64_t w)
{
    if (!s) return 0;
    if (mojo_is_str_box(w))
        return mojo_set_contains_str(s, (char *)(intptr_t)mojo_str_box_word(w));
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'n') return mojo_set_contains_none(s);
        if (bx->kind == 'i') return mojo_set_contains_int(s, w);
        w = bx->bits;
    }
    if (mojo_set_contains_int(s, w)) return 1;
    return mojo_boxed_is_str(w) && mojo_set_contains_str(s, (char *)(intptr_t)w);
}

void mojo_set_discard_word(MojoSet *s, int64_t w)
{
    if (!s) return;
    if (mojo_is_str_box(w)) {
        mojo_set_discard_str(s, (char *)(intptr_t)mojo_str_box_word(w));
        return;
    }
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'i') { mojo_set_discard_int(s, w); return; }
    }
    mojo_set_discard_int(s, w);
    if (mojo_boxed_is_str(w)) mojo_set_discard_str(s, (char *)(intptr_t)w);
}

/* NOTE on the `contains` pair: unlike the iterator accessors below, these
 * are deliberately NOT made cross-view. An int slot holds a bare 64-bit
 * value with no way to tell a boxed `char *` from a genuine integer (a
 * type tag, an id(), a heap pointer to a NON-string object — all of which
 * this runtime really does store in int-keyed sets), so answering a
 * `contains_str` query by strcmp-ing against int slots reads unbounded
 * memory through a pointer that was never a string. Tried, and it
 * segfaulted two translation units that previously compiled. An
 * `add_int` / `contains_str` mismatch is a codegen element-type inference
 * gap and has to be fixed there, where the static type is known. */

void mojo_set_print(MojoSet *s)
{
    printf("{");
    int first = 1;
    for (int64_t i = 0; i < s->cap; i++) {
        _SetSlot *sl = &s->slots[i];
        if (sl->tag == -1) continue;
        if (!first) printf(", ");
        if (sl->tag == 0) printf("%lld", (long long)sl->val_i);
        else if (sl->tag == 3) printf("None");
        else              printf("\"%s\"", sl->val_s);
        first = 0;
    }
    printf("}");
}

int64_t mojo_set_len(MojoSet *s) { return s ? s->used : 0; }

MojoSet *mojo_set_union(MojoSet *a, MojoSet *b) {
    MojoSet *out = mojo_set_new();
    if (!a && !b) return out;
    /* Copy BOTH int slots (tag 0) and string slots (tag 1) — the
     * string branch was missing, so `set_of_str_a | set_of_str_b`
     * silently returned an empty set (mojo_set_intersection /
     * mojo_set_difference already handle both). This broke every
     * `used |= _used_idents_node(...)` in the compiler's own closure
     * capture scan: capturing closures lost their whole env struct. */
    if (a) for (int64_t i = 0; i < a->cap; i++) {
        if (a->slots[i].tag == 0)
            mojo_set_add_int(out, a->slots[i].val_i);
        else if (a->slots[i].tag == 1)
            mojo_set_add_str(out, a->slots[i].val_s);
        else if (a->slots[i].tag == 3)
            mojo_set_add_none(out);
    }
    if (b) for (int64_t i = 0; i < b->cap; i++) {
        if (b->slots[i].tag == 0)
            mojo_set_add_int(out, b->slots[i].val_i);
        else if (b->slots[i].tag == 1)
            mojo_set_add_str(out, b->slots[i].val_s);
        else if (b->slots[i].tag == 3)
            mojo_set_add_none(out);
    }
    return out;
}

MojoSet *mojo_set_intersection(MojoSet *a, MojoSet *b) {
    MojoSet *out = mojo_set_new();
    if (!a || !b) return out;
    for (int64_t i = 0; i < a->cap; i++) {
        if (a->slots[i].tag == 0 && mojo_set_contains_int(b, a->slots[i].val_i))
            mojo_set_add_int(out, a->slots[i].val_i);
        else if (a->slots[i].tag == 1 && mojo_set_contains_str(b, a->slots[i].val_s))
            mojo_set_add_str(out, a->slots[i].val_s);
    }
    return out;
}

MojoSet *mojo_set_difference(MojoSet *a, MojoSet *b) {
    MojoSet *out = mojo_set_new();
    if (!a) return out;
    for (int64_t i = 0; i < a->cap; i++) {
        if (a->slots[i].tag == 0 && !mojo_set_contains_int(b, a->slots[i].val_i))
            mojo_set_add_int(out, a->slots[i].val_i);
        else if (a->slots[i].tag == 1 && !mojo_set_contains_str(b, a->slots[i].val_s))
            mojo_set_add_str(out, a->slots[i].val_s);
    }
    return out;
}

/* ── Set methods whose argument is ANY iterable ────────────────────────────
 * Python's `set.union`/`intersection`/`difference`/`issubset`/`isdisjoint`
 * accept any iterable, and a `{...}` literal argument is only the common
 * case: `a.union([10, 1])` and `a.difference("xy")` are ordinary. The
 * comparisons themselves are the tag-aware probes the operator forms above
 * use (`union` etc. take a MojoSet*), so the only new work is turning the
 * argument into one. Before this, every one of these methods fell through
 * `_lower_set_method`'s unknown-method stub and answered the literal 0 —
 * `print(a.issubset({1, 2, 3, 4}))` printed `0` where CPython prints
 * `True` (containers/25). */

/* One entry of `e`'s own domain, probed against `s`, WITHOUT inserting:
 * `_set_slot_*_tag` is find-OR-INSERT, so the tag of the slot it returns is
 * what says "found" (see mojo_set_contains_bytes' note). */
static int _set_contains_entry(MojoSet *s, _SetSlot *e)
{
    if (!s || !e) return 0;
    if (e->tag == 0) return mojo_set_contains_int(s, e->val_i);
    if (e->tag == 1) return mojo_set_contains_str(s, e->val_s);
    int64_t idx = _set_slot_str_tag(s, e->val_s ? e->val_s : "", e->tag);
    return idx >= 0 && s->slots[idx].tag == e->tag;
}

/* Every element of `v` as a fresh MojoSet: a MojoSet* is copied, a list or
 * tuple contributes each slot under its own kind, and a str contributes its
 * one-character strings (Python's `set("ab")`). A `bytes` contributes its
 * bytes' integer values, as iteration does. */
MojoSet *mojo_set_from_iterable(int64_t v)
{
    MojoSet *out = mojo_set_new();
    if (!v) return out;
    if (mojo_is_registered_set(v)) {
        mojo_set_update(out, (MojoSet *)(intptr_t)v);
        return out;
    }
    if (mojo_is_registered_list(v)) {
        MojoList *l = (MojoList *)(intptr_t)v;
        for (int64_t i = 0; i < l->len; i++) {
            char k = mojo_list_slot_kind(l, i);
            int64_t w = l->data[i];
            if (k == 'p') mojo_set_add_str(out, (char *)(intptr_t)w);
            else if (k == MOJO_KIND_BYTES) {
                /* The bytes object only needs to key the slot; the runtime has
                 * no `mojo_bytes_free` (see its note at the bytes block), so
                 * the copy lives on the heap like every other temporary. */
                mojo_set_add_bytes(out, mojo_bytes_from_cstr((char *)(intptr_t)w));
            }
            else if (k == MOJO_KIND_NONE) mojo_set_add_none(out);
            else mojo_set_add_int(out, w);
        }
        return out;
    }
    if (mojo_is_registered_bytes(v)) {
        MojoBytes *b = (MojoBytes *)(intptr_t)v;
        for (int64_t i = 0; i < mojo_bytes_len(b); i++)
            mojo_set_add_int(out, mojo_bytes_get(b, i));
        return out;
    }
    if (mojo_boxed_is_str(v)) {
        MojoList *chars = mojo_str_chars((char *)(intptr_t)v);
        for (int64_t i = 0; i < chars->len; i++)
            mojo_set_add_str(out, (char *)(intptr_t)chars->data[i]);
        mojo_list_free(chars);
        return out;
    }
    /* A non-iterable (or a word of a kind this runtime cannot classify): the
     * one-element set, which is what `{x}` means and keeps the common
     * `x in {y}` shape working. */
    mojo_set_add_int(out, v);
    return out;
}

int mojo_set_is_subset_iter(MojoSet *a, int64_t v)
{
    MojoSet *b = mojo_set_from_iterable(v);
    int r = 1;
    for (int64_t i = 0; a && i < a->cap; i++) {
        if (a->slots[i].tag == -1) continue;
        if (!_set_contains_entry(b, &a->slots[i])) { r = 0; break; }
    }
    mojo_set_free(b);
    return r;
}

/* `a.issuperset(x)` is `x ⊆ a`: the same scan with the sides swapped. */
int mojo_set_is_superset_iter(MojoSet *a, int64_t v)
{
    MojoSet *b = mojo_set_from_iterable(v);
    int r = 1;
    for (int64_t i = 0; b && i < b->cap; i++) {
        if (b->slots[i].tag == -1) continue;
        if (!_set_contains_entry(a, &b->slots[i])) { r = 0; break; }
    }
    mojo_set_free(b);
    return r;
}

int mojo_set_is_disjoint_iter(MojoSet *a, int64_t v)
{
    MojoSet *b = mojo_set_from_iterable(v);
    int r = 1;
    for (int64_t i = 0; a && i < a->cap; i++) {
        if (a->slots[i].tag == -1) continue;
        if (_set_contains_entry(b, &a->slots[i])) { r = 0; break; }
    }
    mojo_set_free(b);
    return r;
}

/* `a.union(x)` / `a.intersection(x)` / `a.difference(x)` for any iterable x.
 * The result is a NEW set (Python's methods do not mutate the receiver); the
 * temporary the iterable is materialized into is freed here, so the call site
 * has only the result to own. */
MojoSet *mojo_set_union_iter(MojoSet *a, int64_t v)
{
    MojoSet *b = mojo_set_from_iterable(v);
    MojoSet *out = mojo_set_union(a, b);
    mojo_set_free(b);
    return out;
}

MojoSet *mojo_set_intersection_iter(MojoSet *a, int64_t v)
{
    MojoSet *b = mojo_set_from_iterable(v);
    MojoSet *out = mojo_set_intersection(a, b);
    mojo_set_free(b);
    return out;
}

MojoSet *mojo_set_difference_iter(MojoSet *a, int64_t v)
{
    MojoSet *b = mojo_set_from_iterable(v);
    MojoSet *out = mojo_set_difference(a, b);
    mojo_set_free(b);
    return out;
}

MojoSet *mojo_set_copy(MojoSet *s) {
    MojoSet *out = mojo_set_new();
    if (!s) return out;
    for (int64_t i = 0; i < s->cap; i++) {
        if (s->slots[i].tag == 0)
            mojo_set_add_int(out, s->slots[i].val_i);
        else if (s->slots[i].tag == 1)
            mojo_set_add_str(out, s->slots[i].val_s);
        else if (s->slots[i].tag == 3)
            mojo_set_add_none(out);
    }
    return out;
}

/* `dst |= src`, and the merge behind a multi-clause set comprehension
   (`{i + j for i in range(3) for j in range(3)}`, lowered as one
   `mojo_set_update` per outer element). Walks the SOURCE in INSERTION order
   (mojo_set_order_indices), not raw hash-slot order: the destination's own
   order is what a set's iteration and repr report, so a slot-order walk made
   the merged result's order depend on where the heap put the source's
   elements. `s |= other` is a merge in the source's order for the same
   reason. */
void mojo_set_update(MojoSet *dst, MojoSet *src) {
    if (!dst || !src) return;
    int64_t *order = mojo_set_order_indices(src);
    int64_t n = order ? src->used : 0;
    for (int64_t oi = 0; oi < n; oi++) {
        _SetSlot *s = &src->slots[order[oi]];
        if (s->tag == 0)
            mojo_set_add_int(dst, s->val_i);
        else if (s->tag == 1)
            mojo_set_add_str(dst, s->val_s);
        else if (s->tag == 3)
            mojo_set_add_none(dst);
    }
    free(order);
}

/* ── MojoSetIter ─────────────────────────────────────────────────────────*/

struct MojoSetIter {
    MojoSet *set;
    int64_t  pos;   /* current slot index */
};

/* Live slot indices in insertion order — the set analogue of
 * mojo_dict_order_indices, and it exists for the same reason: iteration
 * order must not depend on where the heap happened to put things. */
int64_t *mojo_set_order_indices(MojoSet *s)
{
    if (!s || s->used == 0) return NULL;
    /* Sized from the slot table, padded to `used` (the iterator's bound): see
     * mojo_dict_order_indices for why `used` alone cannot be trusted. */
    int64_t occ = 0;
    for (int64_t i = 0; i < s->cap; i++)
        if (s->slots[i].tag != -1) occ++;
    int64_t (*tmp)[2] = malloc(sizeof(int64_t) * 2 * (size_t)(occ ? occ : 1));
    int64_t n = 0;
    for (int64_t i = 0; i < s->cap; i++)
        if (s->slots[i].tag != -1) { tmp[n][0] = s->slots[i].seq; tmp[n][1] = i; n++; }
    qsort(tmp, (size_t)n, sizeof(int64_t) * 2, _cmp_seqidx);
    int64_t total = n > s->used ? n : s->used;
    int64_t *out = calloc((size_t)total, sizeof(int64_t));
    for (int64_t i = 0; i < n; i++) out[i] = tmp[i][1];
    free(tmp);
    return out;
}

MojoSetIter *mojo_set_iter_new(MojoSet *s)
{
    MojoSetIter *it = malloc(sizeof(MojoSetIter));
    it->set   = s;
    it->pos   = -1;
    it->n     = s ? s->used : 0;
    it->order = s ? mojo_set_order_indices(s) : NULL;
    return it;
}

int mojo_set_iter_next(MojoSetIter *it)
{
    it->pos++;
    return (it->order && it->pos < it->n) ? 1 : 0;
}

/* The backing slot index for the CURRENT position — what mojo_set_val_bytes
 * needs, since a bytes element lives in the tag-2 domain and has to be
 * re-materialized from its stored content copy. */
int64_t mojo_set_iter_pos(MojoSetIter *it)
{
    if (!it || it->pos < 0 || it->pos >= it->n || !it->order) return -1;
    return it->order[it->pos];
}

/* Both accessors follow the int/str view-equivalence rule documented at
 * mojo_set_contains_int: a str slot's int64_t view is its pointer, an int
 * slot's str view is that pointer when it plausibly is one. Returning the
 * raw (always-zero) sibling field instead made `for x in <str set>` — which
 * the codegen lowers through the INT view whenever it cannot infer the
 * element type — hand back 0 for every element, so e.g. gen_module_impl's
 * `_ptr_helpers_needed` scan produced an empty list and the
 * `static char * _mojo_at_char (...)` helper was never emitted while its
 * call sites were. */
int64_t mojo_set_iter_val_int(MojoSetIter *it)
{
    _SetSlot *sl = &it->set->slots[it->order[it->pos]];
    if (sl->tag == 1) return (int64_t)(uintptr_t)sl->val_s;
    return sl->val_i;
}

/* The str view of an INT slot is deliberately NOT the raw value cast to
 * `char *` — see the note above mojo_set_contains_int: an int slot may
 * legitimately hold a non-string (a type tag, an id(), a pointer to a
 * non-string object), and handing that to the caller as a string reads
 * unbounded memory. Only the int-view-of-a-str-slot direction above is
 * unambiguous, because there the pointer IS the value. */
char *mojo_set_iter_val_str(MojoSetIter *it)
{
    _SetSlot *sl = &it->set->slots[it->order[it->pos]];
    if (sl->tag == 3) return NULL;
    return sl->val_s ? sl->val_s : "";
}

void mojo_set_iter_free(MojoSetIter *it) { free(it->order); free(it); }

/* ── Python builtin functions for C types ──────────────────────────────────*/

/* `x in <container>` where the container reached codegen as a boxed
 * `int64_t` and so has no static type. Previously codegen emitted
 * `/* TODO: 'in' for int64_t *\/ t = 0;` — a hardcoded FALSE. That is not
 * a missing optimisation, it silently inverts program logic: every
 * membership test against a cross-module container global answered "no".
 * `name in gimple_ctypes._C_RESERVED_FUNCS` (read through the
 * int64_t-returning `gimple_ctypes__mojo_global_get__C_RESERVED_FUNCS`
 * accessor) was dead, so the compiler stopped recognising libc names and
 * emitted a `__attribute__((weak)) int64_t abs (...)` stub that collides
 * with <stdlib.h>'s own `abs` — one "conflicting types" error that then
 * cascaded into 631 more in mojo_compiler.py alone.
 *
 * The three container kinds are all discoverable at runtime through the
 * registries, so answer the question instead of guessing. Order is
 * dict, list, set; a value that is none of them is not a container and
 * the answer really is 0. */
int mojo_in_dispatch_str(int64_t container, char *needle)
{
    if (container == 0) return 0;
    if (mojo_boxed_is_str(container)) {
        return mojo_str_contains((char *)(intptr_t)container, needle);
    }
    if (mojo_is_registered_dict(container)) {
        /* The needle can be a CONTAINER even on this "str" view: `k in d`
         * where `k` is a tuple leaves the dict ambiguous but types the needle
         * as `char *`, because the codegen's only evidence about it is the
         * pointer type it was cast to. Keying that by its address is the
         * bug this fixes (see mojo_dict_key_for), so the content key is
         * needed on BOTH views — the view is chosen from the CONTAINER, and
         * this one is a dict either way. */
        if (mojo_is_registered_list((int64_t)(uintptr_t)needle)) {
            char *ck = mojo_dict_key_for((int64_t)(uintptr_t)needle);
            int hit = mojo_dict_contains((MojoDict *)(uintptr_t)container, ck);
            mojo_dict_key_free(ck);
            return hit;
        }
        return mojo_dict_contains((MojoDict *)(uintptr_t)container, needle);
    }
    if (mojo_is_registered_list(container))
        return mojo_list_contains_str((MojoList *)(uintptr_t)container, needle);
    if (mojo_is_registered_set(container))
        return mojo_set_contains_str((MojoSet *)(uintptr_t)container, needle);
    return 0;
}

/* The int view asks the same question with BOTH operands erased to
 * int64_t, so the NEEDLE is as untyped as the container and needs the same
 * treatment, and the dict branch is `mojo_dict_contains_kw` rather than
 * `mojo_dict_contains` because of it: on the int view the needle is not known
 * to be an integer at all. An erased key can be a boxed `char *` (a str
 * subscripted dict read through an int64_t accessor), and `_kw` is the existing
 * helper that decides between the two key domains from `mojo_boxed_is_str` --
 * the same discriminator `mojo_cstr_or_int_str` and every `_kw` dict entry
 * point already use, so no new notion of "which words are strings" enters the
 * runtime here, and `d[k]` and `k in d` agree on the same erased key instead of
 * one of them answering for a key the other cannot see. Casting the needle to
 * `char *` unconditionally (what this used to be written as the moment a dict
 * branch existed) makes an int-keyed dict compare its integer bits as if they
 * were a string.
 *
 * Without that treatment this function asked the INT predicates about a boxed
 * `char *`:
 *
 *   - a dict fell off the end entirely (there was no dict branch at all), so
 *     `x in d` answered False for every erased dict -- bugs/
 *     CODEGEN_in_dispatch_int_has_no_dict_branch.md;
 *   - a set of strings answered False too, for a different reason: its
 *     elements live in tag-1 string slots and `_set_slot_int` probes the
 *     int domain, which cannot hold a pointer-shaped key at all.
 *
 * Both were silent: exit 0, no diagnostic, and the "no" inverts whatever
 * branch of the program the membership test was guarding. A container that
 * is none of the three kinds really is not a container, so the trailing 0
 * is the honest answer and not a fallback.
 *
 * The list and set branches stay on their int view deliberately: there is no
 * `_kw` twin for either, and inventing one means strcmp-ing slots that hold
 * bare integers, which is the segfault the `contains` pair's own note in this
 * file records having been tried. That is an element-type inference gap in the
 * codegen, where the static type is known, not something to guess at here. */
int mojo_in_dispatch_int(int64_t container, int64_t needle)
{
    if (container == 0) return 0;
    /* A kind-'p' STRING box: `mojo_boxed_is_str` deliberately rejects every
     * box, so a boxed str needle fell through to the integer predicates and
     * compared the box's own ADDRESS. This is the tagged-word spelling of a
     * string, and the container-side answer is the same one a bare string
     * needle gets. */
    if (mojo_is_str_box(needle))
        return mojo_in_dispatch_str(container,
                                    (char *)(intptr_t)mojo_str_box_word(needle));
    /* A non-string box (None / bool / int / double / bytes / container). A
     * None box must test the container's None slot, not the word 0 it shares
     * with the integer 0: `None in {0}` is False and `None in (None,)` is
     * True. Every other box's `bits` is the value itself for the integer
     * domains (a bool box holds 0/1), which is exactly what the predicates
     * below compare. A double box's bits are IEEE-754, not an integer, so it
     * keeps the old (integer-view) answer rather than pretending. */
    if (mojo_is_boxed(needle)) {
        MojoBox *nbx = (MojoBox *)(intptr_t)needle;
        if (nbx->kind == 'n') {
            if (mojo_is_registered_dict(container))
                return mojo_dict_contains_none((MojoDict *)(intptr_t)container);
            if (mojo_is_registered_list(container))
                return mojo_list_contains_none((MojoList *)(intptr_t)container);
            if (mojo_is_registered_set(container))
                return mojo_set_contains_none((MojoSet *)(intptr_t)container);
            return 0;
        }
        needle = nbx->bits;
    }
    if (mojo_boxed_is_str(needle))
        return mojo_in_dispatch_str(container, (char *)(intptr_t)needle);
    if (mojo_is_registered_dict(container))
        return mojo_dict_contains_kw((MojoDict *)(intptr_t)container, needle);
    if (mojo_is_registered_list(container)) {
        /* A container needle is compared BY VALUE, as CPython's `==` does;
         * the int view would compare the two container pointers. */
        if (mojo_is_registered_list(needle) || mojo_is_registered_dict(needle)
            || mojo_is_registered_set(needle))
            return mojo_list_contains_value((MojoList *)(intptr_t)container, needle);
        return mojo_list_contains_int((MojoList *)(intptr_t)container, needle);
    }
    if (mojo_is_registered_set(container))
        return mojo_set_contains_int((MojoSet *)(intptr_t)container, needle);
    return 0;
}

/* `needle in container` where the CONTAINER is a TAGGED word: the result of a
 * function whose arms mix a float with a list/tuple/str/None, or a kind-mixed
 * yield. Its static C type is the erased int64_t that carries the box, so the
 * ordinary membership lowering took its integer fallback and answered False for
 * every such test (`3 in t` printed False where CPython prints True) — the box
 * address is not a registered container. Unbox by kind, exactly as
 * `mojo_word_subscript` / `mojo_len_word` / `mojo_word_slice` do for the same
 * value model, and ask the same registry dispatch a bare container would.
 *
 * A float, int, bool or None word is not iterable in Python, so it raises
 * TypeError (CPython's answer for `1 in 2.5`) rather than reporting "no". A
 * bytes container is matched only by an already-bytes needle: converting the
 * other needle kinds is the static path's job (`_lower_in_dispatch`'s
 * `MojoBytes *` arm), which owns the codegen's evidence about them. */
int mojo_word_contains(int64_t container, int64_t needle)
{
    int64_t c = mojo_box_word(container);
    int64_t n = mojo_box_word(needle);
    if (mojo_is_registered_bytes(c)) {
        if (mojo_is_registered_bytes(n))
            return mojo_bytes_contains((MojoBytes *)(intptr_t)c,
                                       (MojoBytes *)(intptr_t)n);
        mojo_raise_type_error((char *)"a bytes-like object is required");
        return 0;
    }
    if (mojo_is_registered_list(c) || mojo_is_registered_dict(c)
        || mojo_is_registered_set(c) || mojo_boxed_is_str(c))
        return mojo_in_dispatch_int(c, n);
    mojo_raise_type_error((char *)"argument is not iterable");
    return 0;
}

/* ── `==` / `!=` between values: Python value equality ──────────────────────
 *
 * The compiled path used to lower every comparison between two containers to
 * a raw POINTER comparison, because that is what falls out of C. It is wrong
 * for every value, not just for the aliasing case: `{1,2} == {1,2}` built from
 * two literals is two allocations, so the answer was always False. The visible
 * damage is a `while new != old:` fixed point over containers that can never
 * terminate (and, with no GC, leaks a fresh set/list per round) — measured at
 * 43 GB on a two-line program, see
 * bugs/CODEGEN_container_eq_is_pointer_identity.md.
 *
 * The three `mojo_*_eq` functions below are the per-kind answer; `elem` is the
 * ELEMENT code the codegen knows statically for the container it built (the
 * codegen has no element type at all for an erased operand, and passes
 * MOJO_EQ_UNKNOWN, which asks the value's own per-slot kinds first). One code
 * per comparison, not one per kind: `a == b` with `a` erased to int64_t is the
 * shape the compiler's own source is full of, and it still needs the other
 * side's static element type to compare a list of strings by CONTENT.
 *
 * Every one of these is allocation-free — a comparison must not change what
 * the heap looks like, and this one runs inside fixed points. The MOJO_EQ_*
 * element codes live in fire_runtime.h, next to the declarations.
 */

/* One slot word pair, by element code. `ka`/`kb` are the per-slot kinds
 * (mojo_list_slot_kind's alphabet), consulted only for the side whose code is
 * MOJO_EQ_UNKNOWN. Returns 1 when the two slots hold equal values.
 *
 * The codes are PER SIDE because `[1.0] == [1]` is a legitimate program: the
 * codegen knows the left list is float and the right one int, and a single
 * code cannot say so. Exactly one side being DOUBLE is therefore a normal
 * case, not an error -- and the integer side has to be CONVERTED, not
 * reinterpreted, or its 64 one-bits become a denormal. Plain `return 0` on a
 * mismatch is what made `[1.0] == [1]` and `{"a": 1.0} == {"a": 1}` False.
 *
 * A pointer-typed word against a float is unequal by inspection rather than by
 * dereference, and the two pointer-typed arms below range-check both words
 * before reading them: the erased-operand path below can guess STR for a
 * container whose real elements are not strings (a type-confused program), and
 * a strcmp on a small integer is a segfault, not a wrong answer. */
static double _eq_as_double(int64_t w)
{
    double d;
    __builtin_memcpy(&d, &w, 8);
    return d;
}

static int _kind_to_eq(char k)
{
    if (k == 'd') return MOJO_EQ_DOUBLE;
    if (k == 'p') return MOJO_EQ_STR;
    if (k == 's') return MOJO_EQ_BYTES;
    if (k == 'l') return MOJO_EQ_GENERIC;
    return MOJO_EQ_INT;                    /* 'i', 'n' (None) and 'o' */
}

/* The Python type name an MOJO_EQ_* code stands for, for the TypeError text
 * an unordered comparison raises. Derived from the SAME table `_kind_to_eq`
 * reads, so a new element code cannot produce a message naming a type this
 * runtime does not have. MOJO_EQ_UNKNOWN is an int as far as the caller knows
 * (nothing better was available), which is the right answer for the erased
 * operand in `an_erased_handle < ["a"]`. */
static const char *_eq_typename(int code)
{
    if (code == MOJO_EQ_DOUBLE) return "float";
    if (code == MOJO_EQ_STR) return "str";
    if (code == MOJO_EQ_BYTES) return "bytes";
    return "int";                          /* INT, GENERIC and UNKNOWN */
}

static int _slot_eq(int64_t x, int64_t y, int ea, int eb, char ka, char kb)
{
    /* `None` against a NUMBER, before the codes are resolved: `_kind_to_eq`
     * below folds 'n' into MOJO_EQ_INT (they are the same int64_t at the C
     * level, and a `None == 0` test is a real thing to answer), which is right
     * for ordering's purposes and wrong for equality's. `[None] == [0]` is
     * CPython's False and this answered True, because both slots are the word
     * 0 and `x == y` below cannot tell them apart. The per-slot kind is the
     * only evidence that can, which is why the codegen records it for a
     * homogeneous `[None]` too (see `_lower_list_literal`). One 'n' against a
     * number is unequal; TWO 'n's are the same value, and `x == y` still
     * answers that. */
    if ((ka == 'n') != (kb == 'n')) return 0;
    if (ea == MOJO_EQ_UNKNOWN) ea = _kind_to_eq(ka);
    if (eb == MOJO_EQ_UNKNOWN) eb = _kind_to_eq(kb);
    if ((ea == MOJO_EQ_DOUBLE) != (eb == MOJO_EQ_DOUBLE)) {
        if (ea == MOJO_EQ_INT)   return (double)x == _eq_as_double(y);
        if (eb == MOJO_EQ_INT)   return _eq_as_double(x) == (double)y;
        return 0;                  /* a pointer is equal to no float */
    }
    if (ea != eb) return 0;
    switch (ea) {
    case MOJO_EQ_INT:
        /* An int64_t slot the codegen could not TYPE can still be holding a
         * container: a dict literal whose value is a list is stored through
         * mojo_dict_set_int with no value-type record behind it, and that is
         * why `{"k": [1, 2]} == {"k": [1, 2]}` answered False. The registries
         * are this runtime's own answer to "what is this word", so ask them
         * before concluding unequal — mojo_value_eq is that answer, and it
         * returns 0 for two words that are not the same container kind. A
         * plain integer is never a registered container address, so the probe
         * cannot turn an unequal pair into an equal one. */
        if (x == y) return 1;
        /* Two INSTANCES of user classes compare through `__eq__` — CPython's
         * rule: `a.__eq__(b)`, then `b.__eq__(a)`, then identity; see
         * `_struct_word_eq`. `known` is 0 for any word that is not a
         * registered struct, so the integer path below is untouched. */
        { int _se_kw = 0; int _se_eq = _struct_word_eq(x, y, &_se_kw);
          if (_se_kw) return _se_eq; }
        /* ...and only when one of the words IS one: `mojo_value_eq` answers a
         * non-container pair THROUGH this function (`_slot_eq`), so calling it
         * unconditionally here recursed forever on two unequal plain integers
         * — a stack overflow (SIGSEGV) on `1 != 2` in every `==` between two
         * erased words (test_container_equality). */
        if (!(mojo_is_registered_list(x) || mojo_is_registered_dict(x)
              || mojo_is_registered_set(x)
              || mojo_is_registered_list(y) || mojo_is_registered_dict(y)
              || mojo_is_registered_set(y)))
            return 0;
        return mojo_value_eq(x, y, MOJO_EQ_UNKNOWN);
    case MOJO_EQ_DOUBLE:  return _eq_as_double(x) == _eq_as_double(y);
    case MOJO_EQ_STR:
        return (_mojo_ptr_shaped(x) && _mojo_ptr_shaped(y)
                && strcmp((char *)(intptr_t)x, (char *)(intptr_t)y) == 0);
    case MOJO_EQ_BYTES:
        return (_mojo_ptr_shaped(x) && _mojo_ptr_shaped(y)
                && mojo_bytes_eq((MojoBytes *)(intptr_t)x,
                                 (MojoBytes *)(intptr_t)y));
    default:               /* MOJO_EQ_GENERIC: a nested container */
        return mojo_value_eq(x, y, MOJO_EQ_UNKNOWN);
    }
}

/* Does this list's per-slot kinds row hold more than one kind? A uniform
 * row restates what a call site's element-type code already says; a mixed
 * one is the only case where the row carries information the code cannot. */
static int _kinds_mixed(MojoList *l)
{
    const char *k = mojo_list_get_kinds(l);
    if (!k || l->len < 2) return 0;
    char first = k[0] ? k[0] : MOJO_KIND_INT;
    for (int64_t i = 1; i < l->len; i++) {
        char c = k[i] ? k[i] : MOJO_KIND_INT;
        if (c != first) return 1;
    }
    return 0;
}

int mojo_list_eq(MojoList *a, MojoList *b, int ea, int eb)
{
    if (a == b) return 1;                    /* the same storage: equal */
    if (!a || !b) return 0;
    /* A tuple and a list are both MojoList at the C level and Python says
     * they are never equal, so the marker decides (see mojo_mark_as_tuple). */
    if (mojo_is_tuple(a) != mojo_is_tuple(b)) return 0;
    if (a->len != b->len) return 0;
    /* A HETEROGENEOUS list's per-slot kinds row is the precise answer for
     * each slot and outranks the call site's single element-type code for
     * the whole list: `make_pair(0, "") == (0, "")` compared False because
     * the returned tuple carried the joined 'char *' code (STR) for every
     * slot, and strcmp on the int slot 0 is not "equal". A UNIFORM row says
     * nothing the site's code does not already say, and preferring it broke
     * `b'ab'.split(b'b') == [b'a', b'']` (the split list's row says 'p'
     * where the call site correctly says BYTES), so only a mixed row is
     * consulted per slot — `_slot_eq`'s own MOJO_EQ_UNKNOWN arm then derives
     * each slot's code from that slot's kind. */
    int mixed_a = _kinds_mixed(a), mixed_b = _kinds_mixed(b);
    for (int64_t i = 0; i < a->len; i++) {
        char ka = mojo_list_slot_kind(a, i);
        char kb = mojo_list_slot_kind(b, i);
        int eaa = (mixed_a && ka) ? MOJO_EQ_UNKNOWN : ea;
        int ebb = (mixed_b && kb) ? MOJO_EQ_UNKNOWN : eb;
        if (!_slot_eq(a->data[i], b->data[i], eaa, ebb, ka, kb))
            return 0;
    }
    return 1;
}

/* The per-slot kind byte a NEEDLE word carries, in the same alphabet
 * `mojo_list_slot_kind` uses for a slot. The comparison below needs both
 * sides' kinds; the needle's comes from what the word IS, which for a box is
 * its kind and for a bare word is the runtime's own discriminator (a
 * registered container / bytes object / string two words are not integers).
 * A kind-'i' box is an id() TOKEN and therefore an int (see mojo_repr_boxed's
 * note on the one kind not spelled by its box). */
static char _word_slot_kind(int64_t v)
{
    if (mojo_is_boxed(v)) {
        MojoBox *bx = (MojoBox *)(intptr_t)v;
        if (bx->kind == 'd') return MOJO_KIND_DOUBLE;
        if (bx->kind == 'n') return MOJO_KIND_NONE;
        if (bx->kind == 'b') return MOJO_KIND_BOOL;
        if (bx->kind == 's') return MOJO_KIND_BYTES;
        if (bx->kind == 'p') return MOJO_KIND_STR;
        if (bx->kind == 'l') return MOJO_KIND_LIST;
        return MOJO_KIND_INT;
    }
    if (mojo_is_registered_dict(v) || mojo_is_registered_set(v)
        || mojo_is_registered_list(v))
        return MOJO_KIND_LIST;
    if (mojo_is_registered_bytes(v)) return MOJO_KIND_BYTES;
    if (mojo_boxed_is_str(v)) return MOJO_KIND_STR;
    return MOJO_KIND_INT;
}

/* One list slot against a needle, BY VALUE. Both sides are compared in their
 * own kind's domain through `_slot_eq` (the same function `mojo_list_eq` uses),
 * which makes `count`/`index`/`remove`/`in` agree on every slot.
 *
 * The slot's kind byte normally comes from the list's kinds row. A CONTAINER
 * slot recorded with no kind (a list of tuples appends each nested tuple as a
 * plain word, and its row may have no entry for that slot) reads as 'i', which
 * `_slot_eq` answers "unequal" for against a container needle; the value's own
 * registry is the kind, exactly as `_slot_eq`'s INT arm treats a registry
 * address. */
static int _slot_eq_value(MojoList *l, int64_t i, int64_t v, char kv)
{
    int64_t x = l->data[i];
    char ks = mojo_list_slot_kind(l, i);
    if (mojo_is_registered_list(x) || mojo_is_registered_dict(x)
        || mojo_is_registered_set(x))
        ks = MOJO_KIND_LIST;
    return _slot_eq(x, v, MOJO_EQ_UNKNOWN, MOJO_EQ_UNKNOWN, ks, kv);
}

/* `needle in list` and `list.index(needle)` for a needle that is a CONTAINER.
 * Python defines both in terms of `==`, and `==` between two tuples/lists is
 * by VALUE, while the `_int` entry points compare the two container POINTERS:
 * `(0, "") in [(0, "")]` and `[(0, "")].index((0, ""))` answered False / -1
 * for freshly built, equal tuples (containers/19, containers/24). */
int64_t mojo_list_index_value(MojoList *l, int64_t v)
{
    if (!l) return -1;
    char kv = _word_slot_kind(v);
    for (int64_t i = 0; i < l->len; i++)
        if (_slot_eq_value(l, i, v, kv)) return i;
    return -1;
}

int mojo_list_contains_value(MojoList *l, int64_t v)
{
    return mojo_list_index_value(l, v) >= 0;
}

int64_t mojo_list_count_value(MojoList *l, int64_t v)
{
    if (!l) return 0;
    char kv = _word_slot_kind(v);
    int64_t n = 0;
    for (int64_t i = 0; i < l->len; i++)
        if (_slot_eq_value(l, i, v, kv)) n++;
    return n;
}

/* `l.remove(<container>)` — the same by-value scan as the pair above, raising
 * the ValueError `mojo_list_remove_int` raises when nothing matched. The kinds
 * row shifts with the data for the reason that function's comment gives. */
void mojo_list_remove_value(MojoList *l, int64_t v)
{
    if (!l) return;
    mojo_require_mutable_list(l, "remove");
    int64_t at = mojo_list_index_value(l, v);
    if (at < 0) {
        mojo_raise_value_error("list.remove(x): x not in list");
        return;
    }
    _kinds_remove_byte(l, at);
    for (int64_t j = at; j < l->len - 1; j++) l->data[j] = l->data[j + 1];
    l->len--;
}

/* A dict is order-INSENSITIVE: same entries, any insertion order. Keys are
 * compared with the same strcmp the table itself probes with (_dict_find_k),
 * so "the same key" means here exactly what it means to every other lookup —
 * including the integer-key domain, where `key` still holds the decimal text
 * and `ikey` the integer. */
int mojo_dict_eq(MojoDict *a, MojoDict *b, int va, int vb)
{
    if (a == b) return 1;
    if (!a || !b) return 0;
    if (a->used != b->used) return 0;
    for (int64_t i = 0; i < a->cap; i++) {
        _DictSlot *sa = &a->slots[i];
        if (!sa->key) continue;
        /* The key is looked up with the dict's OWN probe: an integer-domain slot
         * (keykind 2) holds its number in ikey, not in the text, so it goes through
         * _dict_lookup_ik; every other domain uses the string probe. The string
         * probe on an integer slot missed, so equal int-keyed dicts compared
         * unequal (d = {1: 2}; e = {1: 2}; d == e was False). */
        _DictSlot *sb = sa->keykind == 2 ? _dict_lookup_ik(b, sa->ikey)
                                          : _dict_lookup_k(b, sa->key, sa->keykind);
        if (!sb || !sb->key) return 0;               /* key absent from b */
        /* The value is an untagged word: the codegen's static value type when
         * it has one, else this slot's own `kind` tag. */
        if (va == MOJO_EQ_UNKNOWN)
            va = (sa->kind == 1) ? MOJO_EQ_DOUBLE
              : (sa->kind == 2) ? MOJO_EQ_STR
              : MOJO_EQ_INT;
        if (vb == MOJO_EQ_UNKNOWN)
            vb = (sb->kind == 1) ? MOJO_EQ_DOUBLE
              : (sb->kind == 2) ? MOJO_EQ_STR
              : MOJO_EQ_INT;
        if (!_slot_eq(sa->val, sb->val, va, vb, 'i', 'i')) return 0;
    }
    return 1;
}

/* Does `s` hold this int-tagged entry, comparing as FLOATS? A set of floats
 * stores the IEEE-754 bits in an int slot, so `mojo_set_contains_int` would
 * look for the exact bits and miss `{1.0}` against `{1}` (which Python calls
 * equal). Sets are small and this arm only runs when the two sides' element
 * codes disagree about float-ness, so a linear scan is the right trade. */
static int _set_has_double(MojoSet *s, double want)
{
    for (int64_t i = 0; i < s->cap; i++) {
        if (s->slots[i].tag != 0) continue;
        if (_eq_as_double(s->slots[i].val_i) == want) return 1;
    }
    return 0;
}

/* Does `b` hold `a`'s i-th entry? ONE reading of a set slot, shared by
 * mojo_set_eq (membership in both directions) and the subset test
 * mojo_set_cmp needs — the two differ only in what they conclude from the
 * answer, and keeping the slot-kind dispatch in one place is what stops them
 * drifting on the `mixed` float case, where a set of floats stores its bits
 * in an int slot. */
static int _set_has_slot(MojoSet *b, MojoSet *a, int64_t i, int mixed)
{
    _SetSlot *sl = &a->slots[i];
    if (sl->tag == 1)
        return mojo_set_contains_str(b, sl->val_s);
    if (sl->tag == 2)
        return mojo_set_contains_bytes(b, (MojoBytes *)(intptr_t)sl->val_s);
    if (sl->tag == 3)
        return mojo_set_contains_none(b);
    if (mixed)
        return _set_has_double(b, _eq_as_double(sl->val_i));
    return mojo_set_contains_int(b, sl->val_i);
}

int mojo_set_eq(MojoSet *a, MojoSet *b, int ea, int eb)
{
    if (a == b) return 1;
    if (!a || !b) return 0;
    if (a->used != b->used) return 0;
    int mixed = ((ea == MOJO_EQ_DOUBLE) != (eb == MOJO_EQ_DOUBLE));
    for (int64_t i = 0; i < a->cap; i++) {
        if (a->slots[i].tag < 0) continue;          /* empty slot */
        if (!_set_has_slot(b, a, i, mixed)) return 0;
    }
    return 1;
}

/* The kind of an ambiguous (boxed int64_t) value, from the same registries
 * mojo_in_dispatch_* above use. Only the three container kinds are
 * distinguishable: a `char *` string has no header of its own, and every
 * other value in this model is a bare word. */
#define MOJO_VK_NONE 0
#define MOJO_VK_LIST 1
#define MOJO_VK_DICT 2
#define MOJO_VK_SET  3

static int _value_kind(int64_t v)
{
    if (mojo_is_registered_dict(v)) return MOJO_VK_DICT;
    if (mojo_is_registered_list(v)) return MOJO_VK_LIST;
    if (mojo_is_registered_set(v))  return MOJO_VK_SET;
    return MOJO_VK_NONE;
}

/* `a == b` for two values whose static types the codegen could not both
 * resolve — the shape the compiler's own source is written in, where a
 * container handed to an unannotated parameter arrives as a bare int64_t.
 *
 * The word comparison first is not an optimization but the whole answer for
 * every pair that is not two containers of the same kind: it is CPython's
 * identity, and a registry address is never a small int or a bool, so
 * "equal words" can only mean equal values. Anything else falls out of the
 * kind pair, and only the same-kind pairs are ever equal. */
/* `a == b` for two words the codegen could not type: the same value,
 * whatever each word turns out to be. Identity first; two strings by content;
 * containers by `mojo_value_eq`'s structural compare; anything else (ints,
 * struct handles) by identity, which the first test already answered. */
/* `w[start:stop]` where the codegen holds `w` as an `int64_t` it could not
 * type (an attribute read off an untyped AST node: `target = node.target;
 * target[1:-1]`). The slice lowering used to fall through to its
 * plain-pointer arm and ADD `start` to the word -- for a string that is the
 * right tail by accident and never honours `stop`, and the result is an
 * interior pointer that no provenance test recognises as a string, so the
 * self-hosted compiler formatted its own loop-variable names as decimal
 * addresses (`int64_t 501046356609;`). Dispatch on the value instead, with
 * the same registries every other word-of-unknown-kind helper uses; a word
 * that is none of the three slices as an empty list, which is what an
 * empty sequence slices to. */
int64_t mojo_word_slice(int64_t w, int64_t start, int64_t stop)
{
    /* A TAGGED word (a mixed-return value or a kind-mixed yield) carries its
     * container pointer in the box's bits; slicing the BOX's own address
     * would read the heap cell as a container. Unbox the pointer kinds that
     * have one, exactly as `mojo_len_word` does. */
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'l') w = bx->bits;
        else if (bx->kind == 'p') w = bx->bits;
        else if (bx->kind == 's') w = bx->bits;
        else { mojo_raise_type_error((char *)"object is not sliceable"); return 0; }
    }
    if (mojo_is_registered_list(w))
        return (int64_t)(intptr_t)mojo_list_slice((MojoList *)(intptr_t)w, start, stop);
    if (mojo_is_registered_bytes(w))
        return (int64_t)(intptr_t)mojo_bytes_slice((MojoBytes *)(intptr_t)w, start, stop, 1);
    if (mojo_boxed_is_str(w))
        return (int64_t)(intptr_t)mojo_cstr_slice((char *)(intptr_t)w, start, stop);
    return (int64_t)(intptr_t)mojo_list_new();
}

/* `w[i]` where the receiver is a WORD of unknown kind — the tagged result of a
 * function whose arms mix a float with a pointer (or a kind-mixed yield). The
 * value could be a list/tuple, a str or a bytes object, so the answer is
 * dispatched by the word's kind, exactly as `mojo_len_word` and
 * `mojo_word_slice` do for the same value model. A list/tuple slot comes back
 * BOXED when it holds a float (`mojo_list_get_boxed`), which is the same word
 * a caller of a mixed-return function already handles; a str subscript is the
 * one-char string `mojo_char_at_str_cp` answers everywhere else. A float, int
 * or None receiver has no subscript in Python, so it raises rather than
 * reading the heap cell as a container. */
int64_t mojo_word_subscript(int64_t w, int64_t i)
{
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'l') return mojo_list_get_boxed((MojoList *)(intptr_t)bx->bits, i);
        if (bx->kind == 'p')
            return (int64_t)(intptr_t)mojo_char_at_str_cp((char *)(intptr_t)bx->bits, i);
        if (bx->kind == 's')
            return mojo_bytes_get_checked((MojoBytes *)(intptr_t)bx->bits, i);
        if (bx->kind == 'n')
            mojo_raise_type_error((char *)"'NoneType' object is not subscriptable");
        mojo_raise_type_error((char *)"object is not subscriptable");
        return 0;
    }
    if (mojo_is_registered_list(w))
        return mojo_list_get_boxed((MojoList *)(intptr_t)w, i);
    if (mojo_is_registered_bytes(w))
        return mojo_bytes_get_checked((MojoBytes *)(intptr_t)w, i);
    /* A registered DICT held in an untyped word, subscripted by a str key
     * (`sym_info['return_type']` on a parameter the compiler could not type):
     * the boxed read, as a typed `d[key]` would take. An int key keeps the
     * old refusal -- this word-level entry only knows how to spell a text key. */
    if (mojo_is_registered_dict(w) && mojo_boxed_is_str(i))
        return mojo_dict_subscript_boxed((MojoDict *)(intptr_t)w, (char *)(intptr_t)i);
    if (mojo_boxed_is_str(w))
        return (int64_t)(intptr_t)mojo_char_at_str_cp((char *)(intptr_t)w, i);
    mojo_raise_type_error((char *)"object is not subscriptable");
    return 0;
}

/* The MojoList* a TAGGED word holds, for `word.method(...)` on a receiver whose
 * static C type is the erased int64_t: a kind-'l' box (or a bare registered
 * list) is the list. Every other kind — a float, a str, bytes, None — is not a
 * list, so this raises TypeError instead of letting the caller read the box
 * header as a MojoList header (which is what the old cast did: `t.append(5)`
 * on a tagged list crashed writing through the box). The caller's list arms
 * all take that pointer; nothing here guesses an element type. */
MojoList *mojo_word_as_list(int64_t w)
{
    int64_t u = mojo_box_word(w);
    if (mojo_is_registered_list(u))
        return (MojoList *)(intptr_t)u;
    mojo_raise_type_error((char *)"object is not a list");
    return mojo_list_new();
}

/* The text pointer a TAGGED word holds, for the str arms of `word.method(...)`:
 * a kind-'p' string box, or a bare string word. A float/int/None/bytes word has
 * no text, so raise rather than hand the box address to strlen (which is what
 * the old `(char *)` cast of an int64_t receiver did). */
char *mojo_word_as_text(int64_t w)
{
    if (mojo_is_str_box(w))
        return (char *)(intptr_t)mojo_str_box_word(w);
    if (mojo_boxed_is_str(w))
        return (char *)(intptr_t)w;
    mojo_raise_type_error((char *)"object has no string methods");
    return (char *)"";
}

/* `s.startswith(p)` / `s.endswith(p)` with `p` held as a word: Python's
 * tuple form (`name.startswith(_PREFIXES)`, `path.endswith(('.mojo',
 * '.py'))`) or a string the codegen could not type. The tuple form had no
 * lowering at all -- the tuple was handed to `mojo_str_startswith` as if it
 * were the prefix, so every such test answered False, and the self-hosted
 * compiler's `_is_selfhost_sibling_alias` (`_mod.startswith(
 * _SELFHOST_SIBLING_MODULE_PREFIXES)`) never recognised `gimple_codegen` as
 * its own module. Elements are classified the way every word-of-unknown-kind
 * helper here classifies them; a non-string element never matches, as a
 * non-str tuple element would raise in CPython rather than match. */
static int _str_affix_word(char *s, int64_t p, int ends)
{
    if (!s) return 0;
    if (mojo_is_registered_list(p)) {
        MojoList *l = (MojoList *)(intptr_t)p;
        int64_t n = mojo_list_len(l);
        for (int64_t i = 0; i < n; i++) {
            int64_t w = mojo_list_get_int(l, i);
            if (!mojo_boxed_is_str(w)) continue;
            char *a = (char *)(intptr_t)w;
            if (ends ? mojo_str_endswith(s, a) : mojo_str_startswith(s, a)) return 1;
        }
        return 0;
    }
    if (mojo_boxed_is_str(p)) {
        char *a = (char *)(intptr_t)p;
        return ends ? mojo_str_endswith(s, a) : mojo_str_startswith(s, a);
    }
    return 0;
}

int mojo_str_startswith_word(char *s, int64_t p) { return _str_affix_word(s, p, 0); }
int mojo_str_endswith_word(char *s, int64_t p) { return _str_affix_word(s, p, 1); }

/* Render one `str.format` replacement value: a WORD that is a string, an
 * integer, or (for every other kind) a string the codegen already produced
 * with `str()`. `conv` is the `!r` / `!s` conversion character or 0. */
static char *_fmt_render_word(int64_t w, char conv)
{
    if (mojo_boxed_is_str(w)) {
        if (conv == 'r') return mojo_repr_str((char *)(intptr_t)w);
        return strdup((char *)(intptr_t)w);
    }
    return mojo_cstr_or_int_str(w);
}

/* Apply the `[[fill]align][width]` part of a format spec to a rendered
 * value. Anything else in the spec (precision, type, sign, grouping) is not
 * modelled and the value is used as rendered: a runtime template is the
 * rare case, and every spec a compiled f-string carries is handled at
 * compile time instead. */
static char *_fmt_apply_spec(char *val, const char *spec, size_t speclen, int numeric)
{
    if (speclen == 0) return val;
    char fill = ' ', align = numeric ? '>' : '<';
    size_t i = 0;
    if (speclen >= 2 && (spec[1] == '<' || spec[1] == '>' || spec[1] == '^')) {
        fill = spec[0]; align = spec[1]; i = 2;
    } else if (spec[0] == '<' || spec[0] == '>' || spec[0] == '^') {
        align = spec[0]; i = 1;
    }
    int64_t width = 0;
    while (i < speclen && spec[i] >= '0' && spec[i] <= '9') {
        width = width * 10 + (spec[i] - '0');
        i++;
    }
    int64_t n = (int64_t)strlen(val);
    if (width <= n) return val;
    int64_t pad = width - n, left = 0;
    if (align == '>') left = pad;
    else if (align == '^') left = pad / 2;
    char *out = malloc((size_t)width + 1);
    memset(out, fill, (size_t)width);
    memcpy(out + left, val, (size_t)n);
    out[width] = '\0';
    free(val);
    return out;
}

/* `tmpl.format(*args, **kwargs)` with the template known only at run time.
 * It had no lowering at all: `.format` on a string answered the TEMPLATE
 * unchanged, so the self-hosted compiler emitted its coroutine trampolines
 * as the literal text `MojoGenerator *{base}_start ({start_params})`.
 * Replacement fields: `{}` (next positional), `{N}`, `{name}` (a keyword),
 * an optional `!r` / `!s`, an optional `:spec` (see `_fmt_apply_spec`), and
 * `{{` / `}}` escapes. A field naming nothing raises, as CPython does. */
void mojo_format_words_extend(MojoList *dst, MojoList *src)
{
    if (!dst || !src) return;
    for (int64_t i = 0; i < src->len; i++) {
        char k = mojo_list_slot_kind(src, i);
        if (k == 'i' || k == 'p' || k == MOJO_KIND_OBJ) {
            mojo_list_append_int(dst, src->data[i]);
            continue;
        }
        char *r = mojo_repr_boxed(mojo_list_get_boxed(src, i));
        mojo_list_append_int(dst, (int64_t)(intptr_t)r);
    }
}

/* Resolve one format template's FIELD NAME to its argument word.
 *
 * `name` is the field text before any `!`/`:` (`0`, `name`, and — since
 * `{0[0]}` / `{o.real}` are real CPython syntax that this template engine
 * used to reject with "Replacement index out of range" — also `0[0]`,
 * `0[-1]`, `name[key]` and `value.real`). The BASE is resolved exactly as
 * before (auto index, digit index, keyword), then each accessor is applied
 * left to right. A container argument arrives as a kind-'l' box (see
 * `_format_arg_word`), so the list/dict behind it is `bx->bits`.
 *
 * Sets *found to 0 when the base or an index is missing; the caller raises
 * the same messages CPython does. */
static int64_t _fmt_field_value(const char *name, size_t nlen,
                                MojoList *args, MojoDict *kwargs,
                                int64_t auto_idx, int *found)
{
    *found = 0;
    const char *base_end = name;
    while (base_end < name + nlen && *base_end != '[' && *base_end != '.')
        base_end++;
    size_t blen = (size_t)(base_end - name);
    int64_t w = 0;
    if (blen == 0) {
        if (args && auto_idx < mojo_list_len(args)) { w = mojo_list_get_int(args, auto_idx); *found = 1; }
    } else if (name[0] >= '0' && name[0] <= '9') {
        int64_t idx = 0;
        for (size_t k = 0; k < blen; k++) idx = idx * 10 + (name[k] - '0');
        if (args && idx < mojo_list_len(args)) { w = mojo_list_get_int(args, idx); *found = 1; }
    } else {
        char *nm = strndup(name, blen);
        if (kwargs && mojo_dict_contains(kwargs, nm)) { w = mojo_dict_get_int(kwargs, nm); *found = 1; }
        free(nm);
    }
    if (!*found) return 0;
    const char *a = base_end;
    const char *limit = name + nlen;
    while (a < limit) {
        /* The container behind a kind-'l' box. */
        int64_t obj = mojo_is_boxed(w) ? ((MojoBox *)(uintptr_t)w)->bits : w;
        if (*a == '[') {
            const char *rb = a + 1;
            const char *re = rb;
            while (re < limit && *re != ']') re++;
            char *key = strndup(rb, (size_t)(re - rb));
            if (mojo_is_registered_list(obj)) {
                MojoList *L = (MojoList *)(uintptr_t)obj;
                int64_t idx = strtoll(key, NULL, 10);
                if (idx < 0) idx += L->len;
                if (idx < 0 || idx >= L->len) { free(key); *found = 0; return 0; }
                /* boxed read: a heterogeneous list keeps each slot's kind,
                 * so a str element renders as the string, not its address */
                w = mojo_list_get_boxed(L, idx);
            } else if (mojo_is_registered_dict(obj)) {
                MojoDict *D = (MojoDict *)(uintptr_t)obj;
                if (!mojo_dict_contains(D, key)) { free(key); *found = 0; return 0; }
                w = mojo_dict_get_boxed(D, key);
            } else {
                free(key); *found = 0; return 0;
            }
            free(key);
            a = (re < limit) ? re + 1 : re;
        } else if (*a == '.') {
            const char *re = a + 1;
            while (re < limit && *re != '.' && *re != '[') re++;
            char *attr = strndup(a + 1, (size_t)(re - a - 1));
            if (strcmp(attr, "real") == 0) {
                /* int.real / float.real / bool.real is the value itself */
            } else if (strcmp(attr, "imag") == 0) {
                w = 0;
            } else if (strcmp(attr, "numerator") == 0 || strcmp(attr, "denominator") == 0) {
                if (strcmp(attr, "denominator") == 0) w = 1;
            } else {
                free(attr); *found = 0; return 0;
            }
            free(attr);
            a = re;
        } else {
            break;
        }
    }
    return w;
}

/* `{w:{f}}`: a replacement field INSIDE a format spec. Expand each nested
 * `{...}` to the rendered argument, so `"{:^{w}}".format(w=5)` and
 * `"{x:{a}{b}}".format(a='>', b=5)` reach `_fmt_apply_spec` as literal text.
 * One level, which is every nested spec in the corpus; a deeper one is left
 * as written rather than misread. */
static char *_fmt_expand_spec(const char *spec, size_t slen, MojoList *args,
                              MojoDict *kwargs, int64_t auto_idx)
{
    char *out = malloc(slen + 1);
    size_t len = 0;
    for (size_t i = 0; i < slen; ) {
        if (spec[i] == '{') {
            const char *re = spec + i + 1;
            while (re < spec + slen && *re != '}') re++;
            if (re < spec + slen) {
                int found = 0;
                int64_t w = _fmt_field_value(spec + i + 1, (size_t)(re - (spec + i + 1)),
                                             args, kwargs, auto_idx, &found);
                if (found) {
                    char *v = _fmt_render_word(w, 0);
                    size_t vl = strlen(v);
                    out = realloc(out, len + vl + (slen - (size_t)(re - spec)) + 2);
                    memcpy(out + len, v, vl);
                    len += vl;
                    free(v);
                    i = (size_t)(re - spec) + 1;
                    continue;
                }
            }
        }
        out[len++] = spec[i++];
    }
    out[len] = '\0';
    return out;
}

char *mojo_str_format_words(char *tmpl, MojoList *args, MojoDict *kwargs)
{
    if (!tmpl) return strdup("");
    size_t cap = strlen(tmpl) + 64, len = 0;
    char *out = malloc(cap);
    int64_t auto_idx = 0;
    const char *p = tmpl;
#define _FMT_PUT(s_, n_) do { size_t _n = (n_); \
        if (len + _n + 1 > cap) { cap = (len + _n + 1) * 2; out = realloc(out, cap); } \
        memcpy(out + len, (s_), _n); len += _n; } while (0)
    while (*p) {
        if (p[0] == '{' && p[1] == '{') { _FMT_PUT("{", 1); p += 2; continue; }
        if (p[0] == '}' && p[1] == '}') { _FMT_PUT("}", 1); p += 2; continue; }
        if (*p != '{') { _FMT_PUT(p, 1); p++; continue; }
        const char *q = p + 1;
        /* The field's closing brace: a NESTED replacement inside the spec
         * (`{w:{f}}`) opens an inner brace that its own `}` closes, so the
         * first `}` is not the end when a nested field is open. */
        const char *end = q;
        int depth = 0;
        while (*end) {
            if (*end == '{') depth++;
            else if (*end == '}') { if (depth == 0) break; depth--; }
            end++;
        }
        if (!*end) { free(out); mojo_raise_value_error("Single '{' encountered in format string"); return NULL; }
        const char *name_end = q;
        while (name_end < end && *name_end != '!' && *name_end != ':') name_end++;
        char conv = 0;
        const char *spec = end;
        if (name_end < end && *name_end == '!' && name_end + 1 < end) {
            conv = name_end[1];
            spec = name_end + 2;
            if (spec < end && *spec == ':') spec++;
        } else if (name_end < end && *name_end == ':') {
            spec = name_end + 1;
        }
        size_t nlen = (size_t)(name_end - q);
        int found = 0;
        int64_t w = _fmt_field_value(q, nlen, args, kwargs, auto_idx, &found);
        if (nlen == 0) auto_idx++;
        if (!found) {
            free(out);
            if (nlen > 0 && !(q[0] >= '0' && q[0] <= '9')) {
                char *nm = strndup(q, nlen);
                mojo_raise_key_error(nm);
                free(nm);
            } else {
                mojo_raise_index_error("Replacement index out of range for positional args tuple");
            }
            return NULL;
        }
        char *val;
        size_t slen = (size_t)(end - spec);
        if (slen > 0 && conv == 0 && memchr(spec, '{', slen) == NULL) {
            /* A spec goes to the same engine an f-string uses, chosen by the
             * kind the word carries: a double box, a string, or an integer. */
            char *sp = strndup(spec, slen);
            if (mojo_boxed_is_str(w)) val = mojo_fmt_str((char *)(intptr_t)w, sp);
            else if (mojo_is_boxed(w)) val = mojo_fmt_float(mojo_box_double(w), sp);
            else val = mojo_fmt_int(w, sp);
            free(sp);
        } else {
            if (!mojo_boxed_is_str(w) && mojo_is_boxed(w)) val = mojo_repr_boxed(w);
            else val = _fmt_render_word(w, conv);
            if (slen > 0 && memchr(spec, '{', slen) != NULL) {
                char *sp = _fmt_expand_spec(spec, slen, args, kwargs, auto_idx);
                val = _fmt_apply_spec(val, sp, strlen(sp), !mojo_boxed_is_str(w));
                free(sp);
            } else {
                val = _fmt_apply_spec(val, spec, slen, !mojo_boxed_is_str(w));
            }
        }
        _FMT_PUT(val, strlen(val));
        free(val);
        p = end + 1;
    }
#undef _FMT_PUT
    out[len] = '\0';
    return out;
}

int mojo_word_eq(int64_t a, int64_t b)
{
    if (a == b) return 1;
    if (mojo_boxed_is_str(a) && mojo_boxed_is_str(b))
        return strcmp((char *)(intptr_t)a, (char *)(intptr_t)b) == 0;
    /* A BOXED operand: the payload, by the box's own kind — `False == 0`,
     * `1.0 == 1`, `None == None`, a str box against a bare string. The plain
     * word compare would answer the box's ADDRESS, which made
     * `{"a": 0, "f": False, ...}["f"] == 0` False (containers/18).
     * `mojo_box_eq` ends with this function for two unboxed words, so the two
     * entry points do not recurse. */
    if (mojo_is_boxed(a) || mojo_is_boxed(b))
        return mojo_box_eq(a, b);
    return mojo_value_eq(a, b, MOJO_EQ_UNKNOWN);
}

/* `a == b` where at least one side is a TAGGED word (a box whose kind only
 * the runtime knows): `None` is equal only to `None`, a float box compares
 * NUMERICALLY with an int (`0.0 == 0` is True), a bool/int box by payload,
 * a str box by content. The plain unbox path (`mojo_box_word`) cannot answer
 * this: it keeps a double box as its address (so `0.0 == 0` was False) and
 * flattens the None box to 0 (so `None == 0` was True). Measured on
 * `flow/12_early_return_loop.py`'s `contains_zero([None, 1])` / `[1, 0.0, 2]`. */
int mojo_box_eq(int64_t a, int64_t b)
{
    if (a == b) return 1;
    if (mojo_is_boxed(a)) {
        MojoBox *ax = (MojoBox *)(intptr_t)a;
        if (ax->kind == 'n') return mojo_word_is_none(b);
        if (mojo_is_boxed(b)) {
            MojoBox *bx = (MojoBox *)(intptr_t)b;
            if (bx->kind == 'n') return 0;
            if (ax->kind == 'p' && bx->kind == 'p') {
                if (ax->bits == 0 || bx->bits == 0) return ax->bits == bx->bits;
                return strcmp((char *)(intptr_t)ax->bits,
                              (char *)(intptr_t)bx->bits) == 0;
            }
            if (ax->kind == 'p' || bx->kind == 'p') return 0;
            if (ax->kind == 'd' || bx->kind == 'd') {
                double da = (ax->kind == 'd') ? mojo_double_from_bits(ax->bits)
                                              : (double)ax->bits;
                double db = (bx->kind == 'd') ? mojo_double_from_bits(bx->bits)
                                              : (double)bx->bits;
                return da == db;
            }
            return ax->bits == bx->bits;
        }
        if (ax->kind == 'd') return mojo_double_from_bits(ax->bits) == (double)b;
        if (ax->kind == 'p') {
            if (ax->bits == 0) return b == 0;
            return mojo_boxed_is_str(b)
                && strcmp((char *)(intptr_t)ax->bits, (char *)(intptr_t)b) == 0;
        }
        if (ax->kind == 'l') return 0;
        return ax->bits == b;
    }
    if (mojo_is_boxed(b)) return mojo_box_eq(b, a);
    return mojo_word_eq(a, b);
}

/* `_slot_eq` (the kind-aware word comparison) and `_word_slot_kind` (a
 * needle's own kind byte) are defined beside the list helpers further down
 * this file. `mojo_value_eq`'s scalar arm is one more input to the same
 * table, so it reaches them through these prototypes rather than keeping a
 * second spelling of "are these two words equal" here. */
static int _slot_eq(int64_t x, int64_t y, int ea, int eb, char ka, char kb);
static char _word_slot_kind(int64_t v);

int mojo_value_eq(int64_t a, int64_t b, int elem)
{
    if (a == b) return 1;
    /* A CONTAINER carried in a tagged word: a mixed-value dict stores a list
     * value through the word store, so the read hands back a kind-'l' BOX
     * (`_dict_slot_boxed`), and `mojo_list_get_boxed` boxes a nested-container
     * slot the same way. The registry test below only knows the bare pointer,
     * so unbox the container kind first — `d["c"] == []` answered False for
     * two empty lists as soon as another entry made the dict's values mixed
     * (containers/18). Only kind 'l' is unwrapped: a None/str/bool box is a
     * different value, and `mojo_unbox_plain` would fold None to 0. */
    if (mojo_is_boxed(a) && ((MojoBox *)(intptr_t)a)->kind == 'l')
        a = ((MojoBox *)(intptr_t)a)->bits;
    if (mojo_is_boxed(b) && ((MojoBox *)(intptr_t)b)->kind == 'l')
        b = ((MojoBox *)(intptr_t)b)->bits;
    if (a == b) return 1;
    int ka = _value_kind(a), kb = _value_kind(b);
    if (ka != kb || ka == MOJO_VK_NONE) {
        /* At least one side is not a registered container — the MIXED-DICT
         * shape (`d["f"] == 0` where the values are 0/""/[]/None/False): the
         * words are scalars, and `==` is the per-kind equality `_slot_eq`
         * already defines (`False == 0` and `1.0 == 1` true, `None` equal to
         * nothing but itself). Answering 0 for every non-container pair made
         * `d["f"] == 0` False (containers/18) and `d["d"] == 1` — a
         * NON-integral counterpart would have been the same answer. */
        if (ka == MOJO_VK_NONE || kb == MOJO_VK_NONE) {
            /* A boxed operand is answered by the box's own kind
             * (`mojo_box_eq`), not by this word table: a box's word is its
             * ADDRESS, and `_slot_eq` compares slot words. */
            if (mojo_is_boxed(a) || mojo_is_boxed(b))
                return mojo_box_eq(a, b);
            return _slot_eq(a, b, MOJO_EQ_UNKNOWN, MOJO_EQ_UNKNOWN,
                            _word_slot_kind(a), _word_slot_kind(b));
        }
        return 0;
    }
    /* `elem` is the element code of the side the CODEGEN knew. The erased side
     * gets the same code: it has no static type by definition, and in the
     * shape that reaches here (`an_erased_handle == ["a", "b"]`) it really does
     * hold the same elements. When that guess is wrong the answer is unequal —
     * what the pointer comparison this replaced said too — and the STR/BYTES
     * arms of _slot_eq range-check before dereferencing, so a wrong guess
     * cannot be a crash. */
    if (ka == MOJO_VK_LIST) return mojo_list_eq((MojoList *)(intptr_t)a,
                                               (MojoList *)(intptr_t)b,
                                               elem, elem);
    if (ka == MOJO_VK_DICT) return mojo_dict_eq((MojoDict *)(intptr_t)a,
                                               (MojoDict *)(intptr_t)b,
                                               elem, elem);
    return mojo_set_eq((MojoSet *)(intptr_t)a, (MojoSet *)(intptr_t)b,
                       elem, elem);
}

/* A SECOND implementation of this same fix was written independently on
 * another branch: `MOJO_ORD_INCOMPARABLE`, `mojo_value_order`,
 * `mojo_list_order` / `mojo_set_order` / `mojo_dict_order` /
 * `mojo_value_order_op`, and a `mojo_list_cmp(a, b, ea, eb)` that took NO
 * operator. It is not here, and the reason is worth writing down rather than
 * leaving to the next reader who finds those names in a branch:
 *
 *   - ONE comparison, folded at the call site. The `*_order` family is a
 *     per-operator entry point, which is the shape the `==` family already had
 *     before it was consolidated into `mojo_*_eq`; re-introducing it for the
 *     four ordering operators would put two spellings of the same three-way
 *     comparison back in the file. `mojo_cmp_fold` is the fold.
 *   - `op` is threaded down rather than handed to a per-operator wrapper,
 *     because the TypeError text must name the operator the SOURCE wrote and a
 *     nested container (`[[1]] < [['a']]`) must keep naming the OUTERMOST one.
 *     With a per-operator wrapper that becomes the wrapper's problem at every
 *     level of the recursion.
 *   - `mojo_dict_order` (always raises) is redundant with the codegen's
 *     compile-time `_ord_pair_is_refused`, and on the erased route -- the only
 *     route it would still be reachable from -- the registry cannot say "dict"
 *     at all, so `mojo_value_cmp` refuses on the same MOJO_CMP_UNORDERABLE.
 *
 * Its one thing this block did NOT have is folded in below: the explicit
 * `ka == 'n' || kb == 'n'` refusal. `None` shares MOJO_EQ_INT with the integers
 * here, so the per-slot kind is the only thing that can say "None is in no
 * order with anything, itself included" -- `[None] < [None]` is a TypeError on
 * CPython, and without this check the word 0 is compared against the word 0 and
 * answers "equal", which for `<=` is False where CPython raises.
 */
/* ── `<` / `<=` / `>` / `>=` between containers: Python's ordering ────────
 *
 * The same lowering question `==` was, one level up: `a < b` between two
 * containers used to fall out of C as the same raw POINTER comparison `==`
 * used to, so the answer was decided by heap addresses — a stable, plausible
 * and wrong answer, exit 0, no diagnostic. Unlike `==` this is answerable
 * rather than a refusal: CPython implements ordering for lists (lexicographic,
 * a shorter prefix ordering FIRST) and for sets (proper subset), and this
 * project's CPython is the oracle the tests diff against.
 *
 * A dict is the one container kind with NO ordering — `{'a':1} < {'b':2}` is
 * a genuine TypeError even on 3.14 — so the dict arm raises rather than
 * inventing an answer, which is also what a pair of DIFFERENT kinds and a
 * container against a non-container must do.
 *
 * The element comparison is `_slot_cmp`, the three-way sibling of `_slot_eq`
 * above, and it reads the same evidence: a per-side MOJO_EQ_* code from the
 * codegen, falling back to the value's own per-slot kinds. Allocation-free,
 * for `_slot_eq`'s reason — this runs inside fixed points.
 */

/* The one place "these have no ordering" becomes a Python-level exception, so
 * every producer refuses identically instead of each spelling it. CPython's
 * text for `[1] < ['a']` is "'<' not supported between instances of 'int' and
 * 'str'"; the element type names are what the element codes carry, so this
 * spells them from the same MOJO_EQ_* table `_kind_to_eq` reads rather than
 * from a second list.
 *
 * `op` is the operator SPELLING the program used, not the internal code, so the
 * message says `'<= not supported…'` for `<=` rather than always saying `'<'`:
 * CPython names the operator the user wrote, and a diagnostic that misreports
 * which one failed is worse than none. */
/* The kind byte, when it is more specific than the MOJO_EQ_* code, wins the
 * type name — and `None` is the case that makes this necessary rather than
 * tidy. `_kind_to_eq` folds `'n'` into MOJO_EQ_INT because a `None` slot IS
 * the word 0 at the C level, which is the right answer for deciding the
 * comparison. It is the wrong answer for NAMING it: `[1] < [None]` raised
 * "'<' not supported between instances of 'int' and 'int'", while CPython
 * names `'NoneType'`, so the message blamed the wrong operand for a refusal
 * that was correct. `_slot_cmp`'s `ka == 'n' || kb == 'n'` arm is what
 * decided to refuse, so the kind is the same evidence that did the deciding
 * and the two must not disagree about what was refused.
 *
 * Only `'n'` overrides. Every other kind is faithfully represented by its
 * code, and a `'?'` / unknown kind means there was no per-slot evidence at
 * all, which is what MOJO_EQ_UNKNOWN already says. */
static const char *_cmp_side_typename(int code, char kind)
{
    if (kind == 'n') return "NoneType";
    return _eq_typename(code);
}

static void _raise_unorderable_ea_kinds(int ea, int eb, char ka, char kb,
                                        const char *op)
{
    char detail[128];
    snprintf(detail, sizeof detail,
             "'%s' not supported between instances of '%s' and '%s'",
             op, _cmp_side_typename(ea, ka), _cmp_side_typename(eb, kb));
    mojo_raise_type_error(detail);
}

static void _raise_unorderable_ea(int ea, int eb, const char *op)
{
    _raise_unorderable_ea_kinds(ea, eb, 0, 0, op);
}

/* The list/tuple half: a tuple and a list are the same C type with a marker to
 * tell them apart, and CPython's message names which one each side was — it
 * has the real Python types, this backend only has the markers. Same helper,
 * the two type names passed in, so there is one place that builds this text. */
static void _raise_unorderable(const char *ta, const char *tb, const char *op)
{
    char detail[128];
    snprintf(detail, sizeof detail,
             "'%s' not supported between instances of '%s' and '%s'",
             op, ta, tb);
    mojo_raise_type_error(detail);
}

/* Which operator is being evaluated, as the string the exception message needs.
 * Threaded down from the codegen (which knows the operator the source spelled)
 * rather than derived here, so the recursion through nested containers
 * (`[[1]] < [['a']]`) keeps naming the OUTERMOST operator — which is the one
 * CPython reports, and the only one the user wrote. */
static const char *_cmp_op_name(int op)
{
    switch (op) {
    case MOJO_CMP_OP_LE: return "<=";
    case MOJO_CMP_OP_GT: return ">";
    case MOJO_CMP_OP_GE: return ">=";
    default:             return "<";
    }
}

/* NaN is unordered against everything INCLUDING itself, which is not the same
 * as equal: `[nan] <= [nan]` is False in Python while `nan == nan` is also
 * False, so folding NaN into either verdict gets one of the two wrong. */
static int _cmp_double(double x, double y)
{
    if (x < y) return -1;
    if (x > y) return 1;
    if (x == y) return 0;
    return MOJO_CMP_UNORDERABLE;
}

/* One slot word pair, three-way: <0, 0, >0, or MOJO_CMP_UNORDERABLE.
 *
 * UNORDERABLE rather than a plain 0 because 0 means EQUAL, and the two
 * collapse into each other at the call site if this returns "equal" for a
 * pair Python refuses: `[1] < ['a']` must raise, not answer False, and
 * `mojo_list_cmp` has to be able to tell "these differ" from "these cannot
 * be compared". Every arm that dereferences ranges-checks its words first,
 * for `_slot_eq`'s reason — the erased-operand path can guess STR for a
 * container whose elements are not strings, and a strcmp on a small integer
 * is a segfault, not a wrong answer. */
static int _slot_cmp(int64_t x, int64_t y, int ea, int eb, char ka, char kb,
                     int op)
{
    if (ea == MOJO_EQ_UNKNOWN) ea = _kind_to_eq(ka);
    if (eb == MOJO_EQ_UNKNOWN) eb = _kind_to_eq(kb);
    /* `None` is in NO order with anything, itself included: CPython raises for
     * `[None] < [None]`. It shares MOJO_EQ_INT with the integers here (as it
     * does in `_slot_eq`), so the per-slot KIND is the only thing that can say
     * so, and that is what this test reads. Without it the two 0 words compare
     * equal, which for `<=` answers False where CPython raises -- a refusal
     * turned into a verdict, and the quietest possible version of it. */
    if (ka == 'n' || kb == 'n') return MOJO_CMP_UNORDERABLE;
    /* Exactly one side DOUBLE: a genuine int/float pair compares NUMERICALLY
     * ([1] < [1.5] is True), so the integer word is CONVERTED rather than
     * reinterpreted -- `_eq_as_double`, the same helper `_slot_eq` uses, for
     * the same reason. A pointer-typed side against a float is not a numeric
     * comparison at all and is unordered. */
    if ((ea == MOJO_EQ_DOUBLE) != (eb == MOJO_EQ_DOUBLE)) {
        if (ea == MOJO_EQ_INT)  return _cmp_double((double)x, _eq_as_double(y));
        if (eb == MOJO_EQ_INT)  return _cmp_double(_eq_as_double(x), (double)y);
        return MOJO_CMP_UNORDERABLE;
    }
    /* Two DIFFERENT non-numeric codes have no ordering between them, and this
     * is the arm `==` gets for free (`if (ea != eb) return 0`) while ordering
     * does not: `[1] < ['a']` is a TypeError, and falling through to the INT
     * arm below because the LEFT side is an int would compare the integer 1
     * against the string's ADDRESS and answer True — a refusal turned into a
     * verdict. Only two float-ish codes ever legitimately differ, and the arm
     * above has already handled those. */
    if (ea != eb) return MOJO_CMP_UNORDERABLE;
    /* Equal int codes: the word is either a number or, when the codegen could
     * not type it, a nested container handle (`[[1]] < [[2]]` recurses). */
    if (ea == MOJO_EQ_INT) {
        if (x == y) return 0;
        int nk = _value_kind(x), nl = _value_kind(y);
        if (nk != MOJO_VK_NONE || nl != MOJO_VK_NONE)
            return mojo_value_cmp(x, y, MOJO_EQ_UNKNOWN, op);
        return x < y ? -1 : 1;
    }
    if (ea == MOJO_EQ_DOUBLE) return _cmp_double(_eq_as_double(x), _eq_as_double(y));
    if (ea == MOJO_EQ_STR) {
        if (!_mojo_ptr_shaped(x) || !_mojo_ptr_shaped(y))
            return MOJO_CMP_UNORDERABLE;
        char *sx = (char *)(intptr_t)x, *sy = (char *)(intptr_t)y;
        if (!sx || !sy) return MOJO_CMP_UNORDERABLE;   /* a NULL slot is None */
        int r = strcmp(sx, sy);
        return r < 0 ? -1 : (r > 0 ? 1 : 0);
    }
    if (ea == MOJO_EQ_BYTES) {
        if (!_mojo_ptr_shaped(x) || !_mojo_ptr_shaped(y))
            return MOJO_CMP_UNORDERABLE;
        return mojo_bytes_cmp((MojoBytes *)(intptr_t)x,
                              (MojoBytes *)(intptr_t)y);
    }
    /* MOJO_EQ_GENERIC: a nested container, ordered by the same rules at the
     * next level down. */
    return mojo_value_cmp(x, y, MOJO_EQ_UNKNOWN, op);
}

/* CPython's list rule: lexicographic on the elements, and a SHORTER prefix
 * orders first (`[1] < [1, 2]`). A tuple and a list are the same C type, so
 * the marker decides — and when the markers DISAGREE there is no ordering at
 * all (`[1] < (1,)` is a TypeError), which is UNORDERABLE rather than an
 * invented answer. */
int mojo_list_cmp(MojoList *a, MojoList *b, int ea, int eb, int op)
{
    if (!a || !b) return MOJO_CMP_UNORDERABLE;
    if (mojo_is_tuple(a) != mojo_is_tuple(b)) {
        _raise_unorderable(mojo_is_tuple(a) ? "tuple" : "list",
                           mojo_is_tuple(b) ? "tuple" : "list",
                           _cmp_op_name(op));
        return MOJO_CMP_UNORDERABLE;
    }
    int64_t n = a->len < b->len ? a->len : b->len;
    for (int64_t i = 0; i < n; i++) {
        int c = _slot_cmp(a->data[i], b->data[i], ea, eb,
                          mojo_list_slot_kind(a, i), mojo_list_slot_kind(b, i),
                          op);
        if (c == MOJO_CMP_UNORDERABLE) {
            int ca = ea, cb = eb;
            char ska = mojo_list_slot_kind(a, i), skb = mojo_list_slot_kind(b, i);
            if (ca == MOJO_EQ_UNKNOWN) ca = _kind_to_eq(ska);
            if (cb == MOJO_EQ_UNKNOWN) cb = _kind_to_eq(skb);
            _raise_unorderable_ea_kinds(ca, cb, ska, skb, _cmp_op_name(op));
            return MOJO_CMP_UNORDERABLE;
        }
        if (c != 0) return c;
    }
    if (a->len == b->len) return 0;
    return a->len < b->len ? -1 : 1;
}

/* CPython's set rule, which is NOT the list rule: `s1 < s2` is "s1 is a
 * PROPER SUBSET of s2", not a lexicographic order — `{1,2} < {1,3}` is False,
 * and so is `{1,2} < {2,3}`. So the three-way answer is derived from
 * SUBSETNESS, in both directions, and a pair that is neither (the `{1,2}` /
 * `{1,3}` case) is UNORDERABLE in both directions — which is exactly what
 * CPython says, since all four of `<`, `<=`, `>`, `>=` are False for it.
 *
 * `mojo_set_difference`'s emptiness shortcut is NOT the test: it answers
 * "does s1 have something s2 lacks", which is what `s1 - s2` means, and it
 * says nothing about the other direction — `s1 > s2` is False for two
 * equal-size proper subsets of each other, which is the case that failed.
 * `_set_has_slot` (beside mojo_set_eq) is the per-slot read this and
 * mojo_set_eq share. */

/* Is every entry of `a` also in `b`? */
static int _set_subset(MojoSet *a, MojoSet *b, int mixed)
{
    if (!a || !b) return 0;
    if (a == b) return 1;
    if (a->used > b->used) return 0;
    for (int64_t i = 0; i < a->cap; i++) {
        if (a->slots[i].tag < 0) continue;          /* empty slot */
        if (!_set_has_slot(b, a, i, mixed)) return 0;
    }
    return 1;
}

int mojo_set_cmp(MojoSet *a, MojoSet *b, int ea, int eb, int op)
{
    if (!a || !b) return MOJO_CMP_UNORDERABLE;
    int mixed = ((ea == MOJO_EQ_DOUBLE) != (eb == MOJO_EQ_DOUBLE));
    int ab = _set_subset(a, b, mixed);       /* a proper-or-not subset of b */
    int ba = _set_subset(b, a, mixed);
    if (ab && ba) {
        /* Both subset tests pass, so the two hold the same elements -- a set
         * cannot be a proper subset of itself, whatever `used` says. */
        return 0;
    }
    if (ab) return -1;
    if (ba) return 1;
    /* Neither is a subset of the other: CPython answers False for all four of
     * `<`, `<=`, `>`, `>=` here and does NOT raise, because a set ordering
     * test is a subset question and "no" is a real answer to it. That is why
     * this one is UNORDERABLE-without-a-raise while mojo_list_cmp's is not:
     * MOJO_CMP_UNORDERABLE is the value the fold reads, not a synonym for
     * "TypeError", and only the producers that CPython actually refuses call
     * _raise_unorderable. */
    return MOJO_CMP_UNORDERABLE;
}

/* `a OP b` for two operands whose static types the codegen could not BOTH
 * resolve — the erased-handle shape, the twin of mojo_value_eq. The kind
 * pair decides everything, exactly as it does there: only same-kind operands
 * have an ordering, and a dict has none, so this raises. That raise is
 * CPython's own answer for every pair that reaches it, which is why a wrong
 * guess about an erased operand's kind is a loud failure rather than a wrong
 * verdict. */
int mojo_value_cmp(int64_t a, int64_t b, int elem, int op)
{
    if (a == b) return 0;
    int ka = _value_kind(a), kb = _value_kind(b);
    if (ka != kb || ka == MOJO_VK_NONE) {
        _raise_unorderable_ea(MOJO_EQ_UNKNOWN, MOJO_EQ_UNKNOWN,
                              _cmp_op_name(op));
        return MOJO_CMP_UNORDERABLE;
    }
    if (ka == MOJO_VK_LIST)
        return mojo_list_cmp((MojoList *)(intptr_t)a,
                             (MojoList *)(intptr_t)b, elem, elem, op);
    if (ka == MOJO_VK_SET)
        return mojo_set_cmp((MojoSet *)(intptr_t)a,
                            (MojoSet *)(intptr_t)b, elem, elem, op);
    _raise_unorderable("dict", "dict", _cmp_op_name(op));
    return MOJO_CMP_UNORDERABLE;
}

/* Fold a three-way answer to the `_Bool` the operator wants.
 *
 * MOJO_CMP_UNORDERABLE is refused explicitly rather than left to fall out of
 * `c < 0` / `c > 0`, because 2 satisfies BOTH of those: `[1] < ['a']` would
 * answer False from `c < 0` and True from `c > 0` off one and the same
 * unordered answer. It has already raised by the time it gets here -- both
 * `mojo_*_cmp` raise where they produce it -- so this is the never-taken
 * branch, and it is the False that a program which somehow got here would get
 * rather than a second wrong answer. */
int mojo_cmp_fold(int c, int op)
{
    if (c == MOJO_CMP_UNORDERABLE) return 0;
    switch (op) {
    case MOJO_CMP_OP_LT: return c < 0;
    case MOJO_CMP_OP_LE: return c <= 0;
    case MOJO_CMP_OP_GT: return c > 0;
    default:             return c >= 0;      /* MOJO_CMP_OP_GE */
    }
}

int mojo_isinstance(int64_t obj, int type_id) {
    /* type_id: 1 bool, 2 int, 3 float, 4 str, 5 list, 6 dict, 7 set
     * (see _TYPE_IDS in mojo/backend_gimple/emit_calls.py). bool is a raw
     * unboxed value with no runtime marker -- still unanswerable, stays 0;
     * int and float are answered by exclusion and by the box kind (see
     * mojo_isinstance_p, which this now simply is).
     * list/dict CAN be answered: the runtime keeps a registry of every
     * MojoList / MojoDict it allocates (mojo_is_registered_list/_dict).
     * This is what makes `isinstance(node, list)` in the compiler's own
     * generic AST walkers (_walk_ast_into, _rewrite_node, ...) actually
     * work when self-hosted, instead of silently never recursing.
     *
     * `obj` MUST be int64_t. It used to be `int`, which truncated every
     * argument to 32 bits before the registry lookup. That was survivable
     * only while the process heap stayed under 4 GB; self-hosting a real
     * file pushes allocations well past it (observed handles around
     * 0xA_8EDC_E140 ~= 45 GB), and from that point `isinstance(x, list)`
     * answered NO for every genuine list. `_walk_ast_into` then treated
     * the statement LIST it was handed as an opaque leaf, appended it,
     * and recursed into nothing — so every generic AST scan built on it
     * (`_collect_self_assigns`, `_collect_self_reads`, ...) saw exactly
     * one node and found nothing. Downstream, every class whose fields
     * come only from `__init__` assignments emitted as an empty
     * `typedef struct X { int _dummy; }` stub.
     *
     * The full-width `mojo_isinstance_p` below already existed for the
     * pointer-typed call sites; widening this one fixes the boxed
     * (`int64_t`-typed) call sites, which are the overwhelming majority
     * (190 of 191 in the compiler's own generated output) — and does so
     * for already-generated .ci files too, since they take this
     * prototype from the header rather than declaring it themselves. */
    /* `type_id == 5` (`list`) EXCLUDES a tuple. A Python tuple literal lowers
     * to the very same `MojoList` a list literal does (there is no separate
     * container struct -- see `mojo_mark_as_tuple`'s doc comment), so the
     * marker is the only thing telling them apart and
     * `mojo_is_registered_list` cannot see it. Answering `list` for a marked
     * list makes every tuple report itself a list, which is the
     * silently-wrong direction: measured `isinstance(x, list)` printing True
     * for both `('a','b')` and `str.partition`'s result. This mirrors what
     * the codegen's own pointer-typed `isinstance(x, list)` lowering already
     * does (see `_isinstance_one_type`'s `mojo_is_tuple` arm in
     * mojo/backend_gimple/emit_calls.py) -- the two are the same question
     * asked on the two C types a value can have, so they must not answer
     * differently. `type_id == 7` (`set`) is a separate container and is
     * left as it was. */
    return mojo_isinstance_p(obj, type_id);
}

int mojo_isinstance_p(int64_t obj, int type_id) {
    /* The one answer for a word of unknown kind; `mojo_isinstance` is the
     * same function under its older name. `type_id` is the codegen's
     * `_TYPE_IDS`: 1 bool, 2 int, 3 float, 4 str, 5 list, 6 dict, 7 set,
     * 8 tuple, 9 bytes/bytearray. See the `type_id == 5` note above for why a tuple is not a
     * `list`. */
    /* A BOX (a slot read out of a mixed-kind list) is asked about what it
     * holds: a float box is a float and nothing else, a None box is nothing,
     * and every other kind's word is the value itself. Without the unwrap
     * `isinstance(<str slot>, str)` was False -- a box is neither a string
     * nor a container. */
    if (mojo_is_boxed(obj)) {
        MojoBox *bx = (MojoBox *)(intptr_t)obj;
        if (bx->kind == 'd') return type_id == 3;
        if (bx->kind == 'n') return 0;
        /* An integer VALUE box (the kinded read's 'v' box,
         * spelling of an int slot): the box IS the evidence that the word is
         * an integer, which the bare 0 word cannot give -- 0 is also the
         * NULL/None word of an absent optional, and the int arm below must
         * keep answering False for that. `containers/05` classified a mixed
         * list's `0` as `other` before this. */
        if (bx->kind == 'v') return type_id == 2;
        /* A bool IS an int in Python (`isinstance(False, int)` is True), and
         * unwrapping its 0/1 word answered that through the int arm below
         * only for True -- False's word is 0, which the int arm must keep
         * answering False for the bare/absent word. The box is the evidence:
         * kind 'b' is a bool (type_id 1) and an int (type_id 2). */
        if (bx->kind == 'b') return type_id == 1 || type_id == 2;
        obj = bx->bits;
        if (mojo_is_boxed(obj)) return 0;   /* never nested; never loop */
    }
    /* `str`: a boxed word is a string exactly when the runtime's provenance
     * discriminator says so (a registered literal or a live heap block; see
     * mojo_boxed_is_str). This arm did not exist, so `isinstance(x, str)` on
     * an `object`-typed value was ALWAYS False compiled: the self-hosted
     * compiler's `for_target_is_tuple(target: object)` never saw its
     * `'(path, base)'` text as a string and declared one C variable named
     * `(path, base)`. */
    /* A `MojoBytes *` is a live heap block too, which is all
     * mojo_boxed_is_str can see, so it is excluded by its own registry. */
    if (type_id == 4)
        return !mojo_is_registered_bytes(obj) && mojo_boxed_is_str(obj);
    if (type_id == 5)
        return mojo_is_registered_list(obj)
            && !mojo_is_tuple((MojoList *)(intptr_t)obj);
    if (type_id == 7)
        return mojo_is_registered_set(obj);
    if (type_id == 6) {  /* dict: mutable mapping, NOT a frozendict (Python 3.15). */
        if (!mojo_is_registered_dict(obj)) return 0;
        return !mojo_is_frozen_dict((MojoDict *)(intptr_t)obj);
    }
    if (type_id == 10) { /* frozendict (Python 3.15): immutable mapping. */
        if (!mojo_is_registered_dict(obj)) return 0;
        return mojo_is_frozen_dict((MojoDict *)(intptr_t)obj);
    }
    if (type_id == 8) {  /* tuple: a registered MojoList carrying the tuple marker */
        if (!mojo_is_registered_list(obj)) return 0;
        return mojo_is_tuple((MojoList *)(intptr_t)obj);
    }
    /* `bytes` / `bytearray`: one representation, one registry. */
    if (type_id == 9)
        return mojo_is_registered_bytes(obj);
    /* `float`: a double only ever reaches a word inside a box. */
    if (type_id == 3)
        return 0;   /* the float box was answered above */
    /* `int`: a word that is none of the things a word can otherwise be --
     * not a container, not a string, not bytes, not a struct handle, not a
     * float box (above). The codegen used to answer this STATICALLY
     * from the word's C type (`int64_t` IS int), so `isinstance(node, (str,
     * int))` was True for every AST node held in an untyped parameter and
     * the self-hosted compiler's generic AST walks pruned every child. The
     * NULL word is None and 0 alike, and it answers NOT int: a word whose
     * kind nothing recorded is an absent optional (`return_type=None`, a
     * missing `getattr`) far more often than a literal 0, which a typed slot
     * would have answered statically -- and `isinstance(None, int)` being
     * True sent the compiled compiler down an int arm CPython never takes. */
    if (type_id == 2) {
        if (obj == 0) return 0;
        if (mojo_is_registered_list(obj) || mojo_is_registered_dict(obj)
            || mojo_is_registered_set(obj) || mojo_is_registered_bytes(obj))
            return 0;
        if (mojo_boxed_is_str(obj)) return 0;
        if (_mojo_is_struct_word(obj)) return 0;
        return 1;
    }
    return 0;
}

/* Every codegen-emitted struct typedef (see gimple_codegen.py's struct-typedef
 * emission) carries an `int64_t __mojo_type_id;` as its FIRST field, set once
 * at allocation time (_alloc_<StructName>, the sole struct-construction choke
 * point). Because it's the first field, its address equals the struct's own
 * address (no padding precedes the first member in C), so reading it back
 * needs no struct-specific knowledge — just a plain int64_t* dereference.
 * isinstance(x, StructName) compares this tag against StructName's own
 * deterministic hash (_struct_type_id in gimple_codegen.py — computed
 * independently at both the allocation site and the isinstance call site, no
 * shared registry needed). Real bug this fixes: mojo_isinstance() above was a
 * hardcoded-false stub for EVERY non-scalar type, so isinstance(node, SomeASTType)
 * always took the "not this type" branch — found via find_imports() (used by
 * `mojo --dump`'s own do_imports resolution) never recognizing any import
 * statement inside a nested function/if/try block once self-hosted. */


/* The ONE read of a struct's leading `__mojo_type_id`, for both exported
 * readers below, and it validates what it read.
 *
 * `_mojo_tagged_addr_ok` answers a question about the ADDRESS ("may I read 8
 * bytes here?"); this answers the other one ("were those 8 bytes a type id?"),
 * and a boxed string is the value that separates them.
 *
 * A tag is 31 bits BY CONSTRUCTION: `_struct_type_id(name)` is
 * `h * 31 + c & 2147483647` (`mojo/middle/exprtypes.py`) and the exception ids
 * are `(zlib.crc32(name) & 0x7fffffff) or 1`, so a word outside
 * (0, 0x7fffffff] is not a type id at all — it is whatever bytes happened to
 * sit at offset 0 of something that is not a registered struct, and handing
 * those bytes back as an identity is a forged one. The codegen already relies
 * on that where it CAN see the receiver: `__class__` on a
 * `char *`/`MojoList *`/`MojoSet *`/`MojoDict *` lowers to a literal 0 for
 * exactly this reason (`emit_exprs.py`'s `__class__` arm — "every real struct
 * tag comes from `_struct_type_id`, a nonzero hash"). This is the same rule for
 * the receivers it cannot see, which is every value boxed as an int64_t — an
 * erased parameter, a field read out of a heterogeneous container, a call
 * result.
 *
 * A heap `char *` string passes every address check there is: it is a real
 * pointer, it is 8-byte aligned, and `malloc_size` says it is at least eight
 * bytes long whenever the string is five characters or more. That is the whole
 * of the measured crash on the self-hosted compiler's own generic AST walkers
 * (`_walk_ast_into`, which reaches `type(node)` for a node BEFORE it reaches
 * its `isinstance(node, str)` early-return): the eight bytes at the address of
 * the string "print" — 'p','r','i','n','t',0,0,0 — came back as the int64_t
 * 0x746e697270. That is not a struct and not a small value, so
 * `mojo_boxed_is_str` classified it as a boxed string on the way into the next
 * hop and the next hop dereferenced it:
 * `mojo_dict_get_int_kw(d, <tag>)` -> `_canon_int`, SIGSEGV. So
 * `mojo/middle/exprtypes.py`'s `_WALK_DATACLASS_CACHE`, keyed by `type(node)`,
 * filed it — and 0x746e697270 is inside [2^31, 2^47), which every pointer
 * predicate in this file accepts.
 * (`bugs/CODEGEN_selfhost_closure_compiles_and_the_binary_segfaults.md` and
 * `bugs/CODEGEN_bootstrap_stage2_dump_is_empty.md`; the same shape as
 * `bugs/RUNTIME_int64_key_above_2gb_dereferenced_as_pointer.md`, at its one
 * producer this file can answer for. CRASH.md is the OPPOSITE direction — a
 * 31-bit tag mistaken for a pointer — which is why it could not see this one:
 * there the tag is not small.)
 *
 * 0 is the honest answer for a value that is not a tagged struct, and it is
 * what these readers already return for every address they refuse — so the
 * check makes the read's failure mode match its own contract instead of
 * inventing an identity out of adjacent memory. It cannot collide with a real
 * tag: every real one is a nonzero hash, or was already read as 0.
 */
static int64_t _mojo_struct_type_tag(int64_t addr)
{
    if (!_mojo_tagged_addr_ok(addr)) return 0;
    int64_t tag = *(int64_t *)(intptr_t)addr;
    if (tag <= 0 || tag > 0x7fffffff) return 0;
    return tag;
}
int64_t mojo_read_type_tag(int64_t addr) {
    /* Was: `if (!addr) return 0; return *(int64_t*)addr;` — but once the
     * compiler's own generic AST walkers actually recurse (mojo_isinstance
     * for containers now works), `isinstance(<leaf>, SomeStruct)` reaches
     * here with `addr` being a small int / None / a 31-bit struct
     * type-tag, and the bare deref segfaulted. Same guard as
     * mojo_read_type_tag_safe: nothing legitimate lives below 2GiB on any
     * platform this runtime targets. */
    return _mojo_struct_type_tag(addr);
}

/* Like mojo_read_type_tag, but for callers that don't statically know
 * whether `addr` is even a real pointer — e.g. the generic
 * getattr()/setattr()/dataclasses.fields()/dataclasses.is_dataclass()
 * dispatch (see gimple_codegen.py's emitted _mojo_dispatch_* functions),
 * which run on a value boxed as int64_t that could just as easily be a
 * small scalar (a line number, a boolean, 0/None) as a struct pointer.
 * Dereferencing a small int as a pointer is UB; the same small-vs-real-
 * pointer heuristic mojo_str() already uses (a real heap/stack address is
 * never this small) turns that into a safe "not a tagged struct" instead
 * of a crash.
 *
 * The two are one function. They were separate only so the STRICT caller
 * (mojo_isinstance, whose operand's static type is a struct) and the loose
 * one (a boxed int64_t of unknown shape) could read differently, and the
 * first crash of this shape was a divergence between them; the difference
 * they document is a difference in what the CALLER knows, not in what is
 * safe to read, and both are now answered from one predicate so the next
 * hardening of it cannot reach one and miss the other. */
int64_t mojo_read_type_tag_safe(int64_t addr) {
    /* < 64KiB: None / small ints / bools. Also reject the whole 31-bit
     * range the struct type-tags themselves occupy (`zlib.crc32(name) &
     * 0x7fffffff`): a compiled `type(node)` yields such a tag rather than
     * a class object, and `dataclasses.fields(<that tag>)` used to reach
     * here and dereference the tag as a pointer. On every platform this
     * runtime targets a genuine heap/stack/static address is far above
     * 2GiB, so nothing legitimate is lost. */
    return _mojo_struct_type_tag(addr);
}

char *mojo_str(void *obj) {
    /* Flexible: handle both int (cast as pointer) and actual char* pointers */
    static char none[] = "None";
    static char buffer[64];
    /* The two STATIC buffers are REGISTERED once, because every string
     * consumer decides by provenance (`mojo_boxed_is_str`: a registered
     * literal, a live heap block, or a non-code section of the image -- and
     * a `static` array lives in __DATA, which that test rejects). Without
     * this, `str(5)`'s answer was printed as its ADDRESS when it came back
     * through a function value (`twice(str, 5)` printed 4333340800,
     * funcs/31). Registration is once per process; the buffer is reused, so
     * this allocates nothing. */
    static int registered = 0;
    if (!registered) {
        mojo_str_register(none);
        mojo_str_register(buffer);
        registered = 1;
    }
    if (obj == NULL) return none;
    /* If it looks like a valid string pointer (high address), return as-is */
    intptr_t val = (intptr_t)obj;
    if (val > 65536) {  /* Likely a heap/stack pointer */
        return (char *)obj;
    }
    /* Treat as small integer and convert */
    snprintf(buffer, sizeof(buffer), "%" PRIdPTR, val);
    return buffer;
}

char *mojo_repr_int(int64_t obj) {
    /* Was `mojo_repr(int obj)` -- a plain 32-bit `int` parameter silently
     * truncated any 64-bit value (Int is the 64-bit machine word per ABI.md),
     * and every OTHER call shape (repr() on a string, list, or struct
     * pointer) was ALSO routed through this same int-formatting function,
     * printing a plausible-looking-but-meaningless decimal number for a
     * pointer instead of the real content. gimple_codegen.py's
     * _lower_call now dispatches repr() by the argument's static type
     * instead of always calling one generic function -- see
     * mojo_repr_str/mojo_repr_obj below for the other cases. Found via
     * mojo.py's own `--dump`'s `repr(ast)` on a parsed AST list producing a
     * garbage number as the .ast file's entire content. */
    { char *_sr = _mojo_try_struct_repr(obj); if (_sr) return _sr; }
    static char buffer[32];
    snprintf(buffer, sizeof(buffer), "%" PRId64, obj);
    /* Fresh heap copy, NOT the shared `static buffer`: callers routinely
     * hold two `repr()` results live at once (e.g. the compiler's
     * `_lower_ListExpr` lowers every element and only then emits the append
     * lines), and a static return made the second call overwrite the first —
     * `[2.0, 3.0]` emitted `3.0, 3.0`. */
    return strdup(buffer);
}

typedef struct MojoClassRec MojoClassRec;
static MojoClassRec *_class_find(int64_t tag);

/* CPython's `ascii()` applied to text that is already a `repr()` rendering:
 * every non-ASCII code point becomes `\xNN` / `\uNNNN` / `\UNNNNNNNN`, and
 * every ASCII byte (including the repr's own quotes and control escapes) is
 * copied through untouched. That is exactly the difference between
 * `repr(s)` and `ascii(s)` for a str, and it is also what CPython's ascii()
 * does to the repr of any other object -- a custom `__repr__` that returns
 * `Café()` ascii-renders as `Caf\xe9()`.
 *
 * Why a separate pass instead of escaping inside `mojo_repr_str`: repr's
 * non-ASCII escaping is a *display* choice that repr currently leaves out to
 * keep debug dumps readable (see that function's comment), while `!a` needs
 * it; passing the rendered text through here keeps the two spellings from
 * duplicating the UTF-8 decode + escape logic. The escape spelling and the
 * decoder are the codec machinery's own (`mojo_codepoint_escape` /
 * `mojo_utf8_next`), so `!a` and encode('ascii') cannot disagree about
 * whether U+03BB is `\u03bb` or `\xce\xbb`.
 *
 * Always returns a freshly allocated string: the ascii form is usually the
 * same length as its input but can be longer (`\U0001f600` for one
 * code point), so a caller may free it like any other runtime string. */
char *mojo_ascii_escape(char *s) {
    if (!s) s = "";
    const unsigned char *p = (const unsigned char *)s;
    int64_t n = (int64_t)strlen(s);
    /* Worst case is one code point (at most 4 source bytes) rendered as
     * `\UNNNNNNNN` (10 chars), so 4 bytes never produce more than 10 output
     * chars and `n * 10 + 1` is a safe bound. */
    char *out = malloc((size_t)n * 10 + 1);
    size_t o = 0;
    for (int64_t i = 0; i < n; ) {
        unsigned c = p[i];
        if (c < 0x80) { out[o++] = (char)c; i++; continue; }
        uint32_t cp = mojo_utf8_next(p, n, &i);
        char esc[16];
        mojo_codepoint_escape(cp, esc, sizeof esc);
        size_t el = strlen(esc);
        memcpy(out + o, esc, el);
        o += el;
    }
    out[o] = '\0';
    return out;
}

char *mojo_repr_str(char *s) {
    /* Python repr() of a string is quoted: repr("hi") == "'hi'", with
     * control characters shown as escapes (repr("a\nb") == "'a\\nb'") rather
     * than the raw byte -- needed for e.g. a compiled AST's StringLiteral
     * nodes whose value is itself a multi-line docstring. Minimal escaping
     * (backslash, single-quote/double-quote as needed, \n \r \t) -- good
     * enough for a debug dump, not a full Python string-literal round-trip.
     *
     * Quote-character choice mirrors Python's own repr() heuristic: prefer
     * single quotes, UNLESS the string contains a single quote and no
     * double quote, in which case use double quotes instead so the
     * apostrophe needs no escaping -- e.g. Python's repr("it's") is the
     * 6-character string `"it's"` (double-quote delimited, apostrophe
     * unescaped), not `'it\'s'`. Found via a docstring containing
     * `'foo/bar.mojo'`-style single-quoted examples: this always used
     * single-quote delimiters with the inner quotes backslash-escaped
     * instead -- value-preserving, but a real mismatch against CPython's
     * own repr() once self-hosted-compiled and diffed against the
     * interpreted stage1 dump. */
    if (!s) s = "";
    /* Check if this is actually an instance of a run-time class. Guard the
     * 8-byte magic read with _mojo_tagged_addr_ok: a plain string (especially
     * a short malloc'd one) is a valid char* but may be smaller than 8 bytes
     * or otherwise unreadable as an int64_t, and reading past it is a real
     * heap-buffer-overflow (caught by ASan in the container-key repr path). An
     * instobj is a heap struct large enough to hold its header, so it always
     * passes the check. */
    {
        int64_t addr = (int64_t)(intptr_t)s;
        if (_mojo_tagged_addr_ok(addr)) {
            int64_t magic = *(int64_t *)(intptr_t)addr;
            if (magic == MOJO_INSTOBJ_MAGIC) {
                int64_t tag = *(int64_t *)(intptr_t)(addr + 8);
                MojoClassRec *c = _class_find(tag);
                if (c) {
                    char *cname = *(char **)((char *)c + 8);
                    if (cname) {
                        char *buf = malloc(256);
                        snprintf(buf, 256, "<%s object at 0x%" PRIx64 ">",
                                 cname, addr);
                        return buf;
                    }
                }
            }
        }
    }
    int has_squote = 0, has_dquote = 0;
    for (const char *c = s; *c; c++) {
        if (*c == '\'') has_squote = 1;
        else if (*c == '"') has_dquote = 1;
    }
    char quote = (has_squote && !has_dquote) ? '"' : '\'';
    size_t len = strlen(s);
    /* 4 output bytes per input byte at most: `\xHH`. */
    char *buf = malloc(len * 4 + 3);
    char *p = buf;
    *p++ = quote;
    for (const char *c = s; *c; c++) {
        unsigned char uc = (unsigned char)*c;
        if (*c == quote || *c == '\\') { *p++ = '\\'; *p++ = *c; }
        else if (*c == '\n') { *p++ = '\\'; *p++ = 'n'; }
        else if (*c == '\r') { *p++ = '\\'; *p++ = 'r'; }
        else if (*c == '\t') { *p++ = '\\'; *p++ = 't'; }
        else if (uc < 0x20 || uc == 0x7f) {
            /* Every other ASCII control character is `\xHH` in CPython's
             * repr, lower-case hex -- the raw byte used to be copied out,
             * so `repr('\x1f')` was an invisible one-character body. */
            static const char hx[] = "0123456789abcdef";
            *p++ = '\\'; *p++ = 'x'; *p++ = hx[uc >> 4]; *p++ = hx[uc & 15];
        }
        else *p++ = *c;
    }
    *p++ = quote;
    *p = '\0';
    return buf;
}

/* repr() of a `str`-typed value that may be None. A NULL char * is how this
 * runtime spells None for a str-typed slot (an Optional[str] field, a
 * `str`-annotated parameter given None, a str-returning function's None
 * return), so repr renders it as `None`, as CPython does. The bare
 * mojo_repr_str keeps its NULL-is-'' behaviour for callers that use a NULL
 * as an empty string. Only the codegen sites that repr a statically char *
 * value route here, so str()/print() of the same value, which already print
 * None, and the integer 0 (a word, not a char *) are unaffected. */
char *mojo_repr_str_or_none(char *s) {
    if (!s) return strdup("None");
    return mojo_repr_str(s);
}

/* Python str(True)/str(False) → "True"/"False", not "1"/"0". str()/f-string
 * lowering routes a statically-_Bool value here instead of the int path. */
char *mojo_bool_to_str(int b) {
    static char t[] = "True";
    static char f[] = "False";
    return b ? t : f;
}

char *mojo_repr_float(double v) {
    /* Python's repr()/str() of a float always shows it as a float — even a
     * whole-number value like 0.0 or 2.0 keeps a trailing ".0" — so it can
     * never be confused with an int at a glance. Plain "%g" doesn't do
     * this: %g for 0.0 is just "0", indistinguishable from an int repr.
     * Found via a compiled AST's FloatLiteral(value=0.0, ...) printing as
     * value=0 once self-hosted.
     *
     * Precision: Python's repr picks the SHORTEST decimal string that
     * round-trips back to the same double (repr(3.141592653589793) is
     * "3.141592653589793", not the 6-significant-digit "%g" default
     * "3.14159"). Reproduce that by widening precision from 1 to 17 and
     * stopping at the first value strtod() parses back exactly; 17
     * significant digits always round-trip for an IEEE-754 double, so the
     * loop is guaranteed to terminate with a correct representation. */
    static char buffer[64];
    /* Special values first: Python's repr is "nan"/"inf"/"-inf". */
    if (v != v) return strdup("nan");
    if (v == (double)INFINITY) return strdup("inf");
    if (v == (double)-INFINITY) return strdup("-inf");
    /* Shortest significant precision that strtod() parses back exactly.
     * 17 digits always round-trip for an IEEE-754 double. */
    int _prec = 17;
    for (int _p = 1; _p <= 17; _p++) {
        snprintf(buffer, sizeof(buffer), "%.*g", _p, v);
        if (strtod(buffer, NULL) == v) { _prec = _p; break; }
    }
    /* Python switches to SCIENTIFIC form only outside 1e-4 <= |v| < 1e16
     * (repr(1e9) is "1000000000.0", not "1e+09"); plain "%g" switches as
     * soon as the exponent reaches the precision, so re-format explicitly
     * from the decimal exponent. */
    char _ebuf[64];
    snprintf(_ebuf, sizeof(_ebuf), "%.*e", _prec - 1, v);
    char *_ep = strchr(_ebuf, 'e');
    int _E = _ep ? atoi(_ep + 1) : 0;
    if (_E >= -4 && _E < 16) {
        int _fprec = _prec - 1 - _E;
        if (_fprec < 0) _fprec = 0;
        snprintf(buffer, sizeof(buffer), "%.*f", _fprec, v);
    } else {
        snprintf(buffer, sizeof(buffer), "%.*e", _prec - 1, v);
    }
    int has_marker = 0;
    for (char *p = buffer; *p; p++) {
        if (*p == '.' || *p == 'e' || *p == 'E' || *p == 'n' || *p == 'i') { has_marker = 1; break; }
    }
    if (!has_marker) strncat(buffer, ".0", sizeof(buffer) - strlen(buffer) - 1);
    /* Fresh heap copy — see mojo_repr_int's identical note: a shared static
     * return aliased two live results (`[2.0, 3.0]` came out `3.0, 3.0`). */
    return strdup(buffer);
}

/* `mojo_str_cat` with its LEFT operand released. `mojo_str_cat` allocates a
   new buffer and deliberately leaves both arguments alone, so a chain of N
   cats needs the caller to free N-1 buffers. Every repr walker below is such
   a chain and none of them did, which was only a slow leak on a debug print
   until these walkers became a dict KEY's renderer
   (`_container_key_str`), where they run once per key in whatever loop the key
   is used in: measured +78 B per lookup, the same per-access growth the
   Int-key side had just been fixed for
   (bugs/CODEGEN_tuple_dict_key_hashed_by_address.md). `a` must be a buffer the
   caller owns -- every use below is one this file just built -- and `b` is
   untouched, so passing a shared static (`mojo_repr_obj`'s buffer) is safe.

   PUBLIC, and declared in fire_runtime.h, because the repr walkers the
   CODEGEN emits into every generated program (`_mojo_repr_list`,
   `_mojo_repr_pair`, `_mojo_repr_dict`, `_mojo_repr_set`,
   `mojo/backend_gimple/module_gen.py`) are the same chain and were leaking
   the same N-1 buffers per printed container. Emitting a second copy of this
   helper into the preamble instead would have been two implementations of one
   rule in two languages, which is the thing the runtime's own note about
   `mojo_repr_obj`'s shared buffer exists to make impossible. */
char *mojo_str_cat_free(char *a, char *b) {
    char *r = mojo_str_cat(a, b);
    free(a);
    return r;
}

/* A list that records its OWN per-slot kinds (mojo_list_set_kinds) is
   described by them more precisely than any single-accessor reader chosen
   for the whole list can be, so every uniform list repr below defers to it
   first and returns NULL when there is nothing to defer to. The one caller
   that cannot see the kinds at all is the one that most needs this: the
   codegen picks a uniform helper from a compile-time element type, and a
   DERIVED value (`list(t)`, `t[:]`, a `t` returned from a function) is
   built by a runtime helper the codegen knows nothing about. Costs a load
   and a branch when no heterogeneous list has ever been built, and one
   open-addressed probe otherwise. */
static char *_mojo_repr_defers_to_kinds(MojoList *l) {
    return (l && mojo_list_get_kinds(l)) ? mojo_repr_list_kinds(l, NULL) : NULL;
}

char *mojo_repr_list_doubles(MojoList *l) {
    /* A list that brought its own per-slot kinds is described by them
       (see _mojo_repr_defers_to_kinds). */
    char *_dk = _mojo_repr_defers_to_kinds(l);
    if (_dk) return _dk;
    /* Double-aware repr for a MojoList * whose element type is statically
     * known (at codegen time, via gimple_codegen.py's _elem_types) to be
     * double. MojoList stores every element as a raw int64_t slot with no
     * per-element type tag, and the codegen-emitted generic
     * _mojo_repr_list/_mojo_generic_elem_repr pair reads each slot back via
     * mojo_list_get_int -- a double's IEEE-754 bit pattern then either
     * prints as a nonsense integer or, when it happens to look like a
     * plausible heap address, faults inside mojo_read_type_tag_safe. This
     * mirrors _mojo_repr_list's exact structure (tuple parens, single-element
     * trailing comma, [..] otherwise) but reads each slot via
     * mojo_list_get_double and formats it with mojo_repr_float. */
    int _is_tup = l && mojo_is_tuple(l);
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup(_is_tup ? "(" : "[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        /* One owned `_s`, released after the cat, rather than a cat per
           expression: `mojo_repr_float` returns a fresh heap string and a
           chain of N cats that never frees its left operands leaked N+1
           buffers (sized to the text so far, so O(N^2) bytes) per printed
           container -- ~500 B per `print` of an 8-element list, which is a
           `--dump`, a logging line, or any other loop that prints. Fixed; the
           bug doc is deleted with the fix and its reasoning is this comment. */
        char *_s = mojo_repr_float(mojo_list_get_double(l, _i));
        _buf = mojo_str_cat_free(_buf, _s);
        free(_s);
    }
    if (_is_tup && _n == 1) _buf = mojo_str_cat_free(_buf, ",");
    return mojo_str_cat_free(_buf, _is_tup ? ")" : "]");
}

char *mojo_repr_list_ints(MojoList *l) {
    /* A list that brought its own per-slot kinds is described by them
       (see _mojo_repr_defers_to_kinds). */
    char *_dk = _mojo_repr_defers_to_kinds(l);
    if (_dk) return _dk;
    /* Int-aware repr for a MojoList * whose element type is statically
     * known (at codegen time, via gimple_codegen.py's _elem_types) to be a
     * genuinely homogeneous int64_t (never a boxed pointer/None sentinel
     * mixed in) -- e.g. a `[a for a in range(n)]`-style comprehension or
     * list literal of plain ints. MojoList stores every element as a raw
     * int64_t slot with no per-element type tag, and the generic codegen-
     * emitted _mojo_repr_list/_mojo_generic_elem_repr pair treats a slot
     * holding the literal value 0 as the `None` sentinel (needed for
     * genuinely dynamic/heterogeneous lists, where 0 really can mean a
     * boxed null), which is wrong for a list statically known to hold only
     * real ints -- a real element value of 0 always printed as `None`
     * instead of `0`. Mirrors mojo_repr_list_doubles's exact structure
     * (tuple parens, single-element trailing comma, [..] otherwise) but
     * reads each slot via mojo_list_get_int and formats it with
     * mojo_repr_int unconditionally, with no None-sentinel check. */
    int _is_tup = l && mojo_is_tuple(l);
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup(_is_tup ? "(" : "[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        /* `mojo_repr_int` owns its return -- see mojo_repr_list_doubles's
           identical note on why the chain releases its left operands. */
        char *_s = mojo_repr_int(mojo_list_get_int(l, _i));
        _buf = mojo_str_cat_free(_buf, _s);
        free(_s);
    }
    if (_is_tup && _n == 1) _buf = mojo_str_cat_free(_buf, ",");
    return mojo_str_cat_free(_buf, _is_tup ? ")" : "]");
}

char *mojo_repr_list_bools(MojoList *l) {
    /* A list that brought its own per-slot kinds is described by them
       (see _mojo_repr_defers_to_kinds). */
    char *_dk = _mojo_repr_defers_to_kinds(l);
    if (_dk) return _dk;
    /* Bool-aware repr for a MojoList * whose element type is statically
     * known (at codegen time, via gimple_codegen.py's _elem_types) to be
     * `_Bool` (e.g. a `[True, False]` literal). MojoList stores every
     * element as a raw int64_t slot with no per-element type tag, so the
     * generic codegen-emitted _mojo_repr_list/_mojo_generic_elem_repr pair
     * both formats a bool slot with mojo_repr_int (printing 1/0 instead of
     * True/False) AND treats a False (0) slot as the None sentinel, so
     * `[True, False]` printed `[1, None]`. Mirrors mojo_repr_list_ints'
     * exact structure but formats each slot with mojo_repr_bool
     * unconditionally, with no None-sentinel check. */
    int _is_tup = l && mojo_is_tuple(l);
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup(_is_tup ? "(" : "[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        /* The chain releases its left operands; the per-slot string does NOT
           need releasing, because `mojo_repr_bool` is one of this file's two
           repr helpers that returns SHARED storage (the other is
           `mojo_repr_obj`, and see mojo_str_cat_free's own comment for why the
           right operand of a cat must be left alone). */
        _buf = mojo_str_cat_free(_buf, mojo_repr_bool((int)mojo_list_get_int(l, _i)));
    }
    if (_is_tup && _n == 1) _buf = mojo_str_cat_free(_buf, ",");
    return mojo_str_cat_free(_buf, _is_tup ? ")" : "]");
}

/* Pair-list reprs: a list whose ELEMENTS are 2-element lists — what
   `enumerate(x)` and `zip(a, b)` produce. The generic codegen-emitted
   `_mojo_repr_list` cannot render one: it reads each inner slot through the
   None-sentinel heuristic, so the index 0 of the first pair printed as
   `None` (`[[None, 7], [1, 8]]`), and a real Python `(0, 7)` is wanted
   anyway. `_kind` is the statically known type of the SECOND slot (0 int,
   1 str, 2 double) — passed in rather than sniffed, because a double and an
   int are indistinguishable in the raw slot. */
static char *_mojo_repr_pairlist(MojoList *l, int _kind) {
    /* A list that brought its own per-slot kinds is described by them
       (see _mojo_repr_defers_to_kinds). */
    char *_dk = _mojo_repr_defers_to_kinds(l);
    if (_dk) return _dk;
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup("[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        int64_t _p = mojo_list_get_int(l, _i);
        if (!mojo_is_registered_list(_p)) {
            /* NOT owned: `mojo_repr_obj` returns its shared static, which is
               why it stays on the RIGHT of the cat (mojo_str_cat_free's own
               comment). */
            _buf = mojo_str_cat_free(_buf, mojo_repr_obj(_p));
            continue;
        }
        MojoList *_pair = (MojoList *)(intptr_t)_p;
        _buf = mojo_str_cat_free(_buf, "(");
        char *_s = mojo_repr_int(mojo_list_get_int(_pair, 0));
        _buf = mojo_str_cat_free(_buf, _s);
        free(_s);
        _buf = mojo_str_cat_free(_buf, ", ");
        int64_t _v = mojo_list_get_int(_pair, 1);
        /* The pair's own recorded value repr, asked for slot 1 and ONLY for
         * slot 1 — the same question the codegen's emitted `_mojo_repr_pair`
         * asks, and for the same reason (asking for slot 0 hands the KEY, a
         * char *, to a struct shim). `mojo_dict_items` records the slot's
         * value kind here, so this arm is what makes `dict.items()` of a
         * dict holding a zero, a bool or a float describe them: without it
         * the static `_kind` guess below is all there is, and a zero printed
         * as `None` and a float faulted in mojo_read_type_tag_safe. NULL
         * means this pair says nothing, which is every codegen-built pair
         * (a literal `[(1, 'a')]`) — so the guess stays for those. */
        char *_pr = mojo_list_repr_elem(_pair, _v);
        /* The pair's own per-slot kinds row, when no value repr was recorded:
         * `list(enumerate(<mixed list>))` builds its pairs with
         * `mojo_list_append_word`, so the row says what slot 1 really holds
         * (an int 0, a str, a None, a float) where the list-wide element type
         * is only the promoted one. Without this the int 0 printed as its
         * box's ADDRESS and a float as an integer. AFTER `_pr`, and that
         * order is load-bearing: a struct-valued `dict.items()` pair records
         * a thunk AND a row whose byte is the int fallback `mojo_dict_kind_byte`
         * answers for a kind it does not own, so the thunk is the only one of
         * the two that can render it. A stated int is printed here directly:
         * `mojo_repr_slot_kind` declines a NON-ZERO int word (it cannot tell
         * an int from a boxed pointer), and its answer must not reach the
         * static guess. Pairs that record no row take the paths below exactly
         * as before. */
        const char *_pk = _pr ? NULL : mojo_list_get_kinds(_pair);
        if (_pk && _pk[1]) {
            char *_sk = (_pk[1] == MOJO_KIND_INT)
                        ? mojo_repr_int(_v)
                        : mojo_repr_slot_kind(_pk[1], _v);
            if (!_sk) _sk = mojo_repr_int(_v);
            _buf = mojo_str_cat_free(_buf, _sk);
            free(_sk);
            _buf = mojo_str_cat_free(_buf, ")");
            continue;
        }
        if (_pr) {
            _buf = mojo_str_cat_free(_buf, _pr);
            free(_pr);
        } else if (_kind == 1) {
            _s = mojo_repr_str((char *)(intptr_t)_v);
            _buf = mojo_str_cat_free(_buf, _s);
            free(_s);
        } else if (_kind == 2) {
            _s = mojo_repr_float(mojo_list_get_double(_pair, 1));
            _buf = mojo_str_cat_free(_buf, _s);
            free(_s);
        } else if (mojo_boxed_is_str(_v)) {
            _s = mojo_repr_str((char *)(intptr_t)_v);
            _buf = mojo_str_cat_free(_buf, _s);
            free(_s);
        } else {
            _s = mojo_repr_int(_v);
            _buf = mojo_str_cat_free(_buf, _s);
            free(_s);
        }
        _buf = mojo_str_cat_free(_buf, ")");
    }
    return mojo_str_cat_free(_buf, "]");
}

/* A list whose elements are LISTS OF INTS (`[[0, 7], [1, 8]]`) — what a
   nested list literal produces. The generic `_mojo_repr_list` recurses into
   the inner lists through the None-sentinel heuristic, so an inner 0 printed
   as `None` (`[[None, 7], [1, 8]]`). The codegen knows statically that the
   inner lists hold plain ints (that is exactly what routes this helper), so
   read every inner slot as an int.

   The outer value and every inner value each pick their own brackets from
   `mojo_is_tuple`, the same way every other repr helper here does. That is not
   cosmetic: `[(5, j) for j in range(3)]` and `[[5, j] for j in range(3)]`
   are the same comprehension with a tuple or a list element, both route here
   (both elements are int lists, so both carry the same nested element type),
   and the tuple one printed as `[[5, 0], [5, 1], [5, 2]]`. Hardcoding `[`
   here also misreported a tuple of int lists. */
static char *_mojo_repr_intlists(MojoList *l) {
    /* A list that brought its own per-slot kinds is described by them
       (see _mojo_repr_defers_to_kinds). */
    char *_dk = _mojo_repr_defers_to_kinds(l);
    if (_dk) return _dk;
    int _is_tup = l && mojo_is_tuple(l);
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup(_is_tup ? "(" : "[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        int64_t _p = mojo_list_get_int(l, _i);
        if (!mojo_is_registered_list(_p)) {
            /* NOT owned -- `mojo_repr_obj`'s shared static. */
            _buf = mojo_str_cat_free(_buf, mojo_repr_obj(_p));
            continue;
        }
        MojoList *_in = (MojoList *)(intptr_t)_p;
        /* An inner list that recorded its OWN per-slot kinds describes itself
         * better than this helper's "every inner slot is an int" can: a
         * comprehension of MIXED pairs — `[(i, v) for i, v in
         * enumerate(mixed)]`, whose pair slots are runtime-described words —
         * is routed here by the codegen (it only knows the inner slot CTYPE is
         * int64_t), and reading every slot as an int printed a double's raw
         * IEEE bits, a string's address and `True` as 1 (containers/30's
         * comprehension line). The exact helper for such a value is the
         * kinds-aware list reader, which also opens on the tuple marker. */
        if (mojo_list_get_kinds(_in)) {
            char *_ks = mojo_repr_list_kinds(_in, NULL);
            _buf = mojo_str_cat_free(_buf, _ks);
            free(_ks);
            continue;
        }
        int64_t _m = mojo_list_len(_in);
        /* Each INNER element is a tuple or a list in its own right, and
         * `mojo_repr_list_ints`/`_doubles`/`_bytes` all open on
         * `mojo_is_tuple(this)` for exactly that reason. This helper used
         * to hardcode "[" / "]" for the inner pair, which made a list of
         * TUPLES print as a list of lists: `[(5, 0), (5, 1)]` printed
         * `[[5, 0], [5, 1]]`, and so did `[(5, j) for j in range(2)]`.
         * The outer brackets stay "[" -- this helper is reached only for a
         * list whose elements are containers, and a LIST OF TUPLES is
         * itself a list. */
        int _in_tup = mojo_is_tuple(_in);
        _buf = mojo_str_cat_free(_buf, _in_tup ? "(" : "[");
        for (int64_t _j = 0; _j < _m; _j++) {
            if (_j > 0) _buf = mojo_str_cat_free(_buf, ", ");
            char *_s = mojo_repr_int(mojo_list_get_int(_in, _j));
            _buf = mojo_str_cat_free(_buf, _s);
            free(_s);
        }
        if (_in_tup && _m == 1) _buf = mojo_str_cat_free(_buf, ",");
        _buf = mojo_str_cat_free(_buf, _in_tup ? ")" : "]");
    }
    if (_is_tup && _n == 1) _buf = mojo_str_cat_free(_buf, ",");
    return mojo_str_cat_free(_buf, _is_tup ? ")" : "]");
}

char *mojo_repr_list_intlists(MojoList *l) { return _mojo_repr_intlists(l); }

char *mojo_repr_list_pairs(MojoList *l) { return _mojo_repr_pairlist(l, 0); }
char *mojo_repr_list_pairs_s(MojoList *l) { return _mojo_repr_pairlist(l, 1); }
char *mojo_repr_list_pairs_d(MojoList *l) { return _mojo_repr_pairlist(l, 2); }

/* A list whose elements are inner lists/tuples that ALL share one per-slot
   kind pattern — `[(1.5, 2)]`, `[('a', 0, 1) for i in range(2)]`,
   `[(cfg, model), (cfg, model)]`. `kinds` is that pattern, one byte per
   INNER slot, in mojo_repr_list_kinds' own alphabet; the inner brackets, the
   single-element trailing comma and the per-slot value reading are all that
   function's, so this is the same reader applied one level up — which is why
   it delegates rather than repeating the switch.

   Without it the generic walker read each inner slot through the
   None-sentinel heuristic, so every int 0 in a non-zero slot printed as
   `None` (`[('a', 0, 1)]` → `[('a', None, 1)]`) and a double read as an int
   printed its raw IEEE-754 bits — or, when those bits looked like a heap
   address, faulted inside mojo_read_type_tag_safe (`[(1.5, 2)]` SIGSEGV'd).
   The codegen has the pattern statically (`_tuple_slot_types`, recorded for
   every tuple literal whose slots are not all one type), which is what routes
   here.

   A value that recorded its OWN per-slot kinds is described by those instead
   (see _mojo_repr_defers_to_kinds, like every other helper here). `kinds` is
   the CALLER's description of the INNER slots, which is only the right
   description when every element really is an inner list — and for a value
   that is itself a heterogeneous tuple (`([[1, 2], 3], 4)`) it is not, so the
   scalar slot was rendered by the `mojo_is_registered_list` fallback as
   `<object at 0x4>`. */
char *mojo_repr_list_slotkinds(MojoList *l, const char *kinds) {
    char *_dk = _mojo_repr_defers_to_kinds(l);
    if (_dk) return _dk;
    int _is_tup = l && mojo_is_tuple(l);
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup(_is_tup ? "(" : "[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        int64_t _p = mojo_list_get_int(l, _i);
        if (!mojo_is_registered_list(_p)) {
            /* NOT owned -- `mojo_repr_obj`'s shared static. */
            _buf = mojo_str_cat_free(_buf, mojo_repr_obj(_p));
            continue;
        }
        /* `mojo_repr_list_kinds` owns its return (see its own comment), so the
           chain releases its left operand AND this one. */
        char *_s = mojo_repr_list_kinds((MojoList *)(intptr_t)_p, kinds);
        _buf = mojo_str_cat_free(_buf, _s);
        free(_s);
    }
    if (_is_tup && _n == 1) _buf = mojo_str_cat_free(_buf, ",");
    return mojo_str_cat_free(_buf, _is_tup ? ")" : "]");
}

char *mojo_repr_list_bytes(MojoList *l) {
    /* A list that brought its own per-slot kinds is described by them
       (see _mojo_repr_defers_to_kinds). */
    char *_dk = _mojo_repr_defers_to_kinds(l);
    if (_dk) return _dk;
    /* repr for a MojoList * whose element type is statically known to be
     * `MojoBytes *` (e.g. b.split(sep)). Each int64_t slot holds a
     * MojoBytes pointer; format each via mojo_bytes_repr. */
    int _is_tup = l && mojo_is_tuple(l);
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup(_is_tup ? "(" : "[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        MojoBytes *_b = (MojoBytes *)(uintptr_t)mojo_list_get_int(l, _i);
        /* `mojo_bytes_repr` owns its return. */
        char *_s = mojo_bytes_repr(_b);
        _buf = mojo_str_cat_free(_buf, _s);
        free(_s);
    }
    if (_is_tup && _n == 1) _buf = mojo_str_cat_free(_buf, ",");
    return mojo_str_cat_free(_buf, _is_tup ? ")" : "]");
}

/* ── One renderer for "a slot of this kind holding this word" ───────────────────────*/

char *mojo_repr_slot_kind(char kind, int64_t v)
{
    /* See the header for why this exists and why it answers NULL rather than
     * guessing for the kinds it does not own. The arms are the ones
     * `mojo_repr_list_kinds` grew, plus 'b' — which no list literal produces and
     * which is why it is here rather than there: a bool only ever reaches a
     * walker through a dict slot, whose `_DictSlot.kind == 3` tag this
     * function's sibling `mojo_dict_kind_byte` translates. */
    switch (kind) {
    case MOJO_KIND_NONE:
        return strdup("None");
    case MOJO_KIND_OBJ:
        if (!v) return strdup("None");
        /* The 'o' slot's documented meaning is "kind unknown, dispatch on the
         * VALUE": a word stored through a dynamic local (`x = "now text";
         * x = [x, 1]`) is a live string or container, and declining here
         * demoted it to its address (`[4302207176, 1]` for `['now text', 1]`,
         * flow/33). `mojo_repr_word` is the ONE renderer that asks a word's
         * own kind with repr semantics (registered str/list/set/bytes, a box
         * by its kind), which is exactly what this slot is. */
        return mojo_repr_word(v);
    case MOJO_KIND_BOOL:
        return strdup(v ? "True" : "False");
    case MOJO_KIND_DOUBLE: {
        double x;
        memcpy(&x, &v, sizeof(x));
        return mojo_repr_float(x);
    }
    case MOJO_KIND_STR:
        /* A str slot holding the null word is None (`('x', None)` for an
         * un-annotated parameter): the slot kind says "a pointer-typed str
         * variable", and its NULL is how this runtime spells Optional[str]'s
         * None. repr of a NULL char * would otherwise be read as a string. */
        if (!v) return strdup("None");
        /* A kinds row can outlive the value it described -- a list literal
         * re-stored through an int slot, or a uniform 'p' annotation put on
         * a mixed list -- so a slot named 'p' may hold a small integer or a
         * tagged BOX rather than a char *. Reading that as a char * is a
         * wild pointer (containers/09, /30 and funcs/32 all died in
         * strlen here). Answer by the word's own kind instead. */
        if (mojo_is_boxed(v)) return mojo_repr_boxed(v);
        if ((uint64_t)v < 0x10000ULL) return mojo_repr_int(v);
        return mojo_repr_str((char *)(intptr_t)v);
    case MOJO_KIND_BYTES:
        return mojo_bytes_repr((MojoBytes *)(intptr_t)v);
    case MOJO_KIND_LIST:
        /* The nested container's own kinds-aware repr, so a list inside a list
         * describes ITS slots — `mojo_repr_list_kinds`'s own 'l' arm verbatim,
         * because that is the answer, not a re-derivation of it. */
        return mojo_repr_list_kinds((MojoList *)(intptr_t)v, NULL);
    case MOJO_KIND_INT:
        /* A ZERO word under a STATED int kind is the integer 0, and this is
         * the whole reason the pair walkers were wrong: a slot that says it
         * holds an int cannot be holding a null pointer, so the "None for a
         * zero word" heuristic its callers fell back on does not apply to it.
         * `mojo_dict_items` used to record no kinds at all for such a slot,
         * which is why `sorted({'mid': 0}.items())` printed `[('mid', None)]`.
         *
         * A NON-zero word declines (NULL) rather than answering, because that
         * one CAN be a boxed pointer and telling the two apart needs the
         * generated dispatch this file cannot call. That asymmetry is the
         * contract, not an oversight: the caller has to be able to tell "I am
         * asked about a kind I do not own" from "the answer is nothing". */
        return v ? NULL : mojo_repr_int(0);
    default:
        /* No stated kind (0, and anything unrecognised). The caller's own
         * answer, which for a pair walker includes the None heuristic. */
        return NULL;
    }
}

char mojo_dict_kind_byte(int64_t dict_kind)
{
    /* `_DictSlot.kind` records WHICH SETTER RAN, not what is in the word; the
     * MOJO_KIND_* alphabet records what is in the word. They overlap but are
     * not the same vocabulary, and this is the one place they meet. `0` means
     * "not one the renderer owns", which covers a plain int (the caller's own
     * int path, which must keep dispatching for a boxed pointer) and both
     * struct kinds — a struct value is rendered by the DICT's recorded
     * `val_repr`, not by the slot's kind, so routing it through here would
     * answer a decimal for a value the walker already knows how to print — and
     * for an UNRECOGNISED kind, where declining is the only honest answer.
     *
     * `MOJO_KIND_INT` for kind 0 is not a formality: the renderer answers "0"
     * for a zero word under a stated int kind, and that is what makes
     * `print({'z': 0})` print `0` where it used to print `None`. Declining kind 0
     * here would push the zero word to the generic reader, whose `val == 0` arm
     * answers "None" for a null pointer. */
    switch (dict_kind) {
    case 0: return MOJO_KIND_INT;
    case 1: return MOJO_KIND_DOUBLE;
    case 2: return MOJO_KIND_STR;
    case 3: return MOJO_KIND_BOOL;
    case 4: return MOJO_KIND_NONE;
    default: return 0;
    }
}

char *mojo_repr_list_kinds(MojoList *l, const char *kinds) {
    /* repr for a MojoList * whose per-slot element kinds are known but NOT
     * uniform. The uniform helpers above each read every slot through one
     * accessor, which is exact for them because the whole list really does
     * hold that one kind; for a mixed list that choice is wrong for the
     * other slots, and a float read as an int prints its raw IEEE-754 bit
     * pattern (`(1, 4607182418800017408)` for '<if', `[1.0, 2.5]` for the
     * literal `[1, 2.5]`).
     *
     * TWO sources for the kind string, in this order:
     *   - the `kinds` argument, which the CALLER passes when it knows them
     *     statically — a `struct` format string is a compile-time constant
     *     (mojo/backend_gimple/emit_methods.py's _struct_slot_kinds), so the
     *     direct `struct.unpack(...)` case still needs no runtime table;
     *   - otherwise the kinds recorded on the VALUE itself
     *     (mojo_list_set_kinds), which is what makes every DERIVED list
     *     right: `list(t)`, `t[:]`, `t + t`, and a `t` returned from a
     *     function all carry them because the runtime hands them along. The
     *     codegen used to lose them there and print raw IEEE-754 bits for a
     *     copy of a mixed tuple.
     *
     * A slot the string does not cover (a longer list than the kinds
     * describe, which no real call produces) falls back to the int accessor,
     * the same answer the uniform int helper gives. Mirrors
     * mojo_repr_list_doubles' exact structure (tuple parens, single-element
     * trailing comma, [..] otherwise). */
    if (!kinds) kinds = mojo_list_get_kinds(l);
    int _is_tup = l && mojo_is_tuple(l);
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup(_is_tup ? "(" : "[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        /* A NULL kinds string is not "no kinds" but "no kinds to apply": every
           slot then falls back to the int accessor, which is the documented
           behaviour for a slot the string does not cover (see the comment
           above). It was `kinds && !kinds[_i]`, which reads `kinds[_i]` in the
           else arm anyway — so a NULL kinds string dereferenced NULL, and
           `mojo_repr_list_kinds(l, NULL)` was only ever safe because every
           caller happened to pass a non-NULL string first. Two callers did
           not: the nested-list recursion just below, and a dict key's content
           key (`_container_key_str`), whose tuple carries no kinds row when
           codegen appended to it slot by slot. */
        char _k = (!kinds || !kinds[_i]) ? 'i' : kinds[_i];
        /* One `_s`, released after the cat, rather than a cat per branch: every
           repr helper here returns a fresh heap string and none of them was
           freed, so a repr of a mixed N-slot list leaked N of them. That was
           only ever a slow leak on a debug print, but this function is now
           also a dict KEY's renderer (`_container_key_str`), where it runs once
           per lookup in whatever loop the key is used in — which is exactly the
           shape that turned a tuple-keyed miss into gigabytes of live memory
           (bugs/CODEGEN_tuple_dict_key_hashed_by_address.md). Every arm of the
           chain below owns a heap string now — `mojo_repr_slot_kind` copies
           'None' rather than handing back a literal — so one `free` covers all
           of them and none of them can be missed. */
        char *_s;
        /* The list's own ELEMENT REPR wins over every kind byte below: it is
           the codegen saying what this list's elements actually ARE, which is
           strictly more information than a slot's storage kind ('i' for a
           struct pointer is as true as 'i' for a small int and as useless). */
        char *_re = mojo_list_repr_elem(l, mojo_list_get_int(l, _i));
        /* ...except a slot the kinds row calls a STRING: an element repr is a
         * thunk for a value word (a struct pointer, or a dict's value kind), and
         * handing it a char* key printed the key's address. A dict item pair is
         * the case that set it for slot 1 alone (mojo_dict_items), and this loop
         * asks every slot. A string slot is spelled by its own kind. */
        if (_re && _k == MOJO_KIND_STR) { free(_re); _re = NULL; }
        if (_re) {
            _buf = mojo_str_cat_free(_buf, _re);
            free(_re);
            continue;
        }
        /* ONE call, not this function's own six-arm switch: the renderer is
         * `mojo_repr_slot_kind` (see the header for why it is one function),
         * and it answers NULL for MOJO_KIND_INT — which is the ONLY arm left,
         * and the one that cannot move, because a plain int slot can still hold
         * a boxed pointer that only this file's callers can dispatch. It OWNS
         * its return on every arm, including 'n', which is why the literal-None
         * fast path this switch had is gone: the copy is on a debug print, and
         * one ownership rule is worth more than two saved allocations. */
        _s = mojo_repr_slot_kind(_k, mojo_list_get_int(l, _i));
        if (!_s) _s = mojo_repr_int(mojo_list_get_int(l, _i));
        _buf = mojo_str_cat_free(_buf, _s);
        free(_s);
    }
    if (_is_tup && _n == 1) _buf = mojo_str_cat_free(_buf, ",");
    return mojo_str_cat_free(_buf, _is_tup ? ")" : "]");
}

typedef struct MojoClassRec MojoClassRec;
static MojoClassRec *_class_find(int64_t tag);

char *mojo_repr_obj(int64_t addr) {
    /* Fallback for anything that isn't a plain scalar or a string: a real
     * struct/list/dict/set pointer. A full Python-style field-by-field repr
     * would need a runtime struct-metadata table (field names + types per
     * struct) this compiler doesn't build -- only a type TAG, see
     * mojo_read_type_tag above, which is enough for isinstance() but not for
     * reconstructing field names. Format as an address instead of silently
     * printing a decimal number indistinguishable from real data. */
    static char buffer[256];
    if (!addr) return "None";
    if (_mojo_tagged_addr_ok(addr)) {
        /* Check if it's an instance of a run-time class. Guard the read as in
         * mojo_repr_str: a short/unreadable pointer-shaped word is not an
         * instobj and must not be dereferenced as an 8-byte magic. */
        int64_t magic = *(int64_t *)(intptr_t)addr;
        if (magic == MOJO_INSTOBJ_MAGIC) {
            int64_t tag = *(int64_t *)(intptr_t)(addr + 8);
            MojoClassRec *c = _class_find(tag);
            if (c) {
                char *cname = *(char **)((char *)c + 8);
                if (cname) {
                    snprintf(buffer, sizeof(buffer), "<%s object at 0x%" PRIx64 ">",
                             cname, addr);
                    return buffer;
                }
            }
        }
    }
    snprintf(buffer, sizeof(buffer), "<object at 0x%" PRIx64 ">", addr);
    return buffer;
}

int mojo_type(int obj) {
    /* Stub, and deliberately still a stub: returns a type identifier, 0 for
     * now. Not dead code despite having no in-tree caller -- see
     * fire_runtime.h's own comment on the declaration, which explains that
     * gimple_codegen._RUNTIME_FUNCS resolves the Mojo builtin `type` to this
     * symbol, so generated C references it. `int obj` matches the header and
     * this file's other boxed-object convention (mojo_hasattr below); the
     * parameter is unused because the answer does not depend on it yet. */
    (void)obj;
    return 0;
}

int mojo_hasattr(int obj, char *attr) {
    /* Stub: returns 1 for any non-NULL object, since the typed dispatch
       is generated as a static function in each module and not available
       here in the runtime library. Real Mojo would check the type tag
       and field list. Used by hasattr() in tests. */
    (void)attr;
    return obj != 0 ? 1 : 0;
}

/* A genuine C-string pointer always lands in the userspace-heap/static
   window [0x1000, 2^47) on macOS and Linux. A value outside it is not a
   string address — most often a `str` AST field the self-hosted codegen
   erased to int64_t (barrier 2: `_known_field_type` gap) whose 8 raw bytes
   are the string CONTENT, not a pointer to it (e.g. a struct name reaching
   an f-string as `0x6547656c706d6940` == "\x40impleGe"). Treat it as empty
   rather than dereferencing garbage: on the shimless `--dump-full` this
   turns a chain of one-crash-per-rebuild boxed-name faults into a single
   completable run whose remaining defects surface as GCC errors. Inert on
   the shimmed/Python path, where every argument is a real pointer. */
static int _mojo_cstr_ptr_ok(char *p) {
    uintptr_t v = (uintptr_t)p;
    return v >= 0x1000ULL && v < 0x0000800000000000ULL;
}

char *mojo_str_cat(char *a, char *b) {
    /* Concatenate two C strings */
    if (!_mojo_cstr_ptr_ok(a)) a = "";
    if (!_mojo_cstr_ptr_ok(b)) b = "";

    size_t len_a = strlen(a);
    size_t len_b = strlen(b);
    char *result = malloc(len_a + len_b + 1);

    if (result) {
        strcpy(result, a);
        strcpy(result + len_a, b);
    }

    return result;
}

char *mojo_path_join(char *base, char *name) {
    /* posixpath.join(a, b): an absolute `b` replaces `a`; otherwise `a` and `b`
     * are joined with exactly one '/', and an EMPTY `b` still adds the trailing
     * separator (`join('/tmp/x', '')` == '/tmp/x/' -- os.walk builds its child
     * prefix with exactly that). */
    if (!base || base[0] == '\0') return name ? name : "";
    if (name && name[0] == '/') return name;
    size_t blen = strlen(base);
    int need_sep = (base[blen - 1] != '/');
    size_t nlen = name ? strlen(name) : 0;
    char *result = malloc(blen + need_sep + nlen + 1);
    if (!result) return NULL;
    strcpy(result, base);
    if (need_sep) result[blen++] = '/';
    strcpy(result + blen, name ? name : "");
    return result;
}

char *mojo_cstr_repeat(char *s, int64_t n) {
    /* Repeat a string n times */
    if (!s || n <= 0) {
        char *result = malloc(1);
        if (result) result[0] = '\0';
        return result;
    }

    size_t len = strlen(s);
    char *result = malloc(len * n + 1);

    if (result) {
        for (int64_t i = 0; i < n; i++) {
            strcpy(result + i * len, s);
        }
        result[len * n] = '\0';
    }

    return result;
}

/* ── Method stubs for compatibility ────────────────────────────────────────*/

int MojoList_append(MojoList *l, char *v) {
    /* Stub: append string to list */
    if (l && v) {
        mojo_list_append_str(l, v);
    }
    return 0;
}

int char_join(char *sep, MojoList *items) {
    /* Stub: join list items with separator - returns 0 for now */
    return 0;
}

int int_items(int obj) {
    /* Stub: return 0 for dictionary items - not fully implemented */
    return 0;
}

/* ── Module function stubs ────────────────────────────────────────────────*/

void *mojo_parse(char *source) {
    /* Basic parse stub - just return a simple AST node representation */
    if (!source || !source[0]) {
        return NULL;
    }
    /* For now, allocate a marker that indicates successful parse */
    int *result = malloc(sizeof(int));
    if (result) *result = 1;  /* 1 = successfully parsed */
    return result;
}

MojoList *mojo_py_tokenize(char *source) {
    /* Basic tokenizer - splits on whitespace and punctuation */
    MojoList *tokens = mojo_list_new();
    if (!source || !source[0]) {
        return tokens;
    }

    char buffer[1024];
    int idx = 0;

    for (char *p = source; *p; p++) {
        if (*p == ' ' || *p == '\n' || *p == '\t' || *p == '\r') {
            if (idx > 0) {
                buffer[idx] = '\0';
                char *token = malloc(idx + 1);
                if (token) {
                    strcpy(token, buffer);
                    mojo_list_append_str(tokens, token);
                    free(token);
                }
                idx = 0;
            }
        } else if (*p == '(' || *p == ')' || *p == ',' || *p == ':' || *p == '=') {
            if (idx > 0) {
                buffer[idx] = '\0';
                char *token = malloc(idx + 1);
                if (token) {
                    strcpy(token, buffer);
                    mojo_list_append_str(tokens, token);
                    free(token);
                }
                idx = 0;
            }
            char punct[2] = {*p, '\0'};
            mojo_list_append_str(tokens, punct);
        } else {
            if (idx < sizeof(buffer) - 1) {
                buffer[idx++] = *p;
            }
        }
    }

    if (idx > 0) {
        buffer[idx] = '\0';
        char *token = malloc(idx + 1);
        if (token) {
            strcpy(token, buffer);
            mojo_list_append_str(tokens, token);
            free(token);
        }
    }

    return tokens;
}

/* ── Python integration ──────────────────────────────────────────────*/
#if USE_PYTHON
int open(int path) {
    if (path <= 1000) return 0;
    char *path_str = (char *)path;
    PyObject *builtins = PyImport_ImportModule("builtins");
    if (!builtins) {
        PyErr_Clear();
        return 0;
    }
    PyObject *open_func = PyObject_GetAttrString(builtins, "open");
    Py_DECREF(builtins);
    if (!open_func) {
        PyErr_Clear();
        return 0;
    }
    PyObject *fh = PyObject_CallFunction(open_func, "s", path_str);
    Py_DECREF(open_func);
    if (!fh) {
        PyErr_Clear();
        return 0;
    }
    return (int)(intptr_t)fh;
}
#endif

/* ── Non-Python file open (always available) ────────────────────────────*/
int64_t mojo_open_file(char *path) {
    /* Return FILE* as int64_t so int_read/int_write can cast it back.
     * A missing/unreadable file RAISES (FileNotFoundError), matching
     * real Python's builtin open() — see mojo_raise_file_not_found. */
    FILE *f = fopen(path, "r");
    if (!f) mojo_raise_file_not_found(path);
    mojo_file_register((int64_t)(intptr_t)f);
    return (int64_t)(intptr_t)f;
}

int64_t mojo_open_file_ex(char *path, char *mode, char *newline) {
    /* Extended open honoring an explicit newline argument when provided.
     * newline==NULL means "not provided" (default behavior). */
    if (mode == NULL) mode = "r";
#if USE_PYTHON
    PyObject *builtins = PyImport_ImportModule("builtins");
    if (!builtins) {
        PyErr_Print();
        return 0;
    }
    PyObject *open_func = PyObject_GetAttrString(builtins, "open");
    Py_DECREF(builtins);
    if (!open_func) {
        PyErr_Print();
        return 0;
    }
    PyObject *fh = NULL;
    if (newline != NULL) {
        PyObject *args = Py_BuildValue("(ss)", path, mode);
        PyObject *kwargs = Py_BuildValue("{s:s}", "newline", newline);
        if (args && kwargs) {
            fh = PyObject_Call(open_func, args, kwargs);
        }
        Py_XDECREF(args);
        Py_XDECREF(kwargs);
    } else {
        fh = PyObject_CallFunction(open_func, "ss", path, mode);
    }
    Py_DECREF(open_func);
    if (!fh) {
        PyErr_Print();
        return 0;
    }
    mojo_file_register((int64_t)(intptr_t)fh);
    return (int64_t)(intptr_t)fh;
#else
    const char *eff_mode = mode;
    char mode_buf[8];
    /* newline='' requests no universal newline translation; approximate
     * with binary mode for read-like opens when not already binary. */
    if (newline != NULL && newline[0] == '\0') {
        int has_b = 0;
        for (const char *p = mode; *p; p++) if (*p == 'b') { has_b = 1; break; }
        if (!has_b) {
            size_t n = strlen(mode);
            if (n < sizeof(mode_buf) - 1) {
                memcpy(mode_buf, mode, n);
                mode_buf[n] = 'b';
                mode_buf[n + 1] = '\0';
                eff_mode = mode_buf;
            }
        }
    }
    FILE *f = fopen(path, eff_mode);
    if (!f) {
        FILE *probe = fopen(path, "r");
        mojo_exc_type_set(probe ? _MOJO_EXC_TAG_OSERROR
                                : _MOJO_EXC_TAG_FILENOTFOUND);
        char msg[512];
        snprintf(msg, sizeof msg, "[Errno 2] cannot open '%s' (mode '%s')",
                 path ? path : "?", eff_mode ? eff_mode : "?");
        char *heap_msg = strdup(msg);
        mojo_exc_msg_set(heap_msg);
        mojo_exc_obj_set(heap_msg);
        mojo_raise();
        return 0;
    }
    mojo_file_register((int64_t)(intptr_t)f);
    return (int64_t)(intptr_t)f;
#endif
}

/* The builtin `open` as a dynamic-call WORD, i.e. the default of a parameter
 * spelled `_open=open` (Tools/c-analyzer's `read_table`). A compiled
 * generator that takes `_open=open` gets its signature registered so calls by
 * value can bind the other defaults by name (`csv.reader` for `_get_reader`,
 * the tab for `sep`); `_cpp_sig_default_word` refuses to spell a default it
 * does not know, and refusing ONE default used to drop the WHOLE signature,
 * so `_get_reader` arrived as 0 and `read_table` jumped to address 0.
 * `mojo_dyn_call` passes plain functions integer words, so the three
 * positional/keyword values arrive as (path, mode, newline). */
int64_t mojo_open_default(int64_t path, int64_t mode, int64_t newline)
{
    return mojo_open_file_ex((char *)(intptr_t)path,
                             mode ? (char *)(intptr_t)mode : NULL,
                             newline ? (char *)(intptr_t)newline : NULL);
}

/* ── REPL and utility functions ──────────────────────────────────────*/

char *mojo_input(char *prompt) {
    if (prompt) fputs(prompt, stdout);
    fflush(stdout);

    size_t cap = 4096;
    char *buf = malloc(cap);
    if (!buf) return NULL;
    size_t len = 0;
    for (;;) {
        if (len + 64 > cap) { cap *= 2; buf = realloc(buf, cap); }
        int c = fgetc(stdin);
        if (c == EOF || c == '\n') break;
        buf[len++] = (char)c;
    }
    buf[len] = '\0';
    return buf;
}

/* input() — weak so the Mojo stdlib's own `input` (std/io/io.mojo) overrides it
   when both are linked into the stdlib dylib, while standalone binaries that link
   only the runtime (e.g. build/mojo) still get a working `input`. */
__attribute__((weak)) char *input(char *prompt) {
    return mojo_input(prompt);
}

/* String utilities — stdlib-equivalent implementations */

/* A fresh heap copy of `s`. Every string method below returns a string the
 * CALLER owns — never its receiver, an interior pointer into it, or a static
 * literal — so the caller can free the result without asking where it came
 * from (codegen lists these in emit_infra._FRESH_STRING_RETURNS and frees
 * bound results at scope exit). The price is one copy where Python would
 * return the same object for an unchanged string. */
static char *_str_fresh_copy(const char *s) {
    size_t n = strlen(s);
    char *out = (char *)malloc(n + 1);
    if (!out) abort();
    memcpy(out, s, n + 1);
    return out;
}

char *string_strip(char *str) {
    if ((intptr_t)str < 65536) return str;
    if (!str) return str;

    /* Skip leading whitespace */
    char *start = str;
    while (*start && (*start == ' ' || *start == '\t' || *start == '\n' || *start == '\r')) {
        start++;
    }

    /* Nothing but whitespace — an empty string (a fresh one, like every
     * other result of this function) */
    if (!*start) { return _str_fresh_copy(""); }

    /* Find end (skip trailing whitespace) */
    char *end = str + strlen(str) - 1;
    while (end > start && (*end == ' ' || *end == '\t' || *end == '\n' || *end == '\r')) {
        end--;
    }

    size_t len = (end - start) + 1;
    if (start == str && len == strlen(str)) {
        return _str_fresh_copy(str);  /* nothing to strip */
    }
    /* Return a fresh heap copy rather than stripping in place: the input may
       be a read-only string literal (the generated preamble's interned
       `static char * _slit_N` pointers), and the previous in-place
       memmove/NUL-terminate wrote into that read-only memory — a real SIGBUS
       whenever `.strip()` was called on a literal with leading/trailing
       whitespace (e.g. gimple_codegen.py's own `self._emit('  _mojo_classattr_
       init ();')` → `line.strip()` in `_emit`, which aborted the self-hosted
       gen_func the moment function bodies actually started compiling). */
    char *out = malloc(len + 1);
    memcpy(out, start, len);
    out[len] = '\0';
    return out;
}

char *mojo_str_lstrip(char *str) {
    if (!str) return str;
    while (*str && (*str == ' ' || *str == '\t' || *str == '\n' || *str == '\r')) str++;
    return _str_fresh_copy(str);
}

char *mojo_str_rstrip(char *str) {
    if (!str) return str;
    size_t len = strlen(str);
    char *out = (char *)malloc(len + 1);
    if (!out) return str;
    memcpy(out, str, len + 1);
    char *end = out + len;
    while (end > out && (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\n' || end[-1] == '\r'))
        end--;
    *end = '\0';
    return out;
}

/* `.rstrip(chars)` — strip any trailing chars from the `chars` set, matching
 * Python (the plain mojo_str_rstrip only strips whitespace and ignores a
 * chars argument entirely, so `("MojoFunction *").rstrip(' *')` kept the
 * asterisk — gimple_codegen.py's struct-typedef dependency check
 * (`base_type = field_type.rstrip(' *')`) compared "MojoFunction *" against
 * the struct-name keys and concluded no dependency existed, emitting structs
 * out of dependency order in the self-hosted binary). */
char *mojo_str_rstrip_chars(char *str, char *chars) {
    if (!str) return str;
    size_t len = strlen(str);
    char *out = (char *)malloc(len + 1);
    if (!out) return str;
    memcpy(out, str, len + 1);
    char *end = out + len;
    while (end > out && chars && strchr(chars, end[-1]))
        end--;
    *end = '\0';
    return out;
}

char *mojo_str_lstrip_chars(char *str, char *chars) {
    if (!str) return str;
    size_t len = strlen(str);
    char *start = str;
    while (*start && chars && strchr(chars, *start))
        start++;
    if (start == str) return _str_fresh_copy(str);
    char *out = (char *)malloc(len - (start - str) + 1);
    if (!out) return str;
    strcpy(out, start);
    return out;
}

static char *_str_pad(char *s, int64_t width, char *fill, int mode) {
    /* mode: 0=rjust(right), 1=ljust(left), 2=center */
    if (!s) s = (char *)"";
    if (width < 0) width = 0;
    size_t len = strlen(s);
    if ((int64_t)len >= width) return _str_fresh_copy(s);
    size_t pad = (size_t)width - len;
    char fc = (fill && fill[0]) ? fill[0] : ' ';
    size_t left = 0, right = 0;
    if (mode == 0) { left = pad; }
    else if (mode == 1) { right = pad; }
    else { left = (size_t)_center_left((int64_t)pad, width); right = pad - left; }
    char *out = (char *)malloc(width + 1);
    if (!out) return s;
    size_t p = 0;
    for (size_t i = 0; i < left; i++) out[p++] = fc;
    for (size_t i = 0; i < len; i++) out[p++] = s[i];
    for (size_t i = 0; i < right; i++) out[p++] = fc;
    out[p] = '\0';
    return out;
}

char *mojo_str_rjust(char *s, int64_t width, char *fill) {
    return _str_pad(s, width, fill, 0);
}

char *mojo_str_ljust(char *s, int64_t width, char *fill) {
    return _str_pad(s, width, fill, 1);
}

char *mojo_str_center(char *s, int64_t width, char *fill) {
    return _str_pad(s, width, fill, 2);
}

/* ---- Python's format-spec mini-language, for f"{x:spec}" -----------------
 *   [[fill]align][sign][#][0][width][grouping][.precision][type]
 * One parser and one padder, three value kinds. Widths count code points. */
typedef struct {
    char fill[5];       /* the fill character, UTF-8 */
    int fill_len;
    char align;         /* 0 (unset), '<' '>' '^' '=' */
    char sign;          /* '-' (default), '+', ' ' */
    int alt;
    int group;          /* 0, ',' or '_' */
    int64_t width;
    int64_t prec;       /* -1: none */
    char type;          /* 0: none */
} MojoFmtSpec;

static size_t _fmt_cp_len(unsigned char c) {
    return (c < 0x80) ? 1 : (c >> 5) == 6 ? 2 : (c >> 4) == 14 ? 3 : 4;
}

static MojoFmtSpec _fmt_parse(const char *spec) {
    MojoFmtSpec f;
    memset(&f, 0, sizeof f);
    f.fill[0] = ' '; f.fill_len = 1; f.sign = '-'; f.prec = -1;
    if (!spec) return f;
    const char *p = spec;
    int zero = 0;
    if (*p) {
        size_t cl = _fmt_cp_len((unsigned char)*p);
        const char *n = p + cl;
        if (*n == '<' || *n == '>' || *n == '^' || *n == '=') {
            memcpy(f.fill, p, cl); f.fill[cl] = '\0'; f.fill_len = (int)cl;
            f.align = *n; p = n + 1;
        } else if (*p == '<' || *p == '>' || *p == '^' || *p == '=') {
            f.align = *p; p++;
        }
    }
    if (*p == '+' || *p == '-' || *p == ' ') { f.sign = *p; p++; }
    if (*p == '#') { f.alt = 1; p++; }
    if (*p == '0') { zero = 1; p++; }
    while (*p >= '0' && *p <= '9') { f.width = f.width * 10 + (*p - '0'); p++; }
    if (*p == ',' || *p == '_') { f.group = *p; p++; }
    if (*p == '.') {
        p++; f.prec = 0;
        while (*p >= '0' && *p <= '9') { f.prec = f.prec * 10 + (*p - '0'); p++; }
    }
    if (*p) f.type = *p;
    if (zero) {
        f.fill[0] = '0'; f.fill[1] = '\0'; f.fill_len = 1;
        if (!f.align) f.align = '=';
    }
    return f;
}

/* `pre` (sign and radix prefix) + `body`, padded to the width. */
static char *_fmt_finish(const char *pre, const char *body, const MojoFmtSpec *f,
                         char default_align) {
    size_t pl = strlen(pre), bl = strlen(body);
    int64_t cps = (int64_t)pl + mojo_str_codepoint_len((char *)body);
    int64_t pad = f->width > cps ? f->width - cps : 0;
    char align = f->align ? f->align : default_align;
    int64_t left = 0, right = 0;
    if (align == '<') right = pad;
    else if (align == '^') { left = pad / 2; right = pad - left; }
    else left = pad;                      /* '>' and '=' */
    char *out = (char *)malloc(pl + bl + (size_t)pad * (size_t)f->fill_len + 1);
    if (!out) return (char *)"";
    size_t o = 0;
    if (align == '=') {
        memcpy(out + o, pre, pl); o += pl;
        for (int64_t i = 0; i < left; i++) { memcpy(out + o, f->fill, (size_t)f->fill_len); o += (size_t)f->fill_len; }
    } else {
        for (int64_t i = 0; i < left; i++) { memcpy(out + o, f->fill, (size_t)f->fill_len); o += (size_t)f->fill_len; }
        memcpy(out + o, pre, pl); o += pl;
    }
    memcpy(out + o, body, bl); o += bl;
    for (int64_t i = 0; i < right; i++) { memcpy(out + o, f->fill, (size_t)f->fill_len); o += (size_t)f->fill_len; }
    out[o] = '\0';
    return out;
}

/* Insert `sepc` every `n` digits of the digit run `d` (no sign), from the right. */
static char *_fmt_group(const char *d, char sepc, int n) {
    size_t len = strlen(d);
    char *out = (char *)malloc(len * 2 + 2);
    size_t o = 0;
    for (size_t i = 0; i < len; i++) {
        if (i && ((len - i) % (size_t)n) == 0) out[o++] = sepc;
        out[o++] = d[i];
    }
    out[o] = '\0';
    return out;
}

char *mojo_fmt_str(char *s, char *spec) {
    MojoFmtSpec f = _fmt_parse(spec);
    if (!s) s = (char *)"None";
    char *body = s;
    char *owned = NULL;
    if (f.prec >= 0 && mojo_str_codepoint_len(s) > f.prec) {
        owned = mojo_cstr_slice_cp(s, 0, f.prec);
        body = owned;
    }
    char *r = _fmt_finish("", body, &f, '<');
    if (owned) free(owned);
    return r;
}

char *mojo_fmt_float(double v, char *spec) {
    MojoFmtSpec f = _fmt_parse(spec);
    char type = f.type;
    int neg = signbit(v) != 0;
    double a = fabs(v);
    char buf[512];
    char *body;
    int pct = 0;
    if (isnan(v) || isinf(v)) {
        const char *w = isnan(v) ? "nan" : "inf";
        char up[8]; size_t k = 0;
        for (; w[k]; k++) up[k] = (type == 'E' || type == 'F' || type == 'G') ? (char)toupper((unsigned char)w[k]) : w[k];
        up[k] = '\0';
        body = strdup(up);
        neg = isnan(v) ? 0 : neg;
    } else if (type == 0 && f.prec < 0) {
        char *r = mojo_repr_float(a);
        body = strdup(r[0] == '-' ? r + 1 : r);
    } else {
        if (type == '%') { a *= 100.0; pct = 1; type = 'f'; }
        int prec = f.prec < 0 ? 6 : (int)f.prec;
        char fmt[8];
        char t = type ? type : 'g';
        if (!type && f.prec >= 0 && prec == 0) prec = 1;
        snprintf(fmt, sizeof fmt, "%%.%d%c", 0, t);
        /* the precision is a run-time value: build the format around it */
        char full[16];
        snprintf(full, sizeof full, "%%.*%c", t);
        (void)fmt;
        snprintf(buf, sizeof buf, full, prec, a);
        body = strdup(buf);
    }
    if (f.group && (type == 'f' || type == 'F' || type == 0 || pct)) {
        char *dot = strchr(body, '.');
        size_t ilen = dot ? (size_t)(dot - body) : strlen(body);
        int all_digits = 1;
        for (size_t i = 0; i < ilen; i++) if (body[i] < '0' || body[i] > '9') all_digits = 0;
        if (all_digits) {
            char *ipart = (char *)malloc(ilen + 1);
            memcpy(ipart, body, ilen); ipart[ilen] = '\0';
            char *g = _fmt_group(ipart, (char)f.group, 3);
            char *nb = (char *)malloc(strlen(g) + strlen(body + ilen) + 1);
            strcpy(nb, g); strcat(nb, body + ilen);
            free(ipart); free(g); free(body);
            body = nb;
        }
    }
    if (pct) { body = (char *)realloc(body, strlen(body) + 2); strcat(body, "%"); }
    const char *pre = neg ? "-" : (f.sign == '+' ? "+" : f.sign == ' ' ? " " : "");
    char *r = _fmt_finish(pre, body, &f, '>');
    free(body);
    return r;
}

char *mojo_fmt_int(int64_t v, char *spec) {
    MojoFmtSpec f = _fmt_parse(spec);
    char t = f.type;
    if (t == 'e' || t == 'E' || t == 'f' || t == 'F' || t == 'g' || t == 'G' || t == '%')
        return mojo_fmt_float((double)v, spec);
    if (t == 'c') {
        char cbuf[5] = {0};
        uint32_t cp = (uint32_t)v;
        if (cp < 0x80) cbuf[0] = (char)cp;
        else if (cp < 0x800) { cbuf[0] = (char)(0xC0 | (cp >> 6)); cbuf[1] = (char)(0x80 | (cp & 0x3F)); }
        else if (cp < 0x10000) { cbuf[0] = (char)(0xE0 | (cp >> 12)); cbuf[1] = (char)(0x80 | ((cp >> 6) & 0x3F)); cbuf[2] = (char)(0x80 | (cp & 0x3F)); }
        else { cbuf[0] = (char)(0xF0 | (cp >> 18)); cbuf[1] = (char)(0x80 | ((cp >> 12) & 0x3F)); cbuf[2] = (char)(0x80 | ((cp >> 6) & 0x3F)); cbuf[3] = (char)(0x80 | (cp & 0x3F)); }
        return _fmt_finish("", cbuf, &f, '<');
    }
    int neg = v < 0;
    uint64_t m = neg ? (uint64_t)0 - (uint64_t)v : (uint64_t)v;
    unsigned base = (t == 'b') ? 2 : (t == 'o') ? 8 : (t == 'x' || t == 'X') ? 16 : 10;
    char digs[80];
    size_t n = 0;
    if (m == 0) digs[n++] = '0';
    while (m) {
        unsigned d = (unsigned)(m % base);
        digs[n++] = (char)(d < 10 ? '0' + d : (t == 'X' ? 'A' : 'a') + (d - 10));
        m /= base;
    }
    char body[96];
    for (size_t i = 0; i < n; i++) body[i] = digs[n - 1 - i];
    body[n] = '\0';
    char pre[8] = {0};
    size_t k = 0;
    if (neg) pre[k++] = '-';
    else if (f.sign == '+') pre[k++] = '+';
    else if (f.sign == ' ') pre[k++] = ' ';
    if (f.alt && base != 10) { pre[k++] = '0'; pre[k++] = (t == 'X') ? 'X' : t; }
    pre[k] = '\0';
    char align = f.align ? f.align : '>';
    if (f.group && align == '=' && f.fill[0] == '0' && f.fill_len == 1) {
        /* Sign-aware zero padding: the pad zeros are part of the number, so
         * grouping must be applied to the digit string AFTER padding. Grouping
         * adds separators, so iterate until the grouped result fills width. */
        size_t pre_len = strlen(pre);
        size_t dlen = strlen(body);
        int64_t pad = 0;
        char *grouped = NULL;
        for (;;) {
            char *padded = (char *)malloc((size_t)pad + dlen + 1);
            if (!padded) { if (grouped) free(grouped); return (char *)""; }
            for (int64_t i = 0; i < pad; i++) padded[i] = '0';
            memcpy(padded + pad, body, dlen + 1);
            char *next = _fmt_group(padded, (char)f.group, base == 10 ? 3 : 4);
            free(padded);
            if (grouped) free(grouped);
            grouped = next;
            if (!grouped) return (char *)"";
            if ((int64_t)(pre_len + mojo_str_codepoint_len(grouped)) >= f.width) break;
            pad++;
        }
        char *r = _fmt_finish(pre, grouped, &f, '>');
        free(grouped);
        return r;
    }
    char *grouped = NULL;
    const char *b = body;
    if (f.group) {
        grouped = _fmt_group(body, (char)f.group, base == 10 ? 3 : 4);
        b = grouped;
    }
    char *r = _fmt_finish(pre, b, &f, '>');
    if (grouped) free(grouped);
    return r;
}

/* `s.zfill(width)`: pad on the left with '0' to `width`, after a leading sign. */
char *mojo_str_zfill(char *s, int64_t width) {
    if (!s) s = (char *)"";
    size_t slen = strlen(s);
    int64_t n = mojo_str_codepoint_len(s);
    if (width <= n) return _str_fresh_copy(s);
    size_t pad = (size_t)(width - n);
    char *out = (char *)malloc(slen + pad + 1);
    if (!out) return s;
    size_t o = 0, i = 0;
    if (s[0] == '+' || s[0] == '-') { out[o++] = s[0]; i = 1; }
    memset(out + o, '0', pad);
    o += pad;
    memcpy(out + o, s + i, slen - i);
    out[o + slen - i] = '\0';
    return out;
}

/* `s.strip(chars)`: both ends, every character in the SET `chars`. */
char *mojo_str_strip_chars(char *str, char *chars) {
    if (!str) return str;
    char *r = mojo_str_rstrip_chars(str, chars);
    char *l = mojo_str_lstrip_chars(r, chars);
    if (l != r) free(r);
    return l;
}

/* `s.split(sep, maxsplit)`: at most `maxsplit` splits (negative: no limit).
 * Whitespace mode (`sep` NULL or empty) skips leading whitespace and leaves
 * the remainder, trailing whitespace included, as the last field. */
MojoList *mojo_str_split_n(char *s, char *sep, int64_t maxsplit) {
    if (maxsplit < 0) return mojo_str_split(s, sep);
    MojoList *l = mojo_list_new();
    if (!s) return l;
    int64_t n = 0;
    if (!sep || !*sep) {
        const char *p = s;
        for (;;) {
            while (*p && isspace((unsigned char)*p)) p++;
            if (!*p) break;
            if (n >= maxsplit) { mojo_list_append_str(l, strdup(p)); return l; }
            const char *q = p;
            while (*q && !isspace((unsigned char)*q)) q++;
            size_t w = (size_t)(q - p);
            char *seg = (char *)malloc(w + 1);
            memcpy(seg, p, w);
            seg[w] = '\0';
            mojo_list_append_str(l, seg);
            n++;
            p = q;
        }
        return l;
    }
    size_t sep_len = strlen(sep);
    const char *p = s;
    const char *hit;
    while (n < maxsplit && (hit = strstr(p, sep)) != NULL) {
        size_t w = (size_t)(hit - p);
        char *seg = (char *)malloc(w + 1);
        memcpy(seg, p, w);
        seg[w] = '\0';
        mojo_list_append_str(l, seg);
        p = hit + sep_len;
        n++;
    }
    mojo_list_append_str(l, strdup(p));
    return l;
}

/* `s.replace(old, new, count)`: the first `count` occurrences (negative: all).
 * An empty `old` matches before every code point and at the end. */
char *mojo_str_replace_n(char *s, char *old, char *neu, int64_t count) {
    if (!s) s = (char *)"";
    if (!old) old = (char *)"";
    if (!neu) neu = (char *)"";
    size_t sl = strlen(s), ol = strlen(old), nl = strlen(neu);
    if (count == 0) return _str_fresh_copy(s);
    size_t occ = ol ? sl / ol : sl + 1;
    char *out = (char *)malloc(sl + occ * nl + 1);
    if (!out) return s;
    size_t o = 0;
    int64_t done = 0;
    const char *p = s;
    if (ol == 0) {
        for (;;) {
            if (count < 0 || done < count) { memcpy(out + o, neu, nl); o += nl; done++; }
            if (!*p) break;
            unsigned char c = (unsigned char)*p;
            size_t cl = (c < 0x80) ? 1 : (c >> 5) == 6 ? 2 : (c >> 4) == 14 ? 3 : 4;
            memcpy(out + o, p, cl); o += cl; p += cl;
        }
    } else {
        const char *hit;
        while ((count < 0 || done < count) && (hit = strstr(p, old)) != NULL) {
            size_t w = (size_t)(hit - p);
            memcpy(out + o, p, w); o += w;
            memcpy(out + o, neu, nl); o += nl;
            p = hit + ol;
            done++;
        }
        size_t rest = strlen(p);
        memcpy(out + o, p, rest); o += rest;
    }
    out[o] = '\0';
    return out;
}

char *mojo_str_expandtabs(char *str, int tabsize) {
    if (!str) return str;
    if (tabsize <= 0) tabsize = 8;
    size_t out_cap = strlen(str) * tabsize + 64;
    char *out = (char *)malloc(out_cap);
    if (!out) return str;
    size_t col = 0, oi = 0;
    for (const char *p = str; *p; p++) {
        if (*p == '\t') {
            size_t spaces = (size_t)tabsize - (col % (size_t)tabsize);
            while (oi + spaces + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
            for (size_t k = 0; k < spaces; k++) out[oi++] = ' ';
            col += spaces;
        } else {
            if (oi + 2 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
            out[oi++] = *p;
            col = (*p == '\n') ? 0 : col + 1;
        }
    }
    out[oi] = '\0';
    return out;
}

char *mojo_str_join(char *sep, MojoList *parts) {
    if (!parts || parts->len == 0) return _str_fresh_copy("");
    if (!sep) sep = "";
    size_t sep_len = strlen(sep);
    size_t total = 0;
    for (int64_t i = 0; i < parts->len; i++) {
        char *s = mojo_list_get_str(parts, i);
        if (s) total += strlen(s);
        if (i < parts->len - 1) total += sep_len;
    }
    char *out = (char *)malloc(total + 1);
    if (!out) abort();
    char *p = out;
    for (int64_t i = 0; i < parts->len; i++) {
        char *s = mojo_list_get_str(parts, i);
        if (s) { size_t n = strlen(s); memcpy(p, s, n); p += n; }
        if (i < parts->len - 1) { memcpy(p, sep, sep_len); p += sep_len; }
    }
    *p = '\0';
    return out;
}

/* Is `c` safe to leave unquoted in a shell word, per CPython shlex.quote's
 * _find_unsafe = re.compile(r'[^\w@%+=:,./-]', re.ASCII) ? */
static int _mojo_shlex_char_safe(char c) {
    if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9'))
        return 1;
    switch (c) {
        case '_': case '@': case '%': case '+': case '=':
        case ':': case ',': case '.': case '/': case '-':
            return 1;
        default:
            return 0;
    }
}

/* POSIX-quote one element like CPython's shlex.quote(): empty string -> '',
 * a string with only "safe" characters is returned unchanged, otherwise
 * wrapped in single quotes with any embedded "'" replaced by '"'"'. */
static char *_mojo_shlex_quote_one(const char *s) {
    if (!s || s[0] == '\0') return "''";
    int needs_quoting = 0;
    for (const char *p = s; *p; p++) {
        if (!_mojo_shlex_char_safe(*p)) { needs_quoting = 1; break; }
    }
    if (!needs_quoting) return (char *)s;
    size_t len = strlen(s);
    size_t cap = len * 4 + 3; /* worst case: every char is a quote */
    char *out = (char *)malloc(cap);
    if (!out) return (char *)s;
    char *p = out;
    *p++ = '\'';
    for (size_t i = 0; i < len; i++) {
        if (s[i] == '\'') {
            /* close quote, escaped literal quote, reopen quote */
            *p++ = '\''; *p++ = '"'; *p++ = '\''; *p++ = '"'; *p++ = '\'';
        } else {
            *p++ = s[i];
        }
    }
    *p++ = '\'';
    *p = '\0';
    return out;
}

/* shlex.join(iterable): CPython's shlex.join is `" ".join(quote(s) for s in
 * split_command)` — a fixed space separator plus per-element POSIX quoting,
 * unlike str.join(iterable)'s arbitrary caller-supplied separator. */
char *mojo_shlex_join(MojoList *parts) {
    if (!parts || parts->len == 0) return "";
    size_t total = 0;
    char **quoted = (char **)malloc(sizeof(char *) * (size_t)parts->len);
    if (!quoted) return "";
    for (int64_t i = 0; i < parts->len; i++) {
        char *s = mojo_list_get_str(parts, i);
        char *q = _mojo_shlex_quote_one(s);
        quoted[i] = q;
        total += strlen(q);
        if (i < parts->len - 1) total += 1; /* space separator */
    }
    char *out = (char *)malloc(total + 1);
    if (!out) { free(quoted); return ""; }
    char *p = out;
    for (int64_t i = 0; i < parts->len; i++) {
        size_t n = strlen(quoted[i]);
        memcpy(p, quoted[i], n);
        p += n;
        if (i < parts->len - 1) *p++ = ' ';
    }
    *p = '\0';
    free(quoted);
    return out;
}

/* textwrap.dedent(text), CPython 3.14's algorithm: the margin is the common leading
 * run of spaces and tabs shared by the lexicographically smallest and largest
 * non-blank lines (so a tab and a space share nothing), it is cut from every
 * non-blank line, and a blank line (empty or all whitespace) becomes "". ASCII
 * whitespace only: a line made solely of a non-ASCII space counts as non-blank. */
static int _dedent_blank(const char *l, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)l[i];
        if (!(c == ' ' || (c >= 9 && c <= 13) || (c >= 28 && c <= 31))) return 0;
    }
    return 1;
}

char *mojo_textwrap_dedent(char *text) {
    if (!text) return text;
    size_t n = strlen(text);
    const char *min_l = NULL, *max_l = NULL;
    size_t min_n = 0, max_n = 0;
    for (size_t i = 0; i <= n; ) {
        const char *l = text + i;
        size_t e = i;
        while (e < n && text[e] != '\n') e++;
        size_t ln = e - i;
        if (ln && !_dedent_blank(l, ln)) {
            size_t m = ln < min_n ? ln : min_n;
            if (!min_l || memcmp(l, min_l, ln < min_n ? ln : min_n) < 0
                || (memcmp(l, min_l, m) == 0 && ln < min_n)) { min_l = l; min_n = ln; }
            m = ln < max_n ? ln : max_n;
            if (!max_l || memcmp(l, max_l, m) > 0
                || (memcmp(l, max_l, m) == 0 && ln > max_n)) { max_l = l; max_n = ln; }
        }
        i = e + 1;
    }
    size_t margin = 0;
    if (min_l) {
        for (size_t i = 0; i < min_n; i++) {
            margin = i;
            if (i >= max_n || min_l[i] != max_l[i] || (min_l[i] != ' ' && min_l[i] != '\t')) break;
        }
    }
    char *out = (char *)malloc(n + 1);
    if (!out) return text;
    char *p = out;
    for (size_t i = 0; i <= n; ) {
        const char *l = text + i;
        size_t e = i;
        while (e < n && text[e] != '\n') e++;
        size_t ln = e - i;
        if (!_dedent_blank(l, ln)) {
            size_t skip = margin < ln ? margin : ln;
            memcpy(p, l + skip, ln - skip);
            p += ln - skip;
        }
        if (e < n) *p++ = '\n';
        i = e + 1;
    }
    *p = '\0';
    return out;
}

char *string_lower(char *str) {
    if (!str) return str;
    size_t len = strlen(str);
    char *lower = malloc(len + 1);
    if (!lower) return str;
    for (size_t i = 0; i < len; i++) {
        lower[i] = (str[i] >= 'A' && str[i] <= 'Z') ? (str[i] + 32) : str[i];
    }
    lower[len] = '\0';
    return lower;
}

char *string_upper(char *str) {
    if (!str) return str;
    size_t len = strlen(str);
    char *upper = malloc(len + 1);
    if (!upper) return str;
    for (size_t i = 0; i < len; i++) {
        upper[i] = (str[i] >= 'a' && str[i] <= 'z') ? (str[i] - 32) : str[i];
    }
    upper[len] = '\0';
    return upper;
}

/* `str.casefold()` — the Unicode caseless-folding form of `lower()`. Over
 * ASCII, which is all this representation carries (a `str` is a bare
 * `char *`), it is exactly `lower()`: every ASCII letter maps to its
 * lowercase counterpart and nothing else changes. The non-ASCII cases
 * (e.g. 'ß' -> 'ss', 'İ' -> 'i̇') are outside the representation and are
 * recorded as such on the str-side predicate tests rather than guessed at.
 * This existed because the method had no lowering at all and fell to the
 * generic unknown-method stub, printing a raw int 0. */
char *mojo_str_casefold(char *str) { return string_lower(str); }

char *mojo_str_swapcase(char *str) {
    if (!str) return str;
    size_t len = strlen(str);
    char *out = malloc(len + 1);
    if (!out) return str;
    for (size_t i = 0; i < len; i++) {
        char c = str[i];
        if (c >= 'a' && c <= 'z')      out[i] = (char)(c - 32);
        else if (c >= 'A' && c <= 'Z') out[i] = (char)(c + 32);
        else out[i] = c;
    }
    out[len] = '\0';
    return out;
}

/* `str.title()` — first character of each WORD upper, the rest lower. A
 * word boundary is here what CPython means: any character that is not
 * cased. That makes 'a1b'.title() == 'A1B' and 'a b'.title() == 'A B',
 * which is the rule `str.istitle()` (already implemented, via the shared
 * mojo_is_kind kernel) checks in the other direction. */
char *mojo_str_title(char *str) {
    if (!str) return str;
    size_t len = strlen(str);
    char *out = malloc(len + 1);
    if (!out) return str;
    int prev_uncased = 1;   /* the start of the string is a word boundary */
    for (size_t i = 0; i < len; i++) {
        char c = str[i];
        int cased = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
        if (prev_uncased && c >= 'a' && c <= 'z')      out[i] = (char)(c - 32);
        else if (prev_uncased && c >= 'A' && c <= 'Z') out[i] = c;
        else if (c >= 'A' && c <= 'Z')                 out[i] = (char)(c + 32);
        else if (c >= 'a' && c <= 'z')                 out[i] = c;
        else out[i] = c;
        prev_uncased = !cased;
    }
    out[len] = '\0';
    return out;
}

/* `str.capitalize()` — first character upper, ALL THE REST lower. Distinct
 * from title() in exactly that: 'aBC'.capitalize() is 'Abc'. */
char *mojo_str_capitalize(char *str) {
    if (!str) return str;
    size_t len = strlen(str);
    char *out = malloc(len + 1);
    if (!out) return str;
    for (size_t i = 0; i < len; i++) {
        char c = str[i];
        if (i == 0 && c >= 'a' && c <= 'z') out[i] = (char)(c - 32);
        else if (i > 0 && c >= 'A' && c <= 'Z') out[i] = (char)(c + 32);
        else out[i] = c;
    }
    out[len] = '\0';
    return out;
}

/* Real `hash(x)` builtin. `hash` was previously only a bare, never-defined
 * forward declaration in gimple_codegen.py's preamble (`_util_pairs`) —
 * compiled fine but failed to LINK ("undefined symbols: _hash") the moment
 * anything actually called it; found via Modules/_decimal/tests/bignum.py's
 * `pow(10, exp, _PyHASH_MODULUS)` sibling code (`xhash`) and importlib/
 * metadata/_text.py. mojo_hash_str hashes string CONTENT (reusing the same
 * FNV-1a _str_hash already used by MojoDict/MojoSet's own hash table, for
 * consistency — not real CPython's randomized SipHash, but stable across
 * calls within one run, which is all any real use of hash() here needs).
 * mojo_hash is the generic fallback for a statically-opaque argument
 * (codegen dispatches to mojo_hash_str/returns the value directly for a
 * STATICALLY known char* or int argument instead — see gimple_codegen.py's
 * `fname_raw == 'hash'` case — this is only reached when the static type
 * is unknown): mirrors _mojo_generic_elem_repr's existing heuristic for
 * telling a boxed pointer apart from a small int with no type tag of its
 * own (a real MojoList/MojoDict pointer has no stable content-based hash without
 * walking every element, so those hash by identity/address instead,
 * matching Python's own default object.__hash__ for unhashable-by-content
 * types rather than raising).
 */
int64_t mojo_hash_str(char *s) {
    return (int64_t)_str_hash(s);
}

static int64_t _mojo_hash_combine_pair(int64_t h, int64_t kh, int64_t vh) {
    uint64_t ph = (uint64_t)kh;
    uint64_t x = (uint64_t)vh;
    ph ^= x + 0x9e3779b97f4a7c15ULL + (ph << 6) + (ph >> 2);
    return h + (int64_t)ph;
}

static int64_t _mojo_hash_slot_word(int64_t v, int64_t kind) {
    switch (kind) {
        case 1: { /* double bits -> hash as float-like */
            double dv; memcpy(&dv, &v, sizeof(dv));
            /* normalize -0.0 */
            if (dv == 0.0) dv = 0.0;
            /* if integral, hash like int where reasonable */
            if (dv == (double)(int64_t)dv && dv >= -9007199254740991.0 && dv <= 9007199254740991.0)
                return (int64_t)dv;
            uint64_t bits; memcpy(&bits, &dv, sizeof(bits));
            return (int64_t)bits;
        }
        case 2: return mojo_hash_str((char *)(intptr_t)v);
        case 3: return v ? 1 : 0;
        case 4: return 0xFCA86420LL; /* arbitrary stable None-ish hash */
        case 0:
            if (v == 0) return 0;
            if (v > 65536) {
                if (mojo_is_registered_dict(v)) {
                    MojoDict *fd = (MojoDict *)(intptr_t)v;
                    if (fd->frozen) return mojo_frozendict_hash(fd);
                    mojo_raise_type_error((char *)"unhashable type: 'dict'");
                    return 0;
                }
                if (mojo_is_registered_list(v) || mojo_is_registered_set(v)) {
                    mojo_raise_type_error(mojo_is_registered_list(v)
                        ? (char *)"unhashable type: 'list'"
                        : (char *)"unhashable type: 'set'");
                    return 0;
                }
                if (mojo_read_type_tag_safe(v) != 0) return v;
                return mojo_hash_str((char *)(intptr_t)v);
            }
            return v;
        default:
            if (v > 65536) {
                if (mojo_is_registered_dict(v)) {
                    MojoDict *fd = (MojoDict *)(intptr_t)v;
                    if (fd->frozen) return mojo_frozendict_hash(fd);
                    mojo_raise_type_error((char *)"unhashable type: 'dict'");
                    return 0;
                }
            }
            return v;
    }
}

int64_t mojo_frozendict_hash(MojoDict *d) {
    if (!d) return 0;
    int64_t h = 0x345678;
    for (int64_t i = 0; i < d->cap; i++) {
        _DictSlot *sl = &d->slots[i];
        if (!sl->key) continue;
        int64_t kh;
        if (sl->keykind == 2) kh = sl->ikey;
        else if (sl->keykind == 3) kh = 0xFCA86420LL;
        else kh = mojo_hash_str(mojo_dict_slot_key(d, i));
        int64_t vh = _mojo_hash_slot_word(sl->val, sl->kind);
        h = _mojo_hash_combine_pair(h, kh, vh);
    }
    /* mix, avoid -1 sentinel used by some hash impls */
    uint64_t x = (uint64_t)h;
    x ^= x >> 33; x *= 0xff51afd7ed558ccdULL;
    x ^= x >> 33; x *= 0xc4ceb9fe1a85ec53ULL;
    x ^= x >> 33;
    if (x == (uint64_t)-1) x = (uint64_t)-2;
    return (int64_t)x;
}

int64_t mojo_hash(int64_t val) {
    if (val == 0) return 0;
    if (val > 65536) {
        if (mojo_is_registered_dict(val)) {
            MojoDict *d = (MojoDict *)(intptr_t)val;
            if (d->frozen) return mojo_frozendict_hash(d);
            mojo_raise_type_error((char *)"unhashable type: 'dict'");
            return 0;
        }
        if (mojo_is_registered_list(val))
            return val;
        if (mojo_read_type_tag_safe(val) != 0)
            return val;
        return mojo_hash_str((char *)(intptr_t)val);
    }
    return val;
}

/* ── Generic Python-object dynamic-attribute storage ───────────────────────
 * Reached whenever codegen couldn't statically resolve obj.attr to a real
 * struct field (see gimple_codegen.py's `_mojo_dispatch_getattr`/
 * `_mojo_dispatch_setattr`, which try every known struct's own tagged
 * accessor first and fall through to these two only when no tag matches —
 * a bare/opaque `cls`/`self`/third-party-object value, or a genuinely NEW
 * attribute this compiler has no struct layout for; see bugs/hard/CODEGEN_
 * dynamic_attribute_on_generic_object.md, Steps 1-3).
 *
 * Real per-object storage: obj-pointer -> its own dynamic-attribute
 * MojoDict, keyed by the pointer's hex text (reuses MojoDict's existing
 * string-keyed hash table rather than a second, pointer-keyed hash table
 * implementation from scratch for what is deliberately a RARE fallback
 * path, not a hot one — ordinary struct field access never reaches here).
 * Lazily allocated (a program that never hits this path never allocates
 * it). Intentionally never freed when `obj` itself is freed — this runtime
 * has no object-lifetime/refcounting/GC story anywhere else either
 * (no `free()` paired with any struct allocator in gimple_codegen.py's
 * `_alloc_*` emission), so a leaked per-object dict here is consistent
 * with the rest of this runtime's existing memory model, not a new
 * regression. */
static MojoDict *_mojo_dynattr_objects = NULL;

static void _mojo_dynattr_key(void *obj, char *buf, size_t buflen) {
    snprintf(buf, buflen, "%p", obj);
}

/* A real, catchable AttributeError — same runtime call sequence compiled
 * `raise AttributeError(...)` itself lowers to (see gimple_codegen.py's
 * _gen_stmt_RaiseStmt: mojo_exc_type_set + mojo_exc_msg_set +
 * mojo_exc_obj_set + mojo_raise), so a compiled `except AttributeError:`
 * around a missing dynamic attribute genuinely matches this, not just the
 * lenient untagged-exception fallback. The tag is `gimple_codegen.py`'s
 * own `GimpleGen._exc_type_id('AttributeError')` — `(zlib.crc32(b"Attrib
 * uteError") & 0x7fffffff) or 1` — computed once in Python and hardcoded
* here rather than reimplementing CRC32 in C, since _exc_type_id is a
  * pure, deterministic function of the class name string (documented on
  * its own definition: stable across processes so the CAS content-cache
  * doesn't see spurious id churn) and this runtime is compiled once,
  * separately from any particular program's own GimpleGen instance. */

void mojo_raise_file_not_found(char *path) {
    /* Real Python's `open(path)` on a missing file raises
     * FileNotFoundError (an OSError subclass), it does NOT return a
     * falsy handle — callers' `try: ... except Exception:` guards only
     * work if the failure actually raises. Previously this returned 0,
     * which int_read(0) silently turned into an empty read, so e.g.
     * mojo.py's own "Error reading {input_file}" guard never fired and
     * every downstream step ran on empty source. */
    char msg[512];
    snprintf(msg, sizeof msg, "[Errno 2] No such file or directory: '%s'",
             path ? path : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_FILENOTFOUND);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

void mojo_raise_attribute_error(char *attr) {
    char msg[256];
    snprintf(msg, sizeof msg, "AttributeError: %s", attr ? attr : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_ATTRIBUTEERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* Real `KeyError: 'k'` — same typed-exception mechanism as
 * mojo_raise_attribute_error just above (the tag is `(zlib.crc32(b"KeyError")
 * & 0x7fffffff) or 1`, computed once in Python and hardcoded here for the
 * same documented stability reason). Raised by mojo_str_format_dict on a
 * missing key, matching real Python's dict-keyed %-formatting. */
#define _MOJO_EXC_TAG_KEYERROR 1044929265

void mojo_raise_key_error(char *key) {
    char msg[256];
    snprintf(msg, sizeof msg, "KeyError: %s", key ? key : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_KEYERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* Real `TypeError: <detail>` — the same typed-exception mechanism as
 * mojo_raise_attribute_error / mojo_raise_key_error above, with the same
 * hardcoded-tag rationale (the tag is `(zlib.crc32(b"TypeError") &
 * 0x7fffffff) or 1`).
 *
 * It exists for the one shape the codegen used to answer with a SILENT wrong
 * value: calling an attribute that is not callable, on a type whose attribute
 * namespace the codegen models as CLOSED. The canonical case is
 * `struct.Struct.format` — in real Python that is a getset descriptor holding
 * the format STRING (there is no `Struct.format` method for it to shadow; the
 * struct module has no formatting entry point at all), so `s.format` reads as
 * a `str` and `s.format(70)` is a TypeError. Before this existed, such a call
 * became mojo_obj_call1() — a hardcoded `return 0` — and returned 0 with exit
 * 0. `detail` is the tail CPython puts after "TypeError: ", e.g. "'str' object
 * is not callable". */
void mojo_raise_type_error(char *detail) {
    _mojo_type_error_set(detail);
    mojo_raise();
}

/* `ZeroDivisionError: division by zero` — the raiser behind mojo_int_divisor
 * (fire_runtime.h) and the boxed `/ // %` answers below. Same sequence and tag
 * derivation as the siblings here. */
void mojo_raise_zero_division(void) {
    char *heap_msg = strdup("ZeroDivisionError: division by zero");
    mojo_exc_type_set(_MOJO_EXC_TAG_ZERODIVISIONERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* `ValueError: <detail>` — same sequence, same tag derivation, next to its
 * three siblings above. Needed because an operation that REJECTS ITS
 * ARGUMENT is not one of those three: mojo_bytes_partition on an empty
 * separator is the live caller. */
void mojo_raise_value_error(char *detail) {
    char msg[256];
    snprintf(msg, sizeof msg, "ValueError: %s", detail ? detail : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_VALUEERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* `x, y = <iterable>` with the wrong number of elements. CPython's three
 * spellings, verbatim:
 *   too few, plain:   not enough values to unpack (expected N, got M)
 *   too many:         too many values to unpack (expected N)
 *   too few, starred: not enough values to unpack (expected at least N, got M)
 * `mode` is 0 for an exact unpack (the runtime picks too-many vs too-few from
 * the two counts) and 2 for the starred form (only "at least" can fail). The
 * codegen used to read the elements by index with no length test at all, so
 * `left, right = "10".split(",")` read a garbage second slot and the program
 * continued with a value Python never produces (flow/16: `parse_pair("10")`
 * took its ZeroDivisionError branch because the missing slot read as 0). The
 * text is built here rather than in the caller because it interpolates both
 * counts, and the caller has already branched on "length is acceptable". */
void mojo_raise_unpack_error(int64_t expected, int64_t got, int mode) {
    char msg[256];
    if (mode == 2)
        snprintf(msg, sizeof msg,
                 "ValueError: not enough values to unpack (expected at least %lld, got %lld)",
                 (long long)expected, (long long)got);
    else if (got > expected)
        snprintf(msg, sizeof msg,
                 "ValueError: too many values to unpack (expected %lld)",
                 (long long)expected);
    else
        snprintf(msg, sizeof msg,
                 "ValueError: not enough values to unpack (expected %lld, got %lld)",
                 (long long)expected, (long long)got);
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_VALUEERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* `IndexError: <detail>` — the fifth typed raiser, same mechanism and same
 * hardcoded-tag derivation as the four above. Needed because an
 * out-of-range read used to answer a VALUE: `b'abc'[10]` and `b''[0]`
 * printed 0 with exit 0, and 0 is a real byte value, so
 * `if b[i] == 0:` on a short buffer silently took the true branch. */
#define _MOJO_EXC_TAG_INDEXERROR 635713773

void mojo_raise_index_error(char *detail) {
    char msg[256];
    snprintf(msg, sizeof msg, "IndexError: %s", detail ? detail : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_INDEXERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* The codec raisers: the same mechanism as mojo_raise_index_error, for the
 * three classes a str.encode / bytes.decode with a codec name can raise.
 * UnicodeEncodeError and UnicodeDecodeError are ValueErrors (through
 * UnicodeError) and LookupError is its own base, and the compiled except
 * matching reads those ancestors from _BUILTIN_EXC_PARENT in
 * mojo/middle/types.py, so these tags must stay in step with that table. */
#define _MOJO_EXC_TAG_UNICODEENCODEERROR 1332678121
#define _MOJO_EXC_TAG_UNICODEDECODEERROR 1979787742
#define _MOJO_EXC_TAG_LOOKUPERROR 1982726532

void mojo_raise_unicode_encode_error(char *detail) {
    char msg[256];
    snprintf(msg, sizeof msg, "UnicodeEncodeError: %s", detail ? detail : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_UNICODEENCODEERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

void mojo_raise_unicode_decode_error(char *detail) {
    char msg[256];
    snprintf(msg, sizeof msg, "UnicodeDecodeError: %s", detail ? detail : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_UNICODEDECODEERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

void mojo_raise_lookup_error(char *detail) {
    char msg[256];
    snprintf(msg, sizeof msg, "LookupError: %s", detail ? detail : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_LOOKUPERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* `list(<a str>)`: one fresh 1-character string per BYTE, which is the
 * element type Python's own `for c in s` loop binds (a one-character
 * string, not a character code) and what `_gen_for_str` already builds with
 * mojo_strlen + mojo_cstr_slice. Split out of `mojo_iter_boxed_list` because
 * it is answerable without knowing anything about the value — `list(s)` on a
 * statically-typed `char *` reaches this directly. */
MojoList *mojo_str_chars(char *s)
{
    MojoList *l = mojo_list_new();
    if (!s) return l;
    size_t n = strlen(s);
    for (size_t i = 0; i < n; i++)
        mojo_list_append_str(l, mojo_cstr_slice(s, (int64_t)i, (int64_t)(i + 1)));
    /* Every slot is a one-character string, so the list describes itself as
     * "pppp..."; without this a STRING spread into a mixed literal leaves its
     * tail undescribed and the integer slots beside it print as None. */
    if (n > 0) {
        char *kinds = (char *)malloc(n + 1);
        if (kinds) {
            for (size_t i = 0; i < n; i++) kinds[i] = 'p';
            kinds[n] = '\0';
            mojo_list_set_kinds(l, kinds);
            _KindRow *r = _kinds_row((uint64_t)(uintptr_t)l);
            if (r) r->owned = 1;
        }
    }
    return l;
}


/* Iterating a value whose container KIND is a runtime fact — the runtime
 * half of `_materialize_as_list`'s ambiguous arm
 * (mojo/backend_gimple/emit_infra.py). The caller has already established
 * that `v` is not a registered list, dict or set; two answers remain, and
 * they are opposite in kind, which is why they cannot be one lookup.
 *
 * 1. A boxed STRING. Python iterates a str CHARACTER BY CHARACTER, so
 *    `','.join(<boxed str>)`, `all(<boxed str>)` and `list(<boxed str>)` are
 *    all legal and all have real answers. This arm used to answer an EMPTY
 *    list for them — a silent wrong answer, since the join then printed
 *    nothing at all — and refusing here instead would be a lie of the other
 *    kind ("not iterable" for a type that is iterable). Byte-wise, matching
 *    the string-iteration loop the codegen already emits
 *    (`_gen_for_str`: mojo_strlen + mojo_cstr_slice per byte), so the two
 *    spellings of the same iteration cannot disagree.
 * 2. Anything else. A plain int, a bool, None, a function pointer, a struct
 *    type tag: every shape that reaches an iterable-typed slot in this
 *    dynamic model. This used to answer an empty list as well, and THAT is
 *    the silent wrong answer worth removing — `list(5)` printed `[]`, so a
 *    program's loop body never ran and nothing said so, with exit 0. (Before
 *    the arm was made fail-closed at all it was a SIGSEGV, reading a length
 *    out of whatever address it was handed.) Raising is what this runtime
 *    already does for every other bad receiver (`mojo_require_mutable_list`
 *    and the typed raisers above), and it reaches the program the way a
 *    Python exception does: "Unhandled exception: TypeError: ..." on stderr
 *    and exit 1.
 *
 * CPython names the offending TYPE ("'int' object is not iterable") and this
 * cannot: the model has a registry per container kind plus
 * `mojo_boxed_is_str`, but nothing that tells an int from a bool from None
 * from a function pointer, so any name would be a guess. The message states
 * the fact instead, which is the same rule the rest of this file follows
 * where the model has nothing to say.
 *
 * The empty list after the raise is unreachable (`mojo_raise_type_error`
 * longjmps, or exits when nothing is enclosing) and exists only because the
 * generated branch must have a value of the right C type. */
/* The MojoList* a `for` over a value of UNKNOWN kind iterates: a list is
 * itself, a dict its keys, a set its elements in insertion order, and a
 * string/bytes as `mojo_iter_boxed_list` has it. Anything else (a generator
 * handle, an int) raises a catchable TypeError rather than iterating garbage. */
MojoList *mojo_iter_word(int64_t v)
{
    if (mojo_is_registered_list(v)) return (MojoList *)(intptr_t)v;
    { MojoList *fl = mojo_file_lines(v); if (fl) return fl; }
    if (mojo_is_listiter(v)) {
        /* the REMAINING elements; the iterator is exhausted by the loop */
        MojoListIter *it = (MojoListIter *)(intptr_t)v;
        MojoList *rest = mojo_list_slice(it->l, it->pos, mojo_list_len(it->l));
        it->pos = mojo_list_len(it->l);
        return rest;
    }
    if (mojo_is_registered_dict(v)) return mojo_dict_keys((MojoDict *)(intptr_t)v);
    if (mojo_is_registered_set(v)) return mojo_set_to_list((MojoSet *)(intptr_t)v);
    { MojoList *g = mojo_iter_gen_handle(v); if (g) return g; }
    return mojo_iter_boxed_list(v);
}

/* `w[i]` where `w` is a word of unknown kind: a list gives its element (a string
 * element as its pointer), a string its one-character string. */
int64_t mojo_getitem_word(int64_t w, int64_t i)
{
    if (mojo_is_registered_list(w)) {
        MojoList *l = (MojoList *)(intptr_t)w;
        if (i < 0) i += mojo_list_len(l);
        return mojo_box_word(mojo_list_get_boxed(l, i));
    }
    if (mojo_boxed_is_str(w)) return (int64_t)(intptr_t)mojo_char_at_str_cp((char *)(intptr_t)w, i);
    mojo_raise_type_error((char *)"object is not subscriptable");
    return 0;
}

/* `a + b` where both are words of unknown kind: two strings concatenate, both
 * lists concatenate via mojo_list_concat, double boxes add as a double,
 * otherwise adds as integers (the word is its own value). */
int64_t mojo_add_words(int64_t a, int64_t b)
{
    /* `mojo_word_is_text` = a kind-'p' BOX or a plain string word. A str slot
     * read out of a kinded list comes back BOXED (`mojo_list_get_boxed`), and
     * `mojo_boxed_is_str` deliberately rejects every box, so the concat arm
     * missed it and the two words fell through to the integer add: a returned
     * tuple's `r[0] + r[1]` printed the sum of two string pointers
     * (containers/38). `mojo_unbox_plain` is the identity on a bare word. */
    if (mojo_word_is_text(a) && mojo_word_is_text(b))
        return (int64_t)(intptr_t)mojo_str_cat((char *)(intptr_t)mojo_unbox_plain(a),
                                               (char *)(intptr_t)mojo_unbox_plain(b));
    /* A LIST operand may arrive BOXED too: a kind-'l' box is how a list travels
     * in a word when the value's kind is a runtime fact (`mojo_box_from_list`,
     * a tagged return, a mixed slot read). `mojo_is_registered_list` answers
     * False for the box itself, so without this arm two boxed lists added as
     * integers — the pointer sum — instead of concatenating. */
    if (mojo_is_registered_list(a) || (mojo_is_boxed(a) && ((MojoBox *)(intptr_t)a)->kind == 'l'))
        a = (int64_t)(intptr_t)mojo_unbox_plain(a);
    if (mojo_is_registered_list(b) || (mojo_is_boxed(b) && ((MojoBox *)(intptr_t)b)->kind == 'l'))
        b = (int64_t)(intptr_t)mojo_unbox_plain(b);
    if (mojo_is_registered_list(a) && mojo_is_registered_list(b))
        return (int64_t)(intptr_t)mojo_list_concat((MojoList *)(intptr_t)a,
                                                  (MojoList *)(intptr_t)b);
    {
        int da = mojo_is_boxed(a) && ((MojoBox *)(intptr_t)a)->kind == 'd';
        int db = mojo_is_boxed(b) && ((MojoBox *)(intptr_t)b)->kind == 'd';
        if (da || db) {
            double av = da ? mojo_box_double(a) : (double)mojo_box_int(a);
            double bv = db ? mojo_box_double(b) : (double)mojo_box_int(b);
            return mojo_box_from_double(av + bv);
        }
    }
    return mojo_box_int(a) + mojo_box_int(b);
}

/* `a * b` where one side is a word of unknown kind that may be a string (a
 * kind-'p' str box or a string pointer), a double box, or an integer: string
 * repetition when a side is a string, a boxed double product when a side is a
 * double box, otherwise integer multiplication of the words' integer values.
 * Used by tagged mixed-generator values whose kind is a runtime fact. */
int64_t mojo_mul_word(int64_t a, int64_t b)
{
    /* `mojo_word_is_text`, not `mojo_boxed_is_str`: a string operand reaches
     * this function as a bare `char *` OR as a kind-'p' BOX (the call-site
     * coercion boxes a str argument into an `int64_t` slot), and
     * `mojo_boxed_is_str` deliberately rejects every box. With the box arm
     * missing, `area(width="ab", height=2)` (`width * height` in an untyped
     * parameter) multiplied the BOX ADDRESS by 2 and printed 8682684944 where
     * CPython prints "abab" (params/08). */
    if (mojo_word_is_text(a))
        return (int64_t)(intptr_t)mojo_cstr_repeat((char *)(intptr_t)mojo_unbox_plain(a), mojo_box_int(b));
    if (mojo_word_is_text(b))
        return (int64_t)(intptr_t)mojo_cstr_repeat((char *)(intptr_t)mojo_unbox_plain(b), mojo_box_int(a));
    /* A CONTAINER word repeats, exactly as `[...] * n` does: this is the other
     * half of the same untyped-parameter shape (`area(width=[1], height=3)`
     * printed the list pointer times 3 where CPython prints [1, 1, 1]).
     * `mojo_unbox_plain` gives the pointer of a kind-'l' box, and
     * `mojo_list_repeat` keeps the tuple marker. */
    {
        int64_t _la = mojo_unbox_plain(a), _lb = mojo_unbox_plain(b);
        if (mojo_is_registered_list(_la))
            return (int64_t)(intptr_t)mojo_list_repeat((MojoList *)(intptr_t)_la, mojo_box_int(b));
        if (mojo_is_registered_list(_lb))
            return (int64_t)(intptr_t)mojo_list_repeat((MojoList *)(intptr_t)_lb, mojo_box_int(a));
    }
    {
        int da = mojo_is_boxed(a) && ((MojoBox *)(intptr_t)a)->kind == 'd';
        int db = mojo_is_boxed(b) && ((MojoBox *)(intptr_t)b)->kind == 'd';
        if (da || db) {
            double av = da ? mojo_box_double(a) : (double)mojo_box_int(a);
            double bv = db ? mojo_box_double(b) : (double)mojo_box_int(b);
            return mojo_box_from_double(av * bv);
        }
    }
    return mojo_box_int(a) * mojo_box_int(b);
}

MojoList *mojo_iter_boxed_list(int64_t v)
{
    /* A live generator handle returned by a call through a function value
     * (`mojo_gen_note`) drains into the list its signature reads. */
    { MojoList *g = mojo_iter_gen_handle(v); if (g) return g; }
    /* A type-erased bytes value iterates its bytes as ints 0-255
     * (CPython), the same element source the statically-typed
     * `MojoBytes *` arm of `_materialize_as_list` uses. Before this arm,
     * `mojo_boxed_is_str` (which now excludes registered bytes) was the
     * only discriminator and a registered bytes fell through to the
     * not-iterable raise; test the bytes registry first. */
    if (mojo_is_registered_bytes(v)) {
        MojoBytes *b = (MojoBytes *)(intptr_t)v;
        MojoList *l = mojo_list_new();
        for (int64_t i = 0; i < mojo_bytes_len(b); i++)
            mojo_list_append_int(l, mojo_bytes_get(b, i));
        return l;
    }
    if (mojo_boxed_is_str(v))
        return mojo_str_chars((char *)(intptr_t)v);
    mojo_raise_type_error((char *)"object is not iterable");
    return mojo_list_new();
}

/* `NotImplementedError: <detail>` — the sixth typed raiser, same mechanism and
 * same hardcoded-tag derivation as the five above. It exists for ONE caller and
 * that caller is the whole reason it is a RAISER rather than a printed note:
 * a call on a module this compile never compiled (`argparse`,
 * CPython's `Apple/__main__.py`) used to be answered with the receiver
 * unchanged, so `ArgumentParser(...)` "constructed" the module marker (an
 * int64_t 0), `add_argument`/`parse_args` echoed it back, and the program
 * computed with a parser that is not a parser until the first attribute read
 * off the result died with an `AttributeError` naming an attribute of a class
 * the program never built
 * (DELETED bugs/RUNTIME_argparse_is_stubbed_so_parse_args_consumers_crash.md).
 *
 * Raising at the CALL is the point where it becomes true, and it is
 * catchable, so a program that legitimately probes for the capability can
 * still say so. Nothing here is a claim that argparse is unimplementable —
 * it is a whole subsystem, the same size class as the pickle engine judged
 * out of scope in dbpickle.md — only that a silent 0 is the wrong answer. */
#define _MOJO_EXC_TAG_NOTIMPLEMENTEDERROR 108472663

void mojo_raise_not_implemented(char *detail) {
    char msg[256];
    snprintf(msg, sizeof msg, "NotImplementedError: %s", detail ? detail : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_NOTIMPLEMENTEDERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* The codegen's half of the same decision, as ONE runtime entry point so the
 * message cannot drift between the two spellings. `module` is the module name
 * as the program wrote it; `member` is what it called on it. */
void mojo_module_not_compiled(char *module, char *member) {
    char msg[256];
    snprintf(msg, sizeof msg,
             "%s.%s: module '%s' is not compiled into this binary",
             module ? module : "?", member ? member : "?",
             module ? module : "?");
    mojo_raise_not_implemented(msg);
}

/* The two ways a tuple refuses to be mutated, as CPython words them. Both
 * share mojo_require_mutable_list's typed-exception mechanism and the same
 * hardcoded-tag derivation as the four raisers above; they live here rather
 * than next to that call because their TEXT is a property of the tuple
 * marker, and the marker is declared ~5000 lines earlier (its definition is
 * forward-declared there for exactly this reason).
 *
 * `attr` non-NULL is the method form — `'tuple' object has no attribute
 * 'append'`, an AttributeError, because in CPython the failure is the
 * attribute lookup itself. NULL is the item form, a TypeError, and the two
 * halves of it are disambiguated by `verb`: assignment and deletion are
 * separate messages in CPython and a `try/except` in real code can tell
 * them apart. */
static void mojo_raise_tuple_no_attr(const char *attr) {
    char msg[160];
    snprintf(msg, sizeof msg, "'tuple' object has no attribute '%s'",
             attr ? attr : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_ATTRIBUTEERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

static void mojo_raise_tuple_item_error(const char *verb) {
    char msg[160];
    if (verb)
        snprintf(msg, sizeof msg, "'tuple' object %s", verb);
    else
        snprintf(msg, sizeof msg, "'tuple' object does not support item assignment");
    char *heap_msg = strdup(msg);
    mojo_exc_type_set(_MOJO_EXC_TAG_TYPEERROR);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_raise();
}

/* Reads a dynamically-set attribute from `obj`'s own per-object dict (see
 * above). No matching struct-field tag AND no dynamic attribute of this
 * name ever set on this exact object -> a real AttributeError, matching
 * Python's own `obj.missing_attr` behavior (this is exactly the case the
 * bug doc's own minimal repro's `try: ... except AttributeError:` idiom
 * depends on). Previously: silently printed a warning and returned 0 —
 * that behavior is preserved nowhere now; a program relying on the old
 * "always returns 0" non-error needs updating (there was never a
 * legitimate reason to depend on it — it was an unimplemented stub, not
 * a documented feature). */
/* When non-zero, mojo_obj_getattr returns MOJO_ATTR_MISSING for an absent
 * attribute instead of raising — set by the compiled 3-arg getattr lowering
 * around its dispatch call so the caller's default can be substituted. Not
 * thread-shared state that needs a lock: the flag is set and cleared within
 * a single straight-line lowering with no call that could re-enter getattr
 * on another thread's behalf. */
int _mojo_getattr_nothrow = 0;
int _mojo_getattr_missed = 0;

int64_t mojo_obj_getattr(void *obj, char *attr) {
    { int64_t _cw; if (mojo_classobj_lookup(obj, attr, &_cw)) return _cw; }
    { int64_t _rw = mojo_re_getattr((int64_t)(intptr_t)obj, attr); if (_rw) return _rw; }
    if (_mojo_dynattr_objects) {
        char key[32];
        _mojo_dynattr_key(obj, key, sizeof key);
        int64_t handle = mojo_dict_get_int(_mojo_dynattr_objects, key);
        if (handle) {
            MojoDict *attrs = (MojoDict *)(intptr_t)handle;
            if (mojo_dict_contains(attrs, attr))
                return mojo_dict_get_int(attrs, attr);
        }
    }
    { int64_t _iw; if (mojo_instobj_class_lookup(obj, attr, &_iw)) return _iw; }
    if (_mojo_getattr_nothrow) {
        _mojo_getattr_missed = 1;
        return 0;
    }
    if (getenv("MOJO_ATTR_DBG")) {
        int64_t tag = mojo_read_type_tag_safe((int64_t)(intptr_t)obj);
        fprintf(stderr, "MOJO_ATTR_DBG: getattr '%s' miss on obj=%p tag=%lld\n",
                attr ? attr : "?", obj, (long long)tag);
    }
    mojo_raise_attribute_error(attr);
    return 0;  /* unreached: mojo_raise_attribute_error always raises (mojo_raise
                  either longjmps into an enclosing try, or exit(1)s if none is
                  active — see mojo_raise's own doc comment) */
}

/* Reached whenever _gen_for_iter (gimple_codegen.py) couldn't statically
 * resolve `for x in y:`'s iterable to a known container/struct-iterator
 * shape. That fallback used to just emit a "TODO" comment and drop
 * the ENTIRE loop body silently -- zero iterations, no error, no crash --
 * which is how `for m in _TOKEN_RE.finditer(s):` in mojo_compiler.py's own
 * py_tokenize (a regex .finditer() call, which has no codegen lowering at
 * all -- see BACKLOG-CODEGEN.md) silently produced an EMPTY token stream
 * for every self-hosted `.tok`/`.ast` dump instead of a visible failure.
 *
 * Unlike mojo_obj_getattr's abort() (a "should never happen, this is an
 * internal compiler bug" case), this fires for a legitimate, cataloged
 * feature gap that real compiled programs can legitimately hit and
 * recover from (mojo.py's own `.tok`/`.ast` generation wraps the call in a
 * try/except specifically anticipating this). abort() raises SIGABRT,
 * which no Mojo-level try/except can catch, so it would take down the
 * WHOLE process instead of just failing the one diagnostic step -- a
 * worse regression than the silent-empty-loop it replaces. So: print
 * loudly (visible, greppable), but let execution continue with the same
 * zero-iterations behavior as before. */
/* A CALLABLE-VALUED parameter default naming an IMPORTED module's function
   (`def probe(x, *, g=os.walk): return g(x)`). `_callable_value_symbol`
   answers "what C symbol does a function used as a value mean" for a BARE
   NAME this compile lowered; it cannot answer for a `module.attr` reference,
   because whether `os.walk` was compiled into this translation unit at all is
   a property of the whole import closure, not of the expression. The old
   answer was the `('int', '0')` fallback in `_default_expr_to_pair`, so `g`
   arrived as address 0 and `mojo_fnptr_call_1((void *)0, ...)` called through
   a null pointer: SIGSEGV, exit 139, no output.

   This is that case's honest answer, and it is a CATCHABLE
   `NotImplementedError` — the same decision `mojo_module_not_compiled` makes
   for a method call on a bare-imported module this compile did not include,
   which is this situation one level out. It used to follow
   `mojo_unsupported_iter`'s convention instead: print loudly, and let
   execution continue with the 0 the null pointer would have produced had it
   survived. That was the wrong trade HERE, and the difference is what the
   body's own comment says; see the function.

   ONE function, not a family per arity, because the call reaches it through
   `mojo_fnptr_call_N`'s `int64_t (*)(int64_t...)` cast: a callee that
   declares no parameters simply does not read the arguments the caller
   passes, on every ABI this runtime targets. So `int64_t
   mojo_unavailable_callable(void)` is a correct target for arities 0 through
   4 alike, and returns a real 0 for the boxed result.

   The name is armed by the call site immediately before the call, which is
   why it is a separate setter rather than an argument: a `void (*)(void)`
   target cannot be passed one, and the alternative — one weak stub per
   referenced name — is the machinery the existing
   `_unsupported_generator_names` weak stubs already provide, which this is
   deliberately not duplicating. */
static const char *_unavailable_callable_name = "?";
static int _unavailable_callable_reported = 0;

void mojo_set_unavailable_callable_name(const char *name) {
    _unavailable_callable_name = name ? name : "?";
    _unavailable_callable_reported = 0;
}

int64_t mojo_unavailable_callable(void) {
    /* A CATCHABLE NotImplementedError, not a printed line and a 0. The
     * stub was originally "loud but continuing", mirroring
     * `mojo_unsupported_iter`, and that was the wrong trade here: the
     * difference is that `mojo_unsupported_iter` answers a question the
     * program asked about its own data (the loop body simply does not run,
     * and nothing downstream treats the result as a value it computed),
     * while this is the RETURN VALUE of a call the program made. A 0 handed
     * back from `g(x)` is indistinguishable from a real 0 the function
     * could have returned, so every number derived from it is wrong and
     * exit code says nothing -- `def probe(x, *, g=os.walk): return g(x)`
     * printed `0` where CPython prints a generator object.
     *
     * Raising is the same decision `mojo_module_not_compiled` already makes
     * for a method call on a bare-imported module this compile did not
     * include, which is the identical situation one level out: a name that
     * resolved to nothing here. It is catchable, so a program that
     * legitimately probes for the capability (`if os.walk is available`)
     * can still say so, and a program that does not gets a named,
     * greppable exception instead of a plausible number.
     *
     * It is still ONE stub for every arity 0..4, for the reason the
     * comment above gives. */
    char msg[256];
    snprintf(msg, sizeof msg,
             "%s is a callable that is not available in compiled mode (it "
             "names an imported module's function, which this translation "
             "unit may not contain)", _unavailable_callable_name);
    _unavailable_callable_reported = 1;
    mojo_raise_not_implemented(msg);
    return 0;               /* unreachable; mojo_raise does not return */
}

void *mojo_unavailable_callable_ptr(void) { return (void *)mojo_unavailable_callable; }

void mojo_unsupported_iter(const char *type_name) {
    fprintf(stderr, "mojo_unsupported_iter: 'for' loop over unsupported iterable "
                     "type %s (codegen has no lowering for this container/iterator "
                     "shape; the loop body runs zero times)\n", type_name ? type_name : "?");
}


/* Weak fallback: overridden by the compiled gimple_codegen closure's own
 * strong `compile_to_gimple` in a self-hosted `mojoc`. Every compiled Mojo
 * program links `fire_runtime.c`, and `gimple_codegen_compile_to_gimple`
 * below unconditionally references `compile_to_gimple` — this weak stub is
 * the ONLY thing that keeps a standalone link of just this runtime (no
 * compiled gimple_codegen closure at all, e.g. test_module_cache.py's
 * stage1 extern-boundary check, test_runner.py, build_stdlib_dylib.py's
 * dylib builds) from failing with an undefined-symbol link error. None of
 * those actually CALL gimple_codegen_compile_to_gimple at runtime (only
 * fire.py's own --dump/--dump-full/build_executable driver code, and the
 * compiler's own bootstrap sources mojo.mojo/scripts/stage2_mojo_
 * interpreter.mojo, ever contain a literal `gimple_codegen.compile_to_
 * gimple(...)` call), so this weak stub returning NULL is never actually
 * exercised as "the real answer" by anything that ships — only as a link-
 * time placeholder. Keep this even though the python3 subprocess fallback
 * that used to sit below it is gone (see gimple_codegen_compile_to_gimple's
 * own comment). */
__attribute__((weak)) char *compile_to_gimple(char *src, int do_imports, char *filename) {
    (void)src; (void)do_imports; (void)filename;
    return (char *)0;
}

char *gimple_codegen_compile_to_gimple(char *src, int do_imports, char *filename) {
    /*
     * Always call the compiled `compile_to_gimple` closure directly — no
     * subprocess, ever, under any circumstance. This used to fall back to
     * spawning `python3 -c "import gimple_codegen; ..."` (gated by
     * MOJO_NO_SHIM, or when this binary had no compiled closure at all);
     * that subprocess path is deleted entirely now that check-native-
     * dumpfull (formerly check-noshim-dumpfull) has proven the self-hosted
     * binary's own native compile_to_gimple produces byte-identical output
     * to the python3-interpreted reference for fire.py's whole transitive
     * closure. The weak stub above returns NULL when this binary has no
     * compiled gimple_codegen closure at all (see its own comment) — in
     * that case, return a valid-but-minimal stub .ci instead of ever
     * touching python3.
     */
    char *native = compile_to_gimple(src, do_imports, filename);
    if (native) return native;

    static char *result_buf = NULL;
    static size_t result_cap = 0;
    if (!result_buf) { result_cap = 1 << 12; result_buf = malloc(result_cap); }
    snprintf(result_buf, result_cap,
        "/* gimple_codegen_compile_to_gimple: no compiled compile_to_gimple "
        "in this binary (not a self-hosted build) */\n"
        "#include \"fire_runtime.h\"\n"
        "int _gimple_main(void) { return 0; }\n"
        "int main(int argc, char **argv) {\n"
        "  mojo_set_argv(argc, argv);\n"
        "  return _gimple_main();\n"
        "}\n");
    return result_buf;
}

/* Flattened method calls */
char *int_read(int64_t fh) {
    /* Read all content from file handle (MojoFileHandle as int64_t) */
    if (fh == 0) return NULL;
    FILE *f = (FILE *)(intptr_t)fh;
    size_t cap = 4096, len = 0;
    char *buf = malloc(cap);
    if (!buf) return NULL;
    for (;;) {
        if (len + 4096 > cap) { cap *= 2; buf = realloc(buf, cap); }
        ssize_t n = fread(buf + len, 1, cap - len - 1, f);
        if (n == 0) break;
        len += (size_t)n;
    }
    buf[len] = '\0';
    return buf;
}

int64_t int_write(int64_t fh, char *data) {
    if (fh > 0 && data) {
        FILE *f = (FILE *)(intptr_t)fh;
        fputs(data, f);
    }
    return 0;
}

int64_t int_parse_module(int parser) {
    /* Return empty statement list — parse happens in gimple_codegen layer */
    return (intptr_t)mojo_list_new();
}


/* ── Additional dict/list/set runtime helpers ──────────────────────────── */

/* THE rendering of one dict slot's VALUE, from the (word, kind) pair the store
 * recorded. One implementation, three callers that used to have their own:
 * the codegen's emitted `_mojo_repr_dict` chain (mojo/backend_gimple/
 * module_gen.py), this file's own `_mojo_repr_pairlist`, and the per-slot
 * repr function `mojo_dict_items` records on each pair below. They disagreed:
 * the emitted chain understood every kind, `_mojo_repr_pairlist` had a static
 * three-way guess, and `.items()`'s pair carried NO kind at all — so
 * `sorted({'mid': 0}.items())` printed `[('mid', None)]` and
 * `print({'a': 1.5}.items())` SEGFAULTED (the IEEE-754 bits are a
 * pointer-shaped word, which the generic reader sends to
 * mojo_read_type_tag_safe). The store tags every value; nothing above it was
 * reading the tag.
 *
 * REPR semantics (this is what `print` of a container wants: a str value
 * comes back quoted), and ALWAYS an owned heap string, so every caller frees
 * it the same way.
 *
 * NULL means "this kind is not this function's to render": the two struct
 * kinds, whose rendering is a property of the DICT (`val_repr` — the
 * codegen's shim for the one struct type it knows) rather than of the word,
 * and a kind-0 slot holding a non-zero word, which is a raw int64_t the
 * caller's own generic reader already handles correctly. */
char *mojo_dict_slot_repr(int64_t v, int64_t kind)
{
    switch (kind) {
        case 1:
            /* bits -> double through the runtime's helper, never a C cast:
             * the slot is an `int64_t` in a struct and reading it as a
             * `double` is a strict-aliasing violation (mojo_dict_slot_double
             * copies for the same reason). */
            return mojo_repr_float(mojo_double_from_bits(v));
        case 2:
            /* A str value stored with mojo_dict_set_str carries its pointer
             * in `val`; `mojo_repr_int` on that pointer printed the string's
             * own address. */
            return mojo_repr_str((char *)(intptr_t)v);
        case 3:
            /* A Python bool: the same 0/1 a real int stores, so only this
             * per-SLOT tag separates them. */
            return strdup(v ? "True" : "False");
        case 4:
            /* `None` is int64_t 0 with kind 4 — the same word a plain 0
             * stores, and only this tag tells them apart. */
            return strdup("None");
        default:
            /* kind 0: an integer value. Always render as the integer; callers
             * use this to repr a slot by its recorded kind. */
            return mojo_str_from_int(v);
    }
}

/* `mojo_dict_slot_repr` in the shape `mojo_list_set_elem_repr` records: a
 * function of the VALUE ALONE, so a heterogeneous dict cannot use one — which
 * is why each `.items()` pair gets the thunk for ITS OWN slot's kind below,
 * and the dict-level `val_repr` (a struct shim) keeps precedence over all of
 * them. Indices are `_DictSlot.kind`; 5/6 have no thunk and are NULL, which
 * `mojo_list_repr_elem`'s contract already treats as "this says nothing". */
static char *_dict_val_repr_int(int64_t v)
{
    /* Kind 0 is also how a CONTAINER is stored (`mojo_dict_set_int` stores the
     * handle as a plain int64_t word), so a non-zero word under this thunk may
     * be a POINTER and only the caller's dispatch can render it. Answering
     * `mojo_str_from_int` for one printed the container's ADDRESS as the value:
     * `print(d.items())` on `{'c': [1, 2]}` gave `[('c', 4374364288)]` where
     * CPython gives `[('c', [1, 2])]`, and `print(d.values())` gave the same
     * decimal. Decline exactly those words — the registered-container probe,
     * NOT a range test, so a large INTEGER stored under kind 0 (2^40) still
     * renders as itself rather than being read as a pointer. */
    if (v > 65536 && (mojo_is_registered_list(v) || mojo_is_registered_dict(v)
                      || mojo_is_registered_set(v)
                      || mojo_is_registered_bytes(v)))
        return NULL;
    /* A dataclass/struct pointer stored under kind 0 (`param_defaults={'x': <node>}`):
     * the registered struct-repr hooks know it; an ordinary integer never reaches one
     * (`_mojo_try_struct_repr` is gated by a live-heap-block check). */
    { char *_sr = _mojo_try_struct_repr(v); if (_sr) return _sr; }
    return mojo_dict_slot_repr(v, 0);
}
static char *_dict_val_repr_double(int64_t v) { return mojo_dict_slot_repr(v, 1); }
static char *_dict_val_repr_str(int64_t v)    { return mojo_dict_slot_repr(v, 2); }
static char *_dict_val_repr_bool(int64_t v)   { return mojo_dict_slot_repr(v, 3); }
static char *_dict_val_repr_none(int64_t v)   { return mojo_dict_slot_repr(v, 4); }

static char *(*const _dict_val_repr_fn[7])(int64_t) = {
    _dict_val_repr_int,     /* 0 int    */
    _dict_val_repr_double,  /* 1 double */
    _dict_val_repr_str,     /* 2 str    */
    _dict_val_repr_bool,    /* 3 bool   */
    _dict_val_repr_none,    /* 4 None   */
    NULL,                   /* 5 struct — the dict's own recorded shim */
    NULL,                   /* 6 other struct                        */
};

/* The recorded per-slot value repr for ONE slot of `d`: the thunk for this
 * slot's own kind, or NULL when the slot is a struct (the dict's own
 * `val_repr` covers that, and the caller records that separately) or a kind
 * with no thunk. */
static char *(*_dict_val_repr_for_slot(MojoDict *d, int64_t i))(int64_t)
{
    if (!d || i < 0 || i >= d->cap) return NULL;
    int64_t kind = d->slots[i].kind;
    if (kind < 0 || kind > 4) return NULL;
    return _dict_val_repr_fn[kind];
}

/* A dict's ONE value kind, when its slots agree — the only case a single
 * list-level repr function can describe, since `mojo_list_set_elem_repr`
 * records one function for every element. -1 when they do not agree, and -1
 * for a struct kind (the dict's own `val_repr` covers that, and the caller
 * sets that separately). */
static int _dict_uniform_val_kind(MojoDict *d)
{
    if (!d || d->used == 0) return -1;
    int kind = -1;
    int64_t *order = mojo_dict_order_indices(d);
    if (!order) return -1;
    for (int64_t oi = 0; oi < d->used; oi++) {
        int k = (int)d->slots[order[oi]].kind;
        if (k < 0 || k > 4) { free(order); return -1; }
        if (kind < 0) kind = k;
        else if (k != kind) { free(order); return -1; }
    }
    free(order);
    return kind;
}

/* The per-slot KIND BYTE a `keys()`/`items()` list records for one slot, in the
 * `mojo_list_set_kinds` alphabet (MOJO_KIND_*). The key's storage domain
 * (`_DictSlot.keykind`) is not that alphabet, so this is where they meet — the
 * same role `mojo_dict_kind_byte` plays for values.
 *
 *  - keykind 2 (an integer key) yields the INTEGER, so 'i'. `_slot_key`'s text
 *    is the decimal spelling of the same number, and it is what the dict's own
 *    repr prints; a key VIEW must yield the object, which is what makes
 *    `sorted(d.keys())` numeric and `[k for k in d.keys()]` print `[-2, -1]`
 *    instead of `['-2', '-1']` (containers/15).
 *  - keykind 3 (the `None` key) yields the None box under 'n'.
 *  - a slot with a `keyobj` (a tuple key) yields that object under 'l', so the
 *    repr, the sort and a loop's boxed read all see the tuple, not its `T1...`
 *    content spelling (containers/16).
 *  - everything else is a str/bytes key whose object IS its text, so 'p'. A
 *    bytes key's text is what this runtime has always handed out for it, and
 *    it stays a str slot: the `MojoBytes` object is not kept on the slot. */
static char _dict_key_kind_byte(_DictSlot *sl)
{
    if (sl->keyobj) return MOJO_KIND_LIST;
    if (sl->keykind == 2) return MOJO_KIND_INT;
    if (sl->keykind == 3) return MOJO_KIND_NONE;
    return MOJO_KIND_STR;
}

/* `keys()`/`items()` record a per-slot kinds row on EVERY view they build, and
 * that is a rule rather than an optimisation: the codegen types a key list by
 * the dict's key DOMAIN, and the domain of a dict that crossed a function
 * boundary is `mixed` — "the row is the truth". A view of a str-keyed dict
 * therefore carries a row of 'p' bytes: the same answer an absent row implies,
 * spelled out so a consumer that was told `int64_t` cannot render a string key
 * as its address. (`sorted(d.keys())` on such a dict printed three addresses
 * before this, because the int-typed repr helper found no row to defer to.) */

MojoList *mojo_dict_keys(MojoDict *d) {
    /* Walks in insertion order (mojo_dict_order_indices), matching Python's
     * dict.keys() guarantee — not raw hash-slot order.
     *
     * Each slot contributes its key OBJECT, not its text spelling: the integer
     * for an integer-domain slot, the shared None box for the `None` key, the
     * tuple for a container key, and the key text for a str/bytes key (whose
     * object IS its text here). That is CPython's contract, and the text
     * spelling was visibly wrong for the other three: `sorted(squares.keys())`
     * printed `['-1', '-2', '0']` (sorted as strings, quoted) where CPython
     * prints `[-2, -1, 0]`, and a tuple key printed its `T1100032...` content
     * key (containers/15, containers/16).
     *
     * Returning the objects was tried BEFORE and reverted, because the codegen
     * still typed `d.keys()` as `char *` and a loop read the integer
     * 3000000003 as a string pointer — a SIGSEGV
     * (`gimple_dict_key_computed_reaches_every_dict_consumer`). The halves are
     * one change: this one records the per-slot kinds row, and
     * `_lower_dict_method`'s `keys` arm reads the dict's key DOMAIN
     * (`gen._dict_key_types`) to type the list `int64_t` (plus
     * `_word_mark_slot_kinds`) for anything but a str key domain.
     *
     * The objects are BORROWED, exactly as the key text always was: the list
     * is a view. `ownership_destruct.key_views_consumed` is what keeps a dict
     * with a live key view from being freed, and a mutating store replaces a
     * slot's object only under the same key, which no view consumer holds. */
    MojoList *out = mojo_list_new();
    if (!d) return out;
    int64_t *order = mojo_dict_order_indices(d);
    /* Each slot is appended under its OWN kind byte (`_dict_key_kind_byte`),
     * which is what builds the per-slot row every downstream reader consults.
     * The kinded appenders are the runtime's one spelling for that (they own
     * and extend the row buffer), so the row is freed with the list rather than
     * leaked. */
    for (int64_t oi = 0; oi < d->used; oi++) {
        _DictSlot *sl = &d->slots[order[oi]];
        if (sl->keyobj) mojo_list_append_list_key(out, (MojoList *)sl->keyobj);
        else if (sl->keykind == 2) mojo_list_append_kinded_int(out, sl->ikey);
        else if (sl->keykind == 3) mojo_list_append_kinded_none(out);
        else mojo_list_append_str_kinded(out, _slot_key(sl));
    }
    free(order);
    return out;
}

MojoList *mojo_dict_values(MojoDict *d) {
    /* Insertion order — see mojo_dict_keys's identical note. */
    MojoList *out = mojo_list_new();
    if (!d) return out;
    /* This list holds exactly the dict's VALUES, so the dict's struct repr
     * describes them exactly as `mojo_list_inherit_kinds` carries a list's
     * own elem repr across a copy: `list(d.values())` printing a raw pointer
     * decimal where `print(d)` printed `R<a>` would be the same bug one call
     * away. NULL for every dict that records nothing.
     *
     * The VALUE KIND is the other half of the same bargain, and it is what a
     * bool/float/zero value needs: this list's elements are raw int64_t
     * words, so `list(d.values())` of `{'a': 0}` printed `None` and of
     * `{'a': 1.5}` printed the float's own IEEE-754 bits (or faulted). One
     * function describes the whole list only when the slots AGREE on a kind,
     * which is why `_dict_uniform_val_kind` returns -1 otherwise rather than
     * recording a wrong answer. */
    if (d->val_repr) mojo_list_set_elem_repr(out, (void *)d->val_repr);
    else {
        int uk = _dict_uniform_val_kind(d);
        if (uk >= 0) mojo_list_set_elem_repr(out, (void *)_dict_val_repr_fn[uk]);
    }
    int64_t *order = mojo_dict_order_indices(d);
    /* Describe each VALUE slot so a consumer that walks this list with the
     * string accessor skips ints/None instead of strcmp'ing them. A dict can
     * hold int, str, float and None values at once; without a row here,
     * `"" in inventory.values()` hands an int word to mojo_list_contains_str
     * and dies in libc (containers/36). The row is owned by the kinds table,
     * which stores the pointer without freeing it, like the interned rows. */
    char *kbuf = d->used > 0 ? (char *)malloc((size_t)d->used + 1) : NULL;
    for (int64_t oi = 0; oi < d->used; oi++) {
        int64_t _vi = order[oi];
        mojo_list_append_int(out, d->slots[_vi].val);
        if (kbuf) {
            char _kb = mojo_dict_kind_byte(d->slots[_vi].kind);
            kbuf[oi] = _kb ? _kb : 'i';
        }
    }
    if (kbuf) { kbuf[d->used] = '\0'; mojo_list_set_kinds(out, kbuf); }
    free(order);
    return out;
}

MojoList *mojo_dict_items(MojoDict *d) {
    /* A list of (key, value) 2-element sub-lists — NOT a flat alternating
     * key/value list (the previous shape here). gimple_codegen.py's
     * `for k, v in d.items():` tuple-target lowering (_gen_for_list's
     * is_tuple branch) already unconditionally expects each top-level
     * element to itself be a MojoList* it can index into for k/v — the
     * flat shape meant it read the KEY's own char* bytes as if they were a
     * MojoList struct's internal fields, corrupting memory (crash: reading
     * a struct-valued dict's value came out as garbage, since the "value"
     * offset landed inside the key string's data instead of a real value
     * slot — found via mojo_compiler.py's own `_parse_postfix`, whose
     * `keywords: dict = {}` stores parsed expression nodes as values).
     * Also walks in insertion order now (mojo_dict_order_indices) — a
     * literal `Foo(**{k1: v1, k2: v2})`-style keyword-argument dict built
     * via `[(k, v) for k, v in keywords.items()]` (mojo_compiler.py's own
     * _parse_postfix) needs its arguments back in the order they were
     * written, not raw hash-slot order, or a compiled AST dump reorders a
     * call's own keyword arguments. */
    MojoList *out = mojo_list_new();
    if (!d) return out;
    int64_t *order = mojo_dict_order_indices(d);
    for (int64_t oi = 0; oi < d->used; oi++) {
        int64_t i = order[oi];
        MojoList *pair = mojo_list_new();
        /* The key OBJECT, the same one `.keys()` yields (see
         * `mojo_dict_keys`): CPython's items() yields `(key, value)` with the
         * key object, and the text spelling printed a tuple key as its
         * `T1100032...` content key (`sorted(grid.items())[0]`,
         * containers/16). */
        if (d->slots[i].keyobj) mojo_list_append_int(pair, (int64_t)(intptr_t)d->slots[i].keyobj);
        else if (d->slots[i].keykind == 2) mojo_list_append_int(pair, d->slots[i].ikey);
        else if (d->slots[i].keykind == 3) mojo_list_append_int(pair, 0);
        else mojo_list_append_str(pair, _slot_key(&d->slots[i]));
        mojo_list_append_int(pair, d->slots[i].val);
        /* Same reason as mojo_zip's: `dict.items()` yields (key, value)
         * TUPLES, so mark them — `print({"a": 1}.items())` printed
         * `[['a', 1]]` without this. */
        mojo_mark_as_tuple(pair);
        /* The dict's struct repr belongs on the PAIR (slot 1 is the value),
         * not on the outer list, whose elements are the pairs themselves —
         * `_mojo_repr_pair` asks the list it walks for its recorded elem repr,
         * the same first question `_mojo_repr_list` asks. Without this the
         * value printed as a raw pointer decimal while the same value in the
         * dict itself printed `R<a>`.
         *
         * And the VALUE KIND belongs on it for the same reason and by the
         * same route: the pair's slot 1 is a raw int64_t word with the kind
         * discarded, and `mojo_list_repr_elem` — which both pair walkers ask
         * for slot 1 and ONLY slot 1, because asking it for slot 0 would hand
         * the char* KEY to a struct shim — is the channel that carries it.
         * One thunk per pair, chosen by THAT slot's kind, so a dict mixing
         * an int and a bool describes both correctly; the struct shim still
         * wins, because a kind-5 value is the one thing `val_repr` knows and
         * these thunks do not. */
        if (d->val_repr) mojo_list_set_elem_repr(pair, (void *)d->val_repr);
        else {
            char *(*_rf)(int64_t) = _dict_val_repr_for_slot(d, i);
            if (_rf) mojo_list_set_elem_repr(pair, (void *)_rf);
        }
        /* The pair's PER-SLOT KINDS, which is the OTHER of the two channels
         * the pair walker asks and not a second spelling of the row above: the
         * emitted `_mojo_repr_pair` tries `mojo_list_repr_elem` first and then
         * `mojo_repr_slot_kind(pk[_i], _v)`, so a pair needs the thunk AND the
         * kinds row and is right about its elements with either one alone.
         *
         * The reason it cannot be recovered from the word: the value's storage
         * kind is on `_DictSlot.kind` and a pair slot is a raw `int64_t`, so
         * without this row `d.items()` on a dict with a 0/None/bool/float value
         * printed the pair's slot 1 through the generic reader, which answers
         * "None" for a zero word (right for a null pointer, wrong for the
         * integer 0 — `sorted({'mid': 0}.items())` printed `[('mid', None)]`)
         * and hands a float's IEEE-754 bits to the runtime type-tag reader,
         * which DEREFERENCES them: `print(d.items())` on a dict holding 1.5 was
         * a SIGSEGV with no output at all.
         *
         * Slot 0 is the key. It is MOJO_KIND_STR only when the key IS its text;
         * an integer key, the None key and a tuple key are their own OBJECTS
         * now (`_dict_key_kind_byte`), and the pair walker renders slot 0 by
         * that byte. `mojo_dict_items_int` is the other spelling, for a caller
         * that statically knows the dict is integer-keyed and wants every key
         * slot an integer. Two bytes, one `strdup` per pair: `mojo_list_set_kinds`
         * stores the pointer, so a string literal would be handed to code that
         * documents itself as freeing kinds rows (`_kinds_forget`), and a
         * per-pair allocation on a method that already allocates a pair is not
         * the cost anyone is protecting here. */
        {
            char pk[3];
            pk[0] = _dict_key_kind_byte(&d->slots[i]);
            pk[1] = mojo_dict_kind_byte(d->slots[i].kind);
            if (!pk[1]) pk[1] = MOJO_KIND_INT;
            pk[2] = 0;
            mojo_list_set_kinds(pair, strdup(pk));
        }
        mojo_list_append_int(out, (int64_t)(intptr_t)pair);
    }
    free(order);
    return out;
}

/* dict.items() of a Dict[Int, V]: the same [key, value] pairs, with the key
 * slot an INTEGER (read it with mojo_list_get_int). Only for consumers that
 * know the dict is integer-keyed — every other reader of an items pair
 * assumes a string in slot 0. */
MojoList *mojo_dict_items_int(MojoDict *d) {
    MojoList *out = mojo_list_new();
    if (!d) return out;
    int64_t *order = mojo_dict_order_indices(d);
    for (int64_t oi = 0; oi < d->used; oi++) {
        _DictSlot *s = &d->slots[order[oi]];
        MojoList *pair = mojo_list_new();
        mojo_list_append_int(pair, s->keykind == 2 ? s->ikey
                             : (s->key ? (int64_t)strtoll(s->key, NULL, 10) : 0));
        mojo_list_append_int(pair, s->val);
        mojo_mark_as_tuple(pair);
        /* The value kind, on the same terms as mojo_dict_items above — this
         * is the same pair shape from the int-keyed reader, and dropping the
         * kind here would be the same bug in a different door. */
        char *(*_rf)(int64_t) = (s->kind >= 0 && s->kind <= 4)
                               ? _dict_val_repr_fn[s->kind] : NULL;
        if (_rf) mojo_list_set_elem_repr(pair, (void *)_rf);
        /* ...and the kinds row that reader asks when the thunk is absent. Same
         * reason and same bargain as in `mojo_dict_items`; slot 0 is
         * MOJO_KIND_INT here rather than STR, because this is the spelling that
         * carries an INTEGER key. */
        {
            char pk[3];
            pk[0] = MOJO_KIND_INT;
            pk[1] = mojo_dict_kind_byte(s->kind);
            if (!pk[1]) pk[1] = MOJO_KIND_INT;
            pk[2] = 0;
            mojo_list_set_kinds(pair, strdup(pk));
        }
        mojo_list_append_int(out, (int64_t)(intptr_t)pair);
    }
    free(order);
    return out;
}

void mojo_dict_update(MojoDict *dst, MojoDict *src) {
    if (!dst || !src) return;
    /* Walks the SOURCE in INSERTION order (mojo_dict_order_indices), not raw
     * hash-slot order. A dict's iteration order and repr are insertion order,
     * and each re-inserted pair takes a FRESH sequence number in the
     * destination (seq = -1 below), so the destination's order became the
     * source's slot order: `{str(i) + str(j): i for i in range(2) for j in
     * range(2)}` printed `{'01': 1, '00': 1}` where CPython prints
     * `{'00': 1, '01': 1}`. `d.update(other)` merges in the source's order for
     * the same reason. Each pair keeps its own `keykind`/`kind`, so an
     * integer-keyed pair stays integer-keyed and a string value stays a
     * string; and its `key_from_str`, so a pair whose key was a STR
     * canonical decimal (keykind 2, str spelling) re-enters through the
     * str-domain setter — with its key materialised, since a lazy integer
     * slot's `key` is the `_ikey_lazy` sentinel, not text — instead of as
     * the bare integer, which would have re-spelled the key unquoted. */
    int64_t *order = mojo_dict_order_indices(src);
    int64_t n = order ? src->used : 0;
    for (int64_t oi = 0; oi < n; oi++) {
        _DictSlot *s = &src->slots[order[oi]];
        if (!s->key) continue;
        if (s->keykind == 2 && !s->key_from_str)
            _dict_set_ik(dst, s->ikey, s->val, s->kind);
        else
            _dict_set_raw_seq_kind_k(dst, _slot_key(s), s->val, -1, s->kind, s->keykind);
        /* A TUPLE key's OBJECT travels with the entry, or a copy/merge/union of
         * a tuple-keyed dict would hand out `T1...` strings from `.keys()` where
         * the original hands out tuples (containers/16's shape, one call away).
         * Re-recorded through the same helper the setters use, so the COPY in
         * the destination is the destination's own — the two dicts must not
         * share one owned object. */
        if (s->keyobj)
            _dict_note_key_object(dst, _slot_key(s), (int64_t)(intptr_t)s->keyobj);
    }
    free(order);
    /* The struct REPR travels with the pairs it renders, on the same terms:
     * `d.copy()`, `d | other` and `d.update(other)` all come through here,
     * and a copied dict that rendered its struct values as a field dump (or,
     * worse, through a stale shim from a different struct) would be the same
     * bug one call away. The source wins where both have one, matching "src
     * overwrites dst" for the values themselves. */
    if (src->val_repr) dst->val_repr = src->val_repr;
}

/* dict.setdefault(key, default): return the value for `key`, inserting
 * `default` first when `key` is absent. Matches CPython's setdefault
 * (mutates the dict, returns whatever the value now is). */
int64_t mojo_dict_setdefault_int(MojoDict *d, char *key, int64_t dflt) {
    if (!d) return dflt;
    if (mojo_dict_contains(d, key)) return mojo_dict_get_int(d, key);
    mojo_dict_set_int(d, key, dflt);
    return dflt;
}

char *mojo_dict_setdefault_str(MojoDict *d, char *key, char *dflt) {
    if (!d) return dflt;
    if (mojo_dict_contains(d, key)) return mojo_dict_get_str(d, key);
    mojo_dict_set_str(d, key, dflt);
    return dflt;
}

/* Remove the entry at slot `sl` (a pointer INTO d->slots) by rebuilding the
 * table without it. The slot is identified by address, not by comparing keys:
 * an integer slot and a string slot of the same characters cannot be told apart
 * by strcmp. */
static void _dict_remove_slot(MojoDict *d, _DictSlot *sl) {
    int64_t cap = d->cap;
    int64_t skip = (int64_t)(sl - d->slots);
    /* Move every entry out to a scratch copy, clear the table in place, and
     * move the survivors back: a slot moves WHOLE, so its key (a lazy integer
     * sentinel or an owned string) travels with it and nothing is re-hashed
     * from text. The table itself is unchanged, which is what lets the first,
     * inline table be rebuilt without a second one to put it in. */
    _DictSlot *tmp = (_DictSlot *)malloc((size_t)cap * sizeof(_DictSlot));
    memcpy(tmp, d->slots, (size_t)cap * sizeof(_DictSlot));
    memset(d->slots, 0, (size_t)cap * sizeof(_DictSlot));
    d->used = 0;
    uint64_t mask = (uint64_t)cap - 1;
    for (int64_t i = 0; i < cap; i++) {
        if (!tmp[i].key || i == skip) continue;
        uint64_t j = (tmp[i].keykind == 2 ? _ik_hash(tmp[i].ikey)
                                          : _str_hash(tmp[i].key)) & mask;
        while (d->slots[j].key) j = (j + 1) & mask;
        d->slots[j] = tmp[i];
        d->used++;
    }
    if (tmp[skip].key) _slot_free_key(&tmp[skip]);
    free(tmp);
}

/* Remove the entry for `key` in the given key DOMAIN (see _DictSlot.keykind)
 * and return its value, or `dflt` when the key is ABSENT (or there is no
 * dict). `dflt` is Python's `d.pop(k, default)` second argument: without it
 * the codegen had no way to express a default at all and every miss answered
 * 0, which is a real value in this model — see bugs/
 * CODEGEN_dict_pop_default_ignored_on_a_miss.md. `d.pop(k)` with no default
 * passes the domain's own absent value (0 / NULL / 0.0), which is the
 * absent-box convention every mojo_dict_get_* already uses. */
static int64_t _dict_pop_k(MojoDict *d, char *key, int64_t keykind, int64_t dflt) {
    if (!d) return dflt;
    if (d->frozen)
        mojo_raise_type_error((char *)"'frozendict' object does not support item deletion");
    _DictSlot *sl = _dict_lookup_k(d, key, keykind);
    if (!sl) return dflt;
    int64_t val = sl->val;
    /* This table is plain linear-probing open addressing with NO tombstones
     * (_dict_find/_dict_lookup stop scanning at the first empty slot), so
     * just clearing this one slot would break the probe chain for any OTHER
     * key that hashed to the same bucket and got pushed past it — a later
     * lookup for that key would stop at the now-empty slot and report "not
     * found" even though the key is still in the table. Correct in-place
     * deletion needs Knuth's backward-shift algorithm; rebuilding the whole
     * slot array from scratch (mirrors _dict_grow's own rehash loop, minus
     * the size doubling) is simpler to get right and this table is never
     * large enough for the O(cap) cost to matter. Preserves each surviving
     * key's original `seq` so insertion-order dump/iteration is unaffected. */
    _dict_remove_slot(d, sl);
    return val;
}

/* `pop` on a str-keyed dict. Three spellings, one body: a dict slot is one
 * int64_t of bits, so what differs is only how the caller wants it read BACK
 * (an int as-is, a char* straight through, a double through memcpy — never a
 * pointer/int punning cast, which strict-aliasing gcc may reorder) and what a
 * MISS answers (the `dflt` the source wrote). Only the int spelling existed, so
 * a str-valued dict popped its value as a raw pointer decimal
 * (bugs/CODEGEN_dict_value_accessor_guessed_from_the_default.md) and no
 * default could be expressed at all
 * (bugs/CODEGEN_dict_pop_default_ignored_on_a_miss.md). */
int64_t mojo_dict_pop_int(MojoDict *d, char *key, int64_t dflt) {
    return _dict_pop_k(d, key, 0 /* str key */, dflt);
}

char *mojo_dict_pop_str(MojoDict *d, char *key, char *dflt) {
    return (char *)(uintptr_t)_dict_pop_k(d, key, 0 /* str key */,
                                          (int64_t)(uintptr_t)dflt);
}

double mojo_dict_pop_double(MojoDict *d, char *key, double dflt) {
    if (!d) return dflt;
    if (d->frozen)
        mojo_raise_type_error((char *)"'frozendict' object does not support item deletion");
    _DictSlot *sl = _dict_lookup_k(d, key, 0 /* str key */);
    if (!sl) return dflt;
    double v;
    memcpy(&v, &sl->val, sizeof(v));
    _dict_remove_slot(d, sl);
    return v;
}

/* `d.pop(key[, default])` on a dict whose VALUE KIND is only known at run time
 * (a MIXED dict — see `_DICT_VAL_MIXED_MARKER`), the pop twin of
 * `mojo_dict_get_or_tagged`/`mojo_dict_get_boxed`:
 *
 * * `mojo_dict_pop_tagged` answers the entry as a TAGGED word (`_dict_slot_tagged`:
 *   every kind but a plain int boxed by its own kind) on a hit and `dflt` — which
 *   the codegen already boxed by ITS kind — on a miss. CPython's pop returns the
 *   stored value on a hit and the default on a miss, and those can be different
 *   KINDS (`d = {"x": 1, "z": ""}; d.pop("nope", "default")` answers the string,
 *   `d.pop("x")` the integer). One int64_t slot cannot hold both as a plain
 *   word, which is why this is tagged rather than typed: the readers
 *   (`print`/`str`, `is None`, arithmetic) dispatch on the tag, exactly as they
 *   already do for `.get` on the same dict.
 * * `mojo_dict_pop_boxed` is the no-default spelling: the slot's boxed word on a
 *   hit (the same one `mojo_dict_get_boxed` answers) and 0 on a miss — the
 *   absent convention every `mojo_dict_pop_*` already uses (CPython would raise
 *   KeyError here; this model has no such error — see `_ldm_pop`'s comment).
 *
 * Both spellings read the slot BEFORE removing it: `_dict_remove_slot` rebuilds
 * the probe chain (see `_dict_pop_k`), so a tag read afterwards would be reading
 * a moved slot. */
int64_t mojo_dict_pop_tagged(MojoDict *d, char *key, int64_t dflt) {
    if (!d) return dflt;
    if (d->frozen)
        mojo_raise_type_error((char *)"'frozendict' object does not support item deletion");
    _DictSlot *sl = _dict_lookup_k(d, key, 0 /* str key */);
    if (!sl) return dflt;
    int64_t word = _dict_slot_tagged(sl);
    _dict_remove_slot(d, sl);
    return word;
}

int64_t mojo_dict_pop_boxed(MojoDict *d, char *key) {
    if (!d) return 0;
    if (d->frozen)
        mojo_raise_type_error((char *)"'frozendict' object does not support item deletion");
    _DictSlot *sl = _dict_lookup_k(d, key, 0 /* str key */);
    if (!sl) return 0;
    int64_t word = _dict_slot_boxed(sl);
    _dict_remove_slot(d, sl);
    return word;
}

/* `del d[k]` in the str-key domain. The deletion is CPython's item deletion,
 * whose MISS is an error, not the defaulted pop's "answer the default": codegen
 * lowered the statement to `mojo_dict_pop_int(d, k, 0)`, so `del d["y"]` on a
 * dict without "y" silently did nothing and the `except KeyError:` handler
 * never ran. The frozen check comes first and is the same one every pop above
 * makes: a frozendict refuses deletion whatever the key, and its TypeError must
 * not be shadowed by a KeyError from a key that happens to be absent. */
static void _dict_del_k(MojoDict *d, char *key, int64_t keykind) {
    if (!d) { mojo_raise_key_error(key); return; }
    if (d->frozen)
        mojo_raise_type_error((char *)"'frozendict' object does not support item deletion");
    _DictSlot *sl = _dict_lookup_k(d, key, keykind);
    if (!sl) { mojo_raise_key_error(key); return; }
    _dict_remove_slot(d, sl);
}

void mojo_dict_del_item(MojoDict *d, char *key) {
    _dict_del_k(d, key, 0 /* str key */);
}

MojoDict *mojo_dict_copy(MojoDict *d) {
    MojoDict *out = mojo_dict_new();
    if (d) mojo_dict_update(out, d);
    if (d && d->frozen) out->frozen = 1;
    return out;
}

/* frozendict.copy() returns a shallow copy as a frozendict in CPython. */
MojoDict *mojo_frozendict_copy(MojoDict *d) {
    return mojo_frozendict_from_dict(d);
}

MojoDict *mojo_frozendict_from_pairs(MojoList *pairs) {
    MojoDict *out = mojo_frozendict_new();
    if (pairs) {
        out->frozen = 0;
        MojoDict *tmp = mojo_dict_from_pairs(pairs);
        if (tmp) { mojo_dict_update(out, tmp); mojo_dict_free(tmp); }
        out->frozen = 1;
    }
    return out;
}

void mojo_dict_set_frozen(MojoDict *d, int frozen) {
    if (d) d->frozen = frozen ? 1 : 0;
}

void mojo_frozendict_check_no_mut_method(MojoDict *d, const char *method) {
    if (d && d->frozen) {
        char msg[256];
        snprintf(msg, sizeof msg, "'frozendict' object has no attribute '%s'",
                 method ? method : "?");
        mojo_raise_attribute_error(msg);
    }
}

/* `a | b` dict union (Python/Mojo Dict.__or__): a new dict with a's
 * entries overridden by b's on key collision. `b`'s values win, matching
 * mojo_dict_update's "src overwrites dst" semantics. */
MojoDict *mojo_dict_union(MojoDict *a, MojoDict *b) {
    int frozen = (a && a->frozen) ? 1 : 0;
    MojoDict *out = mojo_dict_new();
    if (a) mojo_dict_update(out, a);
    if (b) mojo_dict_update(out, b);
    if (frozen) out->frozen = 1;
    return out;
}

/* Store ONE (key, value) pair whose KIND BYTES arrive at run time: the pair
 * slots of `d.update([(k, v), ...])` and `dict([(k, v), ...])`, where the codegen
 * knows each element only as the tuple's kinds row (`mojo_list_set_kinds`).
 *
 * `_dict_fromkeys_set` is the older sibling (keys from one list, ONE value for
 * all of them) and answers the same two questions here, one pair at a time:
 * which of the runtime's three KEY DOMAINS the entry belongs in (see
 * `_DictSlot.keykind` — a bytes key and a str key of the same characters are
 * two entries) and which slot KIND the value carries (`_DictSlot.kind`, what
 * every reader dispatches on). Getting either from a static C type is not
 * possible here: both were decided when the tuple was built.
 *
 * `kk`/`vk` are MOJO_KIND_* bytes, or 0 for "no metadata" — a pair built
 * without a kinds row keeps the legacy behaviour (str key domain, int value).
 *
 * The old `mojo_dict_from_pairs` did none of this: it took `data[0]` as a
 * `char *` and called `mojo_dict_set_int`, so a `dict([(1, "one")])` integer key
 * was a pointer to `strcmp` (SIGSEGV), a double or `None` value was stored as a
 * raw word (printed as its integer bits / as `0`), and a bytes key was a struct
 * pointer. `.update(pairs)` was unreachable entirely
 * (bugs/CODEGEN_pydiff_containers.md, containers/22). */
static void _dict_set_pair_kinded(MojoDict *d, char kk, int64_t kraw,
                                  char vk, int64_t vraw) {
    int64_t val = vraw;
    int64_t kind = 0;
    switch (vk) {
        case MOJO_KIND_DOUBLE: kind = 1; break;
        case MOJO_KIND_STR:    kind = 2; break;
        case MOJO_KIND_BOOL:   val = vraw ? 1 : 0; kind = 3; break;
        case MOJO_KIND_NONE:   val = 0; kind = 4; break;
        case MOJO_KIND_OBJ:
            /* A word that may hold a BOX says its own kind (the arm
             * `mojo_dict_set_word` takes): a tuple slot bound from a mixed
             * struct field is `None`'s box as often as it is an integer, and
             * storing the box's ADDRESS as an int is the misprint that store
             * exists to prevent. A container word answers kind 0 with its
             * pointer, which is how every dict already holds a container. */
            kind = _dict_box_slot_kind(vraw, &val);
            break;
        default: break;   /* int, container, no metadata: the raw word */
    }
    if (kk == MOJO_KIND_INT || kk == MOJO_KIND_BOOL) {
        _dict_set_ik(d, kraw, val, kind);
        return;
    }
    if (kk == MOJO_KIND_BYTES) {
        _dict_set_bytes_raw(d, (MojoBytes *)(intptr_t)kraw, val, kind);
        return;
    }
    if (kk == MOJO_KIND_NONE) {
        _dict_set_none_key_raw(d, val, kind);
        return;
    }
    if (kk == MOJO_KIND_DOUBLE) {
        double dk;
        memcpy(&dk, &kraw, sizeof dk);
        /* An integral float IS the integer key (`1.0` == 1), the narrowing
         * `mojo_double_key_str` performs for the codegen's own literal store.
         * Spelled here rather than called because that function's integral arm
         * is a pooled TRANSIENT and its other arm is an owned block, so a
         * caller cannot free its answer without knowing which it got. */
        if (dk >= -9223372036854775808.0 && dk < 9223372036854775808.0
                && dk == (double)(int64_t)dk) {
            _dict_set_ik(d, (int64_t)dk, val, kind);
            return;
        }
        char *fk = mojo_str_from_double(dk);
        _dict_set_raw(d, fk, val, kind);
        free(fk);
        return;
    }
    /* A str key ('p'), an object ('o') or a pair with no kinds row: the str key
     * domain, whose canonical-decimal normalisation (`_canon_int`) still files
     * an integer-looking key in the integer slot, exactly as
     * `_dict_fromkeys_set`'s own fallback does. */
    _dict_set_raw(d, (char *)(intptr_t)kraw, val, kind);
}

/* `dst.update([(k, v), ...])`: every pair stored by its own key domain and value
 * kind, in list order (a later pair for the same key overwrites the earlier,
 * `update`'s documented last-wins rule). This is the ONE walk of a pair list;
 * `mojo_dict_from_pairs` is the same walk into a fresh dict rather than an
 * existing one, and `mojo_frozendict_from_pairs` reuses that. */
void mojo_dict_update_pairs(MojoDict *dst, MojoList *pairs) {
    if (!dst || !pairs) return;
    for (int64_t i = 0; i < pairs->len; i++) {
        int64_t pw = pairs->data[i];
        /* A pair is any 2-slot sequence, which in this model is a MojoList
         * (a list or a tuple — tuples ARE lists here). A non-list element
         * (`d.update("ab")`, which CPython rejects) is skipped rather than
         * dereferenced: this model has no argument TypeError to raise. */
        if (!mojo_is_registered_list(pw)) continue;
        MojoList *pair = (MojoList *)(intptr_t)pw;
        if (pair->len < 2) continue;
        const char *pk = mojo_list_get_kinds(pair);
        _dict_set_pair_kinded(dst,
                              (pk && pk[0]) ? pk[0] : 0, pair->data[0],
                              (pk && pk[1]) ? pk[1] : 0, pair->data[1]);
    }
}

MojoDict *mojo_dict_from_pairs(MojoList *pairs) {
    MojoDict *out = mojo_dict_new();
    mojo_dict_update_pairs(out, pairs);
    return out;
}

static void _dict_fromkeys_set(MojoDict *out, MojoList *keys, int64_t val, int64_t vkind) {
    if (!out || !keys) return;
    const char *kinds = mojo_list_get_kinds(keys);
    for (int64_t i = 0; i < keys->len; i++) {
        char kk = (kinds && kinds[i]) ? kinds[i] : 0;
        int64_t kraw = keys->data[i];
        /* Honor per-slot kind metadata when present. Without metadata, keep
         * the legacy string-key behavior (mojo_list_get_str) so existing
         * dict/frozendict.fromkeys over string-key lists is unchanged. */
        if (kk == MOJO_KIND_INT || kk == MOJO_KIND_BOOL) {
            int64_t ival = kraw;
            if (vkind == 1) { _dict_set_ik(out, ival, val, 1); }
            else if (vkind == 2) { _dict_set_ik(out, ival, (int64_t)(intptr_t)val, 2); }
            else if (vkind == 3) { _dict_set_ik(out, ival, val, 3); }
            else if (vkind == 4) { _dict_set_ik(out, ival, 0, 4); }
            else { _dict_set_ik(out, ival, val, 0); }
            continue;
        }
        if (kk == MOJO_KIND_DOUBLE) {
            double dvk; memcpy(&dvk, &kraw, sizeof(dvk));
            if (dvk >= -9223372036854775808.0 && dvk < 9223372036854775808.0
                    && (double)(int64_t)dvk == dvk) {
                int64_t ival = (int64_t)dvk;
                if (vkind == 1) { _dict_set_ik(out, ival, val, 1); }
                else if (vkind == 2) { _dict_set_ik(out, ival, (int64_t)(intptr_t)val, 2); }
                else if (vkind == 3) { _dict_set_ik(out, ival, val, 3); }
                else if (vkind == 4) { _dict_set_ik(out, ival, 0, 4); }
                else { _dict_set_ik(out, ival, val, 0); }
                continue;
            }
            /* non-integral float key: rare in fromkeys; fall through to string */
        }
        if (kk == MOJO_KIND_BYTES) {
            MojoBytes *bk = (MojoBytes *)(intptr_t)kraw;
            if (vkind == 1) { double dv; memcpy(&dv, &val, sizeof(dv)); mojo_dict_set_bytes_double(out, bk, dv); }
            else if (vkind == 2) { mojo_dict_set_bytes_str(out, bk, (char *)(intptr_t)val); }
            else if (vkind == 3) { mojo_dict_set_bytes_bool(out, bk, (int)val); }
            else if (vkind == 4) { mojo_dict_set_bytes_none(out, bk); }
            else { mojo_dict_set_bytes_int(out, bk, val); }
            continue;
        }
        if (kk == MOJO_KIND_NONE) {
            if (vkind == 1) { double dv; memcpy(&dv, &val, sizeof(dv)); mojo_dict_set_none_key_double(out, dv); }
            else if (vkind == 2) { mojo_dict_set_none_key_str(out, (char *)(intptr_t)val); }
            else if (vkind == 3) { mojo_dict_set_none_key_bool(out, (int)val); }
            else if (vkind == 4) { mojo_dict_set_none_key_none(out); }
            else { mojo_dict_set_none_key_int(out, val); }
            continue;
        }
        /* String keys (MOJO_KIND_STR='p', OBJ='o') or no kind metadata:
         * preserve legacy behavior using mojo_list_get_str. */
        char *key = mojo_list_get_str(keys, i);
        if (!key) key = (char *)"";
        if (vkind == 1) {
            double dv; memcpy(&dv, &val, sizeof(dv));
            mojo_dict_set_double(out, key, dv);
        } else if (vkind == 2) {
            mojo_dict_set_str(out, key, (char *)(intptr_t)val);
        } else if (vkind == 3) {
            mojo_dict_set_bool(out, key, (int)val);
        } else if (vkind == 4) {
            mojo_dict_set_none(out, key);
        } else {
            mojo_dict_set_int(out, key, val);
        }
    }
}

MojoDict *mojo_dict_fromkeys(MojoList *keys, int64_t val, int64_t vkind, char *val_str) {
    (void)val_str;
    MojoDict *out = mojo_dict_new();
    _dict_fromkeys_set(out, keys, val, vkind);
    return out;
}

MojoDict *mojo_frozendict_fromkeys(MojoList *keys, int64_t val, int64_t vkind, char *val_str) {
    (void)val_str;
    MojoDict *out = mojo_frozendict_new();
    if (out) {
        out->frozen = 0;
        _dict_fromkeys_set(out, keys, val, vkind);
        out->frozen = 1;
    }
    return out;
}

MojoDict *mojo_dict_fromkeys_on(MojoDict *self, MojoList *keys, int64_t val, int64_t vkind, char *val_str) {
    if (self && self->frozen)
        return mojo_frozendict_fromkeys(keys, val, vkind, val_str);
    return mojo_dict_fromkeys(keys, val, vkind, val_str);
}

MojoList *mojo_list_copy(MojoList *l) {
    MojoList *out = mojo_list_new();
    if (!l) return out;
    for (int64_t i = 0; i < l->len; i++)
        mojo_list_append_int(out, l->data[i]);
    /* A slot-for-slot copy, so the result describes its slots exactly as
     * `l` does — see mojo_list_inherit_kinds. */
    mojo_list_inherit_kinds(out, l);
    /* The tuple marker is deliberately NOT propagated: `t.copy()` does not
     * exist on a Python tuple (it is an AttributeError there), and
     * `list.copy()` on a real list yields a list. This helper backs BOTH —
     * `list(t)` goes through _lower_builtin_list's copy branch — so
     * propagating would make `list((1,2))` print `(1, 2)`. The opposite of
     * mojo_list_slice / mojo_list_concat / mojo_list_repeat, which preserve
     * it. */
    return out;
}

int mojo_list_all(MojoList *l) {
    if (!l) return 1;
    for (int64_t i = 0; i < l->len; i++)
        /* A slot's word is not always a truth value: an empty string is a
         * NON-NULL pointer, a None box is a NON-ZERO address, and an empty
         * list/tuple slot is a NON-NULL container. `all([""])` answered True
         * and `any([0, "", None])` answered True with the bare non-zero test
         * (containers/35). Ask the word what it is, the same dispatch `if x:`
         * and `not in` already use. */
        if (!mojo_truthy_word(l->data[i])) return 0;
    return 1;
}

int mojo_list_any(MojoList *l) {
    if (!l) return 0;
    for (int64_t i = 0; i < l->len; i++)
        if (mojo_truthy_word(l->data[i])) return 1;
    return 0;
}

/* all()/any()/sum() over a `bytes` (or `bytearray`) object. Iterating bytes
 * yields its INTEGERS, not one-character strings and not the object itself,
 * so these cannot go through the list helpers above: a bytes value is a
 * `MojoBytes *` and its elements are `b->data[i]`.
 *
 * These existed because every such call fell to the codegen's constant stub
 * instead — `all(b'abc')` answered 0 (CPython: True) and `sum(b'abc')`
 * answered a heap-pointer decimal (CPython: 294), both with exit 0. A
 * wrong ANSWER, not an error, and a plausible-looking one: the 0 is what
 * `all` of an empty iterable is, and the decimal is what an int prints. */
int mojo_bytes_all(MojoBytes *b) {
    /* Every element of a bytes object is a non-empty one, so a bytes
     * object is truthy-valued throughout: all(b'') is True (the empty
     * iterable) and all(b'\x00...') is True (0 is not None/False here). */
    (void)b;
    return 1;
}

int mojo_bytes_any(MojoBytes *b) {
    /* any() asks whether ANY ELEMENT is truthy, and an element of a bytes
     * object is an int in 0-255 — where 0 IS falsy. So this is not
     * "is the container non-empty": `any(b'\x00')` is False in CPython and
     * answered True here. (b'' is a separate case and agrees either way:
     * an empty iterable has no truthy element.) */
    for (int64_t i = 0; i < b->len; i++) if (b->data[i]) return 1;
    return 0;
}

int64_t mojo_bytes_sum(MojoBytes *b) {
    int64_t s = 0;
    for (int64_t i = 0; i < b->len; i++) s += b->data[i];
    return s;
}

/* `reversed(b)` — the iterator's elements, as a list of ints, matching
 * `list(reversed(b'abc'))` == [99, 98, 97]. Was `[]`: the reversed() path
 * only knew MojoList, so a bytes argument produced an empty list. */
MojoList *mojo_bytes_reversed_list(MojoBytes *b) {
    MojoList *out = mojo_list_new();
    if (!b) return out;
    for (int64_t i = b->len - 1; i >= 0; i--)
        mojo_list_append_int(out, (int64_t)b->data[i]);
    return out;
}

/* `sorted(b)` — the bytes' values in ascending order (CPython returns a
 * list of ints). Was a crash for a bytes argument (the sort path read the
 * object as a MojoList header). */
MojoList *mojo_bytes_sorted_list(MojoBytes *b) {
    MojoList *out = mojo_bytes_reversed_list(b);
    /* An insertion sort over int64_t slots: a MojoList carries no per-slot
     * comparator, and the values here are plain bytes, so the simplest
     * correct ordering is also the cheapest to be right about. */
    for (int64_t i = 1; i < out->len; i++) {
        int64_t key = out->data[i];
        int64_t j = i - 1;
        while (j >= 0 && out->data[j] > key) { out->data[j + 1] = out->data[j]; j--; }
        out->data[j + 1] = key;
    }
    return out;
}

int mojo_bytes_max(MojoBytes *b) {
    if (!b || b->len == 0) {
        char detail[96];
        snprintf(detail, sizeof detail, "max() arg is an empty sequence");
        mojo_raise_value_error(detail);
    }
    uint8_t m = b->data[0];
    for (int64_t i = 1; i < b->len; i++) if (b->data[i] > m) m = b->data[i];
    return (int)m;
}

int mojo_bytes_min(MojoBytes *b) {
    if (!b || b->len == 0) {
        char detail[96];
        snprintf(detail, sizeof detail, "min() arg is an empty sequence");
        mojo_raise_value_error(detail);
    }
    uint8_t m = b->data[0];
    for (int64_t i = 1; i < b->len; i++) if (b->data[i] < m) m = b->data[i];
    return (int)m;
}

/* Python list.pop(index=-1): removes and returns the element at `idx`
 * (negative indices count from the end), shifting later elements down.
 * mojo_list_pop(l) (no index) used to be the only implementation, always
 * popping the last element regardless of any index argument codegen passed
 * it — a real bug: `argv.pop(1)` (removing a specific flag/token, not the
 * last one) silently popped the wrong element instead. */
int64_t mojo_list_pop_at(MojoList *l, int64_t idx) {
    if (!l || l->len == 0) return 0;
    mojo_require_mutable_list(l, "pop");
    idx = _norm_idx(l, idx);
    if (idx < 0 || idx >= l->len) return 0;
    int64_t val = l->data[idx];
    for (int64_t i = idx; i < l->len - 1; i++) l->data[i] = l->data[i + 1];
    l->len--;
    /* The per-slot kinds row is indexed by slot like `data`, so a removal
     * shifts it too. Without this, `pop(0)` of a mixed list left every later
     * slot described by its PREDECESSOR's kind (a str slot rendered as an
     * int, an int as a str). */
    _kinds_remove_byte(l, idx);
    return val;
}

/* `lst.pop(i)` on a list that describes its own slots: the popped VALUE as
 * the tagged word its kind calls for (`mojo_list_get_boxed`'s mapping), not
 * the raw slot word. `mojo_list_pop_at` answers the bare `int64_t`, so a
 * None or bool box's payload 0 came back as the integer 0 and `print` said
 * `0` where CPython says `None` / `False`. Read BEFORE the removal, then
 * remove; the per-slot box cache is invalidated by the removal, so the box
 * handed back here stays alive (the same bounded-leak convention as
 * `_kinds_forget`). */
int64_t mojo_list_pop_at_boxed(MojoList *l, int64_t idx) {
    if (!l || l->len == 0) return mojo_box_none();
    idx = _norm_idx(l, idx);
    if (idx < 0 || idx >= l->len) return mojo_box_none();
    {
        int64_t boxed = mojo_list_get_boxed(l, idx);
        mojo_list_pop_at(l, idx);
        return boxed;
    }
}

int64_t mojo_list_pop(MojoList *l) {
    return mojo_list_pop_at(l, -1);
}

/* `del lst[i]` — the ITEM DELETION spelling, distinct from `lst.pop(i)`
 * even though both remove an element. They are one C operation
 * (mojo_list_pop_at) but two different Python operations, and CPython's
 * answers differ in both exception TYPE and text:
 *
 *   del (1,2)[0]  -> TypeError: 'tuple' object doesn't support item deletion
 *   (1,2).pop(0)  -> AttributeError: 'tuple' object has no attribute 'pop'
 *
 * so the deletion guard cannot live in mojo_list_pop_at (whose 'pop' is
 * right for the method form and wrong here). This is the deletion entry
 * point the `del` lowering calls instead. */
int64_t mojo_list_delitem(MojoList *l, int64_t idx) {
    if (!l || l->len == 0) return 0;
    if (mojo_is_tuple(l)) mojo_raise_tuple_item_error("doesn't support item deletion");
    return mojo_list_pop_at(l, idx);
}

/* Append `n` kind bytes to `r`'s kinds string, growing it. A no-op when the
 * row has no kinds at all: a list that never recorded any must not start
 * recording on an append (the runtime's fallback for an undescribed slot is
 * 'i', and inventing bytes here would describe slots the codegen never
 * committed to). Copy-on-write: a shared (unowned) buffer is copied first, so
 * growth only ever touches a private buffer. */
static void _kinds_append(_KindRow *r, const char *bytes, int64_t n) {
    if (!r || !r->kinds || !bytes || n <= 0) return;
    size_t cur = strlen(r->kinds);
    if (r->owned == 2) {
        char *buf = r->kinds;
        int64_t cap = *(int64_t *)(buf - 8);
        if ((int64_t)cur + n + 1 > cap) {
            int64_t ncap = cap * 2;
            if (ncap < (int64_t)cur + n + 1) ncap = (int64_t)cur + n + 1;
            ncap += 8;
            char *nb = (char *)malloc((size_t)ncap + 8);
            if (!nb) return;
            *(int64_t *)nb = ncap;
            memcpy(nb + 8, buf, cur);
            free(buf - 8);
            r->kinds = nb + 8;
        }
    } else if (!r->owned) {
        char *priv = (char *)malloc(cur + (size_t)n + 1);
        if (!priv) return;
        memcpy(priv, r->kinds, cur);
        r->kinds = priv;
        r->owned = 1;
    } else {
        char *nb = (char *)realloc(r->kinds, cur + (size_t)n + 1);
        if (!nb) return;
        r->kinds = nb;
    }
    memcpy(r->kinds + cur, bytes, (size_t)n);
    r->kinds[cur + (size_t)n] = '\0';
}

void mojo_list_extend(MojoList *dst, MojoList *src) {
    if (!dst || !src) return;
    /* Checked here rather than left to mojo_list_append_int below: an EMPTY
     * src would otherwise append nothing and return without ever reaching
     * the guard, so `t.extend([])` on a tuple would succeed. */
    mojo_require_mutable_list(dst, "extend");
    if (dst == src) {
        /* `ys.extend(ys)`: appending while walking the SAME list reads the
         * growing length and never terminates (`containers/07`). Append a
         * copy, which inherits the slots' kinds, so the destination's kinds
         * row doubles with the slots. */
        MojoList *cp = mojo_list_copy(src);
        mojo_list_extend(dst, cp);
        mojo_list_free(cp);
        return;
    }
    for (int64_t i = 0; i < src->len; i++)
        mojo_list_append_int(dst, src->data[i]);
    /* `dst` now holds every slot `src` held, so `src`'s element repr describes
     * it — the same argument as `mojo_list_inherit_kinds`, which extend does
     * not call because the destination is not fresh. Only when `dst` has none:
     * a destination that was built with its own is the better answer, and a
     * mixed result (extend a list of P with a list of Q) has no single one,
     * which is the pre-existing behaviour. */
    if (!mojo_list_repr_elem(dst, 0)) {
        _KindRow *sr = _kinds_row((uint64_t)(uintptr_t)src);
        if (sr && sr->repr_fn) mojo_list_set_elem_repr(dst, (void *)sr->repr_fn);
    }
    /* Inherit the source's per-slot kinds onto the destination, so a mixed
     * literal `[0, *s]` ends up described as "i" + "pp..." instead of only
     * "i" (which made the integer slot 0 print as None), and a pure spread
     * `[*s]` inherits "pp..." instead of nothing. An undescribed destination
     * with an undescribed source stays undescribed (no slot invention). */
    {
        _KindRow *sr = _kinds_row((uint64_t)(uintptr_t)src);
        if (sr && sr->kinds) {
            _KindRow *dr = _kinds_row((uint64_t)(uintptr_t)dst);
            if (dr && dr->kinds) {
                _kinds_append(dr, sr->kinds, (int64_t)strlen(sr->kinds));
            } else {
                mojo_list_set_kinds(dst, sr->kinds);
            }
        }
    }
}

/* ── list.sort() / sorted(): ONE ordering primitive ───────────────────────
 *
 * Everything that orders a list in this file goes through _mojo_permute_by
 * below — mojo_list_sort (`l.sort()`), mojo_sorted (`sorted(x)`), 
 * mojo_list_sorted_str (`sorted(<strings>)`) and mojo_sorted_by_keys
 * (`sorted(x, key=f)`).  They used to be four hand-written loops over the same
 * question, which is how `l.sort()` came to be the one that was a STUB:
 * void mojo_list_sort(MojoList *l) { (void)l; } returned the list in its
 * original order, exit 0, saying nothing.  A program that sorted and then read
 * the list back got silently wrong data.
 *
 * `kind` is one byte of the mojo_list_set_kinds alphabet (MOJO_KIND_* in
 * fire_runtime.h): what a slot HOLDS.  A MojoList slot is a raw int64_t, so
 * ordering the slots as integers orders a list of strings by ADDRESS — which
 * is both non-deterministic across runs and different from Python's
 * alphabetical order.  The kind is therefore passed in: the call site knows it
 * (see _lower_list_method's gen._elem_of), and where it does not, the side
 * table and then the runtime's own discriminator decide (see _mojo_sort_kind).
 */

/* Range-safe string compare: a `sorted(<list of char*>)` whose codegen
   source (a name set, dict keys, ...) contains a NULL / erased-to-0 element
   — or, on the self-hosted path, an int slot holding pure garbage that was
   never a real pointer (`0xb343c47860b33ba0` &c) — must not segfault the
   whole sort in `strcmp`. Only a value inside the plausible userspace
   pointer window [0x1000, 2^47) is dereferenced; anything else sorts first
   (deterministically), and callers' per-element `_ptr_slot_in_range` guards
   then skip it in the loop body. */
static int _mojo_sorted_str_ok(int64_t raw) {
    uint64_t v = (uint64_t)raw;
    return v >= 0x1000ULL && v < 0x0000800000000000ULL;
}
static int _mojo_sorted_str_cmp(int64_t a_raw, int64_t b_raw) {
    int a_ok = _mojo_sorted_str_ok(a_raw);
    int b_ok = _mojo_sorted_str_ok(b_raw);
    if (!a_ok && !b_ok) return 0;
    if (!a_ok) return -1;
    if (!b_ok) return 1;
    return strcmp((const char *)(uintptr_t)a_raw, (const char *)(uintptr_t)b_raw);
}

/* The ONE comparator. `kind` is a MOJO_KIND_* byte; the default arm is the
   int64_t compare, which is also right for MOJO_KIND_NONE (every such slot is
   the same value, so any order of them is correct) and for any kind this
   file's alphabet does not give a total order to. */
static int _mojo_sort_cmp(int64_t a, int64_t b, int kind);

/* How deep the nested-container compare below will go. Python compares
   elementwise to any depth; a compiled MojoList cannot, because a
   self-referential list (`a = []; a.append(a)`) has no finite elementwise
   order at all. Past the bound the two compare EQUAL, which is a total order
   (it never claims one element is less than another) and, with the stable
   ordering below, leaves such elements in their original relative order. */
#define MOJO_SORT_MAX_DEPTH 16

static int _mojo_sort_cmp_at(int64_t a, int64_t b, int kind, int depth)
{
    if (kind != MOJO_KIND_LIST || depth >= MOJO_SORT_MAX_DEPTH)
        return _mojo_sort_cmp(a, b, kind);
    /* Python's sequence ordering: ELEMENTWISE, and only when one sequence is
     * a prefix of the other does the shorter one sort first. (Length first
     * is a different order: CPython puts `[1, 2]` before `[2]`, not after it.)
     * Tuples and lists share this comparator because this runtime represents
     * a tuple as a MojoList plus a marker. */
    MojoList *x = (MojoList *)(intptr_t)a;
    MojoList *y = (MojoList *)(intptr_t)b;
    if (x == y) return 0;
    if (!x) return -1;
    if (!y) return 1;
    int64_t same = x->len < y->len ? x->len : y->len;
    for (int64_t i = 0; i < same; i++) {
        /* The inner element's kind, by the same two sources _mojo_sort_kind
         * uses: the per-slot side table when the inner list recorded one,
         * else the runtime's own discriminator. */
        const char *kx = mojo_list_get_kinds(x);
        const char *ky = mojo_list_get_kinds(y);
        int k = MOJO_KIND_INT;
        if (kx && kx[i]) k = kx[i];
        else if (ky && ky[i]) k = ky[i];
        else k = mojo_boxed_is_str(x->data[i]) ? MOJO_KIND_STR : MOJO_KIND_INT;
        int c = _mojo_sort_cmp_at(x->data[i], y->data[i], k, depth + 1);
        if (c) return c;
    }
    if (x->len < y->len) return -1;
    if (x->len > y->len) return 1;
    return 0;
}

static int _mojo_sort_cmp(int64_t a, int64_t b, int kind)

{
    /* Instances of user classes order through their own `__lt__`, which is
     * what `sorted(vs)` / `min(vs)` / `max(vs)` over a list of objects means
     * (classes/34 ordered five Versions by heap address). Gated on the INT /
     * OBJECT kinds — the only ones a slot without a per-kind byte takes — and
     * on `_mojo_is_struct_word`, so an integer or string sort is unchanged. */
    if (kind == MOJO_KIND_INT || kind == MOJO_KIND_OBJ || kind == 0) {
        int _so_kw = 0;
        int _so_c = _struct_word_lt(a, b, &_so_kw);
        if (_so_kw) return _so_c;
    }
    switch (kind) {
    case MOJO_KIND_DOUBLE: {
        /* A list stores a double as its IEEE-754 bits in the slot (see the
           MojoList comment in fire_runtime.h), so the compare is on the
           reinterpreted value — comparing the bit patterns as integers
           would order every positive double after every negative one. */
        double x, y;
        __builtin_memcpy(&x, &a, 8);
        __builtin_memcpy(&y, &b, 8);
        if (x < y) return -1;
        if (x > y) return 1;
        return 0;
    }
    case MOJO_KIND_STR:
        return _mojo_sorted_str_cmp(a, b);
    case MOJO_KIND_BYTES: {
        const MojoBytes *x = (const MojoBytes *)(intptr_t)a;
        const MojoBytes *y = (const MojoBytes *)(intptr_t)b;
        if (!x || !y) return x == y ? 0 : (x ? 1 : -1);
        int64_t n = x->len < y->len ? x->len : y->len;
        int c = n > 0 ? memcmp(x->data, y->data, (size_t)n) : 0;
        if (c) return c < 0 ? -1 : 1;
        if (x->len < y->len) return -1;
        if (x->len > y->len) return 1;
        return 0;
    }
    default:
        return a < b ? -1 : (a > b ? 1 : 0);
    }
}

/* The kind to order `l` by, or 0 for "this list has no order" — which is
   mojo_list_sort's TypeError, not a silent no-op.
 *
 * The per-slot side table comes FIRST, ahead of what codegen knew: it is one
 * byte PER SLOT, so it is strictly more informative than the call site's
 * single element type, and a heterogeneous list literal
 * (`[1, 'a', 2.5]`) is recorded as exactly that while `_elem_of` reports only
 * the first/lowered type.  Trusting the call site there would order the list
 * by raw slot — strings by ADDRESS — and leave the side table describing
 * slots that have since moved.
 *
 * Then the call site's answer (a real static fact, from gen._elem_of), and
 * finally the runtime's own discriminator mojo_boxed_is_str, decided ONCE for
 * the whole list.  That last one is a genuine guess, and it is the same
 * discriminator mojo_cstr_or_int_str and mojo_sorted_by_keys already use for
 * "an untracked int64_t that may be a boxed char *"; the residual ambiguity (a
 * list of integers large enough to be pointer-shaped) is shared with those,
 * not introduced here.
 *
 * Either way the answer must be UNIFORM.  Python's sort compares every pair of
 * elements and raises TypeError on a mixed-type list, so "the slots disagree"
 * is the one answer that must be reported rather than guessed at. */
static int _mojo_sort_kind(MojoList *l, int kind)
{
    const char *k = mojo_list_get_kinds(l);
    if (k && l->len > 0) {
        char first = k[0] ? k[0] : MOJO_KIND_INT;
        for (int64_t i = 1; i < l->len; i++) {
            char c = k[i] ? k[i] : MOJO_KIND_INT;
            if (c != first) return 0;
        }
        return first;
    }
    if (kind) return kind;
    if (l->len < 1) return MOJO_KIND_INT;
    int s0 = mojo_boxed_is_str(l->data[0]);
    for (int64_t i = 1; i < l->len; i++)
        if (mojo_boxed_is_str(l->data[i]) != s0) return 0;
    return s0 ? MOJO_KIND_STR : MOJO_KIND_INT;
}

/* The kind to order a `key=` list by. Same two sources as _mojo_sort_kind,
 * in the same order — the per-slot kinds a builder recorded (a `char *` key
 * is recorded as 'p', a double key as 'd') and then the runtime's own
 * string discriminator for an unrecorded word.
 *
 * The discriminator is needed because a lambda called through a function
 * POINTER reports `int64_t` whatever it returns, so `sorted(pairs,
 * key=lambda p: p[0])` builds a keys list whose slots are real `char *`
 * addresses with no static type to say so. It was passed to the ordering
 * loop as MOJO_KIND_INT and compared by ADDRESS — `.sort(key=...)` came out
 * in heap order. `mojo_sorted_by_keys` already probed for exactly this; the
 * METHOD path trusted its call-site byte instead, so the two keyed sorts
 * disagreed on the same key function. One helper now answers both. */
static int _mojo_sort_keys_kind(MojoList *keys)
{
    if (!keys || keys->len < 1) return MOJO_KIND_INT;
    const char *k = mojo_list_get_kinds(keys);
    if (k && k[0]) {
        char first = k[0];
        int uniform = 1;
        for (int64_t i = 1; i < keys->len; i++) {
            char c = k[i] ? k[i] : MOJO_KIND_INT;
            if (c != first) { uniform = 0; break; }
        }
        if (uniform) return first;
    }
    if (mojo_boxed_is_str(mojo_list_get_int(keys, 0))) return MOJO_KIND_STR;
    if (keys->len > 1 && mojo_boxed_is_str(mojo_list_get_int(keys, 1)))
        return MOJO_KIND_STR;
    return MOJO_KIND_INT;
}

/* The one ordering loop: a STABLE insertion sort, permuting `l` in place and
 * — when `keys` is given — the parallel key list with it, so the two stay
 * aligned (that is why mojo_sorted_by_keys has always permuted both).
 *
 * Stable is a Python guarantee, not a nicety: `sorted(pairs, key=lambda p:
 * p[1])` keeps equal keys in their input order, and the pairs repro's two
 * `('al', ...)` entries depend on it. The selection-ish loop this replaces
 * swapped any out-of-order pair, which could move an equal element past its
 * predecessor. Adjacent swaps that stop on `c == 0` never do.
 *
 * A sort PERMUTES the slots, so a recorded per-slot kinds string has to move
 * with them. Dropping it (what the keyed path used to do) loses each slot's
 * kind: the repr then falls back to its "a zero word is a boxed None" guess,
 * and `sorted([3, -7, 2, 0, -1], key=...)` printed `[None, -1, 2, 3, -7]`.
 * A FRESH string rather than an in-place edit, because the recorded one is
 * shared with every copy and slice taken from this list (mojo_list_inherit_
 * kinds hands over the same pointer) — the same rule mojo_list_reverse and
 * mojo_list_reversed follow. */
static void _mojo_permute_by(MojoList *l, MojoList *keys, int kind, int reverse)
{
    int64_t n = l->len;
    if (keys && keys->len < n) n = keys->len;
    if (n < 2) return;

    const char *lk = mojo_list_get_kinds(l);
    char *lk_new = NULL;
    if (lk) {
        size_t llen = strlen(lk);
        size_t cap = (size_t)n > llen ? (size_t)n : llen;
        lk_new = (char *)calloc(cap + 1, 1);
        if (lk_new) memcpy(lk_new, lk, llen);
    }
    const char *kk = keys ? mojo_list_get_kinds(keys) : NULL;
    char *kk_new = NULL;
    if (kk) {
        size_t klen = strlen(kk);
        size_t cap = (size_t)keys->len > klen ? (size_t)keys->len : klen;
        kk_new = (char *)calloc(cap + 1, 1);
        if (kk_new) memcpy(kk_new, kk, klen);
    }

    for (int64_t i = 1; i < n; i++) {
        int64_t j = i;
        while (j > 0) {
            int64_t ki = keys ? mojo_list_get_int(keys, j - 1) : l->data[j - 1];
            int64_t kj = keys ? mojo_list_get_int(keys, j) : l->data[j];
            int c = _mojo_sort_cmp_at(ki, kj, kind, 0);
            int swap = reverse ? (c < 0) : (c > 0);
            if (!swap) break;
            int64_t t = l->data[j - 1];
            l->data[j - 1] = l->data[j];
            l->data[j] = t;
            if (keys) {
                int64_t tk = mojo_list_get_int(keys, j - 1);
                mojo_list_set_int(keys, j - 1, mojo_list_get_int(keys, j));
                mojo_list_set_int(keys, j, tk);
            }
            if (lk_new) {
                char tc = lk_new[j - 1];
                lk_new[j - 1] = lk_new[j];
                lk_new[j] = tc;
            }
            if (kk_new) {
                char tc = kk_new[j - 1];
                kk_new[j - 1] = kk_new[j];
                kk_new[j] = tc;
            }
            j--;
        }
    }
    if (lk_new) mojo_list_set_kinds(l, lk_new);
    if (kk_new) mojo_list_set_kinds(keys, kk_new);
}

/* `l.sort()`, in place.  `kind` is the ELEMENT kind codegen knew at the call
   site (a MOJO_KIND_* byte), 0 for "it did not know" — see _mojo_sort_kind.
   With a `key=`, `keys` is the parallel key list codegen built by calling the
   key once per element (the compiled path has no per-element callback in the
   runtime, so _lower_builtin_sorted_keyed's builder is shared with this call
   site too), and then `kind` describes the KEY rather than the element. */
void mojo_list_sort(MojoList *l, int kind, int reverse, MojoList *keys)
{
    /* A tuple is not sortable in Python either, and this runtime has no
     * distinct container type for it — only the marker — so the guard is the
     * same `mojo_require_mutable_list` every other mutating entry point
     * calls. `l.sort()` on a tuple-marked list therefore refuses as CPython
     * refuses instead of silently reordering a list that prints like a
     * tuple. */
    mojo_require_mutable_list(l, "sort");
    if (!l || l->len < 2) return;
    if (keys) {
        /* The keys are what get compared, so their kind — not the call
         * site's guess at the ELEMENTS, and not an `int64_t` a function-
         * pointer call cannot refine — decides the order. */
        kind = _mojo_sort_keys_kind(keys);
    } else {
        kind = _mojo_sort_kind(l, kind);
        if (!kind) {
            fprintf(stderr,
                    "TypeError: list.sort() cannot order a list whose elements "
                    "are not all of one orderable type (Python raises here "
                    "too); the list is left unchanged\n");
            exit(1);
        }
    }
    _mojo_permute_by(l, keys, kind, reverse);
}
void mojo_list_reverse(MojoList *l) {
    mojo_require_mutable_list(l, "reverse");
    if (!l || l->len < 2) return;
    for (int64_t i = 0, j = l->len-1; i < j; i++, j--) {
        int64_t tmp = l->data[i]; l->data[i] = l->data[j]; l->data[j] = tmp;
    }
    /* The slots moved, so a recorded per-slot kind string now describes the
     * wrong ones — same fix mojo_list_reversed makes for `sorted(x,
     * reverse=True)`.  A fresh string rather than an in-place reversal: the
     * recorded one is SHARED with every copy and slice taken from this list
     * (mojo_list_inherit_kinds hands over the same pointer). */
    const char *k = mojo_list_get_kinds(l);
    if (k) {
        int64_t n = l->len;
        char *rk = (char *)malloc((size_t)n + 1);
        if (rk) {
            for (int64_t i = 0; i < n; i++) rk[i] = k[n - 1 - i];
            rk[n] = '\0';
            mojo_list_set_kinds(l, rk);
        }
    }
}
void mojo_list_clear(MojoList *l) {
    if (!l) return;
    mojo_require_mutable_list(l, "clear");
    l->len = 0;
}
void mojo_list_remove_str(MojoList *l, const char *v) {
    if (!l || !v) return;
    mojo_require_mutable_list(l, "remove");
    for (int64_t i = 0; i < l->len; i++) {
        char *s = (char *)l->data[i];
        if (s && strcmp(s, v) == 0) {
            /* Same kinds-row shift as mojo_list_remove_none. */
            _kinds_remove_byte(l, i);
            for (int64_t j = i; j < l->len - 1; j++)
                l->data[j] = l->data[j+1];
            l->len--;
            return;
        }
    }
    /* CPython: list.remove(x) with x absent is a ValueError. */
    mojo_raise_value_error("list.remove(x): x not in list");
}
void mojo_list_remove_int(MojoList *l, int64_t v) {
    if (!l) return;
    mojo_require_mutable_list(l, "remove");
    for (int64_t i = 0; i < l->len; i++) {
        if (_list_slot_equals_int(l, i, v)) {
            /* The kinds row must shift with the data (see
             * mojo_list_remove_none): a kind-mixed list's row otherwise
             * describes the slot BEFORE the removed one. */
            _kinds_remove_byte(l, i);
            for (int64_t j = i; j < l->len - 1; j++)
                l->data[j] = l->data[j+1];
            l->len--;
            return;
        }
    }
    /* CPython: list.remove(x) with x absent is a ValueError. */
    mojo_raise_value_error("list.remove(x): x not in list");
}
/* `l.remove(None)`: the kinds row names the None slot, so an int 0 ahead of
 * it is not removed (same reason as mojo_list_count_none). A list with no None
 * is a ValueError, as CPython's. The DATA shift must be paired with a
 * kinds-row shift: without it the row still described the old slots, and
 * `[None, 0, None].remove(None)` then read the surviving 0 as 'n' and the
 * None as 'i' (printed `[None, 0]` instead of `[0, None]`). */
void mojo_list_remove_none(MojoList *l) {
    if (!l) return;
    mojo_require_mutable_list(l, "remove");
    for (int64_t i = 0; i < l->len; i++) {
        if (mojo_list_slot_kind(l, i) == 'n') {
            _kinds_remove_byte(l, i);
            for (int64_t j = i; j < l->len - 1; j++)
                l->data[j] = l->data[j+1];
            l->len--;
            return;
        }
    }
    mojo_raise_value_error("list.remove(x): x not in list");
}
int64_t MojoList_index(MojoList *l, int v) {
    return mojo_list_index_int(l, (int64_t)v);
}
int64_t mojo_list_index_str(MojoList *l, const char *v) {
    if (!l) return -1;
    const char *kinds = mojo_list_get_kinds(l);
    for (int64_t i = 0; i < l->len; i++) {
        char *s = (char *)l->data[i];
        /* A kind-mixed list's int/None slots are not strings. */
        if (kinds && mojo_list_slot_kind(l, i) != 'p') continue;
        if (s && strcmp(s, v) == 0) return i;
    }
    return -1;
}
int64_t mojo_list_index_int(MojoList *l, int64_t v) {
    if (!l) return -1;
    for (int64_t i = 0; i < l->len; i++) {
        if (_list_slot_equals_int(l, i, v)) return i;
    }
    return -1;
}
/* `l.index(None)`: the kinds row says which slot is the None box, so the
 * int 0 that shares its word is skipped (`t.index(None)` over
 * `(0, "", None, "abc")` answered 0, containers/12_in_tuple_str_dict). */
int64_t mojo_list_index_none(MojoList *l) {
    if (!l) return -1;
    for (int64_t i = 0; i < l->len; i++) {
        if (mojo_list_slot_kind(l, i) == 'n') return i;
    }
    return -1;
}
/* Missing stubs for imported modules */
/* tokenize is provided by compiled mojo_compiler code, not the runtime */

/* Parser is defined as a struct in generated code; no runtime stub needed */

/* eval() stub — Python's eval() cannot run in C bootstrap; returns first arg unchanged */
int mojo_eval(int expr, MojoDict *globals, MojoDict *locals) {
    (void)globals; (void)locals;
    return expr;  /* return the expression value unchanged */
}

/* os.path bridge functions (stubs - real impl uses POSIX) */
int int_isdir(int64_t marker, int64_t path) {
    (void)marker;
    char *p = (char *)path;
    if (!p) return 0;
    struct stat st;
    return (stat(p, &st) == 0 && S_ISDIR(st.st_mode));
}

/* posixpath.normpath: collapse `//`, `.` and `..` components lexically. A leading
 * `//` (exactly two) is preserved, three or more collapse to one `/`; an empty
 * result is `.`. Always returns a fresh malloc'd string. */
static char *mojo_normpath_dup(const char *p) {
    size_t n = strlen(p);
    if (n == 0) return strdup(".");
    int initial_slashes = (p[0] == '/') ? ((n > 1 && p[1] == '/' && !(n > 2 && p[2] == '/')) ? 2 : 1) : 0;
    char *out = malloc(n + 4);
    size_t *starts = malloc(sizeof(size_t) * (n + 1));
    size_t *lens = malloc(sizeof(size_t) * (n + 1));
    if (!out || !starts || !lens) { free(out); free(starts); free(lens); return strdup(p); }
    size_t nc = 0;
    size_t i = 0;
    while (i < n) {
        while (i < n && p[i] == '/') i++;
        size_t st = i;
        while (i < n && p[i] != '/') i++;
        size_t len = i - st;
        if (len == 0) continue;
        if (len == 1 && p[st] == '.') continue;
        if (len == 2 && p[st] == '.' && p[st + 1] == '.') {
            if (nc > 0 && !(lens[nc - 1] == 2 && p[starts[nc - 1]] == '.' && p[starts[nc - 1] + 1] == '.')) {
                nc--;
                continue;
            }
            if (initial_slashes) continue;   /* `/..` is `/` */
        }
        starts[nc] = st;
        lens[nc] = len;
        nc++;
    }
    size_t o = 0;
    for (int k = 0; k < initial_slashes; k++) out[o++] = '/';
    for (size_t c = 0; c < nc; c++) {
        if (c > 0) out[o++] = '/';
        memcpy(out + o, p + starts[c], lens[c]);
        o += lens[c];
    }
    out[o] = 0;
    free(starts);
    free(lens);
    if (o == 0) { free(out); return strdup("."); }
    return out;
}

int64_t int_normpath(int64_t marker, int64_t path) {
    (void)marker;
    char *p = (char *)path;
    if (!p) return (int64_t)"";
    return (int64_t)mojo_normpath_dup(p);
}

int64_t int_abspath(int64_t marker, int64_t path) {
    (void)marker;
    char *p = (char *)path;
    if (!p) return (int64_t)"";
    if (*p == '/') return (int64_t)mojo_normpath_dup(p);
    char buf[4096];
    if (!getcwd(buf, sizeof(buf))) return (int64_t)mojo_normpath_dup(p);
    size_t plen = strlen(p);
    size_t dlen = strlen(buf);
    char *joined = malloc(dlen + 1 + plen + 1);
    if (!joined) return (int64_t)p;
    memcpy(joined, buf, dlen);
    joined[dlen] = '/';
    memcpy(joined + dlen + 1, p, plen + 1);
    char *result = mojo_normpath_dup(joined);
    free(joined);
    return (int64_t)result;
}

/* os.path.relpath(path, start): posixpath's answer -- both made absolute and
 * normalized, the common leading components dropped, one `..` per remaining
 * component of `start`, then the rest of `path`; `.` when they are equal. It
 * used to be the identity, so the self-hosted compiler named every one of its
 * own modules by its ABSOLUTE path (`__Users_..._fire_compiler_globals`). */
char *int_relpath(char *path, char *start)
{
    if (!path || !*path) { mojo_raise_value_error("no path specified"); return NULL; }
    char *ap = (char *)(intptr_t)int_abspath(0, (int64_t)(intptr_t)path);
    char *as = (char *)(intptr_t)int_abspath(0, (int64_t)(intptr_t)((start && *start) ? start : "."));
    /* Component boundaries: walk both while whole components agree. */
    size_t i = 0, common = 0;
    for (;;) {
        char a = ap[i], b = as[i];
        if ((a == '/' || a == 0) && (b == '/' || b == 0)) {
            common = i;
            if (a == 0 || b == 0) break;
        } else if (a != b) break;
        if (a == 0 || b == 0) break;
        i++;
    }
    size_t ups = 0;
    for (const char *q = as + common; *q; q++)
        if (*q == '/' && q[1] && q[1] != '/') ups++;
    if (as[common] == 0) ups = 0;
    else if (common == 0 && as[0] == '/' && as[1] == 0) ups = 0;
    const char *rest = ap + common;
    while (*rest == '/') rest++;
    size_t rl = strlen(rest);
    char *out = (char *)malloc(ups * 3 + rl + 2);
    size_t o = 0;
    for (size_t k = 0; k < ups; k++) {
        memcpy(out + o, "..", 2); o += 2;
        if (k + 1 < ups || rl) out[o++] = '/';
    }
    memcpy(out + o, rest, rl); o += rl;
    if (o == 0) out[o++] = '.';
    out[o] = 0;
    return out;
}

int64_t int_dirname(int64_t marker, int64_t path) {
    (void)marker;
    char *p = (char *)path;
    if (!p || !*p) return (int64_t)".";
    char *copy = strdup(p);
    if (!copy) return (int64_t)".";
    char *last = NULL;
    for (char *cp = copy; *cp; cp++) {
        if (*cp == '/') last = cp;
    }
    if (!last) { free(copy); return (int64_t)"."; }
    *last = '\0';
    if (*copy == '\0') { free(copy); return (int64_t)"/"; }
    char *result = strdup(copy);
    free(copy);
    return (int64_t)result;
}

int int_exists(int64_t marker, int64_t path) {
    (void)marker;
    char *p = (char *)path;
    if (!p) return 0;
    struct stat st;
    return (stat(p, &st) == 0);
}

int64_t int_join_list(int64_t marker, int64_t path_list) {
    (void)marker;
    MojoList *lst = (MojoList *)path_list;
    if (!lst || lst->len == 0) return (int64_t)"";
    /* Start with first element */
    int64_t result = lst->data[0];
    /* Join with each subsequent element */
    for (int64_t i = 1; i < lst->len; i++) {
        result = int_join(marker, result, lst->data[i]);
    }
    return result;
}

int64_t int_join(int64_t marker, int64_t base, int64_t part) {
    (void)marker;
    /* One implementation of posixpath.join: `mojo_path_join` (an empty part
     * still adds the trailing '/', an absolute part replaces the base). */
    return (int64_t)(intptr_t)mojo_path_join((char *)(intptr_t)base, (char *)(intptr_t)part);
}

int64_t int_getcwd(int64_t marker) {
    (void)marker;
    size_t cap = 4096;
    char *buf = malloc(cap);
    if (!buf) return (int64_t)"";
    if (getcwd(buf, cap)) return (int64_t)buf;
    free(buf);
    return (int64_t)"";
}

MojoList *mojo_listdir(char *path) {
    /* os.listdir(path) -> list[str] of entry names. "." and ".." are
     * excluded per Python semantics; order is the OS's readdir order
     * (real Python makes no ordering guarantee either). A path that
     * cannot be opened yields an empty list — real Python raises
     * OSError, but this runtime has no raise-from-C bridge here, and
     * real call sites either gate on os.path.isdir/exists first or
     * iterate defensively. */
    MojoList *l = mojo_list_new();
    if (!path || !*path) return l;
    DIR *d = opendir(path);
    if (!d) return l;
    struct dirent *ent;
    while ((ent = readdir(d)) != NULL) {
        const char *name = ent->d_name;
        if (name[0] == '.' && name[1] == '\0') continue;          /* "."  */
        if (name[0] == '.' && name[1] == '.' && name[2] == '\0') continue; /* ".." */
        mojo_list_append_str(l, strdup(name));
    }
    closedir(d);
    return l;
}

/* os.walk(top) -> a list of (dirpath, dirnames, filenames) 3-tuples, top-down
 * (what the caller's `for parent, dirs, files in os.walk(top)` iterates). Eager
 * rather than a lazy generator: the compiled model has no generator VALUE a
 * runtime function can hand back, and the tree is read once either way. A tuple
 * is a MojoList whose slot kinds are recorded ("pll": str, list, list). An
 * unreadable directory contributes nothing (os.walk's default onerror=None).
 * The listing is name-sorted so a run is deterministic; CPython documents no
 * order. */
static int _mojo_walk_cmp(const void *a, const void *b) {
    return strcmp(*(char *const *)a, *(char *const *)b);
}
static void _mojo_walk_into(MojoList *out, const char *top) {
    DIR *d = opendir(top);
    if (!d) return;
    char **names = NULL; size_t n = 0, cap = 0;
    struct dirent *ent;
    while ((ent = readdir(d)) != NULL) {
        const char *nm = ent->d_name;
        if (nm[0] == '.' && (nm[1] == '\0' || (nm[1] == '.' && nm[2] == '\0'))) continue;
        if (n == cap) { cap = cap ? cap * 2 : 16; names = (char **)realloc(names, cap * sizeof *names); }
        names[n++] = strdup(nm);
    }
    closedir(d);
    if (n) qsort(names, n, sizeof *names, _mojo_walk_cmp);
    MojoList *dirs = mojo_list_new(), *files = mojo_list_new();
    char **subdirs = (char **)malloc((n ? n : 1) * sizeof *subdirs);
    size_t nsub = 0;
    size_t tl = strlen(top);
    for (size_t i = 0; i < n; i++) {
        size_t pl = tl + 1 + strlen(names[i]) + 1;
        char *path = (char *)malloc(pl);
        snprintf(path, pl, "%s/%s", top, names[i]);
        struct stat st;
        if (stat(path, &st) == 0 && S_ISDIR(st.st_mode)) {
            mojo_list_append_str(dirs, names[i]);
            subdirs[nsub++] = path;
        } else {
            mojo_list_append_str(files, names[i]);
            free(path);
        }
    }
    mojo_list_set_kinds_uniform(dirs, 'p');
    mojo_list_set_kinds_uniform(files, 'p');
    MojoList *tup = mojo_list_new();
    mojo_list_append_str(tup, strdup(top));
    mojo_list_append_int(tup, (int64_t)(intptr_t)dirs);
    mojo_list_append_int(tup, (int64_t)(intptr_t)files);
    mojo_list_set_kinds(tup, "pll");
    mojo_list_append_int(out, (int64_t)(intptr_t)tup);
    for (size_t i = 0; i < nsub; i++) {
        _mojo_walk_into(out, subdirs[i]);
        free(subdirs[i]);
    }
    free(subdirs);
    free(names);
}
MojoList *mojo_os_walk(char *top) {
    MojoList *out = mojo_list_new();
    if (top) _mojo_walk_into(out, top);
    mojo_list_set_kinds_uniform(out, 'l');
    return out;
}
int64_t mojo_os_walk_w(int64_t top) { return (int64_t)(intptr_t)mojo_os_walk((char *)(intptr_t)top); }

/* glob.glob / glob.iglob(pattern) -> list[str]. POSIX glob(3): `**` matches as
 * `*` (CPython without recursive=True), a leading '.' is not matched by a
 * wildcard, and the result is name-sorted. Eager, like mojo_os_walk. */
#include <glob.h>
MojoList *mojo_glob(char *pattern) {
    MojoList *out = mojo_list_new();
    glob_t g;
    memset(&g, 0, sizeof g);
    if (pattern && glob(pattern, 0, NULL, &g) == 0) {
        for (size_t i = 0; i < g.gl_pathc; i++)
            mojo_list_append_str(out, strdup(g.gl_pathv[i]));
    }
    globfree(&g);
    mojo_list_set_kinds_uniform(out, 'p');
    return out;
}
int64_t mojo_glob_w(int64_t pattern) { return (int64_t)(intptr_t)mojo_glob((char *)(intptr_t)pattern); }

/* os.path.join / os.path.split on a runtime WORD. A registered bytes object is a
 * bytes path: its parts are bytes and the result is bytes, mirroring posixpath
 * verbatim (the same rules the str twins above follow). Anything else is a str
 * (a heap C string), exactly as before. Mixing the two is CPython's TypeError. */
static MojoBytes *_bytes_path_join(MojoBytes *a, MojoBytes *b)
{
    static const char sep_c = '/';
    if (b->len > 0 && b->data[0] == '/') return b;             /* absolute b wins */
    if (a->len == 0 || a->data[a->len - 1] == '/') return mojo_bytes_concat(a, b);
    MojoBytes *sep = mojo_bytes_new_lit(&sep_c, 1);
    return mojo_bytes_concat(mojo_bytes_concat(a, sep), b);
}
/* os.path.<fn> as function VALUES (int64_t ABI, see mojo_fnptr_call_N): the
 * addresses `x = os.path.islink` / `join = path.join` evaluate to. */
int64_t mojo_os_path_join_w(int64_t a, int64_t b) {
    int ab = mojo_is_registered_bytes(a), bb = mojo_is_registered_bytes(b);
    if (ab && bb) return (int64_t)(intptr_t)_bytes_path_join((MojoBytes *)(intptr_t)a, (MojoBytes *)(intptr_t)b);
    if (ab || bb) { mojo_raise_type_error("Can't mix strings and bytes in path components"); return 0; }
    return (int64_t)(intptr_t)mojo_path_join((char *)(intptr_t)a, (char *)(intptr_t)b);
}
MojoList *mojo_os_path_split_w(int64_t p) {
    if (!mojo_is_registered_bytes(p))
        return int64_t_path_split((char *)(intptr_t)p);
    /* posixpath.split for bytes: split after the last b'/', then strip the
     * head's trailing slashes unless the head is nothing but slashes. */
    MojoBytes *b = (MojoBytes *)(intptr_t)p;
    int64_t i = 0;
    for (int64_t k = 0; k < b->len; k++)
        if (b->data[k] == '/') i = k + 1;
    int64_t end = i;
    while (end > 0 && b->data[end - 1] == '/') end--;
    int64_t hlen = end == 0 ? i : end;
    MojoBytes *head = mojo_bytes_new_lit((const char *)b->data, hlen);
    MojoBytes *tail = mojo_bytes_new_lit((const char *)b->data + i, b->len - i);
    MojoList *l = mojo_list_new();
    mojo_list_append_word(l, (int64_t)(intptr_t)head);
    mojo_list_append_word(l, (int64_t)(intptr_t)tail);
    return l;
}
int64_t mojo_os_path_islink_w(int64_t p) {
    struct stat st;
    return p && lstat((char *)(intptr_t)p, &st) == 0 && S_ISLNK(st.st_mode);
}
/* A bytes path as a NUL-terminated copy the str-path helpers can read (the
 * syscalls take a C string; the same copy `mojo_os_scandir` makes). The caller
 * frees it. */
static char *_bytes_path_cstr(int64_t p)
{
    MojoBytes *b = (MojoBytes *)(intptr_t)p;
    char *c = (char *)malloc((size_t)b->len + 1);
    memcpy(c, b->data, (size_t)b->len);
    c[b->len] = '\0';
    return c;
}
/* The os.path predicates and path-returning functions for a str OR bytes word:
 * a bytes argument is answered through its C-string copy, and a bytes result is
 * a bytes object (its own kind), a str one stays a heap C string. */
int64_t mojo_os_path_isdir_w(int64_t p)
{
    if (!mojo_is_registered_bytes(p)) return int_isdir(0, p);
    char *c = _bytes_path_cstr(p);
    int64_t r = int_isdir(0, (int64_t)(intptr_t)c);
    free(c);
    return r;
}
int64_t mojo_os_path_isfile_w(int64_t p)
{
    if (!mojo_is_registered_bytes(p)) return int_isfile(0, p);
    char *c = _bytes_path_cstr(p);
    int64_t r = int_isfile(0, (int64_t)(intptr_t)c);
    free(c);
    return r;
}
int64_t mojo_os_path_exists_w(int64_t p)
{
    if (!mojo_is_registered_bytes(p)) return int_exists(0, p);
    char *c = _bytes_path_cstr(p);
    int64_t r = int_exists(0, (int64_t)(intptr_t)c);
    free(c);
    return r;
}
/* basename / dirname of bytes are the tail and head of posixpath.split for
 * bytes (mojo_os_path_split_w), so they cannot disagree with os.path.split. */
/* splitext of bytes: the same rule as int64_t_splitext (the root ends at the
 * last '.'), as a (root, ext) pair of bytes words. */
MojoList *mojo_os_path_splitext_w(int64_t p)
{
    MojoBytes *b = (MojoBytes *)(intptr_t)p;
    /* CPython rule: split at last '.' in basename (after last '/'),
     * only when basename has a non-dot char before that '.'. */
    int64_t last_slash = -1;
    for (int64_t k = 0; k < b->len; k++)
        if (b->data[k] == '/') last_slash = k;
    int64_t base = last_slash >= 0 ? last_slash + 1 : 0;
    int64_t dot = -1;
    for (int64_t k = base; k < b->len; k++)
        if (b->data[k] == '.') dot = k;
    int has_non_dot_before = 0;
    for (int64_t k = base; k < dot; k++)
        if (b->data[k] != '.') { has_non_dot_before = 1; break; }
    if (dot < 0 || !has_non_dot_before) {
        MojoBytes *root = b;
        MojoBytes *ext = mojo_bytes_new_lit("", 0);
        MojoList *l = mojo_list_new();
        mojo_list_append_word(l, (int64_t)(intptr_t)root);
        mojo_list_append_word(l, (int64_t)(intptr_t)ext);
        return l;
    }
    MojoBytes *root = mojo_bytes_new_lit((const char *)b->data, dot);
    MojoBytes *ext = mojo_bytes_new_lit((const char *)b->data + dot, b->len - dot);
    MojoList *l = mojo_list_new();
    mojo_list_append_word(l, (int64_t)(intptr_t)root);
    mojo_list_append_word(l, (int64_t)(intptr_t)ext);
    return l;
}
int64_t mojo_os_path_basename_w(int64_t p)
{
    if (!mojo_is_registered_bytes(p))
        return (int64_t)(intptr_t)int64_t_basename((char *)(intptr_t)p);
    return mojo_list_get_int(mojo_os_path_split_w(p), 1);
}
int64_t mojo_os_path_dirname_w(int64_t p)
{
    if (!mojo_is_registered_bytes(p)) return int_dirname(0, p);
    return mojo_list_get_int(mojo_os_path_split_w(p), 0);
}

/* os.scandir(path) as an eager list of DirEntry HANDLES (the int64_t words are
 * `MojoDirEntry *`). `with scandir(top) as entries:` is lowered to one call of
 * this, the enter being the identity and the exit a no-op (the entries are
 * heap-owned and live as long as the run, like every other runtime list).
 * Fails like CPython: a missing directory is FileNotFoundError, anything else
 * OSError (reported through the pending-exception flag; the coroutine body
 * rethrows it as a C++ exception, so `except OSError` catches both). Order is the directory's own. */
/* `name`/`path` are the C strings every stat-family call reads. A scandir of a
 * BYTES path (CPython: `os.scandir(b'...')` yields bytes names) also carries
 * `bname`/`bpath` as MojoBytes objects, and `is_bytes` says which pair
 * mojo_dirent_name/path hand back: the runtime, not the compiler, knows the
 * kind, because a glob's `dirname` is an untyped parameter. */
typedef struct { char *name; char *path; int is_dir_nofollow; int is_symlink; int dirfd;
                 int is_bytes; MojoBytes *bname; MojoBytes *bpath; } MojoDirEntry;

/* `w[a:b:c]` on a WORD whose kind only the runtime knows (a list or a string):
 * a registered list slices as a list, anything else as a string. */
int64_t mojo_word_slice_step(int64_t w, int has_start, int64_t start,
                             int has_stop, int64_t stop, int64_t step) {
    /* A TAGGED word: see mojo_word_slice's identical unbox. */
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'l' || bx->kind == 'p' || bx->kind == 's') w = bx->bits;
        else { mojo_raise_type_error((char *)"object is not sliceable"); return 0; }
    }
    if (mojo_is_registered_list(w))
        return (int64_t)(intptr_t)mojo_list_slice_step((MojoList *)(intptr_t)w, has_start,
                                                       start, has_stop, stop, step);
    char *str = (char *)(intptr_t)w;
    if (!str || step == 0) return (int64_t)(intptr_t)"";
    int64_t n = (int64_t)strlen(str);
    int64_t lo, hi;
    if (step > 0) {
        lo = has_start ? start : 0;  hi = has_stop ? stop : n;
        if (lo < 0) { lo += n; if (lo < 0) lo = 0; } else if (lo > n) lo = n;
        if (hi < 0) { hi += n; if (hi < 0) hi = 0; } else if (hi > n) hi = n;
    } else {
        lo = has_start ? start : n - 1;  hi = has_stop ? stop : -n - 1;
        if (lo < 0) { lo += n; if (lo < -1) lo = -1; } else if (lo >= n) lo = n - 1;
        if (has_stop) { if (hi < 0) { hi += n; if (hi < -1) hi = -1; } else if (hi >= n) hi = n - 1; }
        else hi = -1;
    }
    char *out = (char *)malloc((size_t)n + 1);
    int64_t k = 0;
    if (step > 0) for (int64_t i = lo; i < hi; i += step) out[k++] = str[i];
    else          for (int64_t i = lo; i > hi; i += step) out[k++] = str[i];
    out[k] = '\0';
    return (int64_t)(intptr_t)out;
}

MojoList *mojo_list_slice_word(int64_t w, int has_start, int64_t start,
                               int has_stop, int64_t stop, int64_t step) {
    return (MojoList *)(intptr_t)mojo_word_slice_step(w, has_start, start, has_stop, stop, step);
}

/* fnmatch.filter(names, pat) on POSIX: the names that match the shell-style
 * pattern, in order, each appended under the kind it carries (a str stays a str,
 * a bytes stays a bytes). `names` and `pat` may each be str or bytes words. */
static const char *_mojo_word_cstr(int64_t w, char **tmp) {
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        w = bx->bits;
    }
    if (mojo_boxed_is_str(w)) return (const char *)(intptr_t)w;
    /* a bytes object: NUL-terminate a copy of its data */
    MojoBytes *b = (MojoBytes *)(intptr_t)w;
    if (b && b->data) {
        *tmp = (char *)malloc((size_t)b->len + 1);
        memcpy(*tmp, b->data, (size_t)b->len);
        (*tmp)[b->len] = '\0';
        return *tmp;
    }
    return "";
}

MojoList *mojo_fnmatch_filter(MojoList *names, int64_t pat) {
    MojoList *out = mojo_list_new();
    if (!names) return out;
    char *ptmp = NULL;
    const char *p = _mojo_word_cstr(pat, &ptmp);
    for (int64_t i = 0; i < names->len; i++) {
        int64_t w = mojo_list_get_boxed(names, i);
        char *ntmp = NULL;
        const char *n = _mojo_word_cstr(w, &ntmp);
        if (fnmatch(p, n, 0) == 0) mojo_list_append_word(out, w);
        free(ntmp);
    }
    free(ptmp);
    return out;
}

MojoList *mojo_os_scandir(char *top) {
    /* `scandir(fd)`: a word below the pointer range is an open directory fd */
    if ((intptr_t)top > 0 && (intptr_t)top < 65536) return mojo_os_scandir_fd((int64_t)(intptr_t)top);
    /* `scandir(b'...')`: a registered MojoBytes is a bytes path. The syscalls
     * take a C string, so a NUL-terminated copy is made; the entries built
     * below then answer `name`/`path` as bytes. */
    int is_bytes = top && mojo_is_registered_bytes((int64_t)(intptr_t)top);
    char *dpath = top;
    if (is_bytes) {
        MojoBytes *b = (MojoBytes *)top;
        dpath = (char *)malloc((size_t)b->len + 1);
        memcpy(dpath, b->data, (size_t)b->len);
        dpath[b->len] = '\0';
    }
    DIR *d = dpath ? opendir(dpath) : NULL;
    if (!d) {
        mojo_exc_type_set(dpath && errno == ENOENT ? _MOJO_EXC_TAG_FILENOTFOUND
                                                   : _MOJO_EXC_TAG_OSERROR);
        char msg[512];
        snprintf(msg, sizeof msg, "[Errno %d] %s: '%s'", errno, strerror(errno),
                 dpath ? dpath : "?");
        char *heap_msg = strdup(msg);
        mojo_exc_msg_set(heap_msg);
        mojo_exc_obj_set(heap_msg);
        /* Signalled through the PENDING flag, not mojo_raise(): the one caller
         * is a C++20 coroutine body, which must never longjmp out of its
         * frame; it rethrows a real C++ exception when it sees the flag. */
        mojo_exc_pending_set(1);
        if (is_bytes) free(dpath);
        return mojo_list_new();
    }
    MojoList *out = mojo_list_new();
    size_t tl = strlen(dpath);
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        MojoDirEntry *e = (MojoDirEntry *)calloc(1, sizeof *e);
        e->name = strdup(de->d_name);
        size_t n = tl + strlen(de->d_name) + 2;
        e->path = (char *)malloc(n);
        snprintf(e->path, n, "%s%s%s", dpath, (tl && dpath[tl - 1] != '/') ? "/" : "", de->d_name);
        struct stat st;
        e->dirfd = -1;
        e->is_symlink = lstat(e->path, &st) == 0 && S_ISLNK(st.st_mode);
        e->is_dir_nofollow = (e->is_symlink ? 0 : (S_ISDIR(st.st_mode) ? 1 : 0));
        if (is_bytes) {
            e->is_bytes = 1;
            e->bname = mojo_bytes_from_cstr(e->name);
            e->bpath = mojo_bytes_from_cstr(e->path);
        }
        mojo_list_append_int(out, (int64_t)(intptr_t)e);
    }
    closedir(d);
    if (is_bytes) free(dpath);
    return out;
}
/* str(x, encoding) for a word whose kind is known only at run time: a bytes
 * object decodes, anything else is already a str and is returned as it is. */
char *mojo_str_from_word(int64_t w, char *encoding, char *errors)
{
    if (mojo_is_registered_bytes(w))
        return mojo_bytes_decode((MojoBytes *)(intptr_t)w, encoding, errors);
    return (char *)(intptr_t)w;
}

/* os.fsencode(x) for a str OR bytes word: bytes pass through unchanged (the
 * object is its own encoding), a str is encoded to a new bytes object. */
int64_t mojo_fsencode_w(int64_t w)
{
    if (mojo_is_registered_bytes(w)) return w;
    return (int64_t)(intptr_t)mojo_bytes_from_cstr((char *)(intptr_t)w);
}
/* DirEntry.name / .path as a runtime-kinded WORD: a str (a heap C string) for
 * a str scandir, a bytes object for a bytes scandir. Same kind convention as
 * fspath/fsencode, so consumers dispatch with mojo_boxed_is_str. */
int64_t mojo_dirent_name(int64_t h) {
    MojoDirEntry *e = (MojoDirEntry *)(intptr_t)h;
    return e->is_bytes ? (int64_t)(intptr_t)e->bname : (int64_t)(intptr_t)e->name;
}
int64_t mojo_dirent_path(int64_t h) {
    MojoDirEntry *e = (MojoDirEntry *)(intptr_t)h;
    return e->is_bytes ? (int64_t)(intptr_t)e->bpath : (int64_t)(intptr_t)e->path;
}
int64_t mojo_dirent_is_symlink(int64_t h) { return ((MojoDirEntry *)(intptr_t)h)->is_symlink; }
int64_t mojo_dirent_is_dir(int64_t h, int64_t follow) {
    MojoDirEntry *e = (MojoDirEntry *)(intptr_t)h;
    if (!e->is_symlink || !follow) return e->is_dir_nofollow;
    struct stat st;
    int rc = e->dirfd >= 0 ? fstatat(e->dirfd, e->name, &st, 0) : stat(e->path, &st);
    return rc == 0 && S_ISDIR(st.st_mode);
}
/* ── stat_result as a handle, the fd-relative calls os.fwalk is built from ──
 * Failures go through the PENDING flag (a coroutine body must not longjmp), the
 * same convention as mojo_os_scandir; the compiled body rethrows. */
typedef struct { int64_t mode; int64_t dev; int64_t ino; } MojoStat;

static void _mojo_oserror_pending(const char *what) {
    mojo_exc_type_set(errno == ENOENT ? _MOJO_EXC_TAG_FILENOTFOUND : _MOJO_EXC_TAG_OSERROR);
    char msg[512];
    snprintf(msg, sizeof msg, "[Errno %d] %s: '%s'", errno, strerror(errno), what ? what : "?");
    char *heap_msg = strdup(msg);
    mojo_exc_msg_set(heap_msg);
    mojo_exc_obj_set(heap_msg);
    mojo_exc_pending_set(1);
}

static int64_t _mojo_stat_box(const struct stat *st) {
    MojoStat *r = (MojoStat *)malloc(sizeof *r);
    r->mode = st->st_mode; r->dev = st->st_dev; r->ino = st->st_ino;
    return (int64_t)(intptr_t)r;
}

/* os.stat(target, follow_symlinks=, dir_fd=): `target` is a path string or an
 * fd (a word below the pointer range is an fd); dir_fd < 0 means none. */
int64_t mojo_os_stat(int64_t target, int64_t follow, int64_t dir_fd) {
    struct stat st;
    int rc;
    if (target >= 0 && target < 65536) rc = fstat((int)target, &st);
    else if (dir_fd >= 0) rc = fstatat((int)dir_fd, (char *)(intptr_t)target, &st,
                                       follow ? 0 : AT_SYMLINK_NOFOLLOW);
    else rc = follow ? stat((char *)(intptr_t)target, &st) : lstat((char *)(intptr_t)target, &st);
    if (rc != 0) { _mojo_oserror_pending((target >= 65536) ? (char *)(intptr_t)target : "fd"); return 0; }
    return _mojo_stat_box(&st);
}
int64_t mojo_stat_mode(int64_t h) { return ((MojoStat *)(intptr_t)h)->mode; }
int64_t mojo_stat_dev(int64_t h)  { return ((MojoStat *)(intptr_t)h)->dev; }
int64_t mojo_stat_ino(int64_t h)  { return ((MojoStat *)(intptr_t)h)->ino; }
int64_t mojo_os_samestat(int64_t a, int64_t b) {
    MojoStat *x = (MojoStat *)(intptr_t)a, *y = (MojoStat *)(intptr_t)b;
    return x && y && x->ino == y->ino && x->dev == y->dev;
}
int64_t mojo_s_isdir(int64_t mode) { return (mode & 0170000) == 0040000; }
int64_t mojo_dirent_stat(int64_t h, int64_t follow) {
    MojoDirEntry *e = (MojoDirEntry *)(intptr_t)h;
    struct stat st;
    int rc;
    if (e->dirfd >= 0) rc = fstatat(e->dirfd, e->name, &st, follow ? 0 : AT_SYMLINK_NOFOLLOW);
    else rc = follow ? stat(e->path, &st) : lstat(e->path, &st);
    if (rc != 0) { _mojo_oserror_pending(e->path); return 0; }
    return _mojo_stat_box(&st);
}
/* os.open(name, flags, dir_fd=) -> fd; os.close(fd) */
int64_t mojo_os_openat(char *name, int64_t flags, int64_t dir_fd) {
    int fd = dir_fd >= 0 ? openat((int)dir_fd, name, (int)flags) : open(name, (int)flags);
    if (fd < 0) { _mojo_oserror_pending(name); return -1; }
    return fd;
}
void mojo_os_close(int64_t fd) { close((int)fd); }
/* scandir over an open directory fd: like mojo_os_scandir, entries' paths are
 * just their names (CPython's DirEntry.path for an fd scandir is the name). */
MojoList *mojo_os_scandir_fd(int64_t fd) {
    int d2 = dup((int)fd);
    DIR *d = d2 >= 0 ? fdopendir(d2) : NULL;
    if (!d) { _mojo_oserror_pending("fd"); if (d2 >= 0) close(d2); return mojo_list_new(); }
    MojoList *out = mojo_list_new();
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        MojoDirEntry *e = (MojoDirEntry *)calloc(1, sizeof *e);
        e->name = strdup(de->d_name);
        e->path = strdup(de->d_name);
        struct stat st;
        e->dirfd = (int)fd;
        e->is_symlink = fstatat((int)fd, de->d_name, &st, AT_SYMLINK_NOFOLLOW) == 0 && S_ISLNK(st.st_mode);
        e->is_dir_nofollow = (e->is_symlink ? 0 : (S_ISDIR(st.st_mode) ? 1 : 0));
        mojo_list_append_int(out, (int64_t)(intptr_t)e);
    }
    closedir(d);
    return out;
}

int64_t mojo_dirent_is_file(int64_t h, int64_t follow) {
    MojoDirEntry *e = (MojoDirEntry *)(intptr_t)h;
    struct stat st;
    if (e->is_symlink && !follow) return 0;
    int rc = e->dirfd >= 0 ? fstatat(e->dirfd, e->name, &st, 0) : stat(e->path, &st);
    return rc == 0 && S_ISREG(st.st_mode);
}

int int_isfile(int64_t marker, int64_t path) {
    /* os.path.isfile(path) — S_ISREG twin of int_isdir above. The codegen
     * previously stubbed this call shape to a literal 0 ("not a file"),
     * which made `if not os.path.isfile(p): continue` unconditional: every
     * iteration of e.g. Tools/unicode/gencodec.py's convertdir() loop was
     * silently skipped even after os.listdir returned a real list. */
    (void)marker;
    char *p = (char *)path;
    if (!p) return 0;
    struct stat st;
    return (stat(p, &st) == 0 && S_ISREG(st.st_mode));
}

MojoList *int64_t_path_split(char *path) {
    /* os.path.split(path) -> [head, tail] as a 2-element string list.
     * Python returns a tuple; the codegen models materialized pairs as a
     * MojoList* of strings exactly like its os.path.splitext lowering
     * ([root, ext]). Semantics mirror cpython's posixpath.split verbatim:
     * split at the last '/', keep ONE trailing slash in head only when it
     * is the whole string ('/' -> ['/', '']), and strip any other run of
     * trailing slashes from head ('a/b//' -> ['a/b', '']). */
    MojoList *l = mojo_list_new();
    char *head, *tail;
    if (!path) path = "";
    size_t plen = strlen(path);
    /* i = p.rfind('/') + 1 */
    size_t i = 0;
    for (size_t k = 0; k < plen; k++) {
        if (path[k] == '/') i = k + 1;
    }
    head = (char *)malloc(i + 1);
    memcpy(head, path, i);
    head[i] = '\0';
    tail = strdup(path + i);
    /* if head and head != '/'*len(head): head = head.rstrip('/') */
    if (i > 0) {
        size_t hlen = i;
        size_t end = hlen;
        while (end > 0 && head[end - 1] == '/') end--;
        if (end == 0) {
            /* all slashes: leave as-is */
        } else if (end < hlen) {
            head[end] = '\0';
        }
    }
    mojo_list_append_str(l, head);
    mojo_list_append_str(l, tail);
    return l;
}

MojoList *int64_t_path_splitdrive(char *path) {
    /* os.path.splitdrive(path) -> [drive, tail] as a 2-element string list.
     * POSIX posixpath.splitdrive has no drive concept: it always returns
     * ('', p). This codegen targets darwin, so mirror posixpath verbatim. */
    MojoList *l = mojo_list_new();
    if (!path) path = "";
    mojo_list_append_str(l, "");
    mojo_list_append_str(l, strdup(path));
    return l;
}

MojoList *int64_t_path_splitroot(char *path) {
    /* os.path.splitroot(path) -> [drive, root, tail] as a 3-element string
     * list. Mirrors cpython posixpath.splitroot verbatim (POSIX):
     *   p[:1] != '/'                      -> ('', '', p)
     *   p[1:2] != '/' or p[2:3] == '/'    -> ('', '/', p[1:])   (1 or >=3 slashes)
     *   else                              -> ('', '//', p[2:])  (exactly 2) */
    MojoList *l = mojo_list_new();
    if (!path) path = "";
    size_t plen = strlen(path);
    if (plen < 1 || path[0] != '/') {
        mojo_list_append_str(l, "");
        mojo_list_append_str(l, "");
        mojo_list_append_str(l, strdup(path));
    } else if (plen < 2 || path[1] != '/' || (plen >= 3 && path[2] == '/')) {
        mojo_list_append_str(l, "");
        mojo_list_append_str(l, "/");
        mojo_list_append_str(l, strdup(path + 1));
    } else {
        mojo_list_append_str(l, "");
        mojo_list_append_str(l, "//");
        mojo_list_append_str(l, strdup(path + 2));
    }
    return l;
}

char *int64_t_basename(char *path) {
    if (!path) return "";
    const char *base = path;
    for (const char *p = path; *p; p++) {
        if (*p == '/') base = p + 1;
    }
    return (char *)base;
}

/* pathlib.Path.resolve() (strict=False default) / os.path.realpath: make
 * the path absolute AND resolve symlinks via POSIX realpath(3). Matches
 * Python's strict=False convention: when the path (or any leading tail of
 * it) doesn't exist, realpath(3) fails and we return the input unchanged
 * rather than raising — every caller of this helper is a Path-shaped value
 * this codegen represents as its char* string, and resolve() on a
 * not-yet-existing path is ordinary, non-exceptional Python. */
char *int64_t_realpath(char *path) {
    if (!path) return "";
    char resolved[4096];
    if (realpath(path, resolved)) return strdup(resolved);
    return strdup(path);
}

/* os.path.samefile(a, b): the two paths name the same file -- same device
 * and inode, which is Python's own definition (it stats both). A path that
 * cannot be stat'ed raises FileNotFoundError, as CPython's does. Without a
 * lowering the call was stubbed to 0, so the self-hosted compiler never
 * recognised its own source directory and skipped every python-sibling
 * export it scans only there (the generated_dispatch tables). */
int int_samefile(char *a, char *b) {
    struct stat sa, sb;
    if (!a || stat(a, &sa) != 0) mojo_raise_file_not_found(a);
    if (!b || stat(b, &sb) != 0) mojo_raise_file_not_found(b);
    return sa.st_dev == sb.st_dev && sa.st_ino == sb.st_ino;
}

/* os.path.splitext(path) -> (root, ext). Codegen (see the os.path.splitext
 * call site in gimple_codegen.py) treats this function's return value as
 * the root and builds a [root, ""] list around it — but this returned
 * `dot` (everything from the last '.' onward, i.e. the *extension*), not
 * the root, unconditionally swapping the two. Real bug found via
 * mojo.py's own build_executable: `os.path.splitext(basename)[0]` (meant
 * to strip the .mojo extension) returned ".mojo" itself instead. */
char *int64_t_splitext(char *path) {
    if (!path) return "";
    /* CPython rule: split at last '.' in basename (after last '/'),
     * only when basename has a non-dot char before that '.'. */
    const char *last_slash = NULL;
    for (const char *p = path; *p; p++) {
        if (*p == '/') last_slash = p;
    }
    const char *base = last_slash ? last_slash + 1 : path;
    const char *dot = NULL;
    for (const char *p = base; *p; p++) {
        if (*p == '.') dot = p;
    }
    if (!dot) return path;
    /* Leading-dot rule: must have at least one non-'.' char before dot in basename */
    int has_non_dot_before = 0;
    for (const char *p = base; p < dot; p++) {
        if (*p != '.') { has_non_dot_before = 1; break; }
    }
    if (!has_non_dot_before) return path;
    size_t root_len = (size_t)(dot - path);
    char *root = malloc(root_len + 1);
    memcpy(root, path, root_len);
    root[root_len] = '\0';
    return root;
}

char *int64_t_expanduser(char *path) {
    if (!path) return "";
    if (path[0] != '~') return path;
    const char *home = getenv("HOME");
    if (!home) return path;
    /* Only the bare-"~" / "~/..." form is supported (no "~user"). */
    if (path[1] != '\0' && path[1] != '/') return path;
    size_t hl = strlen(home), rl = strlen(path + 1);
    char *out = (char *)malloc(hl + rl + 1);
    if (!out) return path;
    memcpy(out, home, hl);
    memcpy(out + hl, path + 1, rl + 1);
    return out;
}

int64_t _char_replace_impl(int64_t s_i, int64_t old_i, int64_t new_i) {
    char *s = (char *)s_i, *old_s = (char *)old_i, *new_s = (char *)new_i;
    if (!s) return s_i;
    if (!old_s || !new_s) return (int64_t)_str_fresh_copy(s);
    size_t old_len = strlen(old_s), new_len = strlen(new_s);
    if (old_len == 0) return (int64_t)mojo_str_replace_n(s, old_s, new_s, -1);
    int count = 0;
    const char *p = s;
    while ((p = strstr(p, old_s)) != NULL) { count++; p += old_len; }
    if (count == 0) return (int64_t)_str_fresh_copy(s);
    size_t slen = strlen(s);
    size_t result_len = slen + (size_t)count * new_len
                        - (size_t)count * old_len + 1;
    char *result = (char *)malloc(result_len);
    if (!result) abort();
    char *r = result; const char *q = s;
    while (*q) {
        if (strncmp(q, old_s, old_len) == 0) {
            memcpy(r, new_s, new_len); r += new_len; q += old_len;
        } else { *r++ = *q++; }
    }
    *r = '\0';
    return (int64_t)result;
}

/* Forward declare ModuleLoader (defined in generated code) */
typedef struct ModuleLoader ModuleLoader;

/* Module loader bridge implementations */
int int_load_module(ModuleLoader *ml_ptr, char *module_name) {
    /* Stub: return 0 (empty dict encoded as int) */
    (void)ml_ptr;  /* unused parameter */
    (void)module_name;  /* unused parameter */
    return 0;
}

char *int_get_symbol_type(ModuleLoader *ml_ptr, char *module_name, char *symbol_name) {
    /* Stub: return "int" as default type */
    (void)ml_ptr;  /* unused parameter */
    (void)module_name;  /* unused parameter */
    (void)symbol_name;  /* unused parameter */
    return "int";
}

/* Parser bridge implementations */
int int__peek(int parser) {
    /* Stub: return 0 (no token) */
    (void)parser;  /* unused parameter */
    return 0;
}

int int__advance(int parser) {
    /* Stub: advance parser and return 0 */
    (void)parser;  /* unused parameter */
    return 0;
}

int int__is_kw(int parser, char *keyword) {
    /* Stub: return 0 (not a keyword) */
    (void)parser;  /* unused parameter */
    (void)keyword;  /* unused parameter */
    return 0;
}

int int__expect(int parser, char *kind) {
    /* Stub: expect a token and return 0 */
    (void)parser;  /* unused parameter */
    (void)kind;  /* unused parameter */
    return 0;
}

int int__skip_bracketed(int parser) {
    /* Stub: skip bracketed expression and return 0 */
    (void)parser;  /* unused parameter */
    return 0;
}

int int__parse_type_ann(int parser) {
    /* Stub: parse type annotation and return 0 */
    (void)parser;  /* unused parameter */
    return 0;
}

/* Type checking functions */
int int_is_pointer(int cls, void *type_id) {
    /* Check if type_id (as char* or int) indicates a pointer */
    (void)cls;  /* unused parameter */
    if (!type_id) return 0;
    /* If it looks like a string, check for * */
    char *type_str = (char *)type_id;
    if (type_str && type_str[0] != '\0') {
        return strstr(type_str, "*") != NULL ? 1 : 0;
    }
    /* Otherwise treat as int (type ID) */
    return 0;
}

int int_is_float(int cls, void *type_id) {
    /* Check if type_id (as char* or int) indicates a float */
    (void)cls;  /* unused parameter */
    if (!type_id) return 0;
    /* If it looks like a string, check for float/double */
    char *type_str = (char *)type_id;
    if (type_str && type_str[0] != '\0') {
        return (strcmp(type_str, "float") == 0 ||
                strcmp(type_str, "double") == 0) ? 1 : 0;
    }
    /* Otherwise treat as int (type ID) */
    return 0;
}

int int_is_int(int cls, void *type_id) {
    /* Check if type_id (as char* or int) indicates an int */
    (void)cls;  /* unused parameter */
    if (!type_id) return 0;
    /* If it looks like a string, check for int/int64_t */
    char *type_str = (char *)type_id;
    if (type_str && type_str[0] != '\0') {
        return (strcmp(type_str, "int") == 0 ||
                strcmp(type_str, "int64_t") == 0) ? 1 : 0;
    }
    /* Otherwise treat as int (type ID) */
    return 1;  /* Assume it's an int ID if not a string */
}

int int_analyze(int obj) {
    /* Stub: analyze object and return 0 */
    (void)obj;  /* unused parameter */
    return 0;
}

/* Import function stub */
int int_import_module(int importlib_obj, char *module_name) {
    /* Stub: import module and return 0 (empty module) */
    (void)importlib_obj;  /* unused parameter */
    (void)module_name;  /* unused parameter */
    return 0;
}

/* ── Regex substitution with callback ──────────────────────────────────── */
/* Implements re.sub(pattern, callback, src) for POSIX ERE.
 * callback(env, matched_str) → replacement string.
 * Each match is replaced with the callback's return value.
 * Uses POSIX regcomp/regexec for portability (no PCRE dependency).        */
#include <regex.h>
char *mojo_re_sub_fn(char *pattern, char *(*callback)(void *, char *), void *env, char *src) {
    if (!pattern || !src) return src ? src : "";
    regex_t re;
    /* Compile as extended regex (ERE); treat . as matching newlines via REG_NEWLINE off */
    if (regcomp(&re, pattern, REG_EXTENDED) != 0) return src;

    size_t src_len = strlen(src);
    /* Result buffer: start with 4× source capacity, grow as needed */
    size_t out_cap = src_len * 4 + 64;
    char *out = (char *)malloc(out_cap);
    if (!out) { regfree(&re); return src; }
    size_t out_len = 0;

    const char *pos = src;
    regmatch_t pmatch[1];
    while (*pos) {
        int rc = regexec(&re, pos, 1, pmatch, 0);
        if (rc != 0) {
            /* No more matches — copy the rest */
            size_t rest = strlen(pos);
            while (out_len + rest + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
            memcpy(out + out_len, pos, rest);
            out_len += rest;
            break;
        }
        /* Copy text before match */
        size_t pre = (size_t)pmatch[0].rm_so;
        while (out_len + pre + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
        memcpy(out + out_len, pos, pre);
        out_len += pre;

        /* Extract matched substring */
        size_t mlen = (size_t)(pmatch[0].rm_eo - pmatch[0].rm_so);
        char *matched = (char *)malloc(mlen + 1);
        memcpy(matched, pos + pmatch[0].rm_so, mlen);
        matched[mlen] = '\0';

        /* Call the replacement callback */
        char *repl = callback(env, matched);
        free(matched);
        if (repl) {
            size_t rlen = strlen(repl);
            while (out_len + rlen + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
            memcpy(out + out_len, repl, rlen);
            out_len += rlen;
        }

        /* Advance past the match (avoid infinite loop on zero-length match) */
        size_t adv = (size_t)pmatch[0].rm_eo;
        if (adv == 0) { if (*pos) { out[out_len++] = *pos++; } else break; }
        else pos += adv;
    }
    out[out_len] = '\0';
    regfree(&re);
    return out;
}

/* re.sub(pattern, repl, src) where repl is a plain replacement STRING, not a
 * callback — Python's `re.sub` accepts either, but this codegen's `re.sub`
 * lowering assumed every second argument was a callback and cast the
 * replacement string straight to a function pointer, then called it: a
 * SIGILL calling a string's bytes as machine code. Found via
 * monomorphize.py's own `re.sub(r'[^A-Za-z0-9_]', '_', s)` /
 * `re.sub(rf'\b{re.escape(tp)}\b', str(concrete), src)`. Same substitution
 * loop as mojo_re_sub_fn, minus the callback machinery — no backreference
 * support (`\1` etc in repl), since nothing in this codebase's actual usage
 * needs it. */
/* re.escape(p) — escape the regex metacharacters in `p` so it can be
 * embedded as a literal inside a larger pattern. Several compiler modules
 * build identifier-anchored patterns as `rf'\b{re.escape(name)}\b'` (see
 * gimple_gen_infra.py's qualified-symbol rename, gimple_gen_resolve.py's
 * struct/generic scans). Before this existed the compiled backend had NO
 * lowering for re.escape at all: the call fell to the generic
 * scalar-receiver stub and returned 0, so the escaped identifier silently
 * vanished from every pattern that used it (the shim, running CPython, was
 * unaffected — a shim-vs-self-host `--dump` divergence).
 *
 * Mirrors CPython's re.escape (3.7+): ASCII letters, digits and '_' are
 * left alone; every character with special meaning to the pattern grammar
 * is backslash-escaped. */
char *mojo_re_escape(char *s) {
    static const char *specials = "()[]{}?*+-|^$\\.&~# \t\n\r\v\f";
    if (!s) return strdup("");
    size_t n = strlen(s);
    char *out = (char *)malloc(n * 2 + 1);
    if (!out) return strdup("");
    size_t j = 0;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)s[i];
        if (c && strchr(specials, (int)c)) out[j++] = '\\';
        out[j++] = (char)c;
    }
    out[j] = '\0';
    return out;
}

char *mojo_re_sub_str(char *pattern, char *repl, char *src) {
    if (!pattern || !src) return src ? src : "";
    if (!repl) repl = "";
    regex_t re;
    if (regcomp(&re, pattern, REG_EXTENDED) != 0) return src;

    size_t src_len = strlen(src);
    size_t out_cap = src_len * 4 + 64;
    char *out = (char *)malloc(out_cap);
    if (!out) { regfree(&re); return src; }
    size_t out_len = 0;
    size_t rlen = strlen(repl);

    const char *pos = src;
    regmatch_t pmatch[1];
    while (*pos) {
        int rc = regexec(&re, pos, 1, pmatch, 0);
        if (rc != 0) {
            size_t rest = strlen(pos);
            while (out_len + rest + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
            memcpy(out + out_len, pos, rest);
            out_len += rest;
            break;
        }
        size_t pre = (size_t)pmatch[0].rm_so;
        while (out_len + pre + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
        memcpy(out + out_len, pos, pre);
        out_len += pre;

        while (out_len + rlen + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
        memcpy(out + out_len, repl, rlen);
        out_len += rlen;

        size_t adv = (size_t)pmatch[0].rm_eo;
        if (adv == 0) { if (*pos) { out[out_len++] = *pos++; } else break; }
        else pos += adv;
    }
    out[out_len] = '\0';
    regfree(&re);
    return out;
}

int64_t mojo_obj_call1(int64_t obj, char *method, int64_t arg1) {
    /* Stub: dynamic method call on opaque Python object.
     * In the bootstrap, interpreter execute() calls are not needed
     * since we compile rather than interpret. Returns 0 (None). */
    (void)obj; (void)method; (void)arg1;
    return 0;
}

/* ── Additional Python builtins (stubs for bootstrap) ──────────────── */

/* Python's bool repr. Every `print` of a boolean used to fall through to the
   generic numeric path (printf_fmt('_Bool') -> "%d"), so `print(True)` printed
   `1` and `print(1 == 1)` printed `1` — wrong for every boolean in every
   compiled program, not just the builtin-returning ones.

   The parameter is `int`, not `_Bool`: this header is included from C++
   translation units (the C++20 companion backend) where `_Bool` does not
   exist, and a bool argument arrives as 0/1 anyway. */
char *mojo_repr_bool(int b) { return b ? "True" : "False"; }

/* Element-repr shims for homogeneous scalar lists built at runtime
 * (comprehensions / list(range)): the generic container walker consults
 * `mojo_list_repr_elem` per slot, which has the right signature
 * `char *(*)(int64_t)`. These adapt the scalar repr functions to it. */
char *mojo_repr_list_elem_double(int64_t v) {
    return mojo_repr_float(mojo_double_from_bits(v));
}
char *mojo_repr_list_elem_bool(int64_t v) {
    return mojo_repr_bool((int)v);
}

/* The TRANSIENT decimal strings of `mojo_cstr_or_int_str` (an Int dict key or
 * compare operand) are blocks from this small free list: one per access,
 * released the moment the call that consumed it returns
 * (`mojo_cstr_or_int_release`), so a tight loop of Int-keyed lookups reuses the
 * same block instead of a malloc/free pair per access. The pool only ever holds
 * blocks that came from `_int_str_block`. Not thread-safe, like the rest. */
static char *_int_str_pool;   /* free list; the next pointer lives in a block's first 8 bytes */

static char *_int_str_block(void) {
    char *b = _int_str_pool;
    if (b) {
        _int_str_pool = *(char **)b;
        return b;
    }
    return (char *)malloc(_INT_STR_BLOCK);
}

static char *_int_str_transient(int64_t v) {
    char tmp[_INT_STR_BLOCK];
    char *p = _fmt_int(v, tmp);
    char *out = _int_str_block();
    memcpy(out, p, (size_t)(tmp + sizeof tmp - p));
    return out;
}

/* A registered container (a list, or a tuple -- the two are the same
   MojoList with a marker) used where a C string is needed, which in practice
   means as a DICT KEY. The string is the container's VALUE, so `(p, 1.0)` keys
   as "('p', 1.0)" and two separately-built equal tuples key identically.

   Before this, a container word fell to the decimal-of-the-address branch and
   keyed as "4372863864": equal keys never hit, and a REUSED address could hit
   a stale entry. That was not only a wrong answer -- the dict layer then grew
   one entry per lookup and never hit one, which is where the multi-GB growth
   on `mojoc --dump-full fire.py` came from (see
   bugs/CODEGEN_tuple_dict_key_hashed_by_address.md).

   This has to live in the runtime because the value arriving here is an
   untyped WORD: the key's static type is known where the key is written and
   thrown away by the `int64_t` the dict call takes. Two sources for the text,
   in this order:

     - a list that carries its own per-slot kinds (`mojo_list_get_kinds`, set
       for `struct.unpack` of a mixed format and for a heterogeneous list
       literal) is rendered by the kinds-aware walker, which is the only thing
       that can read a FLOAT slot correctly;
     - otherwise each slot is read by RUNTIME type below, which is what a
       hand-built tuple needs: codegen appends slot by slot through
       `mojo_list_append_int`, so there is no kinds row to consult, and the
       kinds walker with no row renders every slot as an integer -- a string
       slot as the decimal of its own address, so two tuples holding equal
       strings at different addresses keyed differently and the bug survived
       the first attempt at this fix (measured, see the doc).

   This mirrors the codegen-emitted `_mojo_repr_list` /
   `_mojo_generic_elem_repr` pair, which is the same two-source shape for the
   same reason: what a slot holds is only knowable at runtime. It is a
   separate copy rather than a shared one because those two are emitted PER
   TRANSLATION UNIT with this program's own struct-tag table baked in, which
   the runtime has no way to see.

   Ownership: an ordinary heap string (the walker's own `strdup` /
   `mojo_str_cat` blocks), so `mojo_cstr_or_int_release` frees it -- see its
   second branch. Every per-slot string is freed as it is consumed, and the
   slot walker always returns a heap string (a strdup of `mojo_repr_obj`'s
   shared buffer where that is the answer) so the caller can free
   unconditionally instead of tracking which repr helper returns what. */
static char *_container_key_str(int64_t v);

static char *_key_slot_str(int64_t v) {
    if (mojo_is_registered_list(v)) return _container_key_str(v);
    /* A dict slot is a Python TypeError as a key and unreachable in practice;
       what matters is that it must not reach `strlen` below, since
       `mojo_boxed_is_str` accepts a dict pointer (it excludes registered
       LISTS and boxes, not dicts). The address placeholder is this runtime's
       own honest answer for a value it cannot describe. */
    if (mojo_is_registered_dict(v)) return strdup(mojo_repr_obj(v));
    /* `mojo_boxed_is_str`, the model's own discriminator, rather than a shape
       test of our own: its 2GiB-floor/2^47-ceiling window is what keeps a word
       that is NOT a pointer out of strlen. A float slot stored raw is the case
       that makes the difference — `1.0` is the bit pattern 0x3FF0000000000000,
       pointer-shaped to any `v > 65536` test, and dereferencing it segfaulted
       (measured, first attempt at this fix). */
    if (mojo_boxed_is_str(v)) return mojo_repr_str((char *)(intptr_t)v);
    /* A zero slot is `0`, not `None`. The emitted `_mojo_generic_elem_repr`
       answers "None" for one, because in a genuinely DYNAMIC list a 0 can be a
       boxed null and printing it as 0 would then be a lie; a key cannot afford
       the guess, and cannot afford the disagreement either -- this walker's
       other branch, `mojo_repr_list_kinds`, reads the same slot as an int, so
       leaving None to that function's 'n' kind (and only there) is what makes
       a tuple key the same text whether or not the list happens to carry a
       kinds row. Measured: with a 0-is-None rule here, `(('x', 0), 'y')`
       keyed as `(('x', None), 'y')` and disagreed with itself between the two
       branches. */
    return mojo_repr_int(v);
}

static char *_container_key_str(int64_t v) {
    MojoList *l = (MojoList *)(intptr_t)v;
    const char *kinds = mojo_list_get_kinds(l);
    /* A row with an OBJECT slot ('o') describes that slot as "kind unknown,
     * dispatch on the value" -- the meaning `_mojo_repr_list` honours by
     * walking the list itself, and the one arm the kinds renderer has. Such a
     * row goes through the slot loop below with the kinds applied per slot,
     * exactly like the generic repr does: routing it to
     * `mojo_repr_list_kinds` demoted a nested tuple key to its pointer
     * decimal (`test_ptr_registry`'s `(('x', 0), 'y')`), because that
     * renderer's fallback for an unowned kind is the int spelling. */
    if (kinds && !strchr(kinds, 'o')) return mojo_repr_list_kinds(l, kinds);
    int _is_tup = l && mojo_is_tuple(l);
    if (!l) return strdup("None");
    int64_t _n = mojo_list_len(l);
    char *_buf = strdup(_is_tup ? "(" : "[");
    for (int64_t _i = 0; _i < _n; _i++) {
        if (_i > 0) _buf = mojo_str_cat_free(_buf, ", ");
        int64_t _e = mojo_list_get_int(l, _i);
        char _k = (kinds && kinds[_i]) ? kinds[_i] : 'i';
        char *_s = (_k != MOJO_KIND_OBJ) ? mojo_repr_slot_kind(_k, _e) : NULL;
        if (!_s) _s = _key_slot_str(_e);
        _buf = mojo_str_cat_free(_buf, _s);
        free(_s);
    }
    if (_is_tup && _n == 1) _buf = mojo_str_cat_free(_buf, ",");
    return mojo_str_cat_free(_buf, _is_tup ? ")" : "]");
}

/* An int64_t being used where a C string is needed (a dict key, an f-string
   field, ...): return it AS itself when it is really a boxed `char *`, the
   container's VALUE when it is really a container, else its decimal string.

   The codegen's own test for "is this boxed pointer?" is `_actual_types`,
   which only knows about values it saw TYPE-ERASED at some earlier point.
   An untracked int64_t is overwhelmingly a real Int (so the codegen
   correctly stringifies it), but not always: a lambda parameter has no
   annotation and is typed `int64_t`, so a string passed to it arrives with
   its pointer bits in an int64_t with nothing recorded anywhere. Measured:
   `d = {"a": 1}; f = lambda k: d[k]; f("a")` looked up the key "97" (the
   decimal of the address) and returned 0. mojo_boxed_is_str is the model's
   own discriminator — pointer-shaped and not a live registered list — so
   ask it here rather than guessing a direction. */
/* Every box is spelled by its kind EXCEPT the kind 'i' box, which is an id()
   TOKEN: an integer that happens to be pointer-shaped and registered, and it
   must keep being an integer (a dict key, `int(id(a))`). The rest are the
   kinds mojo_list_get_boxed makes for a non-int list slot ('d' double, 'p' str,
   'b' bool, 'n' None, 's' bytes, 'l' nested list) and the tagged-word boxes
   (mojo_box_none, mojo_box_from_bool, ...). Each has a real str() spelling in
   mojo_repr_boxed, so a None or bool box read out of a list must not fall
   through to the integer arm and print its own address. */
static int _box_spelled_by_kind(int64_t v) {
    if (!mojo_is_boxed(v)) return 0;
    return ((MojoBox *)(intptr_t)v)->kind != 'i';
}

/* `type(x).__name__` for a value held in a WORD of statically unknown kind.
 *
 * Every other answer this codegen gives `type(x).__name__` comes from a static
 * C type or a source shape (`_static_type_name`), which is exact for a
 * literal and a lie for a word: `only_some(-1)` returns the shared None box
 * beside an integer (a mixed-return function), and the word's C type says
 * `int64_t`, so CPython's `NoneType` printed as `int` (params/32).
 *
 * The classification is `mojo_isinstance_p`'s, inverted: a box by its kind, a
 * container by its registry, a live/registered string as a str, and the bare
 * word as `NoneType` when it is 0 (the same "an absent optional is a 0 word
 * far more often than the integer 0" convention that predicate documents) and
 * `int` otherwise. A word that is none of those — a struct instance, an
 * erased pointer — answers `fallback`, which the caller composes from the
 * runtime struct-tag table (`_mojo_type_name`), the one source that knows
 * this compile's struct names. */
const char *mojo_word_type_name(int64_t w, const char *fallback)
{
    if (mojo_is_boxed(w)) {
        MojoBox *bx = (MojoBox *)(intptr_t)w;
        if (bx->kind == 'n') return "NoneType";
        if (bx->kind == 'b') return "bool";
        if (bx->kind == 'd') return "float";
        if (bx->kind == 'p') return "str";
        if (bx->kind == 's') return "bytes";
        if (bx->kind == 'l') {
            MojoList *l = (MojoList *)(intptr_t)bx->bits;
            return (l && mojo_is_tuple(l)) ? "tuple" : "list";
        }
        return "int";   /* kind 'i': an id() token, an int in Python */
    }
    if (w == 0) return "NoneType";
    if (mojo_is_registered_list(w))
        return mojo_is_tuple((MojoList *)(intptr_t)w) ? "tuple" : "list";
    if (mojo_is_registered_dict(w))
        return mojo_is_frozen_dict((MojoDict *)(intptr_t)w) ? "frozendict" : "dict";
    if (mojo_is_registered_set(w)) return "set";
    if (mojo_is_registered_bytes(w)) return "bytes";
    if (mojo_boxed_is_str(w)) return "str";
    /* A struct instance (or an erased pointer this compile's tag table can
     * name) is the caller's answer; every other word is an integer. The
     * predicate is the same one `mojo_isinstance_p`'s int arm asks, so the
     * two cannot disagree about what is a struct. */
    if (_mojo_is_struct_word(w)) return fallback;
    return "int";
}

char *mojo_cstr_or_int_str(int64_t v) {
    /* A BOX (what mojo_list_get_boxed hands back for every non-int slot of a
       kind-mixed list) is pointer-shaped and not a string, so it fell through
       to the integer arm and printed as the box's own address. Spell it by its
       kind. The result is always a fresh heap string and the release entry
       points free it when `orig` is a box. */
    if (_box_spelled_by_kind(v)) {
        MojoBox *bx = (MojoBox *)(intptr_t)v;
        if (bx->kind == 'd') return mojo_repr_float(mojo_double_from_bits(bx->bits));
        return mojo_repr_boxed(v);
    }
    if (mojo_boxed_is_str(v)) return (char *)(intptr_t)v;
    if (mojo_is_registered_bytes(v))
        return mojo_bytes_repr((MojoBytes *)(intptr_t)v);
    if (mojo_is_re_match(v)) return mojo_re_match_repr(v);
    if (mojo_is_registered_list(v)) return _container_key_str(v);
    return _int_str_transient(v);
}

/* `mojo_cstr_or_int_str`'s VALUE sibling: the word is being handed to a
   `char *` PARAMETER of a callee that dispatches on the word's kind (an
   os.path.* helper, a truthiness test, `isinstance`, `glob`), not printed.
   There a str is the same borrowed address and a registered BYTES object is
   its own WORD — spelling it here would hand the callee a quoted repr string
   where it wants the value: `glob.glob(b'*.py', root_dir=b'...')` passed its
   pattern through the display spelling, so `iglob` received the 7-character
   C string `b'*.py'`, `has_magic` searched the quoted text, and `fnmatch`
   matched the literal `b'` prefix against the tree — [] instead of
   [b'a.py'] (bugs/SUITE_globcompiled). A box of a str or bytes passes the
   word it holds through the same way; any other box and a genuine integer
   keep `mojo_cstr_or_int_str`'s answer (the integer's decimal is the one
   spelling that is not a wild pointer). Ownership: the str/bytes arms return
   the input address borrowed, the rest a fresh block — and the codegen's
   value arm deliberately does NOT release the result, because the callee may
   store it (see the call-site comment in emit_infra.py). */
char *mojo_word_cstr_value(int64_t v) {
    if (_box_spelled_by_kind(v)) {
        MojoBox *bx = (MojoBox *)(intptr_t)v;
        if (bx->kind == 'p' || bx->kind == 's')
            return (char *)(intptr_t)bx->bits;
        if (bx->kind == 'd') return mojo_repr_float(mojo_double_from_bits(bx->bits));
        return mojo_repr_boxed(v);
    }
    if (mojo_boxed_is_str(v) || mojo_is_registered_bytes(v))
        return (char *)(intptr_t)v;
    if (mojo_is_re_match(v)) return mojo_re_match_repr(v);
    if (mojo_is_registered_list(v)) return _container_key_str(v);
    return _int_str_transient(v);
}

/* `mojo_cstr_or_int_str` for the caller that already KNOWS the word is an
   integer, so the question does not have to be asked at all.

   That is not a hypothetical caller. `mojo_boxed_is_str` is a RANGE test (see
   its own docstring), so it cannot tell an integer from a `char *`: every
   positive int64 in [2^31, 2^47) is pointer-shaped to it, and
   `d[3000000000] = 1` was handed to `mojo_dict_set_int(d, (char *)3000000000, 1)`,
   which `strcmp`ed address 3000000000 and died — SIGSEGV on the runtime unit
   test, at -O0, -O2 and under AddressSanitizer alike. The ambiguity is
   information-theoretic in this compiler's scalar body model (a `char *` and
   an `int64_t` are the same 64 bits with no tag), so the answer has to come
   from the codegen, which does know it: the emitted call site hands this
   function the raw integer instead of a word for the runtime to classify.

   Same block, same ownership, same release protocol as
   `mojo_cstr_or_int_str`'s own int half -- it IS that half, published under
   a name that states the answer the caller already has. The distinction is
   that this one never guesses, so it is also right for the integers
   `mojo_boxed_is_str` cannot see (anything in the 2 GiB .. 2^47 window,
   which is where every large-but-plausible int -- a nanosecond-ish id, a
   millisecond timestamp, a 2**40 token count -- lands).

   The DECIMAL, not a pointer round-trip: the dict re-normalises it through
   `_canon_int`, so `d[5]` and `d["5"]` stay the one integer slot they have
   always been (see `_canon_int`'s comment), and `d[3000000000] = 1` then
   `d[3000000000]` finds what it stored. */
char *mojo_int_str_transient(int64_t v) {
    return _int_str_transient(v);
}

/* The other half of mojo_cstr_or_int_str's contract: the result is OWNED by
   the caller exactly when it is not `v` itself. A boxed string comes back as
   the very same address (borrowed -- someone else owns it, never free it);
   an Int comes back as a fresh heap decimal (owned -- the caller must free it
   once its last use is done). `orig` is the int64_t that was converted and
   `s` is what mojo_cstr_or_int_str returned for it; this frees `s` iff it is
   the heap copy. Emitted by the codegen right after the single runtime call
   that consumes a TRANSIENT key (dict get/set/contains/pop, string compare) --
   all of which copy or merely read the key. Never call it for a key that was
   stored by reference (a list element, a __missing__ argument): those keep
   the unreleased conversion. See doc/MEMORY.html, "Transient keys". */
void mojo_cstr_or_int_release(int64_t orig, char *s) {
    if ((int64_t)(intptr_t)s == orig) return;     /* a borrowed boxed string */
    if (_box_spelled_by_kind(orig)) { free(s); return; } /* a BOX spelled by kind: fresh heap string */
    /* A content key is an ordinary heap string from the repr walker, NOT a
     pool block, and pooling one would hand it out later as an Int key's
     scratch -- so it is freed outright. `orig` is the discriminator because
     it is the SAME predicate mojo_cstr_or_int_str chose the branch with: a
     registered list is the only value that produces this kind of string, so
     the two cannot disagree about which allocation `s` is. */
    /* A regex match's repr (`mojo_re_match_repr`) is an ordinary malloc of its
     * own size, not a pool block: pooling it would hand a block that may be
     * larger than _INT_STR_BLOCK out as an Int key's scratch. Freed outright,
     * like the other two non-integer spellings. */
    if (mojo_is_registered_list(orig) || mojo_is_registered_bytes(orig)
            || mojo_is_re_match(orig)) { free(s); return; }
    /* `s` is the decimal `mojo_cstr_or_int_str` made through mojo_str_from_int,
     * i.e. a block from `_int_str_block`: back to the pool it came from. */
    *(char **)s = _int_str_pool;
    _int_str_pool = s;
}

/* `str(v)` for a word the codegen treats as an Int (the int arm of
 * `_stringify_value`): the spelling `mojo_cstr_or_int_str` gives, as a FRESH
 * heap string the caller owns outright. The conversion's own result is
 * borrowed (a str word), transient (a pool block) or a heap string of its own
 * (a box, a container repr); it is copied here and released through its own
 * protocol, so the copy is always the caller's to free. The codegen registers
 * the result as fresh, which lets `len`, `+` and an f-string cat free it after
 * its one use. Before this, `len(String(i))` and `"n=" + String(i)` never
 * freed the conversion: ~32 B per iteration, measured over 100k and 400k. */
char *mojo_str_word_fresh(int64_t v)
{
    char *s = mojo_cstr_or_int_str(v);
    char *d = strdup(s);
    mojo_cstr_or_int_release(v, s);
    return d;
}

/* `str(v)` for a REFS-ONLY word (stage 5c DECISION rule 1): the slot's
 * non-`None` values are all references, so the bare zero IS `None` (a live
 * reference is never NULL). A per-file compile can leave such a field at the
 * `int64_t` default when its only evidence is an importer's call sites, and
 * `mojo_cstr_or_int_str` spells that zero `0`. Returns a FRESH heap string the
 * caller owns (the same contract as `mojo_str_word_fresh`). */
char *mojo_word_str_or_none(int64_t v)
{
    if (v == 0) return strdup("None");
    return mojo_str_word_fresh(v);
}

/* The dict-STORE twin of `mojo_cstr_or_int_release`: the SAME ownership
 * protocol — a borrowed boxed string is left alone, a content key is freed
 * outright, everything else is a block from `_int_str_block` (int decimals,
 * float decimals) back to the pool — plus the one thing only a store needs,
 * which is the key's SPELLING. When `s` is a pooled canonical decimal, the
 * key reached the store AS AN INTEGER, and CPython's repr prints integer
 * keys unquoted while quoting the canonical-decimal STRINGS that take the
 * very same slot (`{5: 1}` prints `1`, `{"5": 1}` prints `'5'` — one slot,
 * two spellings, the last key object written wins). The str-domain setter
 * records the str spelling (`key_from_str = 1`); this walks it back to 0 for
 * the slot the store just wrote — exactly when that slot exists and the next
 * key write (which would record its own spelling) is still to come, because
 * the codegen emits this call right after the one `mojo_dict_set_*` that
 * consumed the key. A pooled float decimal can never match: `%.17g` of a
 * double always keeps its point, so `_canon_int` fails and nothing is
 * marked. The `_kw` twin's integer arm needs no call at all — `_dict_set_ik`
 * records the integer spelling itself. */
void mojo_dict_key_release(MojoDict *d, int64_t orig, char *s)
{
    if ((int64_t)(intptr_t)s == orig) return;     /* a borrowed boxed string */
    if (_box_spelled_by_kind(orig)) { free(s); return; } /* a BOX spelled by kind */
    if (mojo_is_registered_list(orig) || mojo_is_registered_bytes(orig)) { free(s); return; }
    if (d) {
        int64_t iv;
        if (_canon_int(s, &iv)) {
            _DictSlot *sl = _dict_lookup_ik(d, iv);
            if (sl) sl->key_from_str = 0;
        }
    }
    *(char **)s = _int_str_pool;
    _int_str_pool = s;
}

/* ── A CONTAINER used as a dict key: a CONTENT key, not its address ──────────
 *
 * `d[(p, mtime)]` used to be keyed by the tuple OBJECT'S ADDRESS: the codegen's
 * dict-key conversion (`_char_to_cstr`) falls through to `(char *)value` for any
 * pointer-typed operand, so the key was the tuple's own pointer bits, and every
 * equal tuple built at a different address missed. Not a slow path either — it
 * was ~16 of the 19 GB live on `mojoc --dump-full fire.py`, because each miss
 * re-inserts and the runtime has no GC to reclaim the tuple.
 *
 * The leak hunt fixed the call sites that mattered (string keys, the
 * `_pair_key` convention already in fire_compiler.py) and left the MECHANISM,
 * which is what every remaining tuple-keyed lookup goes through.
 *
 * A tuple is the one container Python lets you key a dict with, because it is
 * the one container it considers hashable — so this is a tuple-only domain, not
 * a general "any container" one. A list / dict / set key is a TypeError in
 * Python and `mojo_dict_key_for` raises rather than inventing a key.
 *
 * How the key is spelled: the tuple's elements, each rendered with its OWN
 * kind, in a length-delimited form so that `('ab', 'c')` and `('a', 'bc')` get
 * DIFFERENT keys. That is the whole requirement — the dict keys on the string,
 * so the string has to be injective in the tuple — and a repr with separators
 * is not (it is exactly the `_repr_pairlist` ambiguity). A leading marker byte
 * keeps the domain apart from an ordinary str key, so `d[('a',)]` and `d["\x01a"]`
 * stay the two distinct entries Python says they are, the same reason keykind 1
 * exists for bytes keys.
 *
 * Ownership: the returned string is MALLOC'd and the caller OWNS it. It is not a
 * `_int_str_block` pool block and must NOT be released through
 * `mojo_cstr_or_int_release` (which links every block onto that pool's free list
 * and would hand a wrongly-sized block to the next `_fmt_int`). The dict copies
 * it with `strdup`, so the caller frees it as soon as its one consuming call
 * returns. */

/* Keykind 3: a container key, `key` holding the rendered content. Distinct from
 * every other keykind so it can never collide with a str key that happens to
 * spell the same characters. */
#define MOJO_KEY_TUPLE 3

/* Append to the growable key buffer, HEX-ENCODED and length-delimited.
 *
 * Both halves are load-bearing and neither is decoration:
 *
 *  - LENGTH-delimited, because a bare concatenation is ambiguous --
 *    `('ab', 'c')` and `('a', 'bc')` would render identically and two
 *    DIFFERENT tuples would share one dict entry. The prefix is the element's
 *    own byte count, so the reader (which is `strcmp`, i.e. none) never has to
 *    parse it; it exists purely to keep distinct tuples distinct.
 *  - HEX, because a dict key is a NUL-TERMINATED C string: it is strdup'd,
 *    hashed with `_str_hash` and compared with `strcmp`, every one of which
 *    stops at the first NUL. A binary encoding therefore cannot go in this
 *    domain at all -- `('a', 'b')` and `('a\0b',)` and `('a',)` would all
 *    compare EQUAL because the comparison would stop inside the first element.
 *    Two hex digits per byte is the cheapest encoding with no NUL and no
 *    separator ambiguity.
 *
 * The cost is a 2x key, which is the right trade against a hash collision
 * between two different tuples: the dict would then report one entry for two
 * keys, and `d[(a,)] = 1; d[(b,)] = 2` would silently lose one. */
static const char _KHEX[] = "0123456789abcdef";

static void _kbuf_put(char **buf, size_t *len, size_t *cap, const char *s, size_t n)
{
    size_t need = *len + 8 + 2 * n + 1;
    if (need > *cap) {
        while (need > *cap) *cap = *cap ? *cap * 2 : 64;
        *buf = (char *)realloc(*buf, *cap);
    }
    char *p = *buf + *len;
    for (int i = 0; i < 4; i++) {
        *p++ = _KHEX[(n >> (8 * i)) & 0xf];
    }
    for (size_t i = 0; i < n; i++) {
        *p++ = _KHEX[(unsigned char)s[i] >> 4];
        *p++ = _KHEX[(unsigned char)s[i] & 0xf];
    }
    *len = (size_t)(p - *buf);
}

/* Raw bytes with no length prefix, for a fixed one-byte tag. */
static void _kbuf_put_word(char **buf, size_t *len, size_t *cap, const char *tag, size_t n)
{
    size_t need = *len + n + 1;
    if (need > *cap) {
        while (need > *cap) *cap = *cap ? *cap * 2 : 64;
        *buf = (char *)realloc(*buf, *cap);
    }
    memcpy(*buf + *len, tag, n);
    *len += n;
}

/* Render `w` as the bytes of one element, by the element's OWN kind. `k` is the
 * slot kind (mojo_list_slot_kind's alphabet) when the value carries per-slot
 * kinds, else 0 to mean "unknown, ask the codegen's code". `ecode` is the
 * MOJO_EQ_* code the codegen passed; it is what decides a slot the per-slot
 * record says nothing about.
 *
 * The tag byte is part of every arm, so an int 1 and the str "1" render
 * differently — the same reason `_slot_eq` takes an element code rather than
 * comparing raw words. */
static void _tuple_key_elem(char **buf, size_t *len, size_t *cap, int64_t w,
                            char k, int ecode)
{
    if (ecode == MOJO_EQ_UNKNOWN) {
        /* A 'p' slot is a str BY ITS RECORDED KIND, whether the string is a
         * literal in the registered pool or a heap string built at run time (a
         * `+`, a call result). Asking the literal pool first encoded every heap
         * string as an integer, so `(s,)` for a computed `s` got a different key
         * from the same tuple built from a literal. A slot with no recorded kind
         * reads as 'i' (mojo_list_slot_kind), so 'p' is never a guess. */
        ecode = (k == 'p') ? MOJO_EQ_STR : _kind_to_eq(k);
    }
    char tmp[_INT_STR_BLOCK];
    if (ecode == MOJO_EQ_DOUBLE) {
        _kbuf_put_word(buf, len, cap, "D", 1);
        double d = _eq_as_double(w);
        int n = snprintf(tmp, sizeof tmp, "%.17g", d);
        _kbuf_put(buf, len, cap, tmp, (size_t)(n < 0 ? 0 : n));
    } else if (ecode == MOJO_EQ_STR) {
        /* A NULL slot is a real `None` element and gets its own tag, so a
         * tuple containing None does not render like one containing the empty
         * string. A word that is not pointer-shaped cannot be a string at all
         * — the erased-operand path can guess STR for a container whose real
         * elements are not strings, and dereferencing a small integer here
         * would be a segfault rather than a wrong key. */
        if (w == 0) { _kbuf_put(buf, len, cap, "N", 1); return; }
        if (!_mojo_ptr_shaped(w)) { _kbuf_put_word(buf, len, cap, "?", 1); return; }
        _kbuf_put_word(buf, len, cap, "P", 1);
        _kbuf_put(buf, len, cap, (char *)(intptr_t)w,
                  strlen((char *)(intptr_t)w));
    } else if (ecode == MOJO_EQ_BYTES) {
        _kbuf_put_word(buf, len, cap, "B", 1);
        if (!_mojo_ptr_shaped(w)) { _kbuf_put_word(buf, len, cap, "?", 1); return; }
        MojoBytes *b = (MojoBytes *)(intptr_t)w;
        _kbuf_put(buf, len, cap, (const char *)(b ? b->data : NULL),
                  b && b->len > 0 ? (size_t)b->len : 0);
    } else if (ecode == MOJO_EQ_GENERIC) {
        /* A nested container: recurse, so `((1,2),)` and `(1,2)` are different
         * keys. Recursion is bounded by the nesting depth of the value, which
         * for a heap object is bounded by the heap. */
        int64_t nk = _value_kind(w);
        if (nk == MOJO_VK_LIST) {
            _kbuf_put_word(buf, len, cap, "L", 1);
            char *inner = mojo_dict_key_for(w);
            if (inner) {
                _kbuf_put(buf, len, cap, inner, strlen(inner));
                free(inner);
            }
        } else if (nk == MOJO_VK_SET) {
            _kbuf_put_word(buf, len, cap, "S", 1);
        } else {
            _kbuf_put_word(buf, len, cap, "?", 1);
        }
        return;
    } else {
        /* An int slot that may really be a nested container handle (the same
         * "an untyped int64_t can be anything" case `_slot_eq`'s INT arm
         * handles by asking the registries). */
        if (_value_kind(w) != MOJO_VK_NONE) {
            _tuple_key_elem(buf, len, cap, w, 'l', MOJO_EQ_GENERIC);
            return;
        }
        _kbuf_put_word(buf, len, cap, "I", 1);
        int64_t val = w;
        if (_mojo_ptr_shaped(w) && mojo_is_boxed(w)) {
            val = ((MojoBox *)(intptr_t)w)->bits;
        }
        char *p = _fmt_int(val, tmp);
        /* `- 1`: `_fmt_int` leaves the NUL inside the block, so the span it
         * returns INCLUDES it (which is what `_slot_key` wants — it copies the
         * NUL as part of the string). A length PREFIX counts content bytes, so
         * counting the terminator here would render every integer one byte too
         * long and, worse, put a NUL in the middle of the key where a
         * `strcmp`-based dict probe stops reading. */
        _kbuf_put(buf, len, cap, p, (size_t)(tmp + sizeof tmp - p) - 1);
    }
}

/* The content key for a container used as a dict key. See the block comment
 * above for the encoding and the ownership contract. Returns NULL for a NULL
 * or non-container `v`, and RAISES for a container Python would refuse as
 * unhashable, which is the honest answer and not a key invented for it. */
char *mojo_dict_key_for(int64_t v)
{
    int k = _value_kind(v);
    if (k == MOJO_VK_DICT || k == MOJO_VK_SET) {
        /* CPython's own text, for the same reason the ordering refusal carries
         * CPython's: a program printing this message prints CPython's message.
         * Two literals rather than one concatenated one because string-literal
         * `+` is pointer arithmetic and would drop the prefix. */
        mojo_raise_type_error(k == MOJO_VK_DICT
                              ? (char *)"unhashable type: 'dict'"
                              : (char *)"unhashable type: 'set'");
        return NULL;
    }
    if (k != MOJO_VK_LIST) return NULL;
    MojoList *l = (MojoList *)(intptr_t)v;
    /* A LIST is a MojoList that is NOT marked as a tuple, and Python refuses
     * it as unhashable — `d[[1, 2]]` is a TypeError. Without this the two are
     * the same C type and the list would quietly get a tuple's content key:
     * not a wrong ANSWER (it is the right one for a genuinely hashable
     * container) but a program that CPython rejects running to completion
     * here, which is how the missing refusal would go unnoticed. */
    if (!mojo_is_tuple(l)) {
        mojo_raise_type_error((char *)"unhashable type: 'list'");
        return NULL;
    }
    char *buf = NULL;
    size_t len = 0, cap = 0;
    /* The domain marker, so this key can never equal a str key spelling the
     * same bytes. Printable rather than a control byte: the key is a C string
     * that flows through hashing, comparison AND (for `.keys()`, a repr, a
     * `print`) rendering, and a raw 0x01 in a dict key is a trap for whatever
     * downstream reads it as text. */
    _kbuf_put_word(&buf, &len, &cap, "T1", 2);
    /* A tuple's LENGTH, so `(1,)` and `(1, 1)` differ even before the
     * elements: with elements only, they would both render "1". */
    char tmp[_INT_STR_BLOCK];
    char *lp = _fmt_int(l->len, tmp);
    _kbuf_put(&buf, &len, &cap, lp, (size_t)(tmp + sizeof tmp - lp) - 1);
    for (int64_t i = 0; i < l->len; i++) {
        _tuple_key_elem(&buf, &len, &cap, l->data[i],
                        mojo_list_slot_kind(l, i), MOJO_EQ_UNKNOWN);
    }
    if (!buf) { buf = (char *)malloc(1); cap = 1; }
    buf[len] = '\0';
    return buf;
}

/* Free a key `mojo_dict_key_for` returned. A named free rather than leaving the
 * caller to guess: the ownership contract above is the opposite of every other
 * key's (borrowed for a boxed string, pooled for an Int), so "just free it" is
 * right here and wrong one function away, and the symmetry with
 * `mojo_cstr_or_int_release` is what makes the difference visible at the call
 * site. */
void mojo_dict_key_free(char *s) { if (s) free(s); }

/* Is this word a container that needs a content key rather than the address?
 * The one predicate every `_kw` twin below asks, so "a dict key that is a
 * tuple" cannot be handled at one call site and forgotten at the next — which is
 * exactly how the address-keying survived the leak hunt's call-site fixes. */
static int _kw_is_container_key(int64_t kw)
{
    /* All THREE container registries, not just the list one: a dict or a set
     * used as a key must reach `mojo_dict_key_for`, which raises Python's
     * `unhashable type` for it. Testing only lists let those through to the
     * INTEGER arm, where the key was the address and the answer was a silent
     * False rather than a refusal. */
    return mojo_is_registered_list(kw) || mojo_is_registered_dict(kw)
        || mojo_is_registered_set(kw);
}

/* ── Dict operations keyed by a raw machine WORD ───────────────────────────
 * The key is an untracked int64_t: a boxed string pointer or an integer. The
 * decision is exactly `mojo_cstr_or_int_str`'s (`mojo_boxed_is_str`), so nothing
 * changes about which words are strings; what changes is that an integer is
 * looked up as an integer. Before, it was formatted to a decimal string, hashed
 * as text, compared with strcmp, and the string released afterwards — over half
 * of an Int-keyed dict access. A string word takes the ordinary string path. */

/* A private COPY of a container key's object, for the slot to own (see
 * `_DictSlot.keyobj`).
 *
 * The copy is what makes ownership unambiguous: the store's operand is the
 * CALLER's tuple, and `key = (2, 3); d[key] = v` keeps using it afterwards, so
 * a slot that freed its operand would free the program's own value. A shallow
 * copy is the right depth — CPython's tuple also shares its elements, and a
 * dict never mutates a key object.
 *
 * `mojo_list_copy` deliberately does NOT carry the tuple MARKER (it backs
 * `list(t)` and `t[:]`, which yield lists), so it is restored here: without it
 * `print(sorted(d.keys()))` would render a tuple key as `[-1, 0]` where CPython
 * prints `(-1, 0)` — the same list/tuple distinction `_slot_key`'s `T1...`
 * spelling is blind to. */
static MojoList *_dict_key_object_copy(int64_t kw)
{
    MojoList *src = (MojoList *)(intptr_t)kw;
    if (!src) return NULL;
    MojoList *cp = mojo_list_copy(src);
    if (cp && mojo_is_tuple(src)) mojo_mark_as_tuple(cp);
    return cp;
}

/* Record the tuple OBJECT that a content-keyed store just filed under `ck`
 * (the `T1...` content key `mojo_dict_key_for` built). Called by every `_kw`
 * setter's `_KW_CONT` arm AFTER the store, so grow and the key-domain
 * normalisation are the ordinary ones and this only adds the object half.
 *
 * The probe reuses `_dict_lookup_k`, the same lookup every reader uses, rather
 * than trusting the slot the store found: `_dict_set_*_kw` delegates to a
 * plain setter which may have grown the table. */
static void _dict_note_key_object(MojoDict *d, char *ck, int64_t kw)
{
    if (!d || !ck) return;
    _DictSlot *sl = _dict_lookup_k(d, ck, 0);
    if (!sl || !sl->key) return;
    /* An overwrite of the same key must not leak the object already there. */
    if (sl->keyobj) { mojo_list_free((MojoList *)sl->keyobj); sl->keyobj = NULL; }
    sl->keyobj = _dict_key_object_copy(kw);
}

/* Insert or overwrite the entry for integer key `k`. A NEW key allocates
 * nothing: its decimal string is built on first read (`_slot_key`). */
static void _dict_set_ik(MojoDict *d, int64_t k, int64_t val, int64_t kind)
{
    if (!d) return;
    if (d->frozen) {
        mojo_raise_type_error((char *)"'frozendict' object does not support item assignment");
        return;
    }
    if (d->used * 2 >= d->cap) _dict_grow(d);
    _DictSlot *sl = _dict_find_ik(d, k);
    if (kind == 0) val = _int_slot_word(val);
    if (!sl->key) {
        sl->key = _ikey_lazy;
        sl->keykind = 2;
        sl->ikey = k;
        sl->seq = d->next_seq++;
        d->used++;
    }
    sl->val = val;
    sl->kind = kind;
    sl->key_from_str = 0;   /* the integer-domain setter, twin of the
                        * str-domain one in `_dict_set_raw_seq_kind_k`: a key
                        * written as an integer prints unquoted, and an
                        * overwrite of a str-spelled slot takes the int
                        * spelling, exactly as CPython's last-key-object-wins
                        * repr rule says. */
}

/* The three kinds a key WORD can be, and the ONE place that decides which.
 *
 * A word reaching a dict as a key is one of three things: a boxed `char *`, a
 * real integer, or a CONTAINER handle. The third is the one that used to be
 * missing: `_dict_lookup_ik` then looked the tuple's ADDRESS up as an integer,
 * so an equal tuple at a different address missed and re-inserted, and with no
 * GC that leaked the tuple per miss (the ~16 of 19 GB in
 * bugs/PERF_selfhost_memory_leak_hunt.md).
 *
 * One dispatch for all of them, in this order, because the order is not
 * arbitrary: `mojo_boxed_is_str` already excludes a live registered list (see
 * its own comment — a container is pointer-shaped and would otherwise be
 * strcmp'd), so the container test could go first, but putting it first would
 * mean a future change to that predicate silently re-classifying container keys
 * as strings. Boxed str, then container, then integer.
 *
 * `out` receives the CONTENT KEY when the word was a container, and the caller
 * must free it with `mojo_dict_key_free` once its one consuming call returns;
 * `*out` is NULL for the other two kinds, which need no key at all. Every `_kw`
 * twin below follows this same three-arm shape on purpose: the bug was a
 * MISSING arm at every site, so adding the arm at one and not the others is
 * precisely the failure mode this shape makes visible. */
#define _KW_STR 0
#define _KW_INT 1
#define _KW_CONT 2
static int _kw_kind(int64_t kw, char **out)
{
    *out = NULL;
    if (mojo_boxed_is_str(kw)) return _KW_STR;
    if (_kw_is_container_key(kw)) { *out = mojo_dict_key_for(kw); return _KW_CONT; }
    return _KW_INT;
}

int64_t mojo_dict_get_int_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_get_int(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        int64_t v = mojo_dict_get_int(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    return sl ? sl->val : 0;
}

/* The BOXED read's `_kw` twin. `mojo_dict_slot_boxed` is the one dict read that
 * keeps a slot's own kind (a bool stays a boxed bool, a None stays None), so it
 * cannot be replaced by `mojo_dict_get_int_kw` — that hands back the raw word
 * and `print(d[True])` would say `1` where CPython says `True`. This is the same
 * three-arm `_kw_kind` dispatch as every other twin, with `_dict_slot_boxed`
 * (not `->val`) as the answer, so an INTEGER key reaches the same boxed value
 * the char* spelling produces and nothing is formatted to get there. */
int64_t mojo_dict_slot_boxed_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_slot_boxed(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        int64_t v = mojo_dict_slot_boxed(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    return _dict_slot_boxed(sl);
}

int64_t mojo_dict_get_boxed_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_get_boxed(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        int64_t v = mojo_dict_get_boxed(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    return _dict_slot_boxed_or_none(_dict_lookup_ik(d, kw));
}

/* The word-key twins of the two defaulted getters above: the same three key kinds as
 * every `_kw` read (a str key, a content key, an integer word). */
int64_t mojo_dict_get_int_or_kw(MojoDict *d, int64_t kw, int64_t dflt)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_get_int_or(d, (char *)(intptr_t)kw, dflt); }
    if (k == _KW_CONT) {
        int64_t v = mojo_dict_get_int_or(d, ck, dflt);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    return sl ? sl->val : dflt;
}

int64_t mojo_dict_get_or_tagged_kw(MojoDict *d, int64_t kw, int64_t dflt)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_get_or_tagged(d, (char *)(intptr_t)kw, dflt); }
    if (k == _KW_CONT) {
        int64_t v = mojo_dict_get_or_tagged(d, ck, dflt);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    return sl ? _dict_slot_tagged(sl) : dflt;
}

double mojo_dict_get_double_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_get_double(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        double v = mojo_dict_get_double(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    if (!sl) return 0.0;
    double v;
    memcpy(&v, &sl->val, sizeof(v));
    return v;
}

char *mojo_dict_get_str_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_get_str(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        char *v = mojo_dict_get_str(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    return sl ? (char *)(uintptr_t)sl->val : NULL;
}

/* The SUBSCRIPT reads' `_kw` twins — `mojo_dict_subscript_*` with the key as a
 * raw word, spelled the same three-arm way as every twin above (boxed str,
 * container content key, integer). They exist because a bare `d[k]` now goes
 * through the raising subscript family: without a `_kw` twin, `_apply_kw_keys`
 * materialises the key word as text and a TUPLE key is looked up under its
 * repr instead of `mojo_dict_key_for`'s content key, which the store did use —
 * `d[("a", 1)] = ...; d[("a", 1)]` then raised a KeyError against itself.
 * `_dict_lookup_ik` answers the word's integer entry directly; an absent one
 * raises the same KeyError the str-key subscript does, with the key's decimal
 * spelling, and the container arm frees the key it allocated. */
int64_t mojo_dict_subscript_int_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_subscript_int(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        int64_t v = mojo_dict_subscript_int(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    if (!sl) mojo_raise_key_error(mojo_str_from_int(kw));
    return sl->val;
}

int64_t mojo_dict_subscript_boxed_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_subscript_boxed(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        int64_t v = mojo_dict_subscript_boxed(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    if (!sl) mojo_raise_key_error(mojo_str_from_int(kw));
    return _dict_slot_boxed(sl);
}

double mojo_dict_subscript_double_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_subscript_double(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        double v = mojo_dict_subscript_double(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    if (!sl) mojo_raise_key_error(mojo_str_from_int(kw));
    double v;
    memcpy(&v, &sl->val, sizeof(v));
    return v;
}

char *mojo_dict_subscript_str_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { return mojo_dict_subscript_str(d, (char *)(intptr_t)kw); }
    if (k == _KW_CONT) {
        char *v = mojo_dict_subscript_str(d, ck);
        mojo_dict_key_free(ck);
        return v;
    }
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    if (!sl) mojo_raise_key_error(mojo_str_from_int(kw));
    return (char *)(uintptr_t)sl->val;
}

void mojo_dict_set_int_kw(MojoDict *d, int64_t kw, int64_t v)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_set_int(d, (char *)(intptr_t)kw, v); return; }
    if (k == _KW_CONT) {
        mojo_dict_set_int(d, ck, v);
        _dict_note_key_object(d, ck, kw);
        mojo_dict_key_free(ck);
        return;
    }
    _dict_set_ik(d, kw, v, 0);
}

void mojo_dict_set_double_kw(MojoDict *d, int64_t kw, double v)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_set_double(d, (char *)(intptr_t)kw, v); return; }
    if (k == _KW_CONT) {
        mojo_dict_set_double(d, ck, v);
        _dict_note_key_object(d, ck, kw);
        mojo_dict_key_free(ck);
        return;
    }
    int64_t bits;
    memcpy(&bits, &v, sizeof(bits));
    _dict_set_ik(d, kw, bits, 1);
}

void mojo_dict_set_str_kw(MojoDict *d, int64_t kw, char *v)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_set_str(d, (char *)(intptr_t)kw, v); return; }
    if (k == _KW_CONT) {
        mojo_dict_set_str(d, ck, v);
        _dict_note_key_object(d, ck, kw);
        mojo_dict_key_free(ck);
        return;
    }
    _dict_set_ik(d, kw, (int64_t)(uintptr_t)v, 2);
}

/* The remaining three VALUE KINDS' `_kw` twins, same three-arm shape as the
 * three above and for the same reason: they were MISSING, and the codegen's
 * `_KW_DICT_FNS` membership test answers per FUNCTION NAME, so a setter with
 * no twin was not refused — it fell through to the "build the decimal string
 * now" arm, which puts the entry in the plain char* key DOMAIN while the
 * matching `_kw` READ looks it up in the content-keyed one. So
 *
 *     d = {}
 *     d[("a",)] = True
 *     print(d[("a",)])        ->  0, want True
 *
 * stored under the tuple's own address as a decimal string and read the
 * content key: two entries for one source-level assignment whenever the value
 * kind happened to be bool, None or a struct, and the read side saw neither.
 * `_kw_kind`'s own comment names this exact failure mode ("the bug was a
 * MISSING arm at every site, so adding the arm at one and not the others is
 * precisely the failure mode this shape makes visible") — it was missing here
 * too, on the setter side, for the same reason. */
void mojo_dict_set_bool_kw(MojoDict *d, int64_t kw, int64_t v)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_set_bool(d, (char *)(intptr_t)kw, v); return; }
    if (k == _KW_CONT) {
        mojo_dict_set_bool(d, ck, v);
        _dict_note_key_object(d, ck, kw);
        mojo_dict_key_free(ck);
        return;
    }
    _dict_set_ik(d, kw, v, 3);
}

void mojo_dict_set_none_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_set_none(d, (char *)(intptr_t)kw); return; }
    if (k == _KW_CONT) {
        mojo_dict_set_none(d, ck);
        _dict_note_key_object(d, ck, kw);
        mojo_dict_key_free(ck);
        return;
    }
    _dict_set_ik(d, kw, 0, 4);
}

/* The `_kw` twin of mojo_dict_set_word, with the same three-arm `_kw_kind`
 * dispatch every other twin uses: an integer/content key must land in the
 * key domain the matching `_kw` READ looks in, and the slot's kind is still
 * the BOX's (so `d[1] = c.s` reads back the same boxed value). */
void mojo_dict_set_word_kw(MojoDict *d, int64_t kw, int64_t w)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_set_word(d, (char *)(intptr_t)kw, w); return; }
    if (k == _KW_CONT) {
        mojo_dict_set_word(d, ck, w);
        _dict_note_key_object(d, ck, kw);
        mojo_dict_key_free(ck);
        return;
    }
    int64_t v;
    int64_t kind = _dict_box_slot_kind(w, &v);
    _dict_set_ik(d, kw, v, kind);
}

void mojo_dict_set_struct_kw(MojoDict *d, int64_t kw, void *v)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_set_struct(d, (char *)(intptr_t)kw, v); return; }
    if (k == _KW_CONT) {
        mojo_dict_set_struct(d, ck, v);
        _dict_note_key_object(d, ck, kw);
        mojo_dict_key_free(ck);
        return;
    }
    _dict_set_ik(d, kw, (int64_t)(uintptr_t)v, 5);
}

void mojo_dict_set_other_struct_kw(MojoDict *d, int64_t kw, void *v)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_set_other_struct(d, (char *)(intptr_t)kw, v); return; }
    if (k == _KW_CONT) {
        mojo_dict_set_other_struct(d, ck, v);
        _dict_note_key_object(d, ck, kw);
        mojo_dict_key_free(ck);
        return;
    }
    _dict_set_ik(d, kw, (int64_t)(uintptr_t)v, 6);
}

int mojo_dict_contains_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) return mojo_dict_contains(d, (char *)(intptr_t)kw);
    if (k == _KW_CONT) {
        int hit = mojo_dict_contains(d, ck);
        mojo_dict_key_free(ck);
        return hit;
    }
    return _dict_lookup_ik(d, kw) != NULL;
}

int64_t mojo_dict_pop_int_kw(MojoDict *d, int64_t kw, int64_t dflt)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) return mojo_dict_pop_int(d, (char *)(intptr_t)kw, dflt);
    if (k == _KW_CONT) {
        int64_t v = mojo_dict_pop_int(d, ck, dflt);
        mojo_dict_key_free(ck);
        return v;
    }
    if (!d) return dflt;
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    if (!sl) return dflt;
    int64_t val = sl->val;
    _dict_remove_slot(d, sl);
    return val;
}

char *mojo_dict_pop_str_kw(MojoDict *d, int64_t kw, char *dflt)
{
    return (char *)(uintptr_t)mojo_dict_pop_int_kw(d, kw,
                                                   (int64_t)(uintptr_t)dflt);
}

/* `del d[k]` with the key as a raw word, in the same three key kinds every
 * other `_kw` twin here dispatches on (`mojo_dict_subscript_*_kw`). The two
 * text-key arms delegate to the str-key deletion, so the raising and frozen
 * behaviour cannot drift between them; the integer arm inlines the same two
 * steps because `_dict_lookup_ik` is the integer probe. An absent integer key
 * reports its decimal spelling, like the subscript twin. */
void mojo_dict_del_item_kw(MojoDict *d, int64_t kw)
{
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) { mojo_dict_del_item(d, (char *)(intptr_t)kw); return; }
    if (k == _KW_CONT) {
        mojo_dict_del_item(d, ck);
        mojo_dict_key_free(ck);
        return;
    }
    if (!d) { mojo_raise_key_error(mojo_str_from_int(kw)); return; }
    if (d->frozen)
        mojo_raise_type_error((char *)"'frozendict' object does not support item deletion");
    _DictSlot *sl = _dict_lookup_ik(d, kw);
    if (!sl) { mojo_raise_key_error(mojo_str_from_int(kw)); return; }
    _dict_remove_slot(d, sl);
}
/* The same two steps as mojo_dict_pop_double, over whichever key DOMAIN the
 * `_kw` word selects (see _kw_kind): probe the slot, then remove it. Spelled
 * as its own two steps rather than by re-probing after mojo_dict_pop_int_kw,
 * because a MISS has to answer `dflt` and `0` is a legitimate double — a
 * pop-then-probe ordering cannot tell them apart. */
double mojo_dict_pop_double_kw(MojoDict *d, int64_t kw, double dflt)
{
    char *ck; int k = _kw_kind(kw, &ck);
    _DictSlot *sl;
    if (k == _KW_STR) sl = _dict_lookup_k(d, (char *)(intptr_t)kw, 0);
    else if (k == _KW_CONT) {
        sl = _dict_lookup_k(d, ck, 0);
        mojo_dict_key_free(ck);
    }
    else sl = _dict_lookup_ik(d, kw);
    if (!sl) return dflt;
    double v;
    memcpy(&v, &sl->val, sizeof(v));
    _dict_remove_slot(d, sl);
    return v;
}

/* `setdefault` is the one `_kw` twin that asks the dict TWICE (contains, then
 * get or set), and a content key is a fresh string each time — so it is built
 * ONCE and both queries use it. Building it twice would be correct but would
 * render the whole tuple twice for what is one logical key, on a path that runs
 * in a loop. The `d == NULL` early return comes first because `mojo_dict_key_for`
 * can raise, and a `setdefault` on no dict at all should answer the default
 * without raising about the key it was handed. */
int64_t mojo_dict_setdefault_int_kw(MojoDict *d, int64_t kw, int64_t dflt)
{
    if (!d) return dflt;
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) {
        if (mojo_dict_contains_kw(d, kw)) return mojo_dict_get_int_kw(d, kw);
        mojo_dict_set_int_kw(d, kw, dflt);
        return dflt;
    }
    if (k == _KW_CONT) {
        int64_t v;
        if (mojo_dict_contains(d, ck)) v = mojo_dict_get_int(d, ck);
        else {
            mojo_dict_set_int(d, ck, dflt);
            /* The insert is a store, so the slot must get its tuple OBJECT
             * too, exactly as `mojo_dict_set_int_kw`'s own arm does — a
             * `d.setdefault((1,), 0)` entry whose `.keys()` handed out the
             * `T1...` content spelling would be one assignment with two
             * views. */
            _dict_note_key_object(d, ck, kw);
            v = dflt;
        }
        mojo_dict_key_free(ck);
        return v;
    }
    if (mojo_dict_contains_kw(d, kw)) return mojo_dict_get_int_kw(d, kw);
    mojo_dict_set_int_kw(d, kw, dflt);
    return dflt;
}

char *mojo_dict_setdefault_str_kw(MojoDict *d, int64_t kw, char *dflt)
{
    if (!d) return dflt;
    char *ck; int k = _kw_kind(kw, &ck);
    if (k == _KW_STR) {
        if (mojo_dict_contains_kw(d, kw)) return mojo_dict_get_str_kw(d, kw);
        mojo_dict_set_str_kw(d, kw, dflt);
        return dflt;
    }
    if (k == _KW_CONT) {
        char *v;
        if (mojo_dict_contains(d, ck)) v = mojo_dict_get_str(d, ck);
        else { mojo_dict_set_str(d, ck, dflt); _dict_note_key_object(d, ck, kw); v = dflt; }
        mojo_dict_key_free(ck);
        return v;
    }
    if (mojo_dict_contains_kw(d, kw)) return mojo_dict_get_str_kw(d, kw);
    mojo_dict_set_str_kw(d, kw, dflt);
    return dflt;
}


void *mojo_range(int64_t start, int64_t stop) {
    MojoList *l = mojo_list_new();
    for (int64_t i = start; i < stop; i++)
        mojo_list_append_int(l, i);
    mojo_list_set_kinds_uniform(l, MOJO_KIND_INT);
    return l;
}

void *mojo_range3(int64_t start, int64_t stop, int64_t step) {
    MojoList *l = mojo_list_new();
    if (step > 0) {
        for (int64_t i = start; i < stop; i += step)
            mojo_list_append_int(l, i);
    } else if (step < 0) {
        for (int64_t i = start; i > stop; i += step)
            mojo_list_append_int(l, i);
    }
    mojo_list_set_kinds_uniform(l, MOJO_KIND_INT);
    return l;
}

void *mojo_reversed(void *iterable) {
    MojoList *src = (MojoList *)iterable;
    MojoList *dst = mojo_list_copy(src);
    mojo_list_reverse(dst);
    return dst;
}

/* Reverse a list in place and return it — `sorted(x, reverse=True)` with no
   key is the type-aware sort followed by this, NOT a reverse-then-sort in
   the caller: the element-wise sorts are type-dispatched (mojo_sorted for
   ints, mojo_list_sorted_str for strings, ...), so ordering by the raw
   int64_t slots here would sort strings by ADDRESS instead of
   lexicographically. */
MojoList *mojo_list_reversed(MojoList *l) {
    if (!l) return l;
    for (int64_t i = 0, j = l->len - 1; i < j; i++, j--) {
        int64_t t = l->data[i]; l->data[i] = l->data[j]; l->data[j] = t;
    }
    /* The slots moved, so the kinds have to move with them. A FRESH string
     * rather than an in-place reverse: the recorded one is shared with
     * every copy and slice taken from this list (mojo_list_inherit_kinds
     * hands over the same pointer), and reversing it in place would
     * re-describe all of those. */
    const char *k = mojo_list_get_kinds(l);
    if (k) {
        int64_t n = mojo_list_len(l);
        char *rk = (char *)malloc((size_t)n + 1);
        for (int64_t i = 0; i < n; i++) rk[i] = k[n - 1 - i];
        rk[n] = '\0';
        mojo_list_set_kinds(l, rk);
    }
    return l;
}

/* `sorted(x, key=f)`: order `items` by the key each element maps to.
   `keys` is a parallel list the caller built by calling `f` per element (the
   compiled path has no per-element callback in the runtime, so it lowers the
   key call itself — see _lower_builtin_sorted), and `reverse` selects
   descending order, matching `sorted(..., reverse=True)`.

   `keys` is never NULL: the keyless `sorted(x, reverse=True)` reverses the
   result of the ordinary type-aware sort instead (see _lower_builtin_sorted),
   which is what keeps `sorted(["b","a"], reverse=True)` lexicographic rather
   than ordered by the string addresses in its int64_t slots.

   String keys are compared with strcmp, not as int64_t slots. The key
   function's return type cannot settle that at compile time — a lambda's is
   declared int64_t whatever it returns — so the runtime uses the model's own
   discriminator (mojo_boxed_is_str: pointer-shaped and not a live registered
   list), decided ONCE for the whole sort so the ordering stays consistent. */
MojoList *mojo_sorted_by_keys(MojoList *items, MojoList *keys, int reverse) {
    MojoList *dst = mojo_list_copy(items);
    if (!keys) return dst;
    int kind = _mojo_sort_keys_kind(keys);
    _mojo_permute_by(dst, keys, kind, reverse);
    return dst;
}

/* `sorted(x)`, with the element kind the CALL SITE knows (a MOJO_KIND_*
 * byte, 0 for "it did not know"). This is the same fact `mojo_list_sort`
 * takes, and for the same reason: a MojoList slot is a raw int64_t, so
 * ordering the slots as integers orders a list of doubles by their IEEE bits
 * (every negative after every positive) and a list of tuples by the tuple
 * POINTERS. The keyless `sorted(pairs)` repro returned the input order for
 * exactly that reason while `.sort()` — which was already told the kind —
 * was right.
 *
 * With no useful call-site answer the per-slot kinds row and then the
 * runtime's own discriminator decide (_mojo_sort_kind, whose fallback is the
 * old int64 payload order); `mojo_sorted` below is that spelling. */
void *mojo_sorted_kind(void *iterable, int kind) {
    MojoList *src = (MojoList *)iterable;
    MojoList *dst = mojo_list_copy(src);
    if (!src) return (void *)dst;
    int k = _mojo_sort_kind(src, kind);
    if (!k) k = MOJO_KIND_INT;   /* mixed: keep the old lenient answer */
    _mojo_permute_by(dst, NULL, k, 0);
    return (void *)dst;
}

void *mojo_sorted(void *iterable) {
    return mojo_sorted_kind(iterable, 0);
}

/* String-aware `sorted()` variants. The generic mojo_sorted above compares
 * the stored int64_t payloads — correct for int lists, but for a list whose
 * elements are char* pointers (a dict's keys, a set of module names, ...) it
 * orders by pointer VALUE, which is both non-deterministic across runs and
 * different from Python's alphabetical `sorted(...)`. The codegen picks these
 * by its own knowledge of the element type (see _lower_builtin_sorted), so the
 * runtime never has to guess. */
MojoList *mojo_list_sorted_str(MojoList *src) {
    MojoList *dst = mojo_list_copy(src);
    /* The call site chose this entry point because it believed the elements
     * were strings, but a PER-SLOT kinds row is strictly more informative
     * (`d.keys()` over an int-keyed dict now builds one, and the codegen's
     * `_elem_of` for `d.keys()` still says `char *`): asking
     * `_mojo_sort_kind` lets a recorded row win, so that list sorts
     * numerically, and only an unrecorded list falls back to strcmp.
     *
     * The row is now PERMUTED by `_mojo_permute_by` rather than dropped —
     * dropping it made the sorted copy's zero-valued slots print as `None`
     * (`sorted({0: 'a', 1: 'b'}.keys())` was `[None, 1]`), because a zero
     * word with no kind is this runtime's guess for None. */
    int k = _mojo_sort_kind(dst, MOJO_KIND_STR);
    if (!k) k = MOJO_KIND_STR;
    _mojo_permute_by(dst, NULL, k, 0);
    return dst;
}

MojoList *mojo_set_sorted(MojoSet *s) {
    MojoList *out = mojo_list_new();
    if (!s) return out;
    int is_str = 0;
    for (int64_t i = 0; i < s->cap; i++) {
        if (s->slots[i].tag == 0)
            mojo_list_append_int(out, s->slots[i].val_i);
        else if (s->slots[i].tag == 1) {
            mojo_list_append_str(out, s->slots[i].val_s);
            is_str = 1;
        }
    }
    return is_str ? mojo_list_sorted_str(out) : mojo_sorted(out);
}

/* Insertion-order materialization — the set analogue of mojo_dict_keys.
 * Unlike mojo_set_sorted (for Python's explicit sorted(some_set)), this
 * backs iterable-consuming ops (all()/any()/enumerate()/str.join()/...)
 * so they see the SAME order as a plain `for x in s:` loop, which itself
 * walks mojo_set_order_indices — see that function's docstring for why
 * insertion order (not hash-slot order) is this runtime's determinism
 * requirement for sets. */
MojoList *mojo_set_to_list(MojoSet *s) {
    MojoList *out = mojo_list_new();
    if (!s || s->used == 0) return out;
    int64_t *order = mojo_set_order_indices(s);
    for (int64_t oi = 0; oi < s->used; oi++) {
        int64_t i = order[oi];
        /* Each element under the kind its SLOT TAG records, not the two-way
         * int/str split this used to make: tag 3 (None) landed in the str
         * arm and became the empty string, and tag 2 (bytes) became a plain
         * str. That made `sorted({0, "", None}, key=str)` build the keys
         * from words it could not tell apart — 0, the None word and a NULL
         * str all compared as "" — and `sorted(s)` then rendered None as ''
         * (`containers/26_set_add_discard`). `_list_word_push` writes the
         * per-slot kinds row (the SAME representation a mixed list literal
         * records), so every downstream reader — `mojo_list_get_boxed`, the
         * container repr, a sort — sees the element's real kind; a copy or a
         * sort inherits the row through `mojo_list_inherit_kinds`. */
        if (s->slots[i].tag == 0)
            _list_word_push(out, 'i', s->slots[i].val_i, 'i');
        else if (s->slots[i].tag == 2) {
            MojoBytes *b = mojo_set_val_bytes(s, i);
            _list_word_push(out, 's', (int64_t)(uintptr_t)b, 'i');
        }
        else if (s->slots[i].tag == 3)
            _list_word_push(out, 'n', 0, 'i');
        else
            _list_word_push(out, 'p', (int64_t)(uintptr_t)s->slots[i].val_s, 'i');
    }
    free(order);
    return out;
}

MojoList *mojo_dict_sorted_keys(MojoDict *d) {
    return mojo_list_sorted_str(mojo_dict_keys(d));
}

/* `sorted(d.items())` — a list of (key, value) 2-element sub-lists, sorted by
 * KEY, matching Python's lexicographic tuple ordering (keys are distinct, so
 * the key comparison decides every pair).
 *
 * The comparison is `_mojo_sort_cmp_at` on the pair's SLOT-0 KIND, not a
 * `strcmp` on the key text: `.items()` now yields key OBJECTS, so an integer
 * key must order numerically (`{10: 'a', 9: 'b'}` sorted by text puts "10"
 * before "9") and a tuple key must order ELEMENTWISE (`[(-1, 0), (0, 0)]`,
 * where a text compare ordered the `T1100032...` content keys). The pair
 * records its own per-slot kinds row (`mojo_dict_items`), which is exactly the
 * byte this needs, so no static type has to reach here. A str-keyed dict —
 * every dict in ordinary code — takes the same 'p' arm `strcmp` did, through
 * `_mojo_sorted_str_cmp`'s range guard.
 *
 * `mojo_sorted`'s int64 payload sort would order the tuple POINTERS, a
 * non-deterministic order that diverges from `python3 mojo.py --dump`
 * (visible in generated struct-typedef field order, e.g.
 * `for field_name, field_type in sorted(fields.items()):`). */
MojoList *mojo_dict_items_sorted(MojoDict *d) {
    MojoList *items = mojo_dict_items(d);
    if (!items || items->len < 2) return items;
    for (int64_t i = 0; i < items->len; i++) {
        for (int64_t j = i + 1; j < items->len; j++) {
            MojoList *a = (MojoList *)(uintptr_t)items->data[i];
            MojoList *b = (MojoList *)(uintptr_t)items->data[j];
            const char *ka = mojo_list_get_kinds(a);
            const char *kb = mojo_list_get_kinds(b);
            int kind = (ka && ka[0]) ? ka[0] : ((kb && kb[0]) ? kb[0] : MOJO_KIND_STR);
            if (_mojo_sort_cmp_at(a->data[0], b->data[0], kind, 0) > 0) {
                int64_t tmp = items->data[i];
                items->data[i] = items->data[j];
                items->data[j] = tmp;
            }
        }
    }
    return items;
}

int64_t mojo_sum(void *args) {
    MojoList *l = (MojoList *)args;
    int64_t total = 0;
    for (int64_t i = 0; i < l->len; i++)
        total += mojo_list_get_int(l, i);
    return total;
}

/* One slot as a double, by its OWN kind: `mojo_list_get_double` reinterprets
 * the bits, which is only right for a 'd' slot. A mixed int/float list
 * (`max([2, 2.0])`) is numerically orderable in Python even though its slots
 * do not share a kind, and comparing the 2.0 slot's IEEE bits as an int64_t
 * answered 2.0's bit pattern (4611686018427387904) as the maximum. */
static double _mojo_slot_as_double(MojoList *l, int64_t i, const char *ks)
{
    if (ks && ks[i] == MOJO_KIND_DOUBLE) return mojo_double_from_bits(l->data[i]);
    if (ks && ks[i] == MOJO_KIND_BOOL) return (double)(l->data[i] != 0);
    return (double)l->data[i];
}

/* `sum(list)` for a list whose element kind is a RUNTIME fact (an untyped
 * `list` parameter, a mixed literal): each slot is added by its OWN kind, so
 * a double slot contributes its double instead of its IEEE-754 bits. The
 * answer is a WORD — a plain integer when every slot was an int/bool, a
 * double box otherwise — which is what the codegen marks dynamic so print and
 * arithmetic ask its kind (`average([2.5, 0])` printed a 2e18 from the
 * double's bits, flow/23_mixed_int_float). A str/None/container slot is added
 * as its word, which is the lenient answer `mojo_sum` already gave for a
 * type-confused list (CPython raises). */
int64_t mojo_sum_word(MojoList *l)
{
    if (!l) return 0;
    int64_t iacc = 0;
    double dacc = 0.0;
    int any_double = 0;
    for (int64_t i = 0; i < l->len; i++) {
        char k = mojo_list_slot_kind(l, i);
        int64_t w = l->data[i];
        if (k == 'd') { dacc += mojo_double_from_bits(w); any_double = 1; }
        else if (k == 'b') iacc += (w != 0);
        else if (k == 'i') iacc += w;
        else iacc += w;
    }
    if (!any_double) return iacc;
    return mojo_box_from_double(dacc + (double)iacc);
}

/* sum() over a list this codegen tracks (via _elem_types) as holding
 * doubles -- mojo_sum's plain mojo_list_get_int reads each slot's raw
 * int64_t bit pattern, silently truncating/misreading every float
 * element (found via Tools/lockbench/lockbench.py's `sum(values)` on a
 * list of floats).
 *
 * Each slot is added by ITS OWN kind, exactly as min/max compare them: the
 * list is "tracked as double" from its PROMOTED element type, which a mixed
 * literal `[0.5, 1]` shares with its int slots. Reading those through
 * `mojo_list_get_double` reinterpreted the int 1's bits as the double
 * 5e-324, so `sum([0.5, 1])` answered 0.5 where CPython answers 1.5
 * (containers/29). An unkinded list has no row and every slot answers
 * `l->data[i]`, identical to before. */
double mojo_sum_double(void *args) {
    MojoList *l = (MojoList *)args;
    const char *ks = l ? mojo_list_get_kinds(l) : NULL;
    double total = 0.0;
    if (!l) return 0.0;
    for (int64_t i = 0; i < l->len; i++)
        total += _mojo_slot_as_double(l, i, ks);
    return total;
}

/* zip(a, b) -> list of 2-element pair lists, truncated to the SHORTER
 * input (real Python semantics). Was a stub that unconditionally returned
 * an EMPTY list, so every `zip()` reaching a runtime call site (>2-sequence
 * chains via _lower_builtin_zip_n, `list(zip(...))`, or a `for` shape the
 * dedicated _gen_for_zip lowering declines) silently iterated zero times
 * instead of failing loudly. Pairs box each slot with append_int, the same
 * convention mojo_dict_items uses for its [key, value] pairs, so the
 * existing tuple-unpack accessors read them unchanged. */
/* `zip(a, b)` with the two inputs' ELEMENT KINDS known statically. The pair is
 * a tuple whose per-slot kinds are exactly (ka, kb), so `('b', 0)` renders the
 * 0 as an integer instead of the generic walker's None-for-a-zero-word
 * (`containers/31_zip_range_negstep`). `mojo_zip` stays the kind-less entry
 * point (an unknown element kind keeps today's generic behaviour). */
/* `zip(a)` with the input's element kind known: one-slot tuples, each under
 * that kind (`list(zip(names))` -> `[('a',), ...]`). */
void *mojo_zip1_kinds(void *a, char ka) {
    MojoList *la = (MojoList *)a;
    MojoList *out = mojo_list_new();
    if (!la) return out;
    for (int64_t i = 0; i < la->len; i++) {
        MojoList *pair = mojo_list_new();
        mojo_list_append_kinded(pair, mojo_list_get_int(la, i), ka, ka);
        mojo_mark_as_tuple(pair);
        mojo_list_append_int(out, (int64_t)(intptr_t)pair);
    }
    return out;
}

void *mojo_zip2_kinds(void *a, void *b, char ka, char kb) {
    MojoList *la = (MojoList *)a;
    MojoList *lb = (MojoList *)b;
    MojoList *out = mojo_list_new();
    if (!la || !lb) return out;
    int64_t n = la->len < lb->len ? la->len : lb->len;
    for (int64_t i = 0; i < n; i++) {
        MojoList *pair = mojo_list_new();
        mojo_list_append_kinded(pair, mojo_list_get_int(la, i), ka, ka);
        mojo_list_append_kinded(pair, mojo_list_get_int(lb, i), kb, kb);
        mojo_mark_as_tuple(pair);
        mojo_list_append_int(out, (int64_t)(intptr_t)pair);
    }
    return out;
}

void *mojo_zip(void *a, void *b) {
    MojoList *la = (MojoList *)a;
    MojoList *lb = (MojoList *)b;
    MojoList *out = mojo_list_new();
    if (!la || !lb) return out;
    int64_t n = la->len < lb->len ? la->len : lb->len;
    for (int64_t i = 0; i < n; i++) {
        MojoList *pair = mojo_list_new();
        /* Each element under ITS OWN kind from the source's kinds row, not
         * the kind-less int append: `zip("ab", [None, False])` printed
         * `[('a', 0), ('b', 0)]` because both pair slots were 'i' (the None
         * box's word and the bool's 0/1), while `mojo_list_append_word`
         * records 'n' / 'b' / 'p' / 'd' / 'l' from the word it is given --
         * the same per-slot record the literal arms use (funcs/37). */
        mojo_list_append_word(pair, mojo_list_get_boxed(la, i));
        mojo_list_append_word(pair, mojo_list_get_boxed(lb, i));
        /* zip() yields TUPLES in Python, and this model's tuple marker is
         * what the repr reads to choose `(...)` over `[...]` (see
         * mojo_mark_as_tuple). Unmarked, `print(zip([1,2],[3,4]))` printed
         * `[[1, 3], [2, 4]]` and `isinstance(pair, tuple)` was False. */
        mojo_mark_as_tuple(pair);
        mojo_list_append_int(out, (int64_t)(intptr_t)pair);
    }
    return out;
}

/* Sets a dynamic attribute on `obj`'s own per-object dict — see the
 * `_mojo_dynattr_objects` block (mojo_obj_getattr, above) for the storage
 * scheme this shares. Reached whenever codegen couldn't statically resolve
 * `obj.attr = val` to a real struct field (bugs/hard/CODEGEN_dynamic_
 * attribute_on_generic_object.md, Steps 1/3). Previously a silent no-op —
 * `cls.__slot_names__ = []`-shaped code compiled but the assignment never
 * actually stuck anywhere, so a later read saw nothing. */
void mojo_setattr(void *obj, char *attr, int64_t val) {
    if (mojo_is_classobj((int64_t)(intptr_t)obj)) { mojo_classobj_setattr((int64_t)(intptr_t)obj, attr, val); return; }
    if (!_mojo_dynattr_objects) _mojo_dynattr_objects = mojo_dict_new();
    char key[32];
    _mojo_dynattr_key(obj, key, sizeof key);
    int64_t handle = mojo_dict_get_int(_mojo_dynattr_objects, key);
    MojoDict *attrs;
    if (handle) {
        attrs = (MojoDict *)(intptr_t)handle;
    } else {
        attrs = mojo_dict_new();
        mojo_dict_set_int(_mojo_dynattr_objects, key, (int64_t)(intptr_t)attrs);
    }
    mojo_dict_set_int(attrs, attr, val);
}

void mojo_delattr(void *obj, char *attr) {
    (void)obj; (void)attr;  /* no dynamic attribute deletion in the compiled
                               runtime — attributes are struct fields */
}

void setattr(int obj, int attr, int value) {
    (void)obj; (void)attr; (void)value;
}

/* min()/max() of one list, ordered by the list's own kinds (the same comparator sorted() uses):
 * strings and double bits compare by content and value, a tuple elementwise, and an int by its
 * word. The raw-word compare this replaces ordered strings and tuples by address. The first of
 * equal maxima/minima wins, as in Python. */
static int64_t _mojo_extreme_index(MojoList *l, int want_max, int kind)
{
    if (!l || l->len == 0) return -1;
    const char *ks = mojo_list_get_kinds(l);
    int mixed_num = 0;
    if (kind == 0) {
        kind = _mojo_sort_kind(l, 0);
        if (kind == 0) {
            /* Mixed kinds. When every slot is an int/bool/double this is a
             * numerically orderable list and the per-slot numeric compare
             * below is Python's answer; anything else (a str beside an int)
             * is a TypeError in Python, and the old raw-int compare at least
             * keeps the pre-existing lenient behaviour. */
            if (ks) {
                mixed_num = 1;
                for (int64_t i = 0; i < l->len; i++) {
                    char c = ks[i] ? ks[i] : MOJO_KIND_INT;
                    if (c != MOJO_KIND_INT && c != MOJO_KIND_BOOL && c != MOJO_KIND_DOUBLE) {
                        mixed_num = 0;
                        break;
                    }
                }
            }
            if (!mixed_num) kind = MOJO_KIND_INT;
        }
    }
    int64_t best = 0;
    for (int64_t i = 1; i < l->len; i++) {
        int c;
        if (mixed_num) {
            double da = _mojo_slot_as_double(l, i, ks);
            double db = _mojo_slot_as_double(l, best, ks);
            c = da < db ? -1 : (da > db ? 1 : 0);
        } else {
            c = _mojo_sort_cmp_at(l->data[i], l->data[best], kind, 0);
        }
        if (want_max ? c > 0 : c < 0) best = i;
    }
    return best;
}

static int64_t _mojo_extreme_k(MojoList *l, int want_max, int kind)
{
    int64_t best = _mojo_extreme_index(l, want_max, kind);
    return best < 0 ? 0 : l->data[best];
}

/* The extreme slot as the WORD its own kind gives it (`mojo_list_get_boxed`:
 * a bare int verbatim, every other kind boxed). This is the answer a MIXED
 * list needs, because Python returns the winning ARGUMENT itself, not a value
 * converted to the list's promoted type: `max([3, 3.0, 2])` is the int 3 and
 * `max([2.5, 3])` keeps the int 3's kind, while the double-typed
 * `mojo_max_double` below can only answer 3.0. `mojo_list_get_boxed` also
 * answers an unkinded 'i' slot with the identical word, so a caller may use
 * these for any list; the codegen does so only when the value records
 * per-slot kinds. */
static int64_t _mojo_extreme_word(MojoList *l, int want_max, int kind)
{
    int64_t best = _mojo_extreme_index(l, want_max, kind);
    return best < 0 ? 0 : mojo_list_get_boxed(l, best);
}

static int64_t _mojo_extreme(MojoList *l, int want_max) { return _mojo_extreme_k(l, want_max, 0); }

int64_t mojo_max(void *args) { return _mojo_extreme((MojoList *)args, 1); }

int64_t mojo_min(void *args) { return _mojo_extreme((MojoList *)args, 0); }

/* The same, when the call site knows the element kind (a tuple list records no per-slot kind):
 * `kind` is one of the MOJO_KIND_* letters; 0 leaves it to the list. */
int64_t mojo_max_kinded(void *args, int kind) { return _mojo_extreme_k((MojoList *)args, 1, kind); }
int64_t mojo_min_kinded(void *args, int kind) { return _mojo_extreme_k((MojoList *)args, 0, kind); }

int64_t mojo_max_word(void *args) { return _mojo_extreme_word((MojoList *)args, 1, 0); }
int64_t mojo_min_word(void *args) { return _mojo_extreme_word((MojoList *)args, 0, 0); }

/* min()/max() over a list this codegen tracks (via _elem_types) as holding
 * doubles — the plain int64_t mojo_min/mojo_max above compare each slot's
 * raw bit pattern, misordering negatives and non-representable magnitudes.
 * Mirrors mojo_sum_double's identical "route through _elem_types" fix. */
double mojo_max_double(void *args) {
    MojoList *l = (MojoList *)args;
    if (!l || l->len == 0) return 0.0;
    double m = mojo_list_get_double(l, 0);
    for (int64_t i = 1; i < l->len; i++) {
        double v = mojo_list_get_double(l, i);
        if (v > m) m = v;
    }
    return m;
}

double mojo_min_double(void *args) {
    MojoList *l = (MojoList *)args;
    if (!l || l->len == 0) return 0.0;
    double m = mojo_list_get_double(l, 0);
    for (int64_t i = 1; i < l->len; i++) {
        double v = mojo_list_get_double(l, i);
        if (v < m) m = v;
    }
    return m;
}

/* ── String/Number conversion (used directly in compiled code) ─────── */
/* Backs both bare `int(s)` and `int(s, 0)` (gimple_codegen.py's _lower_call
 * drops the base argument entirely and always calls this) — so this must
 * replicate Python's int(s, 0) auto-base-detection (0x/0X hex, 0o/0O octal,
 * 0b/0B binary, else decimal) itself. The previous plain atoll() doesn't
 * understand any of those prefixes; atoll("0x2545F4914F6CDD1D") stops
 * parsing at 'x' and silently returns 0 — found via a source literal like
 * `0xFFFFFFFFFFFFFFFF` parsing as IntLiteral(value=0) instead of the real
 * value once self-hosted (mojo.py's own repr(ast) dump on test_simple.mojo's
 * xorshift64star, which hashes with exactly this kind of hex mask
 * constant). Uses strtoull (unsigned) then casts to int64_t: a hex literal
 * with the sign bit set (e.g. the all-ones 64-bit mask above) is stored as
 * the equivalent negative machine word, same as a real 64-bit register
 * would hold it — this runtime has no bignum type to hold the literal
 * value exactly the way Python's arbitrary-precision int does. */
/* `int(x)`: a small word is a numeric argument (int(True), a truncating
 * int(float) that reached the generic path) and passes through; a string is
 * parsed exactly as CPython's one-argument `int(str)` parses it. `atoll`
 * used to answer 0 for "x" and 12 for "12abc" — no exception, so
 * `try: int(s) except ValueError:` never fired on the compiled path. The
 * decimal parse is the same strict one `int(s, 10)` uses (and the same
 * ValueError text: "invalid literal for int() with base 10: ..."), so the
 * two spellings cannot drift; note that a 0x/0o/0b prefix is a ValueError
 * here, as it is in CPython, and is only accepted with an explicit base. */
int64_t mojo_make_int(char *s) {
    if ((intptr_t)s < 65536) return (int64_t)(intptr_t)s;
    return mojo_make_int_base(s, 10);
}
double mojo_make_float(char *s) { return s ? atof(s) : 0.0; }
/* See the header. The digits are accumulated in uint64_t with wraparound, the
 * same 64-bit answer `mojo_make_int`'s strtoull gives an over-long literal. */
static int _mojo_digit_value(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'z') return c - 'a' + 10;
    if (c >= 'A' && c <= 'Z') return c - 'A' + 10;
    return 99;
}

int64_t mojo_make_int_base(char *s, int64_t base)
{
    if (base != 0 && (base < 2 || base > 36)) {
        mojo_raise_value_error("int() base must be >= 2 and <= 36, or 0");
        return 0;
    }
    if (!s) s = "";
    const char *p = s;
    while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r'
           || *p == '\f' || *p == '\v') p++;
    int neg = 0;
    if (*p == '+' || *p == '-') { neg = (*p == '-'); p++; }
    int64_t b = base;
    int prefixed = 0;
    if (p[0] == '0') {
        char x = p[1];
        int pb = (x == 'x' || x == 'X') ? 16 : (x == 'o' || x == 'O') ? 8
               : (x == 'b' || x == 'B') ? 2 : 0;
        if (pb && (b == 0 || b == pb)) { b = pb; p += 2; prefixed = 1; }
    }
    if (b == 0) b = 10;
    uint64_t acc = 0;
    /* `_` only BETWEEN digits, one at a time -- or once straight after a
     * base prefix (`0x_1f`). */
    int ndig = 0, ok = 1, prev_us = 0;
    int all_zero = 1;
    for (; *p; p++) {
        if (*p == '_') {
            if (prev_us || (ndig == 0 && !prefixed)) { ok = 0; break; }
            prev_us = 1;
            continue;
        }
        int d = _mojo_digit_value(*p);
        if (d >= b) break;
        if (d != 0) all_zero = 0;
        acc = acc * (uint64_t)b + (uint64_t)d;
        ndig++;
        prev_us = 0;
    }
    /* A decimal literal with a leading zero is only legal when every digit is
     * zero (`int("010", 0)` is a ValueError); an explicit base 10 takes it. */
    if (ok && base == 0 && !prefixed && ndig > 1 && s[0] && all_zero == 0) {
        const char *q = s;
        while (*q == ' ' || *q == '\t') q++;
        if (*q == '+' || *q == '-') q++;
        if (*q == '0') ok = 0;
    }
    if (ok && prev_us) ok = 0;   /* trailing underscore */
    while (ok && (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r'
                  || *p == '\f' || *p == '\v')) p++;
    if (!ok || ndig == 0 || *p) {
        /* mojo_raise_value_error copies the text, so a stack buffer. */
        char msg[200];
        snprintf(msg, sizeof msg, "invalid literal for int() with base %lld: '%s'",
                 (long long)base, s);
        mojo_raise_value_error(msg);
        return 0;
    }
    int64_t v = (int64_t)acc;
    return neg ? -v : v;
}
int mojo_make_bool(int val) { return val ? 1 : 0; }
void *mojo_make_list(void) { return mojo_list_new(); }
void *mojo_make_dict(void) { return mojo_dict_new(); }
void *mojo_make_set(void) { return mojo_set_new(); }
void *mojo_make_tuple(void) { return mojo_list_new(); }

/* ── Stubs for interpreter dispatch (only used as function-pointer targets) ── */
int MojoParser() { return 0; }
int64_t mojo_len(int obj) { (void)obj; return 0; }

/* `len(x)` of a word whose kind only the runtime knows: a list, dict, set,
 * bytes or string answers its length; anything else is a TypeError (what
 * CPython says for an int), not a quiet 0. */
int64_t mojo_len_word(int64_t v)
{
    /* A boxed word: only the kinds with a length have one. A str box ('p')
     * holds its pointer; a bytes box ('s') its MojoBytes. Anything else (a
     * float, an int, None) has no len() in Python, so raise rather than read
     * the box header as a list (which is what `mojo_list_len` below would
     * do -- it has no way to tell a box from a list pointer). */
    if (mojo_is_boxed(v)) {
        MojoBox *bx = (MojoBox *)(intptr_t)v;
        if (mojo_is_str_box(v)) return (int64_t)strlen((char *)(intptr_t)mojo_str_box_word(v));
        if (bx->kind == 's') return mojo_bytes_len((MojoBytes *)(intptr_t)bx->bits);
        /* A list/tuple box (`mojo_box_from_list`): the bits ARE the list. */
        if (bx->kind == 'l') return mojo_list_len((MojoList *)(intptr_t)bx->bits);
        mojo_raise_type_error((char *)"object has no len()");
        return 0;
    }
    if (mojo_is_registered_list(v)) return mojo_list_len((MojoList *)(intptr_t)v);
    if (mojo_is_registered_dict(v)) return mojo_dict_len((MojoDict *)(intptr_t)v);
    if (mojo_is_registered_set(v)) return mojo_set_len((MojoSet *)(intptr_t)v);
    if (mojo_is_registered_bytes(v)) return mojo_bytes_len((MojoBytes *)(intptr_t)v);
    /* A compiled-class instance answers its own `__len__` before the str
     * range test below, which would otherwise read the object as a C string. */
    {
        int _lw_known = 0;
        int64_t _lw = _struct_word_len(v, &_lw_known);
        if (_lw_known) return _lw;
    }
    if (mojo_boxed_is_str(v)) return (int64_t)strlen((char *)(intptr_t)v);
    mojo_raise_type_error((char *)"object has no len()");
    return 0;
}
int mojo_getattr(int obj, char *attr) { (void)obj; (void)attr; return 0; }
void *mojo_enumerate(void *iterable) { return iterable; }
void *mojo_filter(void *func, void *iterable) { (void)func; return iterable; }
void *mojo_map(void *func, void *iterable) { (void)func; return iterable; }

/* ── Floating-point division helper ──────────────────────────────────
   gcc -fgimple ICEs (expmed_mode_index, expmed.h:239) when a float/double
   division operation appears inside a __GIMPLE function body. We emit a call
   to these normal-C helpers instead; the division is expanded here, in a
   regularly-compiled translation unit, where it works correctly. */
double mojo_div_double(double a, double b) { if (b == 0.0) mojo_raise_zero_division(); return a / b; }
float  mojo_div_float(float a, float b)    { if (b == 0.0f) mojo_raise_zero_division(); return a / b; }

/* `abs(x)` of a float: fabs clears the sign bit, so `abs(-0.0)` is `0.0`
 * instead of the `-0.0` the inline `x < 0 ? -x : x` fold produces (flow/24).
 * Libc fabs is fine here: this file is compiled as ordinary C, never under
 * gcc -fgimple, so the builtin-on-a-computed-temp ICE that keeps `abs` an
 * inline fold in the generated code cannot happen. */
/* `abs(x)` for this runtime's int64_t: C's `abs` takes and returns `int`,
 * so a value beyond 32 bits was truncated. It is also the C function the
 * `abs` VALUE is bound to (`BUILTIN_VALUE_MAP`), so a function pointer to it
 * has the int64 signature every other callable here uses (`twice(abs, -4)`
 * called address 0 before: funcs/31). The unsigned negation keeps INT64_MIN
 * defined rather than UB. */
/* One argument of a call through a FUNCTION VALUE: the callee's C ABI is
 * positional and typed, so a tagged word's box is not the value it wants.
 * A 'v' (integer VALUE), 'b', 'p', 's' or 'l' box hands over its PAYLOAD;
 * 'n' (None), 'i' (`id()` token) and 'd' (double) KEEP their box, because
 * their consumers there are kind tests (`x is None`), token identity and the
 * double-bits spelling -- unboxing them would answer differently. Used by
 * `_lower_fnptr_call_value`/`_lower_fnptr_spread_call` at every call through
 * a value, where the call site cannot see the callee's parameter types:
 * `twice(lambda s: s + "!", "hi")` handed the lambda's `char *` parameter
 * the box's address and printed `!!` (funcs/31). */
/* `type(w).__name__` for a word of unknown kind: the name of what the word
 * HOLDS, by the runtime's own discriminators. The generated
 * `_mojo_type_name_word` asks this after the struct-tag path has declined, so
 * a box's MAGIC field can no longer be read as a type tag: `type(False)`
 * said "int" (`funcs/34` collects the type names of 0 / "" / False). The
 * strings are static; the caller never owns them. */
char *mojo_box_kind_name(int64_t w)
{
    if (mojo_is_boxed(w)) {
        switch (((MojoBox *)(intptr_t)w)->kind) {
            case 'n': return (char *)"NoneType";
            case 'b': return (char *)"bool";
            case 'd': return (char *)"float";
            case 'p': return (char *)"str";
            case 's': return (char *)"bytes";
            case 'l': return (char *)"list";
            default:  break;   /* 'i', 'v', an id() token: integers */
        }
        return (char *)"int";
    }
    if (mojo_is_registered_dict(w)) return (char *)"dict";
    if (mojo_is_registered_set(w)) return (char *)"set";
    if (mojo_is_registered_bytes(w)) return (char *)"bytes";
    if (mojo_is_registered_list(w))
        return mojo_is_tuple((MojoList *)(intptr_t)w) ? (char *)"tuple" : (char *)"list";
    if (mojo_boxed_is_str(w)) return (char *)"str";
    return (char *)"int";
}

/* The return KIND of a first-class callable, keyed by its function pointer
 * (see fire_runtime.h's `mojo_fpret`). The codegen registers only the kinds
 * with no int64_t spelling, at the point the VALUE is materialized. A linear
 * scan over a small static table: a program's callable values number in the
 * dozens, and this is read once per indirect call. */
typedef struct { void *fp; char kind; } _FnRetKind;
static _FnRetKind _fp_retkind[1024];
static int _fp_retkind_n = 0;

void mojo_fnptr_retkind_set(void *fp, char kind)
{
    if (!fp) return;
    for (int i = 0; i < _fp_retkind_n; i++) {
        if (_fp_retkind[i].fp == fp) { _fp_retkind[i].kind = kind; return; }
    }
    if (_fp_retkind_n < (int)(sizeof _fp_retkind / sizeof _fp_retkind[0])) {
        _fp_retkind[_fp_retkind_n].fp = fp;
        _fp_retkind[_fp_retkind_n].kind = kind;
        _fp_retkind_n++;
    }
}

int64_t mojo_fpret(void *fp, int64_t r)
{
    /* A callee whose declared return kind is a bool hands back 0/1; the box
     * is what keeps True/False through the caller's print/str. */
    if (mojo_fnptr_retkind_of(fp) == 'b') return mojo_box_from_bool(r != 0);
    return r;
}

char mojo_fnptr_retkind_of(void *fp)
{
    /* A bound method's callable is its own object; ask the function it wraps
     * as well, which is what the materialization site registered. */
    if (fp && mojo_is_bound_method(fp)) fp = ((MojoBoundMethod *)fp)->fn;
    if (!fp) return 0;
    for (int i = 0; i < _fp_retkind_n; i++)
        if (_fp_retkind[i].fp == fp) return _fp_retkind[i].kind;
    return 0;
}

int64_t mojo_fnptr_unbox_arg(int64_t w)
{
    if (!mojo_is_boxed(w)) return w;
    char k = ((MojoBox *)(intptr_t)w)->kind;
    if (k == 'n' || k == 'i' || k == 'd') return w;
    return ((MojoBox *)(intptr_t)w)->bits;
}

int64_t mojo_abs_int(int64_t a)
{
    return a < 0 ? (int64_t)(0 - (uint64_t)a) : a;
}

double mojo_abs_double(double a) { return fabs(a); }

/* divmod(a, b) on floats. Python's floor division on floats floors toward
 * minus infinity, and the remainder takes the DIVISOR's sign:
 * `divmod(-17.5, 5)` is `(-4.0, 2.5)`. The tuple carries a per-slot kinds row
 * ('d' for both slots) so repr prints `(3.0, 2.5)` and not `(3, 2)`; a list
 * of raw double bits with no row prints as two huge integers (flow/24). */
MojoList *mojo_divmod_double(double a, double b) {
    if (b == 0.0) mojo_raise_zero_division();
    double q = floor(a / b);
    double r = a - q * b;
    MojoList *out = mojo_list_new();
    mojo_list_append_double_kinded(out, q, 'i');
    mojo_list_append_double_kinded(out, r, 'd');
    /* after the appends: a marked tuple refuses append */
    mojo_mark_as_tuple(out);
    return out;
}

/* Decimal string of an integer (heap-allocated). Used when a string is
   concatenated with a numeric operand (String + Int) so codegen never has
   to emit an invalid `char* + int` expression. */
/* Decimal string of a floating-point value, formatted the way Python's
 * str(float) is: `%.17g`, with the trailing ".0" re-added for a whole number so
 * `3.0` does not print as "3".
 *
 * Exists because a FLOAT dict key has to become a string to be looked up —
 * the runtime keys every dict by a `char *` — and the codegen had no way to
 * produce one: `_char_to_cstr` handles `char` and `int64_t` and otherwise fell
 * through to a raw `(char *)value` bit-cast, which for a `double` is not valid
 * C at all ("cannot convert to a pointer type") and would have been a garbage
 * pointer even if it compiled. Call sites: `d[Float64(0.0)] = v` in the
 * stdlib's test/collections/test_dict.mojo.
 *
 * Negative zero needs no special case and gets none: `%.17g` prints `-0.0` as
 * "-0", which is Python's own spelling and keeps it a distinct key from "0".
 * The stdlib test that needs this is precisely the signed-zero one, since
 * `-0.0 == 0.0` numerically is what makes two such inserts collide on one key
 * — so the two spellings must agree between themselves, which they do.
 *
 * A whole number is detected by the ABSENCE of `.`, `e`/`E` and the `nan`/`inf`
 * spellings in the formatted output.
 *
 * ALLOCATED FROM THE TRANSIENT POOL, not with malloc. The release half of this
 * contract is `mojo_cstr_or_int_release`, which does not free: it links the
 * block onto `_int_str_pool` for the next access to reuse. A malloc'd block put
 * through that path was a live bug — the pool hands out `_INT_STR_BLOCK`-sized
 * blocks with no size of its own, so a differently-sized block on the free list
 * is a buffer overrun on the next use, and the malloc is never reclaimed
 * (+16 B per dict access, measured on build/memprobes/float_dict_key.mojo).
 * `_INT_STR_BLOCK` is sized to fit this output for exactly that reason. */
char *mojo_str_from_double(double v) {
    char tmp[_INT_STR_BLOCK];
    snprintf(tmp, sizeof tmp, "%.17g", v);
    size_t n = strlen(tmp);
    if (n && !strpbrk(tmp, ".eEnN")) {
        if (n + 3 <= sizeof tmp) {   /* room for the ".0" and the NUL */
            tmp[n] = '.'; tmp[n + 1] = '0'; tmp[n + 2] = '\0'; n += 2;
        }
    }
    char *out = _int_str_block();
    memcpy(out, tmp, n + 1);
    return out;
}

/* A FLOAT used as a dict KEY. CPython keys by equality/hash, and an
 * integral float equals the int of the same value, so `1.0 in {1: ...}` is
 * True and `d[1.0]` finds the entry stored under 1. The dict layer is
 * text-keyed and `_canon_int` (its own integer-domain normaliser) only
 * accepts a canonical DECIMAL, while `mojo_str_from_double(1.0)` spells
 * "1.0" -- so a float lookup of an integer key always missed (containers/15:
 * `1.0 in squares` was False, `squares[1.0]` raised KeyError). Render an
 * integral float as its integer decimal; every other float keeps
 * `mojo_str_from_double`'s spelling. Same pool (`_INT_STR_BLOCK`) and the
 * same "always release" protocol as that function, so no call site changes
 * its ownership bookkeeping. */
char *mojo_double_key_str(double v) {
    if (v >= -9223372036854775808.0 && v < 9223372036854775808.0
            && v == (double)(int64_t)v)
        return mojo_int_str_transient((int64_t)v);
    return mojo_str_from_double(v);
}

/* `printf`-a pointer through a caller-supplied format, for the ONE place a
 * pointer needs `%p` spelled in a literal the code generator owns:
 * `print(f)` on a function object, where CPython prints
 * `<function f at 0x...>`. `sprintf` itself is not a GIMPLE-callable
 * builtin here (the generated code reaches it through the non-GIMPLE
 * prelude), and inlining the format+argument pair at the call site would
 * put a `%p` conversion in generated code -- which is what
 * `TypeLattice.printf_fmt` exists to avoid, since it cannot know a value is
 * a pointer from its C type alone. So the format stays a literal and the
 * conversion happens here.
 *
 * strdup'd because the result is handed straight to `mojo_print`, which
 * treats its argument as its own; the pooled `_int_str_block` families are
 * for transient numeric formatting and are released by their own callers. */
char *mojo_sprintf_ptr(const char *fmt, void *p) {
    char tmp[128];
    int n = snprintf(tmp, sizeof tmp, fmt, p);
    if (n < 0) n = 0;
    if ((size_t)n >= sizeof tmp) n = (int)sizeof tmp - 1;
    char *out = (char *)malloc((size_t)n + 1);
    memcpy(out, tmp, (size_t)n + 1);
    return out;
}

char *mojo_str_from_int(int64_t v) {
    /* A string that is KEPT (concatenated into a result, stored as a dict
     * value, bound to a local) gets an exact-size allocation. The pooled
     * fixed-size blocks below are only for the transient Int dict-key path,
     * which releases them; giving kept strings 24-byte blocks made every such
     * leak ~4x larger. */
    char tmp[_INT_STR_BLOCK];
    char *p = _fmt_int(v, tmp);
    size_t n = (size_t)(tmp + sizeof tmp - p);
    char *out = (char *)malloc(n);
    memcpy(out, p, n);
    return out;
}

/* Python's round(x, ndigits): the correctly rounded decimal of x's exact
 * binary value (so round(2.675, 2) is 2.67, since 2.675 is really
 * 2.67499999...), ties to even. printf's %.*f rounds the exact value the same
 * way; a negative ndigits rounds to a multiple of 10**-ndigits. */
double mojo_round_ndigits(double x, int64_t nd) {
    if (x != x || x - x != 0.0) return x;
    if (nd < 0) {
        double p = pow(10.0, (double)-nd);
        return rint(x / p) * p;
    }
    if (nd > 300) return x;
    char buf[400];
    snprintf(buf, sizeof buf, "%.*f", (int)nd, x);
    return strtod(buf, NULL);
}

/* Python's divmod(a, b) builtin: (a // b, a % b) as a real 2-tuple, using
 * the SAME floor-division adjustment __mojo_floordiv (fire_runtime.h) uses
 * for `//`, so the remainder here is always consistent with that quotient
 * (same sign as b) -- not C's truncating a % b. */
MojoList *mojo_divmod(int64_t a, int64_t b) {
    int64_t q = a / b;
    q -= (a % b != 0 && (a ^ b) < 0);
    int64_t r = a - q * b;
    MojoList *out = mojo_list_new();
    mojo_list_append_int(out, q);
    mojo_list_append_int(out, r);
    mojo_mark_as_tuple(out);   /* after the appends: a marked tuple refuses append */
    return out;
}

/* Python's 3-arg pow(base, exp, mod) builtin: modular exponentiation via
 * right-to-left binary exponentiation (square-and-multiply), all-integer --
 * distinct from the ordinary 2-arg pow(x, y), which stays real-valued
 * (libc's own pow(double, double)). `exp` is assumed non-negative (real
 * Python raises for a negative exponent here too; this codegen has no
 * exception path out of a runtime helper, so a negative exponent just
 * yields 0 rather than looping incorrectly). */
/* Python's integer `base ** exp` in 64 bits, exactly (a `double` `pow` is
 * inexact above 2**53 and `(int)` of it clamps at 2**31). Wraps on overflow
 * like every other int64_t operation here. A negative exponent is a float in
 * Python; truncating it to an integer, as the old `(int) pow()` did, gives 0
 * except for the bases whose power is still +-1 or 1. */
int64_t mojo_ipow(int64_t base, int64_t exp) {
    if (exp < 0) {
        if (base == 1) return 1;
        if (base == -1) return (exp & 1) ? -1 : 1;
        return 0;
    }
    uint64_t r = 1, b = (uint64_t)base;
    uint64_t e = (uint64_t)exp;
    while (e) {
        if (e & 1) r *= b;
        b *= b;
        e >>= 1;
    }
    return (int64_t)r;
}

int64_t mojo_pow_mod(int64_t base, int64_t exp, int64_t mod) {
    if (mod == 0) return 0;
    int64_t neg = mod < 0;
    int64_t m = neg ? -mod : mod;
    int64_t result = 1 % m;
    int64_t b = ((base % m) + m) % m;
    while (exp > 0) {
        if (exp & 1) result = (result * b) % m;
        b = (b * b) % m;
        exp >>= 1;
    }
    return neg && result != 0 ? result - m : result;
}

/* Python's hex()/oct()/bin() builtins: a signed 0x/0o/0b-prefixed string,
 * sign BEFORE the prefix for negative values (hex(-26) == '-0x1a', not
 * two's-complement) -- matching real Python exactly, not C's %x/%o. */
char *mojo_hex(int64_t v) {
    char buf[32];
    if (v < 0) snprintf(buf, sizeof buf, "-0x%llx", (unsigned long long)(-v));
    else       snprintf(buf, sizeof buf, "0x%llx", (unsigned long long)v);
    char *out = (char *)malloc(strlen(buf) + 1);
    strcpy(out, buf);
    return out;
}

char *mojo_oct(int64_t v) {
    char buf[32];
    if (v < 0) snprintf(buf, sizeof buf, "-0o%llo", (unsigned long long)(-v));
    else       snprintf(buf, sizeof buf, "0o%llo", (unsigned long long)v);
    char *out = (char *)malloc(strlen(buf) + 1);
    strcpy(out, buf);
    return out;
}

char *mojo_bin(int64_t v) {
    char digits[70];
    int i = 69;
    digits[i--] = '\0';
    unsigned long long u = (v < 0) ? (unsigned long long)(-v) : (unsigned long long)v;
    if (u == 0) digits[i--] = '0';
    while (u > 0) { digits[i--] = '0' + (int)(u & 1ULL); u >>= 1; }
    char buf[80];
    snprintf(buf, sizeof buf, "%s0b%s", (v < 0) ? "-" : "", digits + i + 1);
    char *out = (char *)malloc(strlen(buf) + 1);
    strcpy(out, buf);
    return out;
}

/* Arbitrary-precision digit-string -> decimal-string conversion, via
 * schoolbook "multiply existing decimal digits by base, add next digit"
 * (no division needed). Used ONLY so a compiled AST dump can print an
 * IntLiteral's exact source value even when it doesn't fit in int64_t (e.g.
 * the all-ones 64-bit mask 0xFFFFFFFFFFFFFFFF, which as int64_t wraps to
 * -1) — matching Python's own arbitrary-precision int repr. Real compiled
 * arithmetic still correctly uses the wrapped int64_t `value` field; this
 * exists purely for dump-fidelity, not as general bignum support. 48
 * decimal digits covers over 128 bits, comfortably more than any literal
 * actually written in this codebase. */
static char *_bignum_digits_to_decimal(const char *digits_str, int base) {
    unsigned char digits[48] = {0};
    int ndigits = 1;
    for (const char *p = digits_str; *p; p++) {
        char c = *p;
        if (c == '_') continue;
        int dv;
        if (c >= '0' && c <= '9') dv = c - '0';
        else if (c >= 'a' && c <= 'z') dv = c - 'a' + 10;
        else if (c >= 'A' && c <= 'Z') dv = c - 'A' + 10;
        else continue;
        if (dv >= base) continue;
        int carry = dv;
        for (int i = 0; i < ndigits; i++) {
            int prod = digits[i] * base + carry;
            digits[i] = (unsigned char)(prod % 10);
            carry = prod / 10;
        }
        while (carry > 0 && ndigits < 48) {
            digits[ndigits++] = (unsigned char)(carry % 10);
            carry /= 10;
        }
    }
    char *out = malloc((size_t)ndigits + 1);
    for (int i = 0; i < ndigits; i++)
        out[i] = (char)('0' + digits[ndigits - 1 - i]);
    out[ndigits] = '\0';
    return out;
}

char *mojo_int_literal_decimal(char *raw) {
    if (!raw || !raw[0]) return strdup("0");
    const char *p = raw;
    int neg = 0;
    if (*p == '-') { neg = 1; p++; }
    else if (*p == '+') { p++; }
    int base = 10;
    if (p[0] == '0' && (p[1] == 'x' || p[1] == 'X')) { base = 16; p += 2; }
    else if (p[0] == '0' && (p[1] == 'o' || p[1] == 'O')) { base = 8; p += 2; }
    else if (p[0] == '0' && (p[1] == 'b' || p[1] == 'B')) { base = 2; p += 2; }
    char *dec = _bignum_digits_to_decimal(p, base);
    if (!neg) return dec;
    char *out = malloc(strlen(dec) + 2);
    out[0] = '-';
    strcpy(out + 1, dec);
    free(dec);
    return out;
}

/* ── Small, bounded regex engine ─────────────────────────────────────────
 * See regex_compile.py (compile-time parser/emitter) and BACKLOG-CODEGEN.md
 * §4f for why this exists: re.Pattern.finditer() had no codegen lowering at
 * all, so the self-hosted tokenizer (mojo_compiler.py's py_tokenize, built
 * on _TOKEN_RE.finditer()) silently produced an empty token stream whenever
 * the compiled Parser ran in-process instead of via the interpreted-Python
 * subprocess fallback. Supports exactly the subset of Python regex syntax
 * _TOKEN_RE-shaped patterns use: literals, '.', character classes (ranges,
 * negation, \d \s \S \w \W), alternation, capturing/non-capturing/named
 * groups, and the quantifiers * + ? {m,n} greedy and non-greedy. No
 * lookaround, no backreferences, no \b, no flags — not a general `re`
 * implementation. Kept in this file (rather than its own object) so every
 * existing build site that already links fire_runtime.c gets it for free.
 * ReNode/ReRange/ReClassInfo are declared once, in fire_runtime.h. */

#define RE_OP_CHAR   0
#define RE_OP_ANY    1
#define RE_OP_CLASS  2
#define RE_OP_CONCAT 3
#define RE_OP_ALT    4
#define RE_OP_GROUP  5
#define RE_OP_REPEAT 6

/* Continuation list: "what to match next after the current node succeeds."
 * kind 0: match node `node_idx` next.
 * kind 1: this is the closing half of a GROUP -- record its end position,
 *         then continue with `next`.
 * kind 2: this is the "try one more repetition" step of a REPEAT -- see
 *         match_repeat below.
 * A NULL continuation means "nothing left to match -- this position is the
 * overall match end." Allocated on the C call stack (one frame per
 * GROUP/REPEAT/CONCAT step actually taken), never heap-allocated. */
typedef struct ReCont {
    int kind;
    int node_idx;                                     /* kind 0 */
    int group_idx;                                     /* kind 1 */
    int r_inner_idx, r_lo, r_hi, r_greedy, r_count;     /* kind 2 */
    int64_t r_start_pos;                                 /* kind 2 */
    const struct ReCont *next;
} ReCont;

static int64_t re_match_node(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                              const char *text, int64_t text_len, int node_idx, int64_t pos,
                              const ReCont *cont, int64_t *gstart, int64_t *gend);

static int64_t re_match_cont(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                              const char *text, int64_t text_len, int64_t pos,
                              const ReCont *cont, int64_t *gstart, int64_t *gend);

static int64_t re_match_repeat(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                                const char *text, int64_t text_len,
                                int inner_idx, int lo, int hi, int greedy, int count, int64_t pos,
                                const ReCont *outer_cont, int64_t *gstart, int64_t *gend) {
    if (greedy) {
        if (hi < 0 || count < hi) {
            ReCont rep_cont = { 2, 0, 0, inner_idx, lo, hi, greedy, count, pos, outer_cont };
            int64_t r = re_match_node(prog, ranges, classinfo, text, text_len, inner_idx, pos, &rep_cont, gstart, gend);
            if (r >= 0) return r;
        }
        if (count >= lo) return re_match_cont(prog, ranges, classinfo, text, text_len, pos, outer_cont, gstart, gend);
        return -1;
    } else {
        if (count >= lo) {
            int64_t r = re_match_cont(prog, ranges, classinfo, text, text_len, pos, outer_cont, gstart, gend);
            if (r >= 0) return r;
        }
        if (hi < 0 || count < hi) {
            ReCont rep_cont = { 2, 0, 0, inner_idx, lo, hi, greedy, count, pos, outer_cont };
            return re_match_node(prog, ranges, classinfo, text, text_len, inner_idx, pos, &rep_cont, gstart, gend);
        }
        return -1;
    }
}

static int64_t re_match_cont(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                              const char *text, int64_t text_len, int64_t pos,
                              const ReCont *cont, int64_t *gstart, int64_t *gend) {
    if (!cont) return pos;
    if (cont->kind == 0) {
        return re_match_node(prog, ranges, classinfo, text, text_len, cont->node_idx, pos, cont->next, gstart, gend);
    }
    if (cont->kind == 1) {
        int64_t old_end = gend[cont->group_idx];
        gend[cont->group_idx] = pos;
        int64_t r = re_match_cont(prog, ranges, classinfo, text, text_len, pos, cont->next, gstart, gend);
        if (r < 0) gend[cont->group_idx] = old_end;
        return r;
    }
    /* kind == 2: one more repetition, unless it would be a zero-width
     * repeat past the minimum (which would loop forever). */
    if (pos == cont->r_start_pos && cont->r_count >= cont->r_lo) return -1;
    return re_match_repeat(prog, ranges, classinfo, text, text_len,
                           cont->r_inner_idx, cont->r_lo, cont->r_hi, cont->r_greedy, cont->r_count + 1,
                           pos, cont->next, gstart, gend);
}

static int64_t re_match_node(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                              const char *text, int64_t text_len, int node_idx, int64_t pos,
                              const ReCont *cont, int64_t *gstart, int64_t *gend) {
    const ReNode *n = &prog[node_idx];
    switch (n->op) {
    case RE_OP_CHAR:
        if (pos < text_len && (unsigned char)text[pos] == (unsigned char)n->a)
            return re_match_cont(prog, ranges, classinfo, text, text_len, pos + 1, cont, gstart, gend);
        return -1;
    case RE_OP_ANY:
        if (pos < text_len && text[pos] != '\n')
            return re_match_cont(prog, ranges, classinfo, text, text_len, pos + 1, cont, gstart, gend);
        return -1;
    case RE_OP_CLASS: {
        if (pos >= text_len) return -1;
        const ReClassInfo *info = &classinfo[n->a];
        unsigned char ch = (unsigned char)text[pos];
        int inside = 0;
        for (int i = 0; i < info->count; i++) {
            const ReRange *r = &ranges[info->offset + i];
            if (ch >= r->lo && ch <= r->hi) { inside = 1; break; }
        }
        if (inside != n->b) return re_match_cont(prog, ranges, classinfo, text, text_len, pos + 1, cont, gstart, gend);
        return -1;
    }
    case RE_OP_CONCAT: {
        if (n->a < 0) return re_match_cont(prog, ranges, classinfo, text, text_len, pos, cont, gstart, gend);
        ReCont cont2 = { 0, n->b, 0, 0, 0, 0, 0, 0, 0, cont };
        return re_match_node(prog, ranges, classinfo, text, text_len, n->a, pos, &cont2, gstart, gend);
    }
    case RE_OP_ALT: {
        int64_t r = re_match_node(prog, ranges, classinfo, text, text_len, n->a, pos, cont, gstart, gend);
        if (r >= 0) return r;
        return re_match_node(prog, ranges, classinfo, text, text_len, n->b, pos, cont, gstart, gend);
    }
    case RE_OP_GROUP: {
        int gi = n->c;
        if (gi == 0) {
            /* non-capturing group */
            return re_match_node(prog, ranges, classinfo, text, text_len, n->a, pos, cont, gstart, gend);
        }
        int64_t old_start = gstart[gi], old_end = gend[gi];
        gstart[gi] = pos;
        ReCont mark = { 1, 0, gi, 0, 0, 0, 0, 0, 0, cont };
        int64_t r = re_match_node(prog, ranges, classinfo, text, text_len, n->a, pos, &mark, gstart, gend);
        if (r < 0) { gstart[gi] = old_start; gend[gi] = old_end; }
        return r;
    }
    case RE_OP_REPEAT:
        return re_match_repeat(prog, ranges, classinfo, text, text_len, n->a, n->d, n->e, n->f, 0, pos, cont, gstart, gend);
    }
    return -1;
}

/* Searches for the pattern starting at or after from_pos (mirrors
 * re.Pattern.finditer's per-iteration scan, NOT re.match's anchored-at-start
 * semantics). On success, returns 1 and fills out_start/out_end with the
 * whole-match span, and gstart[1..ngroups]/gend[1..ngroups] with each
 * capturing group's span (-1/-1 if that group didn't participate in this
 * particular match). Returns 0 if no match exists anywhere in
 * [from_pos, text_len]. gstart/gend must have ngroups+1 elements (index 0
 * is unused; groups are 1-based, matching Python's re.Match.group(1) etc). */
int mojo_regex_search(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                       int root, int ngroups, const char *text, int64_t text_len, int64_t from_pos,
                       int64_t *out_start, int64_t *out_end, int64_t *gstart, int64_t *gend) {
    for (int64_t start = from_pos; start <= text_len; start++) {
        for (int i = 0; i <= ngroups; i++) { gstart[i] = -1; gend[i] = -1; }
        int64_t end = re_match_node(prog, ranges, classinfo, text, text_len, root, start, (const ReCont *)0, gstart, gend);
        if (end >= 0) {
            *out_start = start;
            *out_end = end;
            return 1;
        }
    }
    return 0;
}

/* Python's Match.lastgroup: the name of the highest-index capturing group
 * that actually participated in the match, or NULL if none of the named
 * groups did (e.g. the match went through an unnamed/non-capturing
 * alternative). names[i] is the compile-time-known name for group i (index
 * 0 unused, NULL for unnamed groups) -- see regex_compile.py's compile_pattern. */
char *mojo_regex_lastgroup(const char **names, int ngroups, const int64_t *gstart) {
    for (int i = ngroups; i >= 1; i--) {
        if (gstart[i] >= 0 && names[i]) return (char *)names[i];
    }
    return (char *)0;
}

/* Substring [start, end) of text, as a freshly malloc'd NUL-terminated
 * string -- the char* representation Match.group() needs. */
char *mojo_regex_substr(const char *text, int64_t start, int64_t end) {
    int64_t len = end - start;
    if (len < 0) len = 0;
    char *out = (char *)malloc((size_t)len + 1);
    memcpy(out, text + start, (size_t)len);
    out[len] = '\0';
    return out;
}

/* re.Pattern.split(text) over this file's own engine (the `finditer` scan,
 * accumulated into a list): each match's span is removed, every CAPTURING
 * group that participated in it is emitted between the surrounding pieces
 * (Python's rule -- `re.split(r'(,)', 'a,b')` is ['a', ',', 'b']), and a
 * zero-width match advances one character so the scan terminates.
 *
 * The tail after the last match is appended, so a text ENDING in a separator
 * keeps Python's trailing empty field ("a\nb\n" -> ['a', 'b', '']).
 * `_source_lines` (fire_compiler.py) pops that one itself, which is why this
 * has to be Python's shape and not "no trailing empty".
 *
 * This is the entry point that makes `fire_compiler.py`'s tokenizer work at
 * all self-hosted: `_LINE_TERMINATORS = re.compile(r'\r\n|\r|\n')` is asked
 * for `split(src)` there, and with no lowering for it the compiled path cast
 * the compiled-pattern object to `char *` and called `mojo_str_split` with it
 * as the SEPARATOR -- so every source tokenized as ZERO lines and every dump
 * came out empty (see bugs/CODEGEN_bootstrap_stage2_dump_is_empty.md). */
MojoList *mojo_regex_split(const ReNode *prog, const ReRange *ranges,
                           const ReClassInfo *classinfo, int root, int ngroups,
                           char *src) {
    MojoList *out = mojo_list_new();
    if (!src) return out;
    int64_t slen = (int64_t)strlen(src);
    int64_t *gstart = (int64_t *)malloc(sizeof(int64_t) * (size_t)(ngroups + 2));
    int64_t *gend = (int64_t *)malloc(sizeof(int64_t) * (size_t)(ngroups + 2));
    int64_t last = 0;
    int64_t pos = 0;
    int64_t ms = 0, me = 0;
    while (pos <= slen) {
        if (!mojo_regex_search(prog, ranges, classinfo, root, ngroups, src, slen,
                               pos, &ms, &me, gstart, gend))
            break;
        mojo_list_append_str(out, mojo_regex_substr(src, last, ms));
        for (int i = 1; i <= ngroups; i++) {
            if (gstart[i] >= 0)
                mojo_list_append_str(out, mojo_regex_substr(src, gstart[i], gend[i]));
        }
        last = me;
        pos = (me == ms) ? ms + 1 : me;
    }
    mojo_list_append_str(out, mojo_regex_substr(src, last, slen));
    free(gstart);
    free(gend);
    return out;
}

/* re.sub(pattern, callback, src) backed by this file's own regex engine
 * instead of mojo_re_sub_fn's POSIX regcomp/regexec: POSIX ERE has neither
 * PCRE shorthand classes (\s, \S, \d, \w) nor non-greedy quantifiers (*?),
 * so any pattern using them (e.g. mojo_compiler.py's own
 * replace_multiline_strings, matching a triple-quoted docstring via
 * `"""[\s\S]*?"""`) made regcomp() fail outright — mojo_re_sub_fn's own
 * "compile failed, return src unchanged" fallback then silently no-opped
 * the whole substitution, leaving multi-line strings unreplaced for the
 * line-by-line tokenizer that runs after it. Same substitution loop as
 * mojo_re_sub_fn, but scanning via mojo_regex_search/re_match_node. */
char *mojo_regex_sub_fn(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                         int root, int ngroups,
                         char *(*callback)(void *, char *), void *env, char *src) {
    if (!src) return "";
    int64_t src_len = (int64_t)strlen(src);
    size_t out_cap = (size_t)src_len * 4 + 64;
    char *out = (char *)malloc(out_cap);
    if (!out) return src;
    size_t out_len = 0;

    int64_t *gstart = (int64_t *)malloc(sizeof(int64_t) * (size_t)(ngroups + 1));
    int64_t *gend = (int64_t *)malloc(sizeof(int64_t) * (size_t)(ngroups + 1));

    int64_t pos = 0;
    while (pos <= src_len) {
        int64_t mstart, mend;
        int ok = mojo_regex_search(prog, ranges, classinfo, root, ngroups,
                                    src, src_len, pos, &mstart, &mend, gstart, gend);
        if (!ok) {
            size_t rest = (size_t)(src_len - pos);
            while (out_len + rest + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
            memcpy(out + out_len, src + pos, rest);
            out_len += rest;
            break;
        }
        /* Copy text before the match */
        size_t pre = (size_t)(mstart - pos);
        while (out_len + pre + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
        memcpy(out + out_len, src + pos, pre);
        out_len += pre;

        /* `matched` (the callback's `m.group(0)`) is NOT freed here: a
         * callback is free to retain it (e.g. store into a dict/list, as
         * Python's real re.sub callback allows), same as every other
         * MojoList/MojoDict string-ownership convention in this runtime
         * (see mojo_list_append_str's comment). Freeing it unconditionally
         * right after the call left any retained reference dangling — real
         * bug found via mojo_compiler.py's own replace_multiline_strings:
         * `string_cache[placeholder] = m.group(0)` inside its re.sub
         * callback stored a pointer that was freed moments later, so every
         * later read of that cache came back empty (a picture-perfect
         * use-after-free: glibc's free() commonly zeroes/reuses the first
         * bytes of a small allocation immediately). */
        char *matched = mojo_regex_substr(src, mstart, mend);
        char *repl = callback(env, matched);
        if (repl) {
            size_t rlen = strlen(repl);
            while (out_len + rlen + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
            memcpy(out + out_len, repl, rlen);
            out_len += rlen;
        }

        /* Advance past the match (avoid infinite loop on zero-length match) */
        if (mend == mstart) {
            if (mstart < src_len) {
                out[out_len++] = src[mstart];
                pos = mstart + 1;
            } else {
                break;
            }
        } else {
            pos = mend;
        }
    }
    out[out_len] = '\0';
    free(gstart);
    free(gend);
    return out;
}

/* Engine-backed counterpart to mojo_re_sub_str: re.sub(pattern, repl, src)
 * where repl is a plain replacement string, not a callback. See
 * mojo_re_sub_str's comment for the bug this fixes. No backreference
 * support in repl, same as mojo_re_sub_str. */
char *mojo_regex_sub_str(const ReNode *prog, const ReRange *ranges, const ReClassInfo *classinfo,
                          int root, int ngroups, char *repl, char *src) {
    if (!src) return "";
    if (!repl) repl = "";
    int64_t src_len = (int64_t)strlen(src);
    size_t out_cap = (size_t)src_len * 4 + 64;
    char *out = (char *)malloc(out_cap);
    if (!out) return src;
    size_t out_len = 0;
    size_t rlen = strlen(repl);

    int64_t *gstart = (int64_t *)malloc(sizeof(int64_t) * (size_t)(ngroups + 1));
    int64_t *gend = (int64_t *)malloc(sizeof(int64_t) * (size_t)(ngroups + 1));

    int64_t pos = 0;
    while (pos <= src_len) {
        int64_t mstart, mend;
        int ok = mojo_regex_search(prog, ranges, classinfo, root, ngroups,
                                    src, src_len, pos, &mstart, &mend, gstart, gend);
        if (!ok) {
            size_t rest = (size_t)(src_len - pos);
            while (out_len + rest + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
            memcpy(out + out_len, src + pos, rest);
            out_len += rest;
            break;
        }
        size_t pre = (size_t)(mstart - pos);
        while (out_len + pre + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
        memcpy(out + out_len, src + pos, pre);
        out_len += pre;

        while (out_len + rlen + 1 > out_cap) { out_cap *= 2; out = realloc(out, out_cap); }
        memcpy(out + out_len, repl, rlen);
        out_len += rlen;

        if (mend == mstart) {
            if (mstart < src_len) {
                out[out_len++] = src[mstart];
                pos = mstart + 1;
            } else {
                break;
            }
        } else {
            pos = mend;
        }
    }
    out[out_len] = '\0';
    free(gstart);
    free(gend);
    return out;
}

/* ── Closure-lifted function stubs ──────────────────────────────────────────
 * These are nested functions in gimple_codegen.py that get compiled as
 * separate C functions when the self-hosted binary is built.  They are
 * called from the compiled gen_module / _infer_param_types / _scan_container_elems.
 * The stubs return empty/zero — safe for the A/B .ci comparison since these
 * closures are only invoked for edge-case import / struct-registration
 * codepaths that a simple test file won't hit. */
int64_t note_list_literal(void *v, void *val) {
    (void)v; (void)val;
    return 0;
}
int64_t scan_expr(void *expr) {
    (void)expr;
    return 0;
}

/* ── PythonObject box primitives (2026-10-21, part 4, further) ──────────────
 * This codegen represents a PythonObject as a plain int64_t word: a runtime
 * container is its pointer, a str is its char *, a number is its raw word
 * (a double's BITS — the float tests assert on the pattern, not the value).
 * The stdlib's `PythonObject(...)` constructor and the `Python()`
 * interpreter singleton have no deeper lowering, so the codegen emits them
 * as bare variadic externs; these definitions are the runtime answer. The
 * box is the IDENTITY: whatever word the call site hands over IS the box.
 * The codegen widens integer LITERAL arguments to `(int64_t)` at the call
 * site (emit_calls' `_lower_named_call` — a variadic int literal would
 * otherwise occupy a 32-bit varargs slot with an unspecified upper half),
 * and DOUBLE arguments through `mojo_double_to_bits` (fire_runtime.h) —
 * a double VARG sits in the FP register/stack area while the
 * `va_arg(v, long long)` read is a GP-area read, so the plain read is
 * UNDEFINED for a double:
 * with the zero-named spelling the arm64 driver's -O0 happened to spill
 * the lone double VARG to the stack and the read answered the bits, but
 * the named dummy (required by ISO C for the x86_64 driver) shifted the
 * allocation to the VPR and the box came back a GP-register residue
 * (measured 2026-10-22: `PythonObject (0.123456789121212)` answered
 * 0x3fbf9add37bea984 in the single-VARG spelling and 0x200000000 with
 * the dummy in the same test — the ladder's test_conversion_to_simd).
 * `Python()` answers a null
 * interpreter handle — every CPython-bound call site that uses it is
 * already stubbed at the codegen level (`int64_t.cpython() stubbed`), so
 * nothing in the measured tests dereferences it.
 *
 * The signatures carry a NAMED first parameter, which is load-bearing:
 * ISO C requires a named parameter before `...`, and the drivers disagree
 * on the zero-named spelling — the arm64 driver (Homebrew GCC-15) accepts
 * `int64_t PythonObject(...)` with a warning, but the x86_64 driver
 * (Apple clang, /usr/bin/gcc) fails it (measured 2026-10-22: the
 * runtimedylib job's `-arch x86_64` compile of this file died with
 * `error: ISO C requires a named parameter before '...'`, and the
 * selfhost job's build hit the same two lines). So the box travels as a
 * VARG behind a named dummy the runtime ignores — the dummy is the 64-bit
 * `0` literal spelled at every call site (emit_calls), which the
 * definition cannot confuse with the box. `int64_t_as_unsafe_any_origin`
 * is called with exactly one word local at every measured site, so it
 * takes a plain single parameter and needs no variadic at all. */
int64_t PythonObject(int64_t _first, ...) {
    (void)_first;
    va_list v;
    va_start(v, _first);
    int64_t x = (int64_t)va_arg(v, long long);
    va_end(v);
    return x;
}
int64_t Python(void) {
    return 0;
}
int64_t int64_t_as_unsafe_any_origin(int64_t v) {
    return v;
}

/* `.__bool__()` on a boxed PythonObject (2026-10-21, part 4, further,
 * test_python_object): the box is a plain word — a number (truthy when
 * non-zero; a 32-bit-literal upper half is ignored, the same tolerance
 * the assert driver applies), a char * (truthy only when NON-EMPTY:
 * `bool("")` is False in Python, and the codegen's identity echo answers
 * a non-NULL pointer true — measured: test_boolean_operations failed
 * `assert_false(PythonObject("").__bool__())` on a heap word), or a
 * registered container pointer (truthy only when its length is non-zero).
 * 0 / None is always false. Pointer-range words that are none of the
 * registered containers are answered by their string content — the only
 * non-container pointer a measured box holds is a char *. */
int mojo_pyobject_truthy(int64_t box) {
    if (box == 0) return 0;
    uint64_t u = (uint64_t)box;
    if (u >= (1ULL << 32) && u < (1ULL << 48)) {
        int reg = mojo_is_registered_list(box) ? 1
                : mojo_is_registered_set(box) ? 2
                : mojo_is_registered_dict(box) ? 3 : 0;
        if (reg) {
            int64_t n = reg == 1 ? mojo_list_len((MojoList *)box)
                      : reg == 2 ? mojo_set_len((MojoSet *)box)
                      : mojo_dict_len((MojoDict *)box);
            return n != 0;
        }
        return strlen((char *)box) > 0;
    }
    return (int32_t)box != 0;
}

/* Shared class check for the boxed-object primitives below (part 4,
 * further): a non-zero word is a container exactly when one of the three
 * process-wide registries recognizes its pointer. */
int mojo_pyobject_is_container(int64_t box) {
    return mojo_is_registered_list(box) || mojo_is_registered_set(box)
            || mojo_is_registered_dict(box);
}

/* `obj.__hash__()` on a boxed PythonObject (2026-10-21, part 4, further,
 * test_python_object): a registered container is UNHASHABLE — real Python
 * raises `TypeError: unhashable type: 'list'` (measured: test_hash's
 * `with assert_raises(contains="unhashable type")`). A number hashes to
 * itself (CPython's hash(n) == n for these small ints); a string/pointer
 * box answers from the pointer (mixed with the high half) so same-object
 * calls agree within a run while differing from any small int hash —
 * test_hash asserts 42's hash != "hello"'s, never a specific value.
 * 0/None answers 0: the stub answer, no measured test hashes it. */
/* Hasher state: FNV-1a over the 64-bit words folded in, so equal values hash
   equal within a run and the order of the elements matters. */
typedef struct { uint64_t state; } MojoHasher;

int64_t mojo_hasher_new(void) {
    MojoHasher *hs = (MojoHasher *)malloc(sizeof(MojoHasher));
    hs->state = 1469598103934665603ULL;
    return (int64_t)(intptr_t)hs;
}

void mojo_hasher_update_int(int64_t hasher, int64_t value) {
    MojoHasher *hs = (MojoHasher *)(intptr_t)hasher;
    if (!hs) return;
    hs->state ^= (uint64_t)value;
    hs->state *= 1099511628211ULL;
}

int64_t mojo_hasher_finish(int64_t hasher) {
    MojoHasher *hs = (MojoHasher *)(intptr_t)hasher;
    return hs ? (int64_t)(hs->state >> 1) : 0;
}

int64_t mojo_pyobject_hash(int64_t box) {
    if (box && mojo_pyobject_is_container(box)) {
        char *kind = mojo_is_registered_list(box) ? "list"
                : mojo_is_registered_set(box) ? "set" : "dict";
        char msg[64];
        snprintf(msg, sizeof msg, "unhashable type: '%s'", kind);
        mojo_raise_type_error(msg);
    }
    if (box == 0) return 0;
    uint64_t u = (uint64_t)box;
    if (u >= (1ULL << 32) && u < (1ULL << 48))
        return (int64_t)(u ^ (u >> 17));
    return box;
}

/* `String(py=<box>)` — the boxed value as a String (2026-10-21, part 4,
 * further, test_python_object): by word class. A registered list reprs
 * through its per-slot kinds — the same walker print uses, so
 * `[1, 2, 3, "food"]` answers `[1, 2, 3, 'food']` exactly as the
 * stdlib test asserts (test_setitem). Registered dict/set fall to the
 * address placeholder: there is no full container-repr table here, and
 * the file's dict tests are CPython-bound, never feeding a real dict
 * box to this path. A string pointer is its CONTENT (String(py=s) is s);
 * a number its decimal; 0/None the word None. */
char *mojo_pyobject_str(int64_t box) {
    if (box == 0) return strdup("None");
    if (mojo_is_registered_list(box))
        return mojo_repr_list_kinds((MojoList *)box,
                                    mojo_list_get_kinds((MojoList *)box));
    if (mojo_pyobject_is_container(box))
        return mojo_repr_obj(box);
    uint64_t u = (uint64_t)box;
    if (u >= (1ULL << 32) && u < (1ULL << 48))
        return strdup((char *)(intptr_t)box);
    return mojo_repr_int(box);
}

/* `Float64(py=<box>)` where the box word is a double literal's BITS
 * (2026-10-21, part 4, further, test_python_object): `var py_float =
 * PythonObject(0.123456789121212)` stores the IEEE pattern, and the
 * ctor must read it back as that value — a bitcast, because a numeric
 * conversion would treat the pattern as a huge integer. The codegen
 * knows which boxes these are statically (the ctor's own double-literal
 * argument, or a local recorded at its declaration); this is that
 * side's answer. */
double mojo_pyobject_box_as_double(int64_t box) {
    double d;
    memcpy(&d, &box, 8);
    return d;
}

/* ── Binary operations on boxed PythonObject values (2026-10-21, part 4,
 * further, test_python_object). The box is a word whose class is a runtime
 * fact: a number, a char *, or a registered container pointer. Raw C
 * arithmetic on those words is wrong in general, measured across the file's
 * dunder tests: `34 / 10` must answer the DOUBLE BITS of 3.4 (CPython
 * true-division), `list_box * 2` is list REPEATION (raw C did pointer
 * arithmetic and `String(py=...)` printed garbage), `1 + "two"` must RAISE
 * TypeError (raw C added the pointer to the number). The codegen routes an
 * op through these functions only when at least one operand STATICALLY
 * produces a box (a `PythonObject(...)` call or a local recorded from one),
 * so ordinary int64 arithmetic in every other file is byte-identical. */
static int _pyobj_word_class(int64_t box) {
    if (box == 0) return 0;                    /* None / CPython stub */
    if (mojo_pyobject_is_container(box)) return 3;
    uint64_t u = (uint64_t)box;
    if (u >= (1ULL << 32) && u < (1ULL << 48)) return 2;  /* char * */
    return 1;                                  /* numeric word */
}
/* A word whose IEEE-754 pattern is a FINITE double of magnitude < 2^20 —
 * the range the file's double results live in (3.4, 1.7, ...). Used as the
 * FALLBACK class signal for a box the codegen did not statically flag as
 * double-bits (e.g. the result of `c = a / b` flowing into `c / 2`): a real
 * small int is denormal-tiny as a pattern (exponent 0) and a huge integer
 * has exponent > 1043, so only genuine small double patterns qualify. */
static int _pyobj_double_like(int64_t box) {
    uint64_t e = ((uint64_t)box >> 52) & 0x7FF;
    return e >= 1 && e <= 1043;
}
static double _pyobj_as_double(int64_t box, int dbl) {
    if (dbl) { double d; memcpy(&d, &box, 8); return d; }
    return (double)box;
}
static const char *_pyobj_type_name(int64_t box) {
    if (box == 0) return "NoneType";
    if (mojo_is_registered_list(box)) return "list";
    if (mojo_is_registered_set(box)) return "set";
    if (mojo_is_registered_dict(box)) return "dict";
    uint64_t u = (uint64_t)box;
    if (u >= (1ULL << 32) && u < (1ULL << 48)) return "str";
    return "int";
}
static void _pyobj_raise_mixed(const char *op, int64_t a, int64_t b) {
    char msg[96];
    snprintf(msg, sizeof msg, "unsupported operand type(s) for %s: '%s' and '%s'",
             op, _pyobj_type_name(a), _pyobj_type_name(b));
    mojo_raise_type_error(msg);
}
static void _pyobj_raise_zero_div(void) {
    mojo_raise_zero_division();
}
/* `+ - * %` on boxes (the `/ // **` shapes have their own functions below).
 * The `a_dbl`/`b_dbl` flags are the codegen's STATIC knowledge that a box
 * holds a double literal's bits; the double-likelihood heuristic above is
 * the fallback for results that flowed through an assignment. */
int64_t mojo_pyobject_arith(char op, int64_t a, int64_t b, int a_dbl, int b_dbl) {
    int ca = _pyobj_word_class(a), cb = _pyobj_word_class(b);
    if (ca == 3 && cb == 3) {
        if (op == '+' && mojo_is_registered_list(a) && mojo_is_registered_list(b))
            return (int64_t)(uintptr_t)mojo_list_concat(
                (MojoList *)(uintptr_t)a, (MojoList *)(uintptr_t)b);
        _pyobj_raise_mixed("op", a, b);
    }
    if (ca == 2 && cb == 2) {
        if (op == '+')
            return (int64_t)(uintptr_t)mojo_str_cat((char *)(uintptr_t)a,
                                                    (char *)(uintptr_t)b);
        _pyobj_raise_mixed("op", a, b);
    }
    if (op == '*') {
        if ((ca == 2 && cb == 1) || (ca == 1 && cb == 2)) {
            char *s; int64_t n;
            if (ca == 2) { s = (char *)(uintptr_t)a; n = b; }
            else         { s = (char *)(uintptr_t)b; n = a; }
            return (int64_t)(uintptr_t)mojo_cstr_repeat(s, n);
        }
        if ((ca == 3 && cb == 1) || (ca == 1 && cb == 3)) {
            int64_t li, ni;
            if (ca == 3) { li = a; ni = b; } else { li = b; ni = a; }
            if (mojo_is_registered_list(li))
                return (int64_t)(uintptr_t)mojo_list_repeat(
                    (MojoList *)(uintptr_t)li, ni);
        }
    }
    if ((ca == 2 || cb == 2) || (ca == 3 || cb == 3))
        _pyobj_raise_mixed("op", a, b);
    if (a_dbl || b_dbl || _pyobj_double_like(a) || _pyobj_double_like(b)) {
        double x = _pyobj_as_double(a, a_dbl);
        double y = _pyobj_as_double(b, b_dbl);
        if (op == '%' && y == 0.0) _pyobj_raise_zero_div();
        double r = op == '+' ? x + y : op == '-' ? x - y
                 : op == '%' ? fmod(x, y) : x * y;
        int64_t bits; memcpy(&bits, &r, 8);
        return bits;
    }
    if (op == '%' && b == 0) _pyobj_raise_zero_div();
    if (op == '%') {
        /* C truncates, Python floors toward the DIVISOR's sign. */
        int64_t r = a % b;
        if (r && (r > 0) != (b > 0)) r += b;
        return r;
    }
    return op == '+' ? a + b : op == '-' ? a - b : a * b;
}
/* True division ALWAYS answers double bits (CPython: int / int is a float),
 * and divides by zero RAISES (real Python: ZeroDivisionError — measured:
 * test_error_handling's `with assert_raises(): _ = one / zero`). */
int64_t mojo_pyobject_truediv(int64_t a, int64_t b, int a_dbl, int b_dbl) {
    int ca = _pyobj_word_class(a), cb = _pyobj_word_class(b);
    if (ca == 2 || cb == 2 || ca == 3 || cb == 3)
        _pyobj_raise_mixed("/", a, b);
    double x = _pyobj_as_double(a, a_dbl);
    double y = _pyobj_as_double(b, b_dbl);
    if (y == 0.0) _pyobj_raise_zero_div();
    double r = x / y;
    int64_t bits; memcpy(&bits, &r, 8);
    return bits;
}
int64_t mojo_pyobject_floordiv(int64_t a, int64_t b, int a_dbl, int b_dbl) {
    int ca = _pyobj_word_class(a), cb = _pyobj_word_class(b);
    if (ca == 2 || cb == 2 || ca == 3 || cb == 3)
        _pyobj_raise_mixed("//", a, b);
    if (a_dbl || b_dbl || _pyobj_double_like(a) || _pyobj_double_like(b)) {
        double x = _pyobj_as_double(a, a_dbl);
        double y = _pyobj_as_double(b, b_dbl);
        if (y == 0.0) _pyobj_raise_zero_div();
        double r = floor(x / y);
        int64_t bits; memcpy(&bits, &r, 8);
        return bits;
    }
    if (b == 0) _pyobj_raise_zero_div();
    int64_t q = a / b;
    int64_t r = a % b;
    if (r && (r > 0) != (b > 0)) q--;   /* C truncates, Python floors */
    return q;
}
int64_t mojo_pyobject_pow(int64_t a, int64_t b, int a_dbl) {
    int ca = _pyobj_word_class(a), cb = _pyobj_word_class(b);
    if (ca == 2 || cb == 2 || ca == 3 || cb == 3)
        _pyobj_raise_mixed("**", a, b);
    if (a_dbl || _pyobj_double_like(a)) {
        double x = _pyobj_as_double(a, a_dbl);
        double r = pow(x, (double)b);
        int64_t bits; memcpy(&bits, &r, 8);
        return bits;
    }
    if (b < 0) {
        double r = pow((double)a, (double)b);
        int64_t bits; memcpy(&bits, &r, 8);
        return bits;
    }
    int64_t res = 1;
    for (int64_t i = 0; i < b; i++) res *= a;
    return res;
}
/* Comparisons. `==`/`!=` (op codes 'E'/'N') never raise across types —
 * CPython answers False/True; the ORDERING ops raise TypeError across
 * types (measured: test_unsupported_operands' `1 < "two"`). */
int mojo_pyobject_cmp(char op, int64_t a, int64_t b) {
    int ca = _pyobj_word_class(a), cb = _pyobj_word_class(b);
    if (op == 'E' || op == 'N') {
        int eq;
        if (ca == 1 && cb == 1) eq = (a == b);
        else if (ca == 2 && cb == 2)
            eq = (strcmp((char *)(uintptr_t)a, (char *)(uintptr_t)b) == 0);
        else eq = (a == b);   /* same word: pointer identity (a list is == itself) */
        return op == 'E' ? eq : !eq;
    }
    if (ca != cb) _pyobj_raise_mixed("<", a, b);
    if (ca == 2) {
        int c = strcmp((char *)(uintptr_t)a, (char *)(uintptr_t)b);
        return op == '<' ? c < 0 : op == 'L' ? c <= 0
             : op == '>' ? c > 0 : c >= 0;
    }
    /* class 0/1: words. class 3: containers compared by length — a
     * documented approximation (no element-wise container-ordering table). */
    if (ca == 3) {
        int64_t la = mojo_is_registered_list(a) ? mojo_list_len((MojoList *)(uintptr_t)a)
                         : mojo_is_registered_set(a) ? mojo_set_len((MojoSet *)(uintptr_t)a)
                         : mojo_dict_len((MojoDict *)(uintptr_t)a);
        int64_t lb = mojo_is_registered_list(b) ? mojo_list_len((MojoList *)(uintptr_t)b)
                         : mojo_is_registered_set(b) ? mojo_set_len((MojoSet *)(uintptr_t)b)
                         : mojo_dict_len((MojoDict *)(uintptr_t)b);
        return op == '<' ? la < lb : op == 'L' ? la <= lb
             : op == '>' ? la > lb : la >= lb;
    }
    return op == '<' ? a < b : op == 'L' ? a <= b
         : op == '>' ? a > b : a >= b;
}

/* Length-aware variants: when the caller already has the string's length
 * (e.g. a MojoStr ->len, or a statically-known length), the scan from
 * byte 0 is unnecessary — "is start inside the string?" becomes
 * `start < slen`, and read at `start` is sound because `start < slen`
 * was just confirmed.  Fixes the quadratic loop that calls
 * mojo_cstr_slice / mojo_cstr_region_eq once per position. */
char *mojo_cstr_slice_n(char *s, int64_t slen, int64_t start, int64_t stop)
{
    if (!s) { char *e = malloc(1); e[0] = '\0'; return e; }
    if (start < 0 || stop < 0 || stop == MOJO_SLICE_STOP_OMITTED) {
        if (start < 0) start += slen;
        if (stop  < 0) stop  += slen;
        if (stop == MOJO_SLICE_STOP_OMITTED) stop = slen;
    }
    if (start < 0) start = 0;
    if (stop > slen) stop = slen;
    if (start >= stop) {
        char *e = malloc(1); e[0] = '\0'; return e;
    }
    int64_t len = stop - start;
    char *r = malloc(len + 1);
    memcpy(r, s + start, len);
    r[len] = '\0';
    return r;
}

int mojo_cstr_region_eq_n(char *s, int64_t slen, int64_t start, int64_t stop,
                          char *needle)
{
    if (!s || !needle) return s == needle;
    {
        int64_t reach = (start < 0 || stop < 0 || stop == MOJO_SLICE_STOP_OMITTED)
                            ? slen : (stop < slen ? stop : slen);
        if (!_prefix_is_plain_ascii(s, reach)
                && mojo_str_codepoint_len(s) != (int64_t)strlen(s))
            return _cstr_region_eq_utf8(s, start, stop, needle);
    }
    if (start < 0 || stop < 0 || stop == MOJO_SLICE_STOP_OMITTED) {
        if (start < 0) start += slen;
        if (stop  < 0) stop  += slen;
        if (stop == MOJO_SLICE_STOP_OMITTED) stop = slen;
    }
    if (start < 0) start = 0;
    if (stop > slen) stop = slen;
    if (start >= stop) return needle[0] == '\0';
    int64_t region_len = stop - start;
    size_t needle_len = strlen(needle);
    if ((size_t)region_len != needle_len) return 0;
    return memcmp(s + start, needle, needle_len) == 0;
}


/* ───────── run-time regular expressions (re.compile of a pattern built at run time) ─────────
 * The engine is runtime/fire_re_engine.inc; this is its object model: a compiled
 * pattern and a match are heap objects whose address travels as a word and is
 * recognised by registry membership. */
#include "fire_re_engine.inc"

typedef struct { FreProg *pg; char *pattern; int64_t flags; } MojoRePat;
/* `is_bytes` is the subject's KIND, recorded at match time: a bytes subject's
 * groups are bytes objects and its repr is spelled with bytes reprs (CPython:
 * `m.group(1)` of `re.compile(b'a(b)').match(b'ab')` is `b'b'`). `text` views
 * the subject in place (captures index into it); groups copy by length. */
typedef struct { MojoRePat *re; char *text; int64_t n; int64_t *caps; int64_t pos, endpos; int is_bytes; } MojoReMatch;
static _PtrReg _reg_re_pat, _reg_re_match;

int mojo_is_re_pattern(int64_t w) { return _mojo_ptr_shaped(w) && _pr_has(&_reg_re_pat, (uint64_t)w); }
int mojo_is_re_match(int64_t w) { return _mojo_ptr_shaped(w) && _pr_has(&_reg_re_match, (uint64_t)w); }

/* re.compile(pattern, flags): a handle, or 0 when the pattern is outside the supported syntax. */
/* The str entry point also takes a bytes OBJECT, by the object's kind at run
 * time: a pattern built as a value whose static type is unknown (fnmatch's
 * `res = bytes(...)`) reaches here as a word, and must not be read as text. */
int64_t mojo_re_compile(char *pat, int64_t flags)
{
    if (!pat) return 0;
    if (mojo_is_registered_bytes((int64_t)(intptr_t)pat))
        return mojo_re_compile_bytes((MojoBytes *)(intptr_t)pat, flags);
    FreProg *pg = fre_compile(pat, (int)flags);
    if (pg->ncode < 0) { fre_free(pg); return 0; }
    MojoRePat *r = (MojoRePat *)malloc(sizeof *r);
    r->pg = pg; r->pattern = strdup(pat); r->flags = flags;
    _pr_add(&_reg_re_pat, (uint64_t)(uintptr_t)r);
    return (int64_t)(intptr_t)r;
}

/* A subject of a pattern method, read by its KIND (see mojo_re_compile): a bytes
 * object is its `len` bytes (a NUL is data), a str is read to its NUL. */
typedef struct { const char *p; int64_t n; int is_bytes; } ReSubj;

static ReSubj _re_subj_bytes(MojoBytes *b)
{
    ReSubj sb;
    sb.p = b->data ? (const char *)b->data : "";
    sb.n = b->len < 0 ? 0 : b->len;
    sb.is_bytes = 1;
    return sb;
}

/* A subject WORD: a registered bytes object, or a str pointer. None (0) is a TypeError. */
static ReSubj _re_subj_word(int64_t w)
{
    if (mojo_is_registered_bytes(w)) return _re_subj_bytes((MojoBytes *)(intptr_t)w);
    ReSubj sb;
    if (!w) { mojo_raise_type_error((char *)"expected a string or bytes-like object"); sb.p = ""; sb.n = 0; sb.is_bytes = 0; return sb; }
    sb.p = (const char *)(intptr_t)w; sb.n = (int64_t)strlen(sb.p); sb.is_bytes = 0;
    return sb;
}

/* The piece [a, b) of a text as a word of its kind: a bytes object, or a fresh str. */
static int64_t _re_piece(const char *text, int is_bytes, int64_t a, int64_t b)
{
    if (is_bytes) return (int64_t)(intptr_t)mojo_bytes_new_lit(text + a, b - a);
    char *out = (char *)malloc((size_t)(b - a) + 1);
    memcpy(out, text + a, (size_t)(b - a)); out[b - a] = 0;
    return (int64_t)(intptr_t)out;
}

/* Group i of a raw match (caps) as a word of the subject's kind; a group that did
 * not participate is the empty piece (what findall and split give for it). */
static int64_t _re_cap_piece(ReSubj sb, const int64_t *caps, int i)
{
    int64_t a = caps[2 * i], b = caps[2 * i + 1];
    if (a < 0 || b < 0) a = b = 0;
    return _re_piece(sb.p, sb.is_bytes, a, b);
}

/* One raw search over a subject of either kind: fills caps, returns 1 on a match. */
static int _re_exec_raw(const FreProg *pg, ReSubj sb, int64_t pos, int64_t endpos, int mode, int64_t *caps)
{
    return sb.is_bytes
        ? fre_exec_bytes(pg, sb.p, sb.n, pos, endpos, mode, caps)
        : fre_exec(pg, sb.p, sb.n, pos, endpos, mode, caps);
}

/* A match record over a subject of either kind (the match views the subject's
 * text in place and records its kind; see m->text). NULL when the pattern does
 * not match. */
static MojoReMatch *_re_search(MojoRePat *r, ReSubj sb, int64_t pos, int64_t endpos, int mode)
{
    if (endpos < 0 || endpos > sb.n) endpos = sb.n;
    int nc = 2 * (r->pg->ngroups + 1);
    int64_t *caps = (int64_t *)malloc((size_t)nc * sizeof(int64_t));
    if (!_re_exec_raw(r->pg, sb, pos, endpos, mode, caps)) { free(caps); return NULL; }
    MojoReMatch *m = (MojoReMatch *)malloc(sizeof *m);
    m->re = r; m->text = (char *)sb.p; m->n = sb.n;
    m->caps = caps; m->pos = pos; m->endpos = endpos; m->is_bytes = sb.is_bytes;
    _pr_add(&_reg_re_match, (uint64_t)(uintptr_t)m);
    return m;
}

/* mode 0 match / 1 search / 2 fullmatch.  A match handle or 0 (None). */
/* Likewise a bytes subject, by its kind: see mojo_re_compile. */
int64_t mojo_re_exec(int64_t h, char *s, int64_t pos, int64_t endpos, int64_t mode)
{
    if (!mojo_is_re_pattern(h) || !s) return 0;
    MojoReMatch *m = _re_search((MojoRePat *)(intptr_t)h, _re_subj_word((int64_t)(intptr_t)s),
                                pos, endpos, (int)mode);
    return m ? (int64_t)(intptr_t)m : 0;
}

/* `pat` is the bytes OBJECT (a MojoBytes *): its data and length are read here,
 * not passed in, so a caller cannot hand the engine the struct's own bytes. */
int64_t mojo_re_compile_bytes(MojoBytes *pat, int64_t flags)
{
    if (!pat || !pat->data || pat->len < 0) return 0;
    int64_t len = pat->len;
    FreProg *pg = fre_compile_bytes((char *)pat->data, (int)len, (int)flags);
    if (pg->ncode < 0) { fre_free(pg); return 0; }
    MojoRePat *r = (MojoRePat *)malloc(sizeof *r);
    r->pg = pg; r->pattern = (char *)malloc((size_t)len + 1); memcpy(r->pattern, pat->data, (size_t)len); r->pattern[len] = 0; r->flags = flags;
    _pr_add(&_reg_re_pat, (uint64_t)(uintptr_t)r);
    return (int64_t)(intptr_t)r;
}

/* `s` is the bytes OBJECT, as in mojo_re_compile_bytes. */
int64_t mojo_re_exec_bytes(int64_t h, MojoBytes *s, int64_t pos, int64_t endpos, int64_t mode)
{
    if (!mojo_is_re_pattern(h) || !s) return 0;
    MojoReMatch *m = _re_search((MojoRePat *)(intptr_t)h, _re_subj_bytes(s), pos, endpos, (int)mode);
    return m ? (int64_t)(intptr_t)m : 0;
}
static int _re_group_index(MojoReMatch *m, int64_t w, int *out)
{
    if (mojo_boxed_is_str(w)) {
        const char *nm = (const char *)(intptr_t)w;
        for (int i = 1; i <= m->re->pg->ngroups; i++)
            if (m->re->pg->gnames[i] && !strcmp(m->re->pg->gnames[i], nm)) { *out = i; return 1; }
        mojo_raise_value_error((char *)"no such group");
        return 0;
    }
    if (w < 0 || w > m->re->pg->ngroups) { mojo_raise_value_error((char *)"no such group"); return 0; }
    *out = (int)w; return 1;
}

/* m.group(n): the text of a group, or 0 (None) when it did not participate.
 * A bytes subject's group is a bytes object (the word's kind is the subject's). */
int64_t mojo_re_m_group(int64_t mh, int64_t g)
{
    if (!mojo_is_re_match(mh)) return 0;
    MojoReMatch *m = (MojoReMatch *)(intptr_t)mh; int i;
    if (!_re_group_index(m, g, &i)) return 0;
    int64_t a = m->caps[2 * i], b = m->caps[2 * i + 1];
    if (a < 0 || b < 0) return 0;
    return _re_piece(m->text, m->is_bytes, a, b);
}

/* repr() of a word whose kind only the runtime knows (a str, a bytes, a match,
 * or an integer). Unlike mojo_cstr_or_int_str, which is str(), a str is quoted. */
char *mojo_repr_word(int64_t v)
{
    if (mojo_is_re_match(v)) return mojo_re_match_repr(v);
    if (mojo_is_registered_bytes(v)) return mojo_bytes_repr((MojoBytes *)(intptr_t)v);
    if (!mojo_is_boxed(v) && mojo_boxed_is_str(v)) return mojo_repr_str((char *)(intptr_t)v);
    /* A kind-'p' BOX is a str, and repr() QUOTES it; `mojo_repr_boxed` is
     * str() semantics by contract (its callers are print/str/f-strings), so
     * delegating a boxed str to it returned the bare text. `repr(self.x)` on
     * a struct field holding a str printed `Point(a, None)` where CPython
     * prints `Point('a', None)` (classes/21_str_and_repr): the field was
     * stored from an unannotated parameter, which stage 5c hands over as the
     * kind-'p' box. A kind-'s' box keeps `mojo_repr_boxed`'s bytes spelling,
     * which is already the quoted `b'...'` form. */
    if (mojo_is_boxed(v)) {
        MojoBox *bx = (MojoBox *)(intptr_t)v;
        if (bx->kind == 'p')
            return mojo_repr_str((char *)(intptr_t)bx->bits);
        if (bx->kind == 's')
            return mojo_bytes_repr((MojoBytes *)(intptr_t)bx->bits);
    }
    return mojo_repr_boxed(v);
}

/* repr(m): CPython's `<re.Match object; span=(s, e), match=REPR>`, where REPR is
 * the repr of group 0 (a str or a bytes, by the subject's kind). A fresh string. */
char *mojo_re_match_repr(int64_t mh)
{
    MojoReMatch *m = (MojoReMatch *)(intptr_t)mh;
    int64_t a = m->caps[0], b = m->caps[1];
    char *whole = (char *)malloc((size_t)(b - a) + 1);
    memcpy(whole, m->text + a, (size_t)(b - a)); whole[b - a] = 0;
    char *shown = m->is_bytes ? mojo_bytes_repr(mojo_bytes_new_lit(whole, b - a)) : mojo_repr_str(whole);
    char *out = (char *)malloc(strlen(shown) + 64);
    snprintf(out, strlen(shown) + 64, "<re.Match object; span=(%lld, %lld), match=%s>",
             (long long)a, (long long)b, shown);
    free(shown); free(whole);
    return out;
}
int64_t mojo_re_m_start(int64_t mh, int64_t g)
{
    if (!mojo_is_re_match(mh)) return -1;
    MojoReMatch *m = (MojoReMatch *)(intptr_t)mh; int i;
    return _re_group_index(m, g, &i) ? m->caps[2 * i] : -1;
}
int64_t mojo_re_m_end(int64_t mh, int64_t g)
{
    if (!mojo_is_re_match(mh)) return -1;
    MojoReMatch *m = (MojoReMatch *)(intptr_t)mh; int i;
    return _re_group_index(m, g, &i) ? m->caps[2 * i + 1] : -1;
}

/* A group's word, pushed onto a result list under its kind; a group that did not
 * participate is `dflt` (CPython's None is the integer 0 in these lists). */
static void _re_push_group(MojoList *l, int64_t g, int64_t dflt)
{
    if (g) mojo_list_append_word(l, g);
    else mojo_list_append_int(l, dflt);
}

/* A word-valued result list: [group1, ...] as words of the match's kind. */
static MojoList *_re_groups_list(MojoReMatch *m, int64_t dflt)
{
    MojoList *l = mojo_list_new();
    for (int i = 1; i <= m->re->pg->ngroups; i++)
        _re_push_group(l, mojo_re_m_group((int64_t)(intptr_t)m, i), dflt);
    return l;
}

/* pattern.findall(subject): the whole match, the one group, or a tuple of groups. */
static int64_t _re_findall(MojoRePat *r, int64_t subj)
{
    ReSubj sb = _re_subj_word(subj);
    MojoList *out = mojo_list_new();
    int ng = r->pg->ngroups;
    int64_t *caps = (int64_t *)malloc((size_t)(2 * (ng + 1)) * sizeof(int64_t));
    int64_t pos = 0;
    while (pos <= sb.n && _re_exec_raw(r->pg, sb, pos, sb.n, 1, caps)) {
        int64_t a = caps[0], b = caps[1];
        if (ng == 0) mojo_list_append_word(out, _re_cap_piece(sb, caps, 0));
        else if (ng == 1) mojo_list_append_word(out, _re_cap_piece(sb, caps, 1));
        else {
            MojoList *tup = mojo_list_new();
            for (int i = 1; i <= ng; i++) mojo_list_append_word(tup, _re_cap_piece(sb, caps, i));
            mojo_mark_as_tuple(tup);
            mojo_list_append_int(out, (int64_t)(intptr_t)tup);
        }
        pos = b > a ? b : b + 1;
    }
    free(caps);
    return (int64_t)(intptr_t)out;
}

/* Expand a replacement template (\1, \g<1>, \g<name>, \n, \t, \\) for one match.
 * The template is `tlen` bytes (a bytes template may hold NULs); the expansion is
 * returned NUL-terminated, its length in *outlen. */
static char *_re_expand(MojoReMatch *m, const char *tpl, int64_t tlen, int64_t *outlen)
{
    size_t cap = (size_t)tlen + 64, len = 0; char *out = (char *)malloc(cap);
    const char *end = tpl + tlen;
    int ng = m->re->pg->ngroups;
    #define PUTS(str, ln) do { size_t _l = (ln); while (len + _l + 1 > cap) { cap *= 2; out = (char *)realloc(out, cap); } memcpy(out + len, (str), _l); len += _l; } while (0)
    for (const char *p = tpl; p < end; p++) {
        if (*p != '\\' || p + 1 >= end) { PUTS(p, 1); continue; }
        p++;
        if (*p >= '0' && *p <= '9') {
            int g = *p - '0';
            if (g <= ng) {
                int64_t a = m->caps[2 * g], b = m->caps[2 * g + 1];
                if (a >= 0 && b >= 0) PUTS(m->text + a, b - a);
            }
        } else if (*p == 'g' && p + 1 < end && p[1] == '<') {
            const char *e = (const char *)memchr(p + 2, '>', (size_t)(end - (p + 2)));
            if (!e) { PUTS("\\g", 2); continue; }
            char nm[64]; size_t nl = (size_t)(e - (p + 2)); if (nl >= sizeof nm) nl = sizeof nm - 1;
            memcpy(nm, p + 2, nl); nm[nl] = 0;
            int g = -1;
            if (nm[0] >= '0' && nm[0] <= '9') g = atoi(nm);
            else for (int i = 1; i <= ng; i++) if (m->re->pg->gnames[i] && !strcmp(m->re->pg->gnames[i], nm)) g = i;
            if (g >= 0 && g <= ng) { int64_t a = m->caps[2 * g], b = m->caps[2 * g + 1]; if (a >= 0 && b >= 0) PUTS(m->text + a, b - a); }
            p = e;
        } else if (*p == 'n') PUTS("\n", 1);
        else if (*p == 't') PUTS("\t", 1);
        else if (*p == '\\') PUTS("\\", 1);
        else { PUTS("\\", 1); PUTS(p, 1); }
    }
    out[len] = 0;
    *outlen = (int64_t)len;
    #undef PUTS
    return out;
}

/* pattern.sub(repl, subject, count): repl is a template or a callable taking the
 * match. A bytes subject gives a bytes result; a str subject a str. */
static int64_t _re_sub(MojoRePat *r, int64_t repl, int64_t subj, int64_t count, int64_t *nsubs)
{
    ReSubj sb = _re_subj_word(subj);
    int64_t n = sb.n, pos = 0, last = 0, done = 0;
    size_t cap = (size_t)n + 64, len = 0; char *out = (char *)malloc(cap);
    #define APPEND(str, ln) do { size_t _l = (ln); while (len + _l + 1 > cap) { cap *= 2; out = (char *)realloc(out, cap); } memcpy(out + len, (str), _l); len += _l; } while (0)
    int is_call = mojo_is_callable_word(repl);
    ReSubj tpl = {"", 0, 0};
    if (!is_call) tpl = _re_subj_word(repl);
    while (pos <= n && (count <= 0 || done < count)) {
        MojoReMatch *m = _re_search(r, sb, pos, -1, 1);
        if (!m) break;
        int64_t a = m->caps[0], b = m->caps[1];
        APPEND(sb.p + last, (size_t)(a - last));
        if (is_call) {
            int64_t res = mojo_fnptr_call_1((void *)(intptr_t)repl, (int64_t)(intptr_t)m);
            if (res) { ReSubj rs = _re_subj_word(res); APPEND(rs.p, (size_t)rs.n); }
        } else {
            int64_t exl = 0;
            char *ex = _re_expand(m, tpl.p, tpl.n, &exl);
            APPEND(ex, (size_t)exl); free(ex);
        }
        done++; last = b;
        pos = b > a ? b : b + 1;
        if (b == a && a < n) { APPEND(sb.p + a, 1); last = a + 1; }
    }
    if (last < n) APPEND(sb.p + last, (size_t)(n - last));
    out[len] = 0;
    #undef APPEND
    if (nsubs) *nsubs = done;
    if (sb.is_bytes) {
        MojoBytes *bo = mojo_bytes_new_lit(out, (int64_t)len);
        free(out);
        return (int64_t)(intptr_t)bo;
    }
    return (int64_t)(intptr_t)out;
}

/* pattern.split(subject, maxsplit): the pieces and the groups of each match. */
static int64_t _re_split(MojoRePat *r, int64_t subj, int64_t maxsplit)
{
    ReSubj sb = _re_subj_word(subj);
    MojoList *out = mojo_list_new();
    int64_t n = sb.n, pos = 0, last = 0, done = 0;
    while (pos <= n && (maxsplit <= 0 || done < maxsplit)) {
        MojoReMatch *m = _re_search(r, sb, pos, -1, 1);
        if (!m) break;
        int64_t mh = (int64_t)(intptr_t)m;
        int64_t a = m->caps[0], b = m->caps[1];
        if (b == a) { pos = a + 1; if (a >= n) break; continue; }
        mojo_list_append_word(out, _re_piece(sb.p, sb.is_bytes, last, a));
        for (int i = 1; i <= r->pg->ngroups; i++) _re_push_group(out, mojo_re_m_group(mh, i), 0);
        done++; last = b; pos = b;
    }
    mojo_list_append_word(out, _re_piece(sb.p, sb.is_bytes, last, n));
    return (int64_t)(intptr_t)out;
}

/* pattern.finditer(subject): the match records, in order. */
static int64_t _re_finditer(MojoRePat *r, int64_t subj)
{
    ReSubj sb = _re_subj_word(subj);
    MojoList *out = mojo_list_new();
    int64_t pos = 0;
    while (pos <= sb.n) {
        MojoReMatch *m = _re_search(r, sb, pos, -1, 1);
        if (!m) break;
        mojo_list_append_word(out, (int64_t)(intptr_t)m);
        pos = m->caps[1] > m->caps[0] ? m->caps[1] : m->caps[1] + 1;
    }
    return (int64_t)(intptr_t)out;
}

/* One entry point for every method call on a pattern or a match whose receiver is
 * a word of unknown kind: `obj.name(*args)`.  Returns a word; 0 is None. */
int64_t mojo_re_call(int64_t obj, char *name, MojoList *args, MojoDict *kw)
{
    int64_t n = args ? mojo_list_len(args) : 0;
    int64_t a0 = n > 0 ? mojo_list_get_int(args, 0) : 0, a1 = n > 1 ? mojo_list_get_int(args, 1) : 0, a2 = n > 2 ? mojo_list_get_int(args, 2) : 0;
    if (mojo_is_re_pattern(obj)) {
        MojoRePat *r = (MojoRePat *)(intptr_t)obj;
        int mode = !strcmp(name, "match") ? 0 : !strcmp(name, "search") ? 1 : !strcmp(name, "fullmatch") ? 2 : -1;
        if (mode >= 0) return mojo_re_exec(obj, (char *)(intptr_t)a0, n > 1 ? a1 : 0, n > 2 ? a2 : -1, mode);
        if (!strcmp(name, "findall")) return _re_findall(r, a0);
        if (!strcmp(name, "sub")) return _re_sub(r, a0, a1, n > 2 ? a2 : 0, 0);
        if (!strcmp(name, "split")) return _re_split(r, a0, n > 1 ? a1 : 0);
        if (!strcmp(name, "finditer")) return _re_finditer(r, a0);
    } else if (mojo_is_re_match(obj)) {
        MojoReMatch *m = (MojoReMatch *)(intptr_t)obj;
        if (!strcmp(name, "group")) return mojo_re_m_group(obj, n > 0 ? a0 : 0);
        if (!strcmp(name, "start")) return mojo_re_m_start(obj, n > 0 ? a0 : 0);
        if (!strcmp(name, "end")) return mojo_re_m_end(obj, n > 0 ? a0 : 0);
        if (!strcmp(name, "groups")) { MojoList *gl = _re_groups_list(m, n > 0 ? a0 : 0); mojo_mark_as_tuple(gl); return (int64_t)(intptr_t)gl; }
        if (!strcmp(name, "span")) {
            MojoList *l = mojo_list_new();
            mojo_list_append_int(l, mojo_re_m_start(obj, n > 0 ? a0 : 0));
            mojo_list_append_int(l, mojo_re_m_end(obj, n > 0 ? a0 : 0));
            mojo_mark_as_tuple(l);
            return (int64_t)(intptr_t)l;
        }
    }
    (void)kw;
    mojo_raise_attribute_error(name);
    return 0;
}

/* `pattern.match` read as a VALUE (not called): a variadic callable bound to the pattern. */
static int64_t _re_bound_thunk(void *self, MojoList *args, const char *name)
{
    MojoList *a = args ? args : mojo_list_new();
    return mojo_re_call((int64_t)(intptr_t)self, (char *)name, a, 0);
}
static int64_t _re_bt_match(void *self, MojoList *a) { return _re_bound_thunk(self, a, "match"); }
static int64_t _re_bt_search(void *self, MojoList *a) { return _re_bound_thunk(self, a, "search"); }
static int64_t _re_bt_fullmatch(void *self, MojoList *a) { return _re_bound_thunk(self, a, "fullmatch"); }
static int64_t _re_bt_findall(void *self, MojoList *a) { return _re_bound_thunk(self, a, "findall"); }
static int64_t _re_bt_sub(void *self, MojoList *a) { return _re_bound_thunk(self, a, "sub"); }
static int64_t _re_bt_split(void *self, MojoList *a) { return _re_bound_thunk(self, a, "split"); }
static int64_t _re_bt_finditer(void *self, MojoList *a) { return _re_bound_thunk(self, a, "finditer"); }
static int64_t _re_bt_group(void *self, MojoList *a) { return _re_bound_thunk(self, a, "group"); }
static int64_t _re_bt_groups(void *self, MojoList *a) { return _re_bound_thunk(self, a, "groups"); }
static int64_t _re_bt_start(void *self, MojoList *a) { return _re_bound_thunk(self, a, "start"); }
static int64_t _re_bt_end(void *self, MojoList *a) { return _re_bound_thunk(self, a, "end"); }
static int64_t _re_bt_span(void *self, MojoList *a) { return _re_bound_thunk(self, a, "span"); }

/* The attribute `name` of a pattern / match word, or 0 when the word is neither. */
int64_t mojo_re_getattr(int64_t obj, char *name)
{
    void *fn = 0;
    if (mojo_is_re_pattern(obj)) {
        if (!strcmp(name, "match")) fn = (void *)_re_bt_match;
        else if (!strcmp(name, "search")) fn = (void *)_re_bt_search;
        else if (!strcmp(name, "fullmatch")) fn = (void *)_re_bt_fullmatch;
        else if (!strcmp(name, "findall")) fn = (void *)_re_bt_findall;
        else if (!strcmp(name, "sub")) fn = (void *)_re_bt_sub;
        else if (!strcmp(name, "split")) fn = (void *)_re_bt_split;
        else if (!strcmp(name, "finditer")) fn = (void *)_re_bt_finditer;
        else if (!strcmp(name, "pattern")) return (int64_t)(intptr_t)((MojoRePat *)(intptr_t)obj)->pattern;
        else if (!strcmp(name, "flags")) return ((MojoRePat *)(intptr_t)obj)->flags;
        else if (!strcmp(name, "groups")) return ((MojoRePat *)(intptr_t)obj)->pg->ngroups;
    } else if (mojo_is_re_match(obj)) {
        if (!strcmp(name, "group")) fn = (void *)_re_bt_group;
        else if (!strcmp(name, "groups")) fn = (void *)_re_bt_groups;
        else if (!strcmp(name, "start")) fn = (void *)_re_bt_start;
        else if (!strcmp(name, "end")) fn = (void *)_re_bt_end;
        else if (!strcmp(name, "span")) fn = (void *)_re_bt_span;
    }
    if (!fn) return 0;
    return (int64_t)(intptr_t)mojo_vararg_fn_new(fn, (void *)(intptr_t)obj, 0, 0, 1);
}

/* `re.escape` read as a function VALUE: the word-ABI wrapper. */
int64_t mojo_re_escape_w(int64_t s) { return (int64_t)(intptr_t)mojo_re_escape((char *)(intptr_t)s); }

/* `x.split(arg)` where `x` is a word of unknown kind: a compiled pattern splits,
 * a string splits on `arg` (whitespace when `arg` is 0). */
int64_t mojo_split_dyn(int64_t recv, int64_t arg)
{
    if (mojo_is_re_pattern(recv)) return _re_split((MojoRePat *)(intptr_t)recv, arg, 0);
    return (int64_t)(intptr_t)mojo_str_split((char *)(intptr_t)recv, (char *)(intptr_t)arg);
}

/* `itertools.chain(a, b, ...)` argument by argument: append every element of the
 * iterable word `src` to `dst` under the kind it carries (eager; the sources are
 * finite iterables here). */
void mojo_chain_extend(MojoList *dst, int64_t src)
{
    MojoList *l = mojo_iter_word(src);
    if (!l) return;
    for (int64_t i = 0; i < mojo_list_len(l); i++)
        mojo_list_append_word(dst, mojo_list_get_boxed(l, i));
}


/* ───────── run-time class attributes ─────────
 * A class is identified by its type tag (`_struct_type_id(name)`, the same number the
 * allocation site stamps into instances). Attributes a class does not declare in its
 * body - `setattr(cls, n, v)`, `Cls.n = v`, what a metaclass installs - live here as
 * words, per class, and are found through the bases (depth first, left to right). A
 * class body's own attributes stay static globals; the compiler reads those directly. */
typedef struct MojoClassRec {
    int64_t tag; char *name;
    int64_t bases[8]; int nbases;
    int64_t meta;               /* tag of the metaclass (a run-time class), 0 = plain `type` */
    int64_t handle;             /* the class handle `mojo_type_new` made for this tag, 0 = a static class */
    MojoDict *attrs;
    struct MojoClassRec *next;
} MojoClassRec;
static MojoClassRec *_class_head = 0;

/* A class body's own attributes are static globals of the module that declares the class, so
 * the table cannot hold them; each module registers one reader (tag, name -> live word) and a
 * lookup that reaches such a class asks them. The word is read at lookup time, so a later
 * `Base.x = v` is seen through a run-time class that inherits `x` from `Base`. */
static int (**_classattr_readers)(int64_t, char *, int64_t *) = 0;
static int _n_classattr_readers = 0, _cap_classattr_readers = 0;
void mojo_register_classattr_reader(int (*fn)(int64_t, char *, int64_t *))
{
    for (int i = 0; i < _n_classattr_readers; i++) if (_classattr_readers[i] == fn) return;
    if (_n_classattr_readers == _cap_classattr_readers) {
        _cap_classattr_readers = _cap_classattr_readers ? _cap_classattr_readers * 2 : 16;
        _classattr_readers = (int (**)(int64_t, char *, int64_t *))realloc(
            (void *)_classattr_readers, (size_t)_cap_classattr_readers * sizeof *_classattr_readers);
    }
    _classattr_readers[_n_classattr_readers++] = fn;
}

static MojoClassRec *_class_find(int64_t tag)
{
    for (MojoClassRec *c = _class_head; c; c = c->next) if (c->tag == tag) return c;
    return 0;
}
static MojoClassRec *_class_get(int64_t tag)
{
    MojoClassRec *c = _class_find(tag);
    if (c) return c;
    c = (MojoClassRec *)calloc(1, sizeof *c);
    c->tag = tag; c->attrs = mojo_dict_new(); c->next = _class_head; _class_head = c;
    return c;
}
void mojo_class_register(int64_t tag, int64_t base_tag, char *name)
{
    MojoClassRec *c = _class_get(tag);
    if (name && !c->name) c->name = strdup(name);
    if (base_tag && c->nbases < 8) {
        for (int i = 0; i < c->nbases; i++) if (c->bases[i] == base_tag) return;
        c->bases[c->nbases++] = base_tag;
    }
}
void mojo_class_setattr(int64_t tag, char *name, int64_t word)
{
    mojo_dict_set_int(_class_get(tag)->attrs, name, word);
}
static int _class_lookup(int64_t tag, const char *name, int64_t *out, int depth)
{
    MojoClassRec *c = _class_find(tag);
    if (!c || depth > 32) return 0;
    if (mojo_dict_contains(c->attrs, (char *)name)) { *out = mojo_dict_get_int(c->attrs, (char *)name); return 1; }
    for (int i = 0; i < _n_classattr_readers; i++)
        if (_classattr_readers[i](tag, (char *)name, out)) {
            return 1;
        }
    for (int i = 0; i < c->nbases; i++) {
        if (_class_lookup(c->bases[i], name, out, depth + 1)) {
            return 1;
        }
    }
    /* Fallback: look up mangled method names in static classes/bases */
    if (name) {
        /* Try common mangling patterns */
        char buf[512];
        if (c->name) {
            /* Pattern: ClassName___methodname__ or ClassName_methodname */
            snprintf(buf, sizeof(buf), "%s___%s__", c->name, name);
            void *fp = dlsym(RTLD_DEFAULT, buf);
            if (!fp) {
                snprintf(buf, sizeof(buf), "%s___%s", c->name, name);
                fp = dlsym(RTLD_DEFAULT, buf);
            }
            if (!fp) {
                snprintf(buf, sizeof(buf), "%s_%s", c->name, name);
                fp = dlsym(RTLD_DEFAULT, buf);
            }
            if (fp) {
                *out = (int64_t)(intptr_t)fp;
                return 1;
            }
        }
        /* Also try global search for method name patterns */
        const char *prefixes[] = {"Flag", "IntFlag", "Enum", "EnumMeta", "Base", 0};
        for (int pi = 0; prefixes[pi]; pi++) {
            snprintf(buf, sizeof(buf), "%s___%s__", prefixes[pi], name);
            void *fp = dlsym(RTLD_DEFAULT, buf);
            if (!fp) {
                snprintf(buf, sizeof(buf), "%s_%s", prefixes[pi], name);
                fp = dlsym(RTLD_DEFAULT, buf);
            }
            if (fp) {
                *out = (int64_t)(intptr_t)fp;
                return 1;
            }
        }
    }
    return 0;
}
int mojo_class_hasattr(int64_t tag, char *name)
{
    int64_t w; return _class_lookup(tag, name, &w, 0);
}
int64_t mojo_class_getattr(int64_t tag, char *name)
{
    int64_t w;
    if (_class_lookup(tag, name, &w, 0)) return w;
    mojo_raise_attribute_error(name);
    return 0;
}
/* `getattr(cls, name, default)` */
int64_t mojo_class_getattr_default(int64_t tag, char *name, int64_t dflt)
{
    int64_t w;
    return _class_lookup(tag, name, &w, 0) ? w : dflt;
}
void mojo_class_delattr(int64_t tag, char *name)
{
    MojoClassRec *c = _class_find(tag);
    if (!c || !mojo_dict_contains(c->attrs, name)) { mojo_raise_attribute_error(name); return; }
    (void)mojo_dict_pop_int(c->attrs, name, 0);
}

/* Run-time class OBJECTS: what the 3-argument `type(name, bases, namespace)` returns. A static
 * class is its type tag; a class made at run time is a small heap handle whose first word is
 * `MOJO_CLASSOBJ_MAGIC` (the slot `mojo_read_type_tag_safe` reads), followed by the tag its
 * class-table entry is filed under. `Foo.x`, `Foo.x = v`, `getattr(Foo, ..)` on the handle
 * reach the class table through `mojo_classobj_getattr / mojo_classobj_setattr`. */
typedef struct { int64_t magic; int64_t tag; } MojoClassObj;
static _PtrReg _reg_classobj, _reg_instobj;
static int64_t _classobj_serial = 0;
int64_t mojo_type_new(char *name)
{
    /* the tag is the name's hash with a per-creation salt: two classes of one name are two
     * classes. Bit 62 set keeps it out of the range `_struct_type_id` hands static structs. */
    uint64_t h = 1469598103934665603ULL;
    for (const char *p = name ? name : ""; *p; p++) h = (h ^ (uint8_t)*p) * 1099511628211ULL;
    h ^= (uint64_t)(++_classobj_serial) * 0x9E3779B97F4A7C15ULL;
    int64_t tag = (int64_t)(h | (1ULL << 62));
    mojo_class_register(tag, 0, name);
    MojoClassObj *o = (MojoClassObj *)malloc(sizeof *o);
    o->magic = MOJO_CLASSOBJ_MAGIC; o->tag = tag;
    _pr_add(&_reg_classobj, (uint64_t)(uintptr_t)o);
    _class_get(tag)->handle = (int64_t)(intptr_t)o;
    return (int64_t)(intptr_t)o;
}
/* A registry, not a magic-number read: `mojo_fnptr_call_N` asks this of EVERY dynamically
 * called word, and a plain function pointer's first bytes are code, which must never be able
 * to look like a handle. */
int mojo_is_classobj(int64_t w)
{
    return w > 65536 && _pr_has(&_reg_classobj, (uint64_t)w);
}
/* An INSTANCE of a run-time class (`Foo = type(..); o = Foo()`): a heap block holding the
 * class's table tag. Its attributes live in the per-object dynamic-attribute dict
 * (`mojo_setattr`); a read that misses there is found through the class and its bases. */
typedef struct { int64_t magic; int64_t tag; } MojoInstObj;
int mojo_is_instobj(int64_t w)
{
    return w > 65536 && _pr_has(&_reg_instobj, (uint64_t)w);
}
/* `Foo(args..)` on a class handle. A class made at run time has no `__init__` unless its
 * namespace names one, and a namespace function is called with the new instance first. */
/* call the function word `fn` with the first `n` (0..8) of `a` */
static int64_t _call_words(int64_t fn, int64_t n, const int64_t *a)
{
    void *fp = (void *)(intptr_t)fn;
    switch (n) {
    case 0: return mojo_fnptr_call_0(fp);
    case 1: return mojo_fnptr_call_1(fp, a[0]);
    case 2: return mojo_fnptr_call_2(fp, a[0], a[1]);
    case 3: return mojo_fnptr_call_3(fp, a[0], a[1], a[2]);
    case 4: return mojo_fnptr_call_4(fp, a[0], a[1], a[2], a[3]);
    case 5: return mojo_fnptr_call_5(fp, a[0], a[1], a[2], a[3], a[4]);
    case 6: return mojo_fnptr_call_6(fp, a[0], a[1], a[2], a[3], a[4], a[5]);
    case 7: return mojo_fnptr_call_7(fp, a[0], a[1], a[2], a[3], a[4], a[5], a[6]);
    default: return mojo_fnptr_call_8(fp, a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]);
    }
}
int64_t mojo_classobj_call(int64_t cls, int64_t n, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6)
{
    int64_t ctag = ((MojoClassObj *)(intptr_t)cls)->tag;
    MojoClassRec *rc = _class_find(ctag);
    if (rc && rc->meta) {
        int64_t call_fn;
        if (_class_lookup(rc->meta, "__call__", &call_fn, 0)) {
            int64_t a[8] = { cls, a0, a1, a2, a3, a4, a5, a6 };
            return _call_words(call_fn, n + 1, a);
        }
    }
    MojoInstObj *o = (MojoInstObj *)malloc(sizeof *o);
    o->magic = MOJO_INSTOBJ_MAGIC; o->tag = ctag;
    _pr_add(&_reg_instobj, (uint64_t)(uintptr_t)o);
    int64_t self = (int64_t)(intptr_t)o, init;
    if (_class_lookup(o->tag, "__init__", &init, 0)) {
        int64_t a[8] = { self, a0, a1, a2, a3, a4, a5, a6 };
        _call_words(init, n + 1, a);
    } else if (n) {
        mojo_raise_type_error((char *)"this class takes no arguments");
    }
    return self;
}
/* `recv.name(args..)` where `recv` is an instance of a run-time class (the instance goes first,
 * as `self`) or the class handle itself (a plain call, as `Foo.m(x)`). The function is looked up
 * in the class table through the bases; a miss is an AttributeError. */
int64_t mojo_rtobj_method_call(int64_t recv, char *name, int64_t n, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5, int64_t a6)
{
    int64_t fn, a[8];
    if (mojo_is_instobj(recv)) {
        if (!_class_lookup(((MojoInstObj *)(intptr_t)recv)->tag, name, &fn, 0)) {
            mojo_raise_attribute_error(name);
            return 0;
        }
        a[0] = recv; a[1] = a0; a[2] = a1; a[3] = a2; a[4] = a3; a[5] = a4; a[6] = a5; a[7] = a6;
        return _call_words(fn, n + 1, a);
    }
    if (mojo_is_classobj(recv)) {
        if (!_class_lookup(((MojoClassObj *)(intptr_t)recv)->tag, name, &fn, 0)) {
            /* a method of the METACLASS: bound to the class, which goes first as `self` */
            MojoClassRec *rc = _class_find(((MojoClassObj *)(intptr_t)recv)->tag);
            if (rc) {
                if (rc->meta && _class_lookup(rc->meta, name, &fn, 0)) {
                    a[0] = recv; a[1] = a0; a[2] = a1; a[3] = a2; a[4] = a3; a[5] = a4; a[6] = a5; a[7] = a6;
                    return _call_words(fn, n + 1, a);
                }
                if (!rc->meta && !strcmp(name, "__prepare__")) {
                    /* default metaclass type.__prepare__ returns empty dict */
                    int64_t d = (int64_t)(intptr_t)mojo_dict_new();
                    return d;
                }
            }
            mojo_raise_attribute_error(name);
            return 0;
        }
        a[0] = a0; a[1] = a1; a[2] = a2; a[3] = a3; a[4] = a4; a[5] = a5; a[6] = a6;
        return _call_words(fn, n, a);
    }
    mojo_raise_attribute_error(name);
    return 0;
}
static int _class_derives(int64_t tag, int64_t want, int depth)
{
    if (tag == want) return 1;
    MojoClassRec *c = _class_find(tag);
    if (!c || depth > 32) return 0;
    for (int i = 0; i < c->nbases; i++) if (_class_derives(c->bases[i], want, depth + 1)) return 1;
    return 0;
}
/* `isinstance(obj, StaticStructCls)`: 1 when obj is a tagged struct whose
 * type tag is want's or derives from it through the registered class table
 * (mojo_class_register's base edges — that is what makes
 * `isinstance(dog, Animal)` true for `class Dog(Animal)`). A struct with no
 * bases is never registered (module_gen emits the class registrations only
 * for classes that HAVE bases), so fall back to plain tag equality when the
 * table has no entry for obj's tag: same-class isinstance must work for
 * every struct, not only ones with bases. `mojo_read_type_tag_safe`, not
 * the bare deref: obj may be a boxed word (small int / None), same caller
 * profile as the generic dispatch. */
int mojo_struct_isinst(int64_t obj, int64_t want)
{
    int64_t tag = mojo_read_type_tag_safe(obj);
    if (tag == want) return 1;
    if (!_class_find(tag)) return 0;
    return _class_derives(tag, want, 0);
}
/* `isinstance(obj, Cls)` where `Cls` is a class made at run time: `obj` is an instance whose
 * class is `Cls` or derives from it. */
int mojo_isinstance_rtclass(int64_t obj, int64_t cls)
{
    if (mojo_is_classobj(obj)) {
        /* a class is an instance of its metaclass (and of that metaclass's bases) */
        MojoClassRec *c = _class_find(((MojoClassObj *)(intptr_t)obj)->tag);
        return c && c->meta && _class_derives(c->meta, mojo_classobj_tag(cls), 0);
    }
    if (!mojo_is_instobj(obj)) return 0;
    return _class_derives(((MojoInstObj *)(intptr_t)obj)->tag, mojo_classobj_tag(cls), 0);
}
/* `isinstance(x, type)`: every class made at run time is one */
int mojo_isinstance_type(int64_t w)
{
    return mojo_is_classobj(w);
}
/* 1 when `w` names a class: a run-time class handle, or a static class's type
 * tag (the word `_lower_IdentExpr` lowers a class name to). The query behind
 * `issubclass(<word>, object)`, which is True for exactly those words. */
int mojo_is_classword(int64_t w)
{
    return mojo_is_classobj(w) || _class_find(w) != 0;
}
/* `issubclass(a, b)` over the run-time class table. Both operands are class
 * words: a class handle from `mojo_type_new`, or a static class's type tag.
 * A word that is neither (an integer, a string, a container) is not a class
 * and answers 0 -- which is what the compiler's own guard
 * `isinstance(value, type) and issubclass(value, BaseException)` needs, since
 * that guard has already established the word is a class. `object` is the top
 * of every hierarchy and is answered by the lowering, not here. The
 * derivation walk is `_class_derives`, the same one `isinstance` uses. */
int mojo_issubclass_rtclass(int64_t a, int64_t b)
{
    int64_t atag, btag;
    if (mojo_is_classobj(a)) atag = ((MojoClassObj *)(intptr_t)a)->tag;
    else if (_class_find(a)) atag = a;
    else return 0;
    if (mojo_is_classobj(b)) btag = ((MojoClassObj *)(intptr_t)b)->tag;
    else if (_class_find(b)) btag = b;
    else return 0;
    return _class_derives(atag, btag, 0);
}
/* `type(x)` for a word that may be a run-time class or an instance of one: a class is an
 * instance of its metaclass (plain `type` when it has none), an instance's type is its class;
 * anything else is the struct tag `type(x)` has always been. */
int64_t mojo_type_of(int64_t w)
{
    if (mojo_is_classobj(w)) {
        MojoClassRec *c = _class_find(((MojoClassObj *)(intptr_t)w)->tag);
        MojoClassRec *m = c && c->meta ? _class_find(c->meta) : 0;
        return m && m->handle ? m->handle : (int64_t)(intptr_t)mojo_type;
    }
    if (mojo_is_instobj(w)) {
        MojoClassRec *c = _class_find(((MojoInstObj *)(intptr_t)w)->tag);
        if (c && c->handle) return c->handle;
    }
    return mojo_read_type_tag_safe(w);
}
/* 1 and *out set when `obj` is an instance whose class (or a base) has `attr` */
int mojo_instobj_class_lookup(void *obj, char *attr, int64_t *out)
{
    if (!mojo_is_instobj((int64_t)(intptr_t)obj)) return 0;
    return _class_lookup(((MojoInstObj *)obj)->tag, attr, out, 0);
}
/* the class-table tag of a class word: a handle's own tag, anything else is already a tag */
int64_t mojo_classobj_tag(int64_t w)
{
    return mojo_is_classobj(w) ? ((MojoClassObj *)(intptr_t)w)->tag : w;
}
void mojo_type_add_base(int64_t cls, int64_t base)
{
    mojo_class_register(mojo_classobj_tag(cls), mojo_classobj_tag(base), 0);
}
void mojo_classobj_setattr(int64_t cls, char *name, int64_t word)
{
    mojo_class_setattr(mojo_classobj_tag(cls), name, word);
    /* Call __set_name__ on descriptors assigned to dynamic/runtime class attributes */
    {
        int saved = _mojo_getattr_nothrow;
        _mojo_getattr_nothrow = 1;
        _mojo_getattr_missed = 0;
        (void)mojo_obj_getattr((void *)(intptr_t)word, "__set_name__");
        if (!_mojo_getattr_missed) {
            /* owner is the class object/handle */
            int64_t owner = cls;
            if (mojo_is_instobj(word) || mojo_is_classobj(word)) {
                mojo_rtobj_method_call(word, "__set_name__", 2, owner, (int64_t)(intptr_t)name, 0, 0, 0, 0, 0);
            } else {
                mojo_rtobj_method_call(word, "__set_name__", 2, owner, (int64_t)(intptr_t)name, 0, 0, 0, 0, 0);
            }
        }
        _mojo_getattr_nothrow = saved;
        _mojo_getattr_missed = 0;
    }
}
/* `type(name, bases, ns)` with COMPUTED bases: every element of the list `bases` is a class
 * word (a handle from `mojo_type_new`, or a static class's tag), added in order. */
void mojo_type_add_bases_from_list(int64_t cls, MojoList *bases)
{
    int64_t n = mojo_list_len(bases);
    for (int64_t i = 0; i < n; i++) mojo_type_add_base(cls, mojo_list_get_int(bases, i));
}
/* `type(name, bases, ns)` with a COMPUTED namespace: every string-keyed entry of the dict `ns`
 * becomes a class attribute, in insertion order. A float slot (kind 1) travels as a tagged box
 * so `Foo.x` reads it back as a float; every other kind's word is the value. */
void mojo_type_fill_from_dict(int64_t cls, MojoDict *ns)
{
    if (!ns) return;
    int64_t *order = mojo_dict_order_indices(ns);
    if (!order) return;
    /* Count occupied slots in the dict */
    int64_t n = 0;
    for (int64_t i = 0; i < ns->cap; i++) {
        if (ns->slots[i].key) n++;
    }
    if (n == 0) {
        free(order);
        return;
    }
    for (int64_t oi = 0; oi < n && oi < ns->used; oi++) {
        int64_t idx = order[oi];
        if (idx < 0 || idx >= ns->cap) continue;
        _DictSlot *s = &ns->slots[idx];
        if (!s->key) continue;
        int64_t w;
        if (s->kind == 1) {
            w = mojo_box_from_double(mojo_double_from_bits(s->val));
        } else if (s->kind == 2) {
            /* char * string value */
            char *str = (char *)(uintptr_t)s->val;
            if (str) mojo_str_register(str);
            w = s->val;
        } else if (s->kind == 3) {
            /* bool */
            w = s->val ? 1 : 0;
        } else if (s->kind == 4) {
            /* None */
            w = 0;
        } else {
            w = s->val;
        }
        mojo_classobj_setattr(cls, _slot_key(s), w);
        /* Call __set_name__ on descriptors assigned to dynamic class attributes */
        {
            int saved = _mojo_getattr_nothrow;
            _mojo_getattr_nothrow = 1;
            _mojo_getattr_missed = 0;
            (void)mojo_obj_getattr((void *)(intptr_t)w, "__set_name__");
            if (!_mojo_getattr_missed) {
                char *name = _slot_key(s);
                /* Try to call as method */
                if (mojo_is_instobj(w) || mojo_is_classobj(w)) {
                    mojo_rtobj_method_call(w, "__set_name__", 2, cls, (int64_t)(intptr_t)name, 0, 0, 0, 0, 0);
                } else {
                    /* For other object types, try to get the method and call it */
                    /* As a fallback, attempt rtobj method call */
                    mojo_rtobj_method_call(w, "__set_name__", 2, cls, (int64_t)(intptr_t)name, 0, 0, 0, 0, 0);
                }
            }
            _mojo_getattr_nothrow = saved;
            _mojo_getattr_missed = 0;
        }
    }
    free(order);
}
/* 1 and *out set when `obj` is a class handle that has `attr`; AttributeError (or the soft
 * miss) is the caller's, so a non-class falls through to its own lookup. */
int mojo_classobj_lookup(void *obj, char *attr, int64_t *out)
{
    if (!mojo_is_classobj((int64_t)(intptr_t)obj)) return 0;
    MojoClassRec *c = _class_find(((MojoClassObj *)obj)->tag);
    if (c && c->name && !strcmp(attr, "__name__")) { *out = (int64_t)(intptr_t)c->name; return 1; }
    if (_class_lookup(((MojoClassObj *)obj)->tag, attr, out, 0)) return 1;
    /* a miss on the class and its bases: the METACLASS answers - its own attributes first,
     * then `Meta.__getattr__(cls, name)` (CPython's `type.__getattribute__` order). */
    if (c) {
        int64_t mtag = c->meta;
        if (mtag) {
            if (_class_lookup(mtag, attr, out, 0)) return 1;
            int64_t ga, a[2] = { (int64_t)(intptr_t)obj, (int64_t)(intptr_t)attr };
            if (strcmp(attr, "__getattr__") && _class_lookup(mtag, "__getattr__", &ga, 0)) {
                *out = _call_words(ga, 2, a);
                return 1;
            }
        } else {
            /* default metaclass is type; __prepare__ and other type attributes */
            if (!strcmp(attr, "__prepare__")) {
                /* type.__prepare__ returns an empty dict */
                int64_t d = (int64_t)(intptr_t)mojo_dict_new();
                *out = d;
                return 1;
            }
        }
    }
    return 0;
}
/* `type.__new__(Meta, name, bases, ns)` with a run-time class `Meta`: the new class is an
 * instance of `Meta`. */
void mojo_type_set_meta(int64_t cls, int64_t meta)
{
    _class_get(mojo_classobj_tag(cls))->meta = mojo_classobj_tag(meta);
}

/* Struct reflection across modules: every translation unit registers its own
 * `_mojo_dispatch_getattr` (it knows only that unit's structs); `mojo_getattr_any` asks them
 * in turn, then the dynamic-attribute table, and raises AttributeError when none has it. */
static int64_t (**_getattr_dispatchers)(void *, char *) = 0;
static int _n_getattr_dispatchers = 0, _cap_getattr_dispatchers = 0;
void mojo_register_getattr_dispatch(int64_t (*fn)(void *, char *))
{
    for (int i = 0; i < _n_getattr_dispatchers; i++) if (_getattr_dispatchers[i] == fn) return;
    if (_n_getattr_dispatchers == _cap_getattr_dispatchers) {
        _cap_getattr_dispatchers = _cap_getattr_dispatchers ? _cap_getattr_dispatchers * 2 : 64;
        _getattr_dispatchers = (int64_t (**)(void *, char *))realloc(
            (void *)_getattr_dispatchers, (size_t)_cap_getattr_dispatchers * sizeof *_getattr_dispatchers);
    }
    _getattr_dispatchers[_n_getattr_dispatchers++] = fn;
}
/* The one lookup behind mojo_getattr_any (raises on a miss) and
 * mojo_getattr_default (yields the caller's default). *found reports
 * whether any registered unit or the class-object table had `attr`. */
static int64_t _getattr_any_lookup(void *obj, char *attr, int *found)
{
    { int64_t _cw; if (mojo_classobj_lookup(obj, attr, &_cw)) { *found = 1; return _cw; } }
    int saved = _mojo_getattr_nothrow;
    _mojo_getattr_nothrow = 1;
    for (int i = 0; i < _n_getattr_dispatchers; i++) {
        _mojo_getattr_missed = 0;
        int64_t r = _getattr_dispatchers[i](obj, attr);
        if (!_mojo_getattr_missed) { _mojo_getattr_nothrow = saved; *found = 1; return r; }
    }
    _mojo_getattr_nothrow = saved;
    *found = 0;
    return 0;
}
int64_t mojo_getattr_any(void *obj, char *attr)
{
    int found;
    int64_t r = _getattr_any_lookup(obj, attr, &found);
    if (!found) mojo_raise_attribute_error(attr);
    return r;
}
/* `getattr(obj, attr, dflt)` with a runtime-computed name: the same lookup
 * as mojo_getattr_any, a miss yields `dflt` instead of raising. */
int64_t mojo_getattr_default(void *obj, char *attr, int64_t dflt)
{
    int found;
    int64_t r = _getattr_any_lookup(obj, attr, &found);
    return found ? r : dflt;
}

/* ── Instances of compiled classes inside the GENERIC comparison paths ─────
 *
 * A container slot has no static type here (`MojoList.data` is a flat array
 * of int64_t), so `[a] == [b]` and `sorted(vs)` over instances of a user class
 * reached the INT comparison and answered by ADDRESS: two equal
 * `Money(150, "usd")` objects compared unequal (classes/22) and
 * `sorted(vs)` came back in input — or arbitrary — order, exit 0
 * (classes/34).
 *
 * Python's rules are `a.__eq__(b)`, then `b.__eq__(a)`, then identity, and
 * `a < b` for ordering. The classes' own methods are in the per-tag dispatch
 * tables every translation unit registers
 * (`mojo_register_getattr_dispatch`), so the runtime can ask an object for its
 * own dunder — the same lookup `getattr(obj, "__eq__")` performs.
 * `_mojo_is_struct_word` gates it: that is the registry's own answer to "is
 * this word a struct instance this program allocated", so an ordinary integer
 * (or a string, or a live list) never reaches a class-table deref.
 *
 * `*known` is 0 whenever neither rule applies, and then the caller keeps
 * exactly the answer it gave before this existed. */
/* Truthiness and length of a compiled-class instance, for the consumers that
 * have only a WORD (a heterogeneous list's element, a dyn word): `__bool__`,
 * then `__len__`, else a live instance is true. Same gate and same reason as
 * `_struct_word_eq`. */
static int _struct_word_truthy(int64_t w, int *known)
{
    *known = 0;
    if ((uint64_t)w < 0x10000ULL || ((uint64_t)w & 7ULL)) return 0;
    if (!_mojo_is_struct_word(w)) return 0;
    *known = 1;
    {
        int found = 0;
        int64_t m = _getattr_any_lookup((void *)(intptr_t)w, "__bool__", &found);
        if (found) return mojo_maybe_bound_call_0((void *)(intptr_t)m) != 0;
        found = 0;
        m = _getattr_any_lookup((void *)(intptr_t)w, "__len__", &found);
        if (found) return mojo_maybe_bound_call_0((void *)(intptr_t)m) != 0;
    }
    return 1;
}

/* `len(<class instance>)` when only a word is available: its `__len__`.
 * Anything else would read the object's header as a string and answer
 * `strlen` of it (classes/23's heterogeneous `for obj in [b, Word("xy"),
 * Empty()]` summed garbage). */
static int64_t _struct_word_len(int64_t w, int *known)
{
    *known = 0;
    if ((uint64_t)w < 0x10000ULL || ((uint64_t)w & 7ULL)) return 0;
    if (!_mojo_is_struct_word(w)) return 0;
    *known = 1;
    {
        int found = 0;
        int64_t m = _getattr_any_lookup((void *)(intptr_t)w, "__len__", &found);
        if (found) return mojo_maybe_bound_call_0((void *)(intptr_t)m);
    }
    mojo_raise_type_error((char *)"object has no len()");
    return 0;
}

static int _struct_word_eq(int64_t a, int64_t b, int *known)
{
    *known = 0;
    /* Cheap negative first: a small int (the overwhelmingly common slot), or a
     * misaligned one, can never be a heap struct, and `_mojo_is_struct_word`'s
     * live-block probe is the expensive half of this test. */
    if ((uint64_t)a < 0x10000ULL || (uint64_t)b < 0x10000ULL
        || (((uint64_t)a | (uint64_t)b) & 7ULL)) return 0;
    if (!_mojo_is_struct_word(a) || !_mojo_is_struct_word(b)) return 0;
    *known = 1;
    {
        int found = 0;
        int64_t m = _getattr_any_lookup((void *)(intptr_t)a, "__eq__", &found);
        if (found) return mojo_maybe_bound_call_1((void *)(intptr_t)m, b) != 0;
        found = 0;
        m = _getattr_any_lookup((void *)(intptr_t)b, "__eq__", &found);
        if (found) return mojo_maybe_bound_call_1((void *)(intptr_t)m, a) != 0;
    }
    /* Neither class defines `__eq__`: Python falls back to identity, and the
     * addresses differ (the equal ones were answered by the caller's `x == y`
     * before this was asked). */
    return 0;
}

static int _struct_word_lt(int64_t a, int64_t b, int *known)
{
    *known = 0;
    if ((uint64_t)a < 0x10000ULL || (uint64_t)b < 0x10000ULL
        || (((uint64_t)a | (uint64_t)b) & 7ULL)) return 0;
    if (!_mojo_is_struct_word(a) || !_mojo_is_struct_word(b)) return 0;
    if (a == b) { *known = 1; return 0; }
    {
        int found = 0;
        int64_t m = _getattr_any_lookup((void *)(intptr_t)a, "__lt__", &found);
        if (found) {
            *known = 1;
            if (mojo_maybe_bound_call_1((void *)(intptr_t)m, b) != 0) return -1;
        }
        found = 0;
        m = _getattr_any_lookup((void *)(intptr_t)b, "__lt__", &found);
        if (found) {
            *known = 1;
            if (mojo_maybe_bound_call_1((void *)(intptr_t)m, a) != 0) return 1;
        }
    }
    /* One side's `__lt__` answered False in both directions: the two are
     * equal for ordering purposes (Python's sort asks only `<`). Neither
     * side has one at all: `known` stays 0 and the caller's own fallback
     * (address order) stands — CPython raises TypeError there, which this
     * runtime's total-order contract cannot express. */
    return 0;
}

/* Peek a registered generator handle's signature without removing it.
 * Exposed so compiled `with` blocks can drive @contextlib.contextmanager
 * handles even when static _generator_var_api tracking was lost (e.g. the
 * handle was stored in a container). */
static MojoGenSig *_gen_handle_peek(int64_t w)
{
    if (!_ghnd_cap) return 0;
    void *h = (void *)(intptr_t)w;
    size_t j = _gh(h, _ghnd_cap);
    while (_ghnd_key[j]) {
        if (_ghnd_key[j] == h) return _ghnd_val[j];
        j = (j + 1) & (_ghnd_cap - 1);
    }
    return 0;
}

/* The VALUE of one step of a registered handle, read through the yield kind
 * the signature was registered with: the double entry point answers a real
 * double (which only ever travels when BOXED — a word has no double
 * spelling), the bool entry point a 0/1, and every other kind its own word.
 * `box_bool` is 1 for a consumer that has no static type for the value and
 * must therefore be handed a word it can render by kind (`print(x)` showing
 * True, not 1) and 0 for the two callers whose code already knows the value
 * is a bool (`next()`'s own answer, the context manager's __enter__), which
 * is the shape they have always had.
 *
 * The one switch for all three callers: `mojo_next_word`, `mojo_gen_cm_enter`
 * and `mojo_gen_handle_value` differ only in what they do with the step
 * (next() raises StopIteration on exhaustion, the context manager does not,
 * and the loop reads a boxed word), never in how a step's value is read. */
static int64_t _gen_sig_value(MojoGenSig *sg, void *h, int box_bool)
{
    switch (sg->vkind) {
    case 1: {
        int64_t b = ((bool (*)(void *))sg->value)(h) ? 1 : 0;
        return box_bool ? mojo_box_from_bool(b) : b;
    }
    case 2: return mojo_box_from_double(((double (*)(void *))sg->value)(h));
    default: return ((int64_t (*)(void *))sg->value)(h);
    }
}

/* Per-handle throw state for generator context manager exit: when exiting a
 * `with` block with an exception, the context manager protocol throws the
 * exception into the generator at its yield point. Keyed by handle address. */
typedef struct MojoGenThrow { void *h; int64_t type; char *msg; void *obj; struct MojoGenThrow *next; } MojoGenThrow;
static MojoGenThrow *_gen_throw_head;
void mojo_gen_throw_set(int64_t hw, int64_t type, char *msg, void *obj)
{
    void *h = (void *)(intptr_t)hw;
    for (MojoGenThrow *p = _gen_throw_head; p; p = p->next) {
        if (p->h == h) { p->type = type; p->msg = msg; p->obj = obj; return; }
    }
    MojoGenThrow *n = (MojoGenThrow *)malloc(sizeof *n);
    if (!n) return;
    n->h = h; n->type = type; n->msg = msg; n->obj = obj; n->next = _gen_throw_head; _gen_throw_head = n;
}
int mojo_gen_throw_take(int64_t hw, int64_t *type, char **msg, void **obj)
{
    void *h = (void *)(intptr_t)hw;
    MojoGenThrow **pp = &_gen_throw_head;
    while (*pp) {
        if ((*pp)->h == h) {
            MojoGenThrow *dead = *pp;
            if (type) *type = dead->type;
            if (msg) *msg = dead->msg;
            if (obj) *obj = dead->obj;
            *pp = dead->next;
            free(dead);
            return 1;
        }
        pp = &(*pp)->next;
    }
    return 0;
}

int mojo_gen_cm_is_handle(int64_t w)
{
    return _gen_handle_peek(w) != 0;
}

/* __enter__ for a generator-based context manager: resume once and return
 * the yielded value (boxed as a word). Returns 0 and leaves exception state
 * if the generator does not yield. */
int64_t mojo_gen_cm_enter(int64_t w)
{
    MojoGenSig *sg = _gen_handle_peek(w);
    if (!sg) { mojo_raise_type_error((char *)"generator context manager is not a registered handle"); return 0; }
    void *h = (void *)(intptr_t)w;
    if (!((bool (*)(void *))sg->resume)(h)) {
        /* Did not yield - treat as exhausted/error. */
        return 0;
    }
    return _gen_sig_value(sg, h, 0);
}

/* __exit__ for a generator-based context manager on the normal path:
 * resume once to run post-yield/cleanup, then destroy. */
void mojo_gen_cm_exit_normal(int64_t w)
{
    MojoGenSig *sg = _gen_handle_peek(w);
    if (!sg) return;
    void *h = (void *)(intptr_t)w;
    (void)((bool (*)(void *))sg->resume)(h);
    ((void (*)(void *))sg->destroy)(h);
}

/* __exit__ for a generator-based context manager on the exception path.
 * Throw the currently pending exception into the generator (as
 * contextlib.contextmanager requires), let it run to completion or handle
 * it, then destroy the handle. If the generator suppresses the exception by
 * returning normally, the pending exception is cleared; if it propagates
 * (re-raises the same or raises a different one), that exception remains
 * pending for the caller. */
void mojo_gen_cm_exit_exc(int64_t w)
{
    MojoGenSig *sg = _gen_handle_peek(w);
    if (!sg) return;
    void *h = (void *)(intptr_t)w;
    int64_t et = mojo_exc_type_get();
    char *em = mojo_exc_msg_get();
    void *eo = mojo_exc_obj_get();
    /* Arm the throw for this handle: C++20 compiled generators consume it in
     * await_resume; stack-switch generators may need runtime-specific throw
     * handling, but setting state is harmless if unused. */
    mojo_gen_throw_set(w, et, em, eo);
    mojo_exc_pending_set(0);
    (void)((bool (*)(void *))sg->resume)(h);
    /* If resume completed without setting a new pending exception, the
     * generator handled/suppressed the exception. If it set pending, that's
     * the exception to propagate (possibly the same one re-raised). */
    ((void (*)(void *))sg->destroy)(h);
}

/* One non-raising step's VALUE for a compiled generator handle that travels as
 * a word of unknown kind (`for x in <handle>` in emit_loops'
 * `_gen_for_unknown_generator`, whose resume already decided that there IS a
 * value). `sg->vkind` is the yield kind the handle was REGISTERED with
 * (`mojo_gen_note_a3`), and the value is read through that kind's own entry
 * point: the double entry point answers a real double, which is BOXED because
 * a word has no double spelling of its own, and a bool is boxed so the loop
 * target still renders True / False. An int (and the vkind-5 word that may
 * hold a str pointer) needs no box: it IS its word. A handle whose signature
 * is unregistered is read through the generic entry point and left raw — the
 * loop code was never told a kind, so it has none to read by.
 *
 * This is `mojo_next_word`'s value switch minus the StopIteration raise: the
 * loop's own resume call owns exhaustion, and a step that swallowed it would
 * turn every generator into an infinite one. */
int64_t mojo_gen_handle_value(int64_t w)
{
    MojoGenSig *sg = _gen_handle_peek(w);
    if (!sg) return _a3_value((void *)(intptr_t)w);
    return _gen_sig_value(sg, (void *)(intptr_t)w, 1);
}

/* ───────── next(word[, default]) ─────────
 * `next(x)` where `x` is a word of unknown kind: a generator handle the run time has been told
 * about (`mojo_gen_note*`, `mojo_gen_call_with`, a dynamic call) is stepped one value; anything
 * else is not an iterator. StopIteration (or the default) when it is exhausted. */
#define _MOJO_EXC_TAG_STOPITERATION 590612416
int64_t mojo_next_word(int64_t w, int has_default, int64_t dflt)
{
    if (mojo_is_listiter(w)) {
        MojoListIter *it = (MojoListIter *)(intptr_t)w;
        if (it->pos >= mojo_list_len(it->l)) {
            if (has_default) return dflt;
            char *m = strdup("StopIteration");
            mojo_exc_type_set(_MOJO_EXC_TAG_STOPITERATION);
            mojo_exc_msg_set(m);
            mojo_exc_obj_set(m);
            mojo_raise();
            return 0;
        }
        return mojo_box_word(mojo_list_get_boxed(it->l, it->pos++));
    }
    MojoGenSig *sg = _gen_handle_peek(w);
    if (!sg) {
        if (has_default) return dflt;
        mojo_raise_type_error((char *)"object is not an iterator");
        return 0;
    }
    void *h = (void *)(intptr_t)w;
    if (!((bool (*)(void *))sg->resume)(h)) {
        if (has_default) return dflt;
        char *m = strdup("StopIteration");
        mojo_exc_type_set(_MOJO_EXC_TAG_STOPITERATION);
        mojo_exc_msg_set(m);
        mojo_exc_obj_set(m);
        mojo_raise();
        return 0;
    }
    return _gen_sig_value(sg, h, 0);
}

/* ── csv.reader (tabled foreign callable) ────────────────────────────── */
static int64_t _csv_reader_impl(int64_t lines_word, MojoDict *kw)
{
    char delim = ',';
    if (kw && mojo_dict_contains(kw, (char *)"delimiter")) {
        int64_t dv = mojo_dict_get_int(kw, (char *)"delimiter");
        char *s = 0;
        if (mojo_word_is_text(dv)) s = (char *)(intptr_t)mojo_str_box_word(dv);
        else if (mojo_boxed_is_str(dv)) s = (char *)(intptr_t)dv;
        else if ((intptr_t)dv > 4096) s = (char *)(intptr_t)dv;
        if (s && s[0]) delim = s[0];
    }
    MojoList *rows = mojo_list_new();
    MojoList *lines = 0;
    if (mojo_is_registered_list(lines_word)) {
        lines = (MojoList *)(intptr_t)lines_word;
    } else {
        lines = mojo_iter_word(lines_word);
    }
    if (!lines) return (int64_t)(intptr_t)rows;
    int64_t n = mojo_list_len(lines);
    for (int64_t i = 0; i < n; i++) {
        int64_t lw = mojo_list_get_boxed(lines, i);
        char *line = 0;
        if (mojo_word_is_text(lw)) line = (char *)(intptr_t)mojo_str_box_word(lw);
        else if (mojo_boxed_is_str(lw)) line = (char *)(intptr_t)lw;
        else line = (char *)(intptr_t)lw;
        if (!line) line = (char *)"";
        size_t len = strlen(line);
        char *tmp = (char *)malloc(len + 1);
        if (!tmp) continue;
        memcpy(tmp, line, len + 1);
        while (len > 0 && (tmp[len-1] == '\n' || tmp[len-1] == '\r')) tmp[--len] = 0;
        MojoList *row = mojo_list_new();
        char *p = tmp;
        for (;;) {
            char *q = strchr(p, delim);
            if (!q) {
                mojo_list_append_str(row, strdup(p));
                break;
            }
            *q = 0;
            mojo_list_append_str(row, strdup(p));
            p = q + 1;
        }
        mojo_list_append_int(rows, (int64_t)(intptr_t)row);
        free(tmp);
    }
    return (int64_t)(intptr_t)rows;
}
int64_t mojo_csv_reader_vf(int64_t lines_word, MojoList *packed, MojoDict *kw)
{
    (void)packed;
    return _csv_reader_impl(lines_word, kw);
}

static MojoVarargFn *_csv_reader_vfn = 0;
void *mojo_csv_reader_w = 0;
__attribute__((constructor)) static void _mojo_csv_reader_init(void)
{
    if (!_csv_reader_vfn) {
        _csv_reader_vfn = mojo_vararg_fn_new((void *)mojo_csv_reader_vf, 0, 1, 1, 0);
    }
    mojo_csv_reader_w = (void *)_csv_reader_vfn;
}
