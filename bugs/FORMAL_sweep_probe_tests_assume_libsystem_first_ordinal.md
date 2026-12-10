# FORMAL sweep tests: four TestDyldProbe cases read the helper by a position the image does not use

Found 2026-12-09 while fixing `FORMAL_sweep_dyld_probe_unresolved_after_real_binds`. These four
were already red at HEAD before that fix, and sit outside its `-k "bind or import or underscore"`
subset, so the subset going green did not cover them.

## What was run

```
python3 tools/memslot.py --gb 8 --label x -- python3 -m pytest -q test_formal_sweep.py
```

On HEAD (`cde7adaf4`) the file shows 11 failures. After the probe fix, the 4 below are the only
ones left, and the other 7 are green.

## What was seen

- `test_the_helper_symbol_is_invisible_to_this_process` (line ~636):
  `(ordinal, name), = [b for b in S._binds(image) if b[0] == 2]` raises
  `ValueError: too many values to unpack (expected 1, got 113)`.
- `test_the_ordinal_decides_which_library_is_consulted` (line ~816):
  `helper = S._load_dylib_names(self.resolvable_img)[1]` is **libSystem**, so the case asserts
  the wrong library is "not exported" (`['__DefaultRuneLocale']` vs `[]`).
- `test_a_dylib_of_the_wrong_architecture_is_not_a_resolution` (line ~832):
  `helper = S._load_dylib_names(self.resolvable_img)[1]` is again libSystem;
  `_macho_cputypes(libSystem)` is empty (a shared-cache stub), so `16777228 not found in set()`.
- `test_an_image_nothing_defines_is_reported_and_dyld_agrees` (line ~798): the probe finding is
  correct, but `_runs(self.bogus_img)` printed nothing on stderr, so `'Symbol not found'` is not
  in it.

## Why

`resolvable_img` is linked by the ld path, and its load commands are
`[@rpath/helper.<hash>.dylib, /usr/lib/libSystem.B.dylib]`. So the helper is dylib **ordinal 1**
and libSystem is **ordinal 2**. The tests assume the emitter's order (libSystem first, helper
second, as `macho_linker.build_macho_executable_extern`'s contract states). Every case that
indexes by position or by ordinal 2 reads libSystem and asserts about the helper.

The probe itself answers these correctly for the order the image actually has. The defect is the
test's assumed position.

## Expected

Each case picks the helper by what it is (its install name, or the ordinal of the bind that names
it), never by a position a different link line would not share. `bogus_img`'s dyld message is
either checked against what dyld prints for that image or the assertion is changed to what it
does print. No case is skipped or loosened.

## Exact next step

1. Replace each positional lookup with a lookup by name: find the dylib index whose
   `_load_dylib_names` entry is the `helper.` install name, and the bind whose ordinal equals
   that index plus one. Use `S._expand_install_name` where a path is needed.
2. For `test_an_image_nothing_defines…`, run `_runs(self.bogus_img, "bogus")` and print the full
   stderr. Decide whether the expected text is wrong or the image refuses earlier.
3. Re-run `python3 tools/memslot.py --gb 8 --label x -- python3 -m pytest -q test_formal_sweep.py`
   and get it to zero red.
