/*
 * mojo_async_runtime.cpp — implementation of the Step A scheduler scaffold.
 * See mojo_async_runtime.h for the design rationale and extern "C" contract.
 *
 * Compiled with g++ -std=c++20 (via build_config.find_gxx()), the same
 * toolchain path the generator project's Milestone A
 * (test_mixed_cpp_link.py) proved out. Nothing in the rest of the project
 * links this in yet — that is Step B, once gimple_codegen.py actually emits
 * `async def`/`await` codegen that needs it.
 */
#include "fire_async_runtime.h"

#include <coroutine>
#include <queue>
#include <vector>
#include <unordered_map>
#include <unordered_set>

#include <stdio.h>
#include <time.h>
#include <unistd.h>
#include <sys/types.h>
#include <sys/time.h>
#include <errno.h>
#include <string.h>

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

namespace {

struct TimerEntry {
    uint64_t wake_time_ns;
    mojo_coro_handle handle;
};

/* Min-heap by wake_time_ns: std::priority_queue is a max-heap by default, so
 * the comparator is inverted (a > b means "a sorts after b", i.e. later
 * wake times are "smaller priority" / come out last). */
struct TimerLater {
    bool operator()(const TimerEntry &a, const TimerEntry &b) const {
        return a.wake_time_ns > b.wake_time_ns;
    }
};

struct ReactorReg {
    mojo_coro_handle handle;
};

std::vector<mojo_coro_handle> g_ready;
/* Handles currently sitting in g_ready. mojo_async_schedule_ready is
 * idempotent while a handle is queued: queueing the same handle twice
 * would resume it twice with no suspension in between (prematurely
 * resuming a coroutine that re-suspended on a timer, or resuming a
 * completed one -- both UB for std::coroutine_handle) -- and the
 * dynamic-await path legitimately re-schedules a handle that a
 * create_task-style producer already queued (the continuation is
 * registered by the awaiter, the wakeup must not be duplicated). */
std::unordered_set<mojo_coro_handle> g_queued;
std::priority_queue<TimerEntry, std::vector<TimerEntry>, TimerLater> g_timers;
std::unordered_map<int, ReactorReg> g_read_regs;
std::unordered_map<int, ReactorReg> g_write_regs;
/* Type-erased per-handle operations for stored compiled-async handles
 * (`await c` / `await self.c`) -- see mojo_dyn_async_ops_t in the header.
 * Keyed by coroutine-frame address; an entry lives from the handle's
 * `{base}_start` registration until the erased awaiter that consumed it
 * unregisters it (immediately before destroying the frame). */
std::unordered_map<void *, mojo_dyn_async_ops_t> g_dyn_async_ops;

#if MOJO_HAVE_KQUEUE
int g_kq = -1;

int ensure_kqueue() {
    if (g_kq < 0) {
        g_kq = kqueue();
    }
    return g_kq;
}
#elif MOJO_HAVE_EPOLL
int g_epoll_fd = -1;

int ensure_epoll() {
    if (g_epoll_fd < 0) {
        g_epoll_fd = epoll_create1(EPOLL_CLOEXEC);
    }
    return g_epoll_fd;
}
#endif

void resume_handle(mojo_coro_handle h) {
    std::coroutine_handle<>::from_address(h).resume();
}

bool reactor_has_registrations() {
    return !g_read_regs.empty() || !g_write_regs.empty();
}

/* Move every timer whose deadline has already passed onto the ready queue.
 * Called right after mojo_async_now_ns() advances (either because we just
 * woke from a kevent() wait, or because the ready-queue drain loop above
 * took long enough that a timer became due without any wait at all). */
void drain_due_timers() {
    uint64_t now = mojo_async_now_ns();
    while (!g_timers.empty() && g_timers.top().wake_time_ns <= now) {
        mojo_async_schedule_ready(g_timers.top().handle);
        g_timers.pop();
    }
}

} // namespace

extern "C" {

void mojo_async_init(void) {
    g_ready.clear();
    g_queued.clear();
    g_dyn_async_ops.clear();
    while (!g_timers.empty()) {
        g_timers.pop();
    }
    g_read_regs.clear();
    g_write_regs.clear();
#if MOJO_HAVE_KQUEUE
    if (g_kq >= 0) {
        close(g_kq);
        g_kq = -1;
    }
#elif MOJO_HAVE_EPOLL
    if (g_epoll_fd >= 0) {
        close(g_epoll_fd);
        g_epoll_fd = -1;
    }
#endif
}

void mojo_async_shutdown(void) {
    mojo_async_init();
}

uint64_t mojo_async_now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

void mojo_async_schedule_ready(mojo_coro_handle h) {
    if (!h) return;
    if (g_queued.count(h)) return;
    g_queued.insert(h);
    g_ready.push_back(h);
}

void mojo_async_schedule_timer(mojo_coro_handle h, uint64_t wake_time_ns) {
    g_timers.push(TimerEntry{wake_time_ns, h});
}

void mojo_async_register_read(int fd, mojo_coro_handle h) {
#if MOJO_HAVE_KQUEUE
    ensure_kqueue();
    struct kevent kev;
    EV_SET(&kev, fd, EVFILT_READ, EV_ADD | EV_ONESHOT, 0, 0, NULL);
    kevent(g_kq, &kev, 1, NULL, 0, NULL);
    g_read_regs[fd] = ReactorReg{h};
#elif MOJO_HAVE_EPOLL
    ensure_epoll();
    struct epoll_event ev;
    ev.events = EPOLLIN | EPOLLET | EPOLLONESHOT;
    ev.data.fd = fd;
    epoll_ctl(g_epoll_fd, EPOLL_CTL_ADD, fd, &ev);
    g_read_regs[fd] = ReactorReg{h};
#endif
}

void mojo_async_register_write(int fd, mojo_coro_handle h) {
#if MOJO_HAVE_KQUEUE
    ensure_kqueue();
    struct kevent kev;
    EV_SET(&kev, fd, EVFILT_WRITE, EV_ADD | EV_ONESHOT, 0, 0, NULL);
    kevent(g_kq, &kev, 1, NULL, 0, NULL);
    g_write_regs[fd] = ReactorReg{h};
#elif MOJO_HAVE_EPOLL
    ensure_epoll();
    struct epoll_event ev;
    ev.events = EPOLLOUT | EPOLLET | EPOLLONESHOT;
    ev.data.fd = fd;
    epoll_ctl(g_epoll_fd, EPOLL_CTL_ADD, fd, &ev);
    g_write_regs[fd] = ReactorReg{h};
#endif
}

void mojo_async_cancel(int fd) {
#if MOJO_HAVE_KQUEUE
    if (g_kq >= 0) {
        struct kevent kevs[2];
        int n = 0;
        if (g_read_regs.count(fd)) {
            EV_SET(&kevs[n++], fd, EVFILT_READ, EV_DELETE, 0, 0, NULL);
        }
        if (g_write_regs.count(fd)) {
            EV_SET(&kevs[n++], fd, EVFILT_WRITE, EV_DELETE, 0, 0, NULL);
        }
        if (n > 0) {
            kevent(g_kq, kevs, n, NULL, 0, NULL);
        }
    }
#elif MOJO_HAVE_EPOLL
    if (g_epoll_fd >= 0) {
        if (g_read_regs.count(fd) || g_write_regs.count(fd)) {
            epoll_ctl(g_epoll_fd, EPOLL_CTL_DEL, fd, NULL);
        }
    }
#endif
    g_read_regs.erase(fd);
    g_write_regs.erase(fd);
}

void mojo_async_run_until_complete(void) {
    for (;;) {
        /* Drain the ready queue fully first — resuming a handle may itself
         * call mojo_async_schedule_ready/_timer/_register_* synchronously,
         * so re-check emptiness on every iteration rather than snapshotting
         * a size up front. */
        while (!g_ready.empty()) {
            mojo_coro_handle h = g_ready.front();
            g_ready.erase(g_ready.begin());
            /* Unmark BEFORE resuming: the resumed coroutine may
             * legitimately re-queue itself (or be re-queued by an
             * awaiter it wakes) during this resume. */
            g_queued.erase(h);
            resume_handle(h);
        }

        if (g_timers.empty() && !reactor_has_registrations()) {
            break; /* genuinely nothing left to do */
        }

        /* Fold the next timer deadline into the kevent()/epoll_wait() wait timeout — the
         * standard reactor pattern: block until whichever comes first, a
         * registered fd becoming ready or the next timer firing. If there
         * are no timers at all, wait indefinitely (NULL timeout) until a
         * reactor event arrives. */
        struct timespec ts_timeout;
        struct timespec *timeoutp = nullptr;
        if (!g_timers.empty()) {
            uint64_t now = mojo_async_now_ns();
            uint64_t wake = g_timers.top().wake_time_ns;
            uint64_t delta = (wake > now) ? (wake - now) : 0;
            ts_timeout.tv_sec = (time_t)(delta / 1000000000ull);
            ts_timeout.tv_nsec = (long)(delta % 1000000000ull);
            timeoutp = &ts_timeout;
        }

#if MOJO_HAVE_KQUEUE
        /* Even a purely timer-driven wait (no fds registered at all) goes
         * through kevent() on a lazily-created, empty kqueue: it behaves
         * exactly like a plain timed sleep in that case (0 events, returns
         * once the timeout elapses), which keeps exactly one wait code path
         * for both "just sleeping" and "waiting on a reactor event too". */
        ensure_kqueue();
        struct kevent events[16];
        int n = kevent(g_kq, NULL, 0, events, 16, timeoutp);
        for (int i = 0; i < n; i++) {
            int fd = (int)events[i].ident;
            if (events[i].filter == EVFILT_READ) {
                auto it = g_read_regs.find(fd);
                if (it != g_read_regs.end()) {
                    mojo_async_schedule_ready(it->second.handle);
                    g_read_regs.erase(it);
                }
            } else if (events[i].filter == EVFILT_WRITE) {
                auto it = g_write_regs.find(fd);
                if (it != g_write_regs.end()) {
                    mojo_async_schedule_ready(it->second.handle);
                    g_write_regs.erase(it);
                }
            }
        }
#elif MOJO_HAVE_EPOLL
        ensure_epoll();
        struct epoll_event events[16];
        int timeout_ms = -1;
        if (timeoutp) {
            uint64_t total_ns = (uint64_t)timeoutp->tv_sec * 1000000000ull + (uint64_t)timeoutp->tv_nsec;
            timeout_ms = (int)((total_ns + 999999) / 1000000); /* round up to ms */
        }
        int n = epoll_wait(g_epoll_fd, events, 16, timeout_ms);
        for (int i = 0; i < n; i++) {
            int fd = events[i].data.fd;
            uint32_t ev = events[i].events;
            if (ev & EPOLLIN) {
                auto it = g_read_regs.find(fd);
                if (it != g_read_regs.end()) {
                    mojo_async_schedule_ready(it->second.handle);
                    g_read_regs.erase(it);
                    /* Re-arm for oneshot */
                    struct epoll_event ev2;
                    ev2.events = EPOLLIN | EPOLLET | EPOLLONESHOT;
                    ev2.data.fd = fd;
                    epoll_ctl(g_epoll_fd, EPOLL_CTL_MOD, fd, &ev2);
                }
            }
            if (ev & EPOLLOUT) {
                auto it = g_write_regs.find(fd);
                if (it != g_write_regs.end()) {
                    mojo_async_schedule_ready(it->second.handle);
                    g_write_regs.erase(it);
                    /* Re-arm for oneshot */
                    struct epoll_event ev2;
                    ev2.events = EPOLLOUT | EPOLLET | EPOLLONESHOT;
                    ev2.data.fd = fd;
                    epoll_ctl(g_epoll_fd, EPOLL_CTL_MOD, fd, &ev2);
                }
            }
        }
#endif

        drain_due_timers();
    }
}

/* --- Intrinsic RAII guard --- */
#include <stdlib.h>
#include <string.h>
#include <dirent.h>
#include <sys/stat.h>
#include <unistd.h>

/* Recursive rmtree using only C calls (no C++ exceptions). */
static int _rmtree_recursive(const char *path) {
    DIR *d = opendir(path);
    if (!d) return -1;
    struct dirent *entry;
    while ((entry = readdir(d)) != NULL) {
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0)
            continue;
        char sub[4096];
        int n = snprintf(sub, sizeof(sub), "%s/%s", path, entry->d_name);
        if (n < 0 || (size_t)n >= sizeof(sub)) { closedir(d); return -1; }
        struct stat st;
        if (stat(sub, &st) != 0) { closedir(d); return -1; }
        if (S_ISDIR(st.st_mode)) {
            if (_rmtree_recursive(sub) != 0) { closedir(d); return -1; }
        } else {
            if (unlink(sub) != 0) { closedir(d); return -1; }
        }
    }
    closedir(d);
    return rmdir(path);
}

int mojo_tempdir_guard_init(mojo_tempdir_guard_t *g) {
    if (!g) return -1;
    g->path = NULL;
    char tmpl[] = "/tmp/mojo_tmp_XXXXXX";
    char *res = mkdtemp(tmpl);
    if (!res) return -1;
    g->path = strdup(res);
    return (g->path != NULL) ? 0 : -1;
}

void mojo_tempdir_guard_fini(mojo_tempdir_guard_t *g) {
    if (!g) return;
    if (g->path) {
        _rmtree_recursive(g->path);
        free(g->path);
        g->path = NULL;
    }
}

const char *mojo_tempdir_guard_path(const mojo_tempdir_guard_t *g) {
    return (g && g->path) ? g->path : NULL;
}

/* --- C++ RAII wrapper (destructor runs on frame destroy) --- */
namespace {
class TempDirGuardCpp {
    mojo_tempdir_guard_t g_;
public:
    TempDirGuardCpp() { mojo_tempdir_guard_init(&g_); }
    ~TempDirGuardCpp() { mojo_tempdir_guard_fini(&g_); }
    const char* path() const { return mojo_tempdir_guard_path(&g_); }
    TempDirGuardCpp(const TempDirGuardCpp&) = delete;
    TempDirGuardCpp& operator=(const TempDirGuardCpp&) = delete;
};
}

/* --- End intrinsic guard --- */

/* --- Generic (promise-type-erased) resume/destroy — see the doc comment
 * on these two in mojo_async_runtime.h. */

void mojo_coro_resume_generic(int64_t handle) {
    if (handle == 0) return;
    std::coroutine_handle<>::from_address(
        reinterpret_cast<void *>(handle)).resume();
}

void mojo_coro_destroy_generic(int64_t handle) {
    if (handle == 0) return;
    std::coroutine_handle<>::from_address(
        reinterpret_cast<void *>(handle)).destroy();
}

/* --- Type-erased operations for a stored compiled-async handle ---
 * See the mojo_dyn_async_ops_t doc comment in the header. Registration
 * happens exactly once per handle, from the producing unit's
 * `{base}_start` wrapper; re-registering the same address (a fresh
 * frame allocated where a destroyed one used to live) simply replaces
 * the stale record. */

void mojo_dyn_async_register(void *handle, const mojo_dyn_async_ops_t *ops) {
    if (!handle || !ops) return;
    g_dyn_async_ops[handle] = *ops;
}

const mojo_dyn_async_ops_t *mojo_dyn_async_lookup(void *handle) {
    auto it = g_dyn_async_ops.find(handle);
    if (it == g_dyn_async_ops.end()) return nullptr;
    return &it->second;
}

void mojo_dyn_async_unregister(void *handle) {
    g_dyn_async_ops.erase(handle);
}

/* --- AsyncRT_DeviceContext_enqueueHostFunction(Range) — deliberate
 * synchronous stub, see the doc comment on these two in
 * mojo_async_runtime.h and bugs/CODEGEN_device_context_host_function_
 * enqueue_synchronous_stub.md. */

const char *AsyncRT_DeviceContext_enqueueHostFunction(
        int64_t /*device_ctx_handle*/,
        void (*resume_fn)(int64_t),
        void (*destroy_fn)(int64_t),
        int64_t coro_handle) {
    resume_fn(coro_handle);
    destroy_fn(coro_handle);
    return nullptr;
}

const char *AsyncRT_DeviceContext_enqueueHostFunctionRange(
        int64_t /*device_ctx_handle*/,
        void (*resume_fn)(int64_t),
        void (*destroy_fn)(int64_t),
        const int64_t *coro_handles,
        int64_t count) {
    for (int64_t i = 0; i < count; ++i) {
        resume_fn(coro_handles[i]);
        destroy_fn(coro_handles[i]);
    }
    return nullptr;
}

} /* extern "C" */
