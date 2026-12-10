# FORMAL mach-O: the executable's LC_ROUTINES_64 load command has the wrong command id and size

Found 2026-12-09 while triaging the `formal-dylib` cluster. Not yet fixed.

## What was run

```
python3 .tmp/probe_underscore.py     # builds build_macho_executable_extern(..., ["__pkg__helper_twice_9f63a2","helper_add_2dbb98"], dylibs=[lead.dylib])
dyld_info -fixups .tmp/probe_exe
```

## What was seen

```
.tmp/probe_exe [arm64]:
   load command #15 LC_ROUTINES_64 size too small
```

`dyld_info` refuses to read the whole executable image because of this one command.

## Why it is wrong

`formal/macho_linker.py` (~line 1428, executable builder) writes:

    patch(o + 0, "<I", ROUTINES_64_CMD)   # ROUTINES_64_CMD = 0x11
    patch(o + 4, "<I", 32)

but `0x11` is `LC_ROUTINES` (32-bit, cmdsize 40), and `LC_ROUTINES_64` is `0x1a` with
cmdsize 72 (cmd, cmdsize, init_address, init_module, reserved1..6). The size accounting
(`+ LC_ROUTINES_64(32)` in the header-size comments around lines 262, 1119, 1125) is
built on the same wrong 32.

## Expected

`dyld_info -fixups` and `-imports` read the executable without a "size too small"
error. A regression test: build an executable with one extern, run
`dyld_info -fixups` on it, and require exit 0 and no "too small" in its output (skip if
not on macOS).

## Exact next step

1. Fix the cmd id to `0x1a` and the cmdsize to 72, and fix every size constant that
   counts it (search `ROUTINES`, `LC_ROUTINES`, the `32` literal at the header-size
   sums). Changing the header size moves `executable_entry_offset`, so the codegen
   entry-point comment at ~585 applies: check the entry offset test still agrees.
2. Re-run `dyld_info -imports` and `-fixups` on the probe image. The import encoding is
   already fixed and decoded in-tree (`formal/macho_linker.chained_imports`, 2026-12-09);
   this step is only the external confirmation that the executable's chained imports
   are the names a real dyld resolves.
3. Quick tests: the new `dyld_info` regression test, and `test_formal_external_call.py`
   (covers the executable extern path).
