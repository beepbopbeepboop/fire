# CODEGEN: a foreign-arch dylib build must define its generic-instance objects end-to-end — case 2c PASSes on this host

Part 2 of the replan of bugs/hard/CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1.md (see its SPLIT line).
Depends on part 1 (`...-part3-part1-part1`, the emitted-C clang compatibility) and on
the runtime fp16-parameter fix (`dbf65dd72`, `mojo_fp16_param_t`: the runtime header
must compile under clang x86_64 — every module C includes it, and `build()` compiles
the runtime units for the TARGET arch).

## Goal

The parent doc removed the host-only gate on generic-instance objects in `build()`, and
case 2d pins the link-line decision without a foreign toolchain. Case 2c — the real
end-to-end foreign link — has never run on this host, because `build()` refuses at
driver selection: `module_gcc = gimple_driver_for(arch, gcc) if modules else gcc`
(`build_stdlib_dylib.py` around line 2016) raises `ArchError` when no GCC-family driver
can target the arch, and `monomorphize._object_toolchain` (around line 1237) refuses
the same way for the instance objects. On this host that is always true (gcc-mp-15 is
arm64-only; clang rejects `-fgimple`).

This part lands the measured fallback that makes the foreign build real on any Darwin
host:

- A module-driver seam for the target arch: try `gimple_driver_for(arch)` FIRST — its
  contract is unchanged, so cases 8/9a/9b stay green — and on `ArchError` fall back to
  the clang path: Apple clang (measured: targets both Darwin arches) plus part 1's
  clang flag set (no `-fgimple`, `-D__GIMPLE=`, plus `arch_flags(arch)`). When no
  compiler can target the arch — e.g. a non-Darwin host, where `arch_flags` is empty
  and `monomorphize._target_extra_flags` already refuses — keep refusing with an
  `ArchError` that names what was measured, exactly as today.
- Wire the seam into `build()` (the `module_gcc`/`objflags` computation around lines
  2006-2016; `opt_flag` keeps folding into `objflags` on both paths) and into
  `monomorphize._object_toolchain` (instance objects and their C++ side), so module
  objects and instance objects compile with the same measured driver/flags for the
  target arch.
- No new CAS key input is needed: `objflags` is already folded into `cas.module_key`
  (measured: `_compile_module_job`'s docstring — "those flags are part of the module's
  CAS key"), so clang-flag objects can never collide with gcc-flag ones, and
  `_verify_object_target`/`_arch_or_die` still read the arch back out of every object,
  CAS hit included.
- The seam's first attempt must go through the patchable `B.gimple_driver_for` module
  global, so case 2d's existing mock keeps intercepting it (2d's premise — host driver
  for the foreign row, "does NOT claim the objects are foreign" — is preserved).
- Test updates in `test_dylib_generic_instances.py`: case 2c's probe must probe the
  seam (what `build()` actually uses) instead of `gimple_driver_for` directly, so the
  case RUNS on any Darwin host; case 5's comment block describes the new behavior (on
  this host the build now DEFINES the module — its "refuses or defines" assertion
  covers both, so the assertion itself stays); cases 2d, 8, 9a, 9b unchanged.

## Acceptance

- On this host, `B.build(modules, out, arch='x86_64')` completes and the dylib is
  x86_64; `nm -gU <out>` defines the caller's mangled instance symbol and `nm -u
  <out>` does not list it. (The parent doc's own acceptance, now runnable here.)
- `python3 test_dylib_generic_instances.py` prints `PASS 2c: ...` (not SKIP) and exits
  0 with every case green — including case 2d (which crashes on master today because of
  the prerequisite's bug; after that doc lands it must pass again) and case 5 (now
  taking the "defines" branch).
- The host-arch path is unchanged: same driver, same flags, same link line, same
  behavior — the host cases keep passing and a host-arch rebuild produces the same
  objects.
- `gimple_driver_for` still refuses clang as a gimple driver with the same message
  (case 8), and its PATH-search refusal behavior is unchanged (9a/9b).
- Non-Darwin hosts keep today's refusal (cases 2c/5 skip or refuse as they do now).

## Done when

The parent doc's own quick test:

    python3 tools/memslot.py --gb 8 --label dylib-2c -- python3 test_dylib_generic_instances.py

must show `PASS 2c: ...` (not SKIP) and `0 failed`. The suite job
`dylib-generic-instances` runs this same file; it was disabled while its gate doc was
open, but that doc left the queue when b08331bf9 re-enabled the job (master's _Float16
fix superseded the branch's pointer API), so the marker half is already finished — what
remains for this doc is the case-2c evidence itself.

## Notes

- Do NOT re-add the gate. The parent doc's rule stands: if the foreign link fails, run
  `nm -g -A -m` on each object in `inst_objs` to find which are host-built, and report
  that as the next step.
- Measured-clean pieces (no work needed): the reflection-table C is plain C
  (`reflect.emit_table_c`: unprototyped `extern void sym();` plus a string/pointer
  table — compiles under clang x86_64); `runtime/fire_async_runtime.cpp` compiles clean
  with `clang++ -std=c++20 -fPIC -arch x86_64`; the C++ module emission site
  (`extern "C" f(...);`) is accepted by clang++ (part 1 measured it).
- A module using Float16 in PARAMETER position would additionally need the codegen-side
  `__fp16` spelling fix — that half is owned by the RUNTIME doc's COMPLETE step; do not
  duplicate it here.
- If 2c's runtime-unit compile fails for a reason other than fp16, that is new
  information: measure it, fix it in this part if it is in the foreign-module path, or
  report the exact error.
- Do not run the gate or the stdlib compile; the integrator does. The narrow
  verification is the quick test above plus the registered tests for any file the seam
  touches outside the foreign path.

## Status

2026-12-12 — the seam has landed on this branch; case 2c passes on the tree
combined with part 1, and this doc is deleted by whoever lands the merge (see
the remaining step). What landed:

- `build_stdlib_dylib._module_toolchain_for(arch, gcc)` — tries
  `gimple_driver_for` FIRST through the module global (case 2d's mock still
  intercepts it; its contract and cases 8/9a/9b unchanged), and on `ArchError`
  falls back to measured Apple clang (`_driver_targets` probe, no `-fgimple`)
  with `clang_module_flags(arch)`. Off Darwin (`arch_flags` empty) the fallback
  is not attempted and today's refusal propagates unchanged; when clang also
  cannot target the arch the refusal names the arch and both measurements.
  Host path returns exactly `(find_gcc(), _OBJ_FLAGS + arch_flags(host))` —
  measured identical driver, flags and `toolchain_fingerprint`, so host CAS
  keys and the stdlib currency key do not move.
- `build()` wires the seam at the old `module_gcc` site (`opt_flag` still folds
  into `objflags` after the seam on both paths; on the clang path those flags
  are what `cas.module_key` hashes, so no new key input was needed), and
  `stdlib_dylib_currency_key` now fingerprints the seam's (driver, flags) —
  the toolchain the modules were really compiled with — instead of always
  `find_gcc()`/`_OBJ_FLAGS`.
- `monomorphize._object_toolchain` goes through the same seam: gimple path
  (seam flags carry `-fgimple`) keeps today's `_OBJ_FLAGS`/`_CPP_FLAGS` + target
  flags; clang path takes `B.clang_module_flags` minus `-D__MOJO_STDLIB_MODE__`
  (the one flag instance tuples never carried) for the C side and keeps
  `_CPP_FLAGS + extra` for the C++ side (whose driver was already the measured
  `toolchain_for` one). Instance CAS keys fold the returned driver+flags, and
  `_verify_object_target` is untouched.
- `build_stdlib_dylib.clang_module_flags` is defined here identically to part
  1's landed definition (same text, same site after `_OBJ_FLAGS`) so this
  branch is self-consistent before the merge; the merge with part 1's branch
  is an identical-addition on that one helper.
- Tests: case 2c's probe now probes the seam (`_module_toolchain_for(_foreign,
  B.find_gcc())`, the exact call `build` makes) instead of `gimple_driver_for`;
  case 5's comment block describes the new defines-through-the-fallback
  behaviour (assertion unchanged); new case 2e pins seam selection (host
  identity, gimple-as-is under mock, measured clang fallback under mock,
  refusal naming arch + clang measurement) — it fails before this change
  (no seam) and passes after, on this branch alone.

Measured evidence:

- This branch alone (part 1 not yet merged): `test_dylib_generic_instances.py`
  29 passed, 2 failed — the failures are exactly case 2c's "DEFINES" check and
  case 5, both from clang rejecting the still-single-spelled `(...)`
  declarations (`ISO C requires a named parameter before '...'`, part 1's
  emission work), not from the seam: the seam selected `/usr/bin/clang` with
  the clang flags and every module compile then failed on that spelling.
  Cases 2d, 2e, 8, 9a, 9b and all host cases pass.
- Combined tree (part 1's branch `work/bug-codegen-cross-arch-dylib-generic-ins`
  exported to scratch with this branch's three touched files copied over —
  the post-merge contents): `test_dylib_generic_instances.py` prints
  `PASS 2c: ...` (not SKIP), case 5 takes the defines branch, **31 passed,
  0 failed**; `test_monomorph_arch_key.py` **21 passed, 0 failed** (foreign
  object really built for x86_64; lying-driver read-back still catches);
  part 1's `test_foreign_module_c_clang.py` **13 passed, 0 failed**.

Remaining step (merge order matters): land part 1's branch first (or both
together), then this one — on either branch alone the foreign build cannot
work: without part 1 the emitted C is not clang-compilable, without this part
nothing compiles it with clang. Once both are on master, the named quick test
above passes in-tree; delete this doc in that landing commit and run
`python3 tools/dangling_doc_refs.py --ratchet`.