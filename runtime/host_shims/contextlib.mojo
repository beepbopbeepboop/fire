"""Host-side stand-in for CPython's `contextlib` on the COMPILED path.

Registered in `module_loader.py`'s `_HOST_SHIM_SOURCES` under the canonical
name `contextlib`, so a compiled program's `from contextlib import
AsyncExitStack` (or `import contextlib`) inlines THIS source — the way
`runtime/host_shims/std_gpu_host.mojo` stands in for `std.gpu.host` — instead
of answering the bare CPython stdlib name opaquely. The interpreter does not
consult that table (`host_shim_source` has no caller in `myinterpreter.py`),
so interpreted programs keep seeing CPython's own `contextlib` module and
this file changes nothing for them.

WHY THIS EXISTS
---------------
CPython's `contextlib` is not a resolvable source module for this compiler
(there is no `std/contextlib` in the Mojo stdlib checkout, and the loader
refuses non-`std` names), so every compiled use of it used to degrade:
`AsyncExitStack()` inside a compiled coroutine body refused the whole module
("unresolved callee 'AsyncExitStack(...)'"), and in a plain function it
lowered to an opaque stub whose callbacks never ran. The class is small
enough to hand-port in the subset the compiler already accepts, which is
what this file is for the names below. The acceptance shape is the
`contextlib` inner/`_exit_wrapper` program family: build an `AsyncExitStack`
in a coroutine, `push_async_callback` an async callable with arguments, and
have the callbacks awaited in reverse order on exit.

SCOPE — WHAT IS HERE, AND THE SUBSET SHAPES IT RESTS ON
------------------------------------------------------
* `nullcontext(enter_result)` — `__enter__` hands back the stored result;
  `__exit__` never suppresses.
* `suppress(*exceptions)` — `__exit__` answers whether the raised exception
  type is one of the registered ones, which is CPython's whole meaning.
* `closing(thing)` — `__enter__` hands back `thing`; `__exit__` calls its
  `close()` (zero arguments, CPython's arrangement).
* `ExitStack` — the sync twin: `__enter__`/`__exit__`, `callback` (sync
  callbacks with arguments, run LIFO), `pop_all`. Registered callbacks are
  stored as zero-argument closures closing over the callback and its packed
  arguments — CPython's own `_create_cb_wrapper` shape — so the exit path
  never has to call through a stored `(callback, args, kwds)` triple.
* `AsyncExitStack` — the async twin: `__aenter__`/`__aexit__`, `aclose`,
  `push_async_callback` (async callbacks, awaited LIFO on exit, decorator
  return value = the callback), `callback` (sync callbacks wrapped so they
  run at the same LIFO point), `pop_all`. Each registered async callback is
  wrapped in a zero-argument `async def _run` closing over the callback and
  its packed `*args`/`**kwds` (CPython's `_create_async_cb_wrapper`), stored
  as a callable word, and awaited through `_run_word` — the one shape the
  compiled coroutine emitter dispatches through `mojo_dyn_call` for a word
  that arrived out of a container. Popping the word is a SYNC method
  (`_pop_word`) because list `pop()` is lowered by the ordinary GIMPLE path
  and not by the C++ coroutine emitter; `_pop_word` answers 0 for "empty",
  which no callable word `push_async_callback` can store ever is.

WHAT IS DELIBERATELY NOT HERE — AND WHY EACH OMISSION IS HONEST
----------------------------------------------------------------
* `push` / `enter_context` / `enter_async_context` — registering a foreign
  object's bound `__exit__`/`__aexit__` method as a value. The compiled
  emitter has no spelling for taking a bound method of an untyped parameter
  as a callable word today, and a shim that stored the OBJECT and called
  `obj.__exit__(...)` at unwind time would need the exception details the
  compiled `async with` lowering does not thread through `__aexit__` calls
  that take arguments (the exception path of `async with` is unimplemented;
  `__aexit__` here receives the three details and the callbacks run
  regardless, never suppressing — CPython's `push_async_callback`/
  `callback` are likewise documented "cannot suppress exceptions").
  Omitting the names makes a program that uses them refuse at compile time
  rather than run with a silently wrong unwind.
* `contextmanager` / `asynccontextmanager` / `ContextDecorator` /
  `AbstractContextManager` / `aclosing` / `redirect_stdout` /
  `redirect_stderr` / `chdir` — decorators over generator functions and
  stream/filesystem redirection are separate compiler shapes (the
  `@contextlib.contextmanager` spelling is already special-cased by name in
  the coroutine eligibility pass and does not consult this module). Adding
  inert versions here would shadow those working spellings with stubs.
* `_BaseExitStack`, `_create_*_cb_wrapper`, `_push_exit_callback`,
  `_lookup_special`, `_sentinel` — CPython's internal structure. The
  semantics above do not need them; the two stacks are written flat here
  rather than sharing a base, because class inheritance is not a shape the
  compiled subset relies on.

The formal backend does not read this file: `formal/hostmods/contextlib.mojo`
is that path's own `contextlib` (search-root resolution in `formal/imports.py`
never lists `runtime/host_shims/`), and its docstring records why the formal
one-word model cannot carry an exit stack at all. The two files are
deliberate counterparts, not duplicates to merge.
"""


async def _run_word(w):
    """Await one stored zero-argument async callback word.

    `w` is a callable-word PARAMETER, which is the shape
    `_cpp_dyn_call_expr` dispatches through `mojo_dyn_call`; a word popped
    out of a list inside the awaiting body is not registered as a callable
    local there, so the pop happens in the sync `_pop_word` and the await
    happens here."""
    await w()


class nullcontext:
    """`contextlib.nullcontext(enter_result=None)`."""

    def __init__(self, enter_result=None):
        self.enter_result = enter_result

    def __enter__(self):
        return self.enter_result

    def __exit__(self, exc_type, exc, tb):
        return False


class suppress:
    """`contextlib.suppress(*exceptions)`."""

    def __init__(self, *exceptions):
        self._exceptions = exceptions

    def __enter__(self):
        return None

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            return False
        return exc_type in self._exceptions


class closing:
    """`contextlib.closing(thing)` — call `thing.close()` on exit."""

    def __init__(self, thing):
        self.thing = thing

    def __enter__(self):
        return self.thing

    def __exit__(self, exc_type, exc, tb):
        self.thing.close()
        return False


class ExitStack:
    """`contextlib.ExitStack` (sync callbacks LIFO; cannot suppress)."""

    def __init__(self):
        self._callbacks = []

    def __enter__(self):
        return self

    def _pop_word(self) -> Int:
        if self._callbacks:
            return self._callbacks.pop()
        return 0

    def __exit__(self, exc_type, exc, tb):
        while True:
            w = self._pop_word()
            if w == 0:
                break
            w()
        return False

    def callback(self, callback, *args, **kwds):
        """Registers an arbitrary callback and arguments; returns the
        callback, so it doubles as a decorator (CPython's arrangement)."""

        def _run():
            callback(*args, **kwds)

        self._callbacks.append(_run)
        return callback

    def pop_all(self):
        """Transfer all registered callbacks into a new ExitStack."""
        new_stack = ExitStack()
        new_stack._callbacks = self._callbacks
        self._callbacks = []
        return new_stack


class AsyncExitStack:
    """`contextlib.AsyncExitStack`: async callbacks are awaited LIFO on
    exit; nothing here suppresses an exception."""

    def __init__(self):
        self._callbacks = []

    def push_async_callback(self, callback, *args, **kwds):
        """Registers an arbitrary coroutine function and arguments; returns
        the callback, so it doubles as a decorator. The callback is wrapped
        in a zero-argument async closure over the packed arguments — the
        shape `_run_word` awaits."""

        async def _run():
            await callback(*args, **kwds)

        self._callbacks.append(_run)
        return callback

    def callback(self, callback, *args, **kwds):
        """Registers an arbitrary (sync) callback and arguments; returns the
        callback. Wrapped in an async closure so it runs at its LIFO point
        during the unwind, interleaved with the async callbacks."""

        async def _run():
            callback(*args, **kwds)

        self._callbacks.append(_run)
        return callback

    def _pop_word(self) -> Int:
        if self._callbacks:
            return self._callbacks.pop()
        return 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        while True:
            w = self._pop_word()
            if w == 0:
                break
            await _run_word(w)
        return False

    async def aclose(self):
        """Immediately unwind the context stack."""
        while True:
            w = self._pop_word()
            if w == 0:
                break
            await _run_word(w)

    def pop_all(self):
        """Transfer all registered callbacks into a new AsyncExitStack."""
        new_stack = AsyncExitStack()
        new_stack._callbacks = self._callbacks
        self._callbacks = []
        return new_stack
