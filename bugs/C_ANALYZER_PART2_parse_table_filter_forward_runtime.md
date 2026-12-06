# PART 2 — `parse_table` + `match_filter_forward` LINK-fixed but still runtime-stubbed

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`.
**Scope:** one commit. **Depends on:** Part 1 (machinery); **not** on
re-opening the link fixes.

## Objective

`_c_common_tables_parse_table_57bf70` and `_match_filter_forward_2dbb98`
are **no longer undefined at `ld`** (commit `fc35a24`). But both names are
*skipped generators*; call sites reach the WEAK stub that prints
`unavailable in compiled mode` and returns `0`. Goal: once Part 1 makes
skipped-but-actually-compilable generators route to `_mojogen_*`, verify
these two **run** correctly, OR keep the honest stub (their own eligibility
may be permanently blocked — see Part 3 for `filter_forward`).

## Verified facts

- **`c_common/tables.py::parse_table`** `def parse_table(entries, sep,
  header=None, rawsep=None, *, default=NOT_SET, strict=True,)`, a
  generator. Link-fixed `_c_common_tables_parse_table_57bf70`; stub was
  `_9f0256`. `_def_param_ctypes` in-unit `[int64_t,int64_t,char*,int64_t,
  int64_t,int64_t]`, caller `[int64_t x6]`. Callers `c_parser/preprocessor.
  py::parse_macros`/`parse_includes`. `NOT_SET` module constant.
- **`c_analyzer/match.py::filter_forward`** `def filter_forward(items, *,
  markpublic=False,)`, a generator; home spelling `.match` on the extern,
  **unqualified** `match_filter_forward_*` C name. Link-fixed
  `_match_filter_forward_2dbb98`; stub `_d07985`. Callers `c_analyzer/
  __main__.py::cmd_analyze`/`cmd_check`. Refused on `set(...)` (Part 3).
- Both are still emitted as WEAK stubs; link is satisfied, runtime is not.

## Implementation plan

1. Land Part 1 (cross-module `_supported_generators` + routing).
2. Re-test these two in the c-analyzer closure:
   - `parse_table`: confirm a `_mojogen_c_common_tables_parse_table_*`
     companion exists in link `objs`; call uses it; `NOT_SET` default
     lowering (`mojo_gen_default_word`, seen for `read_table`) is correct.
   - `match_filter_forward`: needs Part 3 (`set(...)`) to be cpp-eligible;
     **without** Part 3 it remains an honest runtime stub. `_match_filter_
     forward_2dbb98` caller prototype `int64_t,int64_t`.
3. If a generator genuinely cannot be compiled (not eligible), KEEP the
   link-correct WEAK stub; this part then reduces to "verify no runtime
   regression", not "make it run". `parse_table` vs `filter_forward`
   differ: measure separately.

## Files / functions

Same as Part 1. Specifically re-check `_gmp_refuse_or_stub_generators`
ordering vs. the home module's `_gen_cpp_*` success.

## Tests

- c-analyzer end-to-end run; minimal consumer for `parse_table` /
  `match_filter_forward` build→link→run == CPython.
- shared gate; `test_gimple_generator_runner` A/B.

## Honest unknowns

Whether `parse_table` is cpp-eligible in-closure (it is standalone? not
verified independently like read_table). Whether `match_filter_forward`
can ever be eligible before Part 3.
