# PART 1 — `read_table` linked but stubbed at RUNTIME (reuse compiled generator unit)

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`.
**Scope:** one commit. **Depends on:** nothing. **Enables:** Part 2, and
runtime half of Part 4.

## Objective

A consumer `from c_common.tables import read_table` … `for row in
read_table(...)`. Currently **links** (after `_c_common_tables_read_table_
55d2ea` fix) but `read_table` is emitted as a WEAK stub that prints
`read_table: unavailable in compiled mode` and returns `int64_t 0`; the
`for` then iterates `0` → `IndexError`. Goal: `read_table` **runs** and
yields the TSV rows, matching CPython. Reuse the **already-proven** cpp
coroutine unit; do NOT build a new runtime.

## Verified facts (measured, not guessed)

- `read_table` **is cpp-eligible standalone** in `c_common/tables.py`:
  `compile_linked` on just `tables.py` emits `_mojogen_read_table_start/
  resume/send/value/destroy` (unqualified standalone; `_mojogen_c_common_
  tables_read_table_*` in closure). In the *consumer closure* it is stubbed.
- `c_common/tables.py::read_table` is `def read_table(infile, header, *,
  sep='\t', fix=None, _open=open, _get_reader=csv.reader)`, a generator.
- The LINK fix is orthogonal: `read_table` called `_c_common_tables_
  read_table_9f0256`, stub/definition match. Runtime stub returning `0`
  remains. Pre-existing on clean HEAD (`test_gimple_tables_consumer_link`
  links, fails runtime; **not registered** in `tools/suite.py`).
- `read_table` in a consumer does NOT appear in `_unsupported_generator_
  names` in every capture; don't assume it does. `_supported_generators`
  does not contain it in the consumer.
- Separate probe: `read_table` standalone `_mojogen_read_table_start`
  params are `int64_t infile, int64_t header, char * sep, int64_t fix,
  int64_t _open, int64_t _get_reader` (c_client-erased).

## Root cause

`_gmp_refuse_or_stub_generators` adds `read_table` to
`_unsupported_generator_names` and emits a WEAK stub in the consumer unit,
while `read_table`'s real cpp unit is emitted in its home `c_common.tables`
unit. The consumer's `for`-loop lowering chooses the **plain-call** path
(calling the stub) instead of the **`_mojogen_*` generator API**, because
`read_table in gen._supported_generators` (consumer) is False, so
`_is_supported_generator_name(...)`/`_lower_named_call` falls back to the
ordinary call + stub.

## Implementation plan (ordered)

1. **Capture the real refusal.** In a consumer-closure probe, after
   `compile_linked`, print `gen._cpp_refusal_reasons['read_table']` (and
   for `filter_forward`, Part 3). Confirm whether read_table in-closure
   refuses on `set(...)`, `_open=open`, `csv.reader`, `header` typing, or
   nothing (then it's a routing issue, not eligibility). **Do this first;**
   it disambiguates steps 2 vs 3. Instrument `_gen_cpp_gen_unit` callers
   in `mojo/backend_gimple/cpp_async.py`/`module_gen.py` to record.
2. **Propagate supported-generator status cross-module.** `_supported_
   generators` is per-gen. Share it across temp_gens in a closure
   (`emit_resolve.py::_compile_imported_module`, exactly like
   `_unsupported_generator_names` was shared in `fc35a24`). Confirm the
   `c_common.tables` temp_gen's `read_table` `_mojogen` base reaches the
   consumer `gen._supported_generators`.
3. **Route `for`/calls on imported generators to `_mojogen_*`.** In
   `mojo/backend_gimple/emit_calls.py` (`_lower_named_call`) and the
   `for`-loop lowering, check `_is_supported_generator_name`/`_supported_
   generators` **including imported home modules**, not just this unit.
   Emit `<base>_start`/`resume`/`send`/`value`/`destroy`, `base =
   _mojogen_<home>_read_table`.
4. **Don't stub a generator that a sibling compiled.** `_gmp_refuse_or_
   stub_generators` stubs `read_table` in the consumer because it isn't
   cpp-eligible *in that unit*; if step 2 shows a companion object for the
   home module exists, skip adding `read_table` to `_unsupported_generator_
   names` there. (Keep the Part-1 link fixes for genuinely-uncompilable
   generators.)
5. **Link the companion.** Ensure `link_objects_out`/`_link_objects`
   already includes `c_common.tables`'s compiled coroutine object (it
   does in `compile_linked`'s returned `objs`); no new link work.

## Files / functions

- `mojo/backend_gimple/module_gen.py::_gmp_refuse_or_stub_generators`;
  `gen_module_impl` (`_gen_only`/`_unsupported_generator_names`).
- `mojo/backend_gimple/cpp_async.py::_gen_cpp_async_unit` /
  `_gen_cpp_*`; `_cpp_refusal_reasons`; `_supported_generators`.
- `mojo/backend_gimple/emit_calls.py::_lower_named_call`; generator-name
  resolution.
- `mojo/backend_gimple/emit_resolve.py::_compile_imported_module`
  (sharing).
- `gimple_codegen.py::GimpleGen` (`_supported_generators`, `_unsupported_
  generator_names` init).

## Tests (the proof)

- `test_gimple_tables_consumer_link.py` **build → link → run**: output
  `("1","2")` / `("3","4")`. (Register it in `tools/suite.py` once green;
  note it is currently unregistered + red on HEAD.)
- New `test_read_table_consumer_runtime.py` minimal pair (tables.py +
  main.py) → compiled output == CPython.
- re-run shared gate; `test_gimple_generator_runner` A/B.

## Honest unknowns

Whether in-closure read_table refuses at all, or it's purely routing
(step 1 result). Whether `_supported_generators` sharing has ordering
hazards (a consumer runs before the home temp_gen populates it; sorted
module order). No claim that runtime read_table is a small change.

## 2026-12-04 — Part 1 step-1 + minimal-consumer measurements (in progress, not landed)

Round picked **Part 1**. Findings (no compiler change committed yet):

### read_table IS routed to the compiled `_mojogen_*` unit in `compile_linked`
On a **clean official `Tools/c-analyzer` copy + fresh cache**, a minimal
consumer `from c_common.tables import read_table` … `for row in
read_table('data.tsv','a\tb')`:
- `compile_linked` output emits `extern _mojogen_c_common_tables_read_table_
  start/resume/send/value/destroy`, `_funcptr_c_common_tables_read_table_
  9f0256 = (void*)_mojogen_c_common_tables_read_table_start`,
  `mojo_gen_default_word(...,4/5)`, `_mojogen_...start`, `resume`, `value`,
  `destroy`. **read_table is NOT a `_MOJO_STUB` here.**
- `_gmp_refuse_or_stub_generators` is **not** hit with `read_table` in
  `_gen_only`/`_async_only`/`_async_gen` in this consumer.
- `read_table in _supported_generators` (this capture) == False; does not
  prove routing (routing used `_mojogen_*` anyway).
- HOWEVER `fire.py build` of the same consumer **links** but the produced
  binary **fails at runtime** (`Unhandled exception: `, exit 1) — so the
  `compile_linked`-only inspection isn't sufficient; `fire.py build`
  (driver + `build_executable` fallback) differs. **Confirms Part 1's
  "linked ≠ runs"; doesn't yet show which sub-path breaks.**

### The ONE `unavailable in compiled mode` stub is `_resolve_column`, not read_table
Single weak stub emitted: `__attribute__((weak)) int64_t _resolve_column
(...) { mojo_print("_resolve_column: unavailable..."); return 0; }`.
**BUT `_resolve_column` is UNREACHABLE in CPython:** `c_common/tables.py`
(`_normalize`, ~line 331-335) does `raise NotImplementedError` then
`return _resolve_column(raw)`; `_resolve_column` is **not defined
anywhere**; CPython read_table **works** because the call after `raise`
never executes. `_resolve_column` stub != runtime cause. (Separate
pre-existing oddity; stale `__pycache__` also present.) 
Cf. `unknown type name 'MojoGenerator'` family; `read_table` separately
prints `read_table: unavailable...` in the `.tmp/ca` c-analyzer path.

### CPython baseline
`python3 -c "from c_common.tables import read_table; for row in
read_table('data.tsv','a\\tb'): print(row)"` on clean copy → `('1','2')`
`('3','4')`. Compiled binary on identical input → `Unhandled exception`.

### `test_gimple_tables_consumer_link` truth
It uses **`fire.py build`** (NOT raw `compile_linked`) + run. **Unregistered**
in `tools/suite.py`. **Red on clean HEAD** (link OK, runtime fail). My
changes don't regress it.

### `_cpp_refusal_reasons` still unconfirmed for read_table in consumer
Patched `_gmp_refuse_or_stub_generators` capture did not report read_table;
`_cpp_refusal_reasons['read_table']` empty/unset in this consumer capture.
**Step 1 not conclusive.** Likely routing in `fire.py build`'s second
(inline `build_executable`) pipeline, OR a runtime divergence inside the
`_mojogen` unit, not a cpp-eligibility refusal. **Next instrumentation:
compare `compile_linked` C vs. `build_executable` C vs. `driver` client C;
then `lldb`.** Per `CLAUDE.md` debugging recipe.
