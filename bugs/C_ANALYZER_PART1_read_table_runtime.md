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

## 2026-12-04 (cont.) — RUNTIME CAUSE LOCALIZED via `lldb` + `mojo_raise` backtrace

**read_table IS running; it's not a stub.** The earlier `unavailable in
compiled mode` count=1 is `_resolve_column`, which is UNREACHABLE. 

Captured a real backtrace (temporary `execinfo.h backtrace_symbols_fd`
instrumentation in `runtime/fire_runtime.c::mojo_raise`, `_mojo_exc_top<0`
branch; **restored afterward, NOT committed**; per `CLAUDE.md` lldb +
`fire_runtime.c` recipe; lldb `bt` can't catch it because `mojo_raise`
prints + `exit(1)`, doesn't stop). `Unhandled exception:` msg is empty.

```
mojo_raise (libmojostdlib)
c_common_tables__normalize_fix_read_9f63a2 + 336        <== raise site
_mojogen_c_common_tables_read_table_impl...Frame.actor + 1436
...coroutine_handle...resume / _mojogen_..._step / _mojogen_..._resume...
_mojogen_c_common_tables_read_table_resume ...
_gimple_main / _toplevel / main
```

So read_table's `_mojogen_c_common_tables_read_table_impl` calls
**`c_common_tables__normalize_fix_read_9f63a2 (int64_t fix)`** (`_normalize_
fix_read`, `c_common/tables.py:52`, returns `MojoBoundMethod *fix_row`),
and **`_normalize_fix_read` raises**. `c_common/tables.py::_normalize_
fix_read(fix)`: `if fix is None: fix=''`; `if callable(fix): ...`; `elif
isinstance(fix, str): ...`; `else: raise NotImplementedError(fix)`. 

### Both `compile_linked` AND `build_executable` (`compile_to_gimple_with_cpp`) route read_table to `_mojogen_*`
Confirmed in BOTH generated outputs: `_mojogen_c_common_tables_read_table_*`
(17 refs), `_funcptr_..._9f0256`, `mojo_gen_default_word`, start/resume/
value/destroy. **Not a pipeline difference.** Generated C for read_table is
correct. So failure is **runtime `_normalize_fix_read` semantics in
compiled mode**, or **companion linking at build_executable** (it links,
so runtime).

### `fix` typing suspicion
`_normalize_fix_read`'s `fix` param is emitted `int64_t fix`. read_table
(`fix=None` default; consumer passes 2 args) calls it. CPython `fix=None`
→ `fix=''` → `isinstance(str)`. In compiled mode `fix` is `int64_t`; **one
of `fix is None`, `callable(fix)`, `isinstance(fix, str)` diverges**, OR
`raise NotImplementedError(fix)` fires. Need `_normalize_fix_read`'s
compiled __GIMPLE body to see which `_mojo_raise`. read_table standalone
`_mojogen` earlier didn't reach here (it does in consumer closure).

### Next concrete step (not landed)
Get `_normalize_fix_read` full __GIMPLE; confirm which `raise`; check
`fix is None` lowering for a `None`-default int64 param vs `mojo_NONE`;
`callable(fix)` / `isinstance(fix, str)` on int64/word. Honest: **root
cause localized, not fixed.** read_table linking (done) ≠ read_table
running. NOT a Part-1 link re-open.

## 2026-12-04 (cont.) — `_normalize_fix_read` __GIMPLE dumped; `_normalize_fix_read` itself is CORRECT; read_table passes `fix` wrong

Dumped `_normalize_fix_read_9f63a2` full __GIMPLE. Structure is **correct C**:
```
_t1=mojo_word_is_none(fix); if(_t1) fix=_slit_10020 ("");   // fix is None -> ''
_t7=mojo_is_callable_word(fix); if(_t7) {...MojoBoundMethod...}
else { _t13=mojo_isinstance_p((int64_t)fix, 4); if(_t13){...}   // isinstance(fix,str)
       else { mojo_exc_type_set(108472663); mojo_raise(); } }   // NotImplementedError
return mojo_vararg_fn_new(_funcptr_..._fix_row_816ff1,0,1,2,0); // MojoBoundMethod
```
- `fix is None`→`mojo_word_is_none`, `callable`→`mojo_is_callable_word`,
  `isinstance(str)`→`mojo_isinstance_p(...,4)`. 
- raise `_t...; mojo_raise(); goto bb_6;` — but `mojo_raise` doesn't return
  (`_mojo_exc_top<0` → print+exit; `>=0`→longjmp).
- `_slit_10020` (empty-string sentinel for `fix=''`).
- **`_normalize_fix_read` STANDALONE compiled works**: `_normalize_fix_read
  (None)` builds + calls `f(['1','2'])`. (My standalone test then failed
  only at `print(<generator>)` = `TypeError: object is not iterable`, i.e.
  the `fix_row` GENERATOR isn't iterable by `print` in compiled mode — a
  **separate** observation; NOT the read_table raise.) 
- The read_table `_mojogen` **C++ unit** calls `c_common_tables__normalize_
  fix_read_9f63a2` (NOT in generated `.c`; can't `grep` in `.c`). The arg
  `fix` read_table passes is what reaches `bb_8`. **read_table passes a
  `fix` that is not None, not callable, and `mojo_isinstance_p(fix,4)`==0**, 
  in compiled mode. NOT reproducible by `_normalize_fix_read(None)`.
- **Real read_table `fix` default in compiled `_mojogen...start`: need to
  inspect read_table's `_mojogen...start` prologue / `_normalize_fix_read`
  call arg in the coroutine C++.** CPython `fix=None`→`fix=''`→str.

### Secondary separate finding
`print(<fix_row generator>)` → `TypeError: object is not iterable` compiled
vs CPython printing `<generator ...>`. Not read_table-runtime blocker per
se. 

### Status
`_normalize_fix_read` compiled body is CORRECT. read_table **runs**, calls
it, and the **`fix` value read_table passes in compiled `_mojogen` differs**
from CPython's `None`. **NOT fixed.** Need read_table `_mojogen` C++ prologue
`fix` default lowering. (Doc + temporary instrumentation restored.)
