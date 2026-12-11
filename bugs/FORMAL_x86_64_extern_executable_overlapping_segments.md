# FORMAL x86-64 extern executable: __DATA and __LINKEDIT claim the same file bytes

Found 2026-12-09 while building the x86-64 foreign-architecture fixture for
`test_formal_sweep.py::TestDyldProbe` (the fixture is a real x86-64 dylib plus an x86-64
executable that binds one of its names through `macho_linker.build_macho_executable_extern`).

## What was run

```
python3 .tmp/dbg14.py          # builds the pair with build_macho_dylib / build_macho_executable_extern
arch -x86_64 ./.tmp/x86fix/main.x86
otool -l ./.tmp/x86fix/main.x86 | grep -A6 LC_SEGMENT_64
```

## What was seen

Rosetta refuses the image before any symbol is looked at:

```
rosetta error: overlapping Mach-O segments:
Abort trap: 6        (rc=134)
```

The segment table:

```
__TEXT     vmaddr 0x100000000  fileoff 0       filesize 106496
__DATA_CONST vmaddr 0x10001a000 fileoff 106496  filesize 4096
__DATA     vmaddr 0x100400000  fileoff 110592  filesize 4096
__LINKEDIT vmaddr 0x10001b000  fileoff 110592  filesize 4096
```

`__DATA` and `__LINKEDIT` both claim file bytes 110592..114688. `__DATA` is placed at its
fixed `0x100400000` address (the `-segaddr __DATA` layout) but its file offset was not moved
past `__LINKEDIT`'s start.

## Expected

An x86-64 extern executable from `build_macho_executable_extern` runs under `arch -x86_64`
with no segment overlap, the same as its arm64 counterpart does. Every byte of the file is
claimed by exactly one segment.

## Why it is not in `FORMAL_x86_endtoend_memory_ceiling_*`

Those documents are about a memory ceiling in the end-to-end proofs. This one is a layout
error in the executable emitter that Rosetta rejects at load, and it reproduces with a
single extern and no proof at all.

## Exact next step

1. Find the arithmetic that sets `__LINKEDIT`'s `fileoff` in
   `formal/macho_linker.py::build_macho_executable_extern` (the `linkedit_file`
   sum, around the `_assert_no_unclaimed_bytes` call) and compare it with the
   `__DATA` file offset that the x86-64 path computes; the x86-64 path is the
   one that differs from arm64 here.
2. Add a test next to the existing x86-64 dylib tests (`test_formal_x86_64_dylib.py`)
   that builds the pair above and asserts the segment table claims every byte
   exactly once, and that `arch -x86_64` runs it. It must fail before the fix.
3. The fixture is `TestDyldProbe.setUpClass`'s x86-64 pair in `test_formal_sweep.py`. Once
   it runs under Rosetta, the foreign-architecture cases there can be run end to end.

## Verified 2026-12-10

**The offset arithmetic was fixed already** (commit `7ac632af7`, "x86-64 extern
executable segment layout", LANDed before this session): the dummy `__DATA`
page is now followed by `__LINKEDIT` (`linkedit_file = dummy_file + dummy_size`
when there are no globals, `g_file + g_size` when there are).  Measured on the
current tree, both paths tile cleanly:

- x86_64 no-globals: 5 segments, 0 overlaps, 0 duplicate bytes.
- x86_64 with-globals: 0 overlaps, 0 duplicate bytes.
- arm64 no-globals / with-globals: 0 overlaps, 0 duplicate bytes.

Item 2 (the regression test) is landed: `test_the_x86_64_extern_executable_tiles_its_file`
in `test_formal_x86_64_dylib.py` (commit `7d9e128c4`) builds the executable on
both arches, with and without globals, and asserts every file byte is claimed
by exactly one segment (no overlap, no gap).  It passes with the fix (PASS=***
FAIL=0).

Caveat on "must fail before the fix": with the simplified input (short fake
install_name, 1 symbol) the test passes even against the pre-fix tree
(`92497e749`) — the bug's fixture shape (real dylib built by `build_macho_dylib`,
tempdir install_name, globals) is what triggered the overlap, and I could not
reproduce that overlap on the pre-fix commit with any input I tried.  So the
test pins the fix (passes now; would fail if the offset arithmetic regressed
with a matching input) but does not strictly demonstrate the bug pre-fix.
Item 3 (running under Rosetta) still needs the exact fixture shape; the
`TestDyldProbe` x86-64 pair in `test_formal_sweep.py` is the one to run once
the overlap is confirmed reproduced.
