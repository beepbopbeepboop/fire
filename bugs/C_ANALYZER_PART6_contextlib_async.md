# PART 6 — contextlib async / coroutine codegen in `cpp_async.py` (Issue 4)

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`
(**Issue 4**).
**Scope:** one commit per concrete sub-item (Part 6 may split). **Depends
on:** nothing for link; Part 3 helps `filter_forward`/`set` only.

## Objective

contextlib async/coroutine support in `mojo/backend_gimple/cpp_async.py`.
**NOT started.** Known + unmeasured pieces; honest "not fixed."

## Known facts (from bug doc; not re-measured this round)

- `frame.f_locals` / `f_settrace` **refusal** in async/coroutine codegen.
- `@contextlib.asynccontextmanager`, `contextvars`, async-generator
  machinery cited. 
- async/coroutine cluster has pre-existing `expect=` jobs in
  `tools/suite.py` (`coroutine`/`x86`, e.g. `CODEGEN_ab_native_fails`;
  `formal-*`); also the `unknown type name 'MojoGenerator'` pre-existing
  family. Honest scope needed.
- `_UnsupportedGeneratorShape` for unknown callees inside compiled
  generators/coroutines is the refusal mechanism (Part 3 exemplifies
  `set(...)`).
- `filter_forward` refusal is `set(...)`, **not** async-specific.
- Link-mode 4th coroutine-code source (`_compile_imported_module`
  capture; `_dropped_companion_cpp`; `compile_linked`'s `cpp_code` /
  `_link_objects`) already handles coroutine **linking**; this Part is
  about codegen eligibility, not linking.

## Implementation plan (must first SCOPE, then chunk)

1. **Scope sweep (own small round).** Run `test_gimple_generator_runner`
   + `test_async_*` + `coroutine` inventory; grep `cpp_async.py` for
   `f_locals`/`f_settrace`/`asynccontextmanager`/`contextvars`; collect
   `_cpp_refusal_reasons` on the c-analyzer + a minimal contextlib async
   repro. Output a ranked list. **Do not edit code in this round.**
2. **Chunk by construct** (one commit each): `f_locals`, `f_settrace`,
   `asynccontextmanager`, `contextvars`, async-gen, etc. Each chunk:
   reproduce → `_UnsupportedGeneratorShape` site → implement → test.
3. Keep honest refusal where a construct is genuinely unsupported (don't
   silence); update `expect=` markers only with reasons.

## Files / functions

- `mojo/backend_gimple/cpp_async.py`; `cpp_core.py`; `cpp_calls.py`;
  `_UnsupportedGeneratorShape`; `_supported_async`/`_supported_async_gen`.
- `mojo/middle/comptime.py`; `fire_async_runtime.*`; contextlib shim.

## Tests

per-chunk repro + `test_gimple_generator_runner` + `test_async_*`; NOT
`make gate` (owner runs; `coroutine` bucket noted). shared gate; dangling
refs. 

## Honest unknowns

Full extent unmeasured. Which items are "refusal" vs "wrong code". No fix
claimed; Part 6 explicitly **not started**.
