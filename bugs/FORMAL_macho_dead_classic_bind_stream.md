# FORMAL linker: classic bind opcodes are still written, but no load command points at them

Found 2026-12-09 while moving `formal/macho_linker.py` and `tools/formal_sweep.py` to the
chained-imports table. The emitter migrated to LC_DYLD_CHAINED_FIXUPS (macOS 15+), and the
comments say "no classic bind opcodes". But the code still builds them:

- `formal/macho_linker.py` ~2014 (dylib builder): `bind = _bind_info(...)`.
- `formal/macho_linker.py` ~1594-1595 (executable extern builder): a `DEBUG … writing bind at
  offset` line, then `file[bind_file : bind_file + bind_len] = bind`.

Nothing emits `LC_DYLD_INFO_ONLY` any more, so those bytes are unreferenced dead weight in
`__LINKEDIT`. They also carry the layout arithmetic (`bind_len`, `dysymtab_off`, the
`LC_SYMTAB`/`LC_DYSYMTAB` comments "required for classic dyld bind format") that the
chained layout now has to fit around.

Also in `_bind_info` (~617-621): unconditional `print(... file=sys.stderr)` DEBUG lines
on every bind, and the executable builder prints a `DEBUG build_macho_executable_extern`
set on every build. These are noise, and they are in the emitter the integrator gates.

## Expected

The emitter writes the chained imports table only. `_bind_info` and the classic bind
bytes are removed, the LC_SYMTAB/LC_DYSYMTAB comments are corrected, and the DEBUG prints
are gone. The reader (`tools/formal_sweep._binds`) keeps the classic walk only for images
that carry `LC_DYLD_INFO_ONLY`, which no emitter in this tree produces.

A third classic reader exists: `test_formal_libc_symbol.py::bind_symbols` decodes the
`LC_DYLD_INFO_ONLY` stream itself and raises "carries no LC_DYLD_INFO_ONLY" on any chained
image. It should read `formal.macho_linker.chained_imports` (the one format definition)
once the classic stream is gone. Not run as part of the 2026-12-09 round; its current status
is unmeasured.

## Exact next step

1. `grep -n "_bind_info\|bind_len\|bind_file" formal/macho_linker.py` and list every use.
   Also move `test_formal_libc_symbol.py::bind_symbols` onto `chained_imports`.
2. Remove the classic bind emission from both builders, moving any offset that depended
   on `bind_len` to the chained-fixups length. Keep `__LINKEDIT` content-covered (the
   `_assert_no_unclaimed_bytes` check must still pass).
3. Quick tests: `python3 test_formal_dylib.py` (all rows), and
   `python3 -m pytest -q test_formal_sweep.py -k "bind or import or underscore"`.
   Byte-identical check: the executable image before and after should differ only in
   the `__LINKEDIT` bind region.
