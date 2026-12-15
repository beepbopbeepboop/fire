/* mojo_async_sched.c -- plain-C event loop for A3 stack-switch `async def`
   (doc/COROUTINE.html). A faithful port of the algorithms in
   runtime/mojo_async_runtime.cpp (ready queue, timer min-heap, kqueue
   reactor) with ONE change: resuming a handle calls __mojo_coro_resume
   (Layer 2), not the C++20 coroutine-handle ABI. Every stack-switch async
   coroutine is structurally the same MojoCoro, so unlike the C++ path
   there is no per-function resume/destroy function pointer to carry
   around -- one generic resume serves all of them.

   Wait-descriptor convention: an async coroutine that suspends yields one
   int64_t word via __mojo_coro_yield, packed by mojo_wd.h's WD_* macros:
   kind in the top byte, payload in the low 56 bits. A coroutine awaiting
   ANOTHER compiled async coroutine forwards its inner wait-descriptor
   upward unchanged (the same shape yield-from's for-loop already uses for
   generators) until it reaches this scheduler, which is the only thing
   that ever interprets the kind.
*/
#include "fire_coro.h"
#include "fire_wd.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/time.h>
#include <errno.h>
#include <dlfcn.h>

#if defined(__APPLE__) || defined(__FreeBSD__) || defined(__OpenBSD__) || defined(__NetBSD__) || defined(__DragonFly__)
/* BSD/macOS: use kqueue */
#include <sys/event.h>
#define MOJO_HAVE_KQUEUE 1
#elif defined(__linux__)
/* Linux: use epoll */
#include <sys/epoll.h>
#define MOJO_HAVE_EPOLL 1
#else
#error "Unsupported platform: need kqueue or epoll"
#endif
/* Track this unit's allocations with the collector (the coroutine records and generator
   handles hold the only reference to live values while parked): fire_gc.inc. */
#define MOJO_GC_WEAK_FALLBACK 1
#include "fire_alloc_census.h"

/* ── shared scheduler state (cross-scheduler parking, Option B step 1) ──
   The executable and libmojostdlib.dylib each link their own copy of this
   TU. Before this hoist each copy owned PRIVATE ready/timer/futwait/task
   tables, so a wakeup landed by one copy (`set_result` in the dylib copy)
   was invisible to the copy driving the other scheduler -- the measured
   cross-scheduler parking wall (bug doc COMPILE_FAIL_Lib_contextlib...
   round 6). All scheduler tables now live in ONE heap-free
   MojoSchedState (defined just below the macros)
   published by whichever copy's __mojo_sched_state_publish dlsym finds
   first -- the same RTLD_DEFAULT convergence the dyn registry in
   fire_async_runtime.cpp already relies on. Resolution is init-once
   under the single-threaded cooperative assumption, with a copy-local
   zero-initialised fallback when no publisher symbol is reachable
   (standalone links such as runtime/test_fire_async_sched.c, which link
   this TU without the rest of the runtime). The g_* names below are
   MACROS onto the shared state's fields so every pre-existing access
   site keeps its exact semantics; only the storage moved. The C++
   scheduler's priority-queue containers are deliberately NOT shared
   (foreign objects across images); step 1 shares this TU's tables --
   ready queue, wake tables (futwaits/taskwaits/tasks), timers and
   reactor regs -- which is what the bounded SS<->C++ drain alternation
   in fire_coro_gen.c needs to see a cross-copy wakeup. */
typedef struct MojoSchedState MojoSchedState;
static MojoSchedState *sched_state(void);
#define g_ready        (sched_state()->ready)
#define g_ready_n      (sched_state()->ready_n)
#define g_ready_cap    (sched_state()->ready_cap)
#define g_ready_head   (sched_state()->ready_head)
#define g_timers       (sched_state()->timers)
#define g_timers_n     (sched_state()->timers_n)
#define g_timers_cap   (sched_state()->timers_cap)
#define g_reads        (sched_state()->reads)
#define g_writes       (sched_state()->writes)
#define g_nreads       (sched_state()->nreads)
#define g_nwrites      (sched_state()->nwrites)
#define g_kq           (sched_state()->kq)
#define g_epoll_fd     (sched_state()->epoll_fd)
#define g_futwaits     (sched_state()->futwaits)
#define g_futwaits_n   (sched_state()->futwaits_n)
#define g_futwaits_cap (sched_state()->futwaits_cap)
#define g_tasks        (sched_state()->tasks)
#define g_tasks_n      (sched_state()->tasks_n)
#define g_tasks_cap    (sched_state()->tasks_cap)
#define g_taskwaits    (sched_state()->taskwaits)
#define g_taskwaits_n  (sched_state()->taskwaits_n)
#define g_taskwaits_cap (sched_state()->taskwaits_cap)

/* Entry types + the shared state itself, defined here (before every
   macro use) rather than at their historical sites below. */
#define MAX_REGS 256
typedef struct { uint64_t wake_ns; MojoCoro *c; } TimerEnt;
typedef struct { int fd; MojoCoro *c; } Reg;
typedef struct { int64_t fut; MojoCoro *c; } FutWait;
typedef struct { MojoCoro *coro; int64_t gen; } TaskReg;
typedef struct { MojoCoro *task; MojoCoro *waiter; } TaskWait;

struct MojoSchedState {
    MojoCoro **ready;
    int ready_n, ready_cap, ready_head;
    TimerEnt *timers;
    int timers_n, timers_cap;
    Reg reads[MAX_REGS], writes[MAX_REGS];
    int nreads, nwrites;
    int kq;
    int epoll_fd;
    FutWait *futwaits;
    int futwaits_n, futwaits_cap;
    TaskReg *tasks;
    int tasks_n, tasks_cap;
    TaskWait *taskwaits;
    int taskwaits_n, taskwaits_cap;
    int inited;   /* reactor fds initialised to -1 exactly once */
};

/* ── ready queue: a simple growable FIFO of MojoCoro* ─────────────────── */

static void ready_push(MojoCoro *c)
{
    if (g_ready_head > 0 && g_ready_n == g_ready_cap) {
        memmove(g_ready, g_ready + g_ready_head, (g_ready_n - g_ready_head) * sizeof(*g_ready));
        g_ready_n -= g_ready_head; g_ready_head = 0;
    }
    if (g_ready_n == g_ready_cap) {
        g_ready_cap = g_ready_cap ? g_ready_cap * 2 : 16;
        g_ready = realloc(g_ready, g_ready_cap * sizeof(*g_ready));
    }
    g_ready[g_ready_n++] = c;
}

static MojoCoro *ready_pop(void)
{
    return (g_ready_head < g_ready_n) ? g_ready[g_ready_head++] : NULL;
}

static int ready_empty(void) { return g_ready_head >= g_ready_n; }

/* ── timer min-heap, keyed by wake_time_ns ─────────────────────────────── */

static void timer_push(uint64_t wake_ns, MojoCoro *c)
{
    if (g_timers_n == g_timers_cap) {
        g_timers_cap = g_timers_cap ? g_timers_cap * 2 : 16;
        g_timers = realloc(g_timers, g_timers_cap * sizeof(*g_timers));
    }
    int i = g_timers_n++;
    g_timers[i] = (TimerEnt){wake_ns, c};
    while (i > 0) {
        int p = (i - 1) / 2;
        if (g_timers[p].wake_ns <= g_timers[i].wake_ns) break;
        TimerEnt t = g_timers[p]; g_timers[p] = g_timers[i]; g_timers[i] = t;
        i = p;
    }
}

static TimerEnt timer_pop(void)
{
    TimerEnt top = g_timers[0];
    g_timers[0] = g_timers[--g_timers_n];
    int i = 0;
    for (;;) {
        int l = 2 * i + 1, r = 2 * i + 2, sm = i;
        if (l < g_timers_n && g_timers[l].wake_ns < g_timers[sm].wake_ns) sm = l;
        if (r < g_timers_n && g_timers[r].wake_ns < g_timers[sm].wake_ns) sm = r;
        if (sm == i) break;
        TimerEnt t = g_timers[sm]; g_timers[sm] = g_timers[i]; g_timers[i] = t;
        i = sm;
    }
    return top;
}

/* ── reactor: fd -> waiting MojoCoro*, small linear tables ─────── */

#if MOJO_HAVE_KQUEUE
static int ensure_kq(void) { if (g_kq < 0) g_kq = kqueue(); return g_kq; }
#elif MOJO_HAVE_EPOLL
static int ensure_kq(void) { if (g_epoll_fd < 0) g_epoll_fd = epoll_create1(EPOLL_CLOEXEC); return g_epoll_fd; }
#endif

static int regs_pending(void) { return g_nreads > 0 || g_nwrites > 0; }

static void reg_add(Reg *tab, int *n, int fd, MojoCoro *c)
{
    if (*n < MAX_REGS) tab[(*n)++] = (Reg){fd, c};
}
static int reg_take(Reg *tab, int *n, int fd, MojoCoro **out)
{
    for (int i = 0; i < *n; i++) {
        if (tab[i].fd == fd) {
            *out = tab[i].c;
            tab[i] = tab[--(*n)];
            return 1;
        }
    }
    return 0;
}

/* ── future-wait table: (future handle -> parked outermost MojoCoro*) ──── */

static void futwait_add(int64_t fut, MojoCoro *c)
{
    /* de-dup: a re-driven coro that re-parks on the same handle */
    for (int i = 0; i < g_futwaits_n; i++)
        if (g_futwaits[i].fut == fut && g_futwaits[i].c == c) return;
    if (g_futwaits_n == g_futwaits_cap) {
        g_futwaits_cap = g_futwaits_cap ? g_futwaits_cap * 2 : 16;
        g_futwaits = realloc(g_futwaits, g_futwaits_cap * sizeof(*g_futwaits));
    }
    g_futwaits[g_futwaits_n++] = (FutWait){fut, c};
}

/* Called by __mojo_future_set_result / __mojo_event_set (mojo_coro_gen.c)
   when a handle resolves: move every coroutine parked on it to ready. */
void __mojo_async_notify_future(int64_t fut)
{
    int w = 0;
    for (int i = 0; i < g_futwaits_n; i++) {
        if (g_futwaits[i].fut == fut) {
            ready_push(g_futwaits[i].c);
        } else {
            g_futwaits[w++] = g_futwaits[i];
        }
    }
    g_futwaits_n = w;
}

int __mojo_async_futwaits_pending(void) { return g_futwaits_n > 0; }

/* ── task registry + task-wait table ─────────────────────────────────────
   `create_task(f(...))` schedules f's coroutine onto the ready queue at
   creation (real concurrency between sibling tasks) and registers
   (task-coro -> its MojoGenerator handle) here so the scheduler can
   finalize the handle's done/retval bookkeeping the moment the coroutine
   runs off the end -- drive_once has only the MojoCoro*, not the handle.
   `await <task>` (MOJO_WD_TASK) parks the waiter keyed by the task-coro;
   finalize_task wakes every such waiter. */
/* ── shared-state publication (state defined at the top of this file) ── */

/* Copy-local fallback storage: zero-initialised, never moved, so a
   publisher pointer found by another copy stays valid for the process
   lifetime. All table arrays inside it are the shared state's own
   realloc'd allocations (system malloc is process-wide, so a realloc
   issued by a non-owning copy is sound). */
static MojoSchedState s_local_state;

/* The publisher every copy resolves through dlsym(RTLD_DEFAULT): the
   first definition in global scope order (the executable's when it
   exports the symbol, else the dylib's) is THE shared state for the
   process -- every copy's sched_state() converges on it. */
MojoSchedState *__mojo_sched_state_publish(void) { return &s_local_state; }

static MojoSchedState *
sched_state(void)
{
    static MojoSchedState *S = NULL;
    if (!S) {
        typedef MojoSchedState *(*publish_fn)(void);
        publish_fn pub = (publish_fn)dlsym(RTLD_DEFAULT,
                                           "__mojo_sched_state_publish");
        S = pub ? pub() : &s_local_state;
        if (!S) S = &s_local_state;
        if (!S->inited) {
            S->kq = -1;
            S->epoll_fd = -1;
            S->inited = 1;
        }
    }
    return S;
}

/* Drop every scheduler-table entry naming `c` (ready queue, timers,
   reactor regs, futwaits, taskwaits on either side, task registry).
   Called when a coroutine is destroyed/closed out from under a park
   (fire_coro_gen.c's __mojo_gen_destroy/__mojo_gen_close) so a later
   cross-copy wakeup can never ready_push a dead coroutine. Abandonment
   only: no task finalize runs here -- the owning handle's bookkeeping
   stays with its caller, exactly as a never-woken park behaved before
   the tables were shared. */
void
__mojo_async_forget_coro(MojoCoro *c)
{
    MojoSchedState *S = sched_state();
    if (!c) return;
    int w = 0;
    for (int i = S->ready_head; i < S->ready_n; i++)
        if (S->ready[i] != c) S->ready[w++] = S->ready[i];
    S->ready_n = w;
    S->ready_head = 0;
    w = 0;
    for (int i = 0; i < S->timers_n; i++)
        if (S->timers[i].c != c) S->timers[w++] = S->timers[i];
    S->timers_n = w;
    for (int i = w / 2 - 1; i >= 0; i--) {   /* re-heapify (build-heap) */
        int j = i;
        for (;;) {
            int l = 2 * j + 1, r = 2 * j + 2, sm = j;
            if (l < S->timers_n && S->timers[l].wake_ns < S->timers[sm].wake_ns) sm = l;
            if (r < S->timers_n && S->timers[r].wake_ns < S->timers[sm].wake_ns) sm = r;
            if (sm == j) break;
            TimerEnt t = S->timers[j]; S->timers[j] = S->timers[sm]; S->timers[sm] = t;
            j = sm;
        }
    }
    w = 0;
    for (int i = 0; i < S->nreads; i++)
        if (S->reads[i].c != c) S->reads[w++] = S->reads[i];
    S->nreads = w;
    w = 0;
    for (int i = 0; i < S->nwrites; i++)
        if (S->writes[i].c != c) S->writes[w++] = S->writes[i];
    S->nwrites = w;
    w = 0;
    for (int i = 0; i < S->futwaits_n; i++)
        if (S->futwaits[i].c != c) S->futwaits[w++] = S->futwaits[i];
    S->futwaits_n = w;
    w = 0;
    for (int i = 0; i < S->taskwaits_n; i++)
        if (S->taskwaits[i].waiter != c && S->taskwaits[i].task != c)
            S->taskwaits[w++] = S->taskwaits[i];
    S->taskwaits_n = w;
    w = 0;
    for (int i = 0; i < S->tasks_n; i++)
        if (S->tasks[i].coro != c) S->tasks[w++] = S->tasks[i];
    S->tasks_n = w;
}

/* The concrete generator-handle layout lives in mojo_coro_gen.c (MojoGen),
   NOT the coro-abi doc struct -- so the deref/finalize half is done there.
   `__mojo_async_task_register` is called by mojo_coro_gen.c's
   __mojo_async_task_schedule with the already-resolved MojoCoro*. */
/* Strong definition lives in mojo_coro_gen.c (which owns the MojoGen
   layout). Weak no-op here so the standalone mojo_async_sched unit test
   -- which links this file WITHOUT the generator layer and never
   registers a task -- still resolves. */
__attribute__((weak)) void __mojo_gen_finalize(int64_t genHandle, int64_t retbox)
{
    (void)genHandle; (void)retbox;
}

void __mojo_async_task_register(MojoCoro *coro, int64_t genHandle)
{
    if (!coro) return;
    for (int i = 0; i < g_tasks_n; i++)
        if (g_tasks[i].gen == genHandle) return;   /* already scheduled */
    if (g_tasks_n == g_tasks_cap) {
        g_tasks_cap = g_tasks_cap ? g_tasks_cap * 2 : 16;
        g_tasks = realloc(g_tasks, g_tasks_cap * sizeof(*g_tasks));
    }
    g_tasks[g_tasks_n++] = (TaskReg){coro, genHandle};
    ready_push(coro);
}

int __mojo_async_task_is_registered(int64_t genHandle)
{
    for (int i = 0; i < g_tasks_n; i++)
        if (g_tasks[i].gen == genHandle) return 1;
    return 0;
}

static void taskwait_add(MojoCoro *task, MojoCoro *waiter)
{
    for (int i = 0; i < g_taskwaits_n; i++)
        if (g_taskwaits[i].task == task && g_taskwaits[i].waiter == waiter) return;
    if (g_taskwaits_n == g_taskwaits_cap) {
        g_taskwaits_cap = g_taskwaits_cap ? g_taskwaits_cap * 2 : 16;
        g_taskwaits = realloc(g_taskwaits, g_taskwaits_cap * sizeof(*g_taskwaits));
    }
    g_taskwaits[g_taskwaits_n++] = (TaskWait){task, waiter};
}

static void notify_task(MojoCoro *task)
{
    int w = 0;
    for (int i = 0; i < g_taskwaits_n; i++) {
        if (g_taskwaits[i].task == task) ready_push(g_taskwaits[i].waiter);
        else g_taskwaits[w++] = g_taskwaits[i];
    }
    g_taskwaits_n = w;
}

/* A registered task coroutine just ran off the end (drive_once got !more).
   Publish its return box onto the handle and wake its awaiters. */
static void finalize_task(MojoCoro *c, int64_t retbox)
{
    for (int i = 0; i < g_tasks_n; i++) {
        if (g_tasks[i].coro == c) {
            int64_t gen = g_tasks[i].gen;
            g_tasks[i] = g_tasks[--g_tasks_n];
            __mojo_gen_finalize(gen, retbox);
            notify_task(c);
            return;
        }
    }
}

/* ── SEAM A ─────────────────────────────────────────────────────────── */

void __mojo_async_init(void)
{
    g_ready_n = g_ready_head = 0;
    g_timers_n = 0;
    g_nreads = g_nwrites = 0;
    g_futwaits_n = 0;
    g_tasks_n = 0;
    g_taskwaits_n = 0;
#if MOJO_HAVE_KQUEUE
    if (g_kq >= 0) { close(g_kq); g_kq = -1; }
#elif MOJO_HAVE_EPOLL
    if (g_epoll_fd >= 0) { close(g_epoll_fd); g_epoll_fd = -1; }
#endif
}

uint64_t __mojo_async_now_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

void __mojo_async_schedule_ready(MojoCoro *c) { ready_push(c); }
void __mojo_async_schedule_timer(MojoCoro *c, uint64_t wake_ns) { timer_push(wake_ns, c); }
void __mojo_async_register_read(int fd, MojoCoro *c) { ensure_kq();
#if MOJO_HAVE_KQUEUE
    struct kevent kev; EV_SET(&kev, fd, EVFILT_READ, EV_ADD | EV_ONESHOT, 0, 0, NULL);
    kevent(g_kq, &kev, 1, NULL, 0, NULL);
#elif MOJO_HAVE_EPOLL
    struct epoll_event ev;
    ev.events = EPOLLIN | EPOLLET | EPOLLONESHOT;
    ev.data.fd = fd;
    epoll_ctl(g_epoll_fd, EPOLL_CTL_ADD, fd, &ev);
#endif
    reg_add(g_reads, &g_nreads, fd, c); }

void __mojo_async_register_write(int fd, MojoCoro *c) { ensure_kq();
#if MOJO_HAVE_KQUEUE
    struct kevent kev; EV_SET(&kev, fd, EVFILT_WRITE, EV_ADD | EV_ONESHOT, 0, 0, NULL);
    kevent(g_kq, &kev, 1, NULL, 0, NULL);
#elif MOJO_HAVE_EPOLL
    struct epoll_event ev;
    ev.events = EPOLLOUT | EPOLLET | EPOLLONESHOT;
    ev.data.fd = fd;
    epoll_ctl(g_epoll_fd, EPOLL_CTL_ADD, fd, &ev);
#endif
    reg_add(g_writes, &g_nwrites, fd, c); }

static void drain_due_timers(void)
{
    uint64_t now = __mojo_async_now_ns();
    while (g_timers_n > 0 && g_timers[0].wake_ns <= now) {
        TimerEnt t = timer_pop();
        ready_push(t.c);
    }
}

/* Resume `c` once; if it suspended with a wait descriptor, re-arm the
   right primitive; if it finished, it is the caller's responsibility to
   have already recorded whatever it needed from its return value (the
   scheduler itself doesn't own completion callbacks -- see
   gimple_gen_coro.py's asyncio.run bridge, which polls __mojo_coro-level
   status itself rather than through this loop for the OUTERMOST task). */
static void drive_once(MojoCoro *c)
{
    int64_t out = 0;
    int more = __mojo_coro_resume(c, 0, &out);
    if (!more) {                   /* done -- caller already holds the handle */
        finalize_task(c, out);     /* ... unless it's a registered task */
        return;
    }
    int64_t kind = MOJO_WD_KIND(out);
    int64_t payload = MOJO_WD_PAYLOAD(out);
    if (kind == MOJO_WD_SLEEP) {
        __mojo_async_schedule_timer(c, (uint64_t)payload);
    } else if (kind == MOJO_WD_READ) {
        __mojo_async_register_read((int)payload, c);
    } else if (kind == MOJO_WD_WRITE) {
        __mojo_async_register_write((int)payload, c);
    } else if (kind == MOJO_WD_FUTURE) {
        /* Parked on a Future/Event handle (payload). Record it; the
           handle's set_result/set will call __mojo_async_notify_future to
           move `c` back to ready. If nothing ever resolves it and the loop
           otherwise drains, the run loop terminates with the waiter still
           parked (asyncio's "Event loop stopped before Future completed" --
           a genuine program bug, no longer a hang). */
        futwait_add(payload, c);
    } else if (kind == MOJO_WD_TASK) {
        /* Parked on another task (payload = its MojoCoro* bits). The task
           is already on the ready queue (scheduled at create_task time);
           finalize_task wakes this waiter when the task coroutine ends. */
        taskwait_add((MojoCoro *)(uintptr_t)payload, c);
    } else {
        /* MOJO_WD_READY or unknown -- just reschedule immediately rather
           than drop the task. */
        ready_push(c);
    }
}

void __mojo_async_run_until_complete(void)
{
    for (;;) {
        while (!ready_empty()) drive_once(ready_pop());

        if (g_timers_n == 0 && !regs_pending()) break;

        struct timespec ts, *tsp = NULL;
        if (g_timers_n > 0) {
            uint64_t now = __mojo_async_now_ns();
            uint64_t wake = g_timers[0].wake_ns;
            uint64_t delta = wake > now ? wake - now : 0;
            ts.tv_sec = (time_t)(delta / 1000000000ull);
            ts.tv_nsec = (long)(delta % 1000000000ull);
            tsp = &ts;
        }
#if MOJO_HAVE_KQUEUE
        ensure_kq();
        struct kevent events[16];
        int n = kevent(g_kq, NULL, 0, events, 16, tsp);
        for (int i = 0; i < n; i++) {
            int fd = (int)events[i].ident;
            MojoCoro *c;
            if (events[i].filter == EVFILT_READ && reg_take(g_reads, &g_nreads, fd, &c))
                ready_push(c);
            else if (events[i].filter == EVFILT_WRITE && reg_take(g_writes, &g_nwrites, fd, &c))
                ready_push(c);
        }
#elif MOJO_HAVE_EPOLL
        ensure_kq();
        struct epoll_event events[16];
        int timeout_ms = -1;
        if (tsp) {
            uint64_t total_ns = (uint64_t)tsp->tv_sec * 1000000000ull + (uint64_t)tsp->tv_nsec;
            timeout_ms = (int)((total_ns + 999999) / 1000000); /* round up to ms */
        }
        int n = epoll_wait(g_epoll_fd, events, 16, timeout_ms);
        for (int i = 0; i < n; i++) {
            int fd = events[i].data.fd;
            uint32_t ev = events[i].events;
            MojoCoro *c;
            if ((ev & EPOLLIN) && reg_take(g_reads, &g_nreads, fd, &c)) {
                ready_push(c);
                /* Re-arm for oneshot */
                struct epoll_event ev2;
                ev2.events = EPOLLIN | EPOLLET | EPOLLONESHOT;
                ev2.data.fd = fd;
                epoll_ctl(g_epoll_fd, EPOLL_CTL_MOD, fd, &ev2);
            }
            if ((ev & EPOLLOUT) && reg_take(g_writes, &g_nwrites, fd, &c)) {
                ready_push(c);
                /* Re-arm for oneshot */
                struct epoll_event ev2;
                ev2.events = EPOLLOUT | EPOLLET | EPOLLONESHOT;
                ev2.data.fd = fd;
                epoll_ctl(g_epoll_fd, EPOLL_CTL_MOD, fd, &ev2);
            }
        }
#endif
        drain_due_timers();
    }
}

/* Drive one coroutine (already started, e.g. via __mojo_gen_new_0-style
   construction wrapped as a MojoCoro) to completion synchronously --
   asyncio.run(f())'s bridge: schedule it ready, run the loop, then read
   its return value off the caller's own handle. */
void __mojo_async_run(MojoCoro *c)
{
    __mojo_async_schedule_ready(c);
    __mojo_async_run_until_complete();
}
