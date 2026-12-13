SPLIT: FORMAL_elf_runtime_not_built-part4-part1-part3-part1, FORMAL_elf_runtime_not_built-part4-part1-part3-part2, FORMAL_elf_runtime_not_built-part4-part1-part3-part3 (part1 landed: the Linux dylib link command and the host-target flag policy are pinned on any host by test_formal_elf_dylink_command.py, and its doc is deleted)

# FORMAL ELF: a word-shaped runtime call builds and binds as an ELF image (Linux runner only)

Part 3 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md (see its SPLIT line).
Depends on FORMAL_elf_runtime_not_built-part4-part1-part1 and -part2 (the image-format and selection
pins), and on master's `704e9d578` and `f240fbe91`.

## Goal

The end-to-end build-and-bind proof: `compile_formal(<source calling a word-shaped mojo_* helper>,
fmt="elf")` completes on a Linux host, the bind audit reports the runtime symbol bound, and the
image's `DT_NEEDED` names the runtime library. The test is already on master
(`test_formal_elf_runtime_bind.py`, commit `37647af49`); this part is the run on a Linux host and
whatever defect that run exposes.

**Routing:** this part cannot be closed on a darwin/arm64 worker. `_runtime_library_for` offers
nothing on a cross-host ask, `runtime_dylib` builds the runtime with the host toolchain, and the
test prints SKIP on darwin. A darwin run is NOT evidence for this part. The controller must send
it to a Linux runner. The worker that picks it up on Linux runs the Done-when command, then either
deletes this doc (exit 0) or fixes the defect it names.

## Acceptance

- `compile_formal(<word-shaped mojo_* helper call>, fmt="elf")` on a Linux host returns an image
  without raising `FormalBuildError`.
- The bind audit passes, with the runtime symbol in `runtime_calls` and not reported dangling.
- Read back from the produced file, `DT_NEEDED` contains the runtime library's name.
- Any code fix is in `formal/build.py` on the runtime/bind path, and the test is what proves it.
  A refusal must not be replaced by an image that merely builds; the bind and DT_NEEDED checks are
  the proof.

## Done when

`test_formal_elf_runtime_bind.py` (existing) exits 0 on a Linux host:

    python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py

A darwin run that prints SKIP does not close this part.

## Status

- Replanned 2026-12-11 from bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md. Nothing run on
  Linux yet; the test file is on master as `37647af49`.
- 2026-12-11 (darwin/arm64 worker round; partial fix + this guide, doc stays open):
  - Measured here: the Done-when command prints `SKIP host container is 'macho'`, `0/0 checks
    passed`, exit 0 -- by design not evidence, and unchanged by this round. No Linux host,
    container runtime, emulator, or cross toolchain is reachable from this worker
    (probed 2026-12-11; see also the earlier `c92858242`/`58f58e84f` probes on the parent
    doc's branch). The Linux run below is still the only thing that can close this part.
  - Landed this round, both verified host-independently on darwin:
    1. `formal/elf.py` reads a gnu-hash-only runtime `.so`. `_dynsym_entries` derived the
       `.dynsym` count only from a SysV `DT_HASH`; a runtime linked `--hash-style=gnu`
       (a Linux `ld` default on some distros) carries no such entry, so `runtime_manifest`
       crashed with a bare `IndexError` from `dyn_tag` instead of manifesting the library.
       The count now comes from `DT_HASH` when present, else is derived from `DT_GNU_HASH`
       (`_symbol_count`/`_gnu_hash_symbol_count`, formal/elf.py:836/858), else refuses by
       name; `dyn_tag` (formal/elf.py:764) likewise raises `ValueError` naming the absent
       tag instead of indexing an empty list. Regression: two new cases in
       `test_formal_runtime_manifest_elf.py` build gnu-hash-only ELF fixtures in place
       from the tree emitter (hashed chain, and all-zero buckets with
       `symoffset` = total) -- before the fix both die `IndexError` at the export read,
       after it the manifest carries `mojo_probe` etc. (8/8), and
       `test_formal_elf_needed_roundtrip.py` stays 6/6.
    2. `test_formal_elf_runtime_bind.py` now asks for the HOST architecture
       (`target_arch.normalize_arch`, target_arch.py:27) instead of hardcoded `arm64`.
       Off Darwin `target_arch.arch_flags` (target_arch.py:40) is empty -- the host
       toolchain builds the runtime only for the host arch -- so on an x86_64 Linux
       runner the old ask would have died in `runtime_dylib`'s probe
       (`toolchain_for`, build_stdlib_dylib.py:269, raising `ArchError`) before any
       bind happened. The arm64 ELF format shapes remain pinned host-independently by
       the roundtrip and manifest tests; on darwin this test still SKIPs 0/0, unchanged.
  - Still missing, exactly: the Linux run. On any Linux host with a working `gcc`/`g++`
    (the runtime build probes for both and says so if absent), run

        python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py

    Pass is `5/5 checks passed`, exit 0: image returns, `mojo_strlen` in `runtime_calls`,
    runtime library on the link line, `DT_NEEDED` read back names it, and every linked
    library is a `DT_NEEDED`. If it passes, delete this doc in that commit (with the
    dangling-refs ratchet). If it fails, the stage the failure names is the file to fix:
    - Stage A -- runtime build: `formal/build.py:22271 runtime_library` ->
      `build_stdlib_dylib.py:2479 runtime_dylib` (`toolchain_for` :269; `_dylink` :2413,
      whose non-Darwin arm is `gcc -shared -fPIC` and writes no SONAME -- harmless here,
      the image's `DT_NEEDED` is the basename our own writer puts there). A toolchain or
      compile failure here is this stage, not the bind.
    - Stage B -- manifest: `formal/build.py:22222 runtime_manifest` ->
      `_dylib_export_c_names` :22182 -> `formal/elf.py:670 elf_dylib_exports` ->
      `_dynsym_entries` :802. `mojo_strlen` dangling or absent from `runtime_calls`
      despite the library being present: here (export filter, `st_shndx` handling).
    - Stage C -- selection/audit: `_runtime_library_for` formal/build.py:22425 gated on
      `fmt == default_format(arch)` (:122), fed by `_runtime_word_calls` :22319 (the
      `word`-shape filter); ELF wiring in `_codegen_and_link` :1584 (link-line deps
      :1656, `needed` recomputed :1667, `build_elf` called with `deps=needed`);
      `_audit_link_line_containers` :1280 refuses a wrong-container library by name --
      do not patch the audit to pass, fix the stage that handed it the wrong file.
      (The selection decision itself is pinned host-independently by
      `test_formal_runtime_elf_select_1.py`, `_2.py` and `_3.py`.)
    - Stage D -- `DT_NEEDED` in the file: `formal/elf.py:497 build_elf`, `:908 elf_needed`
      (libc once, per part1's fix `0407006ea`), read back by `:935 dt_needed_names`.
      This program has the `mojo_strlen` extern, so `.dynamic` is written; the separate
      no-externs deps-dropped case is fixed by e2263d592 (DT_NEEDED for an executable's
      deps with no externs), not this test.
  - No decision is needed from anyone: any Linux runner (arm64 or x86_64 -- the ask
    follows the host) running the command above closes or localizes this part.
- 2026-12-11 (darwin/arm64 worker, round 2; a Stage A blocker that made the Done-when command
  unreachable on an arm64 Linux runner is fixed; the Linux run is STILL the only thing that closes
  this part):
  - Found by reading the Stage A path, and measured host-independently: `runtime_units`
    (`build_stdlib_dylib.py:459`) gave every host's arm64 build `fire_coro_ctx_aarch64.S`, but
    that file is Mach-O from its first directive to its last (`.section __TEXT,__text`,
    `@PAGE`/`@PAGEOFF`, Apple's leading-underscore C names). An ELF assembler rejects it at
    once -- measured with the tree's clang:
    `clang -target aarch64-linux-gnu -c runtime/fire_coro_ctx_aarch64.S` stops at
    `.section __TEXT,...` with `error: expected string`. So on a Linux **arm64** host Stage A
    (`runtime_dylib`) could not build the runtime at all, before any manifest, bind or
    `DT_NEEDED` question was reached. The guide above says "any Linux runner (arm64 or x86_64)";
    only x86_64 was actually reachable.
  - Fixed: the choice now has one home, `target_arch.coro_ctx_source(arch)` (target_arch.py),
    which answers both axes that are in play -- the TARGET architecture (x86_64 never gets
    aarch64 assembly) and the HOST's container (a non-Darwin host takes the portable
    `fire_coro_ctx_generic.c` `<ucontext.h>` unit, the fallback `doc/COROUTINE.html` names for
    other platforms). `build_stdlib_dylib.runtime_units` splices its answer into the unit list,
    so the runtime dylib and `build()` share one decision, and `fire.py`'s compiled-coroutine
    path -- a second copy of the same `platform.machine()` selection -- asks the same function
    instead of spelling it out. On Darwin the unit list is byte-for-byte the old one, so nothing
    on this host changes.
  - Proof: `test_context_switch_unit_follows_the_host_container` added to the registered
    `test_runtime_dylib.py` (`runtimedylib` bucket; same file that already pins
    `runtime_units`). It simulates the Linux host by patching `platform.system` -- part1-part2's
    seam-injection pattern for the unreachable-on-darwin branches -- and asserts through
    `runtime_units` itself: 2 checks FAIL against the pre-fix arch-only selection (Linux/arm64
    was handed the Mach-O assembly), all pass after; Darwin/arm64 still gets the hand-written
    switch and Darwin/x86_64 the portable one. The last check measures the reason rather than
    restating it: an ELF assembler rejects the `.S`. Run:
    `python3 tools/memslot.py --gb 8 --label runtimedylib -- python3 test_runtime_dylib.py`
    -> `151 passed, 0 failed, 151 checks`, exit 0.
  - Still missing, exactly as before: the Linux run of the Done-when command (`5/5`). Nothing on
    the manifest (B), selection/audit (C) or `DT_NEEDED` (D) path was changed, and no decision is
    needed; an arm64 Linux runner is now as usable as an x86_64 one.
  - Residual, deliberately not touched here: the same three-line selection is copy-pasted in
    ~12 test/tool helpers (they choose by `platform.machine()`), so a Linux arm64 host running
    THOSE files would still pick the Mach-O unit. They are not on this part's path, and the suite
    that runs them asserts Mach-O artifacts throughout (it is a Darwin suite), so fixing them
    would be an unrelated sweep; the production selectors are the ones fixed above.
