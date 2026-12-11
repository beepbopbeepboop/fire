#!/usr/bin/env python3
"""test_formal_elf_runtime_bind.py -- build-and-bind half of the ELF runtime.

FORMAL ELF part 1 (bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md): a formal
image that calls a word-shaped `mojo_*` helper, asked for as an ELF, must build
and bind on a Linux host. Before this part the ELF ask on Linux either raised
`FormalBuildError` or produced an image whose link line did not carry the
runtime library. This file pins the three things that prove it does not:

1. `compile_formal(..., fmt="elf")` returns an image without raising.
2. The bind audit reports the runtime symbol bound: the call's name is in
   `runtime_calls` (the set `_runtime_library_for` put on the link line for),
   and it is not reported as dangling -- the audit raises if it is.
3. Read back from the produced file, `DT_NEEDED` names the runtime library
   (`formal/elf.py::_dyn_entries`), so the loader will open it.

Why it is Linux-only: `formal/build.py::_runtime_library_for` offers nothing on
a cross-host ask (`fmt != default_format(arch)`), and `runtime_dylib` builds the
runtime with the host toolchain into the host's own container. On a macOS host
an ELF image is refused by design, so this file reports the skip and exits 0
without counting it as the part being done. The proof has to run on a Linux
runner.

The image is asked for in the HOST's architecture (`target_arch.normalize_arch`),
never a hardcoded one: off Darwin `target_arch.arch_flags` is empty, so the
host toolchain can build the runtime only for the host architecture, and
asking `compile_formal` for, say, `arm64` on an x86_64 Linux host would have
the runtime build refuse with `ArchError` before any bind happened -- a
failure of the ask, not of the bind this file exists to prove. (The arm64
ELF writer/reader shapes are pinned host-independently by
`test_formal_elf_needed_roundtrip.py` and
`test_formal_runtime_manifest_elf.py`; what only a Linux host can show is
the real runtime building, binding, and landing in `DT_NEEDED`.)

    python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py
"""

import os
import sys
import tempfile
import traceback

import formal.build as B
from formal import elf
from target_arch import normalize_arch

PROGRAM = (
    "def main():\n"
    "    return mojo_strlen(\"hello\")\n"
)

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def needed_names(path):
    """The `DT_NEEDED` names of the ELF at `path` (`formal/elf.py::dt_needed_names`)."""
    with open(path, 'rb') as f:
        return elf.dt_needed_names(f.read(), path)


def test_elf_word_call_builds_binds_and_needs_runtime(work):
    src = os.path.join(work, 'elfbind.mojo')
    with open(src, 'w') as f:
        f.write(PROGRAM)
    host_arch = normalize_arch()
    out = os.path.join(work, f'elfbind.{host_arch}.elf')
    host_fmt = B.default_format(host_arch)
    if host_fmt != 'elf':
        print(f"SKIP  host container is {host_fmt!r}, not ELF: the ELF runtime "
              "is built only on a Linux host, so this is NOT the part being "
              "done -- run it on a Linux runner", flush=True)
        return
    try:
        r = B.compile_formal(src, output=out, arch=host_arch, fmt='elf',
                             prove=False, check=False)
    except B.FormalBuildError as e:
        check(False, 'compile_formal(fmt="elf") on a Linux host does not raise '
              'FormalBuildError', str(e))
        return
    check(True, 'compile_formal(fmt="elf") on a Linux host returns an image')

    check('mojo_strlen' in set(r.get("runtime_calls") or []),
          'the bind audit reports mojo_strlen bound to the runtime library '
          '(it is in runtime_calls, so it was not left dangling)',
          repr(r.get("runtime_calls")))

    libs = [os.path.basename(p) for p in r.get("linked_dylibs") or []]
    check(any('libmojostdlib' in n for n in libs),
          'the runtime library is on the ELF link line', repr(libs))

    names = needed_names(r["path"])
    runtime_needed = [n for n in names if 'libmojostdlib' in n]
    check(bool(runtime_needed),
          'DT_NEEDED in the produced ELF names the runtime library',
          repr(names))
    check(all(n in names for n in libs),
          'every library on the link line is a DT_NEEDED in the image',
          f'link line {libs!r}, DT_NEEDED {names!r}')


def main():
    work = tempfile.mkdtemp(prefix='formal_elfbind_')
    try:
        test_elf_word_call_builds_binds_and_needs_runtime(work)
    except Exception:
        check(False, 'test_elf_word_call_builds_binds_and_needs_runtime raised',
              traceback.format_exc())
    failed = [w for ok, w in RESULTS if not ok]
    passed = len(RESULTS) - len(failed)
    print(f"{passed}/{len(RESULTS)} checks passed", flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
