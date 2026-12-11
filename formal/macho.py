#!/usr/bin/env python3
"""Mach-O64 binary builder for macOS (arm64 and x86-64).

Mach-O is the native executable format for macOS. It's simpler than ELF:
- 32-byte header
- LOAD_COMMAND entries for segments
- __TEXT segment for code (executable)
- __DATA segment for data (read-only for our purposes)
- LC_MAIN for entry point

Unlike ELF, Mach-O doesn't require a separate loader for arm64 on macOS.
The OS kernel loads and executes Mach-O binaries directly. The x86-64
variant is the same image with a different cpu type and stub geometry (see
formal/macho_linker.py's `arch` parameter); on Apple Silicon it runs under
Rosetta 2, transparently, the same way a clang `-arch x86_64` binary does.
"""

import os
import struct
import tempfile


# Mach-O constants
MH_MAGIC_64 = 0xFEEDFACF
MH_CIGAM_64 = 0xCFFAEDFE
MH_MAGIC = 0xFEEDFACE
MH_CIGAM = 0xCEFAEDFE

MH_EXECUTE = 2
MH_DYLIB = 6

CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64_ALL = 0x00000003

LC_SEGMENT_64 = 0x19
LC_MAIN = 0x80000028
LC_LOAD_DYLIB = 0x0C
LC_SYMTAB = 0x02
LC_UUID = 0x1B
LC_SOURCE_VERSION = 0x2A
LC_UNIXTHREAD = 0x05

ARM_THREAD_STATE64 = 4
ARM_THREAD_STATE64_COUNT = 32

# `<mach-o/loader.h>`'s `MH_*` flags. These three were aliased onto other
# flags — `MH_TWOLEVEL` was `0x00800000` (which is `MH_HAS_TLV_DESCRIPTORS`),
# and `MH_BIND_AT_LOAD`/`MH_DEAD_STRIPPABLE_DYLIB` were two more offsets into
# the wrong bits — so a caller that used them wrote a flag the image's real
# header does not mean. The values are the header's.
MH_TWOLEVEL = 0x00000080
MH_NOUNDEFS = 0x00000001
MH_BIND_AT_LOAD = 0x00000008
MH_DEAD_STRIPPABLE_DYLIB = 0x00400000


def _build_segment_64(
    segname: str,
    vmaddr: int,
    vmsize: int,
    fileoff: int,
    filesize: int,
    maxprot: int,
    initprot: int,
    nsects: int = 0,
    flags: int = 0,
) -> bytes:
    """Build a LC_SEGMENT_64 load command.
    
    Layout:
    - cmd (4 bytes)
    - cmdsize (4 bytes)
    - segname (16 bytes, null-padded)
    - vmaddr (8 bytes)
    - vmsize (8 bytes)
    - fileoff (8 bytes)
    - filesize (8 bytes)
    - maxprot (4 bytes)
    - initprot (4 bytes)
    - nsects (4 bytes)
    - flags (4 bytes)
    """
    # cmdsize = cmd + cmdsize + segname + vmaddr + vmsize + fileoff + filesize + maxprot + initprot + nsects + flags
    # Plus nsects * 80 bytes for section_64 records (each is exactly 80 bytes).
    if nsects:
        raise ValueError(
            "section_64 records are not implemented here; "
            "use formal.macho_linker (emits full section headers)")
    section_data_size = nsects * 80
    cmdsize = 4 + 4 + 16 + 8 + 8 + 8 + 8 + 4 + 4 + 4 + 4 + section_data_size
    segname_bytes = segname.encode('ascii')[:16].ljust(16, b'\x00')

    buf = bytearray()
    buf.extend(struct.pack('<I', LC_SEGMENT_64))  # cmd
    buf.extend(struct.pack('<I', cmdsize))  # cmdsize
    buf.extend(segname_bytes)  # segname
    buf.extend(struct.pack('<Q', vmaddr))  # vmaddr
    buf.extend(struct.pack('<Q', vmsize))  # vmsize
    buf.extend(struct.pack('<Q', fileoff))  # fileoff
    buf.extend(struct.pack('<Q', filesize))  # filesize
    buf.extend(struct.pack('<I', maxprot))  # maxprot
    buf.extend(struct.pack('<I', initprot))  # initprot
    buf.extend(struct.pack('<I', nsects))  # nsects
    buf.extend(struct.pack('<I', flags))  # flags
    return bytes(buf)


def _build_main_entry(entryoff: int, stacksize: int = 0) -> bytes:
    """Build a LC_MAIN load command.
    
    Layout:
    - cmd (4 bytes)
    - cmdsize (4 bytes)
    - entryoff (8 bytes)
    - stacksize (8 bytes)
    """
    cmdsize = 4 + 4 + 8 + 8  # 24 bytes
    buf = bytearray()
    buf.extend(struct.pack('<I', LC_MAIN))  # cmd
    buf.extend(struct.pack('<I', cmdsize))  # cmdsize
    buf.extend(struct.pack('<Q', entryoff))  # entryoff
    buf.extend(struct.pack('<Q', stacksize))  # stacksize
    return bytes(buf)


def _build_load_dylib(path: str, timestamp: int = 0, current_version: int = 0, compatibility_version: int = 0) -> bytes:
    """Build a LC_LOAD_DYLIB load command.
    
    Layout:
    - cmd (4 bytes)
    - cmdsize (4 bytes)
    - name (offset, 4 bytes)
    - timestamp (4 bytes)
    - current_version (4 bytes)
    - compatibility_version (4 bytes)
    """
    name_offset = 4 + 4 + 4 + 4 + 4 + 4  # cmd + cmdsize + name + timestamp + current_version + compat_version
    cmdsize = name_offset + len(path.encode('ascii')) + 1  # +1 for null terminator
    cmdsize = (cmdsize + 7) & ~7  # align to 8 bytes
    
    buf = bytearray()
    buf.extend(struct.pack('<I', LC_LOAD_DYLIB))  # cmd
    buf.extend(struct.pack('<I', cmdsize))  # cmdsize
    buf.extend(struct.pack('<I', name_offset))  # name (offset)
    buf.extend(struct.pack('<I', timestamp))  # timestamp
    buf.extend(struct.pack('<I', current_version))  # current_version
    buf.extend(struct.pack('<I', compatibility_version))  # compatibility_version
    buf.extend(path.encode('ascii'))
    buf.extend(b'\x00')  # null terminator
    # Pad to alignment
    while len(buf) % 8 != 0:
        buf.extend(b'\x00')
    return bytes(buf)


def build_macho(
    code: bytes,
    external_syms: list[str] | None = None,
    arch: str = "arm64",
    dylibs: list | None = None,
    globals_image=None,
) -> bytes:
    """Build a Mach-O-64 executable for `arch` from scratch.

    This builds the Mach-O binary from scratch without templates. The entry
    offset comes from formal.macho_linker's layout constants (see
    executable_entry_offset), not from a literal here, so `code` must have been
    compiled for the matching base address.

    `globals_image` is a `formal.model.GlobalDataImage` or None; non-None adds
    the writable `__DATA` segment the module-global slots live in. It is passed
    through to both builders rather than handled here because the segment's
    presence changes `sizeofcmds` and therefore the entry offset, which each
    builder derives for itself — routing it through one place would put the
    decision here and the arithmetic in two places that must agree.
    """
    if external_syms is None:
        external_syms = []

    if external_syms:
        import sys
        print(f"DEBUG build_macho: external_syms={external_syms}", file=sys.stderr)
        print(f"DEBUG build_macho: dylibs={[d['install_name'] for d in (dylibs or [])]}", file=sys.stderr)
        print(f"DEBUG build_macho: dylibs symbols={[list(d.get('symbols', []))[:5] for d in (dylibs or [])]}", file=sys.stderr)
        # External symbols: build __stubs + __got + LC_LOAD_DYLIB + bind.
        # The call instructions in `code` must already point at the real stub
        # vmaddrs (see compute_macho_got_addrs + asm.resolve_extern).
        from formal.macho_linker import build_macho_executable_extern
        return build_macho_executable_extern(code, external_syms, arch,
                                             dylibs=dylibs,
                                             globals_image=globals_image)

    from formal.macho_linker import build_macho_executable

    # The entry offset is the linker's to decide (it is derived from the load
    # command list plus the slack post-hoc codesigning needs) — the caller only
    # has to have emitted `code` for that same offset, which it learns from
    # NOEXTERN_ENTRYOFF / EXTERN_ENTRYOFF before compiling.
    return build_macho_executable(code, arch, globals_image=globals_image)


def compute_macho_got_addrs(code_size: int, external_syms: list[str],
                            vaddr: int = 0x100000000,
                            arch: str = "arm64",
                            entryoff: int = None) -> dict[str, int]:
    """Compute the absolute vmaddr of each symbol's __TEXT,__stubs stub.

    The extern executable links libSystem; each call site branches to a stub
    that jumps through a __DATA_CONST,__got slot. Returns a
    {symbol: stub_vmaddr} map for the assembler's resolve_extern to backpatch.
    """
    if not external_syms:
        return {}
    from formal.macho_linker import externer_layout
    return externer_layout(code_size, external_syms, arch,
                           entryoff)["stub_addrs"]


def macho_uuid_offset(binary: bytes) -> int | None:
    """The offset of the 16-byte payload of a linked image's `LC_UUID`.

    `ld64` stamps a RANDOM uuid on every link, which makes two builds of one
    input differ (and makes the ad-hoc identifier differ too). This backend's
    contract is that the uuid is a function of the image's own bytes
    (`macho_linker._stamp_content_uuid`), so the system-link path zeroes the
    field and re-derives it after linking, before signing.

    `None` when the bytes are not a thin 64-bit Mach-O or carry no LC_UUID.
    """
    import struct
    if len(binary) < 32:
        return None
    magic, _cpu, _sub, _ftype, ncmds, _sizeofcmds, _flags, _res = \
        struct.unpack_from('<IiiIIIII', binary, 0)
    if magic != 0xFEEDFACF:
        return None
    off = 32
    for _ in range(ncmds):
        if off + 8 > len(binary):
            return None
        cmd, cmdsize = struct.unpack_from('<II', binary, off)
        if cmdsize < 8:
            return None
        if cmd == 0x1B:                     # LC_UUID
            return off + 8
        off += cmdsize
    return None


def macho_section_extent(binary: bytes, sectname: bytes):
    """`(vmaddr, size, fileoff)` of a linked Mach-O image's section, or None.

    The bytes of the section are `binary[fileoff:fileoff + size]` in the
    linked file, which is what the system linker WROTE: relocations applied,
    stubs and page deltas resolved. `None` when the bytes are not a thin
    64-bit Mach-O or carry no section of that name.
    """
    import struct
    if len(binary) < 32:
        return None
    magic, _cpu, _sub, _ftype, ncmds, _sizeofcmds, _flags, _res = \
        struct.unpack_from('<IiiIIIII', binary, 0)
    if magic != 0xFEEDFACF:
        return None
    off = 32
    for _ in range(ncmds):
        if off + 8 > len(binary):
            return None
        cmd, cmdsize = struct.unpack_from('<II', binary, off)
        if cmdsize < 8:
            return None
        if cmd == 0x19:                     # LC_SEGMENT_64
            nsects = struct.unpack_from('<I', binary, off + 64)[0]
            soff = off + 72
            for _s in range(nsects):
                if soff + 80 > len(binary):
                    return None
                name = binary[soff:soff + 16].split(b'\0', 1)[0]
                if name == sectname:
                    addr, size = struct.unpack_from('<QQ', binary, soff + 32)
                    fileoff = struct.unpack_from('<I', binary, soff + 48)[0]
                    return addr, size, fileoff
                soff += 80
        off += cmdsize
    return None


def macho_section_vmaddr(binary: bytes, sectname: bytes) -> int | None:
    """The vmaddr of a linked Mach-O image's section named `sectname`.

    The codegen emits for an ASSUMED code address (`extern_entry_offset` in the
    old custom writer's layout), but ld64 chooses the size of the header and
    load commands, so `__text` lands a few hundred bytes from where the emit
    expected it — and the x86-64 backend's absolute references and both
    backends' page deltas to `GLOBALS_VM` are computed from that address. The
    build therefore links once, asks this for the real address, and re-emits
    at it when the two differ (a plain executable has no relocations for its
    own absolute immediates: the code is emitted non-PIE for exactly that
    reason).

    `None` when the bytes are not a thin 64-bit Mach-O or carry no section of
    that name — the caller then keeps the assumed address.
    """
    extent = macho_section_extent(binary, sectname)
    return None if extent is None else extent[0]


def macho_text_vmaddr(binary: bytes) -> int | None:
    """The vmaddr of a linked Mach-O image's `__TEXT,__text` section."""
    return macho_section_vmaddr(binary, b'__text')


def build_macho_from_object(
    obj_bytes: bytes,
    external_syms: list[str] | None = None,
    arch: str = "arm64",
    dylibs: list | None = None,
    entry: str = "__module_body__",
    data_base: int = None,
) -> bytes:
    """Build a Mach-O executable by linking an object file with the system linker.

    This replaces the manual Mach-O linker (build_macho_executable_extern) by
    using clang/ld64 for final linking, exactly like the gimple backend does.
    """
    if external_syms is None:
        external_syms = []
    if dylibs is None:
        dylibs = []

    # Write object file to temp location
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".o", delete=False) as f:
        obj_path = f.name
        f.write(obj_bytes)

    try:
        # Output executable path
        with tempfile.NamedTemporaryFile(suffix=".aout", delete=False) as f:
            output_path = f.name

        # Convert dylibs to format expected by link_with_clang
        # Pass the full dylib info including the actual path
        link_dylibs = []
        for d in dylibs:
            link_dylibs.append({
                "install_name": d["install_name"],
                "path": d.get("path"),
                "symbols": d.get("symbols", set())
            })

        # Import and call the system linker
        from formal.link import link_with_clang, get_runtime_object_path
        runtime_obj = get_runtime_object_path(arch)
        # The entry is ALREADY the Mach-O symbol name (with leading underscore)
        # because `formal/build.py` applies `macho_symbol_name()` before passing.
        # `link_with_clang` passes it to ld64 verbatim (`-e,<name>`, no extra underscore).
        link_with_clang([obj_path], output_path, link_dylibs,
                        entry, arch, runtime_obj,
                        data_base=data_base)

        # Read the linked binary
        with open(output_path, "rb") as f:
            binary = bytearray(f.read())
        # The uuid is the image's CONTENT identity (`ld64` hashes the output;
        # this backend's contract, see `_stamp_content_uuid`). The system
        # linker stamps a random one per link, so a rebuild of one input
        # differed from the first and so did the ad-hoc identifier.
        from formal.macho_linker import _stamp_content_uuid
        _uuid_at = macho_uuid_offset(bytes(binary))
        if _uuid_at is not None:
            _stamp_content_uuid(binary, _uuid_at)
        return bytes(binary)
    finally:
        # Clean up temp files
        try:
            os.unlink(obj_path)
        except OSError:
            pass
        try:
            os.unlink(output_path)
        except OSError:
            pass


def build_macho_dylib_from_object(
    obj_bytes: bytes,
    external_syms: list[str] | None = None,
    arch: str = "arm64",
    dylibs: list | None = None,
    install_name: str = "",
    exports: list | None = None,
    deps: list | None = None,
    dep_syms: dict | None = None,
    globals_image=None,
    mod_init_addrs: list | None = None,
    mod_init_syms: list | None = None,
    data_base: int = None,
    code: bytes = None,  # Raw code bytes for manual linker
    base_addr: int = 0x100001000,  # Base address for manual linker
) -> bytes:
    """Build a Mach-O dylib.
    
    If `code` and `base_addr` are provided, uses the manual Mach-O linker
    (build_macho_dylib) which properly handles __init_offsets for module
    initializers. Otherwise falls back to system linker.
    """
    if external_syms is None:
        external_syms = []
    if dylibs is None:
        dylibs = []
    if exports is None:
        exports = []
    if deps is None:
        deps = []
    if dep_syms is None:
        dep_syms = {}
    if mod_init_addrs is None:
        mod_init_addrs = []
    if mod_init_syms is None:
        mod_init_syms = []

    # Use manual Mach-O linker if code bytes are provided
    if code is not None:
        from formal.macho_linker import build_macho_dylib
        # Convert dylibs to deps format expected by manual linker
        dep_install = []
        for d in (dylibs or []):
            dep_install.append(d["install_name"])
        binary = build_macho_dylib(
            code=code,
            base_addr=base_addr,
            exports=exports,
            install_name=install_name,
            arch=arch,
            external_syms=external_syms,
            entryoff=None,  # dylibs don't have an entry point
            deps=dep_install,
            dep_syms=dep_syms,
            globals_image=globals_image,
            mod_init_addrs=mod_init_addrs,
        )
        return binary

    # Fall back to system linker
    # Write object file to temp location
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".o", delete=False) as f:
        obj_path = f.name
        f.write(obj_bytes)

    try:
        # Output dylib path
        with tempfile.NamedTemporaryFile(suffix=".dylib", delete=False) as f:
            output_path = f.name

        # Convert dylibs to format expected by link_with_clang
        link_dylibs = []
        for d in dylibs:
            link_dylibs.append({
                "install_name": d["install_name"],
                "path": d.get("path"),
                "symbols": d.get("symbols", set())
            })

        # Import and call the system linker
        from formal.link import link_with_clang, get_runtime_object_path, link_dylib_with_clang
        runtime_obj = get_runtime_object_path(arch, for_dylib=True)
        link_dylib_with_clang([obj_path], output_path, link_dylibs, install_name, arch, runtime_obj, exports, mod_init_addrs, mod_init_syms, data_base)

        # Read the linked binary
        with open(output_path, "rb") as f:
            binary = bytearray(f.read())
        # Content-derived uuid, exactly as the executable path (see there).
        from formal.macho_linker import _stamp_content_uuid
        _uuid_at = macho_uuid_offset(bytes(binary))
        if _uuid_at is not None:
            _stamp_content_uuid(binary, _uuid_at)
        return bytes(binary)
    finally:
        # Clean up temp files
        try:
            os.unlink(obj_path)
        except OSError:
            pass
        try:
            os.unlink(output_path)
        except OSError:
            pass

