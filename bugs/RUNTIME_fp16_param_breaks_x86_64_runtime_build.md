# RUNTIME: `__fp16` parameter declarations break every x86_64 fire_runtime build on an Apple-clang host

## Symptom, measured 2026-12-11 (master 6ecdfabe9, worktree work-10438)

    clang -arch x86_64 -c runtime/fire_runtime.c -o /dev/null -O2
    runtime/fire_runtime.h:1164:34: error: parameters cannot have __fp16 type; did you forget * ?
    runtime/fire_runtime.c:2884:34: error: parameters cannot have __fp16 type; did you forget * ?

Two errors, both the `mojo_half_to_bits(__fp16 v)` declaration (header) and
its definition (.c). The same source compiled natively (arm64): 0 errors.

Everything that reaches `formal/link.py::get_runtime_object_path("x86_64")`
fails the same way. Repro of the full chain:

    python3 -c "import formal.x86_64_endtoend_test as E; E.B.compile_formal('formal/examples/list_literal_index.mojo', prove=False, check=False, arch='x86_64')"

    formal/build.py:2639 compile_formal
    formal/build.py:1759 _codegen_and_link
    formal/macho.py:350  build_macho_from_object
    formal/link.py:200   get_runtime_object_path -> RuntimeError

## What changed, and why it was invisible until now

Commit `5472e2f40` ("codegen: to_bits/_to_bits_signed on Float16/BFloat16
scalars", 2026-12-11 18:36 PST) added the narrow-float scalar plumbing that
spells half precision as `__fp16` in C: `mojo_half_to_bits` is declared at
`runtime/fire_runtime.h:1164` and defined at `runtime/fire_runtime.c:2884`.
The header's fallback typedef (lines 42-52) fires only for NON-clang
compilers — its comment claims "every Clang" has `__fp16` as a real type —
which is false on Apple clang's x86_64 target: `__fp16` exists there as a
builtin specifier (same type as `_Float16`), but Apple clang rejects it in
PARAMETER position.

It stayed invisible because `get_runtime_object_path` caches objects in
`~/.gmojo/runtime_objs/` keyed by the source hash. The last successful x86_64
object was built 14:54 PST (hash `a438034d5d0bfc3e`), before `5472e2f40`
changed `fire_runtime.c`; the current source hash (`fd68db24545d060e`,
x86_64, non-dylib) has no cache entry, so the first cold compile after the
landing fails. Worktrees still on pre-`5472e2f40` sources keep hitting their
cached objects (the key is the source hash) and do not see this; every tree
on current master does, cold.

## Toolchain facts measured on this host (Apple clang, arm64 macOS)

Probes, each `clang -arch x86_64 -x c -`:

- `int64_t f(__fp16 v);` -> error: parameters cannot have __fp16 type.
- `int64_t f(_Float16 v);` -> OK.
- `typedef _Float16 __fp16;` -> error: cannot combine with previous
  '_Float16' declaration specifier — i.e. `__fp16` is ALREADY a builtin
  specifier on this target, so a header-side typedef can never fix it.
- `int64_t f(__bf16 v);` -> OK. `__bf16` is fine in parameter position;
  only `__fp16` is rejected.
- `__fp16 x = (__fp16)1.5;` (local + cast) -> OK, and passing that local to
  a `_Float16` parameter compiles: the two spellings are the SAME type in
  value positions, so a target-guarded signature interoperates with
  existing `__fp16` callers.
- `__FLT16_MANT_DIG__` is defined (11): `_Float16` is available on this
  target.

Native arm64 clang: `__fp16` parameter OK (the keyword is real there).

## Blast radius

- The registered `formal-x86-endtoend` gate job (suite, `proofs` + `x86`
  buckets) runs `compile_formal(..., arch="x86_64")` per stem
  (`formal/x86_64_endtoend_test.py:5358` and the per-case sites at 3909,
  4773, 4816), so every stem now ERRORs at generation — the job's checked
  `expect='3 of 68'` count can no longer match, which the suite reports as a
  marker disagreement, not an expected failure.
- Any cross-arch x86_64 Mach-O/dylib build on this host (same
  `get_runtime_object_path`), including the `CODEGEN_cross_arch_dylib_*`
  lane's target-arch builds when they compile the runtime for x86_64.
- `test_formal_lean_proof_memory_ceiling.py` (unregistered): 3 of its 7
  current reds are this bug — the two `list_literal_index` freshness tests
  and the `wide_expr` synthetic freshness test each call `_generate` ->
  `compile_formal(arch="x86_64")`. Its other 4 reds (missing/stale
  `bigbody_proof`/`wide_expr` records pending heavy re-measurement) are a
  pre-existing state unrelated to this doc.

## Next step

1. Decide the fix shape (owner's call — the Float16 codegen lane that landed
   `5472e2f40` hours ago may still be active on these files):
   - MINIMAL, and sufficient per the probes above: target-guard the two
     runtime sites (`fire_runtime.h:1164`, `fire_runtime.c:2884`) so the
     parameter is `_Float16` where `__fp16` is rejected in parameter
     position (e.g. `#if defined(__APPLE__) && !defined(__aarch64__) &&
     !defined(__arm__)`), `__fp16` elsewhere. `__fp16` callers pass the same
     type, so no caller change is needed for the runtime functions.
   - COMPLETE, only if emitted C is also hit: make the codegen half spelling
     target-aware (`mojo/middle/types.py` `_TYPE_MAP`/`_SCALAR_CTORS` map
     `Float16` -> `'__fp16'`, `mojo/middle/rt_sigs.py:577`,
     `mojo/ir/types.py` `F16`). The measured failure is in the runtime
     header only; whether generated C puts `__fp16` in PARAMETER position on
     such a target is unmeasured — probe with a Float16-taking function
     through `fire.py build` for x86_64 before doing this half.
2. Quick regression test (FAILS before the fix, passes after): a small
   `test_*.py` case calling `formal.link.get_runtime_object_path("x86_64")`
   (or shelling `clang -arch x86_64 -c runtime/fire_runtime.c`) and asserting
   success. Neighbors: `test_formal_link_accounting.py`,
   `test_formal_macho_routines_64.py`. Do NOT run the gate for it; the
   integrator does.
3. After the fix: re-run `python3 -m pytest
   test_formal_lean_proof_memory_ceiling.py -q` — the 3 reds from this chain
   must go green (the 4 stale-record reds are not this bug's to clear).

## Done when

`clang -arch x86_64 -c runtime/fire_runtime.c -O2 -o /dev/null` exits 0 on an
Apple-clang host, the regression test above exists and passes, and
`compile_formal('formal/examples/list_literal_index.mojo', prove=False,
check=False, arch="x86_64")` returns without RuntimeError.

## Status (2026-12-11, filed by the rescue worker)

Found while assessing the obsolescence of the
`fix-rescue-formal-x86-endtoend-list-literal-index-free-varia` branch: its
freshness test could not even reach its assertions on current master because
`_generate` dies in this compile. Filed, not fixed — the fix lives in the
runtime/codegen area this task does not own, landed by another lane hours
earlier. No claim on these files was held at filing time
(`tools/control.py claims`).
