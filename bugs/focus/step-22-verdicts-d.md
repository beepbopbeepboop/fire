# step-22 verdicts (chunk d)

Rows still refused by `python3 fire.py build --formal --no-prove <file>`.
Re-measured 2026-12-29 (arm64). The rows that now build were removed: 34
(`builtin/type_aliases.mojo`), 35 (`format/repr.mojo`), 37
(`origin/__init__.mojo`) and 41 (`utils/_serialize.mojo`) build on both
architectures. The round-by-round history is in git log of this file.

| # | file (under `std/`) | where it stops | next step |
|---|---|---|---|
| 36 | `memory/alloc.mojo` | `std.sys.info` cannot be built: `dict.mojo: formal dylib has no public functions` | the import cycle of `bugs/focus/FORMAL_library_export_remainders.md` item 5; behind it, a concrete witness for `ThinAllocation.write_to`'s `Some[Writer]` |
| 38 | `os/path/path.mojo` | `std.sys._libc_errno` cannot be built: `memory.mojo: formal dylib has no public functions` | the same cycle; behind it, generic `stat[PathLike]` called bare from generic `getsize` |
| 39 | `random/_rng.mojo` | `std.math` cannot be built: `memory.mojo: formal dylib has no public functions` | the same cycle; behind it, `Optional[Int]` has no word for `None` |
| 40 | `sys/arg.mojo` | the file has no `main`, so `argv` is the image's entry and returns a multi-word `Span` | build the file as the library it is; then the `KGEN_CompilerRT_GetArgV` provider |
