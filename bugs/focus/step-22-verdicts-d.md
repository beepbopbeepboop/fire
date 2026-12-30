# step-22 verdicts (chunk d)

Rows still refused by `python3 fire.py build --formal --no-prove <file>`.
Re-measured 2026-12-29 (arm64); rows 36, 38 and 39 again 2026-12-30. The rows that now build were removed: 34
(`builtin/type_aliases.mojo`), 35 (`format/repr.mojo`), 37
(`origin/__init__.mojo`) and 41 (`utils/_serialize.mojo`) build on both
architectures. The round-by-round history is in git log of this file.

| # | file (under `std/`) | where it stops | next step |
|---|---|---|---|
| 36 | `memory/alloc.mojo` | `_alloc_bytes` calls `unlikely`, which `std.sys.intrinsics` is compiled without: `expect[False](val)` is a value specialization of a function | item 2 of `bugs/focus/FORMAL_library_export_remainders.md`; behind it, a concrete witness for `ThinAllocation.write_to`'s `Some[Writer]` |
| 38 | `os/path/path.mojo` | `max(head_end, path.rfind(alt_sep))`: neither operand is shown to be a number, though `StringSpan.rfind` declares `-> Int` | take a method call's declared scalar return as its local's kind; behind it, generic `stat[PathLike]` called bare from generic `getsize` |
| 39 | `random/_rng.mojo` | a `try` with a bare `except:` around `get_or_create_ptr`, which can end the process, and this path has no unwinder | exception arms for a `raises` method call; behind it, `Optional[Int]` has no word for `None` |
| 40 | `sys/arg.mojo` | the file has no `main`, so `argv` is the image's entry and returns a multi-word `Span` | build the file as the library it is; then the `KGEN_CompilerRT_GetArgV` provider |
