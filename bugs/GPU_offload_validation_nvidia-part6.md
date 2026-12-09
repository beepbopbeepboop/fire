# GPU offload validation NVIDIA part 6: `--sanitize address` build plumbing (`sanitize_address.mojo`)

## Goal

`fire.py build --sanitize address <file>.mojo` (and the
`--sanitize=address` form) produces a binary whose deliberate heap
out-of-bounds write is stopped by AddressSanitizer: an ASan
heap-buffer-overflow report (`WRITE of size 8`, frame in the offending
function) on stderr and a non-zero exit — the
`sanitize_address.mojo` expectation at `-O0`. The same program built
without the flag builds and runs normally, with no ASan runtime linked
and no cache sharing between the two builds.

Parent: `bugs/hard/GPU_offload_validation_nvidia.md` (remaining part 4
work; Modular marks the case `UNSUPPORTED: asan`, which is why this part
is ASan plumbing only — no GPU involvement).

## Measured today (2026-12-09, this tree)

- `python3 tools/memslot.py --gb 8 --label probe-sanitize -- python3 fire.py build --sanitize address -o <out> hello.mojo`
  -> `Error reading --sanitize: [Errno 2] No such file or directory`,
  exit 1, no binary: the flag is taken as the input filename. There is
  no `--sanitize` handling anywhere in `fire.py`/`driver.py`.
- The in-tree proof that ASan works on this machine is
  `test_ptr_registry.py:1413-1419`: the sanitizer variant builds with
  clang `("-O1", ("-g", "-fsanitize=address", "-fno-omit-frame-pointer"))`
  because "the MacPorts gcc this project builds with ships no ASan
  runtime, Apple's clang does" (same constraint in `CLAUDE.md`'s ASan
  note). Reuse that pattern; do not hardcode a gcc ASan link.
- Interpreter note (not required by this part): `UnsafePointer.alloc`
  does not exist in the interpreter
  (`'_MojoUnsafePointerType' object has no attribute 'alloc'`, probed
  2026-12-09), so the test must be the compiled binary, as in Modular.
- Cache hazard: `driver.py:199` builds `flags`/`objflags` from
  opt/debug flags only, and `_prog_key` (line 314) keys the CAS on those
  flags — a sanitizer flag that is not in the key would serve a cached
  non-ASan binary for an ASan request (and vice versa).

## Scope

- `fire.py`: extract `--sanitize <v>` / `--sanitize=<v>` alongside
  `_extract_codegen_flags` (line 133) in `main` (line 1479); accept
  `address`, diagnose any other value by name with exit 2 (never
  silently ignore). Thread the choice to `driver.compile_program`
  (line 192) as a new keyword alongside `opt_flag`/`debug_flag`.
- `driver.py` `compile_program`: when sanitizing, select clang
  (`shutil.which("clang")`, the `test_ptr_registry.py` pattern — put the
  lookup in `build_config.py` next to `find_gcc` line 30 if a second
  caller needs it), add `-fsanitize=address -fno-omit-frame-pointer`
  (plus the existing `-g` default) to BOTH the compile `objflags` and
  the final link in `_build` (line 60), and include the sanitizer in
  the CAS keys (`_prog_key`, `cas.module_key` calls) so ASan and non-ASan
  builds never share an artifact.
- If clang is absent, fail with a clear diagnostic naming the missing
  ASan-capable compiler — not a linker error against gcc.

## Out of scope

- The inlined-frame case (`sanitize_address_inlined.mojo`, part 7),
  other sanitizers (thread/memory/undefined), interpreter `alloc`, and
  any change to default (non-sanitizer) builds or their cache keys
  beyond keeping them distinct.

## Acceptance

- `fire.py build --sanitize address` of a probe that writes past an
  `UnsafePointer.alloc` buffer: running the binary exits non-zero with
  `ERROR: AddressSanitizer` and `heap-buffer-overflow` (and
  `WRITE of size 8`) on stderr.
- The same probe built without the flag builds and runs to its normal
  output/exit; building it again with the flag afterwards still
  produces the ASan binary (no stale cache hit), and vice versa.
- `--sanitize thread` exits 2 with a diagnostic naming `thread`; no
  binary is produced.
- A hello-world `--sanitize address` build runs normally (ASan runtime
  linked, no report), proving the flag does not break clean programs.

## Status (2026-12-09)

**Landed (partial, the fire.py step):** `--sanitize <v>` / `--sanitize=<v>`
is now extracted in `fire.py` (`_extract_sanitize`, next to
`_extract_gpu_target`) instead of being read as the input filename.
Unknown values (`thread`, ...) and a missing value exit 2 naming the value.
`--sanitize address` is REFUSED with exit 2 before any compile: no binary,
and never a silent non-ASan build. Pinned by `test_sanitize_flag.py` (5 cases;
the pre-fix `fire.py` exits 1 with `Error reading --sanitize`, so it fails
there). Nothing in `driver.py` / the CAS keys changed yet.

**Still missing: a working ASan build.** Measured blocker, 2026-12-09:

- The client object is compiled with `-fgimple` (`driver.py:200`,
  `fire.py` `build_executable`). Apple clang rejects it:
  `clang: error: unknown argument: '-fgimple'`. So the doc's plan to switch
  the client compile to clang cannot work; the client stays gcc.
- gcc-mp-15 (`find_gcc()`) has `libasan.8.dylib`, and an instrumented object
  compiles, but gcc's ASan runtime HANGS on this macOS (27.2): a clean
  `int main(){return 0;}` built with `-fsanitize=address` does not exit
  within 10 s (rc 124), and so does the OOB probe. (The earlier note "no
  libasan" is stale: the library exists; it does not run.)
- Mixing the two fails at link: a gcc-instrumented `.o` linked by clang
  references `___asan_version_mismatch_check_v8`, which clang's runtime does
  not provide.
- Clang's own ASan works (`clang -fsanitize=address` catches the heap OOB
  write), which is why `test_ptr_registry.py` uses it, but only for plain C.

**Decision needed (the next round cannot pick one without it):**

1. Emit plain C (not `-fgimple`) for sanitizer builds, so clang compiles the
   client with `-fsanitize=address`. This is the only route to a real ASan
   report on a Mojo raw store. It is a codegen project, not a plumbing change:
   `gimple_codegen`'s `__GIMPLE` output would need a plain-C twin.
2. Get a gcc whose libasan runs on this macOS (newer MacPorts gcc build, or a
   Homebrew gcc). That is outside this repo; if it exists, the plan below
   applies unchanged with `find_gcc()` returning it.

**Plan once a compiler is chosen (exact files):**

- `build_config.py`: add `find_asan_cc()` next to `find_gcc` (line 30): the
  ASan-capable compiler, or a clear error naming it when absent.
- `driver.py` `compile_program`: new `sanitize=None` keyword; when set,
  `objflags` gains `-fsanitize=address -fno-omit-frame-pointer` and the
  compiler is `find_asan_cc()`; the same flags go to `_build`'s link line
  (line 60) and to the runtime units' compile. Add the sanitizer to
  `_prog_key` (line 314) and every `cas.module_key` call (lines 127, 149,
  181, 202, 218, 270) so ASan and non-ASan artifacts never collide.
- `fire.py` `main` (near the `sanitize` refusal): pass `sanitize` to
  `driver.compile_program`; remove the refusal; in `build_executable` either
  thread the same flags or refuse explicitly. The `build` branch falls back to
  `build_executable` when `compile_program` returns None, so an ASan request
  must NOT fall through silently to a non-ASan build.
- Tests: replace the refusal assertion in `test_sanitize_flag.py` with the
  real build; add the cache-distinctness check (ASan build, then plain, then
  ASan, each output checked for ASan presence).

## Done when

`python3 test_gpu_offload_validation_nvidia_part6.py` exits 0. The test
(new, next to `test_ptr_registry.py`'s sanitizer pattern) builds through
`tools/memslot.py --gb 8`, skips with a clear reason only if clang is
absent, and cleans up its binaries.
