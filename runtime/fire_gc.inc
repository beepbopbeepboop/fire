/* fire_gc.inc -- the conservative mark-sweep collector (on by default; -DMOJO_NO_GC removes it).
   Included once, by fire_runtime.c, after fire_alloc_census.h has redirected
   malloc/calloc/realloc/free to the mojo_gc_* wrappers defined here.

   Why it exists: the self-hosted compiler (stage2/mojo, a compile of the
   compiler's own Python source) never frees. Every list, dict, set and string a
   compiler pass builds and drops stays resident, so `--dump-full fire.py` needs
   a few hundred GB for ~10 GB of live data (bugs/hard/GIR_selfhost_compiled_
   output_diverges.md, Status 2026-12-08c). Per-site fixes move that by single
   digits; reclaiming the unreachable set is the fix that scales.

   Shape (the smallest sound one, chosen over a runtime-owned heap):

   - libc malloc stays the allocator. Every block that went through a redirected
     call is recorded in one side table keyed by its address (the census's
     table, with the size and two flag bits). Blocks libc handed out through some
     other door (fopen, getline, a library) are not in the table: they are never
     freed here and never scanned, exactly as before.
   - Conservative: a block is live iff some word in a root, or in a live
     scannable block, equals its start address. No type information is needed,
     which matters because this runtime's values are untyped `int64_t` words that
     may be a pointer or an integer. A false retention (an integer that happens
     to equal a block address) only keeps garbage; it can never free live data.
   - Roots: the machine stack from the collecting frame to the stack base, the
     registers (setjmp + __builtin_unwind_init), the __DATA segments of every
     non-system image, and registered ranges (coroutine stacks).
   - Interior pointers keep their block alive (the runtime stores `block + 8`
     for the per-slot kinds buffer, among others): a word in the heap's address
     range that is not a block start is resolved through an address-sorted copy
     of the table. The stress mode below (MOJO_GC_STRESS) is how to find a
     reference form this still misses (a pointer past the end, or hidden).
   - On by default (decision 2026-12-08: take the quality hit, refine fast);
     MOJO_GC=0 in the environment turns collection off, -DMOJO_NO_GC removes the
     redirect from a build.
   - Collection runs inside an allocation (the only point it can be triggered
     from without the program's cooperation), when the bytes allocated since the
     last collection reach the threshold, which then tracks the live size so the
     heap at most doubles between collections.

   Environment:
     MOJO_GC=0            disable collection (it is on by default)
     MOJO_GC_MB=n         first threshold in MB (default 256); afterwards
                          max(n, MOJO_GC_FACTOR x live bytes after the last collection)
     MOJO_GC_FACTOR=n     that multiplier (default 2): a bigger heap, fewer collections
     MOJO_GC_STRESS=n     collect on every n-th allocation (test mode)
     MOJO_GC_STATS=1      one stderr line per collection and one at exit
     MOJO_GC_SITES=n      after each collection, the n allocation call chains holding the most live bytes
     MOJO_GC_POISON=1     fill every dead block with 0xDD and never free it: a block the program still
                          uses then faults (or misbehaves) at its first use, with the user's backtrace */

#ifdef MOJO_GC

#include <time.h>
#include <pthread.h>
#include <string.h>
#include <dlfcn.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#include <mach-o/getsect.h>
#endif

/* ── the block table ──────────────────────────────────────────────────── */

typedef struct { uintptr_t ptr; uint64_t meta; } _GcEnt;

#define _GC_SIZE_MASK  ((1ull << 48) - 1)
#define _GC_F_MARK     (1ull << 62)
#define _GC_F_NOSCAN   (1ull << 61)

static _GcEnt   *_gc_tab;
static size_t    _gc_cap;            /* power of two, or 0 */
static size_t    _gc_n;
static int       _gc_shift;
static uintptr_t _gc_lo = ~(uintptr_t)0, _gc_hi;

static int       _gc_state;          /* 0 uninitialised, 1 enabled, 2 disabled */
static int       _gc_in_gc;
static int       _gc_stats;
static int       _gc_zero = 1;    /* MOJO_GC_ZERO=0 turns off the zero-fill of malloc'd blocks */
static int       _gc_poison;      /* MOJO_GC_POISON=1: fill dead blocks with 0xDD and keep them (a use-after-free then faults at its first use) */
static int       _gc_debug;       /* MOJO_GC_DEBUG=1: list every block a collection frees */
static uint64_t  _gc_stress, _gc_count;
static uint64_t  _gc_since, _gc_threshold, _gc_min_threshold;
static unsigned  _gc_factor = 2;  /* MOJO_GC_FACTOR=n: collect again after n x the live bytes are allocated */
static uint64_t  _gc_live_bytes;
static uint64_t  _gc_nmarked;      /* blocks marked in the current collection (the weak-table fixpoint reads it) */
static uint64_t  _gc_ncollect, _gc_freed_objs, _gc_freed_bytes;
static double    _gc_secs;

typedef struct { uintptr_t lo, hi; } _GcRoot;
static _GcRoot  *_gc_roots;
static size_t    _gc_nroots, _gc_caproots;

static inline size_t _gc_home(uintptr_t p) {
    return (size_t)(_addr_hash((uint64_t)(p >> 4)) >> _gc_shift);
}

static void _gc_tab_alloc(size_t cap) {
    _gc_tab = (_GcEnt *)(calloc)(cap, sizeof(_GcEnt));
    if (!_gc_tab) { fprintf(stderr, "mojo gc: out of memory for the block table\n"); abort(); }
    _gc_cap = cap;
    _gc_shift = 64;
    for (size_t c = cap; c > 1; c >>= 1) _gc_shift--;
}

static void _gc_put_raw(_GcEnt *tab, size_t cap, uintptr_t p, uint64_t meta) {
    size_t mask = cap - 1, i = _gc_home(p);
    while (tab[i].ptr) i = (i + 1) & mask;
    tab[i].ptr = p;
    tab[i].meta = meta;
}

static void _gc_grow(void) {
    _GcEnt *old = _gc_tab;
    size_t ocap = _gc_cap;
    _gc_tab_alloc(ocap ? ocap * 2 : (1u << 16));
    for (size_t j = 0; j < ocap; j++)
        if (old[j].ptr) _gc_put_raw(_gc_tab, _gc_cap, old[j].ptr, old[j].meta);
    (free)(old);
}

/* MOJO_GC_SITES=n: after every collection, the n allocation call chains holding the most live bytes. Each block
 * is tagged with its chain's number in the unused bits of its table word; off, this costs one test. */
#define _GC_SITE_SHIFT 48
#define _GC_SITE_MASK  (0x1FFFull << _GC_SITE_SHIFT)
#define _GC_NSITES     8191          /* 0 is "not recorded" */
#define _GC_SITE_DEPTH 4
typedef struct { uintptr_t ra[_GC_SITE_DEPTH]; uint64_t objs, bytes; } _GcSite;
static _GcSite *_gc_sites;           /* NULL unless MOJO_GC_SITES is set */
static int      _gc_nshow;

/* The function holding return address `ra`, and whether it is one of the runtime's container or string
 * helpers, which say nothing about who wanted the memory. Remembered, as `dladdr` is slow. */
typedef struct { uintptr_t ra, fn; int helper; } _GcRa;
#define _GC_NRA 16384
static _GcRa _gc_ra[_GC_NRA];

static _GcRa *_gc_ra_info(uintptr_t ra) {
    static const char *const helpers[] = {
        "_gc_", "mojo_gc_", "_list_", "mojo_list_", "_dict_", "mojo_dict_", "_set_", "mojo_set_",
        "_slot_", "_str_", "mojo_str_", "mojo_cstr_", "string_", "_kinds_", "int_join",
    };
    _GcRa *e = &_gc_ra[(ra >> 2) % _GC_NRA];
    if (e->ra == ra) return e;
    Dl_info di;
    int named = dladdr((void *)ra, &di) && di.dli_sname;
    e->ra = ra;
    e->fn = named ? (uintptr_t)di.dli_saddr : ra;
    e->helper = 0;
    for (size_t k = 0; named && k < sizeof helpers / sizeof *helpers; k++)
        if (!strncmp(di.dli_sname, helpers[k], strlen(helpers[k]))) e->helper = 1;
    return e;
}

/* A site is the outermost helper called (which operation) and the three nearest functions above it. */
static uint64_t _gc_site_of_caller(void) {
    uintptr_t ra[_GC_SITE_DEPTH] = {0};
    void **fp = (void **)__builtin_frame_address(0);
    int n = 1;
    for (int d = 0; d < 64 && fp && n < _GC_SITE_DEPTH; d++) {
        void **up = (void **)fp[0];
        _GcRa *e = _gc_ra_info((uintptr_t)fp[1]);
        if (e->helper && n == 1) ra[0] = e->fn;
        else if (ra[n - 1] != e->fn) ra[n++] = e->fn;       /* recursion counts once */
        if (up <= fp) break;         /* the chain only ever climbs the stack */
        fp = up;
    }
    if (!ra[0]) ra[0] = ra[1];
    uint64_t h = 1469598103934665603ull;
    for (int d = 0; d < _GC_SITE_DEPTH; d++) h = (h ^ ra[d]) * 1099511628211ull;
    for (size_t k = 0, i = h % _GC_NSITES; k < 64; k++, i = (i + 1) % _GC_NSITES) {
        _GcSite *s = &_gc_sites[i + 1];
        if (!s->ra[0]) memcpy(s->ra, ra, sizeof ra);
        if (!memcmp(s->ra, ra, sizeof ra)) return (uint64_t)(i + 1);
    }
    return 0;
}

static void _gc_report_sites(void) {
    uint64_t other_objs = _gc_sites[0].objs, other_bytes = _gc_sites[0].bytes;
    for (int shown = 0; shown < _gc_nshow; shown++) {
        int best = 0;
        for (int i = 1; i <= _GC_NSITES; i++)
            if (_gc_sites[i].bytes > (best ? _gc_sites[best].bytes : 0)) best = i;
        if (!best) break;
        _GcSite *s = &_gc_sites[best];
        fprintf(stderr, "mojo-gc site %.1f MB %llu objs:", (double)s->bytes / 1048576.0, (unsigned long long)s->objs);
        for (int d = 0; d < _GC_SITE_DEPTH && s->ra[d]; d++) {
            Dl_info di;
            if (dladdr((void *)(s->ra[d] + 4), &di) && di.dli_sname) fprintf(stderr, " %s", di.dli_sname);
            else fprintf(stderr, " %p", (void *)s->ra[d]);
        }
        fputc('\n', stderr);
        s->bytes = 0;
    }
    if (other_objs)
        fprintf(stderr, "mojo-gc site unrecorded %.1f MB %llu objs\n", (double)other_bytes / 1048576.0,
                (unsigned long long)other_objs);
    for (int i = 0; i <= _GC_NSITES; i++) _gc_sites[i].objs = _gc_sites[i].bytes = 0;
}

static void _gc_put(void *p, size_t n, uint64_t flags) {
    if (_gc_sites && !(flags & _GC_SITE_MASK)) flags |= _gc_site_of_caller() << _GC_SITE_SHIFT;
    if ((_gc_n + 1) * 2 > _gc_cap) _gc_grow();
    _gc_put_raw(_gc_tab, _gc_cap, (uintptr_t)p, (uint64_t)n | flags);
    _gc_n++;
    if ((uintptr_t)p < _gc_lo) _gc_lo = (uintptr_t)p;
    if ((uintptr_t)p + n > _gc_hi) _gc_hi = (uintptr_t)p + n;
}

static _GcEnt *_gc_find(uintptr_t p) {
    if (!_gc_n) return 0;
    size_t mask = _gc_cap - 1, i = _gc_home(p);
    while (_gc_tab[i].ptr) {
        if (_gc_tab[i].ptr == p) return &_gc_tab[i];
        i = (i + 1) & mask;
    }
    return 0;
}

/* Backward-shift deletion (no tombstones), as the census table does. */
static int _gc_take(uintptr_t p) {
    _GcEnt *e = _gc_find(p);
    if (!e) return 0;
    size_t mask = _gc_cap - 1, hole = (size_t)(e - _gc_tab);
    _gc_tab[hole].ptr = 0;
    _gc_n--;
    for (size_t j = (hole + 1) & mask; _gc_tab[j].ptr; j = (j + 1) & mask) {
        size_t home = _gc_home(_gc_tab[j].ptr);
        int stays = (hole <= j) ? (home > hole && home <= j) : (home > hole || home <= j);
        if (!stays) {
            _gc_tab[hole] = _gc_tab[j];
            _gc_tab[j].ptr = 0;
            hole = j;
        }
    }
    return 1;
}

/* ── marking ──────────────────────────────────────────────────────────── */

typedef struct { uintptr_t ptr; size_t size; } _GcWork;
static _GcWork *_gc_stack;
static size_t   _gc_sp_n, _gc_sp_cap;

/* Interior pointers. The runtime keeps some references as a pointer a few bytes INTO a block (the
   per-slot kinds buffer is stored as `block + 8`, strings are walked with `s + i`), and such a
   reference must keep its block alive. The hash table finds block STARTS only, so a word that is in the
   heap's address range but not a start is looked up in an address-sorted copy of the table, built the
   first time a collection needs it. */
typedef struct { uintptr_t ptr; size_t size; } _GcSpan;
static _GcSpan *_gc_sorted;
static size_t   _gc_nsorted;

/* Address order by LSD radix sort on (ptr - lo) >> 4 (blocks are 16-byte aligned), 11 bits a pass. This was
   `qsort` with a comparator call per comparison and took 60% of a collection once the table held ~60M
   blocks (measured by sampling the self-hosted `--dump-full ../fire.py`); the passes below are linear. The
   scratch array is the same size as the index and is freed before the index is used. */
static void _gc_sort_spans(_GcSpan *a, size_t n) {
    if (n < 2) return;
    uintptr_t base = _gc_lo, span = (_gc_hi - _gc_lo) >> 4;
    int bits = 1;
    while (bits < 64 && (span >> bits)) bits++;
    _GcSpan *tmp = (_GcSpan *)(malloc)(n * sizeof(_GcSpan));
    if (!tmp) { fprintf(stderr, "mojo gc: out of memory for the interior index sort\n"); abort(); }
    _GcSpan *src = a, *dst = tmp;
    for (int shift = 0; shift < bits; shift += 11) {
        size_t count[2049];
        memset(count, 0, sizeof count);
        for (size_t i = 0; i < n; i++) count[(((src[i].ptr - base) >> 4) >> shift & 2047) + 1]++;
        for (int d = 0; d < 2048; d++) count[d + 1] += count[d];
        for (size_t i = 0; i < n; i++) dst[count[((src[i].ptr - base) >> 4) >> shift & 2047]++] = src[i];
        _GcSpan *t = src; src = dst; dst = t;
    }
    if (src != a) memcpy(a, src, n * sizeof(_GcSpan));
    (free)(tmp);
}

/* A page directory over the sorted index: _gc_dir[pg] is the number of spans that start below page `pg`
   (4 KB pages counted from _gc_lo), so the spans starting inside a page are [dir[pg], dir[pg+1]) and the
   block that contains a word is the last of those at or below it, else the span just before the page. The
   lookup is one directory read and a short scan instead of a 26-step binary search over a ~1 GB array
   (every step a cache miss: 28-56% of a collection in the samples). Skipped (plain binary search) when the
   heap range is sparse (more than 4 pages per block) or the table holds 2^32 or more blocks. */
#define _GC_DIR_SHIFT 12
static uint32_t *_gc_dir;
static size_t    _gc_ndir;

static void _gc_build_dir(void) {
    _gc_dir = 0; _gc_ndir = 0;
    if (_gc_nsorted >= 0xffffffffull) return;
    size_t npages = ((_gc_hi - _gc_lo) >> _GC_DIR_SHIFT) + 2;
    if (npages > _gc_nsorted * 4 + 1024) return;       /* sparse heap: the directory would outweigh the index */
    uint32_t *d = (uint32_t *)(malloc)(npages * sizeof(uint32_t));
    if (!d) return;
    size_t j = 0;
    for (size_t pg = 0; pg < npages; pg++) {
        uintptr_t pstart = _gc_lo + ((uintptr_t)pg << _GC_DIR_SHIFT);
        while (j < _gc_nsorted && _gc_sorted[j].ptr < pstart) j++;
        d[pg] = (uint32_t)j;
    }
    _gc_dir = d; _gc_ndir = npages;
}

static void _gc_build_sorted(void) {
    _gc_sorted = (_GcSpan *)(malloc)((_gc_n ? _gc_n : 1) * sizeof(_GcSpan));
    if (!_gc_sorted) { fprintf(stderr, "mojo gc: out of memory for the interior index\n"); abort(); }
    size_t k = 0;
    for (size_t i = 0; i < _gc_cap; i++)
        if (_gc_tab[i].ptr) {
            _gc_sorted[k].ptr = _gc_tab[i].ptr;
            _gc_sorted[k].size = (size_t)(_gc_tab[i].meta & _GC_SIZE_MASK);
            k++;
        }
    _gc_nsorted = k;
    _gc_sort_spans(_gc_sorted, k);
    _gc_build_dir();
}

/* The start of the block containing `w`, or 0. */
static uintptr_t _gc_interior_start(uintptr_t w) {
    if (!_gc_sorted) _gc_build_sorted();
    size_t lo = 0, hi = _gc_nsorted;
    if (_gc_dir) {
        size_t pg = (size_t)((w - _gc_lo) >> _GC_DIR_SHIFT);
        if (pg + 1 < _gc_ndir) { lo = _gc_dir[pg]; hi = _gc_dir[pg + 1]; }
        /* spans [lo, hi) start inside this page: the last at or below w, else the one before the page */
        while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2;
            if (_gc_sorted[mid].ptr <= w) lo = mid + 1; else hi = mid;
        }
        if (!lo) return 0;
        const _GcSpan *sp = &_gc_sorted[lo - 1];
        return w < sp->ptr + (sp->size ? sp->size : 1) ? sp->ptr : 0;
    }
    while (lo < hi) {                       /* last span with ptr <= w */
        size_t mid = lo + (hi - lo) / 2;
        if (_gc_sorted[mid].ptr <= w) lo = mid + 1; else hi = mid;
    }
    if (!lo) return 0;
    const _GcSpan *sp = &_gc_sorted[lo - 1];
    return w < sp->ptr + (sp->size ? sp->size : 1) ? sp->ptr : 0;
}

static inline void _gc_mark_word(uintptr_t w) {
    if (w < _gc_lo || w >= _gc_hi) return;
    _GcEnt *e = (w & 15) ? 0 : _gc_find(w);
    if (!e && (w & 15) == 8) {
        /* The runtime's own interior reference (a kinds buffer is `block + 8`): one probe, no index. */
        _GcEnt *h = _gc_find(w - 8);
        if (h && (size_t)(h->meta & _GC_SIZE_MASK) > 8) { e = h; w -= 8; }
    }
    if (!e) {
        uintptr_t start = _gc_interior_start(w);
        if (!start) return;
        e = _gc_find(start);
        if (!e) return;
        w = start;
    }
    if (e->meta & _GC_F_MARK) return;
    e->meta |= _GC_F_MARK;
    _gc_nmarked++;
    size_t sz = (size_t)(e->meta & _GC_SIZE_MASK);
    if ((e->meta & _GC_F_NOSCAN) || sz < sizeof(uintptr_t)) return;
    if (_gc_sp_n == _gc_sp_cap) {
        _gc_sp_cap = _gc_sp_cap ? _gc_sp_cap * 2 : (1u << 16);
        _gc_stack = (_GcWork *)(realloc)(_gc_stack, _gc_sp_cap * sizeof(_GcWork));
        if (!_gc_stack) { fprintf(stderr, "mojo gc: out of memory for the mark stack\n"); abort(); }
    }
    _gc_stack[_gc_sp_n].ptr = w;
    _gc_stack[_gc_sp_n].size = sz;
    _gc_sp_n++;
}

/* A conservative scanner reads every word of a root range by design, including the words AddressSanitizer
   poisons on the machine stack (redzones, alloca guards) and any other unaddressable bytes it finds there.
   Those reads are the mechanism, not a bug: a word that names no block is simply not marked. Under ASan
   (the runtime's -fsanitize=address unit) the instrumented load aborts the process, so the scanners opt out
   of instrumentation. The attribute is applied to every function that reads a root range directly, and
   noinline keeps the instrumentation decision on the function that carries it. */
#if defined(__clang__) || defined(__GNUC__)
#define _GC_SCANNER __attribute__((no_sanitize_address, noinline))
#else
#define _GC_SCANNER
#endif

_GC_SCANNER static void _gc_scan_range(uintptr_t lo, uintptr_t hi) {
    lo = (lo + 7) & ~(uintptr_t)7;
    for (; lo + sizeof(uintptr_t) <= hi; lo += sizeof(uintptr_t))
        _gc_mark_word(*(uintptr_t *)lo);
}

static void _gc_drain(void) {
    while (_gc_sp_n) {
        _GcWork w = _gc_stack[--_gc_sp_n];
        _gc_scan_range(w.ptr, w.ptr + w.size);
    }
}

/* __DATA of every image that is ours (system images hold no references to our blocks). */
#ifdef __APPLE__
static void _gc_scan_images(void) {
    uint32_t n = _dyld_image_count();
    for (uint32_t i = 0; i < n; i++) {
        const char *name = _dyld_get_image_name(i);
        if (name && (!strncmp(name, "/usr/lib/", 9) || !strncmp(name, "/System/", 8)))
            continue;
        const struct mach_header_64 *mh = (const struct mach_header_64 *)_dyld_get_image_header(i);
        if (!mh) continue;
        static const char *segs[] = { "__DATA", "__DATA_DIRTY" };
        for (int s = 0; s < 2; s++) {
            unsigned long sz = 0;
            uint8_t *d = getsegmentdata(mh, segs[s], &sz);
            if (d && sz) _gc_scan_range((uintptr_t)d, (uintptr_t)d + sz);
        }
    }
}
#else
static void _gc_scan_images(void) {
    /* On Linux, we rely on explicit root registration via mojo_gc_register_root
     * rather than scanning all loaded images. */
}
#endif

/* Defined by fire_coro.c when it is linked; this fallback is for builds without coroutines. */
__attribute__((weak)) void *mojo_coro_outer_sp(void) { return 0; }

static int _gc_root_containing(uintptr_t a) {
    for (size_t i = 0; i < _gc_nroots; i++)
        if (a >= _gc_roots[i].lo && a < _gc_roots[i].hi) return 1;
    return 0;
}

/* Set when a collection could not establish where the machine stack's live part starts. */
static int _gc_unsafe_stack;

__attribute__((noinline)) static void _gc_mark_roots(void) {
    jmp_buf jb;
    __builtin_unwind_init();
    setjmp(jb);
    _gc_scan_range((uintptr_t)&jb, (uintptr_t)&jb + sizeof jb);

    uintptr_t sp = (uintptr_t)__builtin_frame_address(0);
    uintptr_t base = 0;
    #ifdef __APPLE__
        base = (uintptr_t)pthread_get_stackaddr_np(pthread_self());
    #else
        /* Linux: use pthread_getattr_np to get stack address and size */
        pthread_attr_t attr;
        if (pthread_getattr_np(pthread_self(), &attr) == 0) {
            void *stackaddr = NULL;
            size_t stacksize = 0;
            if (pthread_attr_getstack(&attr, &stackaddr, &stacksize) == 0) {
                base = (uintptr_t)stackaddr + stacksize;
            }
            pthread_attr_destroy(&attr);
        }
        /* Fallback: if we couldn't get the stack info, scan from sp upwards
         * to a reasonable limit. This is conservative but safe. */
        if (base == 0) base = sp + (1 << 20); /* 1MB default */
    #endif

    if (_gc_root_containing(sp)) {
        /* Running on a coroutine stack: the machine stack below the outermost resume is parked. */
        void *outer = mojo_coro_outer_sp();
        if (outer) _gc_scan_range((uintptr_t)outer, base);
        else _gc_unsafe_stack = 1;
    } else {
        _gc_scan_range(sp, base);
    }
    for (size_t i = 0; i < _gc_nroots; i++)
        _gc_scan_range(_gc_roots[i].lo, _gc_roots[i].hi);
    _gc_scan_images();
    _gc_drain();
}

/* ── weak tables: registries that NAME blocks without owning them ─────────────
   The runtime keeps address sets ("is this word a list / dict / box ...") and one address-keyed
   side table (the per-list kinds rows). Scanned like any other block they would keep every block
   they name alive, which is all of them. So their storage is allocated with the raw libc allocator
   (invisible to the collector) and each registers a pair of callbacks:

     mark():  called after the roots are marked, repeatedly until nothing new is marked. A table
              whose rows OWN payload (a row's kinds buffer, its box cache) marks, for every row whose
              key is alive, that payload with mojo_gc_mark_ptr: the payload lives exactly as long as
              its key, and marking it may make other keys alive, hence the fixpoint.
     sweep(): called once, after the fixpoint, before blocks are freed: drop every entry whose key
              is a dead block (mojo_gc_ptr_dead).

   A key that is not a tracked block (a stack-homed list, a static) is never dead. */

/* True iff `p` is a tracked block nothing reached: valid inside mark() and sweep() only. */
int mojo_gc_ptr_dead(const void *p) {
    _GcEnt *e = _gc_find((uintptr_t)p);
    return e && !(e->meta & _GC_F_MARK);
}

/* Mark whatever block `p` points into (and, through it, everything that block reaches). Valid inside mark(). */
void mojo_gc_mark_ptr(const void *p) { _gc_mark_word((uintptr_t)p); }

#define _GC_MAX_WEAK 32
static void (*_gc_weak_mark[_GC_MAX_WEAK])(void);
static void (*_gc_weak_sweep[_GC_MAX_WEAK])(void);
static int _gc_nweak;

void mojo_gc_register_weak(void (*mark)(void), void (*sweep)(void)) {
    if (_gc_nweak < _GC_MAX_WEAK) {
        _gc_weak_mark[_gc_nweak] = mark;
        _gc_weak_sweep[_gc_nweak] = sweep;
        _gc_nweak++;
    }
}

/* ── collection ───────────────────────────────────────────────────────── */

static double _gc_now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec * 1e-9;
}

static void _gc_collect(void) {
    double t0 = _gc_now();
    _gc_unsafe_stack = 0;
    _gc_in_gc = 1;
    _gc_sorted = 0;
    _gc_nsorted = 0;
    _gc_nmarked = 0;
    _gc_mark_roots();
    if (_gc_unsafe_stack) {      /* could not bound the machine stack: free nothing */
        for (size_t i = 0; i < _gc_cap; i++) _gc_tab[i].meta &= ~_GC_F_MARK;
        _gc_in_gc = 0;
        _gc_since = 0;
        return;
    }
    for (;;) {                       /* ephemeron fixpoint: payloads of live keys are live */
        uint64_t before = _gc_nmarked;
        for (int i = 0; i < _gc_nweak; i++)
            if (_gc_weak_mark[i]) _gc_weak_mark[i]();
        _gc_drain();
        if (_gc_nmarked == before) break;
    }
    for (int i = 0; i < _gc_nweak; i++)
        if (_gc_weak_sweep[i]) _gc_weak_sweep[i]();
    _bigstr_forget(0);
    if (_gc_sorted) { (free)(_gc_sorted); _gc_sorted = 0; }
    if (_gc_dir) { (free)(_gc_dir); _gc_dir = 0; _gc_ndir = 0; }

    size_t live = 0;
    for (size_t i = 0; i < _gc_cap; i++)
        if (_gc_tab[i].ptr && (_gc_tab[i].meta & _GC_F_MARK)) live++;
    _GcEnt *old = _gc_tab;
    size_t ocap = _gc_cap;
    size_t ncap = 1u << 16;
    while (ncap < live * 2 + 2) ncap <<= 1;
    _gc_tab_alloc(ncap);
    _gc_n = 0;
    _gc_lo = ~(uintptr_t)0;
    _gc_hi = 0;
    uint64_t live_bytes = 0, fo = 0, fb = 0;
    for (size_t i = 0; i < ocap; i++) {
        if (!old[i].ptr) continue;
        size_t sz = (size_t)(old[i].meta & _GC_SIZE_MASK);
        if (old[i].meta & _GC_F_MARK) {
            _gc_put_raw(_gc_tab, _gc_cap, old[i].ptr, old[i].meta & ~_GC_F_MARK);
            _gc_n++;
            if (old[i].ptr < _gc_lo) _gc_lo = old[i].ptr;
            if (old[i].ptr + sz > _gc_hi) _gc_hi = old[i].ptr + sz;
            live_bytes += sz;
            if (_gc_sites) {
                _GcSite *site = &_gc_sites[(old[i].meta & _GC_SITE_MASK) >> _GC_SITE_SHIFT];
                site->objs++;
                site->bytes += sz;
            }
        } else {
            if (_gc_debug) {
                const unsigned char *b = (const unsigned char *)old[i].ptr;
                char txt[33]; size_t k = 0;
                for (; k < 32 && k < sz; k++) txt[k] = (b[k] >= 32 && b[k] < 127) ? (char)b[k] : '.';
                txt[k] = 0;
                fprintf(stderr, "mojo-gc free %p size=%zu %s%s\n", (void *)old[i].ptr, sz, txt,
                        (old[i].meta & _GC_F_NOSCAN) ? " [noscan]" : "");
            }
            if (_gc_poison) {                /* quarantine: never reused, never freed */
                memset((void *)old[i].ptr, 0xDD, sz);
                if (sz >= 24) {              /* leave a tombstone: which collection swept it, and its size */
                    ((uint64_t *)old[i].ptr)[1] = _gc_ncollect + 1;
                    ((uint64_t *)old[i].ptr)[2] = sz;
                }
            }
            else (free)((void *)old[i].ptr);
            fo++;
            fb += sz;
        }
    }
    (free)(old);
    _gc_live_bytes = live_bytes;
    _gc_freed_objs += fo;
    _gc_freed_bytes += fb;
    _gc_ncollect++;
    _gc_since = 0;
    _gc_threshold = live_bytes * _gc_factor > _gc_min_threshold ? live_bytes * _gc_factor : _gc_min_threshold;
    _gc_in_gc = 0;
    double dt = _gc_now() - t0;
    _gc_secs += dt;
    if (_gc_stats)
        fprintf(stderr, "mojo-gc #%llu: freed %llu objs / %.1f MB, live %.1f MB in %zu objs, %.2fs\n",
                (unsigned long long)_gc_ncollect, (unsigned long long)fo, (double)fb / 1048576.0,
                (double)live_bytes / 1048576.0, _gc_n, dt);
    if (_gc_sites) _gc_report_sites();
}

static void _gc_report(void) {
    fprintf(stderr, "mojo-gc: %llu collections, freed %llu objs / %.1f MB, %.2fs collecting, "
            "live %.1f MB in %zu objs\n", (unsigned long long)_gc_ncollect,
            (unsigned long long)_gc_freed_objs, (double)_gc_freed_bytes / 1048576.0, _gc_secs,
            (double)_gc_live_bytes / 1048576.0, _gc_n);
}

static void _gc_init(void) {
    _gc_state = 2;
    const char *e = getenv("MOJO_GC");
    const char *st = getenv("MOJO_GC_STRESS");
    if (st && *st) _gc_stress = strtoull(st, 0, 10);
    if (e && *e == '0' && !_gc_stress) return;      /* MOJO_GC=0 turns it off */
    const char *mb = getenv("MOJO_GC_MB");
    _gc_min_threshold = (mb && *mb ? strtoull(mb, 0, 10) : 256ull) << 20;
    _gc_threshold = _gc_min_threshold;
    const char *s = getenv("MOJO_GC_STATS");
    _gc_stats = s && *s && *s != '0';
    const char *poi = getenv("MOJO_GC_POISON");
    _gc_poison = poi && *poi && *poi != '0';
    const char *fac = getenv("MOJO_GC_FACTOR");
    if (fac && atoi(fac) > 0) _gc_factor = (unsigned)atoi(fac);
    const char *zer = getenv("MOJO_GC_ZERO");
    if (zer && *zer == '0') _gc_zero = 0;
    const char *dbg = getenv("MOJO_GC_DEBUG");
    _gc_debug = dbg && *dbg && *dbg != '0';
    const char *sites = getenv("MOJO_GC_SITES");
    if (sites && atoi(sites) > 0) {
        _gc_nshow = atoi(sites);
        _gc_sites = (_GcSite *)(calloc)(_GC_NSITES + 1, sizeof(_GcSite));
    }
    if (_gc_stats) atexit(_gc_report);
    _gc_state = 1;
}

void mojo_gc_disable_forever(void) { _gc_state = 2; }

/* A test hook and a manual trigger: collect now. Returns the number of tracked blocks left. */
size_t mojo_gc_collect_now(void) {
    if (_gc_state == 0) _gc_init();
    if (_gc_state == 1 && !_gc_in_gc) _gc_collect();
    return _gc_n;
}

size_t mojo_gc_tracked_blocks(void) { return _gc_n; }

/* MOJO_GC_POISON=1: does `p` point at a block the collector swept (filled with 0xDD, never reused)? */
int mojo_gc_poison_hit(const void *p) {
    return _gc_poison && *(const uint64_t *)p == 0xDDDDDDDDDDDDDDDDULL;
}

/* The tombstone of a swept block of `blksz` usable bytes: the collection that swept it (0 if too small to carry one). */
unsigned long long mojo_gc_poison_gen(const void *p, size_t blksz) {
    return _gc_poison && blksz >= 24 ? ((const uint64_t *)p)[1] : 0;
}

void mojo_gc_add_root(const void *lo, const void *hi) {
    if (_gc_nroots == _gc_caproots) {
        _gc_caproots = _gc_caproots ? _gc_caproots * 2 : 64;
        _gc_roots = (_GcRoot *)(realloc)(_gc_roots, _gc_caproots * sizeof(_GcRoot));
    }
    _gc_roots[_gc_nroots].lo = (uintptr_t)lo;
    _gc_roots[_gc_nroots].hi = (uintptr_t)hi;
    _gc_nroots++;
}

void mojo_gc_remove_root(const void *lo) {
    for (size_t i = 0; i < _gc_nroots; i++)
        if (_gc_roots[i].lo == (uintptr_t)lo) {
            _gc_roots[i] = _gc_roots[--_gc_nroots];
            return;
        }
}

/* ── the allocation wrappers ──────────────────────────────────────────── */

/* `_gc_since` is the heap's NET growth since the last collection: an explicit `free` (or the old block of a
   `realloc`) hands bytes back, so it is subtracted. Counting only allocations made a program that frees most of
   what it allocates (the compiler's per-expression temporaries: ~85% of the bytes) trip the threshold with a
   heap a fraction of that size, and a collection costs time proportional to the LIVE heap -- so the self-compile
   spent most of its wall clock collecting while the heap barely grew (measured: a collection every ~200 MB of
   real growth against a 1 GB threshold). */
static inline void _gc_note_returned(size_t sz) {
    _gc_since = sz > _gc_since ? 0 : _gc_since - sz;
}

static inline void _gc_before_alloc(size_t n) {
    if (_gc_state == 1) {
        if (_gc_in_gc) return;
        _gc_since += n;
        if (_gc_stress ? (++_gc_count % _gc_stress == 0) : (_gc_since >= _gc_threshold))
            _gc_collect();
    } else if (_gc_state == 0) {
        _gc_init();
    }
}

static void *_gc_malloc_flags(size_t n, uint64_t flags) {
    _gc_before_alloc(n);
    void *p = (malloc)(n);
    /* Compiled code reads malloc'd memory it never wrote (a short string's tail, a struct's unset slots) and
     * only ever saw fresh zero pages before blocks were recycled; zero it so a recycled block looks the same. */
    if (p && _gc_zero) memset(p, 0, n);
    if (p) _gc_put(p, n, flags);
    return p;
}

void *mojo_gc_malloc(size_t n) { return _gc_malloc_flags(n, 0); }

void *mojo_gc_calloc(size_t count, size_t size) {
    size_t n;
    if (__builtin_mul_overflow(count, size, &n)) return (calloc)(count, size);
    _gc_before_alloc(n);
    void *p = (calloc)(count, size);
    if (p) _gc_put(p, n, 0);
    return p;
}

void *mojo_gc_realloc(void *p, size_t n) {
    if (!p) return _gc_malloc_flags(n, 0);
    _gc_before_alloc(n);
    _bigstr_forget(p);
    _GcEnt *e = _gc_find((uintptr_t)p);
    uint64_t flags = e ? (e->meta & ~_GC_SIZE_MASK & ~_GC_F_MARK) : 0;
    size_t osz = e ? (size_t)(e->meta & _GC_SIZE_MASK) : 0;
    int tracked = e != 0;
    if (tracked) { _gc_take((uintptr_t)p); _gc_note_returned(osz); }
    void *q = (realloc)(p, n);
    if (!q) {                          /* realloc failed: p is still valid and still ours */
        if (tracked) _gc_put(p, osz, flags);
        return 0;
    }
    if (tracked) _gc_put(q, n, flags);
    return q;
}

void mojo_gc_free(void *p) {
    if (!p) return;
    _bigstr_forget(p);
    _GcEnt *e = _gc_state == 1 ? _gc_find((uintptr_t)p) : 0;
    if (e) _gc_note_returned((size_t)(e->meta & _GC_SIZE_MASK));
    _gc_take((uintptr_t)p);
    (free)(p);
}

char *mojo_gc_strdup(const char *s) {
    size_t n = strlen(s) + 1;
    char *p = (char *)_gc_malloc_flags(n, _GC_F_NOSCAN);
    if (p) memcpy(p, s, n);
    return p;
}

char *mojo_gc_strndup(const char *s, size_t n) {
    size_t len = 0;
    while (len < n && s[len]) len++;
    char *p = (char *)_gc_malloc_flags(len + 1, _GC_F_NOSCAN);
    if (p) { memcpy(p, s, len); p[len] = 0; }
    return p;
}

#define strdup(s)      mojo_gc_strdup(s)
#define strndup(s, n)  mojo_gc_strndup(s, n)


#else  /* !MOJO_GC: the runtime registers its weak tables unconditionally */
static inline void mojo_gc_register_weak(void (*mark)(void), void (*sweep)(void)) { (void)mark; (void)sweep; }
static inline int  mojo_gc_ptr_dead(const void *p) { (void)p; return 0; }
static inline void mojo_gc_mark_ptr(const void *p) { (void)p; }
#endif
