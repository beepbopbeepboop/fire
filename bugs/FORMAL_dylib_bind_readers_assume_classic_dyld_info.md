# FORMAL dylib: the test and the bind-stream reader assume classic LC_DYLD_INFO binds; the emitter writes chained fixups

Split out of the `formal-dylib` cluster (2026-12-09, the cluster doc was retired when
its link-dependency row was fixed). Rows covered, from `python3 test_formal_dylib.py`
(PASS=26 FAIL=4 after the fix below; was PASS=26 FAIL=5):

1. `dylib structure and export trie` — `missing load command 0x80000022`
2. `an export symbol that already begins with an underscore` — `the image binds []`

## Measured

- `formal/macho_linker.py` deliberately stopped emitting classic `LC_DYLD_INFO_ONLY`
  (0x80000022). The comments at ~526, ~1097, ~1250, ~2164 say "required on macOS 15+,
  use LC_DYLD_CHAINED_FIXUPS (0x80000034) only". `_bind_info` (~593) still exists and
  is still called at ~2014 (dylib builder), but its output is not written as a
  LC_DYLD_INFO command.
- `tools/formal_sweep.py::_binds` (~2695) reads ONLY `DYLD_INFO_ONLY_CMD` and returns
  `[]` when it is absent. So every chained-fixups image reports no binds, which is
  why row 2 sees `[]`, not the names.
- Row 1 asserts the 0x80000022 command; the emitter writes 0x80000034 for the same
  information.

## Not yet decided (the next step must decide it)

- Whether the TEST is stale (should assert LC_DYLD_CHAINED_FIXUPS and read imports from
  the chained-fixups blob), or the EMITTER should also write a classic bind stream.
  The tree's comments say the migration is deliberate (macOS 15+), so the expected
  answer is the test side — but that is a decision to confirm, not assume.
- The chained-fixups import encoding in `_chained_fixups_info` (~682) writes
  `(addend << 8) | ordinal` with `addend` = the name's string-table offset. Apple's
  DYLD_CHAINED_IMPORT (format 1) is `lib_ordinal:8 | weak:1 | name_offset:23`, i.e. the
  name offset sits at bit 9, not 8. If that is right, a real dyld would bind the wrong
  name for any name whose offset is odd-shifted. Verify against `dyld_info -imports`
  BEFORE changing the reader (see the LC_ROUTINES_64 doc: `dyld_info` currently refuses
  the executable image, so verify on a dylib or after that fix).
- `starts_in_image` in `_chained_fixups_info` is written as four zeros (seg_count=0),
  so no DATA_CONST fixup chain is described at all. Check with `dyld_info -fixups` on a
  dylib that has externs before deciding that it is the emitter's bug.

## Exact next step

1. Build `probe` dylib with one extern (`printf`) and run `dyld_info -fixups` and
   `dyld_info -imports` on it. Record whether the import names/ordinals and the GOT
   fixup are recognised.
2. If recognised: change row 1 to assert LC_DYLD_CHAINED_FIXUPS and change
   `formal_sweep._binds` to read the chained imports table (keep the classic walk only
   if something still emits classic binds — grep first).
3. If not: this is an emitter bug; fix `_chained_fixups_info` to the Apple layout and
   add a test that `dyld_info -imports` returns the names given.
4. Quick tests: `python3 test_formal_dylib.py` rows 1 and 2, and
   `test_formal_sweep.py::test_a_bind_name_that_itself_begins_with_an_underscore_resolves`.

Related: `bugs/FORMAL_macho_load_routines_64_cmd_size.md` (emitter defect found by the same
`dyld_info` probe).
