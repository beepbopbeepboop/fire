# FORMAL x86-64 extern pair: Rosetta refuses the image with "unsupported privilege level: 2"

Found 2026-12-10 while landing the x86-64 extern-executable segment-layout work, and
re-filed 2026-12-12 against master `b9bd9d3c7` when that landing was re-examined
(the earlier ADAPT, `ac78f2d92`, left this filing out because its measurements were
against the branch's older emitter, to be re-filed from master if it still reproduced.
It does.)

## What was run

```
python3 probe: ML.build_macho_dylib(...arch="x86_64") then
               ML.build_macho_executable_extern(build_macho_executable(b"\x90"*8), ["_helper_add_2dbb98"],
                   "x86_64", dylibs=[{"install_name": <dylib>, "symbols": {"_helper_add_2dbb98"}}])
codesign -s - pair.x86
arch -x86_64 ./pair.x86
```

## What was seen

The segment table and load commands are well formed (`__PAGEZERO`, `__TEXT`, `__DATA_CONST`,
`__DATA`, `__LINKEDIT` tile the file — `test_formal_x86_64_extern_pair_tiles_and_runs.py`
passes 3/3 on this tree, including the pair built at a tempdir install name).
Rosetta still refuses the pair image before running it:

```
rosetta error: unsupported privilege level: 2
rc -6 (SIGABRT)
```

The single-extern image of the same emitter (`mov eax, 42; ret` binding `_printf`)
runs and exits 42 (pinned by that same test file), so the failure is specific to
the pair: a formal dylib adds an LC_LOAD_DYLIB and LC_RPATH entries
(`rpath_entries` gives the dylib's own directory).

## Expected

The pair runs under `arch -x86_64` and exits with the dylib's symbol's result, as the arm64 pair does
under dyld.

## Why it is not covered

`test_formal_x86_64_extern_pair_tiles_and_runs.py` checks the pair structurally only and
runs only the single-extern reduction; its docstring says so. Running the pair is what
would make the x86-64 foreign-architecture fixture an end-to-end test.

## Exact next step

1. Find what Rosetta's "unsupported privilege level" refers to for this image: diff the pair's
   load commands and header flags against the single-extern image (`otool -l`, and `otool -h` for
   flags), and against an x86-64 dylib that runs on its own.
2. Likely suspects: the dylib's LC_ID_DYLIB / LC_LOAD_DYLIB install name or the `LC_RPATH` entries
   for the formal dylib directory, and the chained-fixups import table's dylib ordinal for a
   symbol bound from the formal dylib.
3. Once the pair runs, extend `test_formal_x86_64_extern_pair_tiles_and_runs.py` to run the
   pair under `arch -x86_64` and require the dylib's result.
