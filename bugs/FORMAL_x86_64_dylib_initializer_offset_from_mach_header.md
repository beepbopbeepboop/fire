# FORMAL x86-64 dylib: a module body's initializer offset is measured from the wrong base

Found 2026-12-09 while running the quick tests for the linker (`RPATH_CMD`) change.

## What was run

```
python3 test_formal_x86_64_dylib.py
```

## What was seen

```
FAIL  a module body is a load-time initializer in both containers
      initializer 0 is the offset 0x6a0 and the emitted function is at 0x6a0,
      which is -0xfffff960 from the mach_header at 0x100000000
formal x86-64 dylib: PASS=17 FAIL=1
```

The other 17 cases pass. The same single failure appears with the LC_RPATH constant at its
pre-2026-12-09 value (`0x1C`), so it is not caused by that change. It predates it.

## Expected

The initializer offset recorded for a dylib's module body is relative to the image's
`mach_header`, so the function at `0x6a0` is at `header + 0x6a0`. The check should read the
offset back as a non-negative number and find the emitted function at that position.

The reported value `-0xfffff960` is `0x6a0 - 0x100000000`, i.e. the offset was computed
from the wrong base: the absolute `__TEXT` address `0x100000000` was subtracted again, or
the header base was taken as the segment's `vmaddr` rather than its file position.

## Exact next step

1. In `test_formal_x86_64_dylib.py`, find the test that prints this message and read the
   base it subtracts from. Confirm against `otool -l` of the built dylib (the `__TEXT`
   `vmaddr` and the `LC_DYLD_CHAINED_FIXUPS`/init section entry).
2. Decide which side is wrong: the emitter writes an initializer that is not relative to the
   header (a real defect, in `formal/macho_linker.py`), or the test computes the wrong base
   (a test defect). Fix the wrong one. Do not loosen the assertion.
3. The regression is the test itself; it must pass after the fix with no other change.
