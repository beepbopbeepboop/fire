# FORMAL dylib: a library that calls out carries no __DATA_CONST GOT segment

Row 5 of the former `formal-dylib` cluster (2026-12-09). Not yet investigated.

## What was run

```
python3 tools/memslot.py --gb 8 --label final-dylib -- python3 test_formal_dylib.py
```

## What was seen

```
FAIL  the dylib's mach header flags and stub/GOT metadata match ld
      the library calls out but carries no __DATA_CONST GOT segment
```

Test: `test_formal_dylib.py::test_the_dylib_header_and_stub_metadata_match_ld` (the
`printf` shape, `libstubmeta.dylib`). The earlier rows of the same test (MH_TWOLEVEL,
MH_NO_REEXPORTED_DYLIBS, MH_DYLDLINK, `__stubs` reserved1/reserved2) pass.

## Expected

A dylib with an extern has a `__DATA_CONST` segment holding `__got`, as `ld` produces
for the same shape.

## Exact next step

1. Dump the segments of `libstubmeta.dylib` with `otool -l` and compare against an
   `ld`-built dylib of the same shape (clang, `printf` extern).
2. The emitter sets `g_file`/`data_file` from `n` (external count) (~line 1990 in
   `formal/macho_linker.py`'s dylib builder). Check whether the GOT ends up in
   `__DATA` or is absent when the dylib path uses chained fixups only.
   Open question carried here from the (deleted) bind-readers doc: `_chained_fixups_info`
   writes `starts_in_image` as four zeros (seg_count = 0), so no DATA_CONST fixup chain
   is described at all. Check with `dyld_info -fixups` on a dylib that has externs before
   deciding it is the emitter's bug. The import-table encoding is already fixed (2026-12-09).
3. Quick test: the existing row above.
