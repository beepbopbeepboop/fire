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
`build_elf`/`build_elf_dylib` now take `runpaths` and write one `DT_RUNPATH`
per directory, read back here with `elf.dt_runpath_names`, and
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
"""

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
                             "as DT_RUNPATH entries, in order",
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
    head = elf._read_header(image)
    dyn = elf._dyn_entries(image, head)
    rela = elf._at_vaddr(image, head, elf.dyn_tag(dyn, elf.DT_RELA),
                         elf.dyn_tag(dyn, elf.DT_RELASZ))
    offsets = [struct.unpack_from("<Q", rela, i * elf._RELASZ)[0]
               for i in range(len(syms))]
    check(offsets == [got[s] for s in syms],
          "the .rela.dyn r_offsets in the image are the GOT slots "
          "compute_got_addrs computed for a dynamic executable (PT_INTERP "
          "bytes included in both layouts)",
          f'image {offsets!r}, compute_got_addrs {[got[s] for s in syms]!r}')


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
    head = elf._read_header(image)
    dyn = elf._dyn_entries(image, head)
    rela = elf._at_vaddr(image, head, elf.dyn_tag(dyn, elf.DT_RELA),
                         elf.dyn_tag(dyn, elf.DT_RELASZ))
    offsets = [struct.unpack_from("<Q", rela, i * elf._RELASZ)[0]
               for i in range(len(syms))]
    check(offsets == [got[s] for s in syms],
          "the .rela.dyn r_offsets in the image are the GOT slots "
          "compute_got_addrs(runpaths=...) computed, so the patched call "
          "sites branch through the slots the loader fills",
          f'image {offsets!r}, compute_got_addrs {[got[s] for s in syms]!r}')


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
    from formal.model import GlobalDataImage
    code = b"\x90" * 16 + b"\xc3"
    gimg = GlobalDataImage(blob=b"\x00" * 64, fixups=[],
                           init_flag_offset=0)
    entry = elf.DYLIB_BASE + 0x1000
    shapes = [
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
    page = 0x1000
    for what, image in shapes:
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
                 test_got_addrs_agree_when_runpaths_present,
                 test_executable_dynamic_carries_interp,
                 test_static_executable_and_shared_object_have_no_interp,
                 test_got_addrs_agree_when_interp_present,
                 test_load_segments_are_congruent):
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
