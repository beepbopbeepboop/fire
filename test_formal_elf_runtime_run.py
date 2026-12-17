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
5. The loader's own SEARCH and RESOLVE, executed host-independently with no
   engine and no Linux (`test_loader_contract_search_and_hash_resolve`): every
   non-libc `DT_NEEDED` soname is FOUND by a real filesystem search through
   the `DT_RUNPATH` directories (with a negative control proving the search
   can fail, so its success is evidence), and the runtime symbol resolves
   through the library's hash table -- the SysV `DT_HASH` bucket/chain
   walk, and the `DT_GNU_HASH` bloom/bucket/chain walk for a
   `--hash-style=gnu` library (the distro-default `gcc -shared` shape,
   which carries no SysV table) -- at load bias plus `st_value`, agreeing
   with the linear `elf_dylib_exports` reader.
6. The same SEARCH and RESOLVE one level down (`_chained_fake_runtime`):
   a runtime that itself needs a second library. The search is transitive
   through EACH object's own `DT_RUNPATH` (the image's serves only its
   direct needs -- a decoy helper in the image's runpath directory must
   not be picked), the runtime's own GOT slot is filled from the helper's
   hash table, and its `DT_INIT_ARRAY` initializer runs before entry --
   the shape a gcc-built runtime library actually has, which the leaf
   fakes above do not.
7. The two fills/initializers every gcc-built shared object also carries
   (`_relative_init_fake_runtime`): an `R_X86_64_RELATIVE` relocation --
   `mojo_strlen` jumps through a GOT slot the RELATIVE fill points at the
   byte-count loop (value bias + `r_addend`, symbol index 0, so no hash
   lookup is involved) -- and the legacy singular `DT_INIT` initializer,
   which the loader runs before that library's `DT_INIT_ARRAY` entries.
   Both are written in place by retagging entries this tree's emitter
   already lays out (its `.rela.dyn` GOT-slot entry -- the emitter writes
   its GLOB_DAT entries before any `.init_array` RELATIVE ones -- and its
   one `DT_RUNPATH` entry), the byte-rewriting precedent of the JUMP_SLOT
   and gnu-hash fixtures.
 8. The separate `.rela.plt` table (`_plt_jmprel_fake_runtime`): a runtime
    whose `mojo_strlen` calls the helper through a real PLT stub -- `jmpq
    *[got.plt slot]`, past `.got.plt`'s THREE reserved words -- and whose
    one `R_X86_64_JUMP_SLOT` relocation lives in a `DT_JMPREL`/`DT_PLTRELSZ`
    table separate from any `DT_RELA`, the shape a `gcc -shared` library
    actually carries for its own calls. The mini loader walks that second
    table and fills the slot from the helper's hash table, host-
    independently in the contract half and under emulation in the executed
    half alike; the lazy resolver's own instruction stream stays in ld.so,
    the real-binary remainder.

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

Between those two, the loader's instructions run host-independently in two
halves. The first (`test_loader_contract_search_and_hash_resolve`) needs no
engine and no Linux: it builds each case's image against a fake runtime whose
`mojo_strlen` is a real byte-count loop, then executes the two things `ld.so`
does to such a file -- the SEARCH (every `DT_NEEDED` soname looked for as a
file in the `DT_RUNPATH` directories, in order, on the real filesystem, so a
named-but-empty directory fails the way the loader's exit-127 would) and the
RESOLVE (each `R_X86_64_GLOB_DAT` symbol found by hashing its name into the
providing library's hash table -- SysV `DT_HASH`, or `DT_GNU_HASH` for the
gnu-hash-only fake -- and walking it the way the loader does: the only
`DT_GNU_HASH` walk in the tree, and -- for the SysV table -- a walk of the
LIBRARY's own table whose result is compared against the linear reader
(the round-trip's layout test walks the writer's own ET_EXEC table), so a
table that diverges from the loader's algorithm fails HERE instead of on a
Linux runner, which is the failure `formal/elf.py::_elf_hash`'s own
docstring names). The second
(`test_emulated_execution_exits_with_twin_value`) runs on any host that has
the Unicorn engine: it maps the planned objects, fills the GOT from the plan,
and runs the image from its real entry stub through `main` (and `scale`, for
the computed case) to its `exit_group` syscall, comparing the status against
the Python twin. That closes the codegen / argument-passing / return-value /
stub-exit class on every host — a wrong-exit defect there cannot hide until
a Linux run. What stays Linux-only after both is exactly the real `ld.so`
binary, the gcc-built runtime library and the real libc: the search, the hash
resolution and the mapping the produced files instruct are exercised here,
against the files themselves. Without Unicorn the executed half prints its
own SKIP and adds no checks; the contract half above runs on every host.
The chained fake (point 6) extends both halves one dependency deep: its
initializer's sentinel byte in emulated memory witnesses the initializer
run, and its decoy helper witnesses the runpath scoping.

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py
"""

import os
import struct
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
from test_formal_runtime_manifest_elf import build_gnu_hash_only_elf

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
# The trailing `main()` call is load-bearing: without it the twin defines
# `main` and prints nothing, and `expected_exit` records "the case oracle
# prints one integer" against an empty stdout -- a harness failure that
# would mask the image's own verdict on a Linux run. (Found by the
# emulated execution half, the first caller of `expected_exit` for this
# case on a non-Linux host.)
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


# --- The loader's instructions: contract, then execution ------------------
#
# A test double for the runtime helper, with the same semantics the Python
# twin's `len` has (a byte count of a NUL-terminated string), hand-assembled
# so the fake library EXECUTES rather than merely existing:
#   xor eax, eax            ; length = 0
#   cmp byte [rdi+rax], 0   ; NUL yet?
#   je done                 ;   -> ret
#   inc rax                 ; length++
#   jmp cmp                 ; loop
# done: ret
MOJO_STRLEN_CODE = bytes([0x31, 0xC0, 0x80, 0x3C, 0x07, 0x00, 0x74, 0x05,
                          0x48, 0xFF, 0xC0, 0xEB, 0xF5, 0xC3])
# Where the emulated loader maps things. The image is ET_EXEC at its own
# base (`elf.DEFAULT_BASE`); each library the SEARCH finds is mapped at a
# load bias exactly as ld.so maps a shared object, so a resolved GOT slot
# holds bias + st_value, and successive libraries are a stride apart (these
# images link one searched library; the stride keeps a second one from
# landing on the first). The trampoline page backs every non-runtime extern
# (the stub's fflush, a possible exit/write/getrlimit) with a plain `ret`:
# each is called, if at all, for an effect the exit-status question does not
# depend on, and a `ret` is the honest stand-in for "returned normally" --
# on a real Linux host those names are libc.so.6's own exports, found in the
# loader's default directories, which is why `libc.so.6` itself is never
# searched for on disk (SEARCH_LIBC below).
EMU_LIB_BIAS = 0x100000000
EMU_LIB_STRIDE = 0x01000000
EMU_TRAMPOLINE = 0x20000000
EMU_STACK = 0x7000000000
EMU_STACK_SIZE = 0x100000
EMU_MAX_INSNS = 1_000_000
# The return address an emulated initializer is run TO: a mapped trampoline
# address inside the trampoline page, so `emu_start(addr, EMU_INIT_RET)` runs
# the initializer and stops when its `ret` lands there.
EMU_INIT_RET = EMU_TRAMPOLINE + 0x800

# Relocation types beyond the image's own GLOB_DAT, named here because the
# mini loader (not `elf.py`, whose emitter writes GLOB_DAT only) is the code
# that has to read a gcc-shaped library's `.rela.dyn`.
R_X86_64_JUMP_SLOT = 7
R_X86_64_RELATIVE = 8
# The legacy singular initializer tag, which `elf.py` never writes and names
# no constant for. A gcc-built shared object carries it alongside its
# `DT_INIT_ARRAY` (the `.init` section's entry), and the mini loader runs it
# BEFORE the array entries of the same object, as ld.so does.
DT_INIT = 12
# The separate PLT relocation table's two tags, which `elf.py` likewise never
# writes and names no constants for. A gcc-built shared object carries its
# `R_X86_64_JUMP_SLOT` relocations in a SECOND table (`.rela.plt`) named by
# `DT_JMPREL` + `DT_PLTRELSZ`, not in the `DT_RELA` (`.rela.dyn`) table, and
# the slots they fill live in `.got.plt`, whose first THREE words are reserved
# for the loader's own runtime data (the link map and the resolver address) --
# so the first per-symbol slot sits 24 bytes past the table's base. The mini
# loader walks that second table like the first, bounded by `DT_PLTRELSZ` and
# refusing by name what it does not model.
DT_PLTRELSZ = 2
DT_JMPREL = 23
# The dummy undefined symbol whose GOT slot the relative+DT_INIT fake's one
# relocation targets: reserved by the builder as an ordinary external (so a
# `.rela.dyn` entry and a GOT slot exist to retag), then retagged to
# `R_X86_64_RELATIVE` with symbol index 0, so the slot is a bias+addend fill
# naming no symbol at all.
RELATIVE_DUMMY_SYM = 'mojo_relative_dummy'

# The chained fake's second library and its initializer's witness: the
# initializer writes CHAIN_INIT_BYTE to CHAIN_SENTINEL_ADDR (inside the mapped
# trampoline page) so "the initializer ran before entry" is observable in
# emulated memory, not inferred from a plan entry alone.
CHAIN_HELPER_NAME = 'libmojohelper.x86_64.deadbeef.so'
CHAIN_SENTINEL_ADDR = EMU_TRAMPOLINE + 0x100
CHAIN_INIT_BYTE = 0x2A

# The plt-jmprel fake's layout device: three externs whose ONLY job is to
# push the helper's `.got.plt` slot to got_base + 24, past the THREE
# reserved words a real `.got.plt` carries for the loader's own runtime
# data (the link map and the resolver address). They are ordinary UNDEF
# externs to the emitter -- skipped by every hash walk, which skips
# `st_shndx == _STN_UNDEF` -- and their names sort before `helper_strlen`
# so the helper's slot is the LAST of the four. The code offsets are the
# real gcc arrangement in one contiguous run: the export's `call`+`ret`,
# then PLT0 (16 bytes: pushq the link-map word, jmpq through the resolver
# word, nop padding), then the one per-symbol stub (16 bytes: jmpq through
# the slot, pushq its DT_JMPREL index, jmpq back to PLT0).
PLT_RESERVED_SYMS = ['gotplt_reserved_0', 'gotplt_reserved_1',
                     'gotplt_reserved_2']
PLT_CALL_OFF = 0
PLT_PLT0_OFF = 6
PLT_STUB_OFF = 22
PLT_CODE_LEN = 38

# What the SEARCH phase found for one DT_NEEDED soname: a file in a
# DT_RUNPATH directory, the system-libc stand-in (`libc.so.6`: found in a
# real loader's default directories, never searched for on disk here), or
# nothing at all -- the loader's exit-127 class, "cannot open shared object
# file".
SEARCH_FOUND = 'found'
SEARCH_LIBC = 'libc-standin'
SEARCH_MISSING = 'missing'


def _emulated_fake_runtime(work):
    """(fake_path, {symbol: st_value}) for a fake runtime that EXECUTES.

    Same shape as the fake in `test_elf_image_carries_runpath_for_linked_
    library`, except `mojo_strlen` is the real byte-count loop above and its
    export entry is where `build_elf_dylib` actually places the code
    (`elf.DYLIB_BASE`): the read-back through `elf._at_vaddr` pins that
    placement instead of assuming it, so a layout change fails here by name
    rather than emulating whatever bytes happen to sit at the entry.
    """
    libdir = os.path.join(work, 'emu', 'rtdylib')
    os.makedirs(libdir)
    fake_name = 'libmojostdlib.x86_64.deadbeef.so'
    fake = os.path.join(libdir, fake_name)
    blob = elf.build_elf_dylib(
        MOJO_STRLEN_CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_strlen", "entry": elf.DYLIB_BASE}],
        soname=fake_name)
    head = elf._read_header(blob)
    placed = elf._at_vaddr(blob, head, elf.DYLIB_BASE, len(MOJO_STRLEN_CODE))
    check(placed == MOJO_STRLEN_CODE,
          'the fake runtime\'s mojo_strlen code sits at its export entry',
          f'at {elf.DYLIB_BASE:#x}: {placed.hex()}')
    with open(fake, 'wb') as f:
        f.write(blob)
    B.write_dylib_manifest(fake, '@rpath/' + fake_name, [{
        "module": "mojo_runtime", "name": "mojo_strlen",
        "symbol": "mojo_strlen", "arity": None, "signature": "", "kind": 0,
    }])
    return fake, elf.elf_dylib_exports(fake)


def _gnu_hash_fake_runtime(work):
    """(fake_path, {symbol: st_value}) for the EXECUTING fake, gnu-hash-only.

    The same executing `mojo_strlen` as `_emulated_fake_runtime`, in a
    library carrying a `DT_GNU_HASH` table and NO SysV `DT_HASH` -- the
    shape a distro-default `gcc -shared` (linked `--hash-style=gnu`)
    hands the loader for the real runtime, which this tree's production
    readers already handle (`elf._symbol_count` derives the count from
    `DT_GNU_HASH`) but the mini loader's SysV-only walk refused. Built by
    `test_formal_runtime_manifest_elf::build_gnu_hash_only_elf` -- the one
    fixture that rewrites a tree-emitted library into that shape -- with
    the byte-count loop as its code, so the shape is the ONLY difference
    from the SysV fake and a failure here names the hash walk, not a
    second fake. The read-backs below pin the shape actually landed on
    disk (placement, gnu-only tags, linear exports) before either half
    consumes it.
    """
    libdir = os.path.join(work, 'emu', 'rtdylib-gnu')
    os.makedirs(libdir)
    fake_name = 'libmojostdlib.x86_64.deadbeef.so'
    fake = build_gnu_hash_only_elf(libdir, fake_name, ['mojo_strlen'],
                                   code=MOJO_STRLEN_CODE)
    with open(fake, 'rb') as f:
        blob = f.read()
    head = elf._read_header(blob, fake)
    placed = elf._at_vaddr(blob, head, elf.DYLIB_BASE, len(MOJO_STRLEN_CODE))
    check(placed == MOJO_STRLEN_CODE,
          "the gnu-hash fake runtime's mojo_strlen code sits at its "
          'export entry',
          f'at {elf.DYLIB_BASE:#x}: {placed.hex()}')
    tags = {t for t, _v in elf._dyn_entries(blob, head)}
    check(elf.DT_GNU_HASH in tags and elf.DT_HASH not in tags,
          "the gnu-hash fake runtime carries DT_GNU_HASH and no DT_HASH "
          "(the --hash-style=gnu shape a host ld emits)",
          f'tags {[hex(t) for t in sorted(tags)]!r}')
    B.write_dylib_manifest(fake, '@rpath/' + fake_name, [{
        "module": "mojo_runtime", "name": "mojo_strlen",
        "symbol": "mojo_strlen", "arity": None, "signature": "", "kind": 0,
    }])
    return fake, elf.elf_dylib_exports(fake)


def _file_off_of_vaddr(data, head, vaddr):
    """The file offset `vaddr` is mapped at, through its PT_LOAD -- or None."""
    for p in elf._program_headers(data, head):
        if p[0] == elf.PT_LOAD and p[3] <= vaddr < p[3] + p[4]:
            return p[2] + (vaddr - p[3])
    return None


def _patch_first_rela_to_jump_slot(path):
    """Rewrite the file's first GOT relocation's type to JUMP_SLOT, in place.

    A gcc-built library calls its own dependencies through PLT entries whose
    GOT slots carry `R_X86_64_JUMP_SLOT`, not the `GLOB_DAT` this tree's
    emitter writes for an image; the eager fill the mini loader computes is
    the same value either way, but the TYPE is what a reader of the real
    runtime meets first. The builder has no JUMP_SLOT spelling, so the GOT
    relocation is retagged here -- the same byte-rewriting precedent as
    `build_gnu_hash_only_elf` -- and the caller pins the retag by re-reading
    the file. The emitter writes its GLOB_DAT entries FIRST, before any
    `.init_array` RELATIVE entries a `mod_init_addrs` fake adds, so the
    first `.rela.dyn` entry is the GOT one this patches. Returns the type
    the entry carried before.
    """
    with open(path, 'rb') as f:
        blob = bytearray(f.read())
    head = elf._read_header(bytes(blob), path)
    dyn = elf._dyn_entries(bytes(blob), head)
    rela_v = elf.dyn_tag(dyn, elf.DT_RELA)
    raw = elf._at_vaddr(bytes(blob), head, rela_v, elf._RELASZ)
    _r_offset, r_info, _add = struct.unpack_from('<QQq', raw, 0)
    foff = _file_off_of_vaddr(bytes(blob), head, rela_v)
    if foff is None:
        raise ValueError(f'{path}: its DT_RELA is in no PT_LOAD')
    # r_info is '<Q' at offset 8: its low word (the type) sits at foff+8 and
    # its high word (the symbol index) at foff+12, so only the low word moves.
    struct.pack_into('<I', blob, foff + 8, R_X86_64_JUMP_SLOT)
    with open(path, 'wb') as f:
        f.write(bytes(blob))
    return r_info & 0xFFFFFFFF


def _patch_first_rela_to_relative(path, r_offset, addend):
    """Rewrite the file's first GOT relocation as R_X86_64_RELATIVE, in place.

    A gcc-built shared object carries RELATIVE relocations for its own
    address-valued slots (globals, function-pointer tables, `.init_array`
    entries): the loader writes load-bias + `r_addend` there and NO symbol
    is named (`r_info`'s symbol index is 0). This tree's emitter writes
    `GLOB_DAT` relocations for GOT slots only -- and its GLOB_DAT entries
    come FIRST, before the RELATIVE entries a `mod_init_addrs` fake gets for
    its `.init_array` -- so the fake reserves one GOT slot through a dummy
    external (above) and this rewrite retags that first entry -- same
    `r_offset`, type RELATIVE, symbol 0, the loop's vaddr as the addend --
    the same byte-rewriting precedent as the JUMP_SLOT retag above. Returns
    the entry as `(r_offset, r_info, r_addend)` before.
    """
    with open(path, 'rb') as f:
        blob = bytearray(f.read())
    head = elf._read_header(bytes(blob), path)
    dyn = elf._dyn_entries(bytes(blob), head)
    rela_v = elf.dyn_tag(dyn, elf.DT_RELA)
    foff = _file_off_of_vaddr(bytes(blob), head, rela_v)
    if foff is None:
        raise ValueError(f'{path}: its DT_RELA is in no PT_LOAD')
    before = struct.unpack_from('<QQq', blob, foff)
    struct.pack_into('<QQq', blob, foff, r_offset, R_X86_64_RELATIVE, addend)
    with open(path, 'wb') as f:
        f.write(bytes(blob))
    return before


def _retag_dynamic_entries(path, retags):
    """Rewrite `.dynamic` entries in place: `retags` is `[(old, new, value), …]`.

    Every in-place surgery in this file that moves a tag rewrites the SAME
    bytes -- the `.dynamic` array inside its `PT_DYNAMIC` segment -- so the
    scan lives here once: each `old` tag must be present exactly once (a
    repeated tag is a corrupt file, not one to pick from, the same refusal
    `elf.dyn_tag` makes), and a `value` of None keeps the entry's current
    value, so a retag can move only the tag word. Returns
    `{old_tag: value_before}` for the callers' read-back pins.
    """
    with open(path, 'rb') as f:
        blob = bytearray(f.read())
    head = elf._read_header(bytes(blob), path)
    wanted = {old: (new, value) for old, new, value in retags}
    before = {}
    for p_type, _flags, p_offset, _pv, p_filesz, _memsz in \
            elf._program_headers(bytes(blob), head):
        if p_type != elf.PT_DYNAMIC:
            continue
        for i in range(0, p_filesz - 15, 16):
            tag, val = struct.unpack_from('<QQ', blob, p_offset + i)
            if tag in wanted:
                if tag in before:
                    raise ValueError(f'{path}: its .dynamic carries more '
                                     f'than one entry tagged {tag:#x}; the '
                                     'retag has no right answer')
                new, newval = wanted[tag]
                before[tag] = val
                struct.pack_into('<QQ', blob, p_offset + i, new,
                                 val if newval is None else newval)
    missing = sorted(t for t in wanted if t not in before)
    if missing:
        raise ValueError(f'{path}: its .dynamic carries no entry tagged '
                         + ', '.join(f'{t:#x}' for t in missing)
                         + ' to retag')
    with open(path, 'wb') as f:
        f.write(bytes(blob))
    return before


def _patch_runpath_to_dt_init(path, init_vaddr):
    """Retag the file's (single) DT_RUNPATH entry as DT_INIT, in place.

    A gcc-built shared object carries the legacy singular `DT_INIT`
    (its `.init` entry point) alongside `DT_INIT_ARRAY`; this tree's
    emitter writes no DT_INIT spelling and its `.dynamic` is sized for
    exactly the tags it writes, so there is no spare entry to fill. The
    fake's one `DT_RUNPATH` entry is the spare: the fake is a leaf whose
    search needs no directory beyond the image's own runpath (which
    carries the fake's directory, as for every fake here), so retagging
    that entry -- tag word to DT_INIT, value to the legacy initializer's
    vaddr -- leaves a `.dynamic` carrying DT_INIT + DT_INIT_ARRAY and no
    DT_RUNPATH, the byte-rewriting precedent of the gnu-hash retag.
    Returns the value the entry carried before (a `.dynstr` offset).
    """
    return _retag_dynamic_entries(
        path, [(elf.DT_RUNPATH, DT_INIT, init_vaddr)])[elf.DT_RUNPATH]


def _patch_rela_table_to_jmprel(path, r_offset, sym_index, pltsz):
    """Rewrite the file's relocation table as a `.rela.plt`, in place.

    A gcc-built shared object carries its `R_X86_64_JUMP_SLOT` relocations
    in a SECOND table -- `.rela.plt`, named by the `DT_JMPREL`/`DT_PLTRELSZ`
    pair -- whose slots live in `.got.plt` past its three reserved words.
    This tree's emitter writes ONE table (`.rela.dyn`, `DT_RELA`/
    `DT_RELASZ`, `GLOB_DAT` entries -- see `build_elf_dylib`'s "No .plt"
    note) and no PLT tags at all, and its `.dynamic` is sized for exactly
    the tags it writes, so there are no spare entries: the fake is built
    with the emitter and rewritten here into the two-table shape. Entry 0
    of the table becomes the one `R_X86_64_JUMP_SLOT` entry (`r_offset`,
    the target symbol's `.dynsym` index, zero addend), and the
    `DT_RELA`/`DT_RELASZ` entries are retagged `DT_JMPREL`/`DT_PLTRELSZ` --
    the latter's VALUE becoming `pltsz`, so the described table is exactly
    that one entry and the emitter's remaining `GLOB_DAT` bytes are dead
    bytes no tag names, the way a real `.rela.plt` region ends at its size.
    The retags go through `_retag_dynamic_entries`, the one in-place
    `.dynamic` scanner. Returns `{tag: value_before}` for the caller's
    read-back pin.
    """
    with open(path, 'rb') as f:
        blob = bytearray(f.read())
    head = elf._read_header(bytes(blob), path)
    dyn = elf._dyn_entries(bytes(blob), head)
    rela_v = elf.dyn_tag(dyn, elf.DT_RELA)
    foff = _file_off_of_vaddr(bytes(blob), head, rela_v)
    if foff is None:
        raise ValueError(f'{path}: its DT_RELA is in no PT_LOAD')
    struct.pack_into('<QQq', blob, foff, r_offset,
                     (sym_index << 32) | R_X86_64_JUMP_SLOT, 0)
    with open(path, 'wb') as f:
        f.write(bytes(blob))
    return _retag_dynamic_entries(
        path, [(elf.DT_RELA, DT_JMPREL, None),
               (elf.DT_RELASZ, DT_PLTRELSZ, pltsz)])


def _chained_fake_runtime(work):
    """`(fake, exports, extra)`: a runtime that itself needs a second library.

    The real gcc-built runtime is not a leaf: it has its own `DT_NEEDED`
    (`libc.so.6` and friends), its own GOT relocations for the libc symbols
    it calls, and a `DT_INIT_ARRAY` the loader runs before entry. The two
    fakes above are leaves -- no dependencies, no relocations, no
    initializer -- so the mini loader refused the real shape outright. This
    fake is the transitive shape, built by the tree's own emitter:

      * `libmojohelper…so` exports `helper_strlen`, the same byte-count loop
        as `MOJO_STRLEN_CODE`, and needs nothing;
      * the runtime exports `mojo_strlen` as a six-byte `jmp [rip+got]`
        through its GOT slot for `helper_strlen` (the slot address from
        `elf.compute_got_addrs`, the one layout both sides read), links
        `helper` by soname with the helper's directory as ITS `DT_RUNPATH`,
        and carries one initializer that writes `CHAIN_INIT_BYTE` to
        `CHAIN_SENTINEL_ADDR` -- the observable witness that the loader ran
        it. Its GOT relocation is retagged to `R_X86_64_JUMP_SLOT` (above).

    Two traps make the search semantics load-bearing. A DECOY helper -- the
    same soname, code that returns 0 -- sits in the RUNTIME's directory,
    which is the IMAGE's `DT_RUNPATH` directory: a transitive search that
    wrongly reuses the image's runpaths finds the decoy (and exits 0/1
    instead of the twin's 5/11), while the loader's own rule -- an object's
    `DT_RUNPATH` serves only its direct needs -- finds the real helper in
    the runtime's runpath directory. And a NOHELPER twin of the runtime,
    identical but with an empty runpath directory, pins the other side: its
    helper is missing at depth, which is the loader's 127 class even though
    the image's own search succeeds. `extra` carries the paths and the
    helper's linear exports for the contract checks.
    """
    base = os.path.join(work, 'emu', 'rtdylib-chain')
    dir_helper = os.path.join(base, 'helper')
    dir_runtime = os.path.join(base, 'runtime')
    dir_nohelper = os.path.join(base, 'runtime-nohelper')
    dir_empty = os.path.join(base, 'empty')
    for d in (dir_helper, dir_runtime, dir_nohelper, dir_empty):
        os.makedirs(d)
    runtime_name = 'libmojostdlib.x86_64.deadbeef.so'
    helper_name = CHAIN_HELPER_NAME
    manifest_entry = [{
        "module": "mojo_runtime", "name": "mojo_strlen",
        "symbol": "mojo_strlen", "arity": None, "signature": "", "kind": 0,
    }]

    helper = os.path.join(dir_helper, helper_name)
    hblob = elf.build_elf_dylib(
        MOJO_STRLEN_CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "helper_strlen", "entry": elf.DYLIB_BASE}],
        soname=helper_name)
    with open(helper, 'wb') as f:
        f.write(hblob)
    hhead = elf._read_header(hblob, helper)
    placed = elf._at_vaddr(hblob, hhead, elf.DYLIB_BASE, len(MOJO_STRLEN_CODE))
    check(placed == MOJO_STRLEN_CODE,
          "the chained fake helper's helper_strlen code sits at its "
          'export entry',
          f'at {elf.DYLIB_BASE:#x}: {placed.hex()}')

    decoy = os.path.join(dir_runtime, helper_name)
    with open(decoy, 'wb') as f:
        f.write(elf.build_elf_dylib(
            b'\x31\xc0\xc3', base_addr=elf.DYLIB_BASE,
            exports=[{"symbol": "helper_strlen", "entry": elf.DYLIB_BASE}],
            soname=helper_name))

    # jmp [rip+disp32] is 6 bytes; the initializer follows it at offset 6:
    # mov al, CHAIN_INIT_BYTE; mov [CHAIN_SENTINEL_ADDR], al; ret.
    init_code = (b'\xb0' + bytes([CHAIN_INIT_BYTE]) + b'\xa2'
                 + struct.pack('<Q', CHAIN_SENTINEL_ADDR) + b'\xc3')
    init_off = 6
    code_len = init_off + len(init_code)
    exports_rt = [{"symbol": "mojo_strlen", "entry": elf.DYLIB_BASE}]
    got = elf.compute_got_addrs(
        code_len, ['helper_strlen'], vaddr=elf.DYLIB_BASE,
        soname=runtime_name, exports=exports_rt,
        needed=[helper_name, elf.DEFAULT_LIBC], has_init_array=True,
        runpaths=[dir_helper])
    disp = got['helper_strlen'] - (elf.DYLIB_BASE + 6)
    wrapper = b'\xff\x25' + struct.pack('<i', disp) + init_code

    fake = os.path.join(dir_runtime, runtime_name)
    blob = elf.build_elf_dylib(
        wrapper, base_addr=elf.DYLIB_BASE, exports=exports_rt,
        soname=runtime_name, external_syms=['helper_strlen'],
        deps=[helper_name], runpaths=[dir_helper],
        mod_init_addrs=[elf.DYLIB_BASE + init_off])
    with open(fake, 'wb') as f:
        f.write(blob)
    was = _patch_first_rela_to_jump_slot(fake)
    with open(fake, 'rb') as f:
        blob = f.read()
    head = elf._read_header(blob, fake)
    placed = elf._at_vaddr(blob, head, elf.DYLIB_BASE, len(wrapper))
    check(placed == wrapper,
          "the chained fake runtime's mojo_strlen wrapper (jmp through its "
          'GOT) and initializer sit at the expected code offsets',
          f'at {elf.DYLIB_BASE:#x}: {placed.hex()}')
    dyn = elf._dyn_entries(blob, head)
    raw = elf._at_vaddr(blob, head, elf.dyn_tag(dyn, elf.DT_RELA), elf._RELASZ)
    rtype = struct.unpack_from('<QQq', raw, 0)[1] & 0xFFFFFFFF
    check(was == elf.R_X86_64_GLOB_DAT and rtype == R_X86_64_JUMP_SLOT,
          "the chained runtime's GOT relocation is retagged "
          'R_X86_64_JUMP_SLOT (the gcc PLT shape), read back from the file',
          f'was {was:#x}, now {rtype:#x}')
    B.write_dylib_manifest(fake, '@rpath/' + runtime_name, manifest_entry)

    nohelper = os.path.join(dir_nohelper, runtime_name)
    with open(nohelper, 'wb') as f:
        f.write(elf.build_elf_dylib(
            wrapper, base_addr=elf.DYLIB_BASE, exports=exports_rt,
            soname=runtime_name, external_syms=['helper_strlen'],
            deps=[helper_name], runpaths=[dir_empty],
            mod_init_addrs=[elf.DYLIB_BASE + init_off]))
    B.write_dylib_manifest(nohelper, '@rpath/' + runtime_name, manifest_entry)

    extra = {'helper': helper, 'helper_name': helper_name, 'decoy': decoy,
             'helper_exports': elf.elf_dylib_exports(helper),
             'nohelper': nohelper}
    return fake, elf.elf_dylib_exports(fake), extra


def _relative_init_fake_runtime(work):
    """`(fake, exports, extra)`: a runtime with a RELATIVE fill and a DT_INIT.

    The remaining two shapes a gcc-built shared object carries that the
    leaf and chained fakes do not, both EXECUTED rather than merely
    present in the file, built by the tree's own emitter plus the two
    in-place retags above:

      * `mojo_strlen` is a six-byte `jmp [rip+got]` through the GOT slot
        `elf.compute_got_addrs` lays out for the dummy external
        (`RELATIVE_DUMMY_SYM`), whose GOT relocation is retagged to
        `R_X86_64_RELATIVE` with `r_addend` = the byte-count loop's vaddr
        and symbol index 0. The slot's file content is zero (the builder
        writes no GOT value), so only the loader's bias + addend fill makes
        the jump land on the loop: a fill of bias + stored content jumps
        to the bias itself and faults. The emitter's own `.init_array`
        RELATIVE entry -- the pointer fill for the `mod_init_addrs`
        initializer this fake passes -- sits after it in `.rela.dyn`, and
        the contract check pins BOTH fills.
      * a legacy `DT_INIT` initializer (the `.dynamic` entry retagged
        from the fake's sole `DT_RUNPATH`) AND one `DT_INIT_ARRAY` entry,
        two distinct functions writing the same sentinel byte to the same
        address, so the contract checks the plan's order (DT_INIT first)
        and the emulated half witnesses an initializer ran before entry.

    `extra` carries the slot/loop/initializer vaddrs the contract checks
    recompute the plan against. The dummy external also makes the builder
    name `libc.so.6` as a dependency, exactly as the chained fake's
    external does -- the system-libc stand-in at search time.
    """
    libdir = os.path.join(work, 'emu', 'rtdylib-relinit')
    os.makedirs(libdir)
    runtime_name = 'libmojostdlib.x86_64.deadbeef.so'
    fake = os.path.join(libdir, runtime_name)
    # mov al, CHAIN_INIT_BYTE; mov [CHAIN_SENTINEL_ADDR], al; ret -- the
    # chained fake initializer's bytes, twice: once for DT_INIT, once for
    # the DT_INIT_ARRAY entry.
    init_code = (b'\xb0' + bytes([CHAIN_INIT_BYTE]) + b'\xa2'
                 + struct.pack('<Q', CHAIN_SENTINEL_ADDR) + b'\xc3')
    loop_off = 6                       # after `jmp [rip+disp32]`
    legacy_off = loop_off + len(MOJO_STRLEN_CODE)
    array_off = legacy_off + len(init_code)
    code_len = array_off + len(init_code)
    exports_rt = [{"symbol": "mojo_strlen", "entry": elf.DYLIB_BASE}]
    got = elf.compute_got_addrs(
        code_len, [RELATIVE_DUMMY_SYM], vaddr=elf.DYLIB_BASE,
        soname=runtime_name, exports=exports_rt,
        needed=[elf.DEFAULT_LIBC], has_init_array=True,
        runpaths=[libdir])
    disp = got[RELATIVE_DUMMY_SYM] - (elf.DYLIB_BASE + 6)
    wrapper = b'\xff\x25' + struct.pack('<i', disp)
    code = wrapper + MOJO_STRLEN_CODE + init_code + init_code

    blob = elf.build_elf_dylib(
        code, base_addr=elf.DYLIB_BASE, exports=exports_rt,
        soname=runtime_name, external_syms=[RELATIVE_DUMMY_SYM],
        runpaths=[libdir], mod_init_addrs=[elf.DYLIB_BASE + array_off])
    with open(fake, 'wb') as f:
        f.write(blob)
    before = _patch_first_rela_to_relative(
        fake, got[RELATIVE_DUMMY_SYM], elf.DYLIB_BASE + loop_off)
    _patch_runpath_to_dt_init(fake, elf.DYLIB_BASE + legacy_off)
    with open(fake, 'rb') as f:
        blob = f.read()
    head = elf._read_header(blob, fake)
    placed = elf._at_vaddr(blob, head, elf.DYLIB_BASE, len(code))
    check(placed == code,
          "the relative+DT_INIT fake's wrapper, loop and two initializers "
          'sit at the expected code offsets',
          f'at {elf.DYLIB_BASE:#x}: {placed.hex()}')
    dyn = elf._dyn_entries(blob, head)
    raw = elf._at_vaddr(blob, head, elf.dyn_tag(dyn, elf.DT_RELA),
                        elf._RELASZ)
    r_offset, r_info, addend = struct.unpack_from('<QQq', raw, 0)
    check(before[0] == got[RELATIVE_DUMMY_SYM]
          and (before[1] & 0xFFFFFFFF) == elf.R_X86_64_GLOB_DAT
          and r_offset == got[RELATIVE_DUMMY_SYM]
          and (r_info & 0xFFFFFFFF) == R_X86_64_RELATIVE
          and (r_info >> 32) == 0
          and addend == elf.DYLIB_BASE + loop_off,
          "the fake's one relocation is retagged R_X86_64_RELATIVE "
          '(symbol index 0, addend = the loop) on the dummy GOT slot, '
          'read back from the file',
          f'before {before!r}, now r_offset {r_offset:#x} '
          f'r_info {r_info:#x} addend {addend:#x}')
    tags = [t for t, _v in dyn]
    check(tags.count(DT_INIT) == 1
          and elf.dyn_tag(dyn, DT_INIT) == elf.DYLIB_BASE + legacy_off
          and elf.DT_INIT_ARRAY in tags
          and elf.DT_RUNPATH not in tags,
          "the fake's .dynamic carries DT_INIT (the legacy initializer) "
          'and DT_INIT_ARRAY, and no DT_RUNPATH (the entry DT_INIT was '
          'retagged from), read back from the file',
          f'tags {[hex(t) for t in tags]!r}, '
          f'DT_INIT {elf.dyn_tag(dyn, DT_INIT):#x}')
    B.write_dylib_manifest(fake, '@rpath/' + runtime_name, [{
        "module": "mojo_runtime", "name": "mojo_strlen",
        "symbol": "mojo_strlen", "arity": None, "signature": "", "kind": 0,
    }])
    extra = {'relative_init': {
        'got_vaddr': got[RELATIVE_DUMMY_SYM],
        'loop_vaddr': elf.DYLIB_BASE + loop_off,
        'legacy_init': elf.DYLIB_BASE + legacy_off,
        'array_init': elf.DYLIB_BASE + array_off,
        # The .init_array slot's own vaddr, read back from the file's
        # DT_INIT_ARRAY: the emitter's RELATIVE entry for the pointer fill
        # names it as r_offset (the contract check pins that fill too).
        'init_slot_vaddr': elf.dyn_tag(dyn, elf.DT_INIT_ARRAY)}}
    return fake, elf.elf_dylib_exports(fake), extra


def _plt_jmprel_fake_runtime(work):
    """`(fake, exports, extra)`: a runtime whose calls go through a real
    `.got.plt` slot described by a separate `DT_JMPREL` table.

    The shape a `gcc -shared` library actually carries for its OWN calls,
    and the one the four fakes above still did not have: their relocations
    sat in the single `DT_RELA` table, but a real library's PLT
    relocations live in a SECOND table -- `.rela.plt`, named by
    `DT_JMPREL`/`DT_PLTRELSZ` -- and the slots they fill live in
    `.got.plt`, whose first THREE words are reserved for the loader's own
    runtime data, so the first per-symbol slot sits 24 bytes past the
    table's base. Built by the tree's own emitter plus the in-place
    rewrites `_patch_rela_table_to_jmprel` does (the retag precedent):

      * `libmojohelper…so` exports `helper_strlen`, the same byte-count
        loop as `MOJO_STRLEN_CODE`, and needs nothing (the chained fake's
        helper, its own copy in this fake's directory);
      * the runtime exports `mojo_strlen` as `call helper@plt; ret`, with
        a real PLT0 and a real per-symbol stub (`jmpq *[slot]`). The lazy
        tail (`pushq $index; jmpq PLT0`) is present in the file and never
        executed: the eager fill the mini loader computes is the same
        value ld.so's resolver writes on first call (and all it writes --
        `LD_BIND_NOW` is exactly this), and the resolver's own instruction
        stream lives in ld.so, the real-binary remainder;
      * the runtime's ONE relocation is `DT_JMPREL` entry 0:
        `R_X86_64_JUMP_SLOT` on the helper's slot (past the three reserved
        words), naming the helper's `.dynsym` entry -- and the file
        carries `DT_JMPREL`/`DT_PLTRELSZ` and NO `DT_RELA`/`DT_RELASZ` at
        all, the two-table shape read back below.

    `extra` carries the helper's path/exports and the `plt_jmprel` dict
    the contract checks recompute the plan against: the JMPREL entry's
    `r_offset` READ BACK from the file (pinned equal to the slot
    `compute_got_addrs` laid out) and the `.got.plt` base.
    """
    base = os.path.join(work, 'emu', 'rtdylib-plt')
    dir_helper = os.path.join(base, 'helper')
    os.makedirs(base)
    os.makedirs(dir_helper)
    runtime_name = 'libmojostdlib.x86_64.deadbeef.so'
    helper_name = CHAIN_HELPER_NAME
    externals = PLT_RESERVED_SYMS + ['helper_strlen']

    helper = os.path.join(dir_helper, helper_name)
    with open(helper, 'wb') as f:
        f.write(elf.build_elf_dylib(
            MOJO_STRLEN_CODE, base_addr=elf.DYLIB_BASE,
            exports=[{"symbol": "helper_strlen", "entry": elf.DYLIB_BASE}],
            soname=helper_name))
    with open(helper, 'rb') as f:
        hblob = f.read()
    hhead = elf._read_header(hblob, helper)
    hplaced = elf._at_vaddr(hblob, hhead, elf.DYLIB_BASE,
                            len(MOJO_STRLEN_CODE))
    check(hplaced == MOJO_STRLEN_CODE,
          "the plt-jmprel fake helper's helper_strlen code sits at its "
          'export entry',
          f'at {elf.DYLIB_BASE:#x}: {hplaced.hex()}')

    exports_rt = [{"symbol": "mojo_strlen", "entry": elf.DYLIB_BASE}]
    got = elf.compute_got_addrs(
        PLT_CODE_LEN, externals, vaddr=elf.DYLIB_BASE,
        soname=runtime_name, exports=exports_rt,
        needed=[helper_name, elf.DEFAULT_LIBC], runpaths=[dir_helper])
    slot = got['helper_strlen']
    got_base = got[PLT_RESERVED_SYMS[0]]

    # The code, assembled from the one layout both sides read. Every
    # displacement is computed from the `got` addresses and the offsets
    # above, never written down: a stub that jumps through a slot the
    # JUMP_SLOT does not fill is the defect this fake exists to catch.
    code = bytearray(PLT_CODE_LEN)
    code[PLT_CALL_OFF] = 0xE8                    # call rel32 -> the stub
    struct.pack_into('<i', code, PLT_CALL_OFF + 1,
                     (elf.DYLIB_BASE + PLT_STUB_OFF)
                     - (elf.DYLIB_BASE + PLT_CALL_OFF + 5))
    code[PLT_CALL_OFF + 5] = 0xC3                # ret (rax holds the count)
    # PLT0: pushq [got.plt+8] (the link-map word), jmpq *[got.plt+16]
    # (the resolver word), nop padding -- the bytes glibc's own PLT0
    # carries, reading the words ld.so fills at load time.
    code[PLT_PLT0_OFF] = 0xFF
    code[PLT_PLT0_OFF + 1] = 0x35
    struct.pack_into('<i', code, PLT_PLT0_OFF + 2,
                     got[PLT_RESERVED_SYMS[1]]
                     - (elf.DYLIB_BASE + PLT_PLT0_OFF + 6))
    code[PLT_PLT0_OFF + 6] = 0xFF
    code[PLT_PLT0_OFF + 7] = 0x25
    struct.pack_into('<i', code, PLT_PLT0_OFF + 8,
                     got[PLT_RESERVED_SYMS[2]]
                     - (elf.DYLIB_BASE + PLT_PLT0_OFF + 12))
    code[PLT_PLT0_OFF + 12:PLT_PLT0_OFF + 16] = b'\x0f\x1f\x40\x00'
    # The per-symbol stub: jmpq *[slot]; pushq $0 -- its DT_JMPREL entry
    # index, the value the resolver in ld.so consumes --; jmpq PLT0.
    code[PLT_STUB_OFF] = 0xFF
    code[PLT_STUB_OFF + 1] = 0x25
    struct.pack_into('<i', code, PLT_STUB_OFF + 2,
                     slot - (elf.DYLIB_BASE + PLT_STUB_OFF + 6))
    code[PLT_STUB_OFF + 6:PLT_STUB_OFF + 11] = b'\x68\x00\x00\x00\x00'
    code[PLT_STUB_OFF + 11] = 0xE9
    struct.pack_into('<i', code, PLT_STUB_OFF + 12,
                     (elf.DYLIB_BASE + PLT_PLT0_OFF)
                     - (elf.DYLIB_BASE + PLT_STUB_OFF + 16))
    code = bytes(code)

    fake = os.path.join(base, runtime_name)
    sym_index = sorted(externals).index('helper_strlen') + 1
    with open(fake, 'wb') as f:
        f.write(elf.build_elf_dylib(
            code, base_addr=elf.DYLIB_BASE, exports=exports_rt,
            soname=runtime_name, external_syms=externals,
            deps=[helper_name], runpaths=[dir_helper]))
    before = _patch_rela_table_to_jmprel(fake, slot, sym_index,
                                         elf._RELASZ)

    # The read-backs pin the shape actually landed on disk -- placement,
    # the two-table .dynamic, the one JUMP_SLOT entry, the reserved-word
    # slot geometry -- before either half consumes it.
    with open(fake, 'rb') as f:
        blob = f.read()
    head = elf._read_header(blob, fake)
    placed = elf._at_vaddr(blob, head, elf.DYLIB_BASE, len(code))
    check(placed == code,
          "the plt-jmprel fake's export, PLT0 and stub sit at the expected "
          'code offsets',
          f'at {elf.DYLIB_BASE:#x}: {placed.hex()}')
    dyn = elf._dyn_entries(blob, head)
    tags = [t for t, _v in dyn]
    check(tags.count(DT_JMPREL) == 1
          and elf.dyn_tag(dyn, DT_PLTRELSZ) == elf._RELASZ
          and elf.DT_RELA not in tags and elf.DT_RELASZ not in tags,
          "the fake's .dynamic carries DT_JMPREL + DT_PLTRELSZ (one "
          'Elf64_Rela entry) and NO DT_RELA/DT_RELASZ -- the separate '
          '.rela.plt shape, read back from the file',
          f'tags {[hex(t) for t in sorted(tags)]!r}, before {before!r}')
    jmprel = elf._at_vaddr(blob, head, elf.dyn_tag(dyn, DT_JMPREL),
                           elf._RELASZ)
    r_offset, r_info, addend = struct.unpack_from('<QQq', jmprel, 0)
    ostrings = elf._at_vaddr(blob, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
                             elf.dyn_tag(dyn, elf.DT_STRSZ))
    check(r_offset == slot
          and (r_info & 0xFFFFFFFF) == R_X86_64_JUMP_SLOT
          and (r_info >> 32) == sym_index
          and addend == 0
          and _image_sym_name(blob, head, ostrings,
                              elf.dyn_tag(dyn, elf.DT_SYMTAB), sym_index)
          == 'helper_strlen',
          "the fake's one DT_JMPREL entry is R_X86_64_JUMP_SLOT on the "
          "helper's .got.plt slot, naming the helper's own .dynsym entry, "
          'read back from the file',
          f'r_offset {r_offset:#x} (slot {slot:#x}), r_info {r_info:#x}, '
          f'addend {addend:#x}')
    check(slot == got_base + 3 * elf._GOTSLOT
          and elf._at_vaddr(blob, head, slot, elf._GOTSLOT)
          == b'\x00' * elf._GOTSLOT,
          "the helper's slot is the FOURTH .got word -- three reserved "
          'words of 8 bytes each precede it -- and its file content is '
          "zero, so only the loader's fill makes the stub's jmpq land on "
          'the loop',
          f'slot {slot:#x}, got base {got_base:#x}')
    B.write_dylib_manifest(fake, '@rpath/' + runtime_name, [{
        "module": "mojo_runtime", "name": "mojo_strlen",
        "symbol": "mojo_strlen", "arity": None, "signature": "", "kind": 0,
    }])
    extra = {'helper': helper, 'helper_name': helper_name,
             'helper_exports': elf.elf_dylib_exports(helper),
             # `entry_r_offset` is the JMPREL entry's r_offset READ BACK
             # from the file (the builder's check pinned it equal to the
             # slot `compute_got_addrs` laid out), and `got_base` the
             # `.got.plt` base -- the two numbers the contract check
             # recomputes the fill address against, file-driven.
             'plt_jmprel': {'entry_r_offset': r_offset,
                            'got_base': got_base}}
    return fake, elf.elf_dylib_exports(fake), extra


def test_sysv_walk_follows_the_full_chain_layout(work):
    """The SysV walk follows the FULL chain: a bucket collision's second
    symbol is found by following `chain[i]`, not a shifted `links[1:]` read.

    `_sysv_hash_lookup` is the loader's walk over the table `elf._build_hash`
    writes -- `nchain` links INCLUDING `chain[0]`, the link for symbol `i`
    at `chain[i]`. The writer used to emit only `links[1:]` (the round-trip's
    loader-chain-layout test names that defect: every link read one slot
    down, so names sharing a bucket were missed). A walk written for THAT
    layout -- `[0] + links[1:]` -- reads every link one slot down against
    today's table and MISSES the second symbol of any bucket collision,
    which is exactly how the rescued lane's chained and plt-jmprel fakes
    failed on master's emitter before the walk was adapted. Two exports
    whose ELF hashes land in the SAME bucket force the walk to follow a
    link: both must resolve at the st_value the linear reader reports, and
    an absent name must come back None (the chain terminates on chain[0]).
    """
    # Two names whose ELF hashes land in the same bucket, found not written
    # down: the bucket count is the emitter's, not this test's.
    pair = None
    for a in range(0x61, 0x7b):
        for b in range(a + 1, 0x7b):
            n1, n2 = f'sym_{chr(a)}', f'sym_{chr(b)}'
            if (elf._elf_hash(n1) % elf._HASH_BUCKETS
                    == elf._elf_hash(n2) % elf._HASH_BUCKETS):
                pair = (n1, n2)
                break
        if pair:
            break
    if not check(pair is not None,
                 'two names share a hash bucket (the fixture is possible)',
                 'no pair found over sym_a..sym_z'):
        return
    n1, n2 = pair
    libdir = os.path.join(work, 'sysv-chain')
    os.makedirs(libdir)
    soname = 'libsysvchain.x86_64.deadbeef.so'
    fake = os.path.join(libdir, soname)
    with open(fake, 'wb') as f:
        f.write(elf.build_elf_dylib(
            b"", exports=[{"symbol": n1, "entry": elf.DYLIB_BASE + 16},
                          {"symbol": n2, "entry": elf.DYLIB_BASE + 32}],
            soname=soname))
    with open(fake, 'rb') as f:
        data = f.read()
    head = elf._read_header(data, fake)
    linear = elf.elf_dylib_exports(fake)
    if not check(set(linear) == {n1, n2},
                 'the fixture exports both colliding symbols (linear read)',
                 repr(sorted(linear))):
        return
    for name in (n1, n2):
        got = _hash_lookup(data, head, name)
        check(got is not None and got == linear[name],
              f'the full-chain walk finds {name} through its bucket -- a '
              "collision's second symbol is reached by following chain[i], "
              'which the shifted links[1:] read misses',
              f'got {got!r}, linear reader {linear[name]!r}')
    check(_hash_lookup(data, head, 'sym_absent_name') is None,
          'the walk terminates on chain[0] for an absent name (None, not '
          'a raise or a wrong symbol)')


def _search_needed(data, path, runpaths=None):
    """`[(soname, how, found_path | None), …]` -- the loader's SEARCH phase.

    Each `DT_NEEDED` soname is looked for as a file in the `DT_RUNPATH`
    directories, in order -- the real filesystem, not a read-back of what
    the image SAYS it carries, so a directory named in `DT_RUNPATH` that
    does not hold the file comes back `SEARCH_MISSING`: the loader's
    exit-127 class, "cannot open shared object file". `libc.so.6` is
    recorded `SEARCH_LIBC` without a search -- on every real Linux host the
    loader's default directories hold it, and here the trampoline page is
    the honest stand-in for "resolved against the system libc". Any other
    soname no runpath dir holds is `SEARCH_MISSING`; refusing beats guessing
    at system directories on a host whose system directories hold no ELF at
    all. `runpaths` overrides the image's own list -- the contract test uses
    that for its negative control, the only caller that does.
    """
    dirs = (elf.dt_runpath_names(data, path) if runpaths is None
            else list(runpaths))
    return _needed_rows(data, path, dirs)


def _needed_rows(data, path, dirs):
    """`[(soname, how, found_path | None), …]`: one object's SEARCH rows.

    `_search_needed`'s filesystem walk, over an explicit directory list --
    the shape the transitive search needs, where the directories are the
    OWNER object's own, not the image's (see `_loader_plan`). `libc.so.6`
    is the system stand-in at any depth, exactly as at the top level.
    """
    out = []
    for name in elf.dt_needed_names(data, path):
        if name == elf.DEFAULT_LIBC:
            out.append((name, SEARCH_LIBC, None))
            continue
        hit = None
        for d in dirs:
            cand = os.path.join(d, name)
            if os.path.exists(cand):
                hit = cand
                break
        out.append((name, SEARCH_FOUND if hit else SEARCH_MISSING, hit))
    return out


def _rpath_names(data, path):
    """The `DT_RPATH` directories of the ELF at `path` (the RUNPATH reader's twin).

    `elf.py` writes only `DT_RUNPATH`, but a gcc-linked library may carry
    either tag, and the two differ in exactly the way the transitive search
    depends on: `DT_RPATH` of the EXECUTABLE applies to every transitive
    dependency, `DT_RUNPATH` only to its owner's direct ones. Reading both
    is what lets `_loader_plan` model that rule instead of conflating them.
    """
    return elf._dt_string_names(data, path, elf.DT_RPATH) \
        if hasattr(elf, 'DT_RPATH') else []


def _hash_lookup(data, head, name):
    """`st_value | None`: the hash lookup `ld.so` performs, for real.

    Dispatches on the table the library carries, the way the loader does:
    a `DT_GNU_HASH` entry when one is present (the `--hash-style=gnu`
    shape a distro-default `gcc -shared` emits, which carries NO SysV
    table at all), else the SysV `DT_HASH`. A library with neither has no
    findable exports and refuses by name. Both walks are the lookup
    NOTHING else in this tree performs -- every other reader walks
    `.dynsym` linearly (production derives only the symbol COUNT from
    `DT_GNU_HASH`, in `elf._gnu_hash_symbol_count`) -- so a table built
    with the wrong hash function misses HERE, on any host, instead of
    passing every reader and failing only on the Linux runner: the
    failure `elf._elf_hash`'s docstring names.
    """
    dyn = elf._dyn_entries(data, head)
    tags = {t for t, _v in dyn}
    if elf.DT_GNU_HASH in tags:
        return _gnu_hash_lookup(data, head, dyn, name)
    if elf.DT_HASH in tags:
        return _sysv_hash_lookup(data, head, dyn, name)
    raise ValueError("the library carries neither a DT_HASH nor a "
                     "DT_GNU_HASH table, so it has no findable exports")


def _sysv_hash_lookup(data, head, dyn, name):
    """The SysV `DT_HASH` walk: hash, bucket, chain, name compare.

    Hash the name with the loader's own function (`elf._elf_hash`), index
    the bucket, walk the chain comparing `.dynstr` names, skipping undefined
    entries, and stop at the chain's end. The table layout is the one
    `elf._build_hash` writes and the round-trip's loader-chain-layout test
    pins: `nbucket`, `nchain`, `nbucket` bucket heads, then `nchain` chain
    links INCLUDING `chain[0]` -- the slot for the mandatory undefined
    symbol 0, which holds 0 and terminates every walk. The link for symbol
    index `i` is `chain[i]`, NOT `chain[i-1]` (the writer used to emit only
    `links[1:]`, which shifted every link one slot down). A table that
    cycles or names an index past `nchain` is not one a loader can use and
    raises.
    """
    hash_v = elf.dyn_tag(dyn, elf.DT_HASH)
    nbucket, nchain = struct.unpack_from(
        '<II', elf._at_vaddr(data, head, hash_v, 8), 0)
    if nbucket < 1 or nchain < 1:
        raise ValueError(f"a DT_HASH table with {nbucket} bucket(s) and "
                         f"{nchain} chain(s) is not one a loader can use")
    raw = elf._at_vaddr(data, head, hash_v,
                        (2 + nbucket + nchain) * elf._HASH_WORD)
    buckets = struct.unpack_from(f'<{nbucket}I', raw, 8)
    chain = list(struct.unpack_from(f'<{nchain}I', raw, 8 + 4 * nbucket))
    syms = elf._dynsym_entries(data, head)
    strings = elf._at_vaddr(data, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
                            elf.dyn_tag(dyn, elf.DT_STRSZ))
    idx = buckets[elf._elf_hash(name) % nbucket]
    for _ in range(nchain):
        if idx == 0:
            return None            # the chain ended: the name is not here
        if idx >= nchain:
            raise ValueError(f"the DT_HASH chain names symbol {idx}, past "
                             f"its own nchain {nchain}: not one a loader "
                             f"can use")
        st_name, _st_info, st_shndx, st_value = syms[idx]
        if (st_shndx != elf._STN_UNDEF
                and elf._st_name(strings, st_name) == name):
            return st_value
        idx = chain[idx]
    raise ValueError("the DT_HASH chain did not terminate within its "
                     "nchain links: not one a loader can use")


def _gnu_hash_lookup(data, head, dyn, name):
    """The `DT_GNU_HASH` walk ld.so performs: bloom, bucket, chain.

    The GNU hash is djb2 (`h = 5381`, then `h = h*33 + c` per byte, mod
    2**32) -- a different function from the SysV one, over a different
    table: a header (`nbuckets`, `symoffset`, `bloom_size`,
    `bloom_shift`), a bloom filter of ELF64 words, `nbuckets` bucket
    heads (the SMALLEST symbol index in the bucket, 0 when empty), then
    one chain word per symbol at or after `symoffset`, each carrying its
    symbol's hash with the low bit set on the LAST symbol of a bucket.
    The loader first consults the bloom filter (both hash bits must be
    set, or the name is certainly absent -- a table whose bloom omits a
    present symbol misses in a real loader too, so the filter is modelled
    rather than skipped), then walks the bucket's chain comparing the
    stored hash -- with the terminator bit masked off BOTH sides, as the
    loader does -- and the `.dynstr` name. Symbols below `symoffset` are
    unhashed and never found this way, exactly as in the loader. The
    count and bounds discipline is the SysV walk's: a table naming an
    index past `.dynsym`, below `symoffset`, or not terminating within
    the symbol count is not one a loader can use and raises.
    """
    h = 5381
    for c in name.encode():
        h = (h * 33 + c) % (1 << 32)
    ghash_v = elf.dyn_tag(dyn, elf.DT_GNU_HASH)
    nbuckets, symoffset, bloom_size, bloom_shift = struct.unpack_from(
        '<IIII', elf._at_vaddr(data, head, ghash_v, 16), 0)
    if nbuckets < 1 or bloom_size < 1 or symoffset < 1:
        raise ValueError(f"a DT_GNU_HASH header ({nbuckets} bucket(s), "
                         f"bloom {bloom_size}, symoffset {symoffset}) is "
                         "not one a loader can use")
    words = struct.unpack_from(
        f'<{bloom_size}Q',
        elf._at_vaddr(data, head, ghash_v + 16, bloom_size * 8), 0)
    word = words[(h // 64) % bloom_size]
    if not (word >> (h % 64)) & 1 or not (word >> ((h >> bloom_shift) % 64)) & 1:
        return None            # the bloom filter says "certainly absent"
    buckets_v = ghash_v + 16 + bloom_size * 8
    buckets = struct.unpack_from(
        f'<{nbuckets}I',
        elf._at_vaddr(data, head, buckets_v, 4 * nbuckets), 0)
    idx = buckets[h % nbuckets]
    if idx == 0:
        return None            # an empty bucket: the name is not here
    syms = elf._dynsym_entries(data, head)
    strings = elf._at_vaddr(data, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
                            elf.dyn_tag(dyn, elf.DT_STRSZ))
    chain_v = buckets_v + 4 * nbuckets
    for _ in range(len(syms)):
        if idx >= len(syms):
            raise ValueError(f"the DT_GNU_HASH chain names symbol {idx}, "
                             f"past the {len(syms)} .dynsym entries: not "
                             "one a loader can use")
        if idx < symoffset:
            raise ValueError(f"the DT_GNU_HASH chain names symbol {idx}, "
                             f"below its own symoffset {symoffset}: not "
                             "one a loader can use")
        (chain_word,) = struct.unpack_from(
            '<I', elf._at_vaddr(data, head,
                                chain_v + 4 * (idx - symoffset), 4), 0)
        st_name, _st_info, st_shndx, st_value = syms[idx]
        if ((chain_word & ~1) == (h & ~1) and st_shndx != elf._STN_UNDEF
                and elf._st_name(strings, st_name) == name):
            return st_value
        if chain_word & 1:
            return None        # the bucket's last symbol: not here
        idx += 1
    raise ValueError("the DT_GNU_HASH chain did not terminate within the "
                     "symbol count: not one a loader can use")


def _image_sym_name(data, head, strings, sym_v, idx):
    """The `.dynstr` name of an object's own `.dynsym` entry `idx`, bounded.

    An `ET_EXEC` carries no hash table -- only libraries do, and the count
    a reader needs comes from the table -- so the image's entries are walked
    by index with the name offset bounded by `DT_STRSZ`: an entry past the
    table's end reads as None rather than as whatever bytes follow it. (st_name
    0 is the FIRST string, not the empty name, in this builder's `.dynstr`;
    the relocations' own indices never rely on entry 0.)
    """
    raw = elf._at_vaddr(data, head, sym_v + idx * elf._SYMSZ, elf._SYMSZ)
    (st_name,) = struct.unpack_from('<I', raw, 0)
    if st_name >= len(strings):
        return None
    end = strings.index(b'\0', st_name)
    return strings[st_name:end].decode()


def _loader_plan(data, path, runpaths=None):
    """`(plan | None, detail)`: the loader's SEARCH + RESOLVE + FILL plan.

    The plan is what the executed half maps and fills, and what the contract
    test checks -- one computation, two consumers:

      * `search`: `_search_needed`'s rows for the image's `DT_NEEDED`;
      * `libs`: every loaded library, as
        `(bias, path, data, head, exports, soname)`, in loader load order
        (breadth-first from the image) at `EMU_LIB_BIAS + k *
        EMU_LIB_STRIDE`. The SEARCH is transitive: a found library's own
        `DT_NEEDED` rows are searched through THAT library's `DT_RUNPATH`
        (plus the executable's `DT_RPATH`, the one search path that applies
        at every depth -- `DT_RUNPATH` itself serves only its owner's
        direct needs, which is the distinction the chained fake's decoy
        pins). `exports` is the linear `elf_dylib_exports` read -- kept
        beside the hash lookup so the two readers can be compared;
      * `missing`: every soname, at any depth, no directory held -- the
        loader's 127 class, collected here instead of refused, because the
        contract test needs to see the row;
      * `got`: one `(r_offset, how, value, sym_name)` per image `DT_RELA`
        entry, `how` either `'lib'` (a loaded library's hash table found
        it: `value` is bias + `st_value`) or `'standin'` (the system-libc
        trampoline: `value` is `EMU_TRAMPOLINE`);
      * `lib_fills`: the same computation for each SEARCHED LIBRARY's own
        relocations -- `(bias + r_offset, how, value, sym_name,
        owner_soname)` for its `GLOB_DAT`/`JUMP_SLOT` entries, resolved
        through the loaded libraries' hash tables in load order, and
        `(bias + r_offset, 'relative', bias + r_addend, '', owner)` for
        its `R_X86_64_RELATIVE` entries (symbol index 0 by definition:
        no name resolves through one, and the fill is what a gcc
        library's own address-valued slots hold after relocation -- its
        `.init_array` entries among them, which the fills lookup below
        already honours). A library's `DT_JMPREL` table (`.rela.plt` --
        the SECOND table a gcc-built library carries its `JUMP_SLOT`
        relocations in, its slots living in `.got.plt` past three
        reserved words) is walked the same way, bounded by
        `DT_PLTRELSZ`, and a library whose `DT_RELASZ` is absent or zero
        still gets that walk -- the shape the plt-jmprel fake carries.
        The real runtime carries all of these (its calls into libc and
        its own helpers, and its own globals); the leaf fakes did not,
        which is why the mini loader used to refuse a searched library
        carrying relocations at all;
      * `inits`: `(owner_soname, address)` per initializer of every
        loaded library, in the order ld.so runs them -- deepest
        dependency first, and within one object its legacy `DT_INIT`
        (when it carries a non-zero one) before its `DT_INIT_ARRAY`
        entries, the address the fills left in the slot or bias + the
        stored pointer;
      * `standins`: the image names that fell through to the trampoline.

    The refusal discipline is `elf.py`'s own: a relocation type the mini
    loader does not model (anything beyond `GLOB_DAT`/`JUMP_SLOT` symbol
    fills and the symbol-less `RELATIVE` bias + addend fill -- in a
    searched library, or an image relocation that is not the `GLOB_DAT`
    this backend emits), a `DT_JMPREL` entry that is not
    `R_X86_64_JUMP_SLOT`, a `DT_JMPREL` with no `DT_PLTRELSZ` or one
    that is not a whole number of `Elf64_Rela` entries, a `RELATIVE`
    entry naming a non-zero symbol, a `DT_NEEDED` that resolves to a
    non-`ET_DYN` file, or a symbol a library's `.dynsym` DEFINES but
    whose hash table does not find (the wrong-hash-function failure,
    which would otherwise fall through to the stand-in and return 0
    instead of failing) is a `(None, detail)`, never a guess.
    """
    head = elf._read_header(data, path)
    dyn = elf._dyn_entries(data, head)
    strings = elf._at_vaddr(data, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
                            elf.dyn_tag(dyn, elf.DT_STRSZ))
    search = _search_needed(data, path, runpaths)
    image_rpath = _rpath_names(data, path)
    libs = []
    loaded = set()
    missing = []
    queue = list(search)
    qi = 0
    while qi < len(queue):
        soname, how, found = queue[qi]
        qi += 1
        if how == SEARCH_LIBC:
            continue
        if how == SEARCH_MISSING:
            if soname not in missing:
                missing.append(soname)
            continue
        if soname in loaded:
            continue                # ld.so loads a soname once, at any depth
        with open(found, 'rb') as f:
            ldata = f.read()
        lhead = elf._read_header(ldata, found)
        if lhead['type'] != elf.ET_DYN:
            return None, (f'DT_NEEDED {soname} resolved to {found}, which is '
                          f'e_type {lhead["type"]}, not an ET_DYN shared '
                          'object: the loader would refuse it')
        libs.append((EMU_LIB_BIAS + len(libs) * EMU_LIB_STRIDE, found,
                     ldata, lhead, elf.elf_dylib_exports(found), soname))
        loaded.add(soname)
        own_dirs = (elf.dt_runpath_names(ldata, found)
                    + _rpath_names(ldata, found) + image_rpath)
        queue.extend(_needed_rows(ldata, found, own_dirs))

    def resolve(sname, where):
        """`(how, value)` for `sname`, or `(None, detail)` on a hash miss
        against a defining library -- the one lookup both the image GOT
        loop and the per-library fills share, in load order."""
        for bias, _p, ldata, lhead, _e, _sn in libs:
            st_value = _hash_lookup(ldata, lhead, sname)
            if st_value is not None:
                return 'lib', bias + st_value
        for _bias, p, _d, _h, exports, _sn in libs:
            if sname in exports:
                return None, (f'{sname} is defined by {p}\'s .dynsym but '
                              'its hash lookup misses it: the table '
                              'is not the one a loader walks, and the '
                              'GOT would silently get the stand-in '
                              f'({where})')
        return 'standin', EMU_TRAMPOLINE

    lib_fills = []
    for obias, _opath, odata, ohead, _oexp, osoname in libs:
        odyn = elf._dyn_entries(odata, ohead)
        jmprel_v = next((v for t, v in odyn if t == DT_JMPREL), None)
        orelasz = next((v for t, v in odyn if t == elf.DT_RELASZ), 0)
        if not orelasz and jmprel_v is None:
            continue
        ostrings = elf._at_vaddr(odata, ohead,
                                 elf.dyn_tag(odyn, elf.DT_STRTAB),
                                 elf.dyn_tag(odyn, elf.DT_STRSZ))
        osym_v = elf.dyn_tag(odyn, elf.DT_SYMTAB)
        # A searched library's DT_RELA table (`.rela.dyn`) when it carries
        # one; empty bytes when it does not, so the loop below runs zero
        # times and the DT_JMPREL walk after it still gets its turn -- the
        # plt-jmprel fake's table was retagged out of DT_RELA entirely.
        orela = (elf._at_vaddr(odata, ohead, elf.dyn_tag(odyn, elf.DT_RELA),
                               orelasz)
                 if orelasz else b'')
        for i in range(len(orela) // elf._RELASZ):
            r_offset, r_info, r_addend = struct.unpack_from(
                '<QQq', orela, i * elf._RELASZ)
            rtype = r_info & 0xFFFFFFFF
            if rtype == R_X86_64_RELATIVE:
                if (r_info >> 32) != 0:
                    return None, (f'{osoname} relocation {i} is '
                                  'R_X86_64_RELATIVE with symbol index '
                                  f'{r_info >> 32}; a RELATIVE relocation '
                                  'carries no symbol (index 0 by '
                                  'definition), so this names a file no '
                                  'loader can use')
                lib_fills.append((obias + r_offset, 'relative',
                                  obias + r_addend, '', osoname))
                continue
            if rtype not in (elf.R_X86_64_GLOB_DAT, R_X86_64_JUMP_SLOT):
                return None, (f'{osoname} relocation {i} has type '
                              f'{rtype:#x}, not '
                              'GLOB_DAT/JUMP_SLOT/RELATIVE: the mini '
                              'loader fills only the GOT relocations it '
                              'models and refuses the rest by name')
            sname = _image_sym_name(odata, ohead, ostrings, osym_v,
                                    r_info >> 32)
            if sname is None:
                return None, (f'{osoname} relocation {i} names .dynsym '
                              f'entry {r_info >> 32}, past its string table')
            how, value = resolve(sname, f'{osoname} relocation {i}')
            if how is None:
                return None, value
            lib_fills.append((obias + r_offset, how, value, sname, osoname))
        # The SEPARATE `.rela.plt` table: a gcc-built library's PLT
        # relocations live here, NOT in DT_RELA, and the slots they fill
        # live in `.got.plt` past its three reserved words. The walk is
        # bounded by DT_PLTRELSZ -- the bytes the file actually describes,
        # which for the plt-jmprel fake is one entry inside a larger
        # region -- and every entry must be the JUMP_SLOT a `.rela.plt`
        # holds; a library whose DT_RELASZ is absent or zero still gets
        # this walk, which is the shape that fake carries. The eager fill
        # computed here is the value ld.so's lazy resolver writes on
        # first call (and all it writes; `LD_BIND_NOW` is exactly this);
        # running the resolver's own instruction stream is ld.so's, the
        # real-binary remainder.
        if jmprel_v is not None:
            jpltsz = next((v for t, v in odyn if t == DT_PLTRELSZ), None)
            if jpltsz is None:
                return None, (f'{osoname} carries DT_JMPREL but no '
                              'DT_PLTRELSZ: its PLT relocation table has no '
                              'size, so no loader can walk it')
            if jpltsz % elf._RELASZ:
                return None, (f'{osoname} DT_PLTRELSZ {jpltsz} is not a '
                              'whole number of Elf64_Rela entries '
                              f'({elf._RELASZ} bytes each): its DT_JMPREL '
                              'table is not one a loader can walk')
            jrela = elf._at_vaddr(odata, ohead, jmprel_v, jpltsz)
            for i in range(jpltsz // elf._RELASZ):
                r_offset, r_info, _add = struct.unpack_from(
                    '<QQq', jrela, i * elf._RELASZ)
                rtype = r_info & 0xFFFFFFFF
                if rtype != R_X86_64_JUMP_SLOT:
                    return None, (f'{osoname} DT_JMPREL relocation {i} has '
                                  f'type {rtype:#x}, not '
                                  'R_X86_64_JUMP_SLOT: a .rela.plt table '
                                  'holds only PLT slots, and the mini '
                                  'loader refuses the rest by name')
                sname = _image_sym_name(odata, ohead, ostrings, osym_v,
                                        r_info >> 32)
                if sname is None:
                    return None, (f'{osoname} DT_JMPREL relocation {i} '
                                  f'names .dynsym entry {r_info >> 32}, '
                                  'past its string table')
                how, value = resolve(sname,
                                     f'{osoname} DT_JMPREL relocation {i}')
                if how is None:
                    return None, value
                lib_fills.append((obias + r_offset, how, value, sname,
                                  osoname))
    fill_by_addr = {addr: value for addr, _h, value, _s, _o in lib_fills}

    inits = []
    for obias, _opath, odata, ohead, _oexp, osoname in reversed(libs):
        odyn = elf._dyn_entries(odata, ohead)
        init_v = next((v for t, v in odyn if t == DT_INIT), None)
        if init_v:
            inits.append((osoname, obias + init_v))
        arr_v = next((v for t, v in odyn if t == elf.DT_INIT_ARRAY), None)
        if arr_v is None:
            continue
        arr_sz = next((v for t, v in odyn if t == elf.DT_INIT_ARRAYSZ), 0)
        raw = elf._at_vaddr(odata, ohead, arr_v, arr_sz)
        for k in range(arr_sz // elf._PTRSZ):
            (stored,) = struct.unpack_from('<Q', raw, k * elf._PTRSZ)
            slot = obias + arr_v + k * elf._PTRSZ
            inits.append((osoname, fill_by_addr.get(slot, obias + stored)))
    sym_v = elf.dyn_tag(dyn, elf.DT_SYMTAB)
    relasz = next((v for t, v in dyn if t == elf.DT_RELASZ), 0)
    rela = (elf._at_vaddr(data, head, elf.dyn_tag(dyn, elf.DT_RELA), relasz)
            if relasz else b'')
    got = []
    standins = []
    for i in range(len(rela) // elf._RELASZ):
        r_offset, r_info, _add = struct.unpack_from(
            '<QQq', rela, i * elf._RELASZ)
        if (r_info & 0xFFFFFFFF) != elf.R_X86_64_GLOB_DAT:
            return None, (f'relocation {i} has type '
                          f'{r_info & 0xFFFFFFFF:#x}, not '
                          'R_X86_64_GLOB_DAT: the mini loader models only '
                          'the GOT fill this backend emits')
        sname = _image_sym_name(data, head, strings, sym_v, r_info >> 32)
        if sname is None:
            return None, (f'relocation {i} names .dynsym entry '
                          f'{r_info >> 32}, past the image\'s string table')
        how, value = resolve(sname, f'image relocation {i}')
        if how is None:
            return None, value
        if how == 'standin':
            standins.append(sname)
        got.append((r_offset, how, value, sname))
    return {'search': search, 'libs': libs, 'got': got,
            'standins': standins, 'missing': missing,
            'lib_fills': lib_fills, 'inits': inits}, ''


def test_loader_contract_search_and_hash_resolve(work, fakes):
    """The loader's SEARCH and RESOLVE, executed host-independently.

    No engine and no Linux: each case's image is built against each fake
    runtime in `fakes` (`(tag, path, linear_exports, extra)` -- the
    SysV-hashed fake, the gnu-hash-only one, and the chained one whose
    `extra` carries its helper/decoy paths), `_loader_plan` runs the loader's
    instructions over the produced file, and the plan is checked against
    the file's own facts:

      * every non-libc `DT_NEEDED` soname is FOUND by the search in a
        `DT_RUNPATH` directory, at the library's real path -- the search
        hits the filesystem, not a read-back of what the image claims;
      * the same search over a directory that does not hold the library
        comes back `missing`: the search can fail, which is what makes its
        success above evidence (the negative control);
      * `mojo_strlen` resolves through the library's hash table -- the
        SysV `DT_HASH` bucket/chain walk, or the `DT_GNU_HASH`
        bloom/bucket/chain walk for the gnu-hash-only fake, the shape a
        distro-default `gcc -shared` emits -- at the load bias plus the
        `st_value` the linear `elf_dylib_exports` reader reports: two
        independent readers of the same file agreeing, so a wrong-hash
        table of either flavour fails here by name.

    The executed half consumes the same plan. What stays Linux-only is the
    real `ld.so` binary, the gcc-built runtime and the real libc -- not the
    search or either hash lookup the produced files instruct.
    """
    for tag, fake, fake_exports, extra in fakes:
        for name, program, _oracle in CASES:
            src, out = write_case(work, f'{tag.strip()}-{name}' if tag
                                  else name, program)
            try:
                r = B.compile_formal(src, output=out, arch='x86_64',
                                     fmt='elf', prove=False, check=False,
                                     link_dylibs=[fake])
            except B.FormalBuildError as e:
                check(False, f'{tag}{name}: the loader-contract '
                      'compile_formal(fmt="elf") returns an image', str(e))
                continue
            with open(r["path"], 'rb') as f:
                data = f.read()
            plan, detail = _loader_plan(data, r["path"])
            if not check(plan is not None,
                         f'{tag}{name}: the mini loader plans without '
                         'refusing', detail):
                continue

            for soname, how, found in plan['search']:
                if how == SEARCH_LIBC:
                    continue
                check(how == SEARCH_FOUND
                      and os.path.realpath(found) == os.path.realpath(fake),
                      f'{tag}{name}: the search finds {soname} in a '
                      "DT_RUNPATH directory, at the library's real path",
                      f'{how} {found!r}, expected {fake!r}')

            neg = _search_needed(data, r["path"], runpaths=[work])
            check(all(how == SEARCH_MISSING for s, how, _f in neg
                      if s != elf.DEFAULT_LIBC),
                  f'{tag}{name}: negative control -- the same search over '
                  'a directory that does not hold the library reports '
                  "missing (the loader's exit-127 class), so the search "
                  'that found it is evidence',
                  repr(neg))

            rows = [(how, value) for _off, how, value, s in plan['got']
                    if s == 'mojo_strlen']
            check(len(rows) == 1 and rows[0][0] == 'lib'
                  and any(rows[0][1] == bias + fake_exports['mojo_strlen']
                          for bias, _p, _d, _h, _e, _sn in plan['libs']),
                  f'{tag}{name}: mojo_strlen resolves through the '
                  "library's hash table at bias + st_value, agreeing with "
                  'the linear elf_dylib_exports reader',
                  f'{rows!r}, linear exports {fake_exports!r}, '
                  f'standins {plan["standins"]!r}')

            if not extra:
                continue
            if extra.get('relative_init'):
                # The relative+DT_INIT fake only: the RELATIVE fill and
                # the legacy initializer order, against the retags
                # `_relative_init_fake_runtime` pinned on its own file.
                ri = extra['relative_init']
                rt_bias = next((bias for bias, p, _d, _h, _e, _sn
                                in plan['libs']
                                if os.path.realpath(p)
                                == os.path.realpath(fake)), None)
                rel_fills = [(addr, how, value)
                             for addr, how, value, _s, _o
                             in plan['lib_fills'] if how == 'relative']
                check(rt_bias is not None
                      and rel_fills == [
                          (rt_bias + ri['got_vaddr'], 'relative',
                           rt_bias + ri['loop_vaddr']),
                          (rt_bias + ri['init_slot_vaddr'], 'relative',
                           rt_bias + ri['array_init'])],
                      f'{tag}{name}: the runtime\'s two R_X86_64_RELATIVE '
                      'relocations are filled at bias + r_addend (symbol '
                      'index 0 on both: no symbol resolves through one) -- '
                      'the GOT slot mojo_strlen\'s jmp lands on with the '
                      'byte-count loop, then the emitter\'s .init_array '
                      'pointer slot with the initializer\'s address',
                      f'{rel_fills!r}, runtime bias {rt_bias!r}, '
                      f"got {ri['got_vaddr']:#x}, "
                      f"loop {ri['loop_vaddr']:#x}, "
                      f"init slot {ri['init_slot_vaddr']:#x}")
                soname = os.path.basename(fake)
                want_inits = ([(soname, rt_bias + ri['legacy_init']),
                               (soname, rt_bias + ri['array_init'])]
                              if rt_bias is not None else [])
                got_inits = [(o, a) for o, a in plan['inits']
                             if o == soname]
                check(got_inits == want_inits,
                      f'{tag}{name}: the plan runs the runtime\'s legacy '
                      'DT_INIT initializer before its DT_INIT_ARRAY '
                      'entry, both at bias + the stored address',
                      f'inits {got_inits!r}, want {want_inits!r}')
            if extra.get('plt_jmprel'):
                # The plt-jmprel fake only: the separate `.rela.plt`
                # table -- the second relocation table a gcc-built library
                # carries -- walked by the mini loader, against the
                # reserved-word slot geometry and the file's own JMPREL
                # entry `_plt_jmprel_fake_runtime` pinned on read-back.
                pj = extra['plt_jmprel']
                rt_bias = next((bias for bias, p, _d, _h, _e, _sn
                                in plan['libs']
                                if os.path.realpath(p)
                                == os.path.realpath(fake)), None)
                rt_soname = os.path.basename(fake)
                helper_entries = [(bias, p) for bias, p, _d, _h, _e, sn
                                  in plan['libs']
                                  if sn == extra['helper_name']]
                check(len(helper_entries) == 1
                      and os.path.realpath(helper_entries[0][1])
                      == os.path.realpath(extra['helper']),
                      f'{tag}{name}: the transitive search finds the '
                      "helper the runtime's DT_JMPREL names, at the real "
                      'path',
                      f'{helper_entries!r}, helper {extra["helper"]!r}')
                fills = [(addr, how, value, s)
                         for addr, how, value, s, o in plan['lib_fills']
                         if o == rt_soname]
                check(rt_bias is not None and len(fills) == 1
                      and fills[0][3] == 'helper_strlen'
                      and fills[0][1] == 'lib'
                      and fills[0][0] == rt_bias + pj['entry_r_offset']
                      and fills[0][0] == rt_bias + pj['got_base']
                      + 3 * elf._GOTSLOT
                      and helper_entries
                      and fills[0][2] == helper_entries[0][0]
                      + extra['helper_exports']['helper_strlen'],
                      f"{tag}{name}: the runtime's DT_JMPREL table -- the "
                      'SEPARATE .rela.plt, not DT_RELA -- fills exactly '
                      'one slot, the .got.plt slot past its three '
                      "reserved words, with the helper's hash-resolved "
                      'address (the linear reader agrees)',
                      f'fills {fills!r}, entry r_offset '
                      f'{pj["entry_r_offset"]:#x}, got base '
                      f'{pj["got_base"]:#x}, helper exports '
                      f'{extra["helper_exports"]!r}')
            if not extra.get('nohelper'):
                continue
            # The chained fake only: the transitive half of the loader's
            # instructions, against the traps `_chained_fake_runtime` built.
            helper_entries = [(bias, p) for bias, p, _d, _h, _e, sn
                              in plan['libs'] if sn == extra['helper_name']]
            check(len(helper_entries) == 1
                  and os.path.realpath(helper_entries[0][1])
                  == os.path.realpath(extra['helper'])
                  and os.path.realpath(helper_entries[0][1])
                  != os.path.realpath(extra['decoy']),
                  f'{tag}{name}: the transitive search finds '
                  f"{extra['helper_name']} in the RUNTIME's DT_RUNPATH "
                  'directory at the real helper\'s path -- not the decoy '
                  "copy sitting in the image's DT_RUNPATH directory "
                  '(DT_RUNPATH serves only its owner\'s direct needs)',
                  f'{helper_entries!r}, helper {extra["helper"]!r}, '
                  f'decoy {extra["decoy"]!r}')
            fills = [(addr, how, value)
                     for addr, how, value, s, _o in plan['lib_fills']
                     if s == 'helper_strlen']
            check(len(fills) == 1 and fills[0][1] == 'lib'
                  and helper_entries
                  and fills[0][2] == helper_entries[0][0]
                  + extra['helper_exports']['helper_strlen'],
                  f'{tag}{name}: the runtime\'s own GOT slot for '
                  'helper_strlen is filled from the helper\'s hash table '
                  'at the helper\'s bias + st_value (the linear reader '
                  'agrees)',
                  f'{fills!r}, helper exports '
                  f'{extra["helper_exports"]!r}')
            rt_bias = next((bias for bias, p, _d, _h, _e, _sn
                            in plan['libs']
                            if os.path.realpath(p) == os.path.realpath(fake)),
                           None)
            check(rt_bias is not None
                  and (os.path.basename(fake), rt_bias + elf.DYLIB_BASE + 6)
                  in plan['inits'],
                  f'{tag}{name}: the plan runs the runtime\'s initializer '
                  'at bias + its DT_INIT_ARRAY entry, before entry',
                  f'inits {plan["inits"]!r}, runtime bias {rt_bias!r}')
            nsrc, nout = write_case(work, f'nohelper-{name}', program)
            try:
                nr = B.compile_formal(nsrc, output=nout, arch='x86_64',
                                      fmt='elf', prove=False, check=False,
                                      link_dylibs=[extra['nohelper']])
                with open(nr["path"], 'rb') as f:
                    ndata = f.read()
                nplan, ndetail = _loader_plan(ndata, nr["path"])
            except B.FormalBuildError as e:
                check(False, f'{tag}{name}: the no-helper twin builds', str(e))
                continue
            check(nplan is not None
                  and extra['helper_name'] in nplan['missing'],
                  f'{tag}{name}: negative control at depth -- with the '
                  'helper in no directory the runtime names, the '
                  'transitive search reports the helper missing (the '
                  "loader's exit-127 class) even though the image's own "
                  'search finds the runtime',
                  f'missing {None if nplan is None else nplan["missing"]!r}, '
                  f'{ndetail!r}')


def _emulated_image_exit(work, name, program, fake, unicorn_mod):
    """`(exit_status | None, detail, obs)`: run one case's image under Unicorn.

    The mini loader's plan (`_loader_plan`) decides what is mapped and what
    each GOT slot holds: the image's own `PT_LOAD`s at their addresses, each
    loaded library (transitive ones included) at its load bias, the plan's
    resolved addresses written into the image GOT slots AND into each
    library's own GOT slots (`lib_fills`), the libraries' initializers run
    deepest-first to a sentinel return address (`obs` then carries the
    chained fake's sentinel byte, read back from emulated memory -- the
    witness that an initializer actually ran, not merely that the plan
    listed it), the SysV entry stack set up (argc, argv, NULL, envp NULL,
    auxv NULL), and the run from `e_entry` to the stub's `exit_group`
    syscall, whose first argument -- masked to the byte a parent wait-status
    carries, as the Linux half compares -- is the exit status. A soname the
    search could not find (the loader's 127), a refusal from the plan, any
    other syscall, or the instruction budget expiring first is a
    `(None, detail)` the caller records as a failed check: the emulated
    loader refuses what it does not model rather than guessing, which is the
    same refusal discipline as `elf.py`'s own readers. The run is bounded by
    instruction count (`EMU_MAX_INSNS`), not wall time, for the same reason
    `test_every_run_is_cpu_bounded` pins.
    """
    src, out = write_case(work, name, program)
    r = B.compile_formal(src, output=out, arch='x86_64', fmt='elf',
                         prove=False, check=False, link_dylibs=[fake])
    with open(r["path"], 'rb') as f:
        data = f.read()
    obs = {'inits': 0, 'sentinel': None}
    plan, detail = _loader_plan(data, r["path"])
    if plan is None:
        return None, detail, obs
    if plan['missing']:
        return None, (f'the loader would exit {LOADER_FAILURE_STATUS}: no '
                      f'search directory holds {plan["missing"]!r} at any '
                      'depth -- the same refusal the Linux half pins as '
                      '"no load error on stderr, status not 127"'), obs
    (e_entry,) = struct.unpack_from('<Q', data, 24)
    head = elf._read_header(data, r["path"])
    loads = [p for p in elf._program_headers(data, head)
             if p[0] == elf.PT_LOAD]

    from unicorn import UC_ARCH_X86, UC_MODE_64, UC_PROT_ALL, UC_HOOK_INSN
    from unicorn.x86_const import (UC_X86_INS_SYSCALL, UC_X86_REG_RAX,
                                   UC_X86_REG_RDI, UC_X86_REG_RSP)
    Uc = getattr(unicorn_mod, 'Uc', None) or unicorn_mod.Unicorn
    mu = Uc(UC_ARCH_X86, UC_MODE_64)

    def map_at(vaddr, memsz):
        lo = vaddr & ~0xFFF
        mu.mem_map(lo, (vaddr + memsz + 0xFFF & ~0xFFF) - lo, UC_PROT_ALL)

    def load_segments(blob, bias):
        bhead = elf._read_header(blob)
        for _t, _f, p_offset, p_vaddr, p_filesz, p_memsz in \
                elf._program_headers(blob, bhead):
            if _t != elf.PT_LOAD:
                continue
            map_at(bias + p_vaddr, p_memsz)
            mu.mem_write(bias + p_vaddr, blob[p_offset:p_offset + p_filesz])

    for bias, _p, ldata, _lhead, _exports, _sn in plan['libs']:
        load_segments(ldata, bias)
    map_at(EMU_TRAMPOLINE, 0x1000)
    mu.mem_write(EMU_TRAMPOLINE, b'\xc3' * 16)
    for p in loads:
        map_at(p[3], p[5])
        mu.mem_write(p[3], data[p[2]:p[2] + p[4]])
    for r_offset, _how, value, _sname in plan['got']:
        mu.mem_write(r_offset, struct.pack('<Q', value))
    for addr, _how, value, _sname, _owner in plan['lib_fills']:
        mu.mem_write(addr, struct.pack('<Q', value))

    mu.mem_map(EMU_STACK, EMU_STACK_SIZE, UC_PROT_ALL)
    sp = (EMU_STACK + EMU_STACK_SIZE - 0x1000) & ~0xF
    argv0 = EMU_STACK + 0x800
    mu.mem_write(argv0, b'prog\0')
    frame = struct.pack('<QQQQQQ', 1, argv0, 0, 0, 0, 0)
    sp -= len(frame)
    mu.mem_write(sp, frame)
    mu.reg_write(UC_X86_REG_RSP, sp)

    # The libraries' initializers, deepest dependency first (the plan's
    # order), each run to the sentinel return address pushed on the stack:
    # its `ret` lands there and Unicorn stops. RSP is restored to the entry
    # frame afterwards, so the entry stub still sees argc/argv at [rsp].
    obs['inits'] = len(plan['inits'])
    for owner, addr in plan['inits']:
        mu.mem_write(sp - 8, struct.pack('<Q', EMU_INIT_RET))
        mu.reg_write(UC_X86_REG_RSP, sp - 8)
        try:
            mu.emu_start(addr, EMU_INIT_RET, count=EMU_MAX_INSNS)
        except unicorn_mod.UcError as e:
            return None, (f'initializer of {owner} at {addr:#x} faulted '
                          f'under emulation: {e}'), obs
        mu.reg_write(UC_X86_REG_RSP, sp)
    if plan['inits']:
        obs['sentinel'] = mu.mem_read(CHAIN_SENTINEL_ADDR, 1)[0]

    outcome = {}

    def on_syscall(mu_, *args):
        rax = mu_.reg_read(UC_X86_REG_RAX)
        if rax == X86_EXIT_GROUP:
            outcome['exit'] = mu_.reg_read(UC_X86_REG_RDI) & 0xFF
        else:
            outcome['syscall'] = rax
        mu_.emu_stop()

    mu.hook_add(UC_HOOK_INSN, on_syscall, None, 1, 0, UC_X86_INS_SYSCALL)
    try:
        mu.emu_start(e_entry, 0, count=EMU_MAX_INSNS)
    except unicorn_mod.UcError as e:
        return None, f'image faulted under emulation: {e}', obs
    if 'exit' in outcome:
        return outcome['exit'], '', obs
    if 'syscall' in outcome:
        return None, (f'image issued syscall {outcome["syscall"]} before '
                      'exit_group; the stub\'s only syscall is exit_group'), obs
    return None, (f'image did not reach exit_group within '
                  f'{EMU_MAX_INSNS} instructions'), obs


def test_emulated_execution_exits_with_twin_value(work, fakes):
    """Execute every case's image under Unicorn; compare with its twin.

    The host-independent execution proof between the file-property half and
    the Linux loader half (see the module docstring): the produced image's
    own entry stub, `main`, `scale` and GOT-routed `mojo_strlen` call all
    execute for real -- through the mini loader's plan, so the search and
    the hash resolution the previous hand-written stand-in stood in for are
    now the loader's own instructions -- so a defect in argument passing,
    return-value handling, the runtime call ABI or the stub's exit tail
    fails HERE, on any host with Unicorn, instead of waiting for a Linux
    runner. Every case runs against every fake in `fakes`, so the
    gnu-hash-only library's GOT resolution is executed too, not only
    planned. What it does not stand in for: the real `ld.so` binary, the
    gcc-built runtime and the real libc. Without Unicorn this prints SKIP
    and adds no checks -- the contract half above ran regardless.
    """
    try:
        import unicorn as unicorn_mod
    except ImportError:
        print("SKIP  emulated execution unavailable (unicorn not "
              "installed): the image's codegen/ABI/stub-exit path stays "
              "unexecuted on this host -- the loader-contract checks above "
              "ran regardless; run it where unicorn is installed; the "
              "Linux execution half is still required", flush=True)
        return
    for tag, fake, _exports, _extra in fakes:
        for name, program, oracle in CASES:
            file_name = f'{tag.strip()}-{name}' if tag else name
            try:
                got, detail, obs = _emulated_image_exit(
                    work, file_name, program, fake, unicorn_mod)
            except B.FormalBuildError as e:
                check(False, f'{tag}{name}: emulated '
                      'compile_formal(fmt="elf") returns an image', str(e))
                continue
            check(got is not None,
                  f'{tag}{name}: emulated image reaches exit_group',
                  detail)
            if got is None:
                continue
            if obs['inits']:
                check(obs['sentinel'] == CHAIN_INIT_BYTE,
                      f'{tag}{name}: the searched library\'s initializer '
                      'ran before entry (its sentinel byte is in emulated '
                      'memory)',
                      f"inits {obs['inits']}, sentinel {obs['sentinel']!r}")
            want = expected_exit(work, file_name, oracle)
            if want is None:
                continue
            check(got == (want & 0xFF),
                  f'{tag}{name}: emulated image exits with the value the '
                  f'Python twin printed ({want})',
                  f'exit {got!r}, {detail}')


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
        test_sysv_walk_follows_the_full_chain_layout(work)
    except Exception:
        check(False, 'test_sysv_walk_follows_the_full_chain_layout raised',
              traceback.format_exc())
    # The fake runtimes are built ONCE for both loader halves: the contract
    # half needs no engine, the executed half needs the engine on top. The
    # leaf pair differs only in hash flavour (SysV `DT_HASH`, and the
    # gnu-hash-only `--hash-style=gnu` shape a distro-default host `ld`
    # emits); the chained one adds a transitive dependency, the
    # relative+DT_INIT one the RELATIVE fill and legacy initializer, and
    # the plt-jmprel one the separate `.rela.plt` table and the
    # `.got.plt` slot past the three reserved words.
    fakes = []
    try:
        fake, fake_exports = _emulated_fake_runtime(work)
        check('mojo_strlen' in fake_exports,
              'the fake runtime exports mojo_strlen for the loader to '
              'resolve', repr(sorted(fake_exports)))
        fakes.append(('', fake, fake_exports, {}))
    except Exception:
        check(False, 'the fake runtime builds and exports mojo_strlen',
              traceback.format_exc())
    try:
        gnu_fake, gnu_exports = _gnu_hash_fake_runtime(work)
        check('mojo_strlen' in gnu_exports,
              'the gnu-hash fake runtime exports mojo_strlen (read '
              'linearly) for the loader to resolve through DT_GNU_HASH',
              repr(sorted(gnu_exports)))
        fakes.append(('gnu-hash-only: ', gnu_fake, gnu_exports, {}))
    except Exception:
        check(False, 'the gnu-hash fake runtime builds and exports '
              'mojo_strlen', traceback.format_exc())
    try:
        chain_fake, chain_exports, chain_extra = _chained_fake_runtime(work)
        check('mojo_strlen' in chain_exports,
              'the chained fake runtime exports mojo_strlen (read '
              'linearly) for the loader to resolve through its own GOT',
              repr(sorted(chain_exports)))
        fakes.append(('chained: ', chain_fake, chain_exports, chain_extra))
    except Exception:
        check(False, 'the chained fake runtime builds and exports '
              'mojo_strlen', traceback.format_exc())
    try:
        rel_fake, rel_exports, rel_extra = _relative_init_fake_runtime(work)
        check('mojo_strlen' in rel_exports,
              'the relative+DT_INIT fake runtime exports mojo_strlen '
              '(read linearly) for the loader to resolve through its '
              'RELATIVE-filled GOT slot', repr(sorted(rel_exports)))
        fakes.append(('relative+dt-init: ', rel_fake, rel_exports,
                      rel_extra))
    except Exception:
        check(False, 'the relative+DT_INIT fake runtime builds and '
              'exports mojo_strlen', traceback.format_exc())
    try:
        plt_fake, plt_exports, plt_extra = _plt_jmprel_fake_runtime(work)
        check('mojo_strlen' in plt_exports,
              'the plt-jmprel fake runtime exports mojo_strlen (read '
              'linearly) for the loader to resolve through its DT_HASH '
              'while its own calls go out through DT_JMPREL',
              repr(sorted(plt_exports)))
        fakes.append(('plt-jmprel: ', plt_fake, plt_exports, plt_extra))
    except Exception:
        check(False, 'the plt-jmprel fake runtime builds and exports '
              'mojo_strlen', traceback.format_exc())
    if not fakes:
        print("SKIP  the fake runtimes did not build: the loader-contract "
              "and emulated-execution halves add no checks", flush=True)
    else:
        try:
            test_loader_contract_search_and_hash_resolve(work, fakes)
        except Exception:
            check(False, 'test_loader_contract_search_and_hash_resolve raised',
                  traceback.format_exc())
        try:
            test_emulated_execution_exits_with_twin_value(work, fakes)
        except Exception:
            check(False, 'test_emulated_execution_exits_with_twin_value raised',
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
