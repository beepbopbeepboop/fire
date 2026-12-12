# FORMAL ELF: the Linux runtime dylib link command and host-target flags are pinned (host-independent)

Part 1 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part3.md (see its SPLIT line).
Prerequisites on master: `target_arch.coro_ctx_source` (`c02d4abf2`) and the GNU-hash-only ELF
export reader in `formal/elf.py` (both landed by earlier rounds of the parent doc).

## Goal

Stage A of the parent doc's Linux run is `runtime_dylib` building `runtime/` with the host
toolchain. On a non-Darwin host that build is `build_stdlib_dylib._dylink`'s else arm: a
`gcc -shared -fPIC` link with no install name, no `-arch`, no `-lSystem` and
`-Wl,--allow-shlib-undefined` only when unresolved symbols are allowed — and
`target_arch.arch_flags` is empty, because a non-Darwin artifact has only the host's
architecture. Nothing on the pool pins any of that: every dylib test in
`test_runtime_dylib.py` builds and reads a Mach-O artifact on this Darwin host, so a change to
the Linux arm of `_dylink` or to `arch_flags` would first be seen by the real Linux run in
part3, where it would read as a Stage A build failure. This part pins the command shape and the
flag policy with the host seam injected, on any host, without compiling anything.

## Acceptance

With `platform.system` patched to return `'Linux'` for the duration (restore it in a `finally`):

- `build_stdlib_dylib._dylink('gcc', out, objs, undefined=False, arch='arm64')` returns an argv
  whose first five elements are `[driver, '-shared', '-fPIC', '-o', out]`; it contains no
  `-dynamiclib`, no `-install_name`, no `-arch`, no `-lSystem` and no
  `-Wl,--allow-shlib-undefined`.
- The same call with `undefined=True` adds exactly `-Wl,--allow-shlib-undefined` and nothing from
  the Darwin arm; with `rpath='/r'` it adds `-Wl,-rpath,/r`; with `extra_libs=['/l/libz.so']` the
  library follows every object (objects before libraries, never interleaved); with
  `link_driver='g++'` the driver is `g++` and the objects still follow `-o out`.
- `target_arch.arch_flags('x86_64') == ()` on the simulated Linux host, while the same function
  on the real Darwin host still returns `('-arch', 'x86_64')` — the pin must not loosen the
  Darwin arm.
- `build_stdlib_dylib.runtime_units('arm64')` on the simulated Linux host ends with the portable
  `fire_coro_ctx_generic.c` unit as a C unit (the parent doc's already-landed
  `test_context_switch_unit_follows_the_host_container` pins this through `runtime_units`; assert
  it again here only as one line, so this part fails if the two decisions ever diverge).

If any line above is false, the command builder or the flag policy is the defect: fix
`build_stdlib_dylib._dylink` / `target_arch.arch_flags` in the same commit, and say in the commit
message which side was wrong. Do not weaken a Darwin expectation to make the Linux one pass.

## Done when

New test `test_formal_elf_dylink_command.py`, run as:

    python3 test_formal_elf_dylink_command.py

It exits 0 on darwin and on Linux (it patches `platform.system` and runs no compiler, no `memslot`,
no `lean`); its last line is `N/N checks passed`.

## Status

- Planned 2026-12-12 by the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part3.md.
  Nothing changed yet. Measured while planning: the simulated-Linux argv is
  `['g++', '-shared', '-fPIC', '-o', <out>, '-Wl,-rpath,/x', '-Wl,--allow-shlib-undefined', <objs>,
  <extra_libs>]`, `arch_flags('arm64') == ()` there, and `runtime_units` ends with
  `fire_coro_ctx_generic.c`; on the real host `_dylink` is still the `-dynamiclib` arm with
  `-arch x86_64` and `-lSystem`, so the test is a pin, not a fix.
