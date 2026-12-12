"""The build TARGET architecture, in one spelling, and the flags or source file
that select it (see `arch_flags` and `coro_ctx_source`).

Shared by `build_stdlib_dylib` (the dylib and runtime builds) and `monomorphize`
(the generic-instance objects), so both name an architecture the same way and a
cache key built by either one cannot disagree with the other about what 'arm64'
is. It lives in its own module, not in `build_stdlib_dylib`, because
`monomorphize` is imported by `gimple_codegen` and `build_stdlib_dylib` imports
`gimple_codegen`: importing the builder from the instance code would be a cycle
and would drag the whole dylib builder into every compile.

An artifact is built for a TARGET; `platform.machine()` reports the HOST, and
the two come apart the moment anything builds for the other member of the
pair. Every arch that reaches an artifact's identity passes through
`normalize_arch`, and the flags that make a driver produce that target come
from `arch_flags`.
"""
import platform

_ARCH_ALIASES = {
    'aarch64': 'arm64', 'arm64e': 'arm64', 'armv8': 'arm64', 'arm': 'arm64',
    'amd64': 'x86_64', 'x86-64': 'x86_64', 'x64': 'x86_64', 'x86': 'i386',
    'i686': 'i386',
}
_HOST_ARCH = platform.machine().lower()


def normalize_arch(arch: str = None) -> str:
    """`arch` in one canonical spelling; the host's when `arch` is None or ''.

    'aarch64' and 'arm64' — which `uname -m` and Apple's `-arch` respectively
    report — name ONE cache entry rather than two identical builds, and cannot
    be mistaken for two architectures by a caller that only ever used one
    spelling.
    """
    if not arch:
        arch = _HOST_ARCH
    return _ARCH_ALIASES.get(arch.lower(), arch.lower())


def arch_flags(arch: str) -> tuple:
    """The per-target flags for a driver that HONOURS them.

    Empty off Darwin on purpose: the artifact is a Mach-O dylib (install name,
    `-dynamiclib`, `@rpath`), so a cross-architecture build of it is a Darwin
    question, and mapping a foreign arch onto `-m32`/`-m64` would be a different
    artifact pretending to be the same one. A caller that needs a foreign arch
    off Darwin must refuse it itself; an empty tuple means "the host".
    """
    if platform.system() != 'Darwin':
        return ()
    return ('-arch', normalize_arch(arch))


# The Layer-3 context switch (`doc/COROUTINE.html`): the hand-written aarch64
# assembly, and the portable `<ucontext.h>` fallback every other target takes.
# The assembly is a Mach-O artifact — `__TEXT,__text`, `@PAGE`/`@PAGEOFF`
# relocations, Apple's leading-underscore C names — not an arm64 one, so it is
# in this module for the same reason the `-arch` flags are: the file an
# artifact is built from is a target-HOST fact, not only a target-arch one.
_CORO_CTX_ASM = {'arm64': 'fire_coro_ctx_aarch64.S'}
_CORO_CTX_PORTABLE = 'fire_coro_ctx_generic.c'


def coro_ctx_source(arch: str = None) -> str:
    """`arch`'s Layer-3 context-switch unit (a `runtime/` basename) on THIS host.

    Measured, not assumed: an ELF assembler rejects the aarch64 assembly at its
    first directive —

        clang -target aarch64-linux-gnu -c runtime/fire_coro_ctx_aarch64.S
        error: expected string
            .section __TEXT,__text,regular,pure_instructions

    — so a Linux arm64 host must take the same portable unit x86_64 takes
    everywhere. Selecting it by architecture alone made the runtime dylib
    unbuildable on a Linux arm64 runner, which is Stage A (the runtime build)
    of the formal ELF bind, `FORMAL_elf_runtime_not_built-part4-part1-part3`.

    The two axes are distinct and both are needed: x86_64 is never given
    aarch64 assembly (a target-arch question — the assembler rejects registers
    of another architecture), and a Linux host is never given Mach-O assembly
    (a target-container question). `target_arch` is where the arch spelling
    already lives, so the second axis lives here too instead of being spelled
    out by each caller.
    """
    if platform.system() == 'Darwin' and normalize_arch(arch) in _CORO_CTX_ASM:
        return _CORO_CTX_ASM[normalize_arch(arch)]
    return _CORO_CTX_PORTABLE
