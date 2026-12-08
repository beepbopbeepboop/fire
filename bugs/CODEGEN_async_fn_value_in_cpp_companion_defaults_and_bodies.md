# CODEGEN: a compiled async function as a value inside the C++20 companion still spells its bare csym (generator-signature defaults + coroutine-body reads)

Filed from the part-1 fix of the contextlib `_exit_wrapper`
captured-callback split (which landed the `_funcptr_` redirect for async
values on the C side and the `calls_shared._callable_value_symbol` `cxx`
arm; pinned by `test_async_fn_as_value.py`). Two companion-side spellings
of "the async function `f` as a value" were measured still broken there; they
are outside part 1's named scope (its repro is a sync-side value) and need
their own pass.

## Measured state (2026-12-08, this tree, MOJO_CORO=cpp)

Both repros compile via `gimple_codegen.compile_to_gimple_with_cpp` and
inspect the generated `.cpp`:

1. **Generator-signature default.** A compiled generator whose parameter
   default IS a compiled async function:

   ```python
   async def known_cb(x):
       return x

   def g(x, f=known_cb):
       yield x
   ```

   The generator's runtime-signature registration emits

   ```cpp
   extern "C" int64_t known_cb_9f63a2 (int64_t);          // dangling: defined nowhere
   _df[1] = (int64_t)(intptr_t)(void *)known_cb_9f63a2;    // the bare csym
   ```

   — an undefined symbol at link. Source:
   `mojo/backend_gimple/cpp_async.py::_cpp_sig_default_word` answers a
   generator default with `<base>_start` (its `_generator_api` arm) but has
   no async arm, so an async default falls into the ordinary-function arm
   (`@@CSYM:<name>@@`, resolved to the bare csym at assembly in
   `module_gen.py` ~7058, with the extern registered in the preamble).

   **Why a naive mirror arm there does not fix it (measured):** wrapping
   `_cpp_sig_default_word` shows `_async_api` and `_supported_async` are
   BOTH EMPTY at generator-signature time even when the async function
   precedes the generator in source — generator units are generated before
   the async registration passes populate those maps. (An identical
   membership arm was tried and measured unreachable.) The fix needs
   DEFERRED resolution, like `@@CSYM@@` itself: e.g. a placeholder the
   assembly point (`module_gen.py` ~7058, where the maps are final)
   resolves to `<base>_start` when the name is a registered async
   function. Care: `@@CSYM:<name>@@` also appears in CALL position
   (`cpp_core.py` ~6216 `_cpp_call_ex`, and the `val.startswith('@@CSYM:')`
   checks ~9368/9400); resolving an async name to `_start` in call
   position is semantically "construct the coroutine frame", which is
   what a plain call to an async function means, but each such site must
   be audited before sharing the resolution.

2. **Coroutine-body read.** An async function read as a value INSIDE a
   compiled async body:

   ```python
   async def known_cb(x):
       return x

   async def caller(x):
       f = known_cb
       return x
   ```

   The companion emits `f = _root_globals.known_cb;` — a module-global
   read of a field that is not the function's address. Source: the
   IdentExpr-in-coroutine-body lowering in `cpp_core.py` (~3352) redirects
   a generator name used as a value to its `<base>_start` word via
   `_cpp_sig_default_word`, but the gate is `_generator_api`-only, so an
   async name falls through to the global-read arm. Note the overlap with
   part 3 of the contextlib split (capture visibility inside a nested
   unit): coordinate before changing the body-read gates, and keep this
   doc's shape (a top-level async name read in another top-level async
   body) distinct from part 3's (a captured callable).

## Next step

1. Generator-signature defaults: add the deferred async resolution at the
   `@@CSYM@@` assembly point (or a sibling placeholder resolved there),
   audit the call-position `@@CSYM@@` sites, and pin with a build+run
   test in the style of `test_gimple_generator_runner.py` (generator with
   an async-function default, called by keyword through its `_start`
   address so the signature word is actually consumed).
2. Coroutine-body reads: extend the `cpp_core.py` ~3352 value gate to
   registered async names (answering the `<base>_start` word) once part
   3's capture-visibility work settles the surrounding gates; pin with a
   build+run async-runner case (`f = known_cb` inside an async body, then
   the word driven/awaited per parts 2/3).

## Done when

Both repros above build, link and run under `MOJO_CORO=cpp` with the
async value reaching the consumer as its `_start` word (no bare-csym
spelling, no `_root_globals.<asyncfn>` read), each pinned by the named
build+run test in its step.
