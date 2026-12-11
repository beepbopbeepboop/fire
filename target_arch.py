"""The build TARGET architecture, in one spelling, and the flags that select it.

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
