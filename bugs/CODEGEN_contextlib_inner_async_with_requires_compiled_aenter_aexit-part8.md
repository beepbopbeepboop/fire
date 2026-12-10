# CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part8: a variadic capturing async closure called through its returned word misbinds `*args`/`**kwds`

Part 8 of the split replan of
`bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`.
Parts 1–6 are landed. Part 7 (instance `__call__` spelling in a
coroutine body) lands the `d(foo)` == `d.__call__(foo)` equivalence;
this part is the distinct runtime defect that equivalence exposed:
the SAME failure occurs for the member spelling and for every
factory kind, so it is not part 7's defect.

## Goal

```mojo
import asyncio

def make(func):
    async def inner(*args, **kwds):
        return await func(*args, **kwds)
    return inner

async def foo(a, b):
    return a + b

async def main_co():
    decorated = make(foo)
    v = await decorated(20, 22)
    print(v)

def main():
    asyncio.run(main_co())
```

prints `42\n`, matching CPython. The contextlib shape
(`class Dec: def __call__...` with `async def inner(*args, **kwds)`)
is the same program through an instance-method factory and must
print `42\n` as well.

## Current behaviour (measured 2026-12-10)

The program compiles but fails at run time:

```
Unhandled exception: TypeError: object is not iterable
  mojo_args_extend_word -> mojo_iter_word -> mojo_iter_boxed_list (raise)
  inside _mojoasync_make_inner_impl's dyn-call lambda
```

Reproduced identically for: module-function factory, `@staticmethod`
factory, instance-method factory, and `__call__` reached by member
or instance spelling. A fixed-parameter `inner(a, b)` works in
every one of those shapes.

## Root cause (measured in the generated C++)

`{base}_make_closure` (`mojo/backend_gimple/cpp_async.py`, the
closure-value block of `_gen_cpp_async_unit`, ~line 3853) returns
`mojo_bound_method_new(tramp, env)` where the trampoline is

```cpp
static int64_t {base}_tramp (void *_env, int64_t _a0, int64_t _a1) {
    return (int64_t)(intptr_t){base}_start ((MojoList *)(intptr_t)_a0,
                                            (MojoDict *)(intptr_t)_a1, _e->func);
}
```

i.e. the trampoline expects the PACKED pair `(_start`'s own
`*args`/`**kwds` slots), but the generic dispatchers feed a bound
method USER arguments positionally: `mojo_dyn_call`'s plain-fnptr
path and `mojo_fnptr_call_N`'s bound-method path call
`tramp(env, 20, 22)`, so `_start` receives `20` as its `MojoList *`
`*args` and the later `mojo_args_extend_word` on it raises
"object is not iterable".

The block's existing `_own_variadic` guard (meant to keep the bare
`_start` value for a variadic own signature, per its comment) can
never fire: it tests `param_ctypes` names for a leading `*`, but
`param_ctypes` construction strips the stars (`pn[1:]` / `pn[2:]`,
~line 3070), so a `*args` parameter arrives named `args`.

## Acceptance

Both programs above (module factory; contextlib `Dec.__call__`
shape) compile and print `42\n`. A fixed-leading-parameter variant
(`async def inner(a, b, *args, **kwds)` that ignores the tail,
awaited as `w(20, 22, 99)`) also prints `42\n`.

## Done when

`python3 test_codegen_async_variadic_closure_call.py` — new file,
not registered in `tools/suite.py`. Reuse `_build_async_program`
from `test_regress_codegen_async_with_aenter_boxed.py`; assert
exact stdout for the three shapes above. The fixed-parameter
closure tests (`test_await_captured_callable.py`,
`test_async_fn_as_value.py`) and inner part 7's
`test_codegen_async_instance_dunder_call.py` must still pass, and
non-variadic closure emission (`{base}_tramp`/`{base}_make_closure`
for a fixed-parameter inner) must be unchanged.

## Implementation notes

- Detect the variadic own signature from the RAW `fn.params` names
  (star-prefixed), in the same closure-value block: `n_fixed` =
  leading non-star parameters, `kind` = 0 (`*` only), 1 (both),
  2 (`**` only) — the `MojoVarargFn` kind spelling
  (`runtime/fire_runtime.h`).
- For a variadic unit with captures, no mutating captures, and
  `n_fixed <= 4`, wrap the word with
  `mojo_vararg_fn_new(tramp, env, n_fixed, kind, 1)` instead of
  `mojo_bound_method_new(...)`. The existing trampoline signature
  `(env, fixed..., packed, k)` already matches
  `_mojo_vararg_invoke`'s `has_env` calling convention
  (`runtime/fire_runtime.c`): it packs the tail into a fresh
  `MojoList`/dict and calls `fn(env, fixed..., packed, k)`, which
  is what the trampoline casts back and forwards to `_start`.
  Both generic dispatch paths then route correctly:
  `mojo_dyn_call`'s `mojo_is_vararg_fn` arm and
  `mojo_fnptr_call_N`'s vararg arm. Check the word's other
  consumers (callable predicate, word free/destroy dispatch)
  accept a vararg word where they accepted a bound-method word.
- `n_fixed > 4` keeps today's bound-method emission (the runtime
  invoke caps fixed parameters at 4); note the limitation in the
  code comment rather than widening the runtime here.
- Keep the bare-`_start` fallback for mutating captures exactly
  as today.

## Out of scope

- A NON-capturing variadic async function used as a bare `_start`
  value and called through the word (no `make_closure` exists to
  wrap; separate shape).
- More than 4 fixed leading parameters before `*args`.
- Variadic closures with mutating captures.

## Status (2026-12-10)

Filed from measurement. Not started.
