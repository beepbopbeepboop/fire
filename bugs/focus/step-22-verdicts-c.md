# step-22 verdicts (chunk c)

Rows still refused by `python3 fire.py build --formal --no-prove <file>`.
Re-measured 2026-12-29 (arm64); rows 29 and 31 again 2026-12-30. The rows that now build were removed: 27
(`algorithm/backend/tile.mojo`, `unswitch.mojo`), 28
(`benchmark/compiler.mojo`), 32 (`builtin/len.mojo`) and 33
(`builtin/none.mojo`) build on both architectures; 26 (`unescape_c.py`)
passes; 23's file no longer exists; 24 (`os.O_RDWR` is deliberately not
provided) and 25 (a Python orchestration test) are refused by design. The
round-by-round history is in git log of this file.

| # | file (under `std/`) | where it stops | next step |
|---|---|---|---|
| 29 | `benchmark/quick_bench.mojo` | its libraries build now; `Bench.dump_report` is left out of `bencher.mojo` for `print(self)`, a frame address handed to `print`, and `QuickBench.dump_report` calls it | lower `print` of a `Writable` struct through its `write_to`; behind it, `keep(x)` needs `Origin` inferred from `ref[origin]` |
| 30 | `builtin/builtin_slice.mojo` | the file has no `main`, so `slice` is the image's entry and returns a frame address the C runtime reserved no block for | build the file as the library it is (`Optional[Int]`'s two words are behind it) |
| 31 | `builtin/_format_float.mojo` | `x.cast[...]()` is declared by `IndexList`, `SIMD` and `Coord`, and method dispatch here is by name | infer the receiver's type at the call |
