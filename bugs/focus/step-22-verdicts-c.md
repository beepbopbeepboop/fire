# step-22 verdicts (chunk c)

Rows still refused by `python3 fire.py build --formal --no-prove <file>`.
Re-measured 2026-12-30. The rows that now build were removed: 27
(`algorithm/backend/tile.mojo`, `unswitch.mojo`), 28
(`benchmark/compiler.mojo`), 30 (`builtin/builtin_slice.mojo`, both
architectures), 32 (`builtin/len.mojo`) and 33 (`builtin/none.mojo`); 26
(`unescape_c.py`) passes; 23's file no longer exists; 24 (`os.O_RDWR` is
deliberately not provided) and 25 (a Python orchestration test) are refused by
design. The round-by-round history is in git log of this file.

| # | file (under `std/`) | where it stops | next step |
|---|---|---|---|
| 29 | `benchmark/quick_bench.mojo` | `Bench.dump_report` is left out of `bencher.mojo` for `print(self)`. A program's own `print(x)` of a struct with `write_to` is lowered (`formal/writable_print.py`); a library's is not, and `Bench.write_to` is removed before it could be (nothing demands a template by name) | run `writable_print` on a library's sources before `without_undemanded_originals`; then `Bench.write_to`'s body (dict iteration, `pad`, `materialize`) has to lower, and behind it `keep(x)` needs `Origin` inferred from `ref[origin]` |
| 31 | `builtin/_format_float.mojo` | `x.cast[.uint64]()` on a `UInt128` (`_uint128_high`, `_uint128_low`, `_umul128_upper64`) and `.cast[.uint128]` (`_umul192_upper128`): this path has no two-word integer, so these are not the scalar conversion `_lower_scalar_casts` writes, and the refusal names the three structs declaring `cast` | a 128-bit integer in both backends (multiply, shift, add, conversion); `_scalar_type_of` then answers for it |
