#!/usr/bin/env python3
"""ELF64 builders for Linux (x86-64): an executable and a shared object.

Ported from /Users/mrs/net/chatgpt/claude/formal/compiler/elf.py, the toy
formal compiler's x86-64 output format, with the two things that were
hard-coded for macOS turned into parameters:

- the shared library the extern symbols bind to (`libSystem.B.dylib` there,
  `libc.so.6` here), and
- the base address (0x400000, the conventional ET_EXEC text base on Linux).

The extern mechanism is the ELF counterpart of the Mach-O stubs: the image
carries a `.got` of 8-byte slots and one R_X86_64_GLOB_DAT relocation per
symbol, and the codegen's call sites are `call [rip+disp32]` through those
slots (`Assembler.emit_extern_call_got` / `resolve_extern`). The dynamic
loader fills each slot at process startup, so no trampoline code is needed —
which is why the ELF image has no equivalent of __TEXT,__stubs. It is also why
a MODULE's exported symbol needs no `.plt` either: `call [rip+disp32]` through
a `GLOB_DAT` slot resolves a FUNCTION symbol exactly as it resolves `printf`,
so the per-symbol work an ELF dylib shares with this executable is the whole of
the extern machinery and not a second analysis of it.

Layout. The FIRST (RX) PT_LOAD starts at file offset 0 and at
`vaddr - text_file_offset` (a page boundary), so it maps the ELF header, the
program headers, the code and the read-only dynamic tables, and the code at
file offset `text_file_offset` lands at `vaddr`. Both numbers are page
multiples, which is the congruence a loadable segment must have (Linux's
`elf_map` derives its mmap offset from the pair and refuses a
non-page-multiple), and `AT_PHDR` — `load_bias + e_phoff` — points inside it.
A dynamic image's writable tables (`.dynamic`, `.got`, `.init_array`,
`.rela.dyn`) live in a separate RW PT_LOAD so no mapping is ever both
writable and executable (W^X: a private RWX file mapping is refused by a
`default_noexec`/SELinux policy before the entry point runs):

    ET_EXEC   RX: .text | [.interp] | .dynstr | .dynsym
              RW: .dynamic | .got | .rela.dyn        (dynamic images)
              RW: [.globals]                          (separate mapping)
    ET_DYN    RX: .text | .dynstr | .dynsym | .hash
              RW: .dynamic | .got | .rela.dyn
              RW: [.globals]

The `[.interp]` is present exactly when the executable is dynamic: it is the
`PT_INTERP` string naming the loader, and without it the kernel reads the
image as static, maps the segments and jumps straight to the entry with
every GOT slot still zero — `DT_NEEDED`, `DT_RUNPATH` and the relocations
are instructions to a loader that never runs. A shared object never carries
one: the loader maps it as a dependency, it does not execute it.

`.rela.dyn` sits BEFORE `.globals`, and `.globals` is last. The RX, RW and
globals PT_LOADs tile the file body without a gap, so the loader can read the
relocations through the RW segment: with the relocations after the globals,
the first PT_LOAD (sized as "everything but the globals") covered the globals'
bytes and left the relocation table outside every segment, and the file's tail
held non-zero bytes (`test_formal_x86_64_dylib.py`'s tail check, measured
2026-11-11). The globals' own PT_LOAD maps a page-aligned file offset at the
page-aligned `GLOBALS_VM`, with zero padding between `.rela.dyn` and the blob.

A dynamic image carries a PT_DYNAMIC program header. The shared object adds
`.hash` (a 2-bucket `DT_HASH` chain), the exported
`STB_GLOBAL`/`STT_FUNC` entries its `.dynsym` needs to be found by name, and a
`DT_SONAME` carrying its own install name — the three things an `ET_EXEC` does
not have, and the three this file's `build_elf_dylib` writes.
"""

import struct
from typing import Optional


ELF_MAGIC = b"\x7fELF"
ELFCLASS64 = 2
ELFDATA2LSB = 1
ET_EXEC = 2
ET_DYN = 3
EM_X86_64 = 0x3E
PT_LOAD = 1
PT_DYNAMIC = 2
PT_INTERP = 3
# GNU_STACK (PT_GNU_STACK, the Linux/AArch64/x86-64 GNU extension): the header
# that tells the kernel whether the process stack may be executed. An image
# WITHOUT it is treated as a legacy binary that requires an EXECUTABLE stack:
# the kernel maps the stack VM_EXEC, and on x86 sets READ_IMPLIES_EXEC so every
# later mmap is executable too. GNU ld emits a PT_GNU_STACK with PF_R|PF_W and
# no PF_X for every executable and shared object; this writer emits the same
# zero-sized marker for every image (see `_layout` / `_assemble`).
PT_GNU_STACK = 0x6474E551
PF_X = 1
PF_W = 2
PF_R = 4
DT_NULL = 0
DT_NEEDED = 1
DT_HASH = 4
DT_STRTAB = 5
DT_SYMTAB = 6
DT_RELA = 7
DT_RELASZ = 8
DT_RELAENT = 9
DT_STRSZ = 10
DT_SYMENT = 11
DT_SONAME = 14
DT_RPATH = 15
DT_INIT_ARRAY = 25
DT_INIT_ARRAYSZ = 27
DT_RUNPATH = 29
DT_GNU_HASH = 0x6FFFFEF5
STB_GLOBAL = 1
STB_WEAK = 2
STT_NOTYPE = 0
STT_FUNC = 2
STT_OBJECT = 1
R_X86_64_GLOB_DAT = 6
R_X86_64_RELATIVE = 8


# Default virtual address of .text. Fixed rather than derived from the image
# so `compute_got_addrs` (called before the image exists, to patch call sites)
# and `build_elf` (called with the finished code) agree by construction.
DEFAULT_BASE = 0x400000

# The C library the extern symbols resolve against. macOS has everything in
# libSystem; on Linux the symbols formal needs (exit, printf) live in libc.
DEFAULT_LIBC = "libc.so.6"
# …and the C functions of doubles in a library of their own.
LIBM = "libm.so.6"

# The dynamic loader a dynamic executable names in its PT_INTERP: the glibc
# x86-64 loader, at the path every glibc system provides. Naming it is what
# makes the kernel hand the image to ld.so at exec time (DT_NEEDED,
# DT_RUNPATH, the GOT relocations and the library initializers are all
# ld.so's work); without a PT_INTERP the kernel treats the image as static
# and none of that happens. This emitter is x86-64/glibc only — the same
# fact `DEFAULT_LIBC` above already encodes.
DEFAULT_INTERP = "/lib64/ld-linux-x86-64.so.2"

# Where the module-global `.globals` section is MAPPED, for the same reason
# `macho_linker.GLOBALS_VM` is fixed rather than derived: __TEXT's size is a
# function of the code, and every access to a slot needs this address BEFORE the
# code is emitted, so deriving one from the other makes each depend on the other.
# A fixed base 4 MB past the code leaves every RIP-relative displacement (whose
# range is ±2 GB) comfortably inside, and it is a constant both the codegen and
# this builder read — so the address a backend computes and the one this
# segment declares are the same number rather than two that have to agree.
GLOBALS_VM = DEFAULT_BASE + 0x400000

# The `__DATA`-equivalent program header an image with module-global slots
# carries. `PT_LOAD` is 56 bytes and its flags are the PF_W bit, which the
# code segment does not have: a slot is WRITTEN by a `global NAME` store, and a
# read-only mapping faults on the first one.
GLOBALS_PF = PF_R | PF_W

# sizeofcmds equivalent. The program-header COUNT is not a constant here:
# `_layout` derives it from the same facts that decide which headers
# `_assemble` writes (the RX code PT_LOAD always; an RW data PT_LOAD for a
# dynamic image, a globals PT_LOAD, a PT_INTERP, a PT_DYNAMIC and a
# PT_GNU_STACK when their feature is present), because
# `text_file_offset` — where the code starts in the file — is computed from
# the count, and a count that disagrees with the headers actually written
# puts the code at a different file offset than the segment declares.
_PHDR_SIZE = 56
_EHDR_SIZE = 64
# The `.dynamic` array's SIZE is not written down here: `_dynamic_tags` is the
# list of tags, `_layout` sizes the array from that list and `_dynamic_for`
# fills the values into the same list. A constant next to a list is an array one
# entry short the first time the list grows, and the loader reads past the end
# of it — which is what a shared object's own DT_SONAME and DT_HASH were, two
# entries that no count of "7 + one per dependency" mentioned.
_SYMSZ = 24
_RELASZ = 24
_GOTSLOT = 8
# A DT_HASH table is `nbucket` + `nchain` words followed by `nbucket` bucket
# heads and `nchain` chain links — the classic SysV hash the dynamic loader
# still accepts. Two buckets is what `ld -shared` emits for a library this
# size, and the loader does not care: it walks the chain from the slot the hash
# picks and stops at a zero, so the only requirement is that every symbol index
# appears in exactly one chain. (`DT_GNU_HASH` would be smaller and is what a
# modern link prefers, but it is a different table to get right and this
# emitter has one consumer — the loader — not a performance question.)
_HASH_WORD = 4
_HASH_BUCKETS = 2
_STN_UNDEF = 0
# An EXPORTED symbol's `st_shndx`. This emitter writes no section headers
# (`e_shoff` is 0, as it is for the executable here), so a defined symbol cannot
# point at a section that actually exists — but it MUST NOT use `SHN_ABS`
# (0xFFF1) either. `SHN_ABS` means the symbol's `st_value` is an absolute
# address that is NOT moved by the load bias: glibc's `SYMBOL_ADDRESS` in
# `sysdeps/generic/ldsodefs.h` is
#
#     ((ref)->st_shndx == SHN_ABS ? 0 : map->l_addr) + (ref)->st_value
#
# so a link-time (0x400000-based) pointer stored in an `ET_DYN` export under
# `SHN_ABS` is handed to a relocation or `dlsym` caller unrelocated — the
# address of the DSO's mapping before ASLR, which is unmapped, rather than
# `l_addr + st_value`. The loaders only ask whether `st_shndx` is `SHN_UNDEF`
# (0, not defined here) and whether it is `SHN_ABS` (do not bias); every
# ordinary nonzero index takes the `l_addr + st_value` path, and no loader
# consults the section table (there is none) while resolving a dynamic symbol.
# One is the index `.text` would have, the same value a stripped object keeps.
_SHNDX_DEFINED = 1
# One function pointer in `.init_array`. The array is a list of them and nothing
# else, so its size is a count times this — and a constant rather than a
# literal `8` at each site, because `_layout` sizes the array from it and
# `_dynamic_for` reports it as `DT_INIT_ARRAYSZ` and those two have to be the
# same number for a loader to call the right number of initializers.
_PTRSZ = 8
# The granularity at which a PT_LOAD's file offset and virtual address must
# AGREE, and the `p_align` every PT_LOAD here names. The ELF spec requires
# `p_vaddr ≡ p_offset (mod p_align)` for a loadable segment, and the Linux
# loader enforces it in the only way that matters: `elf_map` derives the mmap
# offset as `p_offset - (p_vaddr mod page)` and hands it to `vm_mmap`, which
# refuses an unaligned offset. Both are page multiples here, so the two are
# congruent by construction rather than by the caller's care.
_PAGE_SIZE = 0x1000


def _align(n: int, alignment: int) -> int:
    """`n` rounded UP to the next multiple of `alignment` (a power of two)."""
    return (n + alignment - 1) // alignment * alignment


def _page_align(n: int) -> int:
    """`n` rounded UP to the next `_PAGE_SIZE` multiple."""
    return _align(n, _PAGE_SIZE)


def _ident() -> bytes:
    """The 16-byte e_ident: magic, class, endianness, version, OS ABI, ABI
    version, pad — then the 5 bytes of padding EI_NIDENT leaves."""
    return struct.pack(
        "<4sBBBBBBB5x",
        ELF_MAGIC,
        ELFCLASS64,
        ELFDATA2LSB,
        1,          # EI_VERSION
        0,          # EI_OSABI: ELFOSABI_NONE / System V
        0,          # EI_ABIVERSION
        0,          # EI_PAD
        0,          # padding
    )


def _sym_name_offsets(names: list[str]) -> tuple[bytes, dict[str, int]]:
    """The `.dynstr` bytes for `names` and each name's offset into them.

    The buffer starts with the mandatory leading NUL: the ELF gABI makes byte
    0 of a string table the NUL terminator of the empty string, which is the
    entry `STN_UNDEF` (`st_name == 0`) addresses. Starting empty put the first
    real name at offset 0, so symbol 0's name read as that first symbol and an
    offset-0 string was not the empty string. Every real name therefore lives
    at a nonzero offset, the first one at offset 1.
    """
    buf = bytearray(b"\0")
    offsets: dict[str, int] = {}
    for n in names:
        offsets[n] = len(buf)
        buf.extend(n.encode())
        buf.append(0)
    return bytes(buf), offsets


def _build_dynsym(entries: list[tuple], str_offsets: dict[str, int]) -> bytes:
    """The `.dynsym` table: the empty STN_UNDEF, then one entry per name.

    `entries` is `[(name, value, kind, shndx), …]` — the undefined symbols first
    (`shndx` 0, the loader binds them) and then a shared object's EXPORTS
    (`shndx` a real section index, `value` the address the name resolves to).
    One function for both because they are the same table: a Mach-O image needs
    only the first kind and a shared object needs both, and a second writer for
    the export half is a second place for the index arithmetic to go wrong —
    `r_info` above already packs a symbol INDEX, so an export table whose
    indices disagree with `.dynsym` is an image whose relocations point at the
    wrong name.
    """
    buf = bytearray()
    buf.extend(b"\x00" * _SYMSZ)
    for name, value, kind, shndx in entries:
        buf.extend(struct.pack(
            "<IBBHQQ",
            str_offsets[name],       # st_name
            (STB_GLOBAL << 4) | kind,  # st_info: bind, then type
            0,                       # st_other
            shndx,                   # 0 = undefined, bound at load
            value,                   # st_value
            0,                       # st_size
        ))
    return bytes(buf)


def _build_dynamic(entries: list[tuple[int, int]]) -> bytes:
    """The `.dynamic` array from `(tag, value)` pairs, DT_NULL-terminated.

    The list is the whole of it and the terminator is appended here, so a
    caller cannot forget it and a caller cannot write one that is too short: the
    loader walks this array until it finds `DT_NULL` and reads whatever follows,
    so an array one entry short is an image that reads past its own section
    header.
    """
    return b"".join(struct.pack("<QQ", tag, value)
                    for tag, value in entries) + struct.pack("<QQ", DT_NULL, 0)


def _build_hash(names: list[str]) -> bytes:
    """A `DT_HASH` table over `names`, whose `.dynsym` indices are 1..len.

    The classic SysV layout: `nbucket`, `nchain`, the bucket heads, then
    `nchain` chain links — `chain[i]` naming the next index after symbol `i`,
    0 for the end, with `chain[0]` the slot for the mandatory undefined symbol
    0. That slot is NOT optional: the loader computes `l_chain = hash + 2 +
    nbucket` words (glibc's `_dl_setup_hash`) and follows a bucket with
    `symidx = l_chain[symidx]` (`do_lookup_x`), and musl's `sysv_lookup`
    derives the same pointer. Emitting only `links[1:]` shifts every link one
    slot down and makes the last index read the word after the table (the first
    `.dynamic` tag) as a symbol index. Every name gets a link so the chain
    always terminates, and the bucket is the ELF hash of the name modulo
    `nbucket`, which is the function the loader will use to find it.
    """
    nchain = 1 + len(names)
    buckets = [_elf_hash(n) % _HASH_BUCKETS for n in names]
    # The chain is built BACKWARDS so each bucket head ends up naming the
    # HIGHEST index whose hash landed there, which is what makes a lookup
    # terminate on the zero at the end of the chain rather than cycling.
    heads = [0] * _HASH_BUCKETS
    links = [0] * nchain
    for i in range(len(names), 0, -1):
        slot = buckets[i - 1]
        links[i] = heads[slot]
        heads[slot] = i
    buf = bytearray(struct.pack("<II", _HASH_BUCKETS, nchain))
    for h in heads:
        buf.extend(struct.pack("<I", h))
    for link in links:
        buf.extend(struct.pack("<I", link))
    return bytes(buf)


def _elf_hash(name: str) -> int:
    """The ELF `DT_HASH` hash of `name`: `h = h*32 + c`, then `h %= 2**32`.

    Written out rather than imported because it is four characters and because
    the value has to be the loader's, not a plausible one: a `.hash` built with
    a different function produces a table that LOOKS right (the buckets are in
    range, every symbol is chained) and that a loader silently never walks, so
    every lookup misses and the library exports nothing.
    """
    h = 0
    for ch in name.encode():
        h = (h << 4) + ch
        g = h & 0xF0000000
        if g:
            h ^= g >> 24
        h &= ~g & 0xFFFFFFFF
    return h


def _build_rela_dyn(got_slots: list[tuple[str, int]],
                    sym_index_map: dict[str, int],
                    relative_slots: list[tuple[int, int]] = ()) -> bytes:
    """One R_X86_64_GLOB_DAT per GOT slot, then one R_X86_64_RELATIVE each.

    The GLOB_DATs come first (readers count them in order) and fill each
    slot with the symbol the loader binds. A RELATIVE entry
    `(slot_vaddr, addend)` instead says "add the load bias to the word
    already at `slot_vaddr`" (`*slot = l_addr + addend`, symbol index
    0) — the mechanism a loader uses for a pointer stored in the FILE
    that it must call through an address ASLR chose, which in this
    image is every `.init_array` entry of a shared object. Without it
    the stored link-time address is called unrelocated.
    """
    buf = bytearray()
    for sym_name, got_vaddr in got_slots:
        r_info = (sym_index_map.get(sym_name, 0) << 32) | R_X86_64_GLOB_DAT
        buf.extend(struct.pack("<QQq", got_vaddr, r_info, 0))
    for slot_vaddr, addend in relative_slots:
        buf.extend(struct.pack("<QQq", slot_vaddr, R_X86_64_RELATIVE,
                               addend))
    return bytes(buf)


def _norm_runpaths(runpaths) -> list:
    """The `DT_RUNPATH` directories, deduped in order, empties dropped.

    One normalization, read by `_layout` (which sizes the `.dynamic` array and
    the `.dynstr`) and by `_dynamic_for` (which writes them), because those two
    disagreeing about how many entries there are is an image whose `PT_DYNAMIC`
    describes bytes that are not there — the same failure `_dynamic_tags`'s
    docstring names for `DT_NEEDED`. A duplicated directory is one loader
    search repeated, not two, so it collapses here rather than at each caller;
    an empty string names no directory and the loader would search the current
    directory for it, which is a path nobody chose.
    """
    out = []
    for p in runpaths or []:
        if p and p not in out:
            out.append(p)
    return out


def _layout(code_size: int, external_syms: list[str], needed: list[str],
            soname: str = None, exports: list = None,
            globals_size: int = 0, init_array_size: int = 0,
            runpaths: list = None) -> dict:
    """Every size and virtual address the image needs, in one place.

    `compute_got_addrs` runs BEFORE the image exists (it back-patches the call
    sites) while `build_elf` runs after, so the two must not each compute the
    .got address: they share this. The same is true of a shared object's
    `.dynsym` indices — `r_info` names them — so this is also the authority for
    "symbol `i` is at `.dynsym` index `i + 1`", and of the `.init_array`, whose
    presence changes the `.dynamic` array's SIZE and therefore everything laid
    out after it. A caller that passed `init_array_size` to `build_elf_dylib` and
    not to `compute_got_addrs` would get an image whose `.dynamic` describes one
    more entry than it wrote and whose call sites branch through GOT slots a
    different distance away.

    `soname` is what makes it a shared object and its absence is what makes it
    an executable: an `ET_DYN` is defined by a `DT_SONAME` and an export table
    at least as much as by `e_type`, and `e_type` alone would let an image with
    no exports load as a library that provides nothing — which is the failure
    this file's audit exists to name.
    """
    dylib = soname is not None
    runpaths = _norm_runpaths(runpaths)
    # Whether there IS a `.dynamic` at all. An executable needs one when it
    # binds an extern OR carries a dependency: a `DT_NEEDED` is the loader's
    # instruction to map that library and run its initializers, and that happens
    # whether or not any symbol is bound through it (the module body of an
    # imported module is exactly such an initializer). A shared object always
    # has one — its `DT_SONAME` and `DT_HASH` exist even when it calls nothing
    # out. Computed once and used for the array, its SIZE and the `PT_DYNAMIC`
    # header, because those three disagreeing is an image whose segment
    # describes bytes that are not there.
    dynamic = bool(external_syms) or dylib or bool(needed) or bool(runpaths)
    # The PT_INTERP string for a dynamic EXECUTABLE, and only that: a dynamic
    # image's `.dynamic` is an instruction set for the loader, and the kernel
    # only runs the loader when a PT_INTERP names it — an executable with
    # externs but no PT_INTERP is read as static, jumps straight to its entry
    # with an empty GOT, and dies at its first extern call. A static
    # executable needs no loader, and a shared object is mapped BY a loader
    # rather than executed, so neither carries one. Derived here, inside the
    # one layout both `compute_got_addrs` and the builders read, so the GOT
    # addresses a call site was patched against include these bytes exactly
    # when the written image does.
    interp = (DEFAULT_INTERP.encode() + b"\0"
              if dynamic and not dylib else b"")
    # Program headers, counted from the same facts `_assemble` writes them
    # from: the read-execute code PT_LOAD always; a read-write data PT_LOAD
    # when the image is dynamic (its `.dynamic`, `.got`, `.init_array` and
    # `.rela.dyn` are written by the loader and must NOT share a mapping with
    # the code — a writable+executable private file mapping is refused by a
    # W^X/SELinux `default_noexec` policy at exec time); a `.globals` PT_LOAD
    # (also WRITTEN, and its own mapping for the same per-segment-flags
    # reason); PT_INTERP when there is an interp string; PT_DYNAMIC when
    # there is a `.dynamic`; and PT_GNU_STACK always (the zero-sized marker
    # declaring a non-executable stack; omitting it makes Linux map the stack
    # executable).
    phnum = 1  # RX: headers, code, interp, read-only dynamic tables
    if dynamic:
        phnum += 1  # RW: .dynamic, .got, .init_array, .rela.dyn
    if globals_size:
        phnum += 1
    if interp:
        phnum += 1
    if dynamic:
        phnum += 1  # PT_DYNAMIC
    phnum += 1  # PT_GNU_STACK
    # The body starts after the headers, ON A PAGE BOUNDARY. The RX PT_LOAD
    # covers the ELF and program headers as well as the read-only body (see
    # `_assemble`), and a PT_LOAD's `p_vaddr` and `p_offset` have to be
    # congruent modulo the page size: with p_offset 0 that means the header
    # size is rounded up to a page. The code therefore starts at
    # `text_file_offset` in the FILE and at `vaddr` in memory, and every
    # address the codegen computed off `vaddr` (`compute_got_addrs` included)
    # is unchanged.
    text_file_offset = _page_align(_EHDR_SIZE + _PHDR_SIZE * phnum)

    exports = list(exports or [])
    # `.dynstr` order: the undefined symbols, then the `DT_NEEDED` names, then
    # the `DT_RUNPATH` search path, then the SONAME, then the exported names.
    # Every string the image references is in it exactly once and in that
    # order, which is what makes `str_offsets` a function of this list rather
    # than of four call sites. The search path is ONE colon-separated string
    # (see `_dynamic_tags`), not one string per directory, so it is one entry
    # in this list too.
    runpath_value = ":".join(runpaths)
    names = (list(external_syms) + list(needed)
             + ([runpath_value] if runpath_value else []))
    if soname:
        names.append(soname)
    names.extend(e["symbol"] for e in exports)
    # One byte for the leading NUL that `_sym_name_offsets` writes before the
    # first name (the gABI's empty string at offset 0, where STN_UNDEF
    # points), then each name plus its terminator. This is DT_STRSZ, so the
    # written table and the size the loader is given must include that byte.
    dynstr_size = 1 + sum(len(n) + 1 for n in names)
    n_exported = len(exports) if dylib else 0
    dynsym_size = (1 + len(external_syms) + n_exported) * _SYMSZ
    # NO relocation entries for the globals: their address-valued slots are
    # filled by CODE in the startup stub (`x86_64_codegen._emit_global_init`),
    # not by the loader. That is the same mechanism the Mach-O side uses and
    # for the same reason — it needs no cooperation from the dynamic linker, and
    # it is the one already proven against a real loader on this target. The
    # `.init_array` entries are the opposite case: no code runs before the
    # loader calls them, so each one DOES carry a relocation — an
    # R_X86_64_RELATIVE whose addend is the stored link-time address.
    #
    # Computed BEFORE `dynamic_size`: whether a relocation table exists decides
    # whether `_dynamic_tags` advertises `DT_RELA`/`DT_RELASZ`/`DT_RELAENT` at
    # all. With no entries `rela_off` is the end of the body, one byte past
    # every `PT_LOAD`, and naming it makes the `.dynamic` point the loader at
    # an address no segment maps (even though `DT_RELASZ` is 0).
    rela_size = _RELASZ * (len(external_syms)
                           + init_array_size // _PTRSZ)
    dynamic_size = ((len(_dynamic_tags(needed, soname,
                                       bool(init_array_size), runpaths,
                                       dynamic, rela_size > 0))
                     + 1) * 16 if dynamic else 0)
    # nbucket + nchain words, the bucket heads, then nchain chain links —
    # `chain[0]` is the STN_UNDEF slot and `chain[i]` is symbol i's next index,
    # because the loader indexes `l_chain[symidx]` directly (glibc's
    # `_dl_setup_hash` / `do_lookup_x`). That is the exact shape `_build_hash`
    # writes, and `_assemble` checks the emitted length against this number
    # before it places the table. Counted over the SYMBOLS and not over
    # `.dynstr`: the soname and the `DT_NEEDED` names are strings the image
    # references and are not symbols, so sizing the hash from the string table
    # reserves chain links for names no lookup can ask for.
    #
    # EVERY dynamic image gets one, executable included: the loader searches an
    # object's `.dynsym` THROUGH its hash table, and musl's `find_sym`
    # dereferences it while resolving the main executable's own GLOB_DAT
    # relocations (its `sysv_lookup` reads `hashtab[2 + h % hashtab[0]]` with no
    # null check, and a binary with neither DT_HASH nor DT_GNU_HASH has
    # `hashtab == NULL`). GNU ld writes a hash table for an executable too;
    # only a static image, which has no loader and no `.dynamic`, goes without.
    hash_size = ((2 + _HASH_BUCKETS
                  + (1 + len(external_syms) + n_exported))
                 * _HASH_WORD if dynamic else 0)
    got_size = _GOTSLOT * len(external_syms)

    off = code_size
    # `.interp` sits between the code and `.dynstr`, inside the code segment:
    # the kernel reads the loader path out of the file by the PT_INTERP
    # segment's own offset, and every reader that translates addresses
    # through the PT_LOAD finds the same bytes there. Its size is part of
    # every later offset, which is why it is decided in `_layout` (above)
    # rather than appended by a caller who might forget `compute_got_addrs`.
    interp_off = off
    off += len(interp)
    # Each dynamic table starts at its ELF64 ABI natural alignment so the
    # loader's typed reads of it are valid, not merely tolerated by x86-64:
    # `.dynsym` (Elf64_Sym, 8), `.hash` (32-bit words, 4), `.dynamic`
    # (Elf64_Dyn, 8), `.got`/.init_array/.rela.dyn (Elf64_Addr/Rela, 8).
    # `_assemble` writes the zero-filled padding this reserves before each
    # table, so the offsets `compute_got_addrs` reads stay exact.
    dynstr_off = off
    off += dynstr_size
    off = _align(off, _PTRSZ)
    dynsym_off = off
    off += dynsym_size
    off = _align(off, _HASH_WORD)
    hash_off = off
    off += hash_size
    # The read-only half ends here (code, interp, .dynstr/.dynsym/.hash).
    # A dynamic image's writable tables start on the next page, so the RX
    # segment can end at a page boundary and the RW segment begins there
    # with a congruent p_offset/p_vaddr pair: no page is mapped both
    # executable and writable. A static image has no writable body section
    # (globals, when present, is its own page-aligned PT_LOAD), so its RX
    # segment simply runs to the globals (or body) end.
    if dynamic:
        off = _page_align(off)
    data_off = off
    off = _align(off, _PTRSZ)
    dynamic_off = off
    off += dynamic_size
    off = _align(off, _PTRSZ)
    got_off = off
    off += got_size
    # `.init_array` is the loader's list of functions to call while it brings
    # this object up, and it is placed BEFORE the globals because the RW data
    # PT_LOAD ends at the globals segment: a loader writes the array through
    # its R_X86_64_RELATIVE relocations, and the globals start their own
    # page-aligned mapping at GLOBALS_VM.
    #
    # A LINK-TIME address, like the `st_value` of an export: the emitters hand
    # over addresses already expressed in this image's space
    # (`Assembler.label` records `org + len(text)`), and the word written here
    # is that address verbatim. Unlike an export's `st_value`, which the
    # loader itself biases when it binds the name, a word in this array is
    # called through as stored — so each slot ALSO carries an
    # R_X86_64_RELATIVE relocation (sized into `rela_size` above, written by
    # `build_elf_dylib`), and applying it (`l_addr + addend`) is what makes
    # the stored address the function's runtime address under the loader's
    # chosen slide. This is the ELF mechanism `ld` emits for a shared
    # object's `.init_array`, and the counterpart of the Mach-O side's
    # image-relative `__init_offsets`.
    off = _align(off, _PTRSZ)
    init_array_off = off
    off += init_array_size
    # The .globals CONTENT sits at the end of the image but is MAPPED at
    # GLOBALS_VM, so `globals_off` (a file offset) and `GLOBALS_VM` (an address)
    # are deliberately different numbers — see GLOBALS_VM's note.
    #
    # The offset is PAGE-ALIGNED for the same reason `text_file_offset` is: the
    # segment that maps it declares `p_offset = text_file_offset +
    # globals_off` at the page-aligned `GLOBALS_VM`, and a non-congruent pair
    # is an mmap offset the loader refuses. `_assemble` writes the padding
    # between `.rela.dyn` and the blob, and nothing addresses those bytes.
    off = _align(off, _PTRSZ)
    rela_off = off
    off += rela_size
    globals_off = _page_align(off) if globals_size else off
    off = globals_off + globals_size
    return {
        "phnum": phnum,
        "text_file_offset": text_file_offset,
        "dynstr_off": dynstr_off, "dynstr_size": dynstr_size,
        "dynsym_off": dynsym_off, "dynsym_size": dynsym_size,
        "hash_off": hash_off, "hash_size": hash_size,
        "data_off": data_off,
        "dynamic_off": dynamic_off, "dynamic_size": dynamic_size,
        "got_off": got_off, "got_size": got_size,
        "init_array_off": init_array_off,
        "init_array_size": init_array_size,
        "globals_off": globals_off, "globals_size": globals_size,
        "rela_off": rela_off, "rela_size": rela_size,
        "body_size": off,
        "names": names,
        "runpaths": runpaths,
        "interp": interp, "interp_off": interp_off,
        "interp_size": len(interp),
    }


def _external_sym_order(external_syms) -> list[str]:
    """The order `.got` slots, `.dynsym` entries and `r_info` indices use.

    ONE authority, because two parties derive addresses from it:
    `compute_got_addrs` runs BEFORE the image exists and hands each extern
    call site the slot ADDRESS for a NAME, and `build_elf`/`build_elf_dylib`
    write the `.got`, the `.dynsym` and the `.rela.dyn` the loader reads. A
    caller's list order must therefore not decide the slots, because the
    order `codegen` reports is a SET's (`list({sym for …})` in
    `x86_64_codegen.compile`), which differs between processes. Sorting the
    NAME SET is the canonical order both sides derive; a builder that sorted
    while the address computation did not patched a call site through the
    slot the loader fills for a DIFFERENT symbol — a wrong call at run time,
    not a build error.

    `None` is the empty list, as it is for both builders."""
    return sorted(external_syms or ())


def compute_got_addrs(code_size: int, external_syms: list[str],
                      vaddr: int = DEFAULT_BASE,
                      lib_name: str = DEFAULT_LIBC,
                      soname: str = None, exports: list = None,
                      needed: list = None,
                      has_init_array: bool = False,
                      runpaths: list = None) -> dict[str, int]:
    """Absolute virtual address of each symbol's .got slot.

    Must agree with `build_elf`'s and `build_elf_dylib`'s layout — all three go
    through `_layout` and `_external_sym_order`, which is why the shared
    object's `.got` is not a second formula: the address a call site was
    PATCHED against has to be the address the image declares, and two layouts
    for one container is how a shared object ends up branching through the
    slot of a different symbol."""
    external_syms = _external_sym_order(external_syms)
    if not external_syms:
        return {}
    if needed is None:
        # An executable names the C library only when it has an extern to bind
        # through it; a shared object names its own soname and dependencies, and
        # `libc.so.6` is one of those dependencies rather than an implied one.
        needed = [lib_name]
    lay = _layout(code_size, external_syms, needed, soname, exports,
                  init_array_size=_PTRSZ * (1 if has_init_array else 0),
                  runpaths=runpaths)
    base = vaddr + lay["got_off"]
    return {sym: base + i * _GOTSLOT
            for i, sym in enumerate(external_syms)}


def _dynamic_tags(needed: list[str], soname: str = None,
                  has_init_array: bool = False,
                  runpaths: list = None,
                  dynamic: bool = None,
                  has_rela: bool = True) -> list:
    """The `.dynamic` TAGS, in the order they are written.

    `_layout` sizes the array from this list and `_dynamic_for` fills the
    values into it, so the two cannot disagree about how many entries there are
    — and an array one entry short is an image whose `PT_DYNAMIC` describes
    bytes past the end of itself, which a loader reports as a corrupt file
    rather than as a bug.

    One `DT_NEEDED` per dependency, because that is the whole difference between
    an executable's single `libc.so.6` and a shared object's link line: an image
    whose `.dynstr` carries a module's exported symbol while the only `DT_NEEDED`
    is libc is a program that builds, passes every symbol audit, and dies at load
    with an unresolved symbol for a function its own source imports.

    ONE `DT_RUNPATH`, right after the `DT_NEEDED`s and where `ld` writes
    `-rpath` output: a `DT_NEEDED` naming a bare soname is only half an
    instruction — the loader also has to be told WHERE that file lives when it
    is not in a system directory, which for this tree's libraries it never is
    (the runtime lives in the CAS, a module in the imports cache).
    `DT_RUNPATH` rather than the older `DT_RPATH` because the search applies to
    this object's direct dependencies, which is exactly the set `deps` names;
    a transitive dependency carries its own. Its VALUE is the ONE string with
    the search directories separated by colons, which is what `ld` emits for
    multiple `-rpath` options and what the loader actually parses: glibc's
    `elf/get-dynamic-info.h` stores a single `l_info[DT_RUNPATH]` pointer (the
    last entry for that tag wins) and `dl-load.c`'s `decompose_rpath` splits
    that one string on `:`; musl decodes a tag into one slot the same way. A
    writer emitting one `DT_RUNPATH` entry PER directory therefore made every
    loader see only the LAST directory, and every `DT_NEEDED` in an earlier
    one failed with "cannot open shared object file". This is the ELF
    counterpart of the Mach-O emitter's `LC_RPATH` entries
    (`macho_linker.rpath_entries`), and the two are written from the same
    link-line facts for the same reason.

    The hash table comes FIRST among a shared object's own tags, before
    `DT_SONAME`, because that is the order `ld` writes and a loader is entitled
    to stop reading the array at the first tag it does not recognise. The
    initializer pair goes LAST, after the tables and the soname and where `ld`
    puts arrays: `DT_INIT_ARRAY` is the address of the `.init_array` this object
    wants called at load and `DT_INIT_ARRAYSZ` its size, and the pair is what
    makes a library's module body run — `elf/dl-init.c` walks every object's
    `DT_INIT_ARRAY` in dependency order, after its relocations are applied and
    before the program's own initializers, which is the position CPython gives a
    module body at import.
    """
    if dynamic is None:
        # A `.dynamic` exists when the image binds an extern, names a
        # dependency/runpath, or is a shared object; every caller that already
        # knows the answer passes it explicitly.
        dynamic = bool(needed) or bool(runpaths) or soname is not None
    tags = [DT_NEEDED] * len(needed)
    # One DT_RUNPATH whose string is the colon-joined directory list (see the
    # docstring): `ld` writes one tag for any number of `-rpath` options and
    # the loaders hold only one l_info slot per tag, so a second tag would be
    # silently discarded rather than searched.
    if _norm_runpaths(runpaths):
        tags += [DT_RUNPATH]
    # `DT_SYMENT` and `DT_RELAENT` are not optional companions in the gABI:
    # they state the strides of `.dynsym` and `.rela.dyn`. glibc's
    # `elf_get_dynamic_info` asserts `DT_RELAENT == sizeof(ElfW(Rela))`
    # whenever `DT_RELA` is present (it dereferences `info[DT_RELAENT]`
    # unconditionally), so an image with `DT_RELA`/`DT_RELASZ` and no
    # `DT_RELAENT` dies in ld.so with "Inconsistency detected by ld.so ...
    # DT_RELAENT ... failed" before the entry point runs.
    #
    # The relocation trio is written ONLY when there are relocations to name
    # (`has_rela`): an image with no extern slots and no `.init_array` has
    # `rela_size == 0` and `rela_off` at the end of the body, outside every
    # `PT_LOAD`, so advertising it hands the loader a virtual address no
    # segment maps (LLVM `llvm-readelf` warns "unable to parse DT_RELA:
    # virtual address is not in any segment"). A zero-entry table is absent,
    # not an empty table at an unmapped address.
    tags += [DT_SYMTAB, DT_SYMENT, DT_STRTAB, DT_STRSZ]
    if has_rela:
        tags += [DT_RELA, DT_RELASZ, DT_RELAENT]
    if dynamic:
        tags += [DT_HASH]
    if soname:
        tags += [DT_SONAME]
    if has_init_array:
        tags += [DT_INIT_ARRAY, DT_INIT_ARRAYSZ]
    return tags


def _dynamic_for(lay: dict, str_offsets: dict, vaddr: int, needed: list[str],
                 soname: str = None) -> bytes:
    """The `.dynamic` array for a laid-out image, values resolved from `lay`.

    One function for both containers because the tags are the same list with
    different values, and the list is `_dynamic_tags` — the one `_layout` sized
    the array from.
    """
    runpaths = _norm_runpaths(lay.get("runpaths"))
    runpath_value = ":".join(runpaths)
    values = {DT_SYMTAB: vaddr + lay["dynsym_off"],
              DT_SYMENT: _SYMSZ,
              DT_STRTAB: vaddr + lay["dynstr_off"],
              DT_STRSZ: lay["dynstr_size"],
              DT_RELA: vaddr + lay["rela_off"],
              DT_RELASZ: lay["rela_size"],
              DT_RELAENT: _RELASZ,
              DT_HASH: vaddr + lay["hash_off"],
              DT_SONAME: str_offsets[soname] if soname else 0,
              DT_RUNPATH: (str_offsets[runpath_value]
                           if runpath_value else 0),
              DT_INIT_ARRAY: vaddr + lay["init_array_off"],
              DT_INIT_ARRAYSZ: lay["init_array_size"]}
    tags = _dynamic_tags(needed, soname, bool(lay["init_array_size"]),
                         runpaths, bool(lay["dynamic_size"]),
                         bool(lay["rela_size"]))
    if tags.count(DT_NEEDED) != len(needed):
        raise ValueError("the DT_NEEDED count and the dependency list "
                         "disagree, so one of them would be written twice")
    if tags.count(DT_RUNPATH) != (1 if runpaths else 0):
        raise ValueError("the DT_RUNPATH count and the search-path list "
                         "disagree, so one of them would be written twice")
    entries = []
    it = iter(needed)
    for tag in tags:
        # One DT_NEEDED per dependency, in `needed`'s order, each naming its OWN
        # `.dynstr` entry — the tag is the same for all of them, so the value is
        # what distinguishes them and it cannot come from `values`.
        if tag == DT_NEEDED:
            entries.append((tag, str_offsets[next(it)]))
        else:
            entries.append((tag, values[tag]))
    return _build_dynamic(entries)


def build_elf(code: bytes, entry: int = DEFAULT_BASE,
              vaddr: int = DEFAULT_BASE,
              external_syms: Optional[list[str]] = None,
              lib_name: str = DEFAULT_LIBC,
              globals_image=None, deps: list = None,
              runpaths: list = None) -> bytes:
    """Build an x86-64 ET_EXEC image around `code`.

    `entry` is the process entry (the startup stub's address), which is `vaddr`
    here because the code is the first thing in the image's BODY. The first
    PT_LOAD starts at file offset 0 and at `vaddr - text_file_offset`, so the
    code at file offset `text_file_offset` lands at `vaddr`, every address the
    codegen computed off `vaddr` is the address the loader gives it, and the
    segment's `p_offset`/`p_vaddr` pair is congruent modulo the page size (both
    are multiples of it) with the headers inside the segment, which is where
    the kernel's `AT_PHDR` points.

    A DYNAMIC image (externs or deps to bind) also carries a PT_INTERP
    naming `DEFAULT_INTERP`: that segment is the only thing that makes the
    kernel run the dynamic loader, which is what fills the GOT slots and
    opens the `DT_NEEDED` libraries — without it the kernel jumps straight to
    `entry` with every GOT slot zero. A static image (nothing to bind)
    carries no PT_INTERP and no `.dynamic`, exactly as before.

    `globals_image` is a `formal.model.GlobalDataImage` or None; non-None adds
    the module-global slot table as a second, WRITABLE PT_LOAD mapped at
    `GLOBALS_VM`. Its address-valued words are filled by the startup stub's
    initializer rather than by a relocation — see
    `x86_64_codegen._emit_global_init`."""
    # The same canonical order `compute_got_addrs` patched the call sites
    # against; see `_external_sym_order`.
    external_syms = _external_sym_order(external_syms)
    gblob = b"" if globals_image is None else bytes(globals_image.blob)

    # `deps` is the module libraries on this image's link line, each one a
    # `DT_NEEDED`. `lib_name` is the C library and stays the fallback so a
    # caller that never heard of modules keeps its one entry.
    # `runpaths` is where the loader finds those files: a dependency in the
    # CAS or the imports cache is in no system directory, so a bare soname
    # with no search path is a launch-time loader failure (see `_dynamic_tags`).
    needed = elf_needed(deps, bool(external_syms), lib_name)
    lay = _layout(len(code), external_syms, needed, None, None, len(gblob),
                  runpaths=runpaths)
    dynstr_data, str_offsets = _sym_name_offsets(lay["names"])
    lay["vaddr"] = vaddr
    dynsym_data = _build_dynsym(
        [(sym, 0, STT_NOTYPE, _STN_UNDEF) for sym in external_syms],
        str_offsets)
    sym_index = {s: i + 1 for i, s in enumerate(external_syms)}
    got_slots = [(sym, vaddr + lay["got_off"] + i * _GOTSLOT)
                 for i, sym in enumerate(external_syms)]
    rela_data = _build_rela_dyn(got_slots, sym_index)
    # The `.dynamic` exists exactly when `_layout` sized one (an extern or a
    # dependency), so the bytes written and the segment that maps them agree.
    dynamic_data = (_dynamic_for(lay, str_offsets, vaddr, needed)
                    if lay["dynamic_size"] else b"")
    hash_data = _build_hash(external_syms) if lay["hash_size"] else b""
    return _assemble(lay, code, dynstr_data, dynsym_data, dynamic_data,
                     rela_data, gblob, ET_EXEC, entry, hash_data)


def _assemble(lay: dict, code: bytes, dynstr_data: bytes, dynsym_data: bytes,
              dynamic_data: bytes, rela_data: bytes, gblob: bytes,
              e_type: int, entry: int, hash_data: bytes = b"",
              init_array: bytes = b"") -> bytes:
    """Headers and body for either container, from one `_layout`.

    A shared object and an executable differ in `e_type`, in the extra sections
    the layout has already sized, and in whether the segment is writable — and
    in NOTHING else about their structure. Writing that once is the point: the
    per-symbol work an ELF dylib shares with this executable is the whole of the
    extern machinery, and a second assembly loop would be the place for the two
    to disagree about which program header owns which byte.

    `init_array` is the bytes `DT_INIT_ARRAY` points at, and it is written
    between the `.got` and the `.globals` because that is where `_layout` put
    the offset the dynamic entry names; an array somewhere else would be an image
    whose `.dynamic` points at the `.got`.
    """
    phnum = lay["phnum"]
    text_file_offset = lay["text_file_offset"]
    code_align = _PAGE_SIZE
    vaddr = lay["vaddr"]
    dynamic = lay["dynamic_size"] > 0

    total_size = text_file_offset + lay["body_size"]
    total_size_padded = _page_align(total_size)

    buf = bytearray()

    # ELF header
    buf.extend(_ident())
    buf.extend(struct.pack("<HHIQQQI",
        e_type,             # e_type
        EM_X86_64,          # e_machine
        1,                  # e_version
        entry,              # e_entry
        _EHDR_SIZE,         # e_phoff
        0,                  # e_shoff
        0,                  # e_flags
    ))
    buf.extend(struct.pack("<HHHHHH",
        _EHDR_SIZE,         # e_ehsize
        _PHDR_SIZE,         # e_phentsize
        phnum,              # e_phnum
        0, 0, 0,            # e_shentsize, e_shnum, e_shstrndx
    ))

    # PT_LOADs: the image is split along W^X lines into page-congruent
    # segments. The RX segment maps the ELF header, the program headers, the
    # code and the read-only dynamic tables (.interp/.dynstr/.dynsym/.hash).
    # It is NEVER writable: a private file mapping with both PROT_WRITE and
    # PROT_EXEC is refused at exec time by a W^X/SELinux policy
    # (`default_noexec` requires PROCESS__EXECMEM for exactly that mapping,
    # `security/selinux/hooks.c::file_map_prot_check`), before the entry
    # point runs, and GNU ld never emits a RWE LOAD either.
    #
    # Its `p_offset` is 0 and its `p_vaddr` is `vaddr - text_file_offset`, so
    # the code at FILE offset `text_file_offset` lands at exactly `vaddr` in
    # memory — every address the codegen computed off `vaddr` is unchanged —
    # while the two numbers stay CONGRUENT modulo the page size (both are page
    # multiples), which a loadable segment must be. `AT_PHDR` is
    # `load_bias + e_phoff`, so the kernel's own report of where the program
    # headers are is an address inside this segment as well.
    #
    # Every byte of the file from the end of the ELF header to the end of the
    # body is claimed by exactly one of the PT_LOADs below (RX, RW, globals);
    # a gap there is a region the loader cannot read, and `.rela.dyn` used to
    # sit in just such a gap.
    first_vaddr = vaddr - text_file_offset
    if dynamic:
        rx_body_end = lay["data_off"]
    elif lay["globals_size"]:
        rx_body_end = lay["globals_off"]
    else:
        rx_body_end = lay["body_size"]
    rx_filesz = text_file_offset + rx_body_end
    buf.extend(struct.pack("<IIQQQQQQ",
        PT_LOAD, PF_R | PF_X, 0, first_vaddr, first_vaddr,
        rx_filesz, rx_filesz, code_align,
    ))

    if dynamic:
        # The dynamic tables are written by the loader (.dynamic pointers are
        # adjusted in place for ET_DYN, .got slots by GLOB_DAT,
        # .init_array slots by R_X86_64_RELATIVE), so they need their own
        # writable, NON-executable segment. Its file offset and virtual
        # address are both page multiples, and its filesz runs to the start
        # of the globals segment (or the end of the body when there are no
        # globals), so the segments tile the file without a gap. The old
        # single RWE segment is what made every dynamic image request a
        # writable+executable private mapping.
        data_off = lay["data_off"]
        rw_size = lay["globals_off"] - data_off
        buf.extend(struct.pack("<IIQQQQQQ",
            PT_LOAD, PF_R | PF_W,
            text_file_offset + data_off,
            vaddr + data_off, vaddr + data_off,
            rw_size, rw_size, code_align,
        ))

    if gblob:
        # The slot table's own mapping: writable, at the FIXED address the
        # codegen computed every access against (GLOBALS_VM), covering a file
        # range at the end of the image. `p_filesz == p_memsz` because the
        # blob is fully present in the file — this is initialized data, not
        # .bss.
        buf.extend(struct.pack("<IIQQQQQQ",
            PT_LOAD, GLOBALS_PF,
            text_file_offset + lay["globals_off"], GLOBALS_VM, GLOBALS_VM,
            lay["globals_size"], lay["globals_size"], code_align,
        ))

    interp = lay.get("interp", b"")
    if interp:
        # The loader path, NUL-terminated, inside the code segment right
        # after the code (the `.interp` `_layout` reserved). The kernel
        # reads this segment's bytes from the file at exec time and runs
        # that loader instead of jumping to `entry`; ld.so then processes
        # this image's `.dynamic` and relocations and jumps to `entry`
        # itself. Written between the PT_LOADs and PT_DYNAMIC, where `ld`
        # puts it, and counted in `phnum` by `_layout` from the same fact.
        if len(interp) != lay["interp_size"]:
            raise ValueError(f"the PT_INTERP string is {len(interp)} bytes "
                             f"and the layout reserved "
                             f"{lay['interp_size']}, so the segment would "
                             f"name the wrong bytes")
        buf.extend(struct.pack("<IIQQQQQQ",
            PT_INTERP, PF_R,
            text_file_offset + lay["interp_off"],
            vaddr + lay["interp_off"], vaddr + lay["interp_off"],
            lay["interp_size"], lay["interp_size"], 1,
        ))

    if dynamic:
        buf.extend(struct.pack("<IIQQQQQQ",
            PT_DYNAMIC, PF_R | PF_W,
            text_file_offset + lay["dynamic_off"],
            vaddr + lay["dynamic_off"], vaddr + lay["dynamic_off"],
            lay["dynamic_size"], lay["dynamic_size"], 8,
        ))

    # PT_GNU_STACK declares the process stack NON-executable (PF_R|PF_W, no
    # PF_X). It is a zero-sized marker: the kernel reads its flags and maps
    # the stack without VM_EXEC (and without READ_IMPLIES_EXEC on x86). An
    # image that omits the header asks for an executable stack instead, which
    # hardened kernels/loaders enforce or refuse. GNU ld writes the same
    # header for every executable and shared object.
    buf.extend(struct.pack("<IIQQQQQQ",
        PT_GNU_STACK, PF_R | PF_W,
        0, 0, 0, 0, 0, 16,
    ))

    buf.extend(b"\x00" * (text_file_offset - len(buf)))  # header page padding
    buf.extend(code)                       # .text

    def _pad_to(section_off: int, what: str) -> None:
        """Zero-fill up to the layout's offset for `what` inside the file."""
        target = text_file_offset + section_off
        if target < len(buf):
            raise ValueError(f"the {what} offset {target:#x} overlaps the "
                             f"bytes already written through {len(buf):#x}")
        if target > len(buf):
            buf.extend(b"\x00" * (target - len(buf)))

    _pad_to(lay["interp_off"], ".interp")
    buf.extend(interp)                     # .interp (dynamic executables)
    if len(dynstr_data) != lay["dynstr_size"]:
        raise ValueError(f"the .dynstr is {len(dynstr_data)} bytes and the "
                         f"layout reserved {lay['dynstr_size']}, so DT_STRSZ "
                         f"and every later .dynamic address would name the "
                         f"wrong bytes")
    _pad_to(lay["dynstr_off"], ".dynstr")
    buf.extend(dynstr_data)                # .dynstr
    if len(dynsym_data) != lay["dynsym_size"]:
        raise ValueError(f"the .dynsym is {len(dynsym_data)} bytes and the "
                         f"layout reserved {lay['dynsym_size']}, so DT_SYMTAB "
                         f"and the .rela.dyn symbol indices would name the "
                         f"wrong entries")
    _pad_to(lay["dynsym_off"], ".dynsym")
    buf.extend(dynsym_data)                # .dynsym
    if len(hash_data) != lay["hash_size"]:
        raise ValueError(f"the .hash table is {len(hash_data)} bytes and the "
                         f"layout reserved {lay['hash_size']}, so the "
                         f"DT_HASH address in .dynamic would name the wrong "
                         f"bytes")
    _pad_to(lay["hash_off"], ".hash")
    buf.extend(hash_data)                  # .hash
    if len(dynamic_data) != lay["dynamic_size"]:
        raise ValueError(f"the .dynamic is {len(dynamic_data)} bytes and the "
                         f"layout reserved {lay['dynamic_size']}, so the "
                         f"PT_DYNAMIC segment would name the wrong bytes")
    _pad_to(lay["dynamic_off"], ".dynamic")
    buf.extend(dynamic_data)               # .dynamic
    _pad_to(lay["got_off"], ".got")
    buf.extend(b"\x00" * lay["got_size"])  # .got, filled by the loader
    if len(init_array) != lay["init_array_size"]:
        raise ValueError(f"the .init_array is {len(init_array)} bytes and the "
                         f"layout reserved {lay['init_array_size']}, so the "
                         f"DT_INIT_ARRAYSZ in .dynamic would name the wrong "
                         f"number of initializers")
    _pad_to(lay["init_array_off"], ".init_array")
    buf.extend(init_array)                 # .init_array, called at load
    if len(rela_data) != lay["rela_size"]:
        raise ValueError(f"the .rela.dyn is {len(rela_data)} bytes and the "
                         f"layout reserved {lay['rela_size']}, so DT_RELA and "
                         f"DT_RELASZ would name the wrong bytes")
    _pad_to(lay["rela_off"], ".rela.dyn")
    buf.extend(rela_data)                  # .rela.dyn, inside the RW PT_LOAD
    # Zero padding between `.rela.dyn` and the globals, so the globals segment
    # starts at the page-aligned offset `_layout` reserved for it (its
    # p_vaddr is the page-aligned GLOBALS_VM; a PT_LOAD's two numbers must be
    # congruent). Nothing addresses these bytes.
    _pad_to(lay["globals_off"], ".globals")
    buf.extend(gblob)                      # .globals, the module-global slots, last

    buf.extend(b"\x00" * (total_size_padded - total_size))
    return bytes(buf)


# Where a shared object's code is mapped. An `ET_DYN` is position-independent
# and the loader chooses the base, so any p_vaddr works; it is fixed rather than
# zero so the codegen, `compute_got_addrs` and `build_elf_dylib` all read ONE
# number, exactly as `DEFAULT_BASE` is the executable's — and a library whose
# base is zero would make every absolute address in the code a relocation the
# image does not carry.
DYLIB_BASE = DEFAULT_BASE


def elf_dylib_exports(path: str) -> dict:
    """`{symbol: address}` for the DEFINED symbols in the ELF shared object at
    `path`, read back out of the FILE.

    The ELF counterpart of `formal/build.py::macho_dylib_exports`, which reads
    the Mach-O export TRIE, and it is here for the same reason: a manifest says
    what the build INTENDED to export, and this reads what a consumer of the
    artifact can actually find. `.dynstr` is located through `DT_STRTAB` and
    `.dynsym` through `DT_SYMTAB`, both of which are VIRTUAL addresses, so the
    bytes come from the PT_LOAD that maps them rather than from an offset
    remembered by the writer.
    """
    with open(path, "rb") as f:
        data = f.read()
    head = _read_header(data, path)
    if head["type"] != ET_DYN:
        raise ValueError(f"{path} is not an ELF shared object "
                         f"(e_type {head['type']}, expected {ET_DYN})")
    dyn = _dyn_entries(data, head)
    strings = _at_vaddr(data, head, dyn_tag(dyn, DT_STRTAB),
                        dyn_tag(dyn, DT_STRSZ))
    out = {}
    for st_name, st_info, st_shndx, st_value in _dynsym_entries(data, head):
        if st_shndx == _STN_UNDEF:
            continue
        if (st_info & 0xF) not in (STT_FUNC, STT_OBJECT, STT_NOTYPE):
            continue
        out[_st_name(strings, st_name)] = st_value
    return out


def _read_header(data: bytes, path: str = "<image>") -> dict:
    """The ELF header fields this file's readers need, and the one thing they
    all check first: the magic.

    Every reader here refuses a container it does not recognise rather than
    reading plausible numbers out of the wrong offset. That is the whole of the
    audit `formal/build.py::_audit_link_line_containers` performs at four bytes,
    and doing it again on the way IN is what makes a `str()` call site say what
    it found rather than returning `{}` and looking like a library that exports
    nothing.
    """
    if len(data) < _EHDR_SIZE or data[:4] != ELF_MAGIC:
        raise ValueError(f"{path} is not an ELF image (magic "
                         f"{data[:4]!r})")
    (e_type, e_machine, _ver, _entry, _phoff, _shoff, _flags) = struct.unpack_from(
        "<HHIQQQI", data, 16)
    return {"type": e_type, "machine": e_machine}


def _program_headers(data: bytes, head: dict) -> list:
    """`[(p_type, p_flags, p_offset, p_vaddr, p_filesz, p_memsz), …]`."""
    (e_phoff,) = struct.unpack_from("<Q", data, 32)
    (e_phentsize, e_phnum) = struct.unpack_from("<HH", data, 54)
    out = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        (p_type, p_flags, p_offset, p_vaddr, _paddr, p_filesz, p_memsz,
         _align) = struct.unpack_from("<IIQQQQQQ", data, off)
        out.append((p_type, p_flags, p_offset, p_vaddr, p_filesz, p_memsz))
    return out


def _dyn_entries(data: bytes, head: dict) -> list:
    """`[(tag, value), …]` — the `.dynamic` array, in file order, up to
    `DT_NULL`.

    A LIST and not a `{tag: value}` dict, and the reason is the one tag that
    repeats: `DT_NEEDED` appears once per dependency, and a dict keyed by tag
    keeps only the last of them — so a reader written that way reports an image
    linking one library when it links three, which is precisely the silent wrong
    answer this file exists to stop producing. `dyn_tag` is the accessor for
    "the value of this tag", and it refuses to guess when a tag repeats.

    Read from the PROGRAM HEADERS rather than from an offset this file
    remembered, because a `.dynamic` reachable only through a remembered offset
    is a reader that agrees with the emitter by construction and can therefore
    never notice the emitter being wrong — which is the failure this whole
    exercise exists to catch.
    """
    for p_type, _flags, p_offset, _p_vaddr, p_filesz, _memsz in \
            _program_headers(data, head):
        if p_type != PT_DYNAMIC:
            continue
        out = []
        for i in range(0, p_filesz - 15, 16):
            tag, val = struct.unpack_from("<QQ", data, p_offset + i)
            if tag == DT_NULL:
                return out
            out.append((tag, val))
        return out
    raise ValueError("the image carries no PT_DYNAMIC segment")


def dyn_tag(entries: list, tag: int) -> int:
    """The value of `tag` in a `_dyn_entries` list, refusing an ambiguous read.

    A tag that REPEATS is an error here rather than a "first" or a "last": a
    caller that asked for one dependency's name and got whichever of three
    happened to survive would be building a link line out of a coin toss.
    """
    vals = [v for t, v in entries if t == tag]
    if len(vals) > 1:
        raise ValueError(f"the image's .dynamic carries {len(vals)} entries "
                         f"for tag {tag:#x}; the caller asked for one and there "
                         f"is no right answer")
    if not vals:
        raise ValueError(f"the image carries no entry for tag {tag:#x}, so "
                         f"there is no value to read")
    return vals[0]


def _at_vaddr(data: bytes, head: dict, vaddr: int, size: int) -> bytes:
    """The `size` bytes at virtual address `vaddr`, through the PT_LOAD that
    maps it.

    The translation is `p_offset + (vaddr - p_vaddr)`, which is what makes this
    a reader of the IMAGE rather than of the emitter's own arithmetic: the same
    three numbers, read from the file.
    """
    for p_type, _flags, p_offset, p_vaddr, p_filesz, _memsz in \
            _program_headers(data, head):
        if p_type != PT_LOAD:
            continue
        if p_vaddr <= vaddr < p_vaddr + p_filesz:
            start = p_offset + (vaddr - p_vaddr)
            if start + size > len(data):
                break
            return data[start:start + size]
    raise ValueError(f"no PT_LOAD segment maps the virtual address {vaddr:#x}")


def _dynsym_entries(data: bytes, head: dict) -> list:
    """`[(st_name, st_info, st_shndx, st_value), …]` for every `.dynsym` entry.

    The COUNT comes from the image's own hash table — `DT_HASH`'s `nchain`
    when it carries one (`_hash_nchain`), or, for a library linked
    `--hash-style=gnu`, which carries NO SysV table at all, derived from
    `DT_GNU_HASH` (`_gnu_hash_symbol_count`). Both are the loader's own way
    of learning how many symbols there are, since neither this emitter nor
    a shared library needs section headers to say. A library with neither
    hash table has no findable exports either, and this refuses rather
    than guessing a count from `.dynstr`'s length.
    """
    dyn = _dyn_entries(data, head)
    sym_vaddr = dyn_tag(dyn, DT_SYMTAB)
    nchain = _symbol_count(data, head, dyn)
    sym_bytes = _at_vaddr(data, head, sym_vaddr, nchain * _SYMSZ)
    out = []
    for i in range(nchain):
        st_name, st_info, _other, st_shndx, st_value, _size = struct.unpack_from(
            "<IBBHQQ", sym_bytes, i * _SYMSZ)
        out.append((st_name, st_info, st_shndx, st_value))
    return out


def _hash_nchain(data: bytes, head: dict, dyn: dict) -> int:
    """The symbol count, from the DT_HASH table's second word."""
    raw = _at_vaddr(data, head, dyn_tag(dyn, DT_HASH), 8)
    nbucket, nchain = struct.unpack_from("<II", raw, 0)
    if nbucket < 1 or nchain < 1:
        raise ValueError(f"a DT_HASH table with {nbucket} bucket(s) and "
                         f"{nchain} chain(s) is not one a loader can use")
    return nchain


def _symbol_count(data: bytes, head: dict, dyn: list) -> int:
    """The `.dynsym` COUNT, from whichever hash table the image carries.

    A SysV `DT_HASH` answers directly (`nchain`). A library linked
    `--hash-style=gnu` -- which is what a host `ld` emits on a distro
    configured that way, and therefore what `gcc -shared` hands
    `runtime_manifest` for the runtime on such a host -- carries no
    `DT_HASH` entry at all, so asking for one is not a refusal a caller
    can act on but a crash in `dyn_tag`. The count is then DERIVED from
    `DT_GNU_HASH` the way any reader without section headers derives it.
    Neither table means no findable exports, and that refuses by name.
    """
    tags = {t for t, _v in dyn}
    if DT_HASH in tags:
        return _hash_nchain(data, head, dyn)
    if DT_GNU_HASH in tags:
        return _gnu_hash_symbol_count(data, head, dyn)
    raise ValueError("the image carries neither a DT_HASH nor a "
                     "DT_GNU_HASH table, so there is no symbol count to "
                     "read and no findable exports")


def _gnu_hash_symbol_count(data: bytes, head: dict, dyn: list) -> int:
    """The `.dynsym` count DERIVED from a `DT_GNU_HASH` table.

    The table is a header (`nbuckets`, `symoffset`, `bloom_size`,
    `bloom_shift`), a bloom filter of `bloom_size` ELF64 words, `nbuckets`
    bucket heads, then one chain word per symbol at or after `symoffset`.
    A bucket head is the SMALLEST symbol index in that bucket, or 0 when
    the bucket is empty; the chain words for one bucket's symbols carry
    the low bit clear except the LAST, which sets it. So the largest
    symbol in the table is the end of the chain the largest non-zero
    bucket starts, and the count is one past it. No non-zero bucket means
    every symbol sits below `symoffset` (the unhashed head of `.dynsym`),
    and the count is `symoffset` itself. This module reads ELF64 images
    only (see `_program_headers`), so the bloom word is 8 bytes here.
    """
    ghash_vaddr = dyn_tag(dyn, DT_GNU_HASH)
    nbuckets, symoffset, bloom_size, _shift = struct.unpack_from(
        "<IIII", _at_vaddr(data, head, ghash_vaddr, 16), 0)
    if nbuckets < 1:
        raise ValueError(f"a DT_GNU_HASH table with {nbuckets} bucket(s) "
                         f"is not one a loader can use")
    buckets_vaddr = ghash_vaddr + 16 + bloom_size * 8
    buckets = struct.unpack_from(
        f"<{nbuckets}I",
        _at_vaddr(data, head, buckets_vaddr, 4 * nbuckets), 0)
    top = max(buckets)
    if top == 0:
        return symoffset
    if top < symoffset:
        raise ValueError(f"a DT_GNU_HASH table whose largest bucket names "
                         f"symbol {top}, below its own symoffset "
                         f"{symoffset}, is not one a loader can use")
    chain_vaddr = buckets_vaddr + 4 * nbuckets
    idx = top
    while True:
        (word,) = struct.unpack_from(
            "<I",
            _at_vaddr(data, head, chain_vaddr + 4 * (idx - symoffset), 4), 0)
        idx += 1
        if word & 1:
            return idx


def _st_name(strings: bytes, offset: int) -> str:
    end = strings.find(b"\0", offset)
    if end < 0:
        raise ValueError(f"the .dynstr entry at {offset} is not terminated")
    return strings[offset:end].decode("utf-8", "replace")


def with_c_libraries(deps: list, external_syms) -> list:
    """`deps` and the libraries of C an image that binds `external_syms` needs
    besides the C library itself, which `elf_needed` adds."""
    from formal.model import C_DOUBLE_FUNCTIONS          # lazy — cycle
    out = list(deps or [])
    if LIBM not in out and any(s in C_DOUBLE_FUNCTIONS
                               for s in external_syms or ()):
        out.append(LIBM)
    return out


def elf_needed(deps: list, has_externs: bool,
               lib_name: str = DEFAULT_LIBC) -> list:
    """The `DT_NEEDED` list for an image: the libraries it was given, plus the
    C library (`lib_name`) when it has anything to bind through it.

    **One function, because the list is written into the image AND read back to
    compute the addresses the code was patched against.** `build_elf_dylib` and
    `compile_formal_dylib`'s ELF branch both need it and a `.got` layout that
    disagrees with the `.dynamic` about how many dependencies there are is an
    image whose call sites branch through the wrong slots — a wrong answer, not
    a refusal, and one that only shows up at run time on a machine with the
    dependency installed.

    The C library is added ONCE, and only when `deps` does not already name it:
    `formal/build.py` passes a list that already carries `libc.so.6`, and a
    second entry here is a `.dynamic` one entry longer than the `.got` layout
    `compute_got_addrs` computed from the first list.

    Order is the caller's: the C library goes last, which is where `ld` puts it
    and where an executable's single entry already was.
    """
    out = list(deps or [])
    if has_externs and lib_name not in out:
        out.append(lib_name)
    return out


def _dt_string_names(data: bytes, path: str, tag: int) -> list:
    """The `.dynstr` strings `data`'s `.dynamic` carries under `tag`, in order.

    The one walk behind `dt_needed_names` and `dt_runpath_names`: both are a
    repeated tag whose values are offsets into the same string table, found
    through `PT_DYNAMIC` and translated through the `PT_LOAD` that maps it —
    two copies of that walk would be two chances for one of them to read the
    wrong segment. An image with no `PT_DYNAMIC` (an executable built with
    nothing to bind through) carries neither and returns `[]`.
    """
    head = _read_header(data, path)
    if not any(p[0] == PT_DYNAMIC for p in _program_headers(data, head)):
        return []
    dyn = _dyn_entries(data, head)
    strs = _at_vaddr(data, head, dyn_tag(dyn, DT_STRTAB),
                     dyn_tag(dyn, DT_STRSZ))
    return [_st_name(strs, off) for t, off in dyn if t == tag]


def dt_needed_names(data: bytes, path: str = "<image>") -> list:
    """The `DT_NEEDED` names of the ELF image `data`, read back from the file.

    The reader half of `elf_needed`: it walks the image's own `.dynamic` (found
    through `PT_DYNAMIC`) and decodes each `DT_NEEDED` value as an offset into
    the `.dynstr` that `DT_STRTAB` points at, through the PT_LOAD that maps it.
    Returns the names in file order, which is the order `elf_needed` gives them.
    An image with no `PT_DYNAMIC` (an executable built with nothing to bind
    through) has no `DT_NEEDED` and returns `[]`.
    """
    return _dt_string_names(data, path, DT_NEEDED)


def dt_runpath_names(data: bytes, path: str = "<image>") -> list:
    """The `DT_RUNPATH` directories of the ELF image `data`, read back.

    The reader half of the `runpaths` argument to `build_elf` /
    `build_elf_dylib`: the directories the loader searches for this image's
    direct `DT_NEEDED`s, in order. The ELF counterpart of a Mach-O image's
    `LC_RPATH` commands (`macho_linker.load_rpaths`), and the read that tells
    a caller whether the loader can find a library the image names — a
    `DT_NEEDED` whose file is in none of these directories and no system
    directory is a launch-time "cannot open shared object file".

    Each dynamic tag's value is a COLON-SEPARATED list (the gABI string `ld`
    writes for `-rpath a -rpath b`), so it is split on ':' here. A writer that
    put one directory per tag instead would leave the loader seeing only the
    last tag (glibc keeps one `l_info[DT_RUNPATH]` slot), which is why the
    split belongs on the READ side too and the list is not assumed to be one
    directory per entry. Returns `[]` for an image with no `PT_DYNAMIC` or no
    search path.
    """
    out = []
    for value in _dt_string_names(data, path, DT_RUNPATH):
        out.extend(p for p in value.split(":") if p)
    return out


def elf_interp_name(data: bytes, path: str = "<image>") -> str:
    """The `PT_INTERP` loader path of the ELF image `data`, read from the file.

    The reader half of the PT_INTERP segment `build_elf` writes for a dynamic
    executable: the ONE program header the kernel itself acts on, naming the
    file it must run instead of jumping to this image's entry. Read from the
    segment's own file offset (the kernel reads it the same way), as the
    NUL-terminated string it is written as. Returns `""` when the image
    carries no PT_INTERP — a static executable, which needs no loader, or a
    shared object, which a loader maps rather than executes.
    """
    head = _read_header(data, path)
    for p_type, _flags, p_offset, _p_vaddr, p_filesz, _memsz in \
            _program_headers(data, head):
        if p_type != PT_INTERP:
            continue
        raw = data[p_offset:p_offset + p_filesz]
        return raw.split(b"\0", 1)[0].decode("utf-8", "replace")
    return ""


def build_elf_dylib(code: bytes, base_addr: int = DYLIB_BASE,
                    exports: list = None, soname: str = None,
                    external_syms: list = None, deps: list = None,
                    globals_image=None, namespace: bool = False,
                    mod_init_addrs: list = None,
                    runpaths: list = None) -> bytes:
    """An x86-64 `ET_DYN` shared object around `code`.

    **The ELF counterpart of `formal/macho_linker.py::build_macho_dylib`, and
    the thing whose absence made `fmt="elf"` unbuildable for any module.** The
    export table is the SAME information `build_macho_dylib` writes into its
    trie — a name and an address per export — so what differs is the container
    and nothing else; `exports` is that list, read once here and once there.

    Three things an `ET_EXEC` does not have and a shared object must:

      * a `DT_SONAME` carrying `soname`, which is how a consumer names it in its
        own `DT_NEEDED` and how the loader records what it opened;
      * an export table — `STB_GLOBAL`/`STT_FUNC` entries in `.dynsym` with the
        real `st_value`, which is what `elf_dylib_exports` reads back;
      * a `.hash`, because the loader looks a name up by hashing it and a
        library with no hash table exports nothing a dynamic linker can find.

    **No `.plt`, and that is not an omission.** A `PLT` exists so a call to an
    undefined function can be redirected lazily, which needs the call site to
    name a per-symbol stub. This backend's ELF extern form is `call [rip+disp32]`
    through a `.got` slot the loader fills with `R_X86_64_GLOB_DAT`, and a
    GOT slot resolves a FUNCTION symbol exactly as it resolves `printf` — so the
    same six bytes and the same relocation serve both, and a module export is
    bound by the same mechanism as an extern. A `.plt` here would be a second
    mechanism for one job.

    `deps` are the SONAMEs of the libraries this one links, one `DT_NEEDED`
    each, in the order given. `libc.so.6` is added when there is anything to
    bind through it, and a `DT_NEEDED` per dependency is the whole difference
    from an executable's single one: an image whose `.dynstr` carries a module's
    exported symbol with no `DT_NEEDED` naming a provider is the silent wrong
    image this function exists to stop producing. `runpaths` are the
    directories those files live in, written as `DT_RUNPATH` — the loader
    searches them for this object's direct dependencies, and a dependency in
    the CAS or the imports cache is in no system directory, so without them
    the object names libraries the loader cannot open (see `_dynamic_tags`).

    `base_addr` is where the code is emitted AND where the PT_LOAD maps it, for
    the reason `DYLIB_BASE` gives.

    `namespace=True` is a library whose EMPTY export table is the design rather
    than a mistake — `formal/build.py::_namespace_library`'s package
    `__init__`, whose API is re-exported from libraries already on the link
    line. The default refuses an empty table because that is nearly always a
    build that lost its API, and a `.so` with no exports is an image that loads
    and provides nothing, which is the one outcome worse than refusing.

    `mod_init_addrs` are the ADDRESSES of the functions the LOADER must run when
    it loads this object — the module body's wrapper, one per source file that
    had one, in that order — and they become the `.init_array` the
    `DT_INIT_ARRAY`/`DT_INIT_ARRAYSZ` pair points at, each entry with an
    R_X86_64_RELATIVE relocation so the loader's load bias is added to the
    stored link-time address before it calls through it. This is the ELF counterpart
    of the `__TEXT,__init_offsets` array
    `formal/macho_linker.py::build_macho_dylib` writes, and it exists for the
    same reason: a library with a module body needs an entry point that runs at
    load, and without one the body compiles to a function nothing calls. Empty —
    the ordinary case — writes no array and no dynamic tags, so an image without
    a module body is byte-for-byte what it was before this argument existed.
    """
    exports = list(exports or [])
    if not exports and not namespace:
        raise ValueError("an ELF shared object with no exported symbols "
                         "provides nothing; the module's API decides this, and "
                         "a package whose API is re-exported from its "
                         "submodules says so with namespace=True")
    if not soname:
        raise ValueError("an ELF shared object needs a DT_SONAME; the name a "
                         "consumer records in its own DT_NEEDED is this "
                         "library's identity and it is not derivable here")
    external_syms = _external_sym_order(external_syms)
    needed = elf_needed(deps, bool(external_syms))
    gblob = b"" if globals_image is None else bytes(globals_image.blob)
    # One pointer per entry, in the order given, verbatim: the emitters report
    # ADDRESSES (`Assembler.label` records `org + len(text)`), and the word
    # written here is that link-time address. The loader calls through the
    # stored word, so `relative_slots` below gives every slot its
    # R_X86_64_RELATIVE relocation (addend = the word) — the bias is added
    # by the loader when it applies the relocation, before it calls.
    init_array = b"".join(struct.pack("<Q", int(addr))
                          for addr in (mod_init_addrs or []))

    lay = _layout(len(code), external_syms, needed, soname, exports, len(gblob),
                  len(init_array), runpaths=runpaths)
    dynstr_data, str_offsets = _sym_name_offsets(lay["names"])
    syms = [(sym, 0, STT_NOTYPE, _STN_UNDEF) for sym in external_syms]
    # The export's `entry` is an address in the code emitter's own space, which
    # is this library's `base_addr` plus an offset — so it is written straight
    # into `st_value` and the loader adds its load bias (`l_addr`) when it
    # resolves the name. The Mach-O trie subtracts `TEXT_BASE` because it
    # stores an OFFSET; an ELF `st_value` is a link-time address, and the
    # defining symbol must NOT be `SHN_ABS` or that bias is skipped (see
    # `_SHNDX_DEFINED`).
    syms.extend((e["symbol"], e["entry"], STT_FUNC, _SHNDX_DEFINED)
                for e in exports)
    dynsym_data = _build_dynsym(syms, str_offsets)
    hash_data = _build_hash([s[0] for s in syms])
    # `sym_index` is what `r_info` packs, and it indexes `.dynsym`, so the
    # undefined symbols keep indices 1..n whether or not there are exports
    # after them.
    sym_index = {s: i + 1 for i, s in enumerate(external_syms)}
    got_slots = [(sym, base_addr + lay["got_off"] + i * _GOTSLOT)
                 for i, sym in enumerate(external_syms)]
    relative_slots = [(base_addr + lay["init_array_off"] + i * _PTRSZ,
                       int(addr))
                      for i, addr in enumerate(mod_init_addrs or [])]
    rela_data = _build_rela_dyn(got_slots, sym_index, relative_slots)
    dynamic_data = _dynamic_for(lay, str_offsets, base_addr, needed, soname)
    lay["vaddr"] = base_addr
    return _assemble(lay, code, dynstr_data, dynsym_data, dynamic_data,
                     rela_data, gblob, ET_DYN, base_addr, hash_data,
                     init_array)
