#!/usr/bin/env python3
"""test_formal_elf_runtime_run.py -- execution half of the ELF runtime.

FORMAL ELF part 1 of the replan (bugs/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md).
`test_formal_elf_runtime_bind.py` proves that a word-shaped `mojo_*` helper ELF
image is BUILT and BOUND: its `DT_NEEDED` names the runtime library. This file
consumes that image and EXECUTES it, and pins three things:

1. `DT_NEEDED`, read back from the produced file with
   `formal/elf.py::dt_needed_names`, names the runtime library.
2. `DT_RUNPATH`, read back with `formal/elf.py::dt_runpath_names`, carries a
   directory that actually holds each non-libc `DT_NEEDED` file: the runtime
   lives in the CAS, in no system directory, so a bare soname with no search
   path is a loader failure at launch (`test_elf_image_carries_runpath_for_
   linked_library` pins the same fact host-independently, through a linked
   fake ELF library, so it is checked on every host and not only on Linux).
3. Running the image does not fail in the loader: stderr carries no
   shared-library load error, and the exit status is not the loader's 127.
4. The image's exit code equals the value of `def main(): return
   mojo_strlen("hello")`.

`PT_INTERP` (the loader path read back with `elf.elf_interp_name`) and the
startup stub's exit (an `exit` extern call below `func_offset`) are the two
load-bearing companions of the `DT_NEEDED`/`DT_RUNPATH` pair: without a
`PT_INTERP` the kernel treats the image as static and ld.so never runs, and
ld.so JUMPS to the entry (no return address), so the stub must leave via
`exit(main's value)` rather than `ret`. Both are pinned host-independently in
`test_elf_image_carries_runpath_for_linked_library`.

The expected value is the length of the literal `"hello"` computed by Python,
NOT by `python3 fire.py run`. Measured on this tree, `fire.py run` cannot serve
as the oracle for this program: it rejects `mojo_strlen` with "use of unknown
declaration" (exit 1), and it exits 0 for `def main(): return 5`, so its exit
code never carries `main`'s return value. Python's `len` is the same
definition the runtime's `mojo_strlen` implements (a byte count of a
NUL-terminated string), so it is an independent oracle for the value.

Why the EXECUTION half is Linux-only: the ELF runtime is built with the host
toolchain, and `formal/build.py::default_format` gives a Mach-O host no ELF
runtime at all. On a non-ELF host the execution case prints SKIP and adds no
checks; the build-and-search-path case above still runs (it hands
`compile_formal` a fake ELF library through `link_dylibs`, which the ELF path
accepts on any host), but that does NOT count as the part being done. The
execution proof has to run on a Linux runner.

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py
"""

import os
import subprocess
import sys
import tempfile
import traceback

import formal.build as B
from formal import elf
from target_arch import normalize_arch
from test_formal_elf_runtime_bind import PROGRAM

RUNTIME_LIB = 'libmojostdlib'
# The loader's exit status when it cannot map a DT_NEEDED library.
LOADER_FAILURE_STATUS = 127
LOADER_ERRORS = ('error while loading shared libraries',
                 'cannot open shared object file')
RUN_TIMEOUT_S = 60

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def expected_exit():
    """The value `PROGRAM`'s `main` returns: the byte length of "hello".

    An independent oracle for `mojo_strlen("hello")`; see the module docstring
    for why `fire.py run` is not used here.
    """
    return len("hello".encode('utf-8'))


def needed_names(path):
    """The `DT_NEEDED` names of the ELF at `path` (`formal/elf.py::dt_needed_names`)."""
    with open(path, 'rb') as f:
        return elf.dt_needed_names(f.read(), path)


def runpath_names(path):
    """The `DT_RUNPATH` directories of the ELF at `path` (`elf.dt_runpath_names`)."""
    with open(path, 'rb') as f:
        return elf.dt_runpath_names(f.read(), path)


def interp_name(path):
    """The `PT_INTERP` loader path of the ELF at `path` (`elf.elf_interp_name`)."""
    with open(path, 'rb') as f:
        return elf.elf_interp_name(f.read(), path)


def test_elf_image_carries_runpath_for_linked_library(work):
    """Host-independent: an x86_64 ELF image carries DT_RUNPATH for its libs.

    The execution case below cannot run on a Mach-O host, but the defect it
    would have hit first — a `DT_NEEDED` naming the CAS runtime with no
    search path, so `ld.so` fails at launch — is a property of the produced
    FILE, and the ELF build path accepts a linked library on any host. So:
    hand `compile_formal` a fake ELF runtime (a `build_elf_dylib` image
    exporting `mojo_strlen`, in a CAS-shaped subdirectory, with the manifest
    `runtime_manifest` writes) through `link_dylibs`, and read the produced
    image back. Before the `DT_RUNPATH` fix the image named the library and
    carried no directory for it; the Mach-O twin has written the equivalent
    `LC_RPATH` (`macho_linker.rpath_entries`) all along. On a Linux host the
    real runtime is on the line too, so the assertions are membership, not
    equality.
    """
    libdir = os.path.join(work, 'cas', 'rtdylib')
    os.makedirs(libdir)
    fake_name = 'libmojostdlib.x86_64.deadbeef.so'
    fake = os.path.join(libdir, fake_name)
    blob = elf.build_elf_dylib(
        b'\x31\xc0\xc3',  # xor eax, eax; ret — never executed here
        base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_strlen",
                  "entry": elf.DYLIB_BASE + 0x1000}],
        soname=fake_name)
    with open(fake, 'wb') as f:
        f.write(blob)
    B.write_dylib_manifest(fake, '@rpath/' + fake_name, [{
        "module": "mojo_runtime", "name": "mojo_strlen",
        "symbol": "mojo_strlen", "arity": None, "signature": "", "kind": 0,
    }])

    src = os.path.join(work, 'elfrunpath.mojo')
    with open(src, 'w') as f:
        f.write(PROGRAM)
    out = os.path.join(work, 'elfrunpath.x86_64.elf')
    try:
        r = B.compile_formal(src, output=out, arch='x86_64', fmt='elf',
                             prove=False, check=False, link_dylibs=[fake])
    except B.FormalBuildError as e:
        check(False, 'compile_formal(arch="x86_64", fmt="elf") with a linked '
              'ELF library does not raise FormalBuildError', str(e))
        return
    check(True, 'compile_formal(arch="x86_64", fmt="elf") with a linked ELF '
          'library returns an image')

    names = needed_names(r["path"])
    check(fake_name in names,
          'DT_NEEDED in the produced ELF names the linked library',
          repr(names))

    runpaths = runpath_names(r["path"])
    check(os.path.abspath(libdir) in [os.path.abspath(p) for p in runpaths],
          "DT_RUNPATH carries the linked library's own directory, so the "
          "loader can find what DT_NEEDED names",
          f'runpaths {runpaths!r}, library dir {libdir!r}')

    # The loader must be INVOKED for any of that to matter: a dynamic ET_EXEC
    # with no PT_INTERP is static to the kernel, which jumps straight to the
    # startup stub with the GOT still zero. And the stub ld.so jumps to (it
    # does not CALL it, so there is no return address to return to) must leave
    # via exit(main's value), not `ret` — a `ret` there pops argc as the
    # return address. Both are properties of the produced artifact/code, so
    # both are pinned here on any host: PT_INTERP read back from the file,
    # and an `exit` extern call site in the stub (below `func_offset`, where
    # the stub's `getrlimit` call already lives and where
    # `x86_64_proof_gen._program_externs` does not count it as a program call).
    interp = interp_name(r["path"])
    check(interp == elf.DEFAULT_INTERP,
          'PT_INTERP names the dynamic loader, so executing the image runs '
          'ld.so (DT_NEEDED, DT_RUNPATH and the GOT relocations are its '
          'instructions, and without an interpreter the kernel ignores them)',
          repr(interp))

    info = r.get("info") or {}
    func_offset = info.get("func_offset")
    stub_exits = [e for e in (info.get("extern_calls") or [])
                  if e.get("sym") == "exit" and func_offset is not None
                  and e.get("addr") is not None and e["addr"] < func_offset]
    check(bool(stub_exits),
          "the ELF startup stub exits via exit(main's return value) rather "
          "than ret, because ld.so jumps to the entry with argc on the stack "
          "and no return address",
          f'extern_calls {info.get("extern_calls")!r}, '
          f'func_offset {func_offset!r}')


def test_elf_word_call_runs_and_exits_with_value(work):
    src = os.path.join(work, 'elfrun.mojo')
    with open(src, 'w') as f:
        f.write(PROGRAM)
    host_arch = normalize_arch()
    out = os.path.join(work, f'elfrun.{host_arch}.elf')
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

    names = needed_names(r["path"])
    check(any(RUNTIME_LIB in n for n in names),
          'DT_NEEDED in the produced ELF names the runtime library',
          repr(names))

    # The other half of the load instruction: a soname the loader is given no
    # directory for is found only in system paths, and the runtime is in the
    # CAS. Read back, each non-libc DT_NEEDED must sit in a DT_RUNPATH dir.
    runpaths = runpath_names(r["path"])
    for n in names:
        if n == elf.DEFAULT_LIBC:
            continue
        check(any(os.path.exists(os.path.join(rp, n)) for rp in runpaths),
              f'DT_RUNPATH lets the loader find {n} (a runpath directory '
              'holds the file)',
              f'runpaths {runpaths!r}')

    try:
        p = subprocess.run([r["path"]], capture_output=True, timeout=RUN_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        check(False, 'the image runs to completion within the timeout',
              f'timed out after {RUN_TIMEOUT_S}s: {e}')
        return
    except OSError as e:
        check(False, 'the image can be executed', str(e))
        return
    stderr = p.stderr.decode('utf-8', 'replace')
    rc = p.returncode

    check(not any(s in stderr for s in LOADER_ERRORS),
          'the loader does not fail on a shared library (no load error on stderr)',
          repr(stderr))
    check(rc != LOADER_FAILURE_STATUS,
          'the exit status is not the loader failure status',
          f'exit {rc!r}')

    want = expected_exit()
    check(rc == want,
          f'the image exits with the value of mojo_strlen("hello") ({want})',
          f'exit {rc!r}, stderr {stderr!r}')


def main():
    work = tempfile.mkdtemp(prefix='formal_elfrun_')
    try:
        test_elf_image_carries_runpath_for_linked_library(work)
    except Exception:
        check(False, 'test_elf_image_carries_runpath_for_linked_library raised',
              traceback.format_exc())
    try:
        test_elf_word_call_runs_and_exits_with_value(work)
    except Exception:
        check(False, 'test_elf_word_call_runs_and_exits_with_value raised',
              traceback.format_exc())
    failed = [w for ok, w in RESULTS if not ok]
    passed = len(RESULTS) - len(failed)
    print(f"{passed}/{len(RESULTS)} checks passed", flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
