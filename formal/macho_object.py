"""Mach-O object file (MH_OBJECT) emitter for the formal backend.

Emits relocatable object files that can be linked by ld64/clang.
Follows the standard Mach-O object file format used by clang:
- Single segment containing all sections
- Sections: __text, __data, __bss, __compact_unwind
- External calls use BR26 relocations directly to undefined symbols
- No __stubs or __got sections in object files (linker creates them)
"""

import struct
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field
from enum import IntEnum

# Mach-O constants
MH_MAGIC_64 = 0xFEEDFACF
MH_OBJECT = 1
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64_ALL = 0x00000000
CPU_TYPE_X86_64 = 0x01000007
CPU_SUBTYPE_X86_64_ALL = 0x00000003

# Load commands
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x02
LC_DYSYMTAB = 0x0B
LC_BUILD_VERSION = 0x32
LC_UUID = 0x1B

# Section types
S_REGULAR = 0x0
S_ZEROFILL = 0x1
S_CSTRING_LITERALS = 0x2
S_4BYTE_LITERALS = 0x3
S_8BYTE_LITERALS = 0x4
S_LITERAL_POINTERS = 0x5
S_NON_LAZY_SYMBOL_POINTERS = 0x6
S_LAZY_SYMBOL_POINTERS = 0x7
S_SYMBOL_STUBS = 0x8
S_MOD_INIT_FUNC_POINTERS = 0x9
S_INIT_FUNC_OFFSETS = 0x16

# Section attributes
S_ATTR_PURE_INSTRUCTIONS = 0x80000000
S_ATTR_SOME_INSTRUCTIONS = 0x00000400
S_ATTR_DEBUG = 0x02000000
S_ATTR_LOC_RELOC = 0x00000100
S_ATTR_EXT_RELOC = 0x00000200

# Symbol table flags
N_UNDF = 0x0
N_ABS = 0x2
N_SECT = 0xE
N_PBUD = 0xC
N_INDR = 0xA
N_EXT = 0x01
N_TYPE = 0x1E

# ARM64 relocation types
class Arm64Reloc(IntEnum):
    UNSIGNED = 0        # 32-bit absolute
    SUBTRACTOR = 1      # subtract symbol
    BRANCH26 = 2        # 26-bit branch (B/BL)
    PAGE21 = 3          # 21-bit page (ADRP)
    PAGEOFF12 = 4       # 12-bit page offset (LDR/STR)
    GOT_LOAD_PAGE21 = 5 # GOT page (ADRP)
    GOT_LOAD_PAGEOFF12 = 6 # GOT page offset (LDR)
    POINTER_TO_GOT = 7  # pointer into GOT
    EXTENDED = 8        # extended relocation (more bits)

# x86_64 relocation types (Mach-O)
class X86_64Reloc(IntEnum):
    UNSIGNED = 0        # 32-bit absolute
    SIGNED = 1          # 32-bit signed (RIP-relative)
    BRANCH = 2          # 32-bit branch
    GOT_LOAD = 3        # GOT load
    GOT = 4             # GOT
    SUBTRACTOR = 5      # subtractor
    SIGNED_14 = 6       # 14-bit signed
    SIGNED_22 = 7       # 22-bit signed
    SIGNED_32 = 8       # 32-bit signed
    BRANCH26 = 9        # 26-bit branch

@dataclass
class Section:
    """Mach-O section.

    `segname` is the SEGMENT the section belongs to, and it is what makes a
    data section possible at all: the object writer used to emit every
    section under `__TEXT`, so an added `__data` was written into the file but
    never described by any load command and the linker never saw it (measured:
    `ld: n_sect=2 for symbol '__mojo_data_start' out of bounds`, and before
    that symbol existed the section simply vanished). The formal data image
    lives in `__DATA`, so it needs its own segment command."""
    name: str
    segname: str = "__TEXT"
    addr: int = 0
    size: int = 0
    offset: int = 0
    align: int = 2  # 2^align
    reloff: int = 0
    nreloc: int = 0
    flags: int = 0
    type: int = S_REGULAR
    data: bytes = b""
    relocations: List['Relocation'] = field(default_factory=list)


def _section_64_bytes(sect: Section, segname: bytes) -> bytes:
    """The 80-byte `section_64` header for `sect`, in `segname`.

    `section_64.flags` is ONE word: the section TYPE in its low byte and the
    attribute bits above it (`S_REGULAR`, `S_MOD_INIT_FUNC_POINTERS`,
    `S_INIT_FUNC_OFFSETS`, ... in <mach-o/loader.h>). `Section` keeps the two
    apart, `type` and `flags` being attributes only, so the word is their OR.
    The field after `flags` is `reserved1`, NOT the type: packing `sect.type`
    there wrote every section as `S_REGULAR` (the type was lost, and 9 landed in
    reserved1), and a `__DATA,__mod_init_func` the loader was meant to run was
    parsed, linked, and never called. Measured on the `printf` dylib: the
    `__mod_init_func` header read flags 0x0 from the system linker's output
    while `DYLD_PRINT_INITIALIZERS` listed no initializer from it.
    """
    name = sect.name.encode()
    return struct.pack(
        "<16s16sQQIIIIIIII",
        name.ljust(16, b"\0"), segname.ljust(16, b"\0"),
        sect.addr, sect.size, sect.offset, sect.align,
        sect.reloff, sect.nreloc,
        (sect.flags | sect.type) & 0xFFFFFFFF,
        0, 0, 0)  # reserved1, reserved2, reserved3 (section_64 is 80 bytes)


@dataclass
class Relocation:
    """Mach-O relocation entry."""
    r_address: int      # offset in section
    r_symbolnum: int    # symbol index (0 = local)
    r_pcrel: bool = True
    r_length: int = 2   # 0=byte, 1=word, 2=dword, 3=qword
    r_extern: bool = True
    r_type: Arm64Reloc = Arm64Reloc.UNSIGNED
    r_scattered: bool = False

@dataclass
class Symbol:
    """Mach-O symbol table entry (nlist_64)."""
    name: str
    type: int = N_UNDF
    sect: int = 0       # section index (1-based)
    desc: int = 0
    value: int = 0
    extern: bool = True

# Section indices (1-based for symbol table)
SECT_TEXT = 1
SECT_DATA = 2
SECT_BSS = 3
SECT_UNWIND = 4

class MachOObjectBuilder:
    """Builds a Mach-O MH_OBJECT file for arm64.
    
    Uses the standard clang object file layout:
    - Single segment (unnamed) containing all sections
    - Sections: __text, __data, __bss, __compact_unwind
    - External calls use BR26 relocations directly to undefined symbols
    - No __stubs or __got sections (linker creates them)
    """
    
    def __init__(self, arch: str = "arm64"):
        self.arch = arch
        self.sections: List[Section] = []
        self.symbols: List[Symbol] = []
        self.section_map: Dict[str, int] = {}  # name -> index (1-based)
        self.symbol_map: Dict[str, int] = {}   # name -> index (0-based)
        self._next_sym_idx = 0
        self._load_commands_cache: List[bytes] = []
        
        # Create standard sections in order
        self._create_standard_sections()
    
    def _create_standard_sections(self):
        """Create the standard sections in the order they appear in the segment."""
        # __text - executable code
        self.add_section(Section(
            name="__text",
            type=S_REGULAR,
            flags=S_ATTR_PURE_INSTRUCTIONS | S_ATTR_SOME_INSTRUCTIONS,
            align=2,  # 4-byte alignment
        ))
    
    def add_section(self, section: Section) -> int:
        """Add a section, return its 1-based index."""
        self.section_map[section.name] = len(self.sections) + 1
        self.sections.append(section)
        return self.section_map[section.name]
    
    def add_mod_init_func(self, init_symbols: List[str]):
        """Add a __mod_init_func section with pointers to initializer functions.
        
        Args:
            init_symbols: List of symbol names (Mach-O names with leading underscore)
                         that should be called as initializers.
        """
        if not init_symbols:
            return
        import sys
        print(f"DEBUG add_mod_init_func: adding {len(init_symbols)} symbols: {init_symbols}", file=sys.stderr)
        
        # Create the __mod_init_func section
        # Type: S_MOD_INIT_FUNC_POINTERS (0x9)
        # Flags: S_ATTR_LOC_RELOC | S_ATTR_EXT_RELOC (needs relocation)
        # Each entry is a pointer (8 bytes on x86_64, 8 bytes on arm64)
        ptr_size = 8  # 64-bit pointers for both arch
        # `__DATA,__mod_init_func`, which is where ld64 and dyld look for a
        # module's initializer array. The segment was left to the default
        # (`__TEXT`) because a section's segment did not exist as a field
        # before this writer learned to describe one, and an array of ABSOLUTE
        # function pointers in the text segment is exactly the relocations
        # ld64 rejects with "Found illegal text-relocations".
        section = Section(
            name="__mod_init_func",
            segname="__DATA",
            type=S_MOD_INIT_FUNC_POINTERS,
            flags=S_ATTR_LOC_RELOC | S_ATTR_EXT_RELOC,
            align=3,  # 8-byte alignment
        )
        sect_idx = self.add_section(section)
        
        # Add relocations for each initializer function pointer
        for i, sym_name in enumerate(init_symbols):
            # The data will be filled with zeros initially, relocations will fix it
            section.data += b'\x00' * ptr_size
            section.size = len(section.data)
            
            # Add a relocation for this pointer
            # The relocation points to the symbol at offset i * ptr_size
            if self.arch == "x86_64":
                from formal.macho_object import X86_64Reloc
                reloc_type = X86_64Reloc.UNSIGNED
            else:
                from formal.macho_object import Arm64Reloc
                reloc_type = Arm64Reloc.UNSIGNED
            
            self.add_relocation("__mod_init_func", Relocation(
                r_address=i * ptr_size,
                r_symbolnum=0,  # Will be resolved by symbol name
                r_pcrel=False,
                r_length=3,  # 64-bit (2^3 = 8 bytes)
                r_extern=True,
                r_type=reloc_type
            ))
            # Store the symbol name for later resolution
            # We'll add the symbol if it doesn't exist
            if sym_name not in self.symbol_map:
                from formal.macho_object import Symbol, N_UNDF
                self.add_symbol(Symbol(
                    name=sym_name,
                    type=N_UNDF,
                    extern=True
                ))
            # Update the relocation's symbol index
            section.relocations[-1].r_symbolnum = self.get_symbol_index(sym_name)
    
    def get_section(self, name: str) -> Section:
        """Get section by name."""
        return self.sections[self.section_map[name] - 1]
    
    def add_symbol(self, symbol: Symbol) -> int:
        """Add a symbol, return its 0-based index."""
        idx = self._next_sym_idx
        self.symbols.append(symbol)
        self.symbol_map[symbol.name] = idx
        self._next_sym_idx += 1
        return idx
    
    def get_symbol_index(self, name: str) -> int:
        """Get 0-based symbol index."""
        return self.symbol_map[name]
    
    def emit_code(self, section_name: str, code: bytes):
        """Add code/data to a section."""
        sect = self.get_section(section_name)
        sect.data += code
        sect.size = len(sect.data)
    
    def add_relocation(self, section_name: str, reloc: Relocation):
        """Add a relocation to a section."""
        sect = self.get_section(section_name)
        sect.relocations.append(reloc)
        sect.nreloc = len(sect.relocations)
    
    def _remap_relocation_symbols(self):
        """Remap relocation symbol indices after symbol table is reordered.
        
        The _build_dysymtab_cmd method reorders symbols (locals, extdefs, undefs),
        so we need to update relocation symbol indices to match the new order.
        """
        if not hasattr(self, '_original_symbols'):
            return
        
        # Build mapping from old symbol name to new index
        name_to_new_idx = {sym.name: i for i, sym in enumerate(self.symbols)}
        
        # Update all relocations
        for sect in self.sections:
            for reloc in sect.relocations:
                if reloc.r_extern and reloc.r_symbolnum < len(self._original_symbols):
                    old_sym = self._original_symbols[reloc.r_symbolnum]
                    if old_sym.name in name_to_new_idx:
                        reloc.r_symbolnum = name_to_new_idx[old_sym.name]
    
    def build(self) -> bytes:
        """Build the complete Mach-O object file."""
        # Calculate layout
        self._layout()
        
        # Build load commands (now that layout is done)
        load_commands = self._load_commands()
        
        # Calculate total file size
        total_size = 32 + sum(len(cmd) for cmd in load_commands)
        for sect in self.sections:
            total_size = max(total_size, sect.offset + sect.size)
        for sect in self.sections:
            if sect.nreloc > 0:
                total_size = max(total_size, sect.reloff + sect.nreloc * 8)
        total_size = max(total_size, self._symtab_offset + self._nsyms * 24)
        total_size = max(total_size, self._strtab_offset + self._strtab_size)
        if hasattr(self, '_indirect_symbols'):
            total_size = max(total_size, self._indirectsymoff + len(self._indirect_symbols) * 4)
        
        # Add padding for safety
        total_size += 4096
        
        # Build file with pre-allocated buffer
        file = bytearray(total_size)
        
        # Store load commands for later use
        self._load_commands_cache = load_commands
        
        # Mach header
        self._write_header(file)
        
        # Load commands
        self._write_load_commands(file)
        
        # Section data
        self._write_section_data(file)
        
        # Relocations
        self._write_relocations(file)
        
        # Symbol table
        self._write_symtab(file)
        
        # Indirect symbol table
        if hasattr(self, '_indirect_symbols'):
            self._write_indirect_symtab(file)
        
        # Patch UUID
        self._patch_uuid(file)
        
        return bytes(file)
    
    def _layout(self):
        """Calculate offsets and addresses for all sections.
        
        Single segment layout (simplified for testing):
        - Header + load commands first (page aligned)
        - Then all sections sequentially in the segment
        """
        # Header + load commands come first - use fixed estimate
        header_and_cmds_size = 4096
        # Align first section to 16 bytes
        first_data_offset = (header_and_cmds_size + 15) & ~15
        
        # At most ONE address space for the whole object, laid out one SEGMENT
        # at a time. Both of the obvious alternatives are wrong: two segments
        # starting at 0 is rejected outright ("vm range of segment '__TEXT'
        # overlaps segment '__DATA'"), and a single running address over
        # `self.sections` interleaves the segments whenever a section was added
        # after another segment's was (a `__mod_init_func` in `__TEXT` added
        # after the data image starts OVERLAPPING it: measured, vmsize 0xd40
        # with `__DATA` at 0xce8). Laying each group out from the end of the
        # previous one keeps every segment's sections contiguous.
        current_offset = first_data_offset
        current_addr = 0
        seg_end: dict = {}

        for _segname, _sects in self._segment_groups():
            for sect in _sects:
                # Align section
                alignment = (1 << sect.align) - 1
                current_offset = (current_offset + alignment) & ~alignment
                current_addr = (current_addr + alignment) & ~alignment

                sect.offset = current_offset
                sect.addr = current_addr

                current_offset += sect.size
                current_addr += sect.size
            seg_end[_segname] = current_addr
        
        # Calculate relocation offsets (after all section data)
        reloc_offset = current_offset
        for sect in self.sections:
            if sect.nreloc > 0:
                sect.reloff = reloc_offset
                reloc_offset += sect.nreloc * 8  # 8 bytes per relocation
            else:
                sect.reloff = 0
        
        # Symbol table
        symtab_offset = reloc_offset
        strtab_offset = symtab_offset + len(self.symbols) * 16  # nlist_64 is 16 bytes
        strtab_size = self._calculate_strtab_size()
        
        # Store for header
        self._symtab_offset = symtab_offset
        self._nsyms = len(self.symbols)
        self._strtab_offset = strtab_offset
        self._strtab_size = strtab_size
        
        # A symbol's `n_value` is the ADDRESS it names, and callers pass the
        # offset within the symbol's own section (`label_offset`,
        # `text_offset`). Section addresses used to be the same numbers because
        # `__text` was section 1 at address 0; with a data section after it
        # they are not, and ld64 drops a symbol whose value is outside its
        # designated section ("symbol is ignored ..."). So the section's base
        # is added here, once, for every N_SECT symbol.
        for sym in self.symbols:
            if sym.type == N_SECT and 1 <= sym.sect <= len(self.sections):
                sym.value += self.sections[sym.sect - 1].addr

        # `__TEXT`'s vmsize is its own sections' extent (not every segment's).
        self._segment_vmsize = seg_end.get("__TEXT", 0)
        self._segment_fileoff = first_data_offset
        self._segment_filesize = current_offset - first_data_offset
    
    def _calculate_strtab_size(self) -> int:
        """Calculate string table size."""
        size = 1  # initial null byte
        for sym in self.symbols:
            size += len(sym.name) + 1
        return size
    
    def _load_commands(self) -> List[bytes]:
        """Build all load commands."""
        # Save original symbol order for relocation remapping
        self._original_symbols = list(self.symbols)
        
        # Sort symbols (needed for symbol table and relocation remapping)
        # We call _build_dysymtab_cmd for its side effect of sorting symbols,
        # but don't include the LC_DYSYMTAB command in the output.
        self._build_dysymtab_cmd()
        
        cmds = []
        
        # LC_SEGMENT_64, one per SEGMENT (see `_segment_groups`). Section
        # numbers are 1-based and continuous across the whole object, which is
        # what an nlist's `n_sect` indexes.
        _next = 1
        for _segname, _sects in self._segment_groups():
            cmds.append(self._build_segment_cmd(_segname, _sects, _next))
            _next += len(_sects)
        
        # LC_SYMTAB
        cmds.append(self._build_symtab_cmd())
        
        # LC_DYSYMTAB (minimal, for linker compatibility)
        cmds.append(self._build_dysymtab_cmd())
        
        # LC_BUILD_VERSION (match clang)
        cmds.append(self._build_version_cmd())
        
        # Remap relocation symbol indices after symbol table sorting
        self._remap_relocation_symbols()
        
        return cmds
    
    def _segment_groups(self) -> List[tuple]:
        """`[(segname, [Section, ...])]`, in first-appearance order.

        One LC_SEGMENT_64 per group, because a section's segment is part of its
        identity in a Mach-O object: the linker merges `__DATA,__mojodata`
        with nothing else, while `__TEXT,__text` merges with every other
        object's text. Listing a `__DATA` section under `__TEXT` instead put
        the bytes in the file with no load command describing them."""
        groups: List[tuple] = []
        index: dict = {}
        for sect in self.sections:
            if sect.segname not in index:
                index[sect.segname] = len(groups)
                groups.append((sect.segname, []))
            groups[index[sect.segname]][1].append(sect)
        return groups

    def _build_segment_cmd(self, segname: str, seg_sections: List['Section'],
                           first_sect_idx: int) -> bytes:
        """Build one LC_SEGMENT_64 for `seg_sections`, all in `segname`."""
        vmaddr = min(sect.addr for sect in seg_sections)
        vend = max(sect.addr + sect.size for sect in seg_sections)
        fileoff = min(sect.offset for sect in seg_sections)
        fend = max(sect.offset + sect.size for sect in seg_sections)
        vmsize = vend - vmaddr
        filesize = fend - fileoff

        # r-x for text, rw- for data: the linker carries these through to the
        # output segment, and a writable `__DATA` that said r-x would fault on
        # the first module-global store.
        if segname == "__TEXT":
            maxprot = initprot = 5
        else:
            maxprot = initprot = 3
        flags = 0

        cmdsize = 72 + len(seg_sections) * 80
        buf = bytearray(cmdsize)

        struct.pack_into("<II", buf, 0, LC_SEGMENT_64, cmdsize)
        buf[8:24] = segname.encode().ljust(16, b'\0')
        struct.pack_into("<QQQQIIII", buf, 24,
            vmaddr, vmsize, fileoff, filesize,
            maxprot, initprot, len(seg_sections), 0)

        off = 72
        for i, sect in enumerate(seg_sections):
            self._write_section_header(buf, off, sect, first_sect_idx + i)
            off += 80

        return bytes(buf)

    def _build_text_segment_cmd(self) -> bytes:
        """The `__TEXT` segment command alone (kept for its one caller)."""
        return self._build_segment_cmd("__TEXT",
                                       [self.get_section("__text")], 1)
    
    def _build_ld_segment_cmd(self) -> bytes:
        """Build LC_SEGMENT_64 command for __LD segment."""
        unwind_sect = self.get_section("__compact_unwind")
        seg_sections = [unwind_sect]
        
        vmsize = self._ld_segment_vmsize
        fileoff = self._ld_segment_fileoff
        filesize = self._ld_segment_filesize
        
        maxprot = initprot = 5  # r-x
        flags = 0
        
        cmdsize = 72 + len(seg_sections) * 80
        buf = bytearray(cmdsize)
        
        struct.pack_into("<II", buf, 0, LC_SEGMENT_64, cmdsize)
        buf[8:24] = b"__LD\0\0\0\0\0\0\0\0\0\0\0\0"  # segment name __LD (16 bytes exactly)
        struct.pack_into("<QQQQIIII", buf, 24,
            self._ld_segment_vmaddr, vmsize, fileoff, filesize,  # vmaddr, vmsize, fileoff, filesize
            maxprot, initprot, len(seg_sections), 0)
        
        # Section headers
        off = 72
        for i, sect in enumerate(seg_sections):
            self._write_ld_section_header(buf, off, sect, i + 1)
            off += 80
        
        return bytes(buf)
    
    def _write_section_header(self, buf: bytearray, off: int, sect: Section, sect_idx: int):
        """Write a section_64 header for the section's own segment."""
        buf[off:off+80] = _section_64_bytes(sect, sect.segname.encode())

    def _write_ld_section_header(self, buf: bytearray, off: int, sect: Section, sect_idx: int):
        """Write a section_64 header for __LD segment."""
        buf[off:off+80] = _section_64_bytes(sect, b"__LD")
    
    def _build_symtab_cmd(self) -> bytes:
        """Build LC_SYMTAB command."""
        buf = bytearray(24)
        struct.pack_into("<IIIIII", buf, 0,
            LC_SYMTAB, 24,
            self._symtab_offset, self._nsyms,
            self._strtab_offset, self._strtab_size)
        return bytes(buf)
    
    def _build_dysymtab_cmd(self) -> bytes:
        """Build LC_DYSYMTAB command."""
        # Sort symbols into proper order: locals, then external defined, then undefined
        locals_list = []
        extdefs = []
        undefs = []
        
        for sym in self.symbols:
            if sym.type == N_UNDF and sym.extern:
                undefs.append(sym)
            elif sym.extern and sym.type == N_SECT:
                extdefs.append(sym)
            else:
                locals_list.append(sym)
        
        # Rebuild symbol table in correct order
        self.symbols = locals_list + extdefs + undefs
        # Rebuild symbol map
        self.symbol_map = {}
        for i, sym in enumerate(self.symbols):
            self.symbol_map[sym.name] = i
        
        # Now count
        nlocalsym = len(locals_list)
        nextdefsym = len(extdefs)
        nundefsym = len(undefs)
        ilocalsym = 0
        iextdefsym = nlocalsym
        iundefsym = nlocalsym + nextdefsym
        
        # For object files, no indirect symbol table needed for stubs/GOT
        # (linker creates those)
        indirectsymoff = 0
        nindirectsyms = 0
        
        buf = bytearray(80)
        struct.pack_into("<IIIIIIIIIIIIIIIIIIII", buf, 0,
            LC_DYSYMTAB, 80,
            0, len(locals_list),  # ilocalsym, nlocalsym
            nlocalsym, len(extdefs),  # iextdefsym, nextdefsym
            nlocalsym + len(extdefs), len(undefs),  # iundefsym, nundefsym
            0, 0,  # toc
            0, 0,  # modtab
            0, 0,  # extref
            indirectsymoff, len([]),  # no indirect symbols in object file
            0, 0,  # relocations
            0, 0)  # local relocations
        
        return bytes(buf)
    
    def _build_version_cmd(self) -> bytes:
        """Build LC_BUILD_VERSION command."""
        buf = bytearray(24)
        # Match clang's version: platform=1 (macOS), minos=27.2 (0x001B0200), sdk=27.2
        struct.pack_into("<IIIIII", buf, 0,
            LC_BUILD_VERSION, 24,
            1, 0x001B0200, 0x001B0200, 0)  # macOS 27.2 (27.2.0)
        return bytes(buf)
    
    def _build_uuid_cmd(self) -> bytes:
        """Build LC_UUID command."""
        buf = bytearray(24)
        struct.pack_into("<II", buf, 0, LC_UUID, 24)
        # 16 bytes of UUID - will be patched
        return bytes(buf)
    
    def _write_header(self, file: bytearray):
        """Write Mach-O header."""
        cmds = self._load_commands_cache
        # MH_SUBSECTIONS_VIA_SYMBOLS = 0x2000 (match clang)
        if self.arch == "x86_64":
            cpu_type = CPU_TYPE_X86_64
            cpu_subtype = CPU_SUBTYPE_X86_64_ALL
        else:
            cpu_type = CPU_TYPE_ARM64
            cpu_subtype = CPU_SUBTYPE_ARM64_ALL
        struct.pack_into("<IIIIIII", file, 0,
            MH_MAGIC_64,
            cpu_type,
            cpu_subtype,
            MH_OBJECT,
            len(cmds),
            sum(len(cmd) for cmd in cmds),
            0x2000  # MH_SUBSECTIONS_VIA_SYMBOLS
        )
    
    def _write_load_commands(self, file: bytearray):
        """Write all load commands after header."""
        off = 32
        for cmd in self._load_commands_cache:
            file[off:off+len(cmd)] = cmd
            off += len(cmd)
    
    def _write_section_data(self, file: bytearray):
        """Write section data."""
        for sect in self.sections:
            if sect.size > 0 and sect.data:
                end = sect.offset + sect.size
                if end > len(file):
                    file.extend(b'\0' * (end - len(file)))
                file[sect.offset:sect.offset + sect.size] = sect.data[:sect.size]
    
    def _write_relocations(self, file: bytearray):
        """Write relocation entries."""
        for sect in self.sections:
            if sect.nreloc > 0:
                for i, reloc in enumerate(sect.relocations):
                    off = sect.reloff + i * 8
                    self._write_relocation(file, off, reloc)
    
    def _write_relocation(self, file: bytearray, off: int, reloc: Relocation):
        """Write a single relocation_entry (8 bytes)."""
        r_symbolnum = reloc.r_symbolnum & 0xFFFFFF
        r_pcrel = 1 if reloc.r_pcrel else 0
        r_length = reloc.r_length & 0x3
        r_extern = 1 if reloc.r_extern else 0
        r_type = reloc.r_type & 0xF
        
        word1 = reloc.r_address & 0xFFFFFFFF
        word2 = (r_symbolnum) | (r_pcrel << 24) | (r_length << 25) | (r_extern << 27) | (r_type << 28)
        
        struct.pack_into("<II", file, off, word1, word2)
    
    def _write_symtab(self, file: bytearray):
        """Write symbol table and string table."""
        # nlist_64 entries - first pass: write with placeholder n_strx
        for i, sym in enumerate(self.symbols):
            n_strx = 0
            if sym.name:
                pass  # will be updated in second pass
            # Compute correct n_type with N_EXT bit
            n_type = sym.type
            if sym.extern:
                n_type |= N_EXT
            struct.pack_into("<IBBHQ", file, self._symtab_offset + i * 16,
                n_strx, n_type, sym.sect, sym.desc, sym.value)
        
        # String table - first pass: collect string offsets
        file[self._strtab_offset] = 0  # first entry empty
        str_offsets = {0: 0}
        str_off = self._strtab_offset + 1
        for i, sym in enumerate(self.symbols):
            if sym.name:
                str_offsets[i] = str_off - self._strtab_offset
                file[str_off:str_off + len(sym.name) + 1] = sym.name.encode() + b'\0'
                str_off += len(sym.name) + 1
        
        # Second pass: update n_strx in nlist_64 entries
        for i, sym in enumerate(self.symbols):
            n_strx = str_offsets.get(i, 0)
            sym_off = self._symtab_offset + i * 16
            struct.pack_into("<I", file, sym_off, n_strx)
    
    def _write_indirect_symtab(self, file: bytearray):
        """Write indirect symbol table (empty for object files)."""
        pass
    
    def _patch_uuid(self, file: bytearray):
        """Patch UUID with content hash."""
        import hashlib
        uuid_off = 32
        for cmd in self._load_commands_cache:
            if cmd[:4] == struct.pack("<I", LC_UUID):
                break
            uuid_off += len(cmd)
        uuid_off += 8
        
        file[uuid_off:uuid_off+16] = b'\0' * 16
        digest = hashlib.sha256(bytes(file)).digest()
        file[uuid_off:uuid_off+16] = digest[:16]


# Convenience functions for common relocations

def macho_symbol_name(c_name: str) -> str:
    """Convert C symbol name to Mach-O symbol name (adds leading underscore)."""
    return "_" + c_name

def add_external_call_reloc(builder: MachOObjectBuilder, 
                            call_site_offset: int, 
                            symbol_name: str):
    """Add relocation for a call to an external function.
    
    Uses architecture-appropriate relocation:
    - arm64: BRANCH26 (26-bit branch to stub) - patches entire 4-byte instruction
    - x86_64: BRANCH (32-bit relative branch to stub) - patches 4-byte displacement field at offset +1
    The linker will create the stub and GOT.
    """
    macho_name = macho_symbol_name(symbol_name)
    if macho_name not in builder.symbol_map:
        builder.add_symbol(Symbol(name=macho_name, type=N_UNDF, extern=True))
    
    sym_idx = builder.get_symbol_index(macho_name)
    
    # Architecture-specific relocation type and address for call instructions
    if builder.arch == "x86_64":
        reloc_type = X86_64Reloc.BRANCH
        reloc_length = 2  # 32-bit displacement
        # For x86_64 CALL rel32 (5 bytes: E8 + 4-byte displacement),
        # the relocation applies to the 4-byte displacement field at offset +1
        reloc_address = call_site_offset + 1
    else:
        reloc_type = Arm64Reloc.BRANCH26
        reloc_length = 2  # 32-bit instruction (entire instruction patched)
        # For arm64 BL (4 bytes), relocation applies to entire instruction
        reloc_address = call_site_offset
    
    # Relocation on the call instruction in __text
    builder.add_relocation("__text", Relocation(
        r_address=reloc_address,
        r_symbolnum=sym_idx,
        r_pcrel=True,
        r_length=reloc_length,
        r_extern=True,
        r_type=reloc_type
    ))

def add_global_data_reloc(builder: MachOObjectBuilder,
                          data_offset: int,
                          symbol_name: str):
    """Add relocation for accessing global data (ADRP/LDR pair)."""
    if symbol_name not in builder.symbol_map:
        builder.add_symbol(Symbol(name=symbol_name, type=N_UNDF, extern=True))
    
    sym_idx = builder.get_symbol_index(symbol_name)
    
    # ADRP relocation (page)
    builder.add_relocation("__text", Relocation(
        r_address=data_offset,
        r_symbolnum=sym_idx,
        r_pcrel=True,
        r_length=2,
        r_extern=True,
        r_type=Arm64Reloc.PAGE21
    ))
    
    # LDR/STR relocation (page offset)
    builder.add_relocation("__text", Relocation(
        r_address=data_offset + 4,
        r_symbolnum=sym_idx,
        r_pcrel=False,
        r_length=2,
        r_extern=True,
        r_type=Arm64Reloc.PAGEOFF12
    ))


if __name__ == "__main__":
    # Test: create a simple object file
    builder = MachOObjectBuilder()
    
    # Add main code that calls exit and printf
    # Use BL instructions with placeholder targets (0x14000000 = bl #0)
    text_size_before = builder.get_section("__text").size
    # BL #0 (placeholder) = 0x14000000, NOP = 0xd503201f
    builder.emit_code("__text", b"\x00\x00\x00\x14" + b"\x1f\x20\x03\xd5" * 3)  # BL #0 + 3 NOPs
    builder.emit_code("__text", b"\x00\x00\x00\x14" + b"\x1f\x20\x03\xd5" * 3)  # BL #0 + 3 NOPs
    
    # Add relocations (will add external symbols automatically):
    # 1. Call to exit (at text offset 0)
    add_external_call_reloc(builder, text_size_before + 0, "exit")
    # 2. Call to printf (at text offset 16)
    add_external_call_reloc(builder, text_size_before + 16, "printf")
    
    # Add main symbol (entry point)
    builder.add_symbol(Symbol(name=macho_symbol_name("main"), type=N_SECT, sect=SECT_TEXT, value=0, extern=True))
    
    # Build
    obj = builder.build()
    
    with open("/tmp/test.o", "wb") as f:
        f.write(obj)
    
    print(f"Built object file: {len(obj)} bytes")
    
    # Verify with otool
    import subprocess
    subprocess.run(["otool", "-l", "/tmp/test.o"])
    subprocess.run(["otool", "-rv", "/tmp/test.o"])