# FORMAL ELF: `.dynstr` has no leading NUL, so string offset 0 is not the empty string

Filed 2026-12-15 by `work/bug-x86-formal-elf-runtime-not-built-par-3` while auditing the
loader-visible image for `bugs/FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part2.md`
(GOT-slot order was the defect fixed there; this one is adjacent and was not).

## What the produced file has

`formal/elf.py::_sym_name_offsets` starts its buffer empty, so the first name in
`_layout`'s `names` list gets offset 0. `.dynstr` therefore begins with that name.
The ELF gABI requires a string table's byte 0 to be the NUL terminator of the
empty string, and `.dynsym`'s mandatory `STN_UNDEF` entry (`st_name == 0`) is the
entry that convention exists for.

Measured on the shapes `test_formal_elf_needed_roundtrip.py::_kernel_images()`
builds, with the tree's own reader:

    strings = elf._at_vaddr(image, head, DT_STRTAB, DT_STRSZ)
    elf._st_name(strings, 0)      # -> "mojo_strlen" / "ffi"... the first real name
    strings[:1]                   # -> b"m", not b"\0"

`elf_dylib_exports` skips `st_shndx == 0`, so the manifest reader never reports
it; `glibc`'s `check_match` skips the `strcmp` when the found symbol is the
reference symbol, and a SysV/GNU hash chain never yields index 0, so no loader
lookup path we traced dereferences symbol 0's name. That is why this is filed
rather than fixed as part of the exec/loader-refusal lane: it is a spec
conformance defect with no observed refusal, not the next loader failure.

## Expected

Every dynamic image's `.dynstr` starts with `b"\0"`, `_st_name(strings, 0)` is
`""`, and every referenced name (each `st_name`, each `DT_NEEDED`, each
`DT_RUNPATH`, `DT_SONAME`) is at a nonzero offset. The first real name sits at
offset 1.

## Exact next step

1. `formal/elf.py::_sym_name_offsets`: start `buf` with `bytearray(b"\0")` so
   every recorded offset is one past the empty string.
2. `formal/elf.py::_layout`: the reserved string-table size must include that
   byte — `dynstr_size = 1 + sum(len(n) + 1 for n in names)` — or `_dynamic_for`'s
   `DT_STRSZ` is one short of the written table.
3. Add a pin in `test_formal_elf_needed_roundtrip.py` over `_kernel_images()`
   that skips the static shape (no `PT_DYNAMIC`) and asserts
   `strings[:1] == b"\0"`, `elf._st_name(strings, 0) == ""`, every
   `DT_NEEDED`/`DT_RUNPATH`/`DT_SONAME` value and every `.dynsym` entry with
   `st_name != 0` addresses a nonempty, NUL-terminated name, and the first real
   name begins at offset 1.
4. Run `python3 tools/memslot.py --gb 8 --label elfneed -- python3
   test_formal_elf_needed_roundtrip.py` plus `test_formal_x86_64_dylib.py` and
   `test_formal_runtime_manifest_elf.py`; all three must exit 0 with their new
   counts. No Linux host is needed for this one: it is a property of the FILE.
