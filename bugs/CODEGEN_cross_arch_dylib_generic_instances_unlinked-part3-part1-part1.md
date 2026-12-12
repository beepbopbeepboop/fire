# CODEGEN: the emitted module C must compile under Apple clang for a foreign Darwin arch

Part 1 of the replan of bugs/hard/CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1.md (see its SPLIT line).
Part 2 (the foreign-build driver seam and the end-to-end case 2c) depends on this part.

## Goal

Make the C that `GimpleGen`/`mojo.backend.gimple.module_gen` emits compilable by Apple
clang for a FOREIGN Darwin arch, so foreign module objects and generic-instance objects
can really be built on a host whose only compiler that targets the foreign arch is
clang. On this host that is always true: `gcc-mp-15` is arm64-only (the parent doc's
round 2 measured `-arch x86_64` ignored, an arm64 object emitted, exit 0), and
`/usr/bin/gcc`/`cc`/`clang` are Apple clang 21, which targets both Darwin arches but
rejects the emitted C in two places (measured 2026-12-11 on this tree):

1. **Bare `...` declarations.** Every module emits ~77-84 lines like
   `int64_t String(...);` — builtin-ctor stubs, prelude-util declarations, imported-
   function `extern ... (...);` declarations, self-ctor stubs. clang rejects every one:
   `error: ISO C requires a named parameter before '...'` (measured in every `-std`
   mode). All emission sites are in `mojo/backend_gimple/module_gen.py` (the `(...)`
   hits in the other backend .py files are prose, not emission — verified by grep):
   around line 2753 (base decl), around 14673 and 15070 (import externs), around 15131
   (`___new` stubs), around 27749 (renamed baselines), plus the `_builtin_ctors` table
   (around 27597) and the `_util_pairs` table (around 27706, including the multi-line
   `Pointer` entry). Find them all with
   `grep -n '(\.\.\.);' mojo/backend_gimple/module_gen.py`.
2. **`__GIMPLE`-tagged declarations** (the `_alloc_*` functions, emitted at
   `module_gen.py` around 4687 and 8406): clang reports `-fgimple` as an unknown
   argument and does not know the tag. Measured fix: compile WITHOUT `-fgimple` and
   WITH `-D__GIMPLE=` — the preprocessor erases the tag, nothing in the tree branches
   on it (`grep -rn 'ifdef __GIMPLE'` is empty), and the tagged bodies are plain C (a
   struct fixture compiled clean with the tag erased, label and all).

Measured constraints that pin the fix shape:

- NO single ISO C prototype can replace `(...)`: call sites mix `int64_t` and pointer
  arguments, and under a typed prototype BOTH compilers error on the mismatched call
  (measured: `void *` param + int64 arg, and `int64_t` param + pointer arg — errors on
  gcc-mp-15 AND clang, all `-std` modes). Do not chase the FIXME's "real signature"
  (typed prototypes) in this part — that needs a call-site audit and is a different,
  larger project.
- `()` cannot be unified onto gcc either: gcc-mp-15 rejects `int64_t String();` plus a
  `String(x)` call with "too many arguments to function 'String'; expected 0".
- clang ACCEPTS an unprototyped `()` declaration; calls through it compile with only a
  `-Wdeprecated-non-prototype` warning (no `-Werror` anywhere in the build flags).
- So the measured shape is a **dual spelling**: at every emission site,
  `#if defined(__clang__)` -> `int64_t String();` / `#else` ->
  `int64_t String(...);` / `#endif`. The gcc branch stays byte-identical to today's
  text. The emitted C already uses `#ifdef` guards (`_MOJO_STUB_*`/`_MOJO_CTOR_*`), so
  this is the same style, and it is self-maintaining: any new stub row gets both
  spellings from the same table entry.
- The C++ emission site (`module_gen.py` around 7794, `extern "C" int64_t f(...);`)
  needs NO change: clang++ `-std=c++20 -arch x86_64` accepts it and calls through it
  (measured, rc 0).
- The weak "unavailable in compiled mode" stub DEFINITIONS are already emitted as
  `{ret} {name} () {body}` (empty parens, `module_gen.py` around 14622): under clang
  the `()` declaration and `()` definition agree; under gcc today's
  `(...)`-decl + `()`-defn combination is unchanged.

Also in this part: expose the clang module flag set as ONE shared helper (e.g.
`clang_module_flags(arch)` in `build_stdlib_dylib.py`): `-fPIC
-D__MOJO_STDLIB_MODE__ -D__GIMPLE= -I<runtime>` plus `arch_flags(arch)`, and NO
`-fgimple`. The test below and part 2's driver seam both use it, so the flag set has
exactly one definition.

## Prerequisite

The runtime fp16-parameter fix must be on master before this part can be verified
(`dbf65dd72`, `mojo_fp16_param_t` — the bug the deleted runtime doc named: clang x86_64
could not parse a `__fp16` parameter declaration in the runtime header; measured at the
time: `fire_runtime.h:1164` + `fire_runtime.c:2884`, "parameters cannot have __fp16
type" — the same two errors that crashed case 2d of `test_dylib_generic_instances.py`).
If that fix has not landed when you start, STOP and report; do not fix it here (one doc
per bug). A module that uses Float16 in PARAMETER position would additionally need the
codegen-side `__fp16` spelling fix — that half is the runtime fix's own concern, not
this part's; do not duplicate it here, and keep this part's fixture Float16-free.

## Acceptance

- A fixture module C that exercises both obstacles — a module with a struct (emits a
  `__GIMPLE`-tagged `_alloc_*` function) plus ctor/util stub lines — compiles with
  `/usr/bin/clang -arch x86_64` and the clang flag helper into a real x86_64 Mach-O
  object that defines the module's exported functions (`nm -gU`).
- The same C still compiles with the host gcc and `_OBJ_FLAGS` (host-path regression),
  and the gcc-branch declaration text is byte-identical to today's emission.
- `gimple_driver_for`'s contract is unchanged: it still refuses clang as a gimple
  driver (case 8 of `test_dylib_generic_instances.py` stays green).
- Host-arch builds are unchanged: the host cases of
  `test_dylib_generic_instances.py` keep passing.

## Done when

A new test file `test_foreign_module_c_clang.py` (repo root, next to
`test_dylib_generic_instances.py`):

    python3 tools/memslot.py --gb 8 --label foreign-module-c -- python3 test_foreign_module_c_clang.py

must pass on this host (Darwin arm64). Three tiers, each with a `check(...)` line:

1. clang tier: generate fixture module C via `compile_module_to_c` (a struct +
   ctor-using fixture, in the style of the POLY/POLY_USE fixtures in
   `test_dylib_generic_instances.py`), compile with `/usr/bin/clang -arch x86_64` +
   the clang flag helper -> exit 0, the object is x86_64 (`file` or `nm`), and it
   defines the expected module symbols.
2. gcc tier: the host gcc (`find_gcc()`) with `_OBJ_FLAGS` `-fsyntax-only` on the same
   C -> exit 0.
3. declaration-block tier: extract the emitted stub/import declaration block from the
   C and compile it standalone (`-fsyntax-only`) under BOTH compilers -> exit 0. This
   tier has no runtime-header dependency, so the dual spelling stays pinned even if
   the prerequisite regresses.

## Notes

- Do not run the gate or the stdlib compile; the integrator does. The narrow regression
  for this part is the new test plus the host cases of
  `test_dylib_generic_instances.py` — note case 2d currently CRASHES on master because
  of the prerequisite's bug; that is not this part's to fix. After the RUNTIME doc
  lands, that file should be green again (except case 2c's SKIP, which is part 2's to
  flip).
- If clang reveals further GCC-shape in module C (measure on a few real stdlib modules:
  codegen via `compile_module_to_c` + `clang -arch x86_64 -fsyntax-only`), fix the
  emission in this part or report the exact shape as the next step — never paper over
  it by weakening the clang path.
- Keep the emitted-C change gcc-neutral: the `#else` branch must be the exact text
  emitted today, so host objects and the self-hosted path (which compiles the same
  emitted C with gcc) are unaffected. The change busts module-C CAS keys once, like
  any codegen change.