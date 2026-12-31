# step-22 verdicts (chunk d)

Rows still refused by `python3 fire.py build --formal --no-prove <file>`.
Re-measured 2026-12-30. The rows that now build were removed: 34
(`builtin/type_aliases.mojo`), 35 (`format/repr.mojo`), 37
(`origin/__init__.mojo`), 40 (`sys/arg.mojo`, both architectures) and 41
(`utils/_serialize.mojo`). The round-by-round history is in git log of this
file.

| # | file (under `std/`) | where it stops | next step |
|---|---|---|---|
| 36 | `memory/alloc.mojo` | `unsafe_alloc[type](…)`, written inside a generic, demands an instantiation spelled with the parameter's own name (`unsafe_alloc_4_type_4_type`), and its `size_of[type]` leaves `std.sys.info` without that symbol. `monomorph._bracketed_calls_pair` keeps this demand because the module declares the callee once; skipping it (measured) moves the file on to `_alloc_bytes`' `abort("…")`, but makes `python/bindings.mojo` build its whole import closure before answering (about 500 s against `test_formal_imports.py`'s 120 s bound) | find the early refusal `bindings.mojo` needs without the placeholder demand, then skip it; after that, `abort("…")` needs a template instantiated with its bracket defaults for a bare call (`std.os.os` exports no `abort`), and `ThinAllocation.write_to` a concrete witness for `Some[Writer]` |
| 38 | `os/path/path.mojo` | `_get_stat_st_mode` needs `_stat`, which `std.os.fstat` is compiled without: `Error(…)` is handed a `String`, and `Error` is not a one-word type here | a representation for `Error(String)`; behind it, generic `stat[PathLike]` called bare from generic `getsize` |
| 39 | `random/_rng.mojo` | a `try` with a bare `except:` around `get_or_create_ptr`, which can end the process, and this path has no unwinder | exception arms for a `raises` method call; behind it, `Optional[Int]` has no word for `None` |
