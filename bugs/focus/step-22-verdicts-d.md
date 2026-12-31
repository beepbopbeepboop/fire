# step-22 verdicts (chunk d)

Rows still refused by `python3 fire.py build --formal --no-prove <file>`.
Re-measured 2026-12-30. The rows that now build were removed: 34
(`builtin/type_aliases.mojo`), 35 (`format/repr.mojo`), 37
(`origin/__init__.mojo`), 40 (`sys/arg.mojo`, both architectures) and 41
(`utils/_serialize.mojo`). The round-by-round history is in git log of this
file.

| # | file (under `std/`) | where it stops | next step |
|---|---|---|---|
| 36 | `memory/alloc.mojo` | `_alloc_bytes` calls `abort("…")`, and `std.os.os` exports no `abort`: the name is a concrete `abort()` and two templates `abort[*, prefix: StaticString = "ABORT:"](message)` whose every bracket parameter has a default, so a bare call demands no instantiation | instantiate a template with its defaults for a bare call, choosing between the concrete and the `String` / `TString` overloads; behind it, a concrete witness for `ThinAllocation.write_to`'s `Some[Writer]` |
| 38 | `os/path/path.mojo` | `_get_stat_st_mode` needs `_stat`, which `std.os.fstat` is compiled without: `Error(…)` is handed a `String`, and `Error` is not a one-word type here | a representation for `Error(String)`; behind it, generic `stat[PathLike]` called bare from generic `getsize` |
| 39 | `random/_rng.mojo` | a `try` with a bare `except:` around `get_or_create_ptr`, which can end the process, and this path has no unwinder | exception arms for a `raises` method call; behind it, `Optional[Int]` has no word for `None` |
