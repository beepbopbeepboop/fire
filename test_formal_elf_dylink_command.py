#!/usr/bin/env python3
"""test_formal_elf_dylink_command.py -- the Linux arm of the runtime dylib link
command and the host-target flag policy, pinned with the host seam injected.

Stage A of the formal ELF bind builds `runtime/` with the HOST toolchain. On a
non-Darwin host that build is `build_stdlib_dylib._dylink`'s else arm: a
`gcc -shared -fPIC` link with no install name, no `-arch`, no `-lSystem`,
`-Wl,--allow-shlib-undefined` only when unresolved symbols are allowed, and
`-Wl,--undefined=<sym>` (never ld64's `-U`, which GNU ld rejects as an unknown
option) for a forced-undefined symbol -- while `target_arch.arch_flags` is
empty, because a non-Darwin artifact has only the host's architecture.

Nothing on the pool pinned any of that: every dylib test builds and reads a
Mach-O artifact on a Darwin host, so a change to the Linux arm of `_dylink` or
to `arch_flags` would first be seen by a real Linux run, where it would read as
a Stage A build failure ("the runtime dylib did not build") rather than as the
command-builder regression it is. This file reaches that arm on any host by
patching `platform.system`, and it compiles nothing: the checks below are about
the argv a builder RETURNS and the flags a policy FUNCTION returns, so no
compiler, no `memslot` and no `lean` is involved.

Both arms are pinned, not just the one this host reaches. A Linux-only pin
would pass on a tree whose Darwin arm had been deleted, and a Darwin-only pin
is what the existing dylib suites already are; simulated `Darwin` checks keep
the two arms demonstrably distinct without weakening either.

    python3 test_formal_elf_dylink_command.py

Exits 0 on Darwin and on Linux, and its last line is `N/N checks passed`.
"""

import os
import platform
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_stdlib_dylib as bsd  # noqa: E402
import target_arch as ta  # noqa: E402

DRIVER = 'gcc'
OUT = '/build/libruntime.so'
OBJS = ['/build/a.o', '/build/b.o']
BASE = [DRIVER, '-shared', '-fPIC', '-o', OUT]

ALLOW_UNDEFINED = '-Wl,--allow-shlib-undefined'
DARWIN_ONLY = ('-dynamiclib', '-install_name', '-arch', '-lSystem',
               '-undefined', 'dynamic_lookup')

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def _on(system):
    """The host seam: `platform.system()` as `system` for the block's duration.

    `build_stdlib_dylib` and `target_arch` both do `import platform` and call
    `platform.system()` at call time, so patching the module attribute reaches
    both without touching either module's source.
    """
    return mock.patch.object(platform, 'system', return_value=system)


def test_linux_command_shape():
    """The Linux link is `driver -shared -fPIC -o out <objs>`, with nothing
    inherited from the Mach-O arm."""
    with _on('Linux'):
        cmd = bsd._dylink(DRIVER, OUT, OBJS, undefined=False, arch='arm64')
    check(cmd[:5] == BASE,
          'Linux: the argv begins [driver, -shared, -fPIC, -o, out]', str(cmd[:5]))
    check(cmd[5:] == OBJS,
          'Linux: the objects follow the -o out pair, in order', str(cmd[5:]))
    for token in ('-dynamiclib', '-install_name', '-arch', '-lSystem',
                  ALLOW_UNDEFINED):
        check(token not in cmd,
              f'Linux: the argv carries no {token}', str(cmd))


def test_force_undefined_follows_the_linker():
    """`force_undefined` speaks each arm's linker: ld64 `-U` on Darwin, GNU
    `--undefined=` elsewhere -- the spelling `runtime_dylib` always passes
    (`force_undefined=['malloc']`), and the one every case above left at its
    `None` default, which is how `-Wl,-U,malloc` reached GNU ld unnoticed.
    GNU ld has no `-U` (an unknown option is fatal there), and neither does
    lld's ELF driver, so on the Linux arm the Darwin token is a Stage A link
    failure that reads as "the runtime dylib did not build"."""
    with _on('Linux'):
        cmd = bsd._dylink(DRIVER, OUT, OBJS, force_undefined=['malloc'])
    check(cmd == BASE + OBJS + ['-Wl,--undefined=malloc'],
          'Linux/force_undefined: exactly one -Wl,--undefined=malloc, after '
          'every object and nothing else added', str(cmd))
    check(not any(tok.startswith('-Wl,-U,') or tok == '-U' for tok in cmd),
          'Linux/force_undefined: no -U-shaped token reaches GNU ld', str(cmd))

    with _on('Darwin'):
        cmd = bsd._dylink(DRIVER, OUT, OBJS, force_undefined=['malloc'])
    check(cmd.count('-Wl,-U,malloc') == 1,
          'Darwin/force_undefined: -Wl,-U,malloc appears exactly once', str(cmd))
    check(not any(tok.startswith('-Wl,--undefined=') for tok in cmd),
          'Darwin/force_undefined: the GNU spelling is not on the Mach-O '
          'link line', str(cmd))
    check(max(cmd.index(o) for o in OBJS) < cmd.index('-Wl,-U,malloc')
          < cmd.index('-lSystem'),
          'Darwin/force_undefined: the flag follows every object and '
          'precedes -lSystem', str(cmd))


def test_linux_undefined_allows_shlib_undefined_only():
    """`undefined=True` adds exactly `-Wl,--allow-shlib-undefined`, and nothing
    from the Darwin arm (`-undefined dynamic_lookup`)."""
    with _on('Linux'):
        cmd = bsd._dylink(DRIVER, OUT, OBJS, undefined=True, arch='arm64')
    check(cmd.count(ALLOW_UNDEFINED) == 1,
          'Linux/undefined: --allow-shlib-undefined appears exactly once', str(cmd))
    check([x for x in cmd if x != ALLOW_UNDEFINED] == BASE + OBJS,
          'Linux/undefined: that flag is the ONLY difference from the resolved '
          'link', str(cmd))
    for token in DARWIN_ONLY:
        check(token not in cmd,
              f'Linux/undefined: nothing from the Darwin arm ({token})', str(cmd))


def test_linux_rpath_and_extra_libs():
    """`rpath` is a `-Wl,-rpath,` pair on Linux, and libraries follow every
    object rather than being interleaved with them (a linker resolves
    left-to-right, so an object after the library that fills its undefined
    symbols is a different question)."""
    with _on('Linux'):
        cmd = bsd._dylink(DRIVER, OUT, OBJS, rpath='/r')
    check(cmd.count('-Wl,-rpath,/r') == 1,
          'Linux: rpath="/r" adds one -Wl,-rpath,/r', str(cmd))
    check([x for x in cmd if x != '-Wl,-rpath,/r'] == BASE + OBJS,
          'Linux: the rpath flag is the only addition', str(cmd))

    with _on('Linux'):
        cmd = bsd._dylink(DRIVER, OUT, OBJS, extra_libs=['/l/libz.so'])
    check(cmd[5:] == OBJS + ['/l/libz.so'],
          'Linux: every object precedes every library, never interleaved',
          str(cmd[5:]))


def test_linux_link_driver_override():
    """`link_driver` replaces the driver and leaves the rest of the command
    shape alone -- the C++-derived runtime unit is the reason the link driver
    can be g++ at all."""
    with _on('Linux'):
        cmd = bsd._dylink(DRIVER, OUT, OBJS, link_driver='g++', arch='arm64')
    check(cmd[0] == 'g++',
          'Linux: link_driver="g++" is the driver', str(cmd[0]))
    check(cmd[1:5] == BASE[1:],
          'Linux: the driver override changes nothing else in the prefix',
          str(cmd[1:5]))
    check(all(o in cmd and cmd.index('-o') < cmd.index(o) for o in OBJS),
          'Linux: the objects still follow the -o out pair', str(cmd))


def test_darwin_command_shape_stays_distinct():
    """The Darwin arm still emits its own load-command shape. Without this, a
    tree that had lost `-dynamiclib`/`-install_name`/`-lSystem` would still be
    green on every Linux-only check above, and the two arms would no longer be
    distinguishable from one another."""
    with _on('Darwin'):
        cmd = bsd._dylink(DRIVER, OUT, OBJS, undefined=False, arch='arm64')
    check('-dynamiclib' in cmd,
          'Darwin: the link is -dynamiclib', str(cmd))
    check('-install_name' in cmd and '@rpath/' + os.path.basename(OUT) in cmd,
          'Darwin: the install name is the @rpath/<basename> pair', str(cmd))
    check(any(cmd[i] == '-arch' and cmd[i + 1] == 'arm64'
              for i in range(len(cmd) - 1)),
          'Darwin: the target arch reaches the link step as -arch arm64', str(cmd))
    check('-lSystem' in cmd and cmd.index('-lSystem') > max(cmd.index(o) for o in OBJS),
          'Darwin: -lSystem follows every object', str(cmd))
    check(ALLOW_UNDEFINED not in cmd,
          'Darwin: the GNU shlib flag is not on the Mach-O link line', str(cmd))


def test_arch_flags_follow_the_host_container():
    """The flag policy in one place: a non-Darwin artifact has only the host's
    architecture, so the foreign-target flag is empty there; Darwin still
    carries `-arch <target>`."""
    with _on('Linux'):
        check(ta.arch_flags('x86_64') == (),
              "Linux: arch_flags('x86_64') is empty", str(ta.arch_flags('x86_64')))
        check(ta.arch_flags('arm64') == (),
              "Linux: arch_flags('arm64') is empty", str(ta.arch_flags('arm64')))
    with _on('Darwin'):
        check(ta.arch_flags('x86_64') == ('-arch', 'x86_64'),
              "Darwin: arch_flags('x86_64') is ('-arch', 'x86_64')",
              str(ta.arch_flags('x86_64')))
        check(ta.arch_flags('arm64') == ('-arch', 'arm64'),
              "Darwin: arch_flags('arm64') is ('-arch', 'arm64')",
              str(ta.arch_flags('arm64')))
    # The REAL host, unpatched, must agree with its own platform.system() --
    # on the Darwin host this runs on today, that is the '-arch' pair.
    real = platform.system()
    expected = ('-arch', ta.normalize_arch('x86_64')) if real == 'Darwin' else ()
    check(ta.arch_flags('x86_64') == expected,
          f'real host ({real}): arch_flags follows the host container',
          str(ta.arch_flags('x86_64')))


def test_linux_runtime_units_end_with_the_portable_context_switch():
    """One line, so this part fails if the link-command policy and the
    `runtime_units` decision ever diverge: Linux/arm64's runtime ends with the
    portable `<ucontext.h>` context switch as a C unit (the hand-written
    aarch64 switch is Mach-O and an ELF assembler rejects it)."""
    with _on('Linux'):
        units = bsd.runtime_units('arm64')
    src, lang, flags = units[-1]
    check(os.path.basename(src) == 'fire_coro_ctx_generic.c' and lang == 'c',
          'Linux/arm64: runtime_units ends with the portable context switch, '
          'as a C unit', f'{os.path.basename(src)!r}, lang={lang!r}')
    check(all('-arch' not in unit_flags
              for _src, _lang, unit_flags in units),
          'Linux/arm64: no runtime unit carries a -arch flag', str(flags))


def test_runtime_export_classification_matches_the_host_nm_prefix():
    """The runtime dylib's reflection table is kept on Linux as well as Darwin.

    `classify_export_entries` cross-checks every header-declared entry
    against what `nm` says the objects define, and the spelling of a C
    symbol in that report is a container fact: Darwin's `nm` prefixes a C
    name with one underscore, GNU/ELF's reports it bare. A classifier that
    always expected `'_' + sym` dropped EVERY `mojo_*` entry on a Linux
    host (measured: `runtime_export_entries` kept none of the runtime's
    header surface, so the Linux runtime dylib shipped an empty
    `__mojo_reflect` table while Darwin kept its full one). The entries
    here come from the real header parser, and the simulated Linux and
    Darwin `defined` sets use each host's own `nm` spelling."""
    entries = [e for e in bsd.reflect.collect_runtime_exports_h(
                   os.path.join(bsd.RUNTIME, 'fire_runtime.h'))
               if e['name'] == 'mojo_strlen']
    check(len(entries) == 1,
          'the runtime header parser yields the mojo_strlen export', str(entries))
    with _on('Linux'):
        kept, misresolved, undefined = bsd.classify_export_entries(
            entries, {'mojo_strlen'})
        check([e['name'] for e in kept] == ['mojo_strlen'],
              'Linux: a bare C name in the nm-defined set keeps the '
              'mojo_strlen export',
              f'kept={[e["name"] for e in kept]}, '
              f'misresolved={misresolved}, undefined={undefined}')
        check(not misresolved and not undefined,
              'Linux: the bare-name match is neither misresolved nor '
              'undefined', f'{misresolved!r}, {undefined!r}')
        kept, misresolved, undefined = bsd.classify_export_entries(
            entries, set())
        check(not kept and undefined == ['mojo_strlen'],
              'Linux: a name nm does not report stays undefined (the '
              'control that the bare-name match is a real check)',
              f'kept={kept!r}, undefined={undefined!r}')
    with _on('Darwin'):
        kept, misresolved, undefined = bsd.classify_export_entries(
            entries, {'_mojo_strlen'})
        check([e['name'] for e in kept] == ['mojo_strlen'],
              'Darwin: the Mach-O nm spelling (one leading underscore) '
              'still keeps the mojo_strlen export',
              f'kept={[e["name"] for e in kept]}, '
              f'misresolved={misresolved}, undefined={undefined}')
        check(not misresolved and not undefined,
              'Darwin: the underscore-prefixed match is neither '
              'misresolved nor undefined',
              f'{misresolved!r}, {undefined!r}')


def main():
    test_linux_command_shape()
    test_force_undefined_follows_the_linker()
    test_linux_undefined_allows_shlib_undefined_only()
    test_linux_rpath_and_extra_libs()
    test_linux_link_driver_override()
    test_darwin_command_shape_stays_distinct()
    test_arch_flags_follow_the_host_container()
    test_linux_runtime_units_end_with_the_portable_context_switch()
    test_runtime_export_classification_matches_the_host_nm_prefix()
    passed = sum(1 for ok, _what in RESULTS if ok)
    total = len(RESULTS)
    print(f"{passed}/{total} checks passed", flush=True)
    return 0 if passed == total else 1


if __name__ == '__main__':
    sys.exit(main())
