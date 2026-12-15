#ifndef MOJO_ASYNC_RUNTIME_H
#define MOJO_ASYNC_RUNTIME_H
/*
 * mojo_async_runtime.h / .cpp — Step A (toolchain/runtime scaffolding) of the
 * compiled-path async/await codegen project, which follows directly on from
 * the compiled-generator project (see BACKLOG-CODEGEN.md / commits 70e08ae
 * through 11631d1).
 *
 * This is deliberately proof-of-mechanism ONLY: nothing in gimple_codegen.py
 * emits calls into this header yet (that's Step B). This is a real C++20
 * coroutine scheduler — a ready queue, a monotonic-clock timer min-heap, and
 * a kqueue-based reactor scaffold — exercised only by hand-written C++ test
 * code (test_async_runtime_scaffold.py), proven through the REAL project
 * build system (build_config.find_gxx() + mojo.link_executable(cxx=True)),
 * exactly mirroring how the generator project's Milestone A
 * (test_mixed_cpp_link.py) proved its own toolchain plumbing before any real
 * codegen touched it.
 *
 * Calling convention: a `std::coroutine_handle<>` is exactly a wrapped
 * pointer to the compiler-allocated coroutine frame (this is the exact same
 * observation the generator codegen's MojoGenerator* convention relies on —
 * see _gen_cpp_generator_unit's docstring in gimple_codegen.py) so the
 * `extern "C"` boundary below represents a handle as a plain `void*`
 * (`.address()` / `from_address()`), never a C++ type, so that a future
 * mixed C/C++ build (an ordinary -fgimple C translation unit produced by
 * gimple_codegen.py) can eventually call these functions without needing to
 * know anything about C++ coroutines.
 *
 * Threading model: single-threaded, cooperative — exactly like the
 * semantics `async def`/`await` need. There is no locking anywhere in this
 * scaffold; it is not meant to be called from more than one thread.
 */

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* A type-erased coroutine-handle address (std::coroutine_handle<>::address()
 * on the C++ side; from_address() reconstructs it before .resume()). */
typedef void *mojo_coro_handle;

/* Reset all queues/reactor state to empty. Safe to call multiple times;
 * mojo_async_run_until_complete() also works correctly without an explicit
 * init call (lazy first-use initialization), this is provided mainly so
 * tests can get a clean slate between cases. */
void mojo_async_init(void);

/* Release the kqueue fd (if one was ever created) and clear all queues.
 * Not required for correctness of a single run, but keeps repeated test
 * runs within one process from leaking kqueue fds. */
void mojo_async_shutdown(void);

/* Current CLOCK_MONOTONIC time in nanoseconds — the same clock/units the
 * timer queue is keyed by, exposed so callers can compute absolute wake
 * times (mojo_async_now_ns() + delay_ns) without needing <time.h> plumbing
 * of their own. */
uint64_t mojo_async_now_ns(void);

/* Push a coroutine handle onto the ready queue — it will be resumed the
 * next time the run loop drains the ready queue. */
void mojo_async_schedule_ready(mojo_coro_handle h);

/* Schedule a coroutine handle to become ready at absolute time
 * wake_time_ns (CLOCK_MONOTONIC, same clock as mojo_async_now_ns()). This is
 * the primitive a hand-written `co_await mojo_sleep_for(...)` awaiter's
 * `await_suspend` uses to arm the wakeup. */
void mojo_async_schedule_timer(mojo_coro_handle h, uint64_t wake_time_ns);

/* --- kqueue reactor scaffold ---
 *
 * Proof-of-mechanism only (full Mojo-level socket I/O is Step F of this
 * project, explicitly out of scope here): registers interest in a fd
 * becoming readable/writable, waking the given coroutine handle exactly
 * once (one-shot, like EV_ONESHOT) when kevent() reports it ready. The run
 * loop folds these registrations into the same wait as the timer queue's
 * next deadline (the standard "timer deadline as the kevent timeout"
 * pattern), so a coroutine can be waiting on a timer and a fd at the same
 * time and whichever fires first wins.
 */

/* Register interest in fd becoming readable. When ready, h is moved to the
 * ready queue and the registration is automatically removed (one-shot). */
void mojo_async_register_read(int fd, mojo_coro_handle h);

/* Register interest in fd becoming writable. Same one-shot semantics. */
void mojo_async_register_write(int fd, mojo_coro_handle h);

/* Cancel any pending read/write registration for fd (e.g. on early
 * cancellation/timeout of an await). Safe to call even if fd has no
 * pending registration. */
void mojo_async_cancel(int fd);

/* Run the scheduler until the ready queue, timer queue, and reactor
 * registrations are ALL empty. Drains the ready queue (resuming each
 * handle — which may itself schedule more ready/timer/reactor work), and
 * whenever the ready queue empties out but there is still timer or reactor
 * work pending, blocks (via kevent, with a timeout derived from the next
 * timer deadline) until either the next timer is due or a registered fd
 * becomes ready, then loops. Returns once there is genuinely nothing left
 * to do. */
void mojo_async_run_until_complete(void);

/* --- Generic (promise-type-erased) resume/destroy ---
 *
 * For Mojo source that extracts a raw coroutine handle via
 * `Coroutine._take_handle()` and hands it to native code that will
 * resume/destroy it itself, later, on its own schedule (e.g.
 * std.gpu.host.DeviceContext.enqueue_cpu_function's `_coro_resume_fn`/
 * `_coro_destroy_fn` arguments to AsyncRT_DeviceContext_enqueueHostFunction,
 * below) — added alongside gimple_codegen.py's "detached async" codegen
 * path (the narrow shape: an `async def` with parameters allowed only when
 * its body never itself contains `await` and its only use at the call site
 * is `_take_handle()`; see _detached_async_quick_eligible's docstring).
 *
 * A C++20 coroutine's resume()/destroy() functions live INSIDE the
 * coroutine frame itself (the Itanium C++ coroutine ABI stores them
 * there) — std::coroutine_handle<>::from_address(h).resume()/.destroy()
 * reads them back out generically, with NO dependency on which concrete
 * promise type produced the handle. So, unlike the per-function
 * <base>_start/_value/_destroy trampolines gimple_codegen.py emits
 * elsewhere in this project (one set per compiled async/generator
 * function), ONE pair of these functions genuinely serves EVERY compiled
 * coroutine this codegen ever emits — this mirrors real Mojo's own
 * `_coro_resume_fn`/`_coro_destroy_fn` builtins (std.builtin.coroutine)
 * exactly, which gimple_codegen.py's lowering for the `_take_handle()`-
 * based external-dispatch call shape substitutes references to these two
 * functions for (rather than ever attempting to compile the real
 * `_coro_resume_fn`/`_coro_destroy_fn` Mojo source bodies themselves,
 * which use raw `__mlir_op.co.resume`/`co.destroy` ops this codegen has
 * no general lowering for — see coroutine.mojo's compiled output, which
 * already reduces those to inert "deferred: coroutine lowering not
 * modeled" stubs; letting THOSE stubs leak into this call path would
 * silently make `func()` never actually run).
 *
 * Handles are plain `int64_t` here (not `void*`), matching how this
 * codegen already represents AnyCoroutine/opaque handle values everywhere
 * else (see coroutine.mojo's compiled `_coro_resume_fn_...(int64_t)`). */
void mojo_coro_resume_generic(int64_t handle);
void mojo_coro_destroy_generic(int64_t handle);

/* --- Type-erased operations for a stored compiled-async handle ---
 *
 * A compiled `async def`'s handle crosses the extern "C" boundary as an
 * opaque word (MojoAsync * <-> int64_t), and once it is stored in a local
 * or a struct field the await site (`await c` / `await self.c`) no longer
 * knows statically WHICH compiled async function produced it -- so the
 * per-function `<base>_Awaiter` composition shape (which needs the
 * callee's concrete promise type) cannot be used there. Each compiled
 * async unit therefore registers, from its own `{base}_start` wrapper,
 * this record of type-erased operations on its handle at the moment the
 * handle is created; the one generic erased awaiter the codegen emits
 * into every async module (`_mojoasync_DynAwaiter`) looks the record up
 * by handle address and drives the handle through it:
 *
 *   is_done(handle)            -- has the coroutine reached final suspend?
 *   value_word(handle)         -- completed result as one int64_t word
 *                                 (a pointer result travels as its bits, a
 *                                 double result as its bit pattern, void
 *                                 as 0 -- the same word convention stored
 *                                 handles already use everywhere else)
 *   destroy(handle)            -- destroy the coroutine frame
 *   set_continuation(h, cont)  -- record the awaiting coroutine (a
 *                                 coroutine_handle<> address) on the
 *                                 callee's promise, exactly as the typed
 *                                 `<base>_Awaiter::await_suspend` does
 *   take_exc(h, tid, msg, obj) -- if the callee completed via an uncaught
 *                                 exception, copy its staged
 *                                 type_id/msg/obj out and return 1;
 *                                 otherwise return 0 without touching them.
 *                                 The caller rethrows it as a fresh
 *                                 _MojoCppExc in its own body, mirroring
 *                                 the typed awaiter's rethrow.
 *
 * The record is keyed by handle address in this runtime (the same shape
 * as the per-fd reactor maps above); a handle that was never registered
 * (an ordinary integer word, a handle minted by a path that bypasses
 * `{base}_start`) simply has no entry, and the erased awaiter then fails
 * loudly by throwing an untyped _MojoCppExc rather than returning a
 * bogus value -- there is deliberately no silent fallback.
 */
#ifdef __cplusplus
typedef bool mojo_dyn_bool_t;
#else
typedef _Bool mojo_dyn_bool_t;
#endif
typedef struct mojo_dyn_async_ops {
    mojo_dyn_bool_t (*is_done)(void *handle);
    int64_t (*value_word)(void *handle);
    void (*destroy)(void *handle);
    void (*set_continuation)(void *handle, void *continuation);
    mojo_dyn_bool_t (*take_exc)(void *handle, int64_t *type_id, char **msg, void **obj);
    /* Result-slot kind of the producing unit ('i'/'b'/'p'/'d'/'v'),
     * recorded at emission. Trailing so older aggregate initializers
     * (which zero-fill it) keep meaning the historical 'i' default.
     * Read by the await-through-value helper
     * (`__mojo_async_run_dyn_value` below) to refuse result kinds an
     * int64_t word cannot carry faithfully, loudly, instead of
     * reinterpreting bits. */
    char value_kind;
    /* 1 when the handle is a STACK-SWITCH coroutine (registered by
     * fire_coro_gen.c's trampolines): the generic DynAwaiter must not
     * schedule it on the C++ ready queue (resuming a MojoGenerator *
     * as a coroutine_handle is corruption) -- it drives it
     * synchronously via `__mojo_async_run_ss_gen` instead. */
    char is_stackswitch;
} mojo_dyn_async_ops_t;

void mojo_dyn_async_register(void *handle, const mojo_dyn_async_ops_t *ops);
const mojo_dyn_async_ops_t *mojo_dyn_async_lookup(void *handle);
void mojo_dyn_async_unregister(void *handle);

/* Await-through-value for a STACK-SWITCH coroutine body: call the
 * callable word through `mojo_dyn_call`, then drive whatever handle
 * comes back to completion and return its result word. A stack-switch
 * handle is driven with the native resume loop (wait-descriptors
 * forwarded on `cvar` exactly as the generated drive loops do); a
 * C++-coroutine handle is scheduled and the C++ scheduler drained
 * synchronously. A result kind other than plain int (or void) is
 * refused with a TypeError instead of reinterpreting its bits, as is
 * a handle neither registry knows and an async generator awaited as a
 * coroutine -- never a guessed drive. Declared here so generated
 * stack-switch bodies can call it; the definition lives below the
 * dyn-ops registry in fire_async_runtime.cpp. */
/* Parameters are `void *` (cast to the list/dict pointers at the
 * definition): this header is included beside fire_runtime.h, whose
 * anonymous-struct typedefs admit no compatible forward declaration. */
int64_t __mojo_async_run_dyn_value(int64_t cvar, int64_t fnword,
                                   void *args, void *kw);

/* Drive one stack-switch handle to completion from C++-coroutine
 * code (the DynAwaiter's stack-switch mode): the SS scheduler runs
 * it (timers included) under a local exception landing pad, so an
 * uncaught exception in the body is STAGED in the global exception
 * state for the caller's take_exc instead of longjmp-ing across the
 * C++ frame. Returns 1 when the handle completed, 0 when it parked
 * on something this synchronous drive cannot resolve. */
int64_t __mojo_async_run_ss_gen(int64_t handle);

/* `asyncio.create_task(<coro>)` / `asyncio.ensure_future(<coro>)` from
 * a compiled body (the cpp emitter's asyncio.create_task arm; the
 * module-member stub otherwise answered a silent 0 WITHOUT
 * evaluating the argument, dropping the task creation entirely --
 * measured in the a20n490 parking shape). Schedules the handle on
 * its own family's ready queue -- stack-switch handles on the
 * shared SS scheduler queue (`__mojo_async_task_schedule`), C++
 * handles on this scheduler's ready queue -- decided by the dyn-ops
 * registry first (exact, pointer-keyed) and the SS registered-kind
 * registry second, never by allocation shape -- and returns the
 * handle word as the task word. A word neither registry can prove
 * is a coroutine handle is refused with a TypeError by name (the
 * dyn-value helper's discipline), never scheduled by guessing from
 * its bits. */
int64_t __mojo_async_task_schedule_dyn(int64_t handle);

/* Future/Event awaitable-protocol shims (fire_coro_gen.c), declared
 * here for the generated .cpp bodies, which include this header:
 * `asyncio.Future()` / `asyncio.Event()` creation and the instance
 * methods (`set_result`/`done`/`result`/`set_exception`/`cancel`/
 * `set`/`is_set`/...) lower straight to these in cpp bodies, and
 * `await <future>` in a cpp body parks through
 * `__mojo_future_park_waiter` + reads back through
 * `__mojo_future_wait_result` (the cpp twin of the SS
 * `__mojo_async_await_future` path). `__mojo_future_is_handle` is
 * the DynAwaiter's family test at a stored-handle await site. */
int64_t __mojo_future_new(void);
int64_t __mojo_future_done(int64_t h);
int64_t __mojo_future_result(int64_t h);
void __mojo_future_set_result(int64_t h, int64_t val);
void __mojo_future_set_exception(int64_t h, int64_t exc_type, char *msg);
int64_t __mojo_future_exception(int64_t h);
int64_t __mojo_future_cancel(int64_t h);
int64_t __mojo_future_cancelled(int64_t h);
int64_t __mojo_event_new(void);
void __mojo_event_set(int64_t h);
int64_t __mojo_event_is_set(int64_t h);
void __mojo_event_clear(int64_t h);
int64_t __mojo_future_is_handle(int64_t h);
void __mojo_future_park_waiter(int64_t h, int64_t waiter);
int64_t __mojo_future_wait_result(int64_t h, int64_t *exc_type, char **exc_msg);

/* --- AsyncRT_DeviceContext_enqueueHostFunction(Range) ---
 *
 * DELIBERATE SYNCHRONOUS SIMPLIFICATION, not real GPU stream-ordered
 * dispatch — see bugs/CODEGEN_device_context_host_function_enqueue_
 * synchronous_stub.md for the full writeup. Real AsyncRT enqueues the
 * given host callback onto whichever GPU stream `device_ctx_handle`
 * names and returns immediately; the callback runs later, out-of-line,
 * once every op enqueued before it on that stream has completed. This
 * project's compiled path has no GPU stream model at all (building one is
 * a separate, much larger future project — see this project's own MSL/
 * Metal-offload long-term notes), so these stubs run the wrapped callback
 * SYNCHRONOUSLY, immediately, inline, before returning: call
 * resume_fn(handle) exactly once (the wrapped Mojo closure's whole body
 * has no internal suspension point — see
 * gimple_codegen.py's `_detached_async_quick_eligible` — so one resume()
 * genuinely drives it to completion, this is not merely "close enough"),
 * then destroy_fn(handle) to free the coroutine frame. This is honest for
 * every CURRENT call site (device_context.mojo's four `wrapper()`
 * closures, which only ever wrap a plain, synchronous host callback with
 * no awaits of its own) but is NOT a substitute for real ordered GPU
 * dispatch — a caller that actually depended on stream ordering relative
 * to other enqueued GPU work would observe different (wrong) behavior.
 * Returns NULL (success) always — matching this codegen's established
 * `_CString`/`_checked()` "NULL or an error message" convention — since a
 * purely local, synchronous function-pointer call has no real failure
 * mode to report here. */
const char *AsyncRT_DeviceContext_enqueueHostFunction(
    int64_t device_ctx_handle,
    void (*resume_fn)(int64_t),
    void (*destroy_fn)(int64_t),
    int64_t coro_handle);

const char *AsyncRT_DeviceContext_enqueueHostFunctionRange(
    int64_t device_ctx_handle,
    void (*resume_fn)(int64_t),
    void (*destroy_fn)(int64_t),
    const int64_t *coro_handles,
    int64_t count);

/* --- Intrinsic RAII guard for tempfile.TemporaryDirectory() inside async def ---
 * mkdtemp on enter (C init), rmtree on exit (C fini / C++ dtor).  Coexists with
 * plain C API (fopen, write, etc.): all operations use C library calls only,
 * never a C++ exception crosses the C boundary.  The C++ destructor runs when
 * the coroutine frame is destroyed, so cleanup survives an await inside the
 * body. */
typedef struct mojo_tempdir_guard_s {
    char *path; /* owned; set by init, freed by fini */
} mojo_tempdir_guard_t;

/* Create temp directory via mkdtemp(); write path into g->path. Returns 0 on
 * success, non-zero on failure. Never throws across the C boundary. */
int mojo_tempdir_guard_init(mojo_tempdir_guard_t *g);

/* Recursively remove directory at g->path using only C calls (opendir,
 * readdir, unlink, rmdir), then free g->path and zero it. Safe to call
 * multiple times (idempotent when g->path is NULL). */
void mojo_tempdir_guard_fini(mojo_tempdir_guard_t *g);

/* Return the bound path (str-valued) for `as d:`. Owned by guard; caller
 * must not free. Returns NULL if init never succeeded. */
const char *mojo_tempdir_guard_path(const mojo_tempdir_guard_t *g);

#ifdef __cplusplus
} /* extern "C" */
#endif

#ifdef __cplusplus
/* --- Async generator VALUES (C++ only) ---
 *
 * A compiled `async def f(): ... yield <int> ...` is a coroutine that the
 * generated translation unit drives through its own `_mojoasyncgen_<f>_impl`.
 * A value of that generator (`g = f()`, `self.gen = f()`) must be storable in
 * a plain int64_t word and advanceable by an `await anext(g)` whose consumer
 * does not know `f`'s static identity. The word is the address of a
 * `MojoAgen` box: a per-generator vtable of plain C-ABI thunks (emitted in the
 * generator's own unit, where the promise type is visible) plus the coroutine
 * frame's address.
 *
 * The thunks take and return only `void *` and `int64_t`, so the consumer
 * side (`MojoAgenAnext`) needs no knowledge of the promise type. The
 * exception channel stays the generator's own: `anext_result` rethrows a
 * staged `_MojoCppExc` (or the StopAsyncIteration it throws on exhaustion)
 * from the generator's translation unit, so the awaiting body catches it
 * exactly like any other compiled exception. */
#include <coroutine>
#include <cstdint>

struct MojoAgenVt {
    /* Make `caller` the frame's continuation and schedule the frame to run
     * until its next yield or completion; a finished frame schedules the
     * caller directly so `anext_result` reports the exhaustion. */
    void (*arm)(void *frame, void *caller);
    /* The value of the step `arm` ran: the yielded word, or a thrown
     * exception (a staged generator exception, or StopAsyncIteration). */
    int64_t (*anext_result)(void *frame);
    /* Destroy the coroutine frame. */
    void (*destroy)(void *frame);
    /* `aclose`, first half: make `caller` the continuation and resume the
     * frame with GeneratorExit staged at its suspension point, so its own
     * `except GeneratorExit` / `finally` bodies run. A frame that is done,
     * closed, or never started is not resumed; `caller` is scheduled at once. */
    void (*arm_close)(void *frame, void *caller);
    /* `aclose`, second half: the close's outcome. Returns normally when the
     * generator closed (it finished, or it let GeneratorExit out); rethrows an
     * exception its cleanup raised; raises RuntimeError if it yielded instead
     * of finishing. */
    void (*close_result)(void *frame);
    /* `athrow`, first half: make `caller` the continuation and resume the
     * frame with the given exception staged at its suspension point, so its
     * own matching `except` handler runs. The exception travels as the same
     * three words `_MojoCppExc` carries (type_id / msg / obj), type-erased so
     * this header needs no knowledge of the generated struct. A frame that is
     * done or closed is not resumed; `caller` is scheduled at once and
     * `athrow_result` reports StopAsyncIteration. A frame that never started
     * is closed without running its body, and `athrow_result` rethrows the
     * staged exception into the caller. */
    void (*arm_throw)(void *frame, void *caller, int64_t type_id, char *msg, void *obj);
    /* `athrow`, second half: the next yielded word when the generator caught
     * the exception and yielded; rethrows the exception when the generator
     * let it (or another one) propagate; raises StopAsyncIteration when the
     * generator finished (caught and returned, already done, or closed). */
    int64_t (*athrow_result)(void *frame);
};

struct MojoAgen {
    const MojoAgenVt *vt;
    void *frame;
};

/* A new box for one async generator value. Never freed yet: a generator
 * value has no owner-side destruction until aclose/ref-counting land. */
inline MojoAgen *mojo_agen_new(const MojoAgenVt *vt, void *frame) {
    return new MojoAgen{vt, frame};
}

/* The awaitable `await anext(g)` produces, over the word `g` holds. */
struct MojoAgenAnext {
    MojoAgen *g;
    bool await_ready() const noexcept { return false; }
    void await_suspend(std::coroutine_handle<> caller) noexcept {
        g->vt->arm(g->frame, caller.address());
    }
    int64_t await_resume() { return g->vt->anext_result(g->frame); }
};

inline MojoAgenAnext mojo_agen_anext(int64_t word) {
    return MojoAgenAnext{ reinterpret_cast<MojoAgen *>(static_cast<intptr_t>(word)) };
}

/* The awaitable `await g.aclose()` produces, over the word `g` holds. */
struct MojoAgenClose {
    MojoAgen *g;
    bool await_ready() const noexcept { return false; }
    void await_suspend(std::coroutine_handle<> caller) noexcept {
        g->vt->arm_close(g->frame, caller.address());
    }
    void await_resume() { g->vt->close_result(g->frame); }
};

inline MojoAgenClose mojo_agen_aclose(int64_t word) {
    return MojoAgenClose{ reinterpret_cast<MojoAgen *>(static_cast<intptr_t>(word)) };
}

/* The awaitable `await g.athrow(exc)` produces, over the word `g` holds and
 * the exception's three words (see `arm_throw` above). */
struct MojoAgenThrow {
    MojoAgen *g;
    int64_t type_id;
    char *msg;
    void *obj;
    bool await_ready() const noexcept { return false; }
    void await_suspend(std::coroutine_handle<> caller) noexcept {
        g->vt->arm_throw(g->frame, caller.address(), type_id, msg, obj);
    }
    int64_t await_resume() { return g->vt->athrow_result(g->frame); }
};

inline MojoAgenThrow mojo_agen_athrow(int64_t word, int64_t type_id, char *msg, void *obj) {
    return MojoAgenThrow{ reinterpret_cast<MojoAgen *>(static_cast<intptr_t>(word)), type_id, msg, obj };
}
#endif /* __cplusplus */

#endif /* MOJO_ASYNC_RUNTIME_H */
