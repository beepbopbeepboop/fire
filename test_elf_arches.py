#!/usr/bin/env python3
"""test_elf_arches.py — `build_stdlib_dylib.arches_of` reads an ELF object's
architecture from its header, not from `lipo`/`file(1)` text.

The bug this pins (the `FORMAL_elf_runtime_not_built` doc was deleted with the fix): `arches_of`
answered an ELF file by asking `lipo -archs` and then parsing `file -b`'s prose.
Neither is a contract for an ELF file. `lipo` refuses a non-Mach-O outright, and
`file(1)` is an optional package that a minimal Linux host does not have. With
no `file` on PATH the answer was the empty set, and `_arch_or_die` then refused
every ELF runtime build for an artifact that was exactly right.

The fix reads `e_machine` out of the ELF header (bytes 18-19, in the byte order
named by `e_ident[EI_DATA]`) and maps it to the project's arch spelling. The
ELF path makes no `lipo` or `file` call at all. The Mach-O path is unchanged.

Cases:
  * synthetic ELF64 headers for x86-64 and aarch64 (and the unknown / truncated
    / wrong-class negatives) — with `lipo` and `file` made unavailable, so the
    test can only pass if the answer came from the header;
  * the ELF path makes no subprocess call (asserted by making `subprocess.run`
    raise);
  * one real object built by a real compiler: `gcc -shared -fPIC` on a Linux
    host (the ELF runtime's own toolchain); on any other host, `clang -target
    <linux triple> -c`, which needs no Linux sysroot for a header-free unit and
    produces the same ELF machine field. Its architecture is read back through
    `_arch_or_die` exactly as the runtime build does.

Run directly: `python3 test_elf_arches.py`. Exits 0 only if every case passes.
Writes only under a temporary directory.
"""
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
from unittest import mock

import build_stdlib_dylib as bsd

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    print(('PASS  ' if ok else 'FAIL  ') + what
          + ('' if ok or not detail else f': {detail}'), flush=True)


# ---------------------------------------------------------------- fixtures

def elf64_header(e_machine, endian='<'):
    """The first 64 bytes of a valid ELF64 object with the given e_machine."""
    h = bytearray(64)
    h[0:4] = b'\x7fELF'
    h[4] = 2                      # EI_CLASS: ELFCLASS64
    h[5] = 1 if endian == '<' else 2   # EI_DATA: little / big endian
    h[6] = 1                      # EI_VERSION
    struct.pack_into(endian + 'HH', h, 16, 1, e_machine)  # e_type=REL, e_machine
    struct.pack_into(endian + 'I', h, 20, 1)              # e_version
    return bytes(h)


def write(d, name, data):
    p = os.path.join(d, name)
    with open(p, 'wb') as f:
        f.write(data)
    return p


def without_system_readers(fn):
    """Run `fn` with lipo and file(1) unavailable: a minimal Linux host."""
    real_which = shutil.which

    def which(cmd, *a, **k):
        if cmd in ('lipo', 'file'):
            return None
        return real_which(cmd, *a, **k)
    with mock.patch.object(bsd.shutil, 'which', which):
        return fn()


def no_subprocess(fn):
    """Run `fn` with every subprocess call made to raise: proves a code path
    spawns nothing."""
    def boom(*a, **k):
        raise AssertionError(f'subprocess called: {a[0] if a else k}')
    with mock.patch.object(bsd.subprocess, 'run', boom):
        return fn()


# ------------------------------------------------------------------ cases

def case_synthetic(d):
    x86 = write(d, 'x86.o', elf64_header(0x3e))
    a64 = write(d, 'a64.o', elf64_header(0xb7))

    got = without_system_readers(lambda: bsd.arches_of(x86))
    check(got == frozenset({'x86_64'}),
          'ELF x86-64 header (e_machine 0x3e) reads as x86_64 with no lipo/file',
          f'got {sorted(got)}')

    got = without_system_readers(lambda: bsd.arches_of(a64))
    check(got == frozenset({bsd.normalize_arch('aarch64')}),
          'ELF aarch64 header (e_machine 0xb7) reads as the canonical arm64',
          f'got {sorted(got)}')


def case_no_subprocess(d):
    x86 = write(d, 'x86_nosub.o', elf64_header(0x3e))
    a64 = write(d, 'a64_nosub.o', elf64_header(0xb7))
    got = no_subprocess(lambda: bsd.arches_of(x86))
    check(got == frozenset({'x86_64'}),
          'ELF path spawns no lipo/file process (x86-64)', f'got {sorted(got)}')
    got = no_subprocess(lambda: bsd.arches_of(a64))
    check(got == frozenset({'arm64'}),
          'ELF path spawns no lipo/file process (aarch64)', f'got {sorted(got)}')


def case_big_endian(d):
    # e_machine is read in the file's own byte order, not the host's.
    be = write(d, 'x86_be.o', elf64_header(0x3e, endian='>'))
    got = without_system_readers(lambda: bsd.arches_of(be))
    check(got == frozenset({'x86_64'}),
          'big-endian ELF64 e_machine is read in the file byte order',
          f'got {sorted(got)}')


def case_unknown_is_empty(d):
    # An e_machine we do not name must be UNKNOWN (empty), never a guess.
    unknown = write(d, 'riscv_or_other.o', elf64_header(0xf3))   # EM_RISCV
    got = without_system_readers(lambda: bsd.arches_of(unknown))
    check(got == frozenset(),
          'unknown ELF e_machine returns the empty set (UNKNOWN)',
          f'got {sorted(got)}')


def case_truncated_and_garbage_are_empty(d):
    short = write(d, 'short.o', b'\x7fELF\x02\x01\x01' + b'\x00' * 5)
    got = without_system_readers(lambda: bsd.arches_of(short))
    check(got == frozenset(),
          'truncated ELF header (shorter than e_machine) returns empty',
          f'got {sorted(got)}')
    junk = write(d, 'junk.bin', bytes(range(256)) * 2)
    got = without_system_readers(lambda: bsd.arches_of(junk))
    check(got == frozenset(),
          'non-ELF, non-Mach-O bytes with no system reader return empty',
          f'got {sorted(got)}')


def case_real_object(d):
    """A real compiler's ELF output, read back through the same check the
    runtime build uses."""
    machine = platform.machine().lower()
    if machine in ('arm64', 'aarch64'):
        triple, want = 'aarch64-linux-gnu', 'arm64'
    elif machine in ('x86_64', 'amd64'):
        triple, want = 'x86_64-linux-gnu', 'x86_64'
    else:
        check(False, f'real ELF object: host machine {machine!r} has a known arch',
              'no triple mapping for this host')
        return
    src = write(d, 'probe.c', b'int mojo_probe(void) { return 0; }\n')
    out = os.path.join(d, 'probe.o')
    if platform.system() == 'Linux':
        gcc = shutil.which('gcc') or shutil.which('cc')
        cmd = [gcc, '-shared', '-fPIC', '-o', os.path.join(d, 'probe.so'), src]
        out = os.path.join(d, 'probe.so')
        label = 'gcc -shared -fPIC'
    else:
        clang = shutil.which('clang')
        cmd = [clang, '-target', triple, '-fPIC', '-c', '-o', out, src]
        label = f'clang -target {triple} -c'
    if not cmd[0]:
        check(False, f'real ELF object: {label} available', 'compiler not found')
        return
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        check(False, f'real ELF object: {label} builds', r.stderr.strip())
        return
    with open(out, 'rb') as f:
        magic = f.read(4)
    check(magic == b'\x7fELF', f'real ELF object from {label} is ELF',
          f'magic {magic!r}')
    got = bsd.arches_of(out)
    check(want in got, f'real ELF object from {label} contains {want}',
          f'got {sorted(got)}')
    try:
        bsd._arch_or_die(out, want, 'probe object')
        ok, detail = True, ''
    except bsd.ArchError as e:
        ok, detail = False, str(e)
    check(ok, f'_arch_or_die passes for the real ELF object ({want})', detail)


def main():
    d = tempfile.mkdtemp(prefix='elf_arches_')
    try:
        case_synthetic(d)
        case_no_subprocess(d)
        case_big_endian(d)
        case_unknown_is_empty(d)
        case_truncated_and_garbage_are_empty(d)
        case_real_object(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    failed = [w for ok, w in RESULTS if not ok]
    print(f'\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed')
    return 0 if not failed else 1


if __name__ == '__main__':
    sys.exit(main())
