#!/usr/bin/env python3
"""test_formal_elf_needed_roundtrip.py -- the ELF `DT_NEEDED` writer and reader agree.

FORMAL ELF part 1 (the ELF runtime library is not built into the image's
`DT_NEEDED`): an ELF image built with the runtime library among its dependencies must carry that
library's SONAME as a `DT_NEEDED`, read back from the FILE, in the order
`formal/elf.py::elf_needed` gives. This pins the writer (`build_elf`,
`build_elf_dylib`) and the reader (`formal/elf.py::dt_needed_names`) against
`elf_needed` for each image shape the formal backend emits, so a `.dynamic`
that disagrees with the link line fails here on any host, with no toolchain:

    python3 test_formal_elf_needed_roundtrip.py

It needs no Linux toolchain and does not skip. Its last line is `N/N checks passed`.

The `DT_RUNPATH` cases below pin the other half of that instruction. A
`DT_NEEDED` naming a bare soname (`libmojostdlib.x86_64.<digest>.so`, in the
CAS) is only half a load instruction: the loader must also be told which
directory to search, and no system directory holds these libraries. The
Mach-O emitter writes that search path as `LC_RPATH`
(`macho_linker.rpath_entries`); the ELF emitter wrote nothing, so a Linux
image naming the runtime built, audited clean, carried the right `DT_NEEDED`
— and died in `ld.so` at launch with "cannot open shared object file".
`build_elf`/`build_elf_dylib` now take `runpaths` and write the search path
as ONE colon-separated `DT_RUNPATH` string (the single dynamic entry a loader
reads), decoded back to directories here with `elf.dt_runpath_names`, and
`compute_got_addrs` takes the same list so the patched call sites and the
written image agree on the layout.

The `PT_INTERP` cases pin the third member of that load instruction set: a
dynamic executable must NAME its loader, or the kernel treats it as static
and ld.so — the only agent that reads `DT_NEEDED`, `DT_RUNPATH` and the GOT
relocations — never runs. `build_elf` writes the segment exactly when the
image is dynamic; `_layout` derives it so `compute_got_addrs` sizes for the
same bytes.

The `PT_LOAD` case pins the property all of that rests on: a loadable
segment's `p_offset` and `p_vaddr` must be congruent modulo the page size,
or Linux's loader refuses the mapping (its mmap offset is
`p_offset - (p_vaddr mod page)`), and the ELF/program headers must be
inside a segment because `AT_PHDR` is `load_bias + e_phoff`. The writer
used to start the first segment at file offset 288 with `p_vaddr`
0x400000, so the image could not be executed on Linux at all. Both numbers
are page multiples now, the code still lands at `vaddr`, and the headers
are in the first segment.

The `readelf -l` case asks the rest of the question a refusal raises: the
segment table can be congruent and still be one `load_elf_binary` rejects,
and every one of those reasons is a property of the produced FILE. So the
same shapes are checked against the kernel's own refusal set (header
class/type/machine, a program-header table inside the file, no PT_LOAD with
`p_filesz > p_memsz`, an entry point inside an executable load, a
`PT_INTERP` that is one absolute NUL-terminated path within `PATH_MAX`, a
`PT_DYNAMIC` inside a mapping) and against ld.so's (every `.rela.dyn`
target writable). That is what makes an exec refusal diagnosable on a
Mach-O host, where the execution half of `test_formal_elf_runtime_run.py`
cannot run at all.

The `.dynamic` metadata case asks the same question of the NEXT reader after
the kernel: `ld.so`, which requires `DT_RELAENT` beside `DT_RELA` (glibc
asserts it in `elf_get_dynamic_info` and aborts before the entry point when
it is absent), `DT_SYMENT` beside `DT_SYMTAB` (ELF gABI), and a symbol hash
table (`DT_HASH`) to look names up in (musl dereferences it while resolving
the executable's own GLOB_DAT relocations). Before that case existed the
writer emitted `DT_RELA`/`DT_RELASZ` without `DT_RELAENT`, and no hash table
on an executable, so every Linux run failed in the loader before `main`.

The `.dynstr` case pins the string table's gABI invariant: byte 0 is the NUL
terminator of the empty string, the entry symbol 0 (`STN_UNDEF`, `st_name ==
0`) addresses. The writer started its buffer empty, so the first real name sat
at offset 0 and symbol 0's name read back as that symbol.
"""

import os
import struct
import sys
import traceback

from formal import elf

RUNTIME = "libmojostdlib.so"
CODE = b"\xc3"  # `ret`: the bytes are irrelevant here, only the dynamic section is
# A CAS-shaped directory: the point is that it is NOT a system directory, so
# only a DT_RUNPATH naming it can make the loader find the file.
CAS_DIR = "/home/user/.gmojo/cas/rtdylib/x86_64/deadbeef"
OTHER_DIR = "/home/user/.gmojo/cas/formal-imports/x86_64/cafe"

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def expect_roundtrip(what, image, deps, has_externs):
    """The DT_NEEDED read back from `image` equals `elf_needed(deps, has_externs)`."""
    want = elf.elf_needed(list(deps), has_externs)
    got = elf.dt_needed_names(image)
    check(got == want, what, f'read back {got!r}, elf_needed gives {want!r}')


def got_slot_by_symbol(image):
    """`{symbol: slot vaddr}` from the image's own `.rela.dyn`, by NAME.

    The loader fills one GLOB_DAT slot per undefined symbol, and the NAME is
    what the relocation's `r_info` symbol index resolves to through the
    image's `.dynsym` — so this reports the slots the loader will actually
    use, keyed the way `compute_got_addrs` returns them. Positional
    comparison instead would silently accept a builder that reordered
    `.dynsym`: the test would compare the same reordered list against
    itself and agree with a call site patched through another symbol's slot.
    """
    head = elf._read_header(image)
    dyn = elf._dyn_entries(image, head)
    symtab = elf._dynsym_entries(image, head)
    strings = elf._at_vaddr(image, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
                            elf.dyn_tag(dyn, elf.DT_STRSZ))
    rela = elf._at_vaddr(image, head, elf.dyn_tag(dyn, elf.DT_RELA),
                         elf.dyn_tag(dyn, elf.DT_RELASZ))
    out = {}
    for i in range(len(rela) // elf._RELASZ):
        off, info, _addend = struct.unpack_from("<QQq", rela, i * elf._RELASZ)
        if info & 0xFFFFFFFF != elf.R_X86_64_GLOB_DAT:
            continue
        out[elf._st_name(strings, symtab[info >> 32][0])] = off
    return out


def test_executable_with_runtime_extern():
    image = elf.build_elf(CODE, external_syms=["mojo_strlen"], deps=[RUNTIME])
    expect_roundtrip("ET_EXEC: an extern bound through the runtime library "
                     "reads back as elf_needed([runtime], True)",
                     image, [RUNTIME], True)


def test_shared_object_with_runtime_extern():
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"], deps=[RUNTIME])
    expect_roundtrip("ET_DYN: an export plus an extern through the runtime "
                     "library reads back as elf_needed([runtime], True)",
                     image, [RUNTIME], True)


def test_shared_object_several_deps_keep_order():
    deps = ["libalpha.so", RUNTIME, "libzeta.so"]
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen", "mojo_abs"],
        deps=deps)
    expect_roundtrip("ET_DYN with three dependencies reads back all three, in "
                     "the order given, then libc last",
                     image, deps, True)


def test_explicit_libc_dep_is_not_duplicated():
    deps = [RUNTIME, elf.DEFAULT_LIBC]
    image = elf.build_elf(CODE, external_syms=["mojo_strlen"], deps=deps)
    expect_roundtrip("an explicit libc.so.6 dep appears once, not twice",
                     image, deps, True)


def test_no_externs_still_writes_the_deps():
    deps = [RUNTIME]
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", deps=deps)
    expect_roundtrip("ET_DYN with deps and no externs reads back elf_needed(deps, False)",
                     image, deps, False)


def test_executable_no_externs_still_writes_the_deps():
    # An executable whose link line names a module library but whose code binds
    # nothing through it: the loader still maps that library and runs its
    # initializers (the module body), so the DT_NEEDED must be in the file.
    deps = [RUNTIME]
    image = elf.build_elf(CODE, deps=deps)
    expect_roundtrip("ET_EXEC with deps and no externs reads back elf_needed(deps, False)",
                     image, deps, False)


def test_executable_no_deps_no_externs_has_no_needed():
    image = elf.build_elf(CODE)
    expect_roundtrip("ET_EXEC with nothing to bind reads back no DT_NEEDED",
                     image, [], False)


def expect_runpath_roundtrip(what, image, runpaths):
    """The DT_RUNPATH read back from `image` equals the deduped `runpaths`."""
    want = []
    for p in runpaths or []:
        if p and p not in want:
            want.append(p)
    got = elf.dt_runpath_names(image)
    check(got == want, what, f'read back {got!r}, runpaths give {want!r}')


def test_executable_runpath_roundtrip():
    image = elf.build_elf(CODE, external_syms=["mojo_strlen"], deps=[RUNTIME],
                          runpaths=[CAS_DIR])
    expect_runpath_roundtrip("ET_EXEC: the runtime's directory reads back as "
                             "a DT_RUNPATH, so ld.so can find the DT_NEEDED",
                             image, [CAS_DIR])
    expect_roundtrip("ET_EXEC with runpaths: DT_NEEDED is unchanged",
                     image, [RUNTIME], True)


def test_shared_object_runpath_roundtrip():
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"], deps=[RUNTIME],
        runpaths=[CAS_DIR, OTHER_DIR])
    expect_runpath_roundtrip("ET_DYN: both dependency directories read back "
                             "from the colon-separated DT_RUNPATH, in order",
                             image, [CAS_DIR, OTHER_DIR])


def test_no_runpaths_reads_back_empty():
    image = elf.build_elf(CODE, external_syms=["mojo_strlen"], deps=[RUNTIME])
    expect_runpath_roundtrip("ET_EXEC built without runpaths carries no "
                             "DT_RUNPATH (the pre-fix image)", image, [])
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"], deps=[RUNTIME])
    expect_runpath_roundtrip("ET_DYN built without runpaths carries no "
                             "DT_RUNPATH", image, [])


def test_duplicate_runpath_dirs_collapse():
    image = elf.build_elf(CODE, external_syms=["mojo_strlen"], deps=[RUNTIME],
                          runpaths=[CAS_DIR, CAS_DIR, OTHER_DIR, ""])
    expect_runpath_roundtrip("duplicate and empty runpath dirs collapse to "
                             "one entry each, in order",
                             image, [CAS_DIR, OTHER_DIR])


def test_runpath_is_one_colon_separated_dynamic_entry():
    """Every search directory lives in the ONE DT_RUNPATH the loader reads.

    The ELF gABI gives DT_RUNPATH a single string value with colon-separated
    directories, which is what `ld` emits for `-rpath a -rpath b`. A loader
    keeps the dynamic entry it saw last for a tag (`glibc`'s
    `elf/get-dynamic-info.h` does `info[i] = dyn` for each entry, then
    `dl-load.c`'s `decompose_rpath` splits the ONE string on ':'), so the
    writer emitting one DT_RUNPATH entry per directory handed glibc only the
    LAST directory: every DT_NEEDED living in an earlier one was "cannot open
    shared object file" even though `dt_runpath_names` reported it present.
    Read the loader's own view back from the FILE: one DT_RUNPATH tag, whose
    colon-split string is the normalized directory list, for both containers.
    """
    want = [CAS_DIR, OTHER_DIR, "/third/cas/dir"]
    entry = elf.DYLIB_BASE + 0x1000
    images = [
        ("ET_EXEC", elf.build_elf(
            CODE, external_syms=["mojo_strlen"], deps=[RUNTIME],
            runpaths=want + [CAS_DIR, ""])),
        ("ET_DYN", elf.build_elf_dylib(
            CODE, base_addr=elf.DYLIB_BASE,
            exports=[{"symbol": "mojo_api", "entry": entry}],
            soname="libmodule.so", external_syms=["mojo_strlen"],
            deps=[RUNTIME], runpaths=want + [CAS_DIR, ""])),
    ]
    for what, image in images:
        head = elf._read_header(image)
        dyn = elf._dyn_entries(image, head)
        tags = [v for t, v in dyn if t == elf.DT_RUNPATH]
        check(len(tags) == 1,
              f"{what}: carries exactly one DT_RUNPATH entry, the entry the "
              f"loader's single l_info[DT_RUNPATH] can see",
              repr(tags))
        strings = elf._at_vaddr(
            image, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
            elf.dyn_tag(dyn, elf.DT_STRSZ))
        loader_value = elf._st_name(strings, tags[-1]) if tags else ""
        searched = ([p for p in loader_value.split(":") if p]
                    if loader_value else [])
        check(searched == want,
              f"{what}: the loader's last-wins DT_RUNPATH resolves to every "
              f"search directory, colon-separated in order",
              f"loader reads {loader_value!r}, want {want!r}")
        check(elf.dt_runpath_names(image) == want,
              f"{what}: dt_runpath_names decodes the single colon-separated "
              f"DT_RUNPATH back to the directory list",
              repr(elf.dt_runpath_names(image)))


def test_executable_dynamic_carries_interp():
    """A dynamic ET_EXEC names its loader in PT_INTERP, or ld.so never runs.

    `DT_NEEDED`/`DT_RUNPATH` are instructions to the dynamic loader, and the
    kernel only invokes that loader when a `PT_INTERP` segment names it: an
    ET_EXEC without one is a STATIC executable to the kernel, which maps the
    segments and jumps straight to the startup stub with every GOT slot still
    zero — the stub's first extern call (`getrlimit`, then the runtime helper)
    branches through a null slot. The Mach-O image needs no equivalent because
    dyld is the kernel's chosen interpreter there. Read back from the file:
    exactly one PT_INTERP, carrying the NUL-terminated loader path.
    """
    image = elf.build_elf(CODE, external_syms=["mojo_strlen"], deps=[RUNTIME],
                          runpaths=[CAS_DIR])
    got = elf.elf_interp_name(image)
    check(got == elf.DEFAULT_INTERP,
          "ET_EXEC with externs and deps names the dynamic loader in PT_INTERP, "
          "so the kernel hands it to ld.so, which fills the GOT and opens "
          "the DT_NEEDED libraries",
          repr(got))
    head = elf._read_header(image)
    segs = [p for p in elf._program_headers(image, head)
            if p[0] == elf.PT_INTERP]
    check(len(segs) == 1, "exactly one PT_INTERP segment", repr(segs))
    if segs:
        raw = image[segs[0][2]:segs[0][2] + segs[0][4]]
        check(raw == elf.DEFAULT_INTERP.encode() + b"\0",
              "the PT_INTERP bytes are the loader path, NUL-terminated",
              repr(raw))


def test_static_executable_and_shared_object_have_no_interp():
    """No PT_INTERP where no loader is needed: static exec, and any dylib.

    A static ET_EXEC (nothing to bind, no dependency) runs without ld.so by
    definition, and an ET_DYN shared object is mapped BY a loader as someone
    else's dependency — a PT_INTERP in a library is meaningless. Writing one
    in either would claim a loader where the format has none.
    """
    image = elf.build_elf(CODE)
    check(elf.elf_interp_name(image) == "",
          "a static ET_EXEC (no externs, no deps) carries no PT_INTERP",
          repr(elf.elf_interp_name(image)))
    entry = elf.DYLIB_BASE + 0x1000
    image = elf.build_elf_dylib(
        CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"], deps=[RUNTIME],
        runpaths=[CAS_DIR])
    check(elf.elf_interp_name(image) == "",
          "an ET_DYN shared object carries no PT_INTERP even when dynamic",
          repr(elf.elf_interp_name(image)))


def test_got_addrs_agree_when_interp_present():
    """`compute_got_addrs` knows about the PT_INTERP bytes `build_elf` writes.

    The interp string lengthens the body before `.dynstr`, which moves
    `.got`; a `compute_got_addrs` that did not size for it would patch call
    sites through slots a different distance away than the image declares.
    Read the `r_offset`s back out of the image's own `.rela.dyn` and compare
    with what the patcher was handed (the runpath twin of this case is
    `test_got_addrs_agree_when_runpaths_present`).
    """
    syms = ["mojo_strlen", "printf"]
    code = b"\x90" * 32
    needed = elf.elf_needed([RUNTIME], True)
    got = elf.compute_got_addrs(len(code), syms, needed=needed)
    image = elf.build_elf(code, external_syms=syms, deps=[RUNTIME])
    slots = got_slot_by_symbol(image)
    check(set(slots) == set(syms),
          "the executable's .rela.dyn carries one GLOB_DAT slot per extern, "
          "by name", repr(slots))
    check(all(slots.get(s) == got[s] for s in syms),
          "the .rela.dyn GLOB_DAT slots in the image are the GOT slots "
          "compute_got_addrs computed for that SYMBOL (PT_INTERP bytes "
          "included in both layouts)",
          f'image {slots!r}, compute_got_addrs {got!r}')


def test_got_addrs_agree_when_runpaths_present():
    """`compute_got_addrs` with runpaths patches the slots `build_elf` writes.

    The runpaths lengthen both `.dynstr` and `.dynamic`, which moves `.got`;
    a `compute_got_addrs` that did not know about them would patch call sites
    through slots a different distance away than the image declares. Read the
    `r_offset`s back out of the image's own `.rela.dyn` (through `DT_RELA`)
    and compare them, in order, with what the patcher was handed.
    """
    syms = ["mojo_strlen", "printf"]
    code = b"\x90" * 32
    needed = elf.elf_needed([RUNTIME], True)
    got = elf.compute_got_addrs(len(code), syms, needed=needed,
                                runpaths=[CAS_DIR])
    image = elf.build_elf(code, external_syms=syms, deps=[RUNTIME],
                          runpaths=[CAS_DIR])
    slots = got_slot_by_symbol(image)
    check(set(slots) == set(syms),
          "the executable's .rela.dyn carries one GLOB_DAT slot per extern, "
          "by name", repr(slots))
    check(all(slots.get(s) == got[s] for s in syms),
          "the .rela.dyn GLOB_DAT slots in the image are the GOT slots "
          "compute_got_addrs(runpaths=...) computed for that SYMBOL, so the "
          "patched call sites branch through the slots the loader fills",
          f'image {slots!r}, compute_got_addrs {got!r}')


def test_got_slots_agree_for_a_shared_object_with_unsorted_externs():
    """A dylib's call sites and `.rela.dyn` assign the same slot per NAME.

    `formal/build.py` patches each extern call site with the address
    `elf.compute_got_addrs` returned for that NAME, then hands the builder the
    same symbol list. The order codegen reports is a SET's (`list({sym …})`),
    so it is not stable across processes and not necessarily sorted. The
    shared-object builder used to sort its list while the address computation
    kept the caller's order: with two or more externs, a call site was patched
    to the slot the loader fills for a DIFFERENT symbol — a wrong call at run
    time, not a load error, and invisible to every positional check that read
    the reordered list back against itself. Both sides now derive their slot
    order from the name set through `elf._external_sym_order`; this pins the
    agreement by symbol name on an unsorted input.
    """
    syms = ["mojo_zeta", "mojo_alpha", "mojo_mid"]
    code = b"\x90" * 64
    entry = elf.DYLIB_BASE + 0x40
    exports = [{"symbol": "mojo_api", "entry": entry}]
    got = elf.compute_got_addrs(len(code), syms, vaddr=elf.DYLIB_BASE,
                                soname="libmodule.so", exports=exports,
                                needed=elf.elf_needed([RUNTIME], True))
    image = elf.build_elf_dylib(
        code, base_addr=elf.DYLIB_BASE, exports=exports,
        soname="libmodule.so", external_syms=syms, deps=[RUNTIME])
    slots = got_slot_by_symbol(image)
    check(set(slots) == set(syms),
          "the shared object's .rela.dyn carries one GLOB_DAT slot per "
          "extern, by name", repr(slots))
    for sym in syms:
        check(slots.get(sym) == got[sym],
              f"the call site patched for {sym!r} through compute_got_addrs "
              f"reaches the GLOB_DAT slot the loader fills for that same "
              f"symbol",
              f"computed {got[sym]:#x}, loader fills {slots.get(sym, 0):#x}; "
              f"all slots {slots!r}")


# The code every synthesized shape below is built around: sixteen NOPs and a
# `ret`, long enough that the body's own offsets and the `.got` are non-trivial.
_KERNEL_CODE = b"\x90" * 16 + b"\xc3"

# The kernel's own limits, from `fs/binfmt_elf.c`: `PATH_MAX` is the longest
# interpreter path `load_elf_binary` will copy out of `PT_INTERP`, and the
# program-header table is rejected when `e_phentsize` is not one `Elf64_Phdr`
# or when `e_phnum` does not fit the count it validates against the buffer it
# kmallocs (0x10000 / sizeof).
_PATH_MAX = 4096
_ELF64_PHDR_SIZE = 56
_PHDR_TABLE_LIMIT = 0x10000 // _ELF64_PHDR_SIZE


def _kernel_images():
    """The image shapes the formal backend emits, as `(name, image)` pairs.

    ONE list, because two cases below ask different questions of the SAME
    shapes: `test_load_segments_are_congruent` asks whether the loader can
    MAP them (the congruence `elf_map` needs), and
    `test_every_image_is_one_the_kernel_will_load` asks whether
    `load_elf_binary` will accept them at all. A second copy of this list
    would be a second shape set that can drift from what the backend emits,
    which is the failure both cases exist to prevent — an image shape that
    nothing reads back is an image shape nothing checks.
    """
    from formal.model import GlobalDataImage
    code = _KERNEL_CODE
    gimg = GlobalDataImage(blob=b"\x00" * 64, fixups=[],
                           init_flag_offset=0)
    entry = elf.DYLIB_BASE + 0x1000
    return [
        ("ET_EXEC static", elf.build_elf(code)),
        ("ET_EXEC dynamic", elf.build_elf(code, external_syms=["mojo_strlen"],
                                          deps=[RUNTIME], runpaths=[CAS_DIR])),
        ("ET_EXEC with globals", elf.build_elf(
            code, external_syms=["mojo_strlen"], deps=[RUNTIME],
            runpaths=[CAS_DIR], globals_image=gimg)),
        ("ET_DYN dynamic", elf.build_elf_dylib(
            code, base_addr=elf.DYLIB_BASE,
            exports=[{"symbol": "mojo_api", "entry": entry}],
            soname="libmodule.so", external_syms=["mojo_strlen"],
            deps=[RUNTIME], runpaths=[CAS_DIR])),
        ("ET_DYN with globals", elf.build_elf_dylib(
            code, base_addr=elf.DYLIB_BASE,
            exports=[{"symbol": "mojo_api", "entry": entry}],
            soname="libmodule.so", external_syms=["mojo_strlen"],
            deps=[RUNTIME], runpaths=[CAS_DIR], globals_image=gimg)),
    ]


def test_load_segments_are_congruent():
    """Every PT_LOAD's p_offset and p_vaddr agree modulo the page size.

    The ELF spec requires `p_vaddr ≡ p_offset (mod p_align)` for every
    loadable segment, and Linux's loader enforces it: `elf_map` derives the
    mmap offset as `p_offset - (p_vaddr mod page)` and `vm_mmap` refuses an
    offset that is not a page multiple. The writer used to start the first
    PT_LOAD's file offset just past the headers (`p_offset=288`,
    `p_vaddr=0x400000`), so on Linux the first mapping was refused and the
    image could not be executed at all. Both numbers are page multiples now,
    the headers are inside the first segment (which is where `AT_PHDR`
    points), and the code still lands at `vaddr` in memory — read back from
    the FILE, for every image shape the backend emits.
    """
    code = _KERNEL_CODE
    page = 0x1000
    for what, image in _kernel_images():
        head = elf._read_header(image)
        loads = [p for p in elf._program_headers(image, head)
                 if p[0] == elf.PT_LOAD]
        check(bool(loads), f"{what}: the image has a PT_LOAD")
        for _t, _f, p_offset, p_vaddr, p_filesz, _m in loads:
            check(p_offset % page == p_vaddr % page,
                  f"{what}: PT_LOAD p_offset {p_offset:#x} and p_vaddr "
                  f"{p_vaddr:#x} are congruent modulo {page:#x}, so the "
                  f"loader's mmap offset is a page multiple",
                  f"{p_offset % page:#x} vs {p_vaddr % page:#x}")
            check((p_offset - p_vaddr % page) % page == 0,
                  f"{what}: the loader's own mmap offset "
                  f"`p_offset - (p_vaddr mod page)` is page-aligned",
                  hex(p_offset - p_vaddr % page))
        # The headers are mapped by a loadable segment: `AT_PHDR` is
        # `load_bias + e_phoff`, and the kernel reports it to the program.
        e_phoff, = struct.unpack_from("<Q", image, 32)
        e_phentsize, e_phnum = struct.unpack_from("<HH", image, 54)
        hdr_end = e_phoff + e_phnum * e_phentsize
        check(any(p_offset <= e_phoff and hdr_end <= p_offset + p_filesz
                  for _t, _f, p_offset, _v, p_filesz, _m in loads),
              f"{what}: the ELF and program headers are inside a PT_LOAD, "
              f"which is where AT_PHDR points",
              f"headers end at {hdr_end:#x}, loads "
              f"{[(hex(p[2]), hex(p[2] + p[4])) for p in loads]}")
        base = (elf.DYLIB_BASE if what.startswith("ET_DYN")
                else elf.DEFAULT_BASE)
        check(elf._at_vaddr(image, head, base, len(code)) == code,
              f"{what}: the code reads back at its own virtual address "
              f"{base:#x}, so mapping file offset 0 at p_vaddr moved nothing",
              elf._at_vaddr(image, head, base, len(code)).hex())


def test_every_image_is_one_the_kernel_will_load():
    """Each emitted image satisfies the conditions `load_elf_binary` refuses on.

    `test_load_segments_are_congruent` pins the property `elf_map` needs to
    MAP a segment. Exec refuses for MORE than that, and every one of those
    reasons is a property of the produced FILE, which is what `readelf -l` is
    read against after a refusal: the header's class/data/type/machine, a
    program-header table the kernel can read whole, no `PT_LOAD` whose
    `p_filesz` exceeds its `p_memsz` (ENOEXEC), an entry point inside an
    EXECUTABLE load segment, and a `PT_INTERP` that is one NUL-terminated
    absolute path of at most `PATH_MAX`. Pinned HERE, on any host, because
    the alternative is that the first reader of these conditions is a Linux
    runner that reports "refused at exec" with nothing on darwin ever having
    been able to say so — the same one-host-verifies-it situation that let a
    non-congruent first segment ship.

    The last case is ld.so's rather than the kernel's: every `GLOB_DAT`
    r_offset has to be inside a WRITABLE segment with room for its word, or
    the loader faults writing the addresses it was told to write, which looks
    like an exec failure from outside the process.
    """
    for what, image in _kernel_images():
        head = elf._read_header(image)
        (e_type, e_machine, _e_version, e_entry, e_phoff, _e_shoff,
         _e_flags) = struct.unpack_from("<HHIQQQI", image, 16)
        e_ehsize, e_phentsize, e_phnum = struct.unpack_from("<HHH", image, 52)
        phdrs = elf._program_headers(image, head)
        loads = [p for p in phdrs if p[0] == elf.PT_LOAD]

        check(image[:7] == b"\x7fELF\x02\x01\x01",
              f"{what}: e_ident is ELFCLASS64, little-endian, EV_CURRENT -- "
              f"the handler the kernel registers for this machine",
              image[:7].hex())
        check(e_type in (elf.ET_EXEC, elf.ET_DYN),
              f"{what}: e_type is ET_EXEC or ET_DYN, the only two types "
              f"`load_elf_binary` executes", e_type)
        check(e_machine == elf.EM_X86_64,
              f"{what}: e_machine is EM_X86_64, the question `elf_check_arch` "
              f"asks", e_machine)
        check(e_ehsize == 64,
              f"{what}: e_ehsize is the ELF64 header's own 64 bytes", e_ehsize)
        check(e_phentsize == _ELF64_PHDR_SIZE,
              f"{what}: e_phentsize is one Elf64_Phdr, {_ELF64_PHDR_SIZE} "
              f"bytes -- any other size is ENOEXEC before a segment is read",
              e_phentsize)
        check(0 < e_phnum <= _PHDR_TABLE_LIMIT,
              f"{what}: e_phnum is within the 0x10000/sizeof(Elf64_Phdr) "
              f"limit `load_elf_binary` validates it against", e_phnum)
        check(e_phoff + e_phnum * e_phentsize <= len(image),
              f"{what}: the whole program-header table is in the FILE "
              f"(`load_elf_phdrs` reads it in one `kernel_read`; a short read "
              f"is EIO, not an executable)",
              f"table ends at {e_phoff + e_phnum * e_phentsize:#x}, the file "
              f"is {len(image):#x}")
        check(bool(loads), f"{what}: the image has a PT_LOAD")

        for p_type, _p_flags, p_offset, p_vaddr, p_filesz, p_memsz in phdrs:
            if p_type == elf.PT_LOAD:
                check(p_filesz <= p_memsz,
                      f"{what}: the PT_LOAD at {p_vaddr:#x} has p_filesz "
                      f"{p_filesz:#x} <= p_memsz {p_memsz:#x}; the kernel "
                      f"refuses `p_filesz > p_memsz` with ENOEXEC")
            check(p_offset + p_filesz <= len(image),
                  f"{what}: the {p_filesz:#x} byte(s) PT_{p_type} names at "
                  f"file offset {p_offset:#x} are inside the file",
                  f"they end at {p_offset + p_filesz:#x}; the file is "
                  f"{len(image):#x}")
        check(any((p_flags & elf.PF_X) and p_vaddr <= e_entry < p_vaddr + p_filesz
                  for _t, p_flags, _o, p_vaddr, p_filesz, _m in loads),
              f"{what}: e_entry {e_entry:#x} is inside an EXECUTABLE PT_LOAD, "
              f"where the kernel jumps for a static image and where ld.so "
              f"jumps for AT_ENTRY",
              f"loads {[(hex(p[3]), hex(p[3] + p[4]), p[1]) for p in loads]}")

        interps = [p for p in phdrs if p[0] == elf.PT_INTERP]
        check(len(interps) <= 1,
              f"{what}: the image carries at most one PT_INTERP", len(interps))
        for _pt, _pf, i_off, _iv, i_filesz, _im in interps:
            raw = image[i_off:i_off + i_filesz]
            check(0 < i_filesz <= _PATH_MAX,
                  f"{what}: PT_INTERP is 1..{_PATH_MAX} bytes -- PATH_MAX is "
                  f"what `load_elf_binary` copies out of the segment",
                  i_filesz)
            check(raw.endswith(b"\x00") and bool(raw[:-1])
                  and b"\x00" not in raw[:-1],
                  f"{what}: PT_INTERP is ONE NUL-terminated path, so the "
                  f"kernel opens the string it was handed", repr(raw))
            check(os.path.isabs(raw.split(b"\x00")[0].decode("utf-8",
                                                             "replace")),
                  f"{what}: PT_INTERP names an ABSOLUTE path -- the kernel "
                  f"`open_exec`s it from the root, not from the cwd",
                  repr(raw))

        dynamics = [p for p in phdrs if p[0] == elf.PT_DYNAMIC]
        check(len(dynamics) <= 1,
              f"{what}: the image carries at most one PT_DYNAMIC",
              len(dynamics))
        for _pt, _pf, d_off, d_vaddr, d_filesz, _dm in dynamics:
            check(d_filesz % 16 == 0,
                  f"{what}: PT_DYNAMIC is whole 16-byte (tag, value) entries",
                  d_filesz)
            check(any(t == elf.PT_LOAD and lo <= d_vaddr
                      and d_vaddr + d_filesz <= lo + fsz
                      for t, _fl, _o, lo, fsz, _ms in phdrs),
                  f"{what}: PT_DYNAMIC is inside a PT_LOAD, because ld.so is "
                  f"given .dynamic's ADDRESS, not its file offset",
                  hex(d_vaddr))
            dyn = elf._dyn_entries(image, head)
            tags = {t for t, _v in dyn}
            if elf.DT_RELA in tags and elf.DT_RELASZ in tags:
                rela = elf._at_vaddr(image, head,
                                     elf.dyn_tag(dyn, elf.DT_RELA),
                                     elf.dyn_tag(dyn, elf.DT_RELASZ))
                targets = [struct.unpack_from("<Q", rela, i * elf._RELASZ)[0]
                           for i in range(len(rela) // elf._RELASZ)]
                unwritable = [
                    o for o in targets
                    if not any((fl & elf.PF_W) and lo <= o
                               and o + elf._GOTSLOT <= lo + msz
                               for t, fl, _o, lo, _fsz, msz in phdrs
                               if t == elf.PT_LOAD)]
                check(not unwritable,
                      f"{what}: every .rela.dyn r_offset is in a WRITABLE "
                      f"PT_LOAD with a word of room, which is where ld.so "
                      f"writes each GLOB_DAT slot",
                      repr(unwritable))


def test_dynamic_table_has_loader_required_entries():
    """Every dynamic image carries the mandatory ld.so table metadata.

    The kernel pin above stops at `load_elf_binary`; the loader it hands the
    image to reads `.dynamic` next, and a missing REQUIRED tag there fails
    before the entry point even though every segment is valid. Three of
    those facts, all properties of the produced FILE and therefore checkable
    on any host:

    * `DT_RELAENT` must be `sizeof(Elf64_Rela)` (`_RELASZ`) whenever
      `DT_RELA` is present. glibc's `elf/get-dynamic-info.h` asserts
      `info[DT_RELAENT]->d_un.d_val == sizeof (ElfW(Rela))` unconditionally
      when `DT_RELA` exists, so an image with `DT_RELA`/`DT_RELASZ` and no
      `DT_RELAENT` makes ld.so die with "Inconsistency detected by ld.so ...
      DT_RELAENT ... failed" before `main`.
    * `DT_SYMENT` must be `sizeof(Elf64_Sym)` (`_SYMSZ`) beside `DT_SYMTAB`
      (the ELF gABI's required dynamic-linking pair).
    * A dynamic image needs a symbol hash table (`DT_HASH`) for the loader
      to search `.dynsym`; musl's `find_sym` dereferences it while resolving
      the main executable's own `R_X86_64_GLOB_DAT` relocations, and an
      executable had none.
    """
    for what, image in _kernel_images():
        head = elf._read_header(image)
        if not any(p[0] == elf.PT_DYNAMIC
                   for p in elf._program_headers(image, head)):
            continue  # a static executable carries no PT_DYNAMIC
        dyn = elf._dyn_entries(image, head)
        tags = {t: v for t, v in dyn}
        check(elf.DT_RELA in tags,
              f"{what}: the dynamic image names DT_RELA",
              sorted(tags))
        check(tags.get(elf.DT_RELAENT) == elf._RELASZ,
              f"{what}: DT_RELAENT is present and is sizeof(Elf64_Rela) "
              f"({elf._RELASZ}), the value glibc ld.so asserts before "
              f"applying a single relocation",
              repr(tags.get(elf.DT_RELAENT)))
        check(tags.get(elf.DT_SYMENT) == elf._SYMSZ,
              f"{what}: DT_SYMENT is present and is sizeof(Elf64_Sym) "
              f"({elf._SYMSZ}), the gABI companion of DT_SYMTAB",
              repr(tags.get(elf.DT_SYMENT)))
        check(elf.DT_HASH in tags,
              f"{what}: the image carries DT_HASH so the loader can search "
              f"its .dynsym (an executable had no hash table at all)",
              sorted(tags))
        if elf.DT_HASH in tags:
            raw = elf._at_vaddr(image, head, tags[elf.DT_HASH], 8)
            nbucket, nchain = struct.unpack("<II", raw)
            check(nbucket == elf._HASH_BUCKETS and nchain >= 1,
                  f"{what}: DT_HASH names a readable SysV hash table "
                  f"({elf._HASH_BUCKETS} buckets, nchain >= 1)",
                  (nbucket, nchain))


def test_empty_relocation_table_is_not_advertised():
    """An image with no relocations must not name a `.rela.dyn` that is not there.

    `DT_RELA` is a pointer the loader translates through a `PT_LOAD`; the
    writer emitted `DT_RELA`/`DT_RELASZ`/`DT_RELAENT` unconditionally for
    every dynamic image, and for a shared object with no externs and no
    `.init_array` entries (a dependency-only module, a namespace library, a
    plain export library) `rela_size` is zero while `rela_off` is the END of
    the body — one byte past the last `PT_LOAD`. Read back from the file:
    the loader finds a relocation table pointer outside every segment (an
    independent reader, LLVM `llvm-readelf`, reports "unable to parse
    DT_RELA: virtual address is not in any segment"), even though the size is
    zero. A zero-entry relocation table is absent, not an empty table at an
    address the loader cannot map: omit all three tags when `rela_size` is
    zero, and keep all three (with `DT_RELA` inside a `PT_LOAD` and
    `DT_RELASZ == entries * sizeof(Elf64_Rela)`) as soon as one entry exists.
    """
    entry = elf.DYLIB_BASE + 0x1000
    no_relocs = [
        ("ET_DYN with no relocations", elf.build_elf_dylib(
            _KERNEL_CODE, base_addr=elf.DYLIB_BASE,
            exports=[{"symbol": "mojo_api", "entry": entry}],
            soname="libmodule.so")),
        ("ET_DYN namespace with no relocations", elf.build_elf_dylib(
            b"", base_addr=elf.DYLIB_BASE, exports=[], soname="libns.so",
            namespace=True)),
        ("ET_DYN deps-only with no relocations", elf.build_elf_dylib(
            _KERNEL_CODE, base_addr=elf.DYLIB_BASE,
            exports=[{"symbol": "mojo_api", "entry": entry}],
            soname="libmodule.so", deps=[RUNTIME], runpaths=[CAS_DIR])),
    ]
    for what, image in no_relocs:
        head = elf._read_header(image)
        tags = {t: v for t, v in elf._dyn_entries(image, head)}
        stray = [hex(t) for t in (elf.DT_RELA, elf.DT_RELASZ, elf.DT_RELAENT)
                 if t in tags]
        check(not stray,
              f"{what}: with no .rela.dyn entries none of DT_RELA, "
              f"DT_RELASZ or DT_RELAENT is advertised", stray)
        check(elf.DT_SYMTAB in tags and tags.get(elf.DT_SYMENT) == elf._SYMSZ
              and elf.DT_STRTAB in tags and elf.DT_STRSZ in tags
              and elf.DT_HASH in tags and elf.DT_SONAME in tags,
              f"{what}: the rest of the dynamic metadata is still present",
              sorted(hex(t) for t in tags))
    with_relocs = elf.build_elf_dylib(
        _KERNEL_CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"],
        deps=[RUNTIME], runpaths=[CAS_DIR])
    for what, image in [(w, i) for w, i in _kernel_images()
                        if w != "ET_EXEC static"] + [
            ("ET_DYN with relocations", with_relocs)]:
        head = elf._read_header(image)
        tags = {t: v for t, v in elf._dyn_entries(image, head)}
        present = [t for t in (elf.DT_RELA, elf.DT_RELASZ, elf.DT_RELAENT)
                   if t in tags]
        check(len(present) == 3,
              f"{what}: an image with relocation entries carries "
              f"DT_RELA, DT_RELASZ and DT_RELAENT together",
              [hex(t) for t in present])
        if len(present) != 3:
            continue
        size = tags[elf.DT_RELASZ]
        vaddr = tags[elf.DT_RELA]
        check(size > 0 and size % elf._RELASZ == 0,
              f"{what}: DT_RELASZ is a positive multiple of sizeof(Elf64_Rela) "
              f"({elf._RELASZ})", size)
        check(tags[elf.DT_RELAENT] == elf._RELASZ,
              f"{what}: DT_RELAENT is sizeof(Elf64_Rela) ({elf._RELASZ})",
              tags.get(elf.DT_RELAENT))
        mapped = any(p_type == elf.PT_LOAD
                     and p_vaddr <= vaddr
                     and vaddr + size <= p_vaddr + p_filesz
                     for p_type, _f, _o, p_vaddr, p_filesz, _m in
                     elf._program_headers(image, head))
        check(mapped,
              f"{what}: the .rela.dyn at {vaddr:#x}..{vaddr + size:#x} is "
              f"inside a PT_LOAD, so the loader can translate DT_RELA",
              [(hex(p[3]), hex(p[3] + p[4]))
               for p in elf._program_headers(image, head)
               if p[0] == elf.PT_LOAD])


def test_hash_table_uses_the_loader_chain_layout():
    """The SysV hash table is sized and indexed the way ld.so reads it.

    The ELF hash table is `nbucket` + `nchain` words followed by
    `bucket[nbucket]` and `chain[nchain]` — the chain array INCLUDES the slot
    for symbol 0 (STN_UNDEF). glibc's `_dl_setup_hash` sets
    `l_chain = hash + 2 + nbuckets` and `do_lookup_x` follows a bucket with
    `symidx = l_chain[symidx]`; musl's `sysv_lookup` computes the same two
    pointers. So the table occupies `(2 + nbucket + nchain)` words, `chain[0]`
    is 0, and the link for symbol index `i` is `chain[i]` — NOT `chain[i-1]`.

    The writer used to declare `nchain = 1 + len(symbols)` but emit only
    `links[1:]` (nchain - 1 words), with `_layout` reserving accordingly. Two
    consequences a loader would hit: every `l_chain[symidx]` read the link of
    the NEXT symbol (so names sharing a bucket were missed, an undefined-symbol
    lookup error before `main`), and the last index read the word after the
    table — the first `.dynamic` tag — as a symbol index.
    """
    many = ["fflush", "getrlimit", "write", "exit", "mojo_strlen", "printf"]
    images = list(_kernel_images()) + [
        ("ET_EXEC with many externs",
         elf.build_elf(_KERNEL_CODE, external_syms=many, deps=[RUNTIME],
                       runpaths=[CAS_DIR])),
    ]
    for what, image in images:
        head = elf._read_header(image)
        phdrs = elf._program_headers(image, head)
        dyn_phdr = next((p for p in phdrs if p[0] == elf.PT_DYNAMIC), None)
        if dyn_phdr is None:
            continue  # a static executable carries no .dynamic/.hash
        dyn = elf._dyn_entries(image, head)
        tags = {t: v for t, v in dyn}
        syms = elf._dynsym_entries(image, head)
        hash_vaddr = tags[elf.DT_HASH]
        raw = elf._at_vaddr(image, head, hash_vaddr, 8)
        nbucket, nchain = struct.unpack_from("<II", raw, 0)
        check(nchain == len(syms),
              f"{what}: nchain {nchain} is the .dynsym entry count "
              f"{len(syms)}", nchain)
        need = (2 + nbucket + nchain) * 4
        check(hash_vaddr + need <= dyn_phdr[3],
              f"{what}: the hash table is (2 + nbucket + nchain) words "
              f"({need} bytes: buckets plus nchain chain entries INCLUDING "
              f"chain[0]), so it ends by {dyn_phdr[3]:#x} (PT_DYNAMIC) and "
              f"never reads into .dynamic as a chain link",
              f"hash {hash_vaddr:#x} + {need:#x} = {hash_vaddr + need:#x}")
        chain_vaddr = hash_vaddr + 8 + 4 * nbucket
        buckets = struct.unpack_from(
            f"<{nbucket}I",
            elf._at_vaddr(image, head, hash_vaddr + 8, 4 * nbucket), 0)
        chain = struct.unpack(
            f"<{nchain}I",
            elf._at_vaddr(image, head, chain_vaddr, 4 * nchain))
        check(nchain >= 1 and chain[0] == 0,
              f"{what}: chain[0] is the STN_UNDEF slot and is 0",
              chain[0] if chain else None)
        strings = elf._at_vaddr(image, head, tags[elf.DT_STRTAB],
                                tags[elf.DT_STRSZ])
        syms_iter = [(i, elf._st_name(strings, st_name))
                     for i, (st_name, _inf, _sh, _val) in enumerate(syms)
                     if i]
        for i, name in syms_iter:
            symidx = buckets[elf._elf_hash(name) % nbucket]
            seen = set()
            found = False
            while symidx != 0 and symidx not in seen and symidx < nchain:
                seen.add(symidx)
                if elf._st_name(strings, syms[symidx][0]) == name:
                    found = True
                    break
                symidx = chain[symidx]
            check(found,
                  f"{what}: the loader's walk (hash -> bucket -> "
                  f"l_chain[symidx]) finds symbol {i} {name!r}",
                  f"bucket {buckets[elf._elf_hash(name) % nbucket]}, "
                  f"walk {sorted(seen)}, chain {list(chain)}")


def test_init_array_entries_carry_relative_relocations():
    """Every `.init_array` slot in an ET_DYN has an R_X86_64_RELATIVE reloc.

    The loader calls the pointers in `.init_array` while it brings the
    object up (glibc `elf/dl-init.c` `call_init`, musl `call_init` in
    `dynlink.c`), at an address it chose under ASLR — it adds the load
    bias (`l_addr`) to the ARRAY's address named by `DT_INIT_ARRAY`, and
    to each stored function pointer only through an `R_X86_64_RELATIVE`
    relocation (`*slot = l_addr + r_addend`), which is what `ld` emits
    for every `.init_array` entry of a shared object. The writer used to
    store the link-time (0x400000-based) addresses with no relocation at
    all — its comment said the loader "will not touch" them — so on a
    real Linux loader the call went to the unrelocated link-time
    address: into the executable's own mapping, or to nothing, before
    `main` ran. That is the ELF counterpart of the Mach-O
    `__init_offsets` section, whose 32-bit image-relative offsets exist
    for exactly this reason (dyld adds the slide to them).

    The stored word stays the link-time address (it is the relocation's
    addend, and `test_formal_x86_64_dylib.py` pins that agreement); what
    was missing is the relocation that tells the loader to add its bias
    to it. The GLOB_DAT entries keep their places first in `.rela.dyn`
    (the GOT cases above read them in order), and an image with no
    initializers carries neither the array nor a RELATIVE entry, so
    every shape built before this pin existed is unchanged.
    """
    # R_X86_64_RELATIVE (x86-64 ABI relocation type 8, symbol index 0).
    r_relative = 8
    entry = elf.DYLIB_BASE + 0x1000
    addrs = [entry, entry + 0x40]
    image = elf.build_elf_dylib(
        _KERNEL_CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"],
        deps=[RUNTIME], runpaths=[CAS_DIR], mod_init_addrs=addrs)
    head = elf._read_header(image)
    dyn = elf._dyn_entries(image, head)
    tags = {t: v for t, v in dyn}
    arr = tags.get(elf.DT_INIT_ARRAY)
    asize = tags.get(elf.DT_INIT_ARRAYSZ)
    check(arr is not None and asize == 8 * len(addrs),
          f"DT_INIT_ARRAY/DT_INIT_ARRAYSZ name an array of "
          f"{len(addrs)} initializer(s)",
          (arr, asize))
    if arr is not None:
        words = struct.unpack(
            f"<{len(addrs)}Q",
            elf._at_vaddr(image, head, arr, 8 * len(addrs)))
        check(list(words) == addrs,
              "the stored .init_array words are the link-time addresses "
              "of the initializers (the RELATIVE addends)",
              [hex(w) for w in words])
        rela = elf._at_vaddr(image, head, tags[elf.DT_RELA],
                             tags[elf.DT_RELASZ])
        entries = [struct.unpack_from("<QQq", rela, i * elf._RELASZ)
                   for i in range(len(rela) // elf._RELASZ)]
        relatives = [(off, info, add) for off, info, add in entries
                     if info & 0xFFFFFFFF == r_relative]
        check(len(relatives) == len(addrs),
              f".rela.dyn carries one R_X86_64_RELATIVE per "
              f".init_array entry ({len(relatives)} of {len(addrs)}), "
              f"which is the only mechanism by which the loader adds "
              f"its load bias to a stored initializer address",
              [(hex(o), hex(i), hex(a)) for o, i, a in entries])
        for i, want in enumerate(addrs):
            slot = arr + i * 8
            hits = [(info, add) for off, info, add in entries
                    if off == slot]
            check(len(hits) == 1
                  and hits[0][0] >> 32 == 0
                  and hits[0][0] & 0xFFFFFFFF == r_relative
                  and hits[0][1] == want,
                  f".init_array[{i}] at {slot:#x} carries one "
                  f"R_X86_64_RELATIVE (symbol 0) whose addend is the "
                  f"stored link-time address {want:#x}, so "
                  f"l_addr + addend is the function's runtime address",
                  hits)
        glob = [e for e in entries
                if e[1] & 0xFFFFFFFF == elf.R_X86_64_GLOB_DAT]
        check(len(glob) == 1,
              "the extern's GLOB_DAT relocation is still present, "
              "once, alongside the RELATIVE entries",
              [(hex(o), hex(i)) for o, i, _a in entries])

    plain = elf.build_elf_dylib(
        _KERNEL_CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"],
        deps=[RUNTIME], runpaths=[CAS_DIR])
    phead = elf._read_header(plain)
    pdyn = elf._dyn_entries(plain, phead)
    ptags = {t: v for t, v in pdyn}
    check(elf.DT_INIT_ARRAY not in ptags,
          "an image with no initializers carries no DT_INIT_ARRAY")
    prela = elf._at_vaddr(plain, phead, ptags[elf.DT_RELA],
                          ptags[elf.DT_RELASZ])
    pentries = [struct.unpack_from("<QQq", prela, i * elf._RELASZ)
                for i in range(len(prela) // elf._RELASZ)]
    check(all(info & 0xFFFFFFFF != r_relative
              for _off, info, _add in pentries),
          "an image with no initializers carries no R_X86_64_RELATIVE "
          "entry, so its .rela.dyn is unchanged",
          [(hex(o), hex(i)) for o, i, _a in pentries])


def test_exported_symbol_values_receive_the_load_bias():
    """An ET_DYN export's `st_shndx` must let the loader add its load bias.

    The `.dynsym` entry of a shared object's exported function carries the
    link-time virtual address in `st_value`, and the loader turns it into a
    runtime address as `l_addr + st_value`. It skips `l_addr` for a symbol
    whose `st_shndx` is `SHN_ABS`: glibc's `SYMBOL_ADDRESS`
    (`sysdeps/generic/ldsodefs.h`) is

        ((ref)->st_shndx == SHN_ABS ? 0 : map->l_addr) + (ref)->st_value

    so marking an export `SHN_ABS` (what the writer used to do, because it
    emits no section headers) hands every caller — a GLOB_DAT relocation in
    an importing image, or `dlsym` — the unrelocated 0x400000-based address
    instead of the DSO's actual mapping. Under ASLR that address is not
    mapped. The emitter needs an ordinary nonzero section index (the one
    `.text` would have) for a defined symbol, not `SHN_ABS`, which has the
    opposite meaning.
    """
    shn_abs = 0xFFF1
    bias = 0x7F1234000000
    entry = elf.DYLIB_BASE + 0x1000
    images = [(what, image) for what, image in _kernel_images()
              if what.startswith("ET_DYN")]
    images.append(("ET_DYN with several exports", elf.build_elf_dylib(
        _KERNEL_CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry},
                 {"symbol": "mojo_second", "entry": entry + 0x40}],
        soname="libmodule.so", external_syms=["mojo_strlen"],
        deps=[RUNTIME], runpaths=[CAS_DIR])))
    for what, image in images:
        head = elf._read_header(image)
        dyn = elf._dyn_entries(image, head)
        strings = elf._at_vaddr(image, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
                                elf.dyn_tag(dyn, elf.DT_STRSZ))
        exports = [
            (elf._st_name(strings, st_name), shndx, value)
            for st_name, _info, shndx, value in elf._dynsym_entries(image, head)
            if shndx != elf._STN_UNDEF
        ]
        check(bool(exports),
              f"{what}: the .dynsym carries a defined export to check",
              exports)
        for name, shndx, value in exports:
            check(shndx not in (elf._STN_UNDEF, shn_abs),
                  f"{what}: export {name!r} has st_shndx {shndx:#x}, neither "
                  f"SHN_UNDEF nor SHN_ABS, so the loader adds l_addr to its "
                  f"st_value {value:#x} instead of using it as an absolute "
                  f"address", hex(shndx))
            resolved = value + (0 if shndx == shn_abs else bias)
            check(resolved == bias + value and resolved != value,
                  f"{what}: export {name!r} resolves through the loader's own "
                  f"SYMBOL_ADDRESS rule to l_addr + st_value at a nonzero "
                  f"load bias ({bias + value:#x})", hex(resolved))


def test_dynstr_starts_with_the_empty_string():
    """Every dynamic image's `.dynstr` begins with the gABI's leading NUL.

    The ELF gABI defines byte 0 of a string table as the NUL terminator of the
    empty string, which is what `STN_UNDEF` (`st_name == 0`) addresses. The
    writer started its buffer empty, so the first real name sat at offset 0:
    symbol 0's name read back as that first symbol instead of `""`, and a
    `st_name` of 0 did not mean "the empty string". Read back from the FILE:
    the first byte is NUL, `_st_name(strings, 0)` is `""`, symbol 0's `st_name`
    is 0, every referenced name (`DT_NEEDED`, `DT_RUNPATH`, `DT_SONAME`, and
    every nonzero `.dynsym` `st_name`) lives at a nonzero offset holding a
    nonempty NUL-terminated string, and the first real name starts at offset 1.
    """
    for what, image in _kernel_images():
        head = elf._read_header(image)
        if not any(p[0] == elf.PT_DYNAMIC
                   for p in elf._program_headers(image, head)):
            continue  # a static executable carries no PT_DYNAMIC / .dynstr
        dyn = elf._dyn_entries(image, head)
        strings = elf._at_vaddr(image, head, elf.dyn_tag(dyn, elf.DT_STRTAB),
                                elf.dyn_tag(dyn, elf.DT_STRSZ))
        syms = elf._dynsym_entries(image, head)
        check(strings[:1] == b"\0",
              f"{what}: .dynstr begins with the gABI's leading NUL (the "
              f"empty string at offset 0)", repr(strings[:1]))
        check(elf._st_name(strings, 0) == "",
              f"{what}: string offset 0 names the empty string, not the first "
              f"real symbol", repr(elf._st_name(strings, 0)))
        check(bool(syms) and syms[0][0] == 0,
              f"{what}: STN_UNDEF (symbol 0) has st_name 0, the offset whose "
              f"entry is the empty string",
              repr(syms[0] if syms else None))
        real_named = all(st_name != 0
                         for st_name, _info, _shndx, _value in syms[1:])
        check(real_named,
              f"{what}: every real .dynsym symbol (index > 0) has a nonzero "
              f"st_name, so it cannot alias the empty string at offset 0",
              repr([s[0] for s in syms[1:]]))

        refs = [v for t, v in dyn
                if t in (elf.DT_NEEDED, elf.DT_RUNPATH, elf.DT_SONAME)]
        refs += [st_name for st_name, _info, _shndx, _value in syms[1:]]
        bad = []
        for off in refs:
            if not (0 < off < len(strings)):
                bad.append((off, "out of range"))
                continue
            try:
                name = elf._st_name(strings, off)
            except ValueError as e:
                bad.append((off, str(e)))
                continue
            if not name or strings.find(b"\0", off) < 0:
                bad.append((off, repr(name)))
        check(bool(refs) and not bad,
              f"{what}: every DT_NEEDED/DT_RUNPATH/DT_SONAME value and every "
              f".dynsym st_name is a nonzero offset to a nonempty "
              f"NUL-terminated string", repr(bad))
        check(min(refs) == 1 and elf._st_name(strings, 1) != "",
              f"{what}: the first real name begins at offset 1 (symbol 0's "
              f"leading NUL occupies offset 0)",
              f"min {min(refs) if refs else None}, strings[1:] "
              f"{strings[1:24]!r}")


def test_no_load_segment_is_writable_and_executable():
    """No PT_LOAD is both writable and executable (W^X), and the dynamic
    tables are in a writable, non-executable segment.

    The writer used to put `.dynamic`, `.got`, `.init_array` and `.rela.dyn`
    in the SAME PT_LOAD as the code, so every dynamic image carried a
    RWE LOAD. A private file mapping that requests both PROT_WRITE and
    PROT_EXEC is refused at exec/mmap time by a W^X / SELinux
    `default_noexec` policy -- `security/selinux/hooks.c::file_map_prot_check`
    requires PROCESS__EXECMEM for exactly `(prot & PROT_EXEC) && (!shared &&
    (prot & PROT_WRITE))` -- before the entry point runs, and GNU ld splits
    code (RX) from dynamic data (RW) for this reason. The RX segment must
    contain the headers and code but never PF_W; a dynamic image's PT_DYNAMIC
    must be inside a PT_LOAD with PF_W and no PF_X (the loader writes
    .dynamic pointers, GLOB_DAT slots and RELATIVE .init_array slots there).

    Read back from the FILE for every image shape the backend emits.
    """
    from formal.model import GlobalDataImage
    gimg = GlobalDataImage(blob=b"\x00" * 64, fixups=[],
                           init_flag_offset=0)
    shapes = list(_kernel_images()) + [
        ("ET_EXEC static with globals", elf.build_elf(
            _KERNEL_CODE, globals_image=gimg)),
    ]
    for what, image in shapes:
        head = elf._read_header(image)
        phdrs = elf._program_headers(image, head)
        loads = [p for p in phdrs if p[0] == elf.PT_LOAD]
        rwx = [(hex(p[3]), hex(p[1])) for p in loads
               if (p[1] & elf.PF_W) and (p[1] & elf.PF_X)]
        check(not rwx,
              f"{what}: no PT_LOAD is both writable and executable (W^X); "
              f"a RWX private file mapping is refused by a default_noexec "
              f"policy protected by PROCESS__EXECMEM", rwx)
        (e_entry,) = struct.unpack_from("<Q", image, 24)
        entry_loads = [p for p in loads
                       if p[3] <= e_entry < p[3] + p[4]]
        check(any((p[1] & elf.PF_X) and not (p[1] & elf.PF_W)
                  for p in entry_loads),
              f"{what}: e_entry {e_entry:#x} is inside an executable, "
              f"NON-writable PT_LOAD",
              [(hex(p[3]), hex(p[1])) for p in entry_loads])
        dyn = [p for p in phdrs if p[0] == elf.PT_DYNAMIC]
        for _pt, _pf, _do, d_vaddr, d_filesz, _dm in dyn:
            holders = [p for p in loads
                       if p[3] <= d_vaddr
                       and d_vaddr + d_filesz <= p[3] + p[4]]
            check(any((p[1] & elf.PF_W) and not (p[1] & elf.PF_X)
                      for p in holders),
                  f"{what}: PT_DYNAMIC at {d_vaddr:#x} is inside a "
                  f"writable, non-executable PT_LOAD (the loader adjusts "
                  f"dynamic entries there)",
                  [(hex(p[3]), hex(p[1])) for p in holders])


def test_every_image_declares_a_non_executable_stack():
    """Every emitted image carries PT_GNU_STACK asking for a NON-EXEC stack.

    Linux's loader reads PT_GNU_STACK's PF_X bit to decide whether the
    process stack should be executable. An image with NO PT_GNU_STACK is
    treated as an old binary that requires an executable stack: the kernel
    maps the stack VM_EXEC, and on x86 it also sets READ_IMPLIES_EXEC (every
    later mmap becomes executable unless it says otherwise). Hardened
    systems enforce that request and deny exec of such a binary (SELinux's
    execstack/execmod policy, W^X loaders), and `readelf -l` flags every
    image as requiring an executable stack. GNU ld emits the header for
    every executable and shared object; this writer omitted it, so all its
    images carried the request by accident.

    The ABI header is one zero-sized program header: p_flags RW (no PF_X),
    no file bytes, p_align 16. Read back from the FILE for every image
    shape the backend emits.
    """
    pt_gnu_stack = 0x6474E551
    for what, image in _kernel_images():
        head = elf._read_header(image)
        stacks = [p for p in elf._program_headers(image, head)
                  if p[0] == pt_gnu_stack]
        check(len(stacks) == 1,
              f"{what}: the image carries exactly one PT_GNU_STACK header "
              f"({len(stacks)} found); without it Linux asks for an "
              f"executable stack", [(hex(p[0]), hex(p[1])) for p in
                                    elf._program_headers(image, head)])
        for p_type, p_flags, p_offset, p_vaddr, p_filesz, p_memsz in stacks:
            check((p_flags & elf.PF_X) == 0 and (p_flags & elf.PF_R)
                  and (p_flags & elf.PF_W),
                  f"{what}: PT_GNU_STACK is readable and writable but NOT "
                  f"executable (PF_R|PF_W, no PF_X), so the kernel gives the "
                  f"process a non-executable stack", hex(p_flags))
            check(p_offset == 0 and p_vaddr == 0
                  and p_filesz == 0 and p_memsz == 0,
                  f"{what}: PT_GNU_STACK is a zero-sized marker (offset "
                  f"{p_offset:#x}, vaddr {p_vaddr:#x}, filesz {p_filesz:#x}, "
                  f"memsz {p_memsz:#x})",
                  (p_offset, p_vaddr, p_filesz, p_memsz))


def test_dynamic_tables_are_naturally_aligned():
    """Every dynamic table starts at its ELF ABI alignment.

    The ELF64 ABI gives each table a natural alignment: `.dynsym` entries are
    Elf64_Sym (8-byte fields, alignment 8), `.hash` is a table of 32-bit words
    (alignment 4), `.dynamic` entries are Elf64_Dyn (alignment 8), `.got`,
    `.init_array` and `.rela.dyn` entries are 8-byte words (alignment 8).
    The writer laid every section out back-to-back at whatever offset the
    previous section's byte length happened to leave, so `.dynsym`, `.hash`,
    `.dynamic`, `.got` and `.rela.dyn` were misaligned on some images (for
    the shapes below: offsets like 0x561 and 0x5f1, odd alignment classes).
    A loader on an architecture that faults on unaligned accesses refuses to
    start such an image, and on x86-64 the misalignment still makes every
    table address disagree with its ABI. Each table is now placed at an
    aligned offset with zero-filled padding between sections, read back from
    the produced FILE.
    """
    from formal.model import GlobalDataImage
    entry = elf.DYLIB_BASE + 0x1000
    images = [(w, i) for w, i in _kernel_images()
              if any(p[0] == elf.PT_DYNAMIC
                     for p in elf._program_headers(i, elf._read_header(i)))]
    gimg = GlobalDataImage(blob=b"\x00" * 64, fixups=[],
                           init_flag_offset=0)
    images.append(("ET_DYN with init_array", elf.build_elf_dylib(
        _KERNEL_CODE, base_addr=elf.DYLIB_BASE,
        exports=[{"symbol": "mojo_api", "entry": entry}],
        soname="libmodule.so", external_syms=["mojo_strlen"],
        deps=[RUNTIME], runpaths=[CAS_DIR],
        mod_init_addrs=[entry, entry + 0x40], globals_image=gimg)))
    for what, image in images:
        head = elf._read_header(image)
        phdrs = elf._program_headers(image, head)
        dyn_phdr = next(p for p in phdrs if p[0] == elf.PT_DYNAMIC)
        dyn = elf._dyn_entries(image, head)
        tags = {t: v for t, v in dyn}
        check(dyn_phdr[3] % 8 == 0 and dyn_phdr[2] % 8 == 0,
              f"{what}: PT_DYNAMIC's p_vaddr ({dyn_phdr[3]:#x}) and p_offset "
              f"({dyn_phdr[2]:#x}) are 8-byte aligned, the alignment of "
              f"Elf64_Dyn", (dyn_phdr[2] % 8, dyn_phdr[3] % 8))
        check(tags[elf.DT_SYMTAB] % 8 == 0,
              f"{what}: DT_SYMTAB ({tags[elf.DT_SYMTAB]:#x}) is 8-byte "
              f"aligned, so every Elf64_Sym entry starts aligned",
              tags[elf.DT_SYMTAB] % 8)
        check(tags[elf.DT_HASH] % 4 == 0,
              f"{what}: DT_HASH ({tags[elf.DT_HASH]:#x}) is 4-byte aligned, "
              f"the alignment of its 32-bit words", tags[elf.DT_HASH] % 4)
        if elf.DT_RELA in tags:
            check(tags[elf.DT_RELA] % 8 == 0,
                  f"{what}: DT_RELA ({tags[elf.DT_RELA]:#x}) is 8-byte "
                  f"aligned, the alignment of Elf64_Rela",
                  tags[elf.DT_RELA] % 8)
            rela = elf._at_vaddr(image, head, tags[elf.DT_RELA],
                                 tags[elf.DT_RELASZ])
            bad = []
            for i in range(len(rela) // elf._RELASZ):
                off, info, addend = struct.unpack_from(
                    "<QQq", rela, i * elf._RELASZ)
                if off % 8 != 0:
                    bad.append((hex(off), info & 0xFFFFFFFF, addend))
            check(not bad,
                  f"{what}: every relocation target r_offset is an 8-byte "
                  f"aligned slot in .got/.init_array", repr(bad))
        if elf.DT_INIT_ARRAY in tags:
            check(tags[elf.DT_INIT_ARRAY] % 8 == 0
                  and tags[elf.DT_INIT_ARRAYSZ] % 8 == 0,
                  f"{what}: DT_INIT_ARRAY ({tags[elf.DT_INIT_ARRAY]:#x}) and "
                  f"its size are 8-byte aligned",
                  (tags[elf.DT_INIT_ARRAY] % 8,
                   tags[elf.DT_INIT_ARRAYSZ] % 8))


def main():
    for case in (test_executable_with_runtime_extern,
                 test_shared_object_with_runtime_extern,
                 test_shared_object_several_deps_keep_order,
                 test_explicit_libc_dep_is_not_duplicated,
                 test_no_externs_still_writes_the_deps,
                 test_executable_no_externs_still_writes_the_deps,
                 test_executable_no_deps_no_externs_has_no_needed,
                 test_executable_runpath_roundtrip,
                 test_shared_object_runpath_roundtrip,
                 test_no_runpaths_reads_back_empty,
                 test_duplicate_runpath_dirs_collapse,
                 test_runpath_is_one_colon_separated_dynamic_entry,
                 test_got_addrs_agree_when_runpaths_present,
                 test_executable_dynamic_carries_interp,
                 test_static_executable_and_shared_object_have_no_interp,
                 test_got_addrs_agree_when_interp_present,
                 test_got_slots_agree_for_a_shared_object_with_unsorted_externs,
                 test_load_segments_are_congruent,
                 test_every_image_is_one_the_kernel_will_load,
                 test_dynamic_table_has_loader_required_entries,
                 test_empty_relocation_table_is_not_advertised,
                 test_hash_table_uses_the_loader_chain_layout,
                 test_init_array_entries_carry_relative_relocations,
                 test_exported_symbol_values_receive_the_load_bias,
                 test_dynstr_starts_with_the_empty_string,
                 test_dynamic_tables_are_naturally_aligned,
                 test_no_load_segment_is_writable_and_executable,
                 test_every_image_declares_a_non_executable_stack):
        try:
            case()
        except Exception:
            check(False, f'{case.__name__} raised', traceback.format_exc())
    failed = [w for ok, w in RESULTS if not ok]
    passed = len(RESULTS) - len(failed)
    print(f"{passed}/{len(RESULTS)} checks passed", flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
