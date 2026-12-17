#!/usr/bin/env python3
"""test_formal_elf_runtime_run.py -- execution half of the ELF runtime.

Part 1 of the replan of FORMAL_elf_runtime_not_built-part4-part2-part2.md (DELETED)
created this harness and its literal case. Part 2 adds a case in which the value
the image exits with is COMPUTED, not a literal: the runtime helper's result
flows through an ordinary (non-`mojo_*`) formal function and through arithmetic
before it reaches the return register. Both cases are entries in ONE table
(`CASES`); the checks below loop over it, so a third case is one more row.

`test_formal_elf_runtime_bind.py` proves that a word-shaped `mojo_*` helper ELF
image is BUILT and BOUND: its `DT_NEEDED` names the runtime library. This file
consumes such an image and EXECUTES it, and pins these things per case:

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
4. The image's exit code equals the value the case's Python twin PRINTS.

`PT_INTERP` (the loader path read back with `elf.elf_interp_name`) and the
startup stub's exit tail are the two load-bearing companions of the
`DT_NEEDED`/`DT_RUNPATH` pair: without a `PT_INTERP` the kernel treats the
image as static and ld.so never runs, and ld.so JUMPS to the entry (no return
address), so the stub must leave by feeding `main`'s return register to the
Linux `exit_group` syscall rather than `ret`. Both are pinned
host-independently in `test_elf_image_carries_runpath_for_linked_library`;
the full tail chain (park, flush, status register, syscall number) is pinned
for the `_make_codegen` seam in `test_formal_elf_exit_status.py`.

The expected value is PRINTED by the case's Python twin and read by the test,
never hardcoded. The twin has the same shape as the Mojo program with Python's
`len` in place of the runtime's `mojo_strlen`, so `mojo_strlen` and the
arithmetic are checked against an independent implementation: the literal case
prints `len("hello")`, and the computed case prints `scale("hello")` where
`scale(s) = len(s) * 2 + 1`. `python3 fire.py run` cannot serve as the oracle:
measured on this tree it rejects `mojo_strlen` with "use of unknown
declaration" (exit 1), and it exits 0 for `def main(): return 5`, so its exit
code never carries `main`'s return value. Python's `len` is the same definition
the runtime's `mojo_strlen` implements (a byte count of a NUL-terminated
string), so it is an independent oracle for the value.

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
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import BudgetExceeded, run_captured, wall_run_lines  # noqa: E402

import formal.build as B
from formal import elf
from formal import x86_64_decode as DEC
from target_arch import normalize_arch
from test_formal_elf_runtime_bind import PROGRAM as LITERAL_PROGRAM

# Linux `__NR_exit_group` on x86-64 and RAX's register number: the two facts
# the startup stub's exit tail is decoded against below (the same pair
# `test_formal_elf_exit_status.py` pins for the `_make_codegen` seam).
X86_EXIT_GROUP = 231
RAX = 0

RUNTIME_LIB = 'libmojostdlib'
# The loader's exit status when it cannot map a DT_NEEDED library.
LOADER_FAILURE_STATUS = 127
LOADER_ERRORS = ('error while loading shared libraries',
                 'cannot open shared object file')

# Part 2's case: the helper's result flows through an ordinary formal function
# and through `* 2 + 1` before it reaches the return register, so a defect in
# argument passing, return-value handling or the runtime call ABI cannot hide
# behind a value that happens to be right.
SCALE_PROGRAM = (
    "def scale(s):\n"
    "    return mojo_strlen(s) * 2 + 1\n"
    "\n"
    "def main():\n"
    "    return scale(\"hello\")\n"
)
# The same shape in Python: `len` stands in for `mojo_strlen`, and `print`
# makes the value OBSERVED (the interpreter's exit code does not carry it).
SCALE_ORACLE = (
    "def scale(s):\n"
    "    return len(s) * 2 + 1\n"
    "\n"
    "def main():\n"
    "    print(scale(\"hello\"))\n"
    "\n"
    "main()\n"
)
LITERAL_ORACLE = "print(len(\"hello\"))\n"

# (name, program, Python twin whose stdout is the expected exit value). One
# table, one loop: the computed-value case is a row, not a copied test body.
CASES = [
    ("literal", LITERAL_PROGRAM, LITERAL_ORACLE),
    ("computed", SCALE_PROGRAM, SCALE_ORACLE),
]

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def expected_exit(work, name, oracle_src):
    """The value `name`'s image must exit with: what its Python twin prints.

    Runs the twin with THIS interpreter on the same host the image would run
    on, so the expected value is computed, never written down. Returns None
    (after recording a failed check) when the twin does not print one integer.
    """
    path = os.path.join(work, f'oracle_{name}.py')
    with open(path, 'w') as f:
        f.write(oracle_src)
    p = run_captured([sys.executable, path], text=True)
    if p.returncode != 0:
        check(False, f'{name}: the case oracle runs', p.stderr.strip())
        return None
    try:
        return int(p.stdout.strip())
    except ValueError:
        check(False, f'{name}: the case oracle prints one integer',
              repr(p.stdout))
        return None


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


def write_case(work, name, program):
    """Write `program` for case `name`; return its source and output paths."""
    src = os.path.join(work, f'elfrun_{name}.mojo')
    with open(src, 'w') as f:
        f.write(program)
    return src, os.path.join(work, f'elfrun_{name}.x86_64.elf')


def _stub_exit_tail(code, info):
    """`(ok, detail)`: this image's ELF startup stub leaves via `exit_group`.

    Decodes the stub in the `compile_formal` result's code linearly to
    `main`, and checks the tail after the stub's call to `main`: it ends in
    a syscall, the word before it loads RAX with `exit_group` (231), and no
    `ret` survives in the tail. The value fed to the syscall is `main`'s
    return register (parked in RBX across the fflush, per the fuller chain
    `test_formal_elf_exit_status.py` pins for the `_make_codegen` seam);
    the computed case is what makes that load-bearing here. (The bare seam
    alone refuses these programs -- `mojo_strlen` needs the linked
    library's symbols -- which is why the tail is decoded from the linked
    result, not a recompilation.)
    """
    main_off = info["labels"]["main"] - info["base_addr"]
    try:
        insns = DEC.decode_all(code, 0, main_off)
    except DEC.DecodeError as e:
        return False, f'stub does not decode linearly: {e}'
    call_idx = next(
        (i for i, ins in enumerate(insns)
         if ins.form == "call_rel32"
         and ins.offset + ins.length + ins.imm == main_off),
        None)
    if call_idx is None:
        return False, 'stub never calls main'
    tail = insns[call_idx + 1:]
    ok = (bool(tail) and tail[-1].form == "syscall"
          and len(tail) >= 2 and tail[-2].form == "mov_rm64_imm32"
          and tail[-2].rm == RAX and tail[-2].imm == X86_EXIT_GROUP
          and all(ins.form != "ret" for ins in tail))
    return ok, repr([(i.form, getattr(i, "rm", None), getattr(i, "imm", None))
                     for i in tail[-3:]])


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
    equality. Every case in `CASES` is built and read back.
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

    for name, program, _oracle in CASES:
        src, out = write_case(work, name, program)
        try:
            r = B.compile_formal(src, output=out, arch='x86_64', fmt='elf',
                                 prove=False, check=False, link_dylibs=[fake])
        except B.FormalBuildError as e:
            check(False, f'{name}: compile_formal(arch="x86_64", fmt="elf") '
                  'with a linked ELF library does not raise FormalBuildError',
                  str(e))
            continue
        check(True, f'{name}: compile_formal(arch="x86_64", fmt="elf") with a '
              'linked ELF library returns an image')

        names = needed_names(r["path"])
        check(fake_name in names,
              f'{name}: DT_NEEDED in the produced ELF names the linked library',
              repr(names))

        runpaths = runpath_names(r["path"])
        check(os.path.abspath(libdir) in [os.path.abspath(p) for p in runpaths],
              f"{name}: DT_RUNPATH carries the linked library's own directory, "
              "so the loader can find what DT_NEEDED names",
              f'runpaths {runpaths!r}, library dir {libdir!r}')

        # The loader must be INVOKED for any of that to matter: a dynamic
        # ET_EXEC with no PT_INTERP is static to the kernel, which jumps
        # straight to the startup stub with the GOT still zero. And the stub
        # ld.so jumps to (it does not CALL it, so there is no return address to
        # return to) must leave by feeding main's return register to the
        # `exit_group` syscall, not `ret` — a `ret` there pops argc as the
        # return address. Both are properties of the produced artifact/code,
        # so both are pinned here on any host: PT_INTERP read back from the
        # file, and the stub's exit tail decoded per case (`_stub_exit_tail`;
        # the fuller park/flush/status chain is pinned in
        # `test_formal_elf_exit_status.py`).
        interp = interp_name(r["path"])
        check(interp == elf.DEFAULT_INTERP,
              f'{name}: PT_INTERP names the dynamic loader, so executing the '
              'image runs ld.so (DT_NEEDED, DT_RUNPATH and the GOT '
              'relocations are its instructions, and without an interpreter '
              'the kernel ignores them)',
              repr(interp))

        tail_ok, tail_detail = _stub_exit_tail(r["code"], r["info"])
        check(tail_ok,
              f"{name}: the ELF startup stub exits via exit_group(main's "
              "return value) rather than ret, because ld.so jumps to the "
              "entry with argc on the stack and no return address",
              tail_detail)


def test_elf_word_call_runs_and_exits_with_value(work):
    """Execute every case's image and compare its status with its oracle.

    Linux-only by construction: the runtime library is built with the host
    toolchain into the host's container, and an ELF ask on a Mach-O host is
    refused by design (`formal/build.py::_runtime_library_for`). On such a
    host this prints SKIP and adds no checks, which does NOT count as the part
    being done.
    """
    host_arch = normalize_arch()
    host_fmt = B.default_format(host_arch)
    if host_fmt != 'elf':
        print(f"SKIP  host container is {host_fmt!r}, not ELF: the ELF runtime "
              "is built only on a Linux host, so this is NOT the part being "
              "done -- run it on a Linux runner", flush=True)
        return
    for name, program, oracle in CASES:
        src, out = write_case(work, name, program)
        try:
            r = B.compile_formal(src, output=out, arch=host_arch, fmt='elf',
                                 prove=False, check=False)
        except B.FormalBuildError as e:
            check(False, f'{name}: compile_formal(fmt="elf") on a Linux host '
                  'does not raise FormalBuildError', str(e))
            continue
        check(True, f'{name}: compile_formal(fmt="elf") on a Linux host '
              'returns an image')

        names = needed_names(r["path"])
        check(any(RUNTIME_LIB in n for n in names),
              f'{name}: DT_NEEDED in the produced ELF names the runtime library',
              repr(names))

        # The other half of the load instruction: a soname the loader is given
        # no directory for is found only in system paths, and the runtime is in
        # the CAS. Read back, each non-libc DT_NEEDED must sit in a DT_RUNPATH
        # dir.
        runpaths = runpath_names(r["path"])
        for n in names:
            if n == elf.DEFAULT_LIBC:
                continue
            check(any(os.path.exists(os.path.join(rp, n)) for rp in runpaths),
                  f'{name}: DT_RUNPATH lets the loader find {n} (a runpath '
                  'directory holds the file)',
                  f'runpaths {runpaths!r}')

        try:
            p = run_captured([r["path"]], text=False)
        except BudgetExceeded as e:
            check(False, f'{name}: the image runs to completion within the '
                  'budget', f'{e}')
            continue
        except OSError as e:
            check(False, f'{name}: the image can be executed', str(e))
            continue
        stderr = p.stderr.decode('utf-8', 'replace')
        rc = p.returncode

        check(not any(s in stderr for s in LOADER_ERRORS),
              f'{name}: the loader does not fail on a shared library (no load '
              'error on stderr)', repr(stderr))
        check(rc != LOADER_FAILURE_STATUS,
              f'{name}: the exit status is not the loader failure status',
              f'exit {rc!r}')

        want = expected_exit(work, name, oracle)
        if want is None:
            continue
        check(rc == (want & 0xFF),
              f'{name}: the image exits with the value the Python twin printed '
              f'({want})', f'exit {rc!r}, stderr {stderr!r}')


def test_every_run_is_cpu_bounded():
    """Every run in this file is CPU-bounded, not wall-bounded.

    Both runs -- the CPython twin oracle in `expected_exit` and the built
    ELF image -- go through `exec_budget.run_captured`, bounded by CPU time
    with a wall backstop; a wall `timeout=` would read a loaded machine as
    a defect in the image. The walk is `exec_budget.wall_run_lines`, the
    one shared walk every per-file pin uses.
    """
    wall = wall_run_lines(__file__)
    check(not wall, 'every run is CPU-bounded',
          f'wall timeout= at line(s) {wall}; route the run through '
          'run_captured')


def main():
    work = tempfile.mkdtemp(prefix='formal_elfrun_')
    try:
        test_every_run_is_cpu_bounded()
    except Exception:
        check(False, 'test_every_run_is_cpu_bounded raised',
              traceback.format_exc())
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
