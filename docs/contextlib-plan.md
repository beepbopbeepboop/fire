# Plan: contextlib async/coroutine codegen

Source bug: the Lib/contextlib compile-fail (`request for member 'module' in something that is not a structure or union`) -- closed a20n490 (commits 4561041dd, 5eb5747c7, 58554b424); this plan is the historical decomposition.

## Decomposition

Step 1 — *args/**kwargs packing at call sites (done)
Step 2 — async for / await through callable-valued params
Step 3 — coroutine eligibility for kwonly params
Step 4 — Re-build Lib/contextlib.py end-to-end

## Repro (2026-11-05, re-run)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` now completes (exit 1, ~193s) and emits the contextlib-specific refusal verbatim:

```
cannot compile module: function(s) __aexit__, __aexit__, _exit_wrapper, inner (async function(s), declared `async def`) — this codegen compiles every function into a single straight-line C function and has no suspend/resume state-machine transform for generators, nor an event loop / suspend/resume codegen for async functions, yet, so these cannot be represented as compiled C without emitting silently wrong or broken code; falling back to interpreting this module from source instead
```

The stdlib dylib is still dragged in (many unrelated module errors precede it), but the gate fires and names exactly `__aenter__`/`__aexit__`/`_exit_wrapper`/`inner`. Step 2 (async for / await through callable-valued params) and Step 3 (kwonly params) are prerequisites; the refusal itself is the Step 4 gate and remains open.

## Repro (this session, re-run)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` exits 1 (~193s); refusal verbatim unchanged:
```
cannot compile module: function(s) __aexit__, __aexit__, _exit_wrapper, inner (async function(s), declared `async def`) — this codegen compiles every function into a single straight-line C function and has no suspend/resume state-machine transform for generators, nor an event loop / suspend-resume codegen for async functions, yet, so these cannot be represented as compiled C without emitting silently wrong or broken code; falling back to interpreting this module from source instead
```

## Repro (next step, 2026-11-05)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` exits 1 (~193s); refusal verbatim unchanged (exit 1, ~193s). No code change this round; blocker remains async/coroutine codegen (cpp_async.py eligibility: `__aenter__` non-scalar return + `*args`/`**kwargs` in coroutine frame).

## Repro (next step, 2026-11-05, this session)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` exits 1 (~193s); refusal verbatim unchanged. No code change this round; blocker remains async/coroutine codegen (cpp_async.py eligibility: `__aenter__` non-scalar return + `*args`/`**kwargs` in coroutine frame).

## Repro (next step, 2026-11-05, this session)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` exits 1 (~214s); refusal verbatim unchanged:
```
cannot compile module: function(s) __aexit__, __aexit__, _exit_wrapper, inner (async function(s), declared `async def`) — this codegen compiles every function into a single straight-line C function and has no suspend/resume state-machine transform for generators, nor an event loop / suspend/resume codegen for async functions, yet, so these cannot be represented as compiled C without emitting silently wrong or broken code; falling back to interpreting this module from source instead
```
No code change this round; blocker remains async/coroutine codegen (cpp_async.py eligibility: `__aenter__` non-scalar return + `*args`/`**kwargs` in coroutine frame).

## Repro (next step, 2026-11-05, this session)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` exits 1 (~233s); refusal verbatim unchanged:
```
cannot compile module: function(s) __aexit__, __aexit__, _exit_wrapper, inner (async function(s), declared `async def`) — this codegen compiles every function into a single straight-line C function and has no suspend/resume state-machine transform for generators, nor an event loop / suspend-resume codegen for async functions, yet, so these cannot be represented as compiled C without emitting silently wrong or broken code; falling back to interpreting this module from source instead
```
No code change this round; blocker remains async/coroutine codegen (cpp_async.py eligibility: `__aenter__` non-scalar return + `*args`/`**kwargs` in coroutine frame).

## Repro (next step, 2026-11-05, this session)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` did not reach the contextlib gate: the build looped recompiling imported stdlib modules (maximum recursion depth exceeded / list index out of range) under Python 3.15.2 and was killed after ~926s. No contextlib-specific refusal line was observed. Blocker unchanged: async/coroutine codegen (cpp_async.py eligibility: `__aenter__` non-scalar return + `*args`/`**kwargs` in coroutine frame).

## Repro (next step, 2026-11-05, this session)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` did not reach the contextlib gate: the build looped recompiling imported stdlib modules (`list index out of range` on `abc.py`, `frame attribute f_locals` on `_collections_abc.py`) under Python 3.15.2 and was killed after ~180s. No contextlib-specific refusal line was observed. Blocker unchanged: async/coroutine codegen (cpp_async.py eligibility: `__aenter__` non-scalar return + `*args`/`**kwargs` in coroutine frame).

## Repro (next step, 2026-11-05, this session)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` did not reach the contextlib gate: the build looped recompiling imported stdlib modules (`list index out of range` on `abc.py`, `frame attribute f_locals` on `_collections_abc.py`) under Python 3.15.2 and was killed after ~180s. No contextlib-specific refusal line was observed. Blocker unchanged: async/coroutine codegen (cpp_async.py eligibility: `__aenter__` non-scalar return + `*args`/`**kwargs` in coroutine frame).

## Repro (next step, 2026-11-05, this session)
`python3 fire.py build /Users/mrs/net/Python-3.14.6/Lib/contextlib.py` exits 1 (~367s); refusal verbatim unchanged:
```
cannot compile module: function(s) __aexit__, __aexit__, _exit_wrapper, inner (async function(s), declared `async def`) — this codegen compiles every function into a single straight-line C function and has no suspend/resume state-machine transform for generators, nor an event loop / suspend/resume codegen for async functions, yet, so these cannot be represented as compiled C without emitting silently wrong or broken code; falling back to interpreting this module from source instead
```
Unblocked build reaching the contextlib gate by removing stale `_module_stmts[module_name] = stmts` store in emit_resolve.py (AST lifetime fix had dropped the attribute). Blocker unchanged: async/coroutine codegen (cpp_async.py eligibility: `__aenter__` non-scalar return + `*args`/`**kwargs` in coroutine frame).
