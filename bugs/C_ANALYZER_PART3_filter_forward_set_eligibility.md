# PART 3 — `filter_forward` `_UnsupportedGeneratorShape`: `set(...)` in a compiled generator

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`
(+ Part 2).
**Scope:** one commit. **Depends on:** nothing for link; **feeds** Part 2
runtime.

## Objective

`c_analyzer/match.py::filter_forward` is refused as a compiled generator
because its body calls an **unresolved callee `set(...)`**. Goal: make
`public = set()` (and any `set` construction/usage inside compiled
generators/coroutines) supported, so `filter_forward` becomes
cpp-eligible; **OR** if `set` is genuinely out of scope, keep the honest
WEAK stub (link already fixed in `fc35a24`) and say so.

## Verified facts

Measured on a clean official `Tools/c-analyzer` copy:

```
_UnsupportedGeneratorShape:
  filter_forward: a call to unresolved callee 'set(...)' is not supported
  in a compiled generator/coroutine body (not a builtin this emitter
  supports, a known module-level/imported function, a same-module struct
  constructor, or a declared callable-value local).
```

`filter_forward` body (`c_analyzer/match.py`): `public = set()`, then
`public.add(item.id)`, `item.id in public`. The known-supported set
operations exist elsewhere (`KIND.DECLS`, `_KIND` etc.), but the **`set()`
constructor call inside a compiled generator** isn't recognized. Note
read_table's own refusal (Part 1) is unmeasured separately.

## Root cause

The compiled-generator expression/call lowering in
`mojo/backend_gimple/cpp_async.py` (and `cpp_core.py`/`cpp_calls.py`)
doesn't treat `set` (no-arg constructor) as a known builtin/callee inside a
coroutine body, raising `_UnsupportedGeneratorShape`. (`set` outside
generators is supported.)

## Implementation plan

1. Locate where `_UnsupportedGeneratorShape` is raised for unknown callees
   in compiled generators (`cpp_async.py`; search `'is not supported in a
   compiled generator'`). 
2. Add `set` as a supported callee for the no-arg form `set()`, lowering
   to `mojo_set_new`/the same `MojoSet *` empty constructor used outside
   generators (check `fire_runtime.c` `mojo_set_*`; the `MojoSet *` value
   used for `KIND.DECLS`). `.add` and `in` on `MojoSet *` inside the
   coroutine need the same lowering as outside.
3. If `set` support in coroutines is too broad, **minimal scope:** accept
   only `set()` with no args + `.add(x)` + `in`. 
4. Re-test `filter_forward` `_cpp_refusal_reasons` empty + `_mojogen_*`
   emitted + runtime == CPython. 

## Files / functions

- `mojo/backend_gimple/cpp_async.py`; `mojo/backend_gimple/cpp_core.py`;
  `mojo/backend_gimple/cpp_calls.py`; `_UnsupportedGeneratorShape`.
- `mojo/middle/exprtypes.py` `_cpp_expr_*`; `fire_runtime.c` `mojo_set_*`.
- `mojo/backend_gimple/module_gen.py::_gmp_refuse_or_stub_generators`
  (no longer stub `filter_forward`).

## Tests

- `filter_forward` in consumer build→link→run == CPython (`markpublic`
  True/False). 
- regression: `set()`/`.add`/`in` inside a `yield` function.
- shared gate; `test_gimple_generator_runner` A/B; `coroutine` bucket
  (NOT run as gate by agents — say so; owner runs gate).

## Honest unknowns

Exact `_UnsupportedGeneratorShape` site; whether `set` needs general
coroutine-set support or just no-arg `set()`. Whether read_table shares
this root (Part 1 step 1 measures).
