# CODEGEN_contextlib_exit_wrapper_captured_callback-part1: constructing an imported stdlib class inside a compiled coroutine body

Part 1 of the replan of `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`.
The original doc's `_exit_wrapper` shape (a sync factory returning a nested
`async def` that awaits a captured callable) is already landed (commits
c72e611cf, 307bacb04, 34c22b86f; `test_async_fn_as_value.py`,
`test_await_callable_param.py`, `test_await_captured_callable.py` all pass).
This part is what remains between that shape and the real
`contextlib.AsyncExitStack` code path.

## Goal

A compiled coroutine body may construct a class imported from another module
(`AsyncExitStack()` with `from contextlib import AsyncExitStack`) instead of
refusing it as an unresolved callee.

## Current behaviour (measured 2026-12-09)

```python
import asyncio
from contextlib import AsyncExitStack

async def on_exit(tag, code):
    print("exited", tag, code)

async def run_one():
    async with AsyncExitStack() as stack:
        stack.push_async_callback(on_exit, "x", 7)
        print("body")

def main():
    asyncio.run(run_one())
```

`MOJO_CORO=cpp` refuses the whole module, falling back to source:

```
run_one: a call to unresolved callee 'AsyncExitStack(...)' is not supported
in a compiled generator/coroutine body (...)
```

The refusal is raised at `mojo/backend_gimple/cpp_core.py` (~line 6930, the
end of the callee resolution in the coroutine-body call lowering). Its own
comment names this exact gap: a foreign-module struct constructor
(`Pair(name, value)`) "isn't in THIS module's struct_field_types and the ctor
branch above can't fire".

## Root cause

The coroutine-body ctor branch resolves a constructor only through the
current module's `struct_field_types`. A class defined in an imported module
(here `contextlib.AsyncExitStack`, a plain Python class whose base
`_BaseExitStack` is also foreign) is not in that table, so the call falls
through to the refusal.

## Acceptance

- The test below passes: the program prints `body` then `exited x 7`, the same
  as CPython.
- No new refusal is introduced for the same-module struct constructor case.

## Next step

1. Find where the ctor branch consults `struct_field_types` for the current
   module (grep `_cpp_exc_ctor_value` and the ctor branch just above the
   refusal in `cpp_core.py`).
2. Make the lookup also consult the imported module's class table (the same
   mechanism that resolves a cross-module call to a known imported function),
   so a foreign class's constructor is recognised as a constructor, not a
   bare C identifier.
3. Re-run the test. If the next refusal names a method of `AsyncExitStack`
   (`push_async_callback`, `__aenter__`/`__aexit__`), that is a separate
   shape: file it as the next part rather than widening this one.

## Done when

Quick test (cheap: 0.0 GB, a few seconds, one program through the async harness):

```
python3 test_await_imported_class_ctor.py
```

It exits 0 with `1 passed, 0 failed` when fixed. It is currently red, which is
the reproduction; it is not registered in `tools/suite.py`.

## Status (2026-12-09): planning round — the next step is blocked on a decision

Nothing landed in code. The guide below replaces the Next step above, whose
step 2 rests on a premise that measurement disproved.

### Measured

- `python3 test_await_imported_class_ctor.py` → red, refusal text as quoted
  above (raised at `mojo/backend_gimple/cpp_core.py` ~6945, after the
  `_cpp_exc_ctor_value` branch ~6926).
- The coroutine ctor branch is `_cpp_is_struct_ctor_call`
  (`cpp_core.py` 389-398): it fires only when `e.func.name in
  gen.struct_field_types`. Its caller is at `cpp_core.py` ~6512.
- Same program, plain (non-async) function, through
  `gimple_codegen.compile_to_gimple_with_cpp` (do_imports=False): NO refusal;
  C output is 26107 bytes. The ordinary path lowers `AsyncExitStack()` through
  `mojo/backend_gimple/emit_calls.py:10748` `_lower_opaque_ctor`, which emits
  an OPAQUE value (the args, first one as int64_t). A coroutine body must not
  copy that: it would produce a non-object and every later method call would
  fail at run time.
- The same async program with `do_imports=True`: STILL refused with the same
  message. So the class is not in `struct_field_types` even when imports are
  inlined. Cause: `gimple_codegen.py:7973` `_dep_sources_texts` deliberately
  skips stdlib sources ("cas.stdlib_fingerprint() already covers every stdlib
  file"), and `contextlib` is a stdlib module. There is no imported class
  table to consult in either pipeline; the premise of Next step 2 is wrong.
- The acceptance output (`body` / `exited x 7`) also needs
  `stack.push_async_callback(...)` and the `async with` protocol
  (`__aenter__`/`__aexit__`) on the constructed object. Next step 3 predicted
  this; it is certain, not a contingency. So the constructor alone cannot turn
  the quick test green.

### Decision needed (the user's, or the controller's)

How does a compiled coroutine body hold an instance of a STDLIB class whose
definition is not inlined?

- **A. Inline the stdlib class into the TU.** Let `_dep_sources_texts` /
  `do_imports` pull `contextlib` (and its base `_BaseExitStack`) in as
  ordinary structs, so the existing struct ctor, method, and `__aexit__`
  paths apply. Cost: stdlib code is compiled into every user TU that touches
  it; the CAS key must then fingerprint those stdlib files, which
  `_dep_sources_texts` currently excludes on purpose. Needs a measured
  byte-size and compile-time reading before committing to it.
- **B. Cross-TU class ABI.** The stdlib dylib exports the class's `__init__`
  and method symbols, and the coroutine emitter calls them through a declared
  layout read from the module's struct table (the `_struct_method_csym` route).
  Smaller TU, but it needs a new artifact (the exported layout) and a
  stable-ABI promise for stdlib classes.
- **C. Keep it refused, permanently.** Accept that stdlib class construction in
  coroutines stays an honest refusal, and retarget the quick test at the
  source-fallback result. Cheapest, and it makes the bug a known limit rather
  than a fix. The doc's acceptance would then be rewritten, not met.

**Recommendation: A, after one measurement.** Compile a single-TU program with
`contextlib` inlined and record C size and wall time against the current
baseline. If the cost is small, A is the only option that gives real object
semantics with no new ABI. If it is large, B. C is the fallback only if the
user rules out both.

### Implementation plan (once A or B is chosen)

Part 1 — constructor: teach the coroutine ctor branch (`cpp_core.py` ~6512) to
recognise a constructor of a class whose struct entry arrives from the chosen
mechanism; keep the refusal (~6945) for every class still absent. Same-module
constructor behaviour must not change.

Part 2 — methods of the foreign class (`push_async_callback`, `__aenter__`,
`__aexit__`). This is the NEXT PART, filed separately once Part 1 lands, per
Next step 3. Do not widen Part 1 to cover it.

Tests:
- `test_await_imported_class_ctor.py` (the Done-when test): passes only when
  Parts 1 and 2 are both in.
- A same-module constructor regression test, in the same file or next to
  `test_await_captured_callable.py`, showing the same-module ctor still lowers.
- For Part 1 alone: a test asserting that a foreign class whose table is not
  available still refuses with the current message (the honest-refusal
  guard), so the refusal cannot be silently removed.

Gate note: the integrator runs `compile_stdlib.py` / `build_stdlib_dylib.py`
for any change that touches `cpp_core.py` or `gimple_codegen.py`, and the
`skip <module>:` count must not rise (option A changes what stdlib modules
are inlined, so it will be the first place that count moves).

### Measurement (2026-12-09, option-A cost reading)

Program: `contextlib._BaseExitStack` + `contextlib.AsyncExitStack` copied
verbatim from CPython 3.14 into one TU, with the module-level names they use
(`from collections import deque`, `_sentinel = object()`, and
`contextlib._lookup_special`), plus a sync `main` that builds and uses one.
Compiled with `gimple_codegen.compile_to_gimple_with_cpp(src,
do_imports=False, filename="inline.mojo")` under `tools/memslot.py --gb 8`.
The filename must not end in `.py`: `unknown_decl_check.check_module` skips
`.py` names, so a `.py` filename hides unresolved names and gives a false green.
The first attempt (no helpers, `.py` filename) reported OK for that reason;
it is not evidence.

Result: OK, 0.74 s, peak 0.1 GB. GIMPLE text 132,503 bytes (`ci`),
companion `.cpp` 17,006 bytes. Lowered, not opaque: `AsyncExitStack` 243
occurrences in `ci`, `__aexit__` 39, `_BaseExitStack` 74, `push_async_callback` 9.
Baseline comparison: a 10-line same-file class lowers to 30,548 bytes of `ci`.
So the stdlib class adds roughly 100 KB of GIMPLE text per TU that uses it.

Not measured: the gcc compile of the emitted C, and the final binary size.
The next round must take that before the cost of option A is settled.

### Measurement (2026-12-09, gcc cost of the inlined TU)

Same inlined TU as above (`.tmp/inline.mojo`, 3.15 contextlib source extracted
with `ast`, `contextlib.py` lines for `_lookup_special`, `_sentinel`,
`_BaseExitStack`, `AsyncExitStack`). Front end: 0.71 s, 0.1 GB,
`ci` 131,576 bytes, companion `cpp` 17,006 bytes.

- `gcc-mp-15 -fgimple -O0 -g0 -I runtime -fPIC -x c inline.ci -c`: 0.73 s wall,
  50,360-byte object. The `.ci` must be fed with `-x c`; without it gcc
  treats the file as a linker input and emits no object.
- `g++-mp-15 -std=c++20 -I runtime -c inline.cpp`: 1.27 s wall, 17,592-byte object.

Total extra per TU that uses the class: about 2.0 s wall, about 68 KB of
object code, before linking. Nothing else measured (binary size after link is
still open, and is the integrator's to confirm).

Reading: this is small enough for option A. The recommendation is now
settled as **A**; option B needs a new exported-layout artifact and is not
justified by a cost that is this low. Option C stays the fallback only if the
CAS/skip-count gate in the integrator run rejects A.

Next round (executes A; no further investigation needed for this step):
1. `gimple_codegen.py` `_dep_sources_texts` (~7973): stop skipping the stdlib
   module when the importing module names it, so its sources are fingerprinted
   and its classes reach `struct_field_types` (confirm with the `do_imports=True`
   repro: the refusal should disappear for the ctor).
2. `cpp_core.py` `_cpp_is_struct_ctor_call` (389-398) and the caller (~6512)
   then recognise `AsyncExitStack` as a struct ctor with no change to the
   same-module path.
3. Part 2: `push_async_callback`, `__aenter__`, `__aexit__` on the foreign
   class. The Done-when test needs this, so it is in the same landing if the
   refusals say so; otherwise file it as the next part and stop there.
4. Quick tests: `python3 test_await_imported_class_ctor.py` (Done-when),
   plus `python3 test_await_captured_callable.py` for the same-module ctor
   regression. Integrator gate: `skip <module>:` count must not rise.

### Status (2026-12-09, later): option A is unreachable as written — decision needed

Re-check before any code change. The "inline the stdlib class" plan above
assumes `contextlib` is a source module the compiler can resolve. It is not:

- `imports.resolve_source('contextlib')` → `None`.
- `module_loader.ModuleLoader().resolve_module_path('contextlib')` →
  `ValueError: Only stdlib and test imports supported` (contextlib is not under
  `STDLIB_PATH`, `new-modular/Mojo/stdlib`, and there is no `std/contextlib*`).
- `module_loader.host_shim_source('contextlib')` → `None`. The only in-tree
  contextlib is `formal/hostmods/contextlib.mojo` (formal proofs, `nullcontext`
  only), not a runtime shim.
- `emit_resolve.py` answers a bare CPython stdlib name from the embedded
  `is_stdlib_module` table, i.e. OPAQUE. That is why the plain-function path
  lowers `AsyncExitStack()` to `_lower_opaque_ctor`, not to a struct.

So the measured 0.74 s / 132 KB reading was for a hand-copied TU, which the
real import path never produces. The `_dep_sources_texts` stdlib skip is also
irrelevant, because `contextlib` never reaches that scan. Option A needs a
NEW resolver for CPython `Lib/` sources, which the existing design deliberately
does not have. Option B needs a dylib reflection table for a module that is not
built into any dylib. Neither is a one-line lookup fix.

### Decision needed (controller / user)

Where does `contextlib.AsyncExitStack` come from for the compiler?

1. **Hand-port a runtime shim `std/contextlib.mojo`** (the established
   host-module pattern). Write `AsyncExitStack`/`_BaseExitStack` in Mojo the
   compiler can compile. Then the existing stdlib path applies: stdlib-dylib
   `skip <module>:` and stdlib-syntax gates. Part 2 (`push_async_callback`,
   `__aenter__`, `__aexit__`) is then ordinary Mojo methods. Biggest, cleanest.
2. **New CPython-source resolver** for allowlisted `Lib/` modules, inlined into
   the TU (the measured option A). Needs a resolver, a CAS fingerprint of the
   CPython source, and a rule for when inlining duplicates a symbol.
3. **Keep the refusal** and retarget the Done-when test at the refusal text.
   The doc's acceptance is then rewritten, not met.

Under 1 this round would land the shim plus Part 1 ctor recognition. Under 2 it
would land the resolver first. Under 3 it would land only the test change. No
code is changed in this round.

### Status (2026-12-10): decision made — option 1, hand-ported Mojo std shim

The user chose option 1 on 2026-12-10.

Plan for the executing round (claim this doc; one bug per round):

1. Hand-port `std/contextlib.mojo`: `_BaseExitStack`, `AsyncExitStack`
   (and the module-level names they use, e.g. `_sentinel`,
   `_lookup_special` if the port needs them), written in the subset the
   compiler already accepts, following the established host-module
   pattern (cf. `formal/hostmods/contextlib.mojo`, which today carries
   `nullcontext` only — extend/merge there or in `std/`, wherever the
   runtime shim registration actually reads from; confirm with
   `module_loader.host_shim_source` before writing).
2. Register the shim so `from contextlib import AsyncExitStack` in a
   compiled coroutine body resolves the class (the acceptance shape
   above) instead of refusing as an unresolved callee.
3. Part 2 (same landing only if the refusals say so; otherwise file as
   the next part): `push_async_callback`, `__aenter__`, `__aexit__` on
   the shim class.
4. Tests: `python3 test_await_imported_class_ctor.py` (Done-when) plus
   a same-module-ctor regression (`test_await_captured_callable.py`).
   Integrator gate: stdlib compile; the `skip <module>:` count must
   not rise (a new stdlib module is first-class there, not a skip).

Sequencing note (2026-12-10): inner part 7 (instance `__call__` in a
coroutine body) was claimed and worked first; this part is next.
