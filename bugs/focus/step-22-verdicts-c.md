# step-22 verdicts (chunk c)

| # | file | verdict | message (first 100 chars) | reason / fix | commit |
|---|------|---------|---------------------------|-------------|--------|
| 23 | test_relaxed_imports.mojo | T | '+' on two strings is refused on this path. A string here is a bare `char *`, so `+` is integer arit | string `+` has no buffer on this path; the file concatenates strings (cmd: fire.py build --formal --no-prove, same message as the sweep) |  |
| 24 | tmpe7tqx39y.mojo | T | main: os.O_RDWR reads 'O_RDWR' out of the imported module `os`, and a module is not a value this pat | `os.O_RDWR`/`O_CREAT` are deliberately absent from `formal/hostmods/os/__init__.mojo` (documented NOT PROVIDED, step 23d): no writable-descriptor producer exists, so the flags would be unreachable stubs |  |
| 25 | tools/test_swarm_class_refresh.py | T | parse error: /Users/mrs/net/chatgpt/claude/mojo-reference2/tools/test_swarm_class_refresh.py:106:61: | not Mojo source (a Python file swept as Mojo; the parse error is at a Python annotation) |  |
| 26 | unescape_c.py | M | __module_body__: sys.stdin reads 'stdin' out of the imported module `sys`, and a module is not a val | message fixed: it cited a deleted doc followed by twelve repeated `(deleted)` tags (a doc rewriter's leftover); collapsed to one tag in the producers (`formal/model/calls.py`, `module.py`, `frames.py`, `build.py`, `macho_linker.py`) and in the tests that quote it; `sys.stdin` itself is a true limit (`sys` deliberately does not declare `stdin`, its hostmod docstring says why) | 0efcafd25 |
| 27 | ../new-modular/Mojo/stdlib/std/algorithm/backend/tile.mojo | C | tile: 'tile_size_list' has no home: this module declares no module-level name by that spelling, and  | `comptime for tile_size in tile_size_list` (line 79) iterates a comptime `List[Int]` struct parameter; the path binds no comptime parameter values. Needs comptime-parameter iteration. Size L |  |
| 28 | ../new-modular/Mojo/stdlib/std/benchmark/compiler.mojo | T | inlined_assembly['', NoneType, 'r,~{memory}', True] is a subscript whose index is a tuple. A value h | `inlined_assembly[...]` is MLIR inline assembly spelled as a tuple-index subscript; there is no MLIR on this path |  |
| 29 | ../new-modular/Mojo/stdlib/std/benchmark/quick_bench.mojo | C | QuickBench.run: `keep` is called, and it is imported from `.compiler`, so the call has to bind a sym | bare call `keep(x)` where `keep[T: AnyType, origin: Origin, //](ref[origin] value: T)` (compiler.mojo:29) needs `T` AND an origin parameter inferred from a `ref` argument; 16d infers only declared types, not origins. Needs origin inference. Size M |  |
| 30 | ../new-modular/Mojo/stdlib/std/builtin/builtin_slice.mojo | T | Slice.write_to: `FormatStruct` is called, and it is imported from `std.format._utils`, so the call h | `FormatStruct(writer, ...)` with `writer: Some[Writer]`: an existential, never bound (16e Q2, B1); true until the caller is monomorphised |  |
| 31 | ../new-modular/Mojo/stdlib/std/builtin/_format_float.mojo | C | _write_float: `isnan` is called, and it is imported from `std.utils.numerics`, so the call has to bi | bare call `isnan(x)` to a generic in `std.utils.numerics` (numerics.mojo:531) from a context whose argument type is not written; needs the caller's value type (16d reads declared types only). Size M |  |
| 32 | ../new-modular/Mojo/stdlib/std/builtin/len.mojo | T | a `...` stands where this path needs instructions to emit, and there are none: a formal image is a c | `len.mojo` declares functions whose body is `...` (the language's no-implementation marker); a formal image needs bodies, and the message says it is refused whether or not it is called |  |
| 33 | ../new-modular/Mojo/stdlib/std/builtin/none.mojo | C | writer.write_string() is a method on a Writer — a multi-field struct, so on this path the receiver i | `writer.write_string()` where `writer` is a multi-field `Writer` struct passed by reference: the by-reference frame receiver work (steps 18a-d). Size L |  |

T=6 M=1 S=0 C=4

## 2026-12-13: re-measured on current master; row 27's sweep classification fixed (partial)

Lane `a20n04-step-22-verdicts-c` re-ran every row that still exists on this
tree (branch `work/a20n04-step-22-verdicts-c`). All seven stdlib rows
(27–33) still refuse with the documented reasons, now in expanded wording;
rows 23–26 were re-checked with minimal repros:

- **23 (`test_relaxed_imports.mojo`, T — unchanged in substance).** The file
  itself no longer exists. A literal `"a" + "b"` now folds and runs (`ab`),
  but variable + variable still refuses with the row's message ("`+` on two
  strings is refused on this path… `LENGTH_DEPENDENT_METHODS`"): runtime
  concatenation needs a buffer sized by both operands and this path has no
  heap for one. True limit; the fix is the string-buffer programme, not a
  row-local change.
- **24 (`tmpe7tqx39y.mojo`, T — unchanged, by design).** `os.O_RDWR` is still
  refused ("'O_RDWR' is imported from `os`, and it is a module-level name of
  another module"), and it is still deliberately absent from
  `formal/hostmods/os/__init__.mojo` (the NOT PROVIDED table: no writable
  descriptor producer exists, so the flags would be unreachable stubs).
- **25 (`tools/test_swarm_class_refresh.py`, T — message changed, verdict
  stands).** No longer a parse error at an annotation: `fire.py build
  --formal` now refuses it as a host-import case (`control` is not a stdlib
  or sibling module from the sweep's root; `unittest` requires a host
  process). It is a Python orchestration test, not a formal target; the
  sweep premise question recorded in chunk a applies to the wording, not
  to this row's disposition.
- **26 (`unescape_c.py`, M — now passes).** The message fix landed in
  `0efcafd25`. The file has since been adapted to the path it claimed not
  to support: it calls `sys.stdin_get()` and the `sys.stdin.read()` line is
  commented out, so `tools/formal_sweep.py` on `unescape_c.py` reports PASS
  (1/1, 2026-12-13). `sys.stdin` itself remains a true limit, as the row
  already said.
- **28, 30, 32 (T — unchanged).** `inlined_assembly[...]` tuple subscript
  (MLIR inline asm; no MLIR on this path), `FormatStruct(writer, …)` with an
  existential `Some[Writer]` receiver, and `len.mojo`'s `...` bodies all
  still refuse with the documented messages.
- **29, 31 (C, size M — unchanged).** Both are the bare-call-to-a-template
  gap the messages themselves now name (the bare-call-to-a-template
  inference doc those messages cite):
  `keep(x)` needs an `Origin` inferred for `ref[origin]` (`compiler.mojo:29`
  `keep[T: AnyType, origin: Origin, //]`), and `isnan(value)` needs
  `dtype`/`width` read off `value: Scalar[dtype]` (`numerics.mojo:531`
  `isnan[dtype, width](val: SIMD[dtype, width])`, called at
  `_format_float.mojo:130`). The inference reads declared types only; that
  is the shared programme both rows wait on, not two row-local fixes.
- **33 (C, size L — unchanged).** `writer.write_string("None")`
  (`none.mojo:54`) on a multi-field `Writer` passed by reference is still
  refused: the by-reference frame-receiver work.

### What landed for row 27 (the tile row, C size L)

Row 27's own gap is unchanged — `comptime for tile_size in tile_size_list`
(`tile.mojo:79`) iterates a comptime parameter list
(`*tile_size_list: Int` on `tile(...)`), and this path binds no comptime
parameter values, so the name has no home. That needs comptime-parameter
iteration; it is a programme, not this round's fix.

What this round fixed is the sweep's handling of that refusal, which the
2026-12-13 re-sweep caught directly: `tile: 'tile_size_list' has no home: …`
fell to **"other refusal"** with a LOUD unclassified-shape finding, because
`tools/formal_sweep_causes.py` had a cause row keyed on `has no home` and
`tools/formal_sweep.py`'s `_REFUSAL_FAMILIES` had no family row — both
tables must name a shape (the export-rule row's 2026-10-05 lesson). Landed:

- `tools/formal_sweep.py`: family row `("has no home", "a name has no home
  on this path")`, placed after the module-global-storage row. The label
  is deliberately neutral about what the unplaced name is (the causes
  table's reason: the printed line does not carry it, so `DType.bool` and
  tile's parameter list are one shape here and different causes there).
- `test_refusal_taxonomy.py`: a SAMPLES entry for the new family, built
  from `formal/model/module.py::unresolved_name_refusal` (not hand-copied),
  so a reword of the producer empties the sample and fails loudly.

Verification: `test_refusal_taxonomy.py` (the taxonomy pin for both
tables); a re-sweep of `tile.mojo` shows it filed under the new family with
no LOUD other-refusal finding for its shape; `test_formal_sweep.py` for the
sweep's own classifiers.

### Remaining, in order

1. Rows 29 + 31 together: the bare-template-call inference programme
   (origin inference for 29; `Scalar[dtype]`-style comptime-parameter
   inference for 31) — one fix in the demand/inference pipeline, two rows
   and the 123-file census the messages cite move with it.
2. Row 27: comptime-parameter iteration — bind `*tile_size_list`-style
   variadic comptime parameters so `comptime for` over them unrolls.
3. Row 33: by-reference frame receivers for multi-field structs.
4. Rows 23, 24, 25, 28, 30, 32 are true limits as documented; they close
   only with their named programmes (string buffer, writable descriptors,
   MLIR, existential monomorphisation, `...` bodies). Proving test for
   each: `python3 tools/formal_sweep.py <file>` reporting `pass`, plus the
   row's minimal repro building and running under `fire.py build --formal`.

## 2026-12-13 (round 2): row 31's inference reader fixed; rows 29/31 end-to-end measured as two named programme steps (partial)

Lane `a20n187-step-22-verdicts-c` (branch
`work/a20n187-step-22-verdicts-c`, base `1c1b478ff`). All seven stdlib rows
(27–33) were re-swept on current master before any change: all seven still
refuse CODEGEN with the documented reasons, every shape classified (no
"other refusal" finding).

### What landed (row 31, the `_format_float`/`isnan` row — inference half)

The bare-call inference reader never believed its own message for the isnan
shape. In `formal/monomorph.py::_bind_from_annotations`, the `SIMD[dtype,
width]` parameter branch bound the element parameter to the argument's
WHOLE annotation and the width to `1` unconditionally, measured:

- `x: Scalar[DType.float32]` → `('Scalar[DType.float32]', '1')`
- `x: SIMD[DType.float32, 4]` → `('SIMD[DType.float32,4]', '1')`

— tuples `instantiate` could only refuse, so a concrete declared argument
inferred nothing. And for the generic caller (`value: Scalar[dtype]`),
`_inferred_binding_ok` rejected only the exact spelling, so
`('Scalar[dtype]', '1')` slipped past the enclosing-parameter guard and
died inside `instantiate` for the wrong reason.

Fix, all in `formal/monomorph.py`: the SIMD branch now decomposes the
argument's own `Scalar[X]`/`SIMD[X, w]` annotation (element → element
parameter, width → width parameter, `1` for a Scalar; a non-SIMD/Scalar
annotation binds nothing here), a `Scalar[tp]` parameter annotation
decomposes the same way, and `_inferred_binding_ok` rejects any binding
that contains an enclosing parameter as a word (`Scalar[dtype]`) or a
`Self.` anywhere in the spelling. Measured after: concrete
`Scalar[DType.float32]` → `('DType.float32', '1')`, concrete
`SIMD[DType.float32, 4]` → `('DType.float32', '4')`, generic
`Scalar[dtype]` and `SIMD[dtype, w]` → `None` (correctly).

Pins (`test_formal_monomorph.py`, both registered): the unit pin above
(`test_a_bare_call_to_a_simd_template_binds_the_element_dtype`) and a
decision-level build-and-run of the same inference branch through a
TYPE-parameter SIMD template (`test_a_bare_simd_template_call_builds_and_runs`,
both architectures, CPython differential).

Verification: the two new pins plus six neighbouring bare-call cases PASS;
`test_formal_monomorph.py` in full: PASS=73 FAIL=3, and all three failures
(a package re-export demand, the non-conforming-struct refusal wording, a
constants-only module) reproduce identically on a clean tree at base
`1c1b478ff` — pre-existing, not this change. `test_refusal_taxonomy.py`:
366/366. Re-sweep of rows 29/31/33 after the fix: unchanged CODEGEN
refusals, no regression against the sweep baseline, no other-refusal
shape. No compiled-path file was touched (`formal/monomorph.py` is
formal-path tooling; `gimple_codegen.py`'s `monomorphize` is a different
module), so no stdlib compile is owed for this slice.

### Why row 31's file still refuses (measured; the remaining programme)

Two independent reasons, both now pinned rather than conjectured:

1. `_write_float` is itself generic: `value: Scalar[dtype]` where `dtype`
   is `_write_float`'s own parameter. Inference correctly returns `None`;
   the file needs a concrete instantiation of `_write_float` from a caller.
2. `isnan[dtype: DType, width: Int, //]` (`numerics.mojo:531`) has
   comptime-VALUE parameters. `instantiate` refuses a bare-literal argument
   (the inferred width `1`) for a FUNCTION template as a boundary-symbol
   demand, by design: the local machinery
   (`mojo/middle/comptime.specialization_args`) owns the BRACKETED call.
   Measured: `instantiate(..., ('DType.float32', '1'))` raises that
   refusal and `demands(...)` for a bare `probe_nan(x)` is `{}`. So even
   the concrete case needs the rewrite step: when inference succeeds but
   `instantiate` refuses as a comptime specialization, rewrite the call
   to the bracketed spelling (`probe_nan[DType.float32, 1](x)`) in
   `rewrite_instantiation_uses`'s bare-call arm and let the specialization
   machinery bind it. Proving test when built: the value-parameter
   `probe_nan` shape above builds and runs bare, the explicit-bracket form
   is unchanged, and the generic caller (`Scalar[dtype]`) still refuses.

### Row 29 (`keep`), measured for the same programme

`infer_bare_call` for `keep` with a concrete `x: Int` still returns `None`:
the `origin` parameter of `keep[T: AnyType, origin: Origin, //]` has no
source in declared types. At the real site it is worse: in
`quick_bench.mojo` `x = func()` where `func: def() thin -> T_out` — `T`
itself is the enclosing `run` template's parameter, read through a
function-typed parameter this reader does not dereference. First bounded
step when this programme resumes: a concrete-caller pin
(`var x: Int = 3; keep(x)` in `main`) deciding the origin spelling for an
owned local, then the function-typed-parameter return-type read, then the
bracket rewrite above (keep is also a value-parameterised function
template in its second parameter).

### Rows 27 and 33, re-measured

Row 27 unchanged: `tile_size_list` still has no home; comptime-parameter
iteration remains the named programme. Row 33 unchanged, with the producer
now named: the refusal is the writer-method table in
`formal/model/methods.py` (the `write_string` row), and `none.mojo` stacks
two gaps — `mut writer: Some[Writer]` is an existential AND a by-reference
multi-field receiver (steps 18a–d) — so neither half alone closes it.

### Remaining, in order

1. The bracket rewrite for value-parameter function templates (above):
   completes row 31's concrete case and is the landing step row 29 also
   needs. Inference for both is now correct where a concrete declared type
   exists.
2. Origin inference + function-typed-parameter return reading for row 29.
3. Row 27: comptime-parameter iteration.
4. Row 33: by-reference frame receivers, then existential monomorphisation.
5. Rows 23, 24, 25, 28, 30, 32: true limits as before.

## 2026-12-14 (round 3): the bracket-rewrite mechanism measured and falsified; the generic refusal's bracket promise qualified to types (partial)

Lane `a20n339-step-22-verdicts-c` (branch `work/a20n339-step-22-verdicts-c`,
base `5cab8ff7b`). All seven stdlib rows (27–33) re-swept on current master
before any change: all seven still CODEGEN with the documented reasons, every
shape classified, no regression against the sweep baseline. Row 26
(`unescape_c.py`) re-swept: PASS (1/1). Rows 23/24's files are still absent;
row 25's round-1 disposition stands.

### What landed (message slice, rows 29/31)

The generic-template refusal told every bare-call reader: "Spelling it
`name[<a type>](...)` will carry the instantiation, and is a workaround for
this gap". Measured this round, that promise is false for a comptime-VALUE
function template across a module boundary. Landed in `6c961424e`: both
copies of the tail (`formal/model/module.py::_generic_inference_tail` and
the generic branch of `_imported_callee_refusal`) now say the bracket carries
**when it names types**, and that a bracket naming values of an imported
function template is refused on this path — the comptime-specialization
machinery answers such a call only in the module that defines the template —
so for those the bracket is no workaround either. The producer docstring
records the measurement beside the sentence.

Pin: `test_the_bracket_workaround_is_qualified_to_types`
(`test_formal_monomorph.py`, both architectures): the imported isnan-shaped
bare call's refusal carries the qualified promise and not the unqualified
one. Verification (all under memslot gb8): `test_formal_monomorph.py`
PASS=74 FAIL=3 against a same-day pre-change baseline of PASS=73 FAIL=3 —
the same three pre-existing failures (package re-export demand,
non-conforming-struct refusal wording, constants-only module), named
identically before and after; `test_refusal_taxonomy.py` 366/366;
`test_formal_specialization.py` PASS=23 FAIL=0; `test_formal_run.py` generic
neighbours PASS=123 FAIL=0. Re-sweep of rows 27/29/31/33 after the change:
unchanged CODEGEN classes, sweep regression check clean, and the qualified
sentence present in the row 29 and row 31 refusals. No compiled-path file
was touched (`formal/model/module.py` is formal-path tooling), so no stdlib
compile is owed for this slice, as in round 2.

### Round 2's remaining step 1, measured: the bracket rewrite cannot work

Round 2's plan was: when inference succeeds but `instantiate` refuses as a
comptime specialization, rewrite the bare call to the bracketed spelling
(`probe_nan[DType.float32, 1](x)`) and let the specialization machinery bind
it. Measured this round (arm64, imported `probe_nan[dtype: DType, width:
Int, //](val: SIMD[dtype, width])` shape, `x: Scalar[DType.float32]`):

- imported **bracketed** `probe_nan[DType.float32, 1](x)`: REFUSED — read as
  a tuple-index subscript, not a specialization at all;
- imported **bare** `probe_nan(x)`: refused with the generic-template
  message (today's sweep row 31);
- same-module **bare** `probe_nan(x)`: builds and runs (prints 7) — the
  local machinery does answer a bare call to a template this unit defines;
- same-module **bracketed**: refused (a stdlib binding error behind it).

And the cross-module value bracket is a *pinned* refusal:
`test_formal_specialization.py`'s `widen[3](5)` case (green today, 23/0)
asserts "brackets cannot be bound … a value rather than a type", on the
ground that the specialization machinery answers value brackets only where
the template is defined. So rewriting bare→bracketed would trade row 31's
refusal for the tuple-subscript refusal, not for a build. The round-2
wording of step 1 is superseded by the design below.

### The corrected next step for rows 29/31 (exact locus)

Admit a bare-INFERRED comptime-value function instantiation as a boundary
symbol — publish the mangled body in the defining module's library and
rewrite the bare call to the mangled name (that last arm already exists:
`rewrite_instantiation_uses`'s bare-call arm rewrites to the sole demap
candidate). The pieces, in order:

1. `formal/monomorph.py::instantiate` (~line 930): the `KIND_FN` bare-literal
   refusal is the wall. It must be lifted **only for the bare-inferred
   provenance** — `value_demands_for`'s admission test uses the same refusal
   to keep bracketed `widen[3]`/`tile[2, 3]` non-demands, and those pins
   (`test_formal_monomorph.py` ×2, `test_formal_specialization.py`) must
   stay refused. So the admission in `_bare_call_demand` (~line 1741, today:
   "`instantiate` … `MonomorphError` → not a demand") needs a provenance
   flag threaded through `instantiate` and `instantiate_all` (~line 2110),
   whose `wanted` dict today merges bracketed and bare-inferred demands
   indistinguishably at `formal/imports.py::instantiation_demands`
   (~line 2666). That threading is the programme, not a one-line lift.
2. Decide the `sqrt`/`count_leading_zeros` name special-case inside that
   refusal (~line 938): keep it (bare-inferred sqrt stays a non-demand,
   matching the comment at `_bare_call_demand`) or drop it with a stated
   reason. Do not let it fall out by accident.
3. Proving test when built: the imported `probe_nan` bare shape above
   builds and runs on both architectures (CPython differential); the
   imported bracketed form is still refused; the generic caller
   (`Scalar[dtype]`, row 31's real site) still refuses; `widen[3]` and
   `Pair[2]` are still not demands.
4. Row 29 then needs, additionally, origin inference for `keep`'s
   `origin: Origin` parameter (no source in declared types today) and the
   function-typed-parameter return read at the real site — unchanged from
   round 2. The message landed this round at least no longer tells row 29's
   reader that spelling an origin in brackets is a workaround.

Real row 31 (`_format_float.mojo`) still needs a concrete instantiation of
`_write_float` itself (`value: Scalar[dtype]` is `_write_float`'s own
parameter) before any of this reaches the file — unchanged from round 2.

### Remaining, in order

1. The bare-inferred value-function admission above (provenance-threaded
   `instantiate`/`instantiate_all`): completes row 31's concrete case.
2. Origin inference + function-typed-parameter return reading for row 29.
3. Row 27: comptime-parameter iteration.
4. Row 33: by-reference frame receivers, then existential monomorphisation.
5. Rows 23, 24, 25, 28, 30, 32: true limits as before.

## 2026-12-14 (round 4): the `sqrt`/`count_leading_zeros` name special-case decided — dropped (partial)

Lane `a20n408-step-22-verdicts-c` (branch
`work/a20n408-step-22-verdicts-c`, base `e8cc867c2`, landing
`5d4423980`). Pre-measure: rows 29 and 31 re-swept on both
architectures before any change — both still CODEGEN with the
documented reasons, every shape classified, no regression against
the sweep baseline. Row dispositions are unchanged this round
(29/31 still C; 27/33 still C; 23/24/25/28/30/32 still true
limits); what landed is round 3's remaining item 2, the
name-special-case decision its item 1 depends on.

### The decision: drop it, keep no name list

Round 3's item 2 asked for a stated decision on the
`sqrt`/`count_leading_zeros` special case inside `instantiate`'s
bare-value refusal (`formal/monomorph.py`, introduced in
`efe3d942d`): keep it, or drop it with a stated reason. Measured
this round, it decides nothing and its continuation would be
incoherent:

- It raised byte-identical text to the generic `KIND_FN` raise
  immediately below it — same message, same exception — so no
  caller could ever have observed it. The two demand readers that
  consume this refusal (`_bare_call_demand`, `value_demands_for`)
  treat any `MonomorphError` as "not a demand", for every name.
- Its guard, `args[0].startswith("SIMD_")`, never matches the
  bare-inferred tuple the admission test is asked with
  (`("DType.float32", "1")`); it matches only a mangled bracket
  spelling, where the generic raise already fired identically.
- `sqrt` (`std/math/math.mojo`), `count_leading_zeros`
  (`std/bit/bit.mojo`) and `isnan` (`std/utils/numerics.mojo`) are
  the same declaration shape — `[dtype: DType, width: …, //]`
  over `SIMD[dtype, width]`, with bodies — as a renamed
  `probe_nan`. There is no intrinsic-by-name handling for them on
  this path to preserve.

So: **dropped.** When provenance threading admits bare-INFERRED
value-function instantiations (remaining item 1 below), admission
must turn on provenance alone, uniformly for every name. A kept
name list would silently exempt `sqrt`/`count_leading_zeros`
while admitting the identical `probe_nan` shape. If a future body
of one of them refuses for its own construct (an intrinsic it
uses), that refusal must name the construct, not the function.
The decision is stated at the refusal in `formal/monomorph.py`,
and the stale comment at `_bare_call_demand` that cited `sqrt` as
a handled case now states the general rule (any `MonomorphError`
from the admission test is not-a-demand; the local machinery owns
the bracketed call, not the bare one).

Pin: `test_no_sqrt_or_count_leading_zeros_name_exception`
(`test_formal_monomorph.py`, registered): `sqrt`,
`count_leading_zeros`, `isnan`, `probe_nan` and a `widen` control
all refuse with one identical suffix modulo the interpolated
`name[args]` prefix, for both the bare-inferred and the
mangled-bracket spellings, and `value_demands_for` stays `{}`
for each bracketed name. A future name-keyed exemption fails
this test by construction.

Verification (all under memslot gb8): the new pin plus four
neighbours PASS (the bracket-workaround qualification, the SIMD
inference reader, the bare-SIMD build-and-run, the
bare-literal-is-only-a-value case); `test_formal_monomorph.py`
in full PASS=75 FAIL=3 — the same three pre-existing failures
named in round 3 (package re-export demand, non-conforming-struct
refusal wording, constants-only module), now with the new pin
making 75; `test_formal_specialization.py` PASS=23 FAIL=0;
`test_refusal_taxonomy.py` 366/366; `test_formal_run.py`
PASS=126 FAIL=0 (including the generic/instantiation neighbours);
`test_formal_imports.py` PASS=84 FAIL=14, with the identical 14
names reproduced on a clean tree at base `e8cc867c2` — pre-existing
on this base, not this change (which in any case cannot change an
outcome: it removed a raise that was byte-identical to the one
that remains). Post-change re-sweep of rows 29/31 on both
architectures: unchanged CODEGEN classes and refusals. No
compiled-path file was touched (`formal/monomorph.py` is
formal-path tooling), so no stdlib compile is owed, as in
rounds 2–3.

Item 1 (provenance threading) was not attempted this round: no
bounded first slice separated cleanly. `instantiation_demands`
merges bracketed and bare-inferred demands into one
`{name: [(args, …)]}` table with no provenance slot, so recording
a tag without threading it through `instantiate`/
`instantiate_all` and every consumer of that table would be
half-threaded divergence, not a landing step. This round clears
the name-based divergence that threading must not inherit.

### Remaining, in order

1. The bare-inferred value-function admission (round 3's design,
   unchanged except that it now applies uniformly to every name,
   `sqrt`/`count_leading_zeros` included): provenance-threaded
   `instantiate`/`instantiate_all`, with `widen[3]`/`Pair[2]`
   still not demands and the generic caller still refusing.
2. Origin inference + function-typed-parameter return reading
   for row 29.
3. Row 31's real site: a concrete instantiation of `_write_float`
   itself before the bare-`isnan` admission reaches the file.
4. Row 27: comptime-parameter iteration.
5. Row 33: by-reference frame receivers, then existential
   monomorphisation.
6. Rows 23, 24, 25, 28, 30, 32: true limits as before.

## 2026-12-15 (round 5): census on base `6cf9a52e0` — ancestry verified, all rows re-measured both architectures, no code change yet

Lane `a20n465-step-22-verdicts-c` (branch
`work/a20n465-step-22-verdicts-c`, base `6cf9a52e0`). Census before code,
per lane protocol. Ancestry (`git merge-base --is-ancestor` against HEAD,
all True): row 26's message collapse `0efcafd25`; row 27's sweep family
`4befa6276` (the `has no home` rows are still present in
`tools/formal_sweep.py:1222` and `tools/formal_sweep_causes.py:292`);
round 2's SIMD/Scalar inference reader `7a6108fff`; round 3's qualified
bracket promise `6c961424e`; round 4's sqrt/`count_leading_zeros` drop
`5d4423980` (the name special case from `efe3d942d`, also an ancestor, no
longer stands in `formal/monomorph.py` — the decision comment is at the
bare-value refusal and `test_no_sqrt_or_count_leading_zeros_name_exception`
is registered). Sibling step-22 docs censused on master, not edited:
a (`8bd16be82` locus 3 and `f6b62cce0` locus 1 are ancestors via
`dc5c085f8`; a's locus 2, parameter string concat, remains and its lane
is still running — not duplicated here), b (`116b86409` rows 17/22
slices are ancestors), d (unchanged since `1863d6031` on this base).

All rows re-measured in ONE `memslot --gb 8` reservation
(`tools/formal_sweep.py -j1` per file, both `--arch arm64` and
`--arch x86_64`; rows 23/24 by minimal repros since their sweep files no
longer exist; row 25 — which the sweep skips under `tools/` — by direct
`fire.py build --formal --no-prove --backend=<arch>`):

| row | file / repro | arm64 | x86_64 | first refusal (both archs identical unless noted) |
|---|---|---|---|---|
| 23 lit | `"a"+"b"` literal | PASS | PASS | folds (1/1) |
| 23 var | `var a; var b; a+b` | CODEGEN | CODEGEN | `'+' on two strings is refused on this path…` |
| 24 from | `from os import O_RDWR` | CODEGEN | CODEGEN | `'O_RDWR' is imported from os, and it is a module-level name of another module…` |
| 24 attr | `os.O_RDWR` | CODEGEN | CODEGEN | `os.O_RDWR reads 'O_RDWR' out of the imported module os…` |
| 25 | `tools/test_swarm_class_refresh.py` | refused | refused | imports `control` (SKIP_DIRS) and `unittest` (host process) — not a sweep file, direct build on both backends identical |
| 26 | `unescape_c.py` | PASS | PASS | 1/1 (message fix `0efcafd25` ancestor; file adapted to `sys.stdin_get()`) |
| 27 | `tile.mojo` | CODEGEN | CODEGEN | `tile: 'tile_size_list' has no home…` (classified family, no LOUD other-refusal) |
| 28 | `compiler.mojo` | CODEGEN | CODEGEN | `inlined_assembly['', NoneType, 'r,~{memory}', True] is a subscript whose index is a tuple…` |
| 29 | `quick_bench.mojo` | CODEGEN | CODEGEN | `QuickBench.run: keep is called, imported from .compiler…` + `_generic_inference_tail` with the qualified promise ("will carry the instantiation when the bracket names types") present verbatim in the tail |
| 30 | `builtin_slice.mojo` | CODEGEN | CODEGEN | `Slice.write_to: FormatStruct is called…` + same qualified tail |
| 31 | `_format_float.mojo` | CODEGEN | CODEGEN | `_write_float: isnan is called, imported from std.utils.numerics…` + same qualified tail |
| 32 | `len.mojo` | CODEGEN | CODEGEN | `a ... stands where this path needs instructions to emit…` |
| 33 | `none.mojo` | CODEGEN | CODEGEN | `writer.write_string() is a method on a Writer — a multi-field struct…` |

No row moved since round 4: 23/24/25/28/30/32 true limits, 26 PASS,
27/29/31/33 still C. `fault`-class check: every CODEGEN line above is a
named refusal, no backend-crash class on either architecture.

Open loci carried into this round, in round 4's order:

1. The bare-inferred value-function admission (round 3 design):
   provenance-threaded `instantiate`/`instantiate_all`; `widen[3]` /
   `Pair[2]` still not demands; generic caller (`Scalar[dtype]`) still
   refuses; imported bracketed value form still refused.
2. Origin inference + function-typed-parameter return reading (row 29).
3. Row 31's real site: concrete instantiation of `_write_float` itself.
4. Row 27: comptime-parameter iteration.
5. Row 33: by-reference frame receivers, then existential
   monomorphisation.
6. Rows 23, 24, 25, 28, 30, 32: true limits (string buffer, writable
   descriptors, sweep premise, MLIR, existential, `...` bodies).

Baselines on master at census (given, to be re-checked at close):
`test_gimple` 517/0, `test_formal_run` PASS=1451 FAIL=0. No code touched
this census commit.

## 2026-12-15 (round 5, locus 1): bare-inferred value-function admission landed — imported `probe_nan(x)` builds and runs; bracketed and generic spellings still refuse

Round 3's design, implemented. `formal/monomorph.py::instantiate` gains a
`bare_inferred` provenance flag (default False = bracketed): the `KIND_FN`
bare-literal refusal now fires only under bracketed provenance, and a
bare-INFERRED tuple falls through to the declaration-kind check, which
admits it only when every bare literal binds a VALUE parameter (a literal
in a TYPE parameter's position still refuses with that check's sentence).
Provenance is threaded, not merged away: `_bare_call_demand` asks its
admission test with `bare_inferred=True`; `_bracketed_calls_pair` derives
a third map (`bare_inferred_calls`) holding the bare-inferred subset of
the typed walk; `instantiate_all` takes the subset beside `wanted`
(`{template: [args]}` or `(template, args)` pairs) and hands each demand
its own provenance. In `formal/imports.py`, `instantiation_demands` keeps
its public shape (the wrapper over the new
`_instantiation_demands_with_provenance`, whose second table is the
bare-inferred subset per declaring module, intersected with the
consumer-struct filter's survivors); the three publishing sites ask the
provenance form — `imported_template_instantiations` (importer's demap),
`_own_instantiations` (own templates, via
`monomorph.own_bare_inferred_demands`), and `build_module_dylib` (new
`demands_bare_inferred` parameter, merged level-by-level in `below` and
into `mine_bare` beside the importer's set, handed to
`_instantiated_sources`), with `formal/build.py`'s `_resolve_imports`
carrying the same pair into its `build_module_dylib` call. `wanted`'s
shape is unchanged everywhere, so `demands_key` (provenance is not part
of artifact identity: same `(name, args)` publishes the same body under
the same mangled name), the library-free edge rule, and every merge read
the table they always did. `value_demands_for` still asks with the
default provenance, so bracketed `widen[3]`/`tile[2, 3]` stay
non-demands.

Measured before/after on this base (both architectures, identical):
imported bare `probe_nan(x)` with `x: Scalar[DType.float32]` — refused
before, builds and prints 7 after; same-module bare still prints 7;
same-module bracketed still refuses (explicit-parameter-list);
imported bracketed still refuses (tuple-index subscript); generic caller
`wrap[dtype]`/`Scalar[dtype]` still refuses, its tail carrying the
qualified bracket promise (round 3's text, grep-verified present and the
unqualified form absent). Unit level: `sqrt`, `count_leading_zeros`,
`isnan`, `probe_nan` and a `widen` control all instantiate under
`bare_inferred=True` and refuse identically under the default;
`("1", "1")` for `probe_nan` refuses under the flag as a TYPE-parameter
binding; `instantiate_all` makes the demand beside its provenance and
fails it without.

Pins (`test_formal_monomorph.py`, both registered, both architectures
where a build is involved):
`test_a_bare_inferred_value_function_instantiation_builds_and_runs`
(CPython differential for the concrete bare shape; bracketed and generic
neighbours refused) and
`test_bare_inferred_provenance_admits_a_value_function_uniformly` (unit
uniformity above). `test_the_bracket_workaround_is_qualified_to_types`
now reads its refusal off the generic caller (the concrete bare call it
used to use builds since this locus); `test_no_sqrt_or_count_leading_zeros_name_exception`
and the bare-SIMD pins keep their default-provenance assertions verbatim.

Verification (all under memslot gb8): `test_formal_monomorph.py`
PASS=77 FAIL=3 (+2 new pins over round 4's PASS=75; the same three
pre-existing failures, identity-checked by direct calls: package
re-export demand, non-conforming-struct refusal wording, constants-only
module); `test_formal_specialization.py` PASS=23 FAIL=0;
`test_refusal_taxonomy.py` 366/366; `test_formal_imports.py` PASS=84
FAIL=14 with the identical 14 names reproduced on a disposable clean
worktree at census base `6cf9a52e0` (removed after) — zero delta. No
compiled-path (gimple) file was touched — `formal/monomorph.py`,
`formal/imports.py`, `formal/build.py` are formal-path tooling — so no
stdlib compile is owed for this locus, as in rounds 2–4.

### Remaining, in order

1. Origin inference + function-typed-parameter return reading for row 29
   (`keep[T, origin: Origin, //]`; measured next).

## 2026-12-15 (round 5, locus 2): origin inference for owned locals + function-typed-parameter return reading landed — concrete `keep(x)` builds and runs; row 29's file still refuses at its generic site and behind `inlined_assembly`

Row 29 measured in two halves, both landed in `formal/monomorph.py`:

**Origin inference.** `keep`'s `origin: Origin` parameter appears in no
annotation — it sits in the `ref[origin]` conversion (the parser records
`param_convs[name] == 'ref'` for the prefix form and drops the bracket's
name; the suffix form `value: ref[origin] T` records no conversion at
all, measured) — so `_bind_from_annotations` could never bind it and a
bare `keep(x)` inferred nothing even with `x: Int` concrete. New reader
`_origin_params_by_fn_param` maps each fn parameter to its origin
parameter from the argument-list text (a `ref[...]`/`mut[...]`/
`inout[...]` bracket in conversion position naming an Origin-annotated
comptime parameter; `Self.o` brackets map nothing), and the binding loop
binds that origin to `MutOrigin` — `Origin[mut=True]`, mutable local
storage — when EVERY fn parameter sharing the origin receives an owned
local/parameter by name (declared annotation present) that is not itself
the enclosing function's `ref` parameter (`enclosing_ref_params`, read
from the enclosing's `param_convs` union its own origin mapping over its
source text, which covers the suffix form the AST drops). Measured:
owned local `var x: Int` and owned parameter forward both bind
`("Int", "MutOrigin")`; a literal binds nothing; `ref`-forwarding in
either spelling binds nothing (an enclosing origin must never take a
concrete spelling); the suffix-form callee binds the same as the prefix
form.

**Function-typed-parameter return reading.** `_declared_types_in_scope`
now contributes a `name()` return-type key from a function-type
annotation (`func: def() thin -> T_out`, which the parser normalizes to
`def ... -> T_out`), for parameters and `var`s alike, stripping a
conversion prefix on the return. Measured: `var x = func()` now types
`x` as `T_out` (generic) or `Int` (concrete `-> Int`). The generic case
then correctly infers NOTHING for `keep(x)` — the binding is the
enclosing template's own parameter, rejected by the existing guard for
the right reason — while the concrete case binds
`("Int", "MutOrigin")` end to end.

End-to-end measured (both architectures, identical): imported bare
`keep(x)` on an owned `Int` local builds and prints 7 (the instantiated
body publishes in the defining library under the mangled name, the call
rewrites to it); the nested row-29 shape with a concrete
`func: def() thin -> Int` builds and prints 7; the generic `T_out` shape
and the `ref`-forwarding shape still refuse at the imported template.
Row 29's file re-swept both architectures after the change: unchanged
CODEGEN at `QuickBench.run`'s `keep` — its site is the generic one
(`x = func()` under `run[T_out]`, nested `call_func`), and behind it
stands row 28's construct in the real `keep` body
(`inlined_assembly[...]`), so the file closes only with a concrete
instantiation programme for `run` and the MLIR programme, not with this
inference. The inference the file was waiting on is the part that
landed; its concrete-caller half is pinned.

Pins (`test_formal_monomorph.py`, both registered):
`test_a_bare_keep_call_with_an_inferred_origin_builds_and_runs` (both
architectures, CPython differential; generic neighbour refused) and
`test_origin_and_function_type_inference_for_a_bare_ref_call` (unit
shapes above, including the scope-table key itself).

Verification (memslot gb8): `test_formal_monomorph.py` PASS=79 FAIL=3
(+2 pins over locus 1's 77; the same three pre-existing failures by
name); row 29 re-sweep both architectures unchanged CODEGEN, no
other-refusal shape. No compiled-path file was touched.

### Remaining, in order

1. Row 31's real site: a concrete instantiation of `_write_float` itself
   before the bare-`isnan` admission reaches the file.
2. Row 27: comptime-parameter iteration.
3. Row 33: by-reference frame receivers, then existential
   monomorphisation.
4. Rows 23, 24, 25, 28, 30, 32: true limits as before. Row 29's file
   additionally waits on a concrete `run` instantiation programme and
   row 28's `inlined_assembly` lowering (its `keep` body).

## 2026-12-15 (round 5, loci 3–5): measured as programmes — nested-instantiation demands, comptime List-parameter binding, existential by-reference receivers

Each remaining locus was probed end-to-end this round (both
architectures, identical outcomes) and is a programme, not a slice;
the measurements and pins below are the next rounds' starting points,
recorded so they are not re-derived.

**Locus 3 (row 31's real site) — demands are read from generic sources,
and template bodies are checked uninstantiated.** Minimal nested shape
measured: `wf[W: AnyType, dtype: DType, //](writer: W, value:
Scalar[dtype])` in one module calling bare `probe_nan(value)` from
another, called concretely (`W=Int`, `value: Scalar[DType.float32]`)
from `main`. The outer instantiation is demanded and admitted; the
build still refuses — in `wflib`'s own build, at the ORIGINAL `wf`
template body (`wf: probe_nan is called... does not export it`) — for
two stacked reasons: (a) the inner demand walk
(`inferred_demands_for`) runs over `wf`'s generic source, where
`Scalar[dtype]` correctly infers nothing, never over the instantiated
concrete body (`value: Scalar[DType.float32]`), where locus 1's reader
binds it; and (b) the uninstantiated template body itself is checked
for imported-callee binding during the defining module's build (the
generic-nocall probe in round 3 measured the same check with no caller
at all), so the file refuses before any instantiated text is walked.
Row 31's real `_write_float[W: Writer, dtype: DType, //](mut writer: W,
value: Scalar[dtype])` is exactly this shape with a trait-bound `W`
whose concrete callers (`simd.mojo`'s `write_to`, generic over
`SIMD[dtype, width]` with an existential writer) are themselves
generic. Closing sequence: (i) demands from instantiated bodies —
after `_instantiated_sources` publishes a concrete body, walk IT for
bare-inferred demands of its module's imports and publish those
instantiations in the respective defining libraries (ordering: the
dep dylibs are built from `below` before `mine` is instantiated, so
this needs a second demand pass or a fixpoint in
`build_module_dylib`); (ii) a decision on checking uninstantiated
template bodies for imported callees, corpus-wide in effect (tile.mojo
and _format_float.mojo both refuse there today); (iii) a concrete
`W` for `_write_float` (its `Writer` trait bound + the existential at
the `simd.mojo` call sites). Pin:
`test_a_concrete_outer_instantiation_does_not_demand_an_inner_bare_call`
(refusal held deliberately; the programme's landing flips it).

**Locus 4 (row 27, tile) — no binding for a comptime List parameter.**
Minimal shape measured: `f[sizes: List[Int]](v)` with
`comptime for s in sizes: acc += s`, called `f[[1, 2, 3]](10)` in the
same module — refuses at the BRACKET (the explicit-parameter-list
sentence; imported, the tuple-index sentence) before any `comptime
for` lowering is reached: there is no binding for a `List[Int]`
comptime parameter to substitute into the body. Behind that in
`tile.mojo` stand an existential `Some[Static1DTileUnitFunc]`
workgroup function called bracketed (`workgroup_function[tile_size](…)`)
and a second overload with a variadic `*primary_tile_size_list: Int`
runtime parameter beside a comptime `List[Int]` one. Closing sequence:
bind comptime List parameters in the explicit-parameter reader
(substitute the list display, as displays already substitute for
struct value parameters), unroll `comptime for` over the substituted
literal, then the existential-function lowering. Pin:
`test_a_comptime_for_over_a_list_parameter_is_refused_at_the_bracket`.

**Locus 5 (row 33, `none.mojo`) — unchanged, two stacked programmes.**
`writer.write_string("None")` on `mut writer: Some[Writer]`: the
writer-method table's multi-field receiver refusal (by-reference frame
receivers, steps 18a–d) AND the existential-never-bound limit (16e Q2
B1) — neither half alone closes it, and no bounded slice separated in
this round's probes (round 2's producer naming stands). Row 33
re-sweep in the final verification below confirms the refusal
unchanged.

### Remaining, in order

1. Locus 3 sequence above (instantiated-body demands fixpoint — the
   bounded first step when it resumes is (i) for the dylib path, with
   the nested pin flipped to build-and-run).
2. Locus 4 sequence above (comptime List-parameter binding first).
3. Locus 5: by-reference frame receivers, then existential
   monomorphisation.
4. Rows 23, 24, 25, 28, 30, 32: true limits as before. Row 29's file
   additionally waits on a concrete `run` instantiation programme and
   row 28's `inlined_assembly` lowering (its `keep` body).

### Round 5 final verification (one gb16 reservation, all of it)

`test_formal_monomorph.py` PASS=81 FAIL=3 (the same three pre-existing
failures by name; +6 pins over round 4's PASS=75 — loci 1–2 build/unit
pins and the two locus 3–4 refusal pins);
`test_formal_specialization.py` PASS=23 FAIL=0;
`test_refusal_taxonomy.py` 366/366; `test_formal_imports.py` PASS=84
FAIL=14, identical names on a disposable clean worktree at census base
`6cf9a52e0` (locus 1 batch); `test_gimple.py` 518 passed / 0 failed
(master baseline stated 517/0 — zero failures, one more case on this
base; no gimple-path file touched); `test_formal_run.py` PASS=1451
FAIL=0 — exactly the master baseline, zero delta. Rows 27/29/31/33
re-swept on both architectures: unchanged CODEGEN refusals with the
census messages, no other-refusal shape. `tools/dangling_doc_refs.py
--ratchet` exit 0 (this doc stays: loci 3–5 above are open programmes
and rows 23–25/28/30/32 true limits). No gate/bootstrap/native/
full-check run (lane rules); no compiled-path file was touched in any
locus, so no stdlib compile is owed.

## 2026-12-15 (round 6): census on base `93955dfd4` — loci 1–2 ancestry verified, rows 27/29/31/33 re-measured both architectures verbatim, loci 3–5 attacked in order

Lane `a20n485-step-22-verdicts-c` (branch
`work/a20n485-step-22-verdicts-c`, base `93955dfd4`). Census before code.
Ancestry (`git merge-base --is-ancestor` against HEAD, all True):
locus 1 `bf325383b`; locus 2 `f484ee1fd`; loci 3–5 assessments
`a0176c67f`. Siblings censused, not edited/duplicated: a is
FULL-closed (`655220dd7` per b's round-9 census note; its doc is gone),
b is running (`05b117172` round-9 census), d is partial (`062b36fa2`
lane close-out). This lane owns only loci 3–5 below.

Rows 27/29/31/33 re-swept (`tools/formal_sweep.py -j1`, one `memslot
--gb 8` reservation per arch), both architectures IDENTICAL CODEGEN,
no other-refusal shape, no regression vs baseline:

- 27 `tile.mojo`: `tile: 'tile_size_list' has no home: this module
  declares no module-level name by that spelling, and the reading
  function declares no local or parameter by it either. …`
- 29 `quick_bench.mojo`: `QuickBench.run: \`keep\` is called, and it is
  imported from \`.compiler\`, so the call has to bind a symbol
  \`.compiler\` exports. That module does not export it …` (qualified
  bracket tail present verbatim).
- 31 `_format_float.mojo`: `_write_float: \`isnan\` is called, and it is
  imported from \`std.utils.numerics\`, so the call has to bind a symbol
  \`std.utils.numerics\` exports. That module does not export it …`
  (qualified bracket tail present verbatim).
- 33 `none.mojo`: `writer.write_string() is a method on a Writer — a
  multi-field struct, so on this path the receiver is the ADDRESS of a
  frame of 8-byte slots, not a file descriptor. …`

No row moved since round 5. Open loci, in doc order: (3) row 31 nested
instantiation — demands from original generic sources + uninstantiated
template bodies checked at file build + existential writer at
`_write_float`/`simd.mojo` sites (nested pin flips when landed);
(4) row 27 comptime `List[Int]` parameter binding; (5) row 33
by-reference frame receivers stacked with existential-never-bound.
Baselines given: `test_formal_run` isolated-verified 1459/0 at
`27deb359c` (fresh counts per touched file owed; monomorph
pre-existing 81/3 must not grow), `test_gimple` 529/0 delta if touched.

## 2026-12-15 (round 6, locus 3): demands from instantiated bodies landed (dylib path) — nested pin flips to build-and-run

Round 5's closing step (i), implemented in `formal/imports.py`.
`build_module_dylib` now grows `mine` to a fixpoint over the concrete
bodies it publishes (`_nested_instantiated_texts`: publish, walk the
instantiated texts for own-template demands — bracketed, value and
bare-inferred — merge, repeat; 32-round bound refused by name),
BEFORE `dkey` is taken, so a nested own demand is part of the
artifact's identity. The same final texts are then walked for demands
on this module's imports (`below`/`below_bare`, merged by the factored
`_merge_demand_tables`) BEFORE the dep libraries are built and before
`library_free_edges` reads `below` — so the edge the inner call needs
is kept, and `check_library_free_calls` no longer refuses the generic
body for a demand its concrete instantiation states (the generic body
is in no image; its declaration is dropped at compile). The demap half
is the same walk read for rewriting: `imported_template_instantiations`'
loop is factored into `_demap_for_consumer_text`, asked over each
instantiated text (which carries no import statements — `paths` is the
attribution), and the combined demap rewrites the extra sources too
(`statements=` is per-source). Traceback-measured before: the refusal
was `check_library_free_calls` (imports.py:4359 via :4862 on that base)
over the generic `wf` body, with `below` empty because the walk read
`Scalar[dtype]`.

Measured: the round-5 nested shape (`wf[W, dtype]` in `wflib` calling
bare `probe_nan(value)`, concretely instantiated from `main`) builds
and prints 9 on arm64 (direct probe) — pin flipped (below). The
generic-caller neighbour (outer call from a generic `wrap[dtype]` in
the executable) still refuses at the imported outer template: the
executable path's demand walk still reads the generic source, and
threading it is the remaining half of (i) — recorded, not attempted
here, because `_resolve_imports` build order has the same shape and
half-threading it would publish outer instantiations whose inner
demands the dep libraries were never asked for.

Pin flipped: `test_a_concrete_outer_instantiation_demands_an_inner_bare_call`
(was `..._does_not_demand_...`, the round-5 refusal hold) — concrete
shape builds and prints 9 both architectures (CPython differential),
generic neighbour refused at `wf`.

Verification so far (memslot gb8/gb16): flipped pin + 17 neighbours
PASS (subset driver: locus 1–2 pins, bracket qualification, census ×3,
imported-struct/dotted/alias demap cases, two-demand-sets,
literal-display/value-bracket). Full-file counts in the round's final
verification. No compiled-path file touched.

### Remaining, in order

1. Locus 3 remainder: (i)-executable half (demands from instantiated
   bodies on the `_resolve_imports` path) and (iii) a concrete `W` for
   `_write_float` — its `Writer` trait bound plus the existential
   writer at `simd.mojo`'s call sites. Row 31's file still refuses
   (generic `_write_float`, no concrete instantiation in the file).
2. Locus 4 (row 27): comptime `List[Int]` parameter binding.
3. Locus 5 (row 33): by-reference frame receivers, then existential
   monomorphisation.

## 2026-12-15 (round 6, locus 4): comptime List-parameter binding landed — `bracket_items` reads a list display as one argument; loop-temp homes for comptime-for fallback

Round 5's closing sequence, first two steps. Measured root cause was a
reader, not a missing binding: `formal/monomorph.py::bracket_items`
expanded a `ListExpr` subscript index into its elements, so
`f[[1, 2, 3]]` (one list-display argument for a `sizes: List[Int]`
parameter) was read as THREE arguments (`'1', '2', '3'`) and matched no
declaration — `all_bracketed_calls` measured `{'f': [('1','2','3')]}`,
`own_demands` `{}`. A comma list is a `TupleExpr`; a `ListExpr` index
can only be the bracket holding a single display. Now only `TupleExpr`
expands. `type_arg_text` already reads the display whole
(`_display_text`), `instantiate` already substitutes it
(`comptime for s in [1, 2, 3]`), and `supplied_bracket_args` (the third
`bracket_items` consumer) now passes one list argument instead of
three scalars.

Second wall, measured by traceback: the instantiated/generic bodies'
`comptime for` over a non-folding iterable falls back to the runtime
loop, whose `_fb{d}` temps the register-allocation walk never reserved
(the walk knew `ForStmt`, not the `ComptimeForStmt` the emitter
converts) — `f: '_fb0' has no home`. Both backends' walks now treat
`ComptimeForStmt` as `ForStmt` for temp reservation (arm64
`walk_for_temps`, x86 `walk`; `else_body` via `getattr`, which the node
does not carry). Folded loops simply leave the temps unused.

Measured: same-module `f[[1, 2, 3]](10)` prints 16 and imported
`g[[4, 5]](10)` prints 19, both architectures (direct probes). Pin
flipped: `test_a_comptime_for_over_a_list_parameter_builds_and_runs`
(was the round-5 refusal hold) — both spellings build-and-run (CPython
differential), dynamic-element neighbour (`[x, 2]`, `x` a bound local)
still refuses at the bracket (no closed spelling). Neighbours PASS:
literal-display, value-bracket, bare-literal ×2, bracketed-annotation,
variadic-bracket (subset 7/7).

Row 27's file re-swept (arm64): still CODEGEN, first refusal UNCHANGED
(`tile: 'tile_size_list' has no home`, classified family, no regression)
— `tile.mojo` stacks three `tile` overloads (variadic runtime
`*tile_size_list` in the second), an existential
`Some[Static1DTileUnitFunc]` workgroup function called bracketed
(`workgroup_function[tile_size](…)`), and generic bodies with no
concrete caller in the file. The List-param binding the row named now
exists and is pinned; the file's remaining walls are the overload/
variadic name-home and the existential-function lowering.

### Remaining, in order

1. Locus 3 remainder (executable-path instantiated demands; concrete
   `W` for `_write_float` + existential writer at `simd.mojo` sites).
2. Row 27 remainder: tile overloads/variadic name-home, then
   existential workgroup-function lowering.
3. Locus 5 (row 33): by-reference frame receivers, then existential
   monomorphisation.

## 2026-12-15 (round 6, locus 5): measured split — by-reference receivers and same-module existentials build; cross-module existential monomorphisation is the remaining programme

Probed end-to-end this round (both architectures where built):

- **Concrete by-reference half: builds.** A two-field struct passed
  `mut` into a function, mutating method called through the receiver,
  writeback lands (`use_it(w)` then `w.total()` both 16). The
  by-reference frame-receiver work (steps 18a–d) already covers the
  shape row 33 named.
- **Same-module existential: builds.** A struct method
  `write_to(mut writer: Some[WriterLike])` called with a concrete `W`
  in the same image dispatches and mutates (prints 11; direct probe
  also printed 1 for the free-function form). The existential binds
  because the concrete implementation is in the image being compiled.
- **Cross-module existential: refuses** at the defining module's own
  dylib build, with the writer-method table's sentence (`writer.write_string()`
  is a method on a Writer — a multi-field struct…). That is row 33's
  real stack (`none.mojo`'s `Some[Writer]` methods compiled in the
  builtin's library, concrete writers at call sites in other modules)
  and locus 3's remainder (iii) (`_write_float`'s existential writer at
  `simd.mojo` sites): closing it is existential MONOMORPHISATION —
  instantiate the existential-taking definition per concrete type
  across the boundary, the same demand shape locus 3 landed for
  templates, but keyed on the existential's concrete witness rather
  than a bracket. Next step verbatim: a call `sink(w)` with `w: W`
  concrete is the witness source, in the caller's module; witness
  demands would ride the instantiated-body walk locus 3 added, with
  `Some[Trait]` parameters reading the argument's declared type. No
  bounded slice separated this round: the sink module's dylib build
  has no witness to instantiate against, and the demand pipeline has
  no witness source yet.

Pin: `test_a_by_reference_receiver_and_same_module_existential_writer`
(both architectures): concrete by-ref builds-and-runs (16/16),
same-module existential method builds-and-runs (11), cross-module
existential refused at the writer-method table (holds the programme).

Row 33 re-sweep in the final verification: unchanged CODEGEN.

### Remaining, in order

1. Existential-witness demands (above) — closes locus 5's cross-module
   half, locus 3's (iii), and row 33.
2. Locus 3's executable-path half (instantiated-body demands in
   `_resolve_imports` order).
3. Row 27 remainder (tile overloads/variadic name-home; existential
   workgroup function — same witness programme as 1, for a function
   existential).

### Round 6 final verification (memslot gb8/gb16 throughout)

`test_formal_monomorph.py` PASS=83 FAIL=3 — the same three pre-existing
failures by name (package re-export demand, non-conforming-struct
refusal wording, constants-only module); +2 over census PASS=81 is the
new locus-5 pin and this base's added case, FAIL count unmoved at 3 as
required. `test_formal_imports.py` PASS=87 FAIL=14 with the identical
14 names reproduced on a disposable clean worktree at census base
`93955dfd4` (removed after) — zero delta. `test_formal_specialization.py`
PASS=23 FAIL=0; `test_refusal_taxonomy.py` 366/366;
`test_formal_run.py` PASS=1472 FAIL=0 (exit 0; the allocation-walk
change for `ComptimeForStmt` temps is in both backends). Rows
27/29/31/33 re-swept both architectures: unchanged CODEGEN refusals
with the census messages, no other-refusal shape, no sweep regression.
`tools/dangling_doc_refs.py --ratchet` exit 0 (this doc stays: loci
remainders above and rows 23–25/28/30/32 true limits are open).
No compiled-path (gimple) file was touched — `formal/monomorph.py`,
`formal/imports.py` and the two formal backends' allocation walks are
formal-path tooling, and no `mojo/middle` file changed
(`bracket_items` is the formal reader; the middle
`specialization_args` ListExpr flattening remains for the through-value
spelling — recorded in locus 4's entry) — so no stdlib compile and no
`test_gimple` delta are owed. No gate/bootstrap/native/full-check run
(lane rules).

## 2026-12-15 (round 7): census on base `5a8363402` — loci 1–4 ancestry verified, rows 27/29/31/33 re-measured both architectures verbatim, remainders attacked in order

Lane `a20n492-step-22-verdicts-c` (branch
`work/a20n492-step-22-verdicts-c`, base `5a8363402`). Census before code.
Ancestry (`git merge-base --is-ancestor` against HEAD, all True):
locus 3 `3db66776f`; locus 4 `6bed7c745`; locus 5 measured split
`e0f3579c8`; loci 1–2 `bf325383b`/`f484ee1fd` (round 6's census hashes,
re-verified True). Siblings censused, not edited/duplicated: a is DONE
(its doc is gone from `bugs/focus/`), b is running (`05b117172` round-9
census is its latest doc commit), d is partial (`062b36fa2` lane
close-out). This lane owns only the three remainders below.

Rows 27/29/31/33 re-swept (`tools/formal_sweep.py -j1`, one `memslot
--gb 8` reservation per arch), both architectures IDENTICAL CODEGEN
(4 files: PASS=0 not-pass=4 each arch), no other-refusal shape, no
regression vs baseline. First refusals verbatim (both archs):

- 27 `tile.mojo`: `tile: 'tile_size_list' has no home: this module
  declares no module-level name by that spelling, and the reading
  function declares no local or parameter by it either. …`
- 29 `quick_bench.mojo`: `QuickBench.run: \`keep\` is called, and it is
  imported from \`.compiler\`, so the call has to bind a symbol
  \`.compiler\` exports. That module does not export it …` (qualified
  bracket tail present verbatim).
- 31 `_format_float.mojo`: `_write_float: \`isnan\` is called, and it is
  imported from \`std.utils.numerics\`, so the call has to bind a symbol
  \`std.utils.numerics\` exports. That module does not export it …`
  (qualified bracket tail present verbatim).
- 33 `none.mojo`: `writer.write_string() is a method on a Writer — a
  multi-field struct, so on this path the receiver is the ADDRESS of a
  frame of 8-byte slots, not a file descriptor. …`

No row moved since round 6. Remainders owned this round, in order:
(1) existential-witness demands — instantiate `Some[Trait]`-taking
definitions per concrete witness across the dylib boundary (closes
locus 5 cross-module, locus 3(iii), row 33's shape);
(2) locus 3 executable-path half (`_resolve_imports` instantiated-body
demands); (3) row 27 tile overload/variadic remainder. Baselines
(given; fresh counts owed at close, deltas only): `test_formal_run`
1472/0 in-lane at a20n485, `test_formal_monomorph` 83/3 same three
names, `test_formal_imports` 87/14 zero-delta (identical names on a
disposable clean worktree if it moves). No code touched this census
commit.

## 2026-12-15 (round 7, locus 1): existential-witness demands landed — `Some[Trait]`-taking definitions instantiate per concrete witness across the dylib boundary (free-function and method forms)

Round 6's locus-5 programme, implemented. The reader
(`formal/monomorph.py::existential_witness_demands` /
`existential_method_witness_demands`) reads a call's declared argument
types exactly as the bare-template reader does (16d): a concrete declared
type — or a constructor-initialised local (`var w = W(…)`, no annotation)
— is the witness; an existential-typed, generic-parameter, or literal
argument states no demand, by the same `_inferred_binding_ok` guard the
template inference uses.  `instantiate_existential` /
`instantiate_existential_method` clone the definition with each
`Some[…]` annotation replaced occurrence-wise by its witness (textual,
from `extract_fn_source` — `_render_function` measured lossy: it drops the
`mut` conversion and a body statement) under a `__existential_` mangled
name.  Publication is in the CALLER's image — the only image that can see
the witness type (the consumer-struct filter's reason) — appended by
`imported_instantiations` on the executable path and compiled as extra
sources of the consumer library on the dylib path, grown to a fixpoint
over clone bodies (`_existential_clone_fixpoint`: a clone calling a second
existential definition at a now-concrete parameter demands that clone),
and rewritten per call site from that site's own declared types (never
the bare-template sole-candidate rule).  The defining side has two halves:
`build_module_dylib` drops the original declaration under a witness
demand (the template rule; part of the artifact identity via `dkey`), and
`library_free_edges` gains the existential twin of the template rule — an
edge whose bindings are all traits / witnessed existentials builds no
library at all, since the clone in the consumer is the only definition
and the original body is the one that refuses for want of a witness
(`check_library_free_calls` exempts exactly the witness-bearing calls,
recomputed by the same reader).  The method form (row 33's
`NoneType.write_to` shape) clones as a free function
(`NT_write_to__existential_W(self: NT, mut writer: W)`) with the receiver
explicit at the rewritten call; the defining library drops the method.

Measured end-to-end (both architectures, CPython differential): the
round-6 cross-module sink shape prints 12 (was CODEGEN at the writer
table); the cross-module method shape prints 16; the generic-forwarder
neighbour (`wrap[W]` calling `sink`) still refuses at the defining build;
the same-module halves of the flipped pin are unchanged (16/16, 11).
Pins: `test_a_by_reference_receiver_and_same_module_existential_writer`
flipped (cross-module free-function and method build-and-run, generic
neighbour held) and `test_existential_witness_demands_and_instantiation`
(unit: reader incl. ctor-var witness and both refusals, occurrence-wise
two-witness substitution, per-site rewrite count, method defs/demands/
clone text).  Bounded first-slice limits, stated: witness spellings are
bare/dotted identifiers backed by a visible struct (or builtin scalar);
the library-free rule attributes by the edge's own path (a re-exported
existential keeps its library and drops via `mine_exist` instead — and a
defining library emptied of its sole function by that drop still meets
the backends' `no function definitions` refusal, the recorded next
shape); pause/resume and bracketed witnesses are not demands.  Row 31's
file and row 33's file still refuse standalone (no concrete caller in
either file); locus 3(iii)'s `simd.mojo` chain now has the demand shape
it was waiting on (a concrete `SIMD[…].write_to(w)` caller states both
witness demands through the fixpoint) — unmeasured end-to-end on the real
file, recorded as such.  No compiled-path (gimple) file was touched.

### Remaining, in order

1. Locus 3 executable-path half (`_resolve_imports` instantiated-body
   demands).
2. Row 27 remainder (tile overloads/variadic name-home; the existential
   workgroup function is now the same witness programme — measured next).

## 2026-12-15 (round 7, locus 2): locus 3 executable-path half landed — `_resolve_imports` and `imported_instantiations` walk own instantiated bodies

Round 6 landed the dylib half (demands from instantiated bodies in
`build_module_dylib`); the executable half was the same walk missing in
both executable readers.  `_resolve_imports`
(`formal/build.py`) now asks `_own_nested_instantiated_texts`
(`formal/imports.py` — the own-only twin of `_nested_instantiated_texts`:
`own_demands` + annotation demands + bare-inferred provenance grown to a
fixpoint over the concrete bodies) for this program's instantiated texts
and merges their template, bare-inferred, and existential demands into
the tables the dep builds consume, before any dep is built.
`imported_instantiations` walks the same texts through
`_demap_for_consumer_text` for the rewrite and seeds the existential
fixpoint with them.  One walk, both readers — they cannot disagree about
which inner demand exists.

Measured (both architectures, CPython differential): the round-6 pin's
generic neighbour — `wrap[dtype]` in the executable calling imported
`wf`, concretely instantiated by `main` — now builds and prints 9 (was
refused at `wf`: the instantiated `wrap` body states the `wf[Int,
DType.float32]` demand its generic source could not); the
executable-resident outer template (`wf` defined in `main`, bare inner
`probe_nan(value)`) builds and prints 9.  Pin flipped:
`test_a_concrete_outer_instantiation_demands_an_inner_bare_call` (concrete
+ wrap + own-resident all build-and-run; the literal-argument neighbour —
no declared type anywhere — still refuses at the imported template).
Locus 3(iii)'s remaining half is now only row 31's real chain
(`_write_float` under a generic `SIMD.write_to` with an existential
writer): the demand shapes all exist; a concrete top-level caller is
what the stdlib file itself does not contain.

### Remaining, in order

1. Row 27 remainder (tile overloads/variadic name-home; the existential
   workgroup function as a function-valued witness — measured next).

## 2026-12-15 (round 7, locus 3): row 27 variadic slice landed — variadic iteration instantiates (same-module + imported), trailing params survive the clone, tile overloads 1–2 build imported; overload 3's mixed bracket measured as the remainder

Measured first, per overload (`tile.mojo` carries four `tile`
declarations): overload 1 (`tile[tile_size_list: List[Int]](…, wg:
Some[Static1DTileUnitFunc])`, bracketed existential call) already builds
imported once locus 4 landed — re-probed here and pinned.  The wall was
overload 2's shape, in four stacked pieces, all measured and all fixed:

1. **Variadic iteration had no home.** `_rewrite_variadic_node` rewrote
   `len(rest)` and `rest[i]` but left `for x in rest` naming a parameter
   the clone's signature (`rest_0 … rest_{n-1}`) never declared — the
   register walk refused `rest`.  It now rewrites the iterable to the
   tuple of extras (tuple iteration over parameters is lowered; measured
   before the change on a plain tuple shape).
2. **The clone renderer silently dropped statements.** `_render_stmt`
   read `ExprStmt.expr` (the field is `value`) and `IfStmt.test`/`body`
   (the fields are `condition`/`then_body`) — every expression statement
   and every `if` in a variadic clone rendered as `pass`, i.e. published
   bodies missing calls.  Both readers fixed to the real fields; loop,
   `var`, augmented-assign, break/continue, member/tuple/list expression
   rendering added.  Shapes still unhandled keep the old `pass`.
3. **Parameters after the star were dropped.** The variadic arm `break`ed
   at `*rest`, publishing a clone whose signature lacked tile overload
   2's trailing `workgroup_function` while its body called it.  Trailing
   params now follow the extras (extras also carry the variadic
   annotation, and `param_convs` pass through to the renderer).
4. **The defining library compiled the original variadic body** — whose
   bare variadic name is unhomed in every image — before the clone was
   reached: `build_module_dylib` now drops a variadic original under a
   demanded arity (the existential-drop rule; in `dkey` via `mine`), and
   trailing-param kwargs (`wg=…`) positionalize at both rewrite sites
   (`positionalize_variadic_kwargs`), because the extern path drops
   kwargs for an unreadable declaration and stranded `wg` against the
   manifest contract ("missing required argument 'wg' — a call with 4
   argument(s) for 5 parameter(s)").

Measured (both architectures, CPython differential): plain variadic
for-loop same-module and imported print 16; tile overload 2 minimal
shape imported (variadic sizes + trailing `Some[F]` workgroup function
called bare) prints 300/303; tile overload 1 minimal shape imported
(List comptime parameter + bracketed existential call) prints 300/303.
Pin: `test_a_variadic_for_loop_instantiates_same_module_and_imported`
(unit clone-text half + the four builds).

**Overload 3 measured as the remainder** (not attempted past diagnosis):
`tile3[[4, 2], 1](…)` — a MIXED bracket (List display + Int literal) on
an imported function template — refuses as `tile3[ListExpr, 1] is a
subscript whose index is a tuple`.  Two stacked reasons, both pinned by
the refusal text: the bracketed demand is dropped (`instantiate`'s
KIND_FN bracketed-value refusal — locus 1's deliberate provenance rule,
correct for `widen[3]`), so no demap rewrite happens; and the multi-index
classification (`subscript_index_is_a_comptime_parameter_list`) can only
classify a base this image's `callee_defs` holds generically, which an
imported template is not, so the bracket reads as a tuple index.
Overload 4 (`tile2d`, twin List brackets) is the same wall twice.
Closing sequence when it resumes: admit a mixed bracketed demand whose
elements are displays/literals for a FUNCTION template when at least one
element is a display (the locus-4 display rule — a display is never a
specialization bracket, so bare-inferred provenance's rationale does not
apply), and classify an imported generic callee in the multi-index
predicate from the linked declaration the extern path already reads.
Row 27's file re-sweep in the final verification below measures what
moved standalone (overloads 3–4 and the generic bodies with no concrete
caller in the file are still refusals there by construction).

### Remaining, in order

1. Row 27 overloads 3–4: mixed-bracket imported-tuple demand admission +
   imported-generic classification in the multi-index predicate (above).

### Round 7 final verification (memslot gb8/gb16 throughout)

`test_formal_monomorph.py` PASS=85 FAIL=3 — baseline 83/3 plus this
round's two new pins (existential unit, variadic build), the same three
pre-existing failures by name (package re-export demand, non-conforming
struct refusal wording, constants-only module).  Three further pins
flipped consequent on locus 2 (callee-own-parameter, bracket
qualification, bare-inferred generic caller — concretely-instantiated
generic wrappers now build through their instantiated bodies; each flip
keeps its refusal half where that half still stands: the unit reader
refusal, the literal-argument refusal with the qualified tail verbatim).
`test_formal_imports.py` PASS=87 FAIL=14 with the identical 14 names
reproduced on a disposable clean worktree at census base `5a8363402`
(removed after) — zero delta.  `test_formal_specialization.py` PASS=23
FAIL=0; `test_refusal_taxonomy.py` 366/366;
`test_formal_run.py` PASS=1475 FAIL=0 on this base (given baseline
1472/0 at a20n485's base; +3 cases landed upstream between bases, zero
failures — run under `--minutes 90` after a first gb16 attempt hit the
20-minute memcap wall under machine load, a TIME failure not a verdict).
Rows 27/29/31/33 re-swept both architectures: 29/31/33 unchanged CODEGEN
with the census messages verbatim; row 27 ADVANCED — its first refusal
is now overload 3's `tile: 'primary_tile_size_list' has no home…`
(was overload 1/2's `tile_size_list`), i.e. the standalone file now
compiles past overloads 1–2 and stops at the measured overload-3 wall
above; no other-refusal shape, no sweep regression.
`tools/dangling_doc_refs.py --ratchet` exit 0 (this doc stays: the
overload 3–4 remainder and rows 23–25/28/30/32 true limits are open).
No compiled-path (gimple) file was touched — `formal/monomorph.py`,
`formal/imports.py`, `formal/build.py` are formal-path tooling — so no
stdlib compile and no `test_gimple` delta are owed.  No
gate/bootstrap/native/full-check run (lane rules).

## 2026-12-15 (round 8): census on base `16d55f176` — a20n492 loci ancestry verified, row-27 overloads 1–4 re-measured both architectures verbatim, overload-3 wall confirmed at both loci

Lane `a20n497-step-22-verdicts-c` (branch
`work/a20n497-step-22-verdicts-c`, base `16d55f176`, parent's landing of
a20n492's final Status). Census before code. Ancestry
(`git merge-base --is-ancestor` against HEAD, all True): locus 1
existential-witness `0552e3785`; locus 2 executable-path half
`6f273e44e`; locus 3 variadic slice `66edaddfe`; round-7 final
verification `955d96a91`. Siblings censused, not edited/duplicated: a is
DONE (its doc is gone from `bugs/focus/`), b and d docs are present and
their lanes running (b/d census only this round).

Row 27 overloads re-measured (minimal imported shapes, both
architectures identical, `memslot --gb 8`):

- **Overload 1** (`tile[[3, 1]]` List comptime param + bracketed
  existential wg call): builds, prints `300\n303\n` — unchanged from
  a20n492.
- **Overload 2** (variadic `*sizes` + trailing existential wg):
  builds, prints `300\n303\n` — unchanged from a20n492.
- **Overload 3 minimal** (`tile3[[4, 2], 1](10)`, mixed List-display +
  Int-literal bracket on an imported FN template, prints 17 when
  built): REFUSED both architectures, verbatim first refusal:
  `tile3[ListExpr, 1] is a subscript whose index is a tuple. A value
  here is one 64-bit word and a list is a flat blob of words, so a
  tuple index has no representation on this path. …` Unit level:
  `all_bracketed_calls` reads `{'tile3': [('[4, 2]', '1')]}` correctly;
  `instantiate` (default provenance) refuses with the KIND_FN
  bracketed-value sentence; `instantiate(..., bare_inferred=True)`
  admits and substitutes correctly (`comptime for s in [4, 2]`,
  `return acc + 1`).
- **Overload 3 real shape** (List+Int bracket, variadic `*primary`,
  trailing runtime param, bracketed existential wg call): REFUSED
  both architectures with the same tuple-index first refusal (the
  demand never reaches the body walls behind it).
- **Overload 4 minimal** (`tile2d[[1, 2], [3, 4]](10)`, twin List
  displays, nested comptime fors): BUILDS both architectures, prints
  `84\n` — twin displays carry no bare literal, so the KIND_FN rule
  never fires and the demand already publishes; round 7's "same wall
  twice" narrows to: overload 4's remaining walls are the real shape's
  (bracketed existential wg call inside nested fors), measured after
  the overload-3 loci land.
- **Standalone `tile.mojo`** (x86_64 sweep, classified family, no
  other-refusal shape): `tile: 'primary_tile_size_list' has no home:
  this module declares no module-level name by that spelling, and the
  reading function declares no local or parameter by it either. …` —
  unchanged. The arm64 sweep this census was refused by the sweep lock
  (`~/.gmojo/cas/formal-sweep-arm64.lock`, a sibling lane's live sweep;
  not overridden, not killed — identify-first says report, not race
  the shared dylib dir); arm64 is covered by the probes above and the
  sweep is re-asked at close.

Owned this round, locus-by-locus: (A) mixed-bracket demand admission —
a bracketed FUNCTION demand carrying at least one list-DISPLAY element
is not the local specialization machinery's call (`widen[3]` stays a
non-demand; bare literals still bind only VALUE parameters); (B) the
multi-index predicate classifying an imported generic callee (today:
`callee_defs` holds only this image's defs, so the unrewritten bracket
reads as a tuple index — a false diagnosis of a comptime parameter
list). Baselines (given; fresh counts owed at close, deltas only):
`test_formal_run` 1475/0, `test_formal_monomorph` 85/3 same three
names, `test_formal_imports` 87/14 identical names. No code touched
this census commit.

## 2026-12-15 (round 8, loci A/B/W1/W3a): mixed-bracket demand admitted, imported-generic multi-index classification fixed, demanded fn-template dropped in defining lib, comptime-for target folds — overloads 3-minimal and 4-real build imported; overload 3-real stops at the joint bracket×variadic programme (W2)

**Locus A — mixed-bracket demand admission (`8c232a986`).**
`formal/monomorph.py::instantiate` lifts the KIND_FN bracketed-value
refusal when any bracket argument is a list DISPLAY
(`_arg_is_list_display`): a display-only bracket already publishes as
a boundary demand today (overload 1), so the mixed bracket
(`tile3[[4, 2], 1]`) is the same shape; its bare literal still binds
only a VALUE parameter via the declaration-kind check, and an
all-literal bracket (`widen[3]`, `tile[2, 3]`) carries no display and
stays a non-demand. Pin
`test_a_mixed_list_display_bracket_on_an_imported_function_builds`
(unit admission + `widen`/`Pair`-type-position neighbours; imported
and same-module print 17, both architectures).

**Locus B — multi-index predicate display class (`0cdbac3bd`).**
`formal/model/layout.py::subscript_index_is_a_comptime_parameter_list`
gains a fourth class: a bare-name bracket carrying a list-display
element is a comptime parameter list whatever the base — a display
element cannot be a data-index word (dict tuple keys refuse container
elements; a 2-D index element is a stride), so the parameter-list
reading is the only one left, and an imported generic callee (absent
from this image's `callee_defs`) no longer falls through to the false
tuple-index sentence. Dotted bases keep the data reading (stated
limit). Pin
`test_a_mixed_bracket_on_an_imported_generic_is_not_a_tuple_index`
(unit predicate incl. plain/dotted neighbours; an unrewritten mixed
bracket refuses as an explicit-parameter list, never a tuple index,
both architectures).

**Locus W1 — defining-library drop for demanded FN templates
(`6ac1a5f7e`).** The wall behind A's clone: the original generic body
compiled UNINSTANTIATED in the defining image refused
`comptime n = len(sec_list)` over a bracket parameter though the
clone's `len([4, 2])` folds. `build_module_dylib` now drops a
demanded FUNCTION template's original body (the `_drop_var` /
existential twin; in `dkey` via `mine`); own-module calls are
rewritten by the combined demap. Pin
`test_a_demanded_function_template_drops_its_body_in_the_defining_library`
(imported prints 18; own-module helper call prints 15; same-module
executable spelling still refuses at the fold — the executable half
is round 5 locus 3(ii)'s uninstantiated-body decision, still open).

**Locus W3a — comptime-for target in the fold tables (`945020bca`).**
A nested `comptime sec = sec_list[i]` refused because the unroll
bound `i` as a runtime local only, never in `_comptime_vals`. Both
backends' `_emit_comptime_target` now also record the target's folded
value per iteration (pop-before-assign so iteration 2+ does not trip
the comptime-store check; the unroll loop saves/restores both tables
around the loop). Pin
`test_a_nested_comptime_binding_reads_the_loop_target` (imported
prints 18 both architectures; same-module held at the fold, as W1).

**Overload 4 closed (`4623f44d3`).** The real `tile2d` shape (twin
List brackets, nested comptime fors, bracketed existential
`workgroup_function[tile_size_x, tile_size_y]`) builds imported and
prints the six tile corners on both architectures — pinned. Census
narrowed round 7's "same wall twice": twin displays carry no bare
literal, so the demand axis already admitted overload 4's bracket;
its remaining walls were W1/W3a-class, now landed.

### Remaining: W2, the joint bracket×variadic demand (measured, exact)

Overload 3's REAL shape (mixed bracket + `*primary_tile_size_list` +
trailing params + bracketed existential wg) now stops at:
`tlib.mojo: tile3_<mangled>: 'primary' has no home` (both
architectures). Measured unit-level: the bracket clone publishes
still-variadic (`*primary: Int` in its signature, body reading
`primary[i]`); the variadic clone alone leaves bracket parameters
free (renderer emits `pass` for the comptime-for, `cleanup` unbound);
and `variadic_demands` reads no demand from a BRACKETED call at all
(`{}` for the shape), so no joint demand exists at any level.
Closing sequence: (i) a joint demand key — bracket args plus the
variadic arity tag — formed in `instantiation_demands`/
`variadic_demands` for bracketed calls to variadic templates;
(ii) `instantiate` composes the axes (variadic-clone the original,
then bracket-substitute the clone, reporting the PUBLIC bracket args
in `instantiate_all`'s made tuples so the demap key stays the
consumer's spelling); (iii) consumer rewrite + trailing-kwarg
positionalization under the joint mangled name (the overload-2
machinery, keyed jointly); (iv) defining-lib drop already covers
both originals (W1 + `_drop_var`). Proving test: the o3-real shape
above builds imported and prints its tile lines on both
architectures; the bracket-only and variadic-only neighbours are
unchanged. Also measured this round, recorded not attempted: an
imported DYNAMIC display element (`tile3[[w, 2], 1]` from a generic
wrapper, `w` the wrapper's value parameter) publishes a clone with
free `w` (`'w' has no home` in tlib) — the demand reader admits a
scope-bound display element where the same-module reader refuses it
at the bracket; a scope guard for display elements is its own slice.

### Round 8 final verification (memslot gb8/gb16 throughout)

`test_formal_monomorph.py` PASS=91 FAIL=2 — clean census base
`16d55f176` freshly measures 86/2 (a20n492's 85/3 was at its older
base; upstream moved one case), so +5 pins and identical FAIL names
(non-conforming-struct refusal wording, constants-only module).
`test_formal_imports.py` PASS=89 FAIL=12 with identical names on the
disposable clean worktree at `16d55f176` (removed after; one run
there read 88/13 — the timing-flaky largest-swept case on both
trees). `test_formal_specialization.py` PASS=23 FAIL=0;
`test_refusal_taxonomy.py` 366/366; `test_formal_run.py` PASS=1477
FAIL=0 (gb16). Rows 27/29/31/33 re-swept both architectures
(arm64 lock from census cleared): 4/4 CODEGEN with the census
messages verbatim, no regression, no other-refusal shape; row 27's
first refusal is unchanged standalone
(`tile: 'primary_tile_size_list' has no home…` — the standalone
image compiles overload 3's generic body, which is W2's axis plus
W1's executable half, neither of which a standalone file exercises).
`tools/dangling_doc_refs.py --ratchet` exit 0 (539 `bugs/`-prefixed
+ 90 bare, all at/below baseline; this doc stays: W2, W1's
executable half, the dynamic-display scope guard, and rows
23–25/28/30/32 true limits are open). No compiled-path (gimple)
file was touched — `formal/monomorph.py`, `formal/imports.py`,
`formal/model/layout.py` and the two formal backends are formal-path
tooling — so no stdlib compile is owed, as in rounds 2–7. No
gate/bootstrap/native/full-check run (lane rules).

## 2026-12-15 (round 9): census on base `334ea6541` — A+B/W1/W3a stack ancestry verified, overloads 1–4 + o3-real + dynamic neighbour re-measured both architectures verbatim, W2 owned locus-by-locus

Lane `a20n504-step-22-verdicts-c` (branch
`work/a20n504-step-22-verdicts-c`, base `334ea6541`, parent's landing of
a20n497 at `f753ddc71`). Census before code. Ancestry
(`git merge-base --is-ancestor` against HEAD, all True): locus A
`8c232a986`; locus B `0cdbac3bd`; locus W1 `6ac1a5f7e`; locus W3a
`945020bca`; overload-4 pin `4623f44d3`; round-8 final Status
`ce314d3d2` via land `f753ddc71`. Siblings censused, not edited/
duplicated: a DONE (its doc is gone from `bugs/focus/`), b and d docs
present and their lanes running (census only this round).

Row 27 overloads re-measured (minimal imported shapes, both
architectures identical, `memslot --gb 8`):

- **Overload 1** (List comptime param + bracketed existential wg):
  builds, prints `300\n303\n` — unchanged.
- **Overload 2** (variadic `*sizes` + trailing existential wg):
  builds, prints `300\n303\n` — unchanged.
- **Overload 3 minimal** (`tile3[[4, 2], 1](10)`): builds, prints
  `17\n` — unchanged (locus A).
- **Overload 4 real** (`tile2d[[3, 1], [2, 4]]`, twin List brackets):
  builds, prints the six corners `3200\n3230\n3202\n3232\n3204\n3234\n`
  — unchanged.
- **Overload 3 real, arithmetic miniature** (`tile3[[4, 2], 1](10, 99,
  3, 5, 7)`: mixed bracket + `*primary` + trailing `primary_cleanup`,
  body `comptime n = len(sec)` / `comptime for i in range(n)` /
  `acc += primary[i] + sec[i] + cleanup`): REFUSED both architectures,
  verbatim first refusal:
  `tlib.mojo: tile3_<mangled>: 'primary' has no home…` (the bracket
  clone publishes still-variadic). Unit level re-measured:
  `all_bracketed_calls` reads `{'tile3': [('[4, 2]', '1')]}`;
  `value_demands_for` admits `('[4, 2]', '1')`; `variadic_demands`
  reads `{}` from the BRACKETED call; the bracket clone keeps
  `*primary: Int` and `primary[i]`; the variadic clone alone renders
  the two comptime statements as `pass` (bracket params free) — no
  joint demand exists at any level, confirming round 8's W2 sequence.
- **Overload 3 real, workgroup shape** (same axes plus bracketed
  existential `wg[sec](…)` / `wg[cleanup](…)`, trailing `wg` by
  keyword): REFUSED both architectures with the same
  `'primary' has no home` first refusal in the bracket clone.
- **Dynamic-display neighbour** (`tile3[[w, 2], 1]` from a generic
  `wrap[w]`): REFUSED both architectures —
  `tlib.mojo: tile3_<mangled>: 'w' has no home…` — the recorded
  free-`w` clone; assess in-scope guard vs record below.
- **Standalone `tile.mojo`** (`tools/formal_sweep.py -j1`, both
  architectures, gb8): CODEGEN both, classified family (a name has no
  home), no other-refusal shape, no sweep regression, first refusal
  verbatim both archs: `tile: 'primary_tile_size_list' has no home:
  this module declares no module-level name by that spelling, and the
  reading function declares no local or parameter by it either. …` —
  UNCHANGED. This is the generic-body axis: the standalone image
  compiles overload 3's generic body uninstantiated (no concrete
  caller in the file), which is W2's axis plus W1's executable half;
  an imported concrete call exercises neither.

Owned this round, in round 8's W2 order: (i) a joint demand key —
bracket args plus the variadic arity tag — for bracketed calls to
variadic templates; (ii) `instantiate` composing the axes, reporting
the public bracket args in `instantiate_all`'s made tuples so the
demap key stays the consumer's spelling; (iii) consumer rewrite +
trailing-kwarg positionalization under the joint mangled name;
(iv) defining-lib drop covering both originals (W1 + `_drop_var`).
Baselines (given; fresh counts owed at close, deltas only):
`test_formal_run` 1477/0 at `bbd64b213`, `test_formal_monomorph`
91/2 same names, `test_formal_imports` 89/12 identical names. No
code touched this census commit.

## 2026-12-15 (round 9, loci W2-a–d): joint bracket×variadic demand landed — overload 3 real builds imported on both architectures; dynamic-display guard landed as refusal-hold; generic-body axis unchanged

**Locus W2-a — variadic clone rendering (`63ac79dab`).** Measured:
the variadic clone rendered `comptime n = len(...)` as `pass` (no
`ComptimeVarStmt` renderer arm) and a `comptime for` as `pass` (the
renderer's bare `getattr(stmt, 'else_body')` raises AttributeError
on `ComptimeForStmt`, which carries no such attribute, into the
blanket except) — silently dropping the binding the loop reads.
Renderer gains the comptime-var arm and `getattr(..., None)`; a
non-literal variadic subscript (`primary[i]`, `i` the loop target)
now tuple-subscripts over the extras (`(primary_0, primary_1)[i]`,
measured folding per iteration on both architectures). Pin
`test_a_variadic_clone_renders_comptime_statements` (unit clone
text + imported build prints 38).

**Locus W2-b — composed instantiate (`80a0bab47`).** A joint demand
`(bracket…, __variadic_<e>_<f>_<t>__)` composes the axes in
`instantiate`: bracket clone first (existing admission), then the
factored `_expand_variadic_fn` spells the extras out under the
joint mangled name (bracket mangling + arity field), with the tag's
fixed/trailing counts re-checked against the declaration read.
`_variadic_tag_parts` is the one tag reader (all three spellings);
the bare-call variadic rewrite arm reads through it too. Pin
`test_a_joint_bracket_and_variadic_instantiation_composes` (unit
half here; build half in W2-c).

**Locus W2-c — joint demand formed and consumed (`1f6c8e654`,
pin extension `276be919c`).** `joint_variadic_demands` pairs bracket
and arity per call site (extras = positional args − fixed −
trailing-not-by-kwarg; a keyword naming a non-trailing parameter
states no joint demand), admitted by `instantiate` itself so an
all-literal bracket stays the local machinery's non-demand. Formed
in `instantiation_demands`, `own_demands` and the instantiated-body
demands; the plain bracket demand for the same prefix is subsumed
(`drop_plain_bracket_demands`) so the still-variadic clone never
publishes in the defining library. Demap keys carry the joint tuple
made by `instantiate_all` (deviation from round 8's "report public
args", recorded: public-only keys would collide two arities of one
bracket; the rewrite instead recovers the tag from the call's total
supplied arguments, exact on the 3-count tag — measured: two
arities of one bracket bind separately, 28/38). Trailing map and
defining-lib variadic drop read the tag at tuple end. Measured:
overload-3-real arithmetic miniature builds imported, prints 26;
the real workgroup shape builds imported, prints `4300\n4303\n`;
both architectures, CPython differential. Same-module neighbour
HELD: refuses at the ORIGINAL generic body (`'primary' has no
home`) — the generic-body axis below.

**Locus W2-d — dynamic-display scope guard (`c58824cc7`).**
Assessed IN SCOPE for the demand-reader half: a display element
naming the reading scope's own template parameter spells nothing
(`display_scope` threaded through the display readers, enclosing
template params passed at the bracket derive and the joint reader;
bare bracket args keep today's reading). Unit: generic-source
`value_demands_for` is `{}` for `tile3[[w, 2], 1]` under `wrap[w]`,
and the concrete body reads closed `[9, 2]`. Build is a
REFUSAL-HOLD: the consumer refuses at the explicit-parameter-list
sentence on both architectures — never a free-`w` clone in `tlib`,
never a tuple index. Making it build is its own next slice: the
concrete demand would have to arrive from the locally-specialized
`wrap[9]` body the backends emit, which no demand walk reads (an
all-literal own FN bracket is the local machinery's by design, so
`wrap` is in no `own_demands` set whose texts are walked). Pin
`test_a_dynamic_display_element_states_no_generic_source_demand`.

**Generic-body axis — assessed, unchanged by design of W2.** The
standalone file still compiles overload 3's generic body
uninstantiated (no concrete caller in the file): first refusal
verbatim both architectures (below). Fixing it is W1's executable
half (round 5 locus 3(ii)'s uninstantiated-body decision,
corpus-wide: drop or stop checking FN template originals in the
executable image when clones exist) — not exercised by any concrete
imported call, and not attempted here; the same-module joint
neighbour above is its minimal pin. W2's imported axis is closed;
the generic-body axis is recorded open with that pin as its start.

### Round 9 final verification (memslot gb8/gb16 throughout)

`test_formal_monomorph.py` PASS=100 FAIL=2 — disposable clean
worktree at census base `334ea6541` measures 97/2, so +3 pins
(W2-a, joint W2-b/c, W2-d) and identical FAIL names (bare call with
a non-conforming struct is refused; constants-only module).
`test_formal_imports.py` PASS=89 FAIL=13 with identical names on
the same clean worktree (removed after) — zero delta (the given
89/12 baseline was at an older base; at `334ea6541` it is already
89/13, the largest-swept case among them).
`test_formal_specialization.py` PASS=23 FAIL=0;
`test_refusal_taxonomy.py` 366/366; `test_formal_run.py`
PASS=1481 FAIL=1 (gb16, `--minutes 90`) — the one FAIL
(`sub_multi_index_comptime_params_names_the_culprit_when_a_builtin_type_is_spelled`,
a refusal-wording pin) reproduces IDENTICALLY on the clean
`334ea6541` worktree (subset run, removed after): pre-existing
upstream of the `bbd64b213` 1477/0 baseline, zero delta from this
lane. Rows 27/29/31/33 re-swept both architectures: 4/4 CODEGEN
with census messages verbatim, no regression, no other-refusal
shape; row 27's standalone first refusal unchanged
(`tile: 'primary_tile_size_list' has no home…`).
`tools/dangling_doc_refs.py --ratchet` exit 0 (this doc stays: the
generic-body/W1-executable axis, the dynamic-display build slice,
and rows 23–25/28/30/32 true limits are open; W2's imported axis —
overload 3 real — is closed). No compiled-path (gimple) file was
touched — `formal/monomorph.py` and `formal/imports.py` are
formal-path tooling — so no stdlib compile is owed, as in rounds
2–8. No gate/bootstrap/native/full-check run (lane rules).

## 2026-12-15 (round 10): census on base `af53f0a5e` — W2 stack ancestry verified, tile standalone + same-module joint + dynamic neighbour re-measured both architectures verbatim, generic-body axis and dynamic-display build slice owned in doc order

Lane `a20n508-step-22-verdicts-c` (branch
`work/a20n508-step-22-verdicts-c`, base `af53f0a5e`). Census before code.
Ancestry (`git merge-base --is-ancestor` against HEAD, all True):
W2-a `63ac79dab`; W2-b `80a0bab47`; W2-c `1f6c8e654`; W2-d
`c58824cc7`; W2-c pin extension `276be919c`; round-9 final Status
`95e09ed90` via landing `af53f0a5e`. Siblings censused, not edited/
duplicated: a DONE (doc gone), b and d docs present and their lanes
running (census only this round).

Re-measured (`memslot --gb 8` per arch/action, both architectures
identical): standalone `tile.mojo` (`tools/formal_sweep.py -j1`, gb8):
CODEGEN both archs, classified family (a name has no home), no
other-refusal shape, no sweep regression, first refusal verbatim:
`tile: 'primary_tile_size_list' has no home: this module declares
no module-level name by that spelling, and the reading function
declares no local or parameter by it either. …` — UNCHANGED.
Same-module joint neighbour (round 9 arith miniature in ONE file,
`tile3[[4, 2], 1](10, 99, 3, 5, 7)`, imported form prints 26):
REFUSED both architectures at the ORIGINAL generic body:
`build: tile3: 'primary' has no home: …` Dynamic-display neighbour
(`wrap[w]` calling imported `tile3[[w, 2], 1]`, `wrap[9](10)` —
W2-d pin): REFUSED both architectures in the CONSUMER at the
explicit-parameter-list sentence (`tile3[ListExpr, 1] is a
compile-time explicit-parameter list on a generic, not a
subscript: … element 1 ListExpr is a bare name this image cannot
resolve …`) — never a free-`w` clone in `tlib`, never a tuple
index. No row moved since round 9.

Owned this round, in doc order: (1) generic-body/W1-executable
half (round-5 locus 3(ii) decision; W1 pin's same-module neighbour
and W3a pin's same-module neighbour are its other minimal starts —
the imported axis drops demanded FN-template originals in the
defining library, the executable image still compiles the original
beside its clone); (2) dynamic-display build slice (demands from
backend-specialized own bodies — assess closable or record
precisely); rows 23–25/28/30/32 true limits stay documented.
Baselines (given; fresh counts owed at close, deltas only, zero-
delta via disposable clean-wt compares removed after):
`test_formal_run` 1481/1 (sole FAIL pre-existing on clean base),
`test_formal_monomorph` 100/2 same names, `test_formal_imports`
89/13 identical names. No code touched this census commit.

## 2026-12-15 (round 10, loci 1–2): generic-body/W1-executable axis and dynamic-display build slice landed — standalone tile.mojo PASSes both architectures, same-module joint builds, dynamic-display builds

**Locus 1 — the executable drops dead function-template originals
(`3fd352266`).** Round 5 locus 3(ii)'s decision, taken: an
uninstantiated FN template body is not checked when no call in the
image binds it. `monomorph.without_template_bodies` gains
`drop_dead_fn_templates`, backed by `_dead_fn_template_names`: a
liveness fixpoint over the POST-REWRITE statement list (roots are
non-template defs, struct methods and module statements; any
`IdentExpr` spelling binds; overloads share a name's verdict), so a
template every call rewrote to its clone — or none reaches — leaves
unanalysed, while a template a remaining call still binds keeps its
original. The build seam passes it EXECUTABLE-only: the executable's
list is the whole image by then (clones appended, calls rewritten in
`_imported_structs`), a library's per-source lists are not, and the
library's demanded originals already drop by name (W1). Measured:
same-module W1 (`len(sizes)` fold) builds 18, W3a nested builds 18,
same-module joint builds 26 — pins flipped to build-and-run, both
architectures, CPython differential; the local-machinery neighbour
(`widen[3]`, all-literal bracket no demand rewrites) keeps its
original and still prints 15 (probed direct, both archs); standalone
`tile.mojo` PASSes the sweep on BOTH architectures (was CODEGEN
`'primary_tile_size_list' has no home…`; sweep moved-other-way, 0
sideways). Two consequent pin flips, both the decision and not a
regression: the keep pin's generic neighbour (`run[T_out]` never
called there) now builds prints 1 with inference unchanged (its
unit pin still PASSes — generic caller still infers `None`), and
`test_formal_run`'s trait-bound case now calls `show(5)` so the
trait wording pin exercises the LIVE template (called shape probed
refusing verbatim both archs; the uncalled shape builds via the
dead-drop).

**Locus 2 — dynamic-display build slice (`ae5e86846`).** Assessed
closable with a narrow admission, landed. Unit probe first:
`instantiate(wrap, ("9",), bare_inferred=True)` admits and
substitutes the closed display (`tile3[[9, 2], 1]`) while default
(bracketed) provenance still refuses, and `widen` admits under the
flag too — so the gate is the BODY shape, not the flag alone.
`_dynamic_display_fn_templates` names FN templates whose body
brackets a call with a list-display element naming their own
comptime parameter; `_dynamic_display_own_demands` admits their
all-literal own bracket calls under bare-inferred provenance
(`instantiate` still refuses a literal in a type position, stating
no demand), merged into `own_demands` and carried in
`own_bare_inferred_demands`. Measured: `wrap[w] -> tile3[[w, 2], 1]`
called `wrap[9](10)` builds imported and prints 22 both
architectures (was the W2-d refusal-hold at the explicit-parameter
list); the generic-source guard is unchanged
(`value_demands_for` from `wrap[w]` source still `{}`), a
widen-shaped control states no demand (`own_demands {}` pinned),
and bracketed provenance is untouched so `widen[3]`/`tile[2, 3]`
cross-module non-demands hold. W2-d pin flipped to build-and-run
with narrowness controls.

Row 27's imported axis (W2, round 9) and now its generic-body axis
are both closed; the dynamic-display neighbour is closed as a
build, not a hold.

### Round 10 final verification (memslot gb8/gb16 throughout)

First full runs surfaced exactly the two consequent flips above
(monomorph 99/3 = keep neighbour; formal_run 1480/2 = trait case +
the pre-existing sole FAIL) — both flipped deliberately with
reasons stated in their pins, then recounted. Final:
`test_formal_monomorph.py` PASS=100 FAIL=2 — disposable clean
worktree at census base `af53f0a5e` measures 100/2 with identical
FAIL names (non-conforming-struct refusal wording, constants-only
module; removed after), zero delta. `test_formal_imports.py`
PASS=89 FAIL=13 — identical 13 names on the same clean worktree.
`test_formal_specialization.py` PASS=23 FAIL=0;
`test_refusal_taxonomy.py` 366/366; `test_formal_run.py`
PASS=1481 FAIL=1 (gb16, `--minutes 90`) — the sole FAIL
(`sub_multi_index_comptime_params_names_the_culprit_when_a_builtin_type_is_spelled`)
reproduces IDENTICALLY on the clean worktree (subset run, removed
after): pre-existing, zero delta. Rows 27/29/31/33 re-swept both
architectures: row 27 PASS both (1 moved other way, 0 sideways);
29/31/33 CODEGEN with census messages verbatim (`keep` imported
template, `isnan` imported template, writer-method table), no
other-refusal shape. `tools/dangling_doc_refs.py --ratchet` exit 0
(no file gained a citation; 539 + 90 at/below baseline). This doc
stays: rows 29/31/33 still refuse standalone (concrete-instantiation
programmes and the existential chain, as recorded in rounds 5–7)
and rows 23–25/28/30/32 are true limits, all documented above; the
generic-body axis and the dynamic-display build slice are closed.
No compiled-path (gimple) file was touched — `formal/monomorph.py`
and `formal/build.py` are formal-path tooling — so no stdlib
compile is owed, as in rounds 2–9. No gate/bootstrap/native/
full-check run (lane rules).

## 2026-12-15 (round 11, loci A–C): dead-original drop generalized to private templates and methods — row 33 PASSes standalone both architectures, rows 29/31 advance to named dependency walls; concrete axes measured to their exact programmes

**Locus A — private FN templates (`formal/monomorph.py`, pins
`test_an_unbound_private_generic_template_is_dropped_in_the_executable`
and `test_a_private_template_demand_forms_but_the_chain_refuses`).**
Round 10's drop read its population from `template_names` (the
export rule), which files `_write_float` as `private` — measured
`template_names(_format_float.mojo) == ['FP']`. The population now
also reads `_instantiation_dependent_shape` off the node (bracket
parameters, a variadic parameter, a `Some[…]` parameter — one
shape reader, also used for the method half below), and liveness
is one fixpoint over UNITS (top-level functions, individual
methods, module statements) in `_dead_instantiation_dependent_defs`;
`_dead_fn_template_names` is its fn half, unchanged in name and
contract. Standalone `_format_float.mojo` no longer refuses in-file
(the `isnan` wall is gone): at the sweep's default 300 s bound the
arm64 run times out in its dependency closure under load (TOOL,
not a verdict); at `-t 1500` both architectures reach the same
dependency wall: `std.memory.unsafe` → `SIMDLength.__rshift__` →
private `_select_register_value` (`FORMAL_known_limits` §1.1's
settled private-export limit) — CODEGEN/DEPENDENCY, recorded as
row 31's file-axis remainder.

Concrete axis, measured in three stacked pieces: (i) demands now
FORM for private templates — `demandable_template_names` (export
set ∪ AST private FN templates) feeds the demand readers only
(`template_closure`, `own_demands`, the bare-inferred own filter,
the dylib own-name filters, the library-free edge rule);
`template_names` itself is untouched, the export rule's one
answer for every export reader. (ii) The shared scope table now
reads a constructor-initialised local's type (`var w = W(10)` →
`W`, the existential reader's ctor-var rule; unit-probed demand
`{_write_float: [(W, DType.float32)]}`), and generic templates
re-exported through a namespace module are filed kind `template`
(`_own_declared_kinds`, via the same shape reader) and exempted
from the plain-symbol check (`_namespace_library`). (iii) The
chain still refuses, measured: with the consumer-struct writer
the consumer-struct filter in `instantiation_demands` drops the
demand (`W` declared only in the consumer), so `fmtlib`'s library
builds with no `mine` demand and compiles the generic original —
the pin holds that refusal at `probe_nan`; with a builtin writer
(`Int`) the demand reaches the defining library but the
executable's rewritten call binds a mangled symbol nothing on
the link line provides (private-template publishing against the
library-free edge). Closing sequence: publish a consumer-typed
FN instantiation in the caller image (the existential-clone
rule generalised to templates — `_demap_for_consumer_text`
currently appends only struct declarations exe-side), then the
private publishing half.

**Locus B — existential methods (row 33 CLOSED standalone).** Pin
`test_an_unbound_existential_method_is_dropped_in_the_executable`:
`NoneType.write_to`-shaped originals (existential parameter, no
witness in the image) drop executable-only; a struct name spelt
in a live unit keeps its candidate methods (trait dispatch
spells no member — over-keep by design). Standalone `none.mojo`
PASSes the sweep on BOTH architectures (was CODEGEN at the
writer-method table); the concrete axis was already closed in
round 7 (cross-module method pin prints 16, green again in the
full run below). Row 33's Done-when — sweep pass plus a
build-and-run repro — is met.

**Locus C — generic methods (row 29 file axis).** Pin
`test_an_unbound_generic_method_is_dropped_in_the_executable`:
`QuickBench.run[...]` overloads drop unbound executable-only
(method filtering on a shallow struct COPY — the shared memoised
parse is never mutated; only instantiation-dependent overloads
leave, a concrete same-name overload stays). Standalone
`quick_bench.mojo` no longer refuses in-file (the `keep` wall is
gone); both architectures now stop at the same dependency wall:
`.bencher` → `time.mojo:311` `min(remaining, UInt64(MAX_SLEEP_NS))`
inside `comptime if is_gpu()` / `is_nvidia_gpu()` (with
`llvm_intrinsic` behind it) — CODEGEN/DEPENDENCY, recorded as
row 29's file-axis remainder. Concrete axis measured and held:
a concrete `q.run(give)` call still refuses at the imported
`keep` — no demand reader forms a generic-METHOD instantiation
(otherwise the programme is round 7 locus 2 for methods), and
behind that stands row 28's `inlined_assembly` in the real
`keep` body.

**Consequent flips (both the decisions, neither a regression).**
(1) Round 7's generic-forwarder neighbour in the by-reference
pin now builds and prints 1: the ctor-var read forms the
`wrap[W]` demand, its instantiated body states the witness —
pin flipped deliberately. (2) The 16e existential-argument pin
now asserts the drop of the uncalled existential-parametrised
body (round 10's decision for this shape) with the B1 guard
pinned unit-level (`infer_bare_call` still binds nothing for a
`Some[Greet]` argument).

### Round 11 final verification (memslot gb8/gb16 throughout)

First full monomorph run surfaced flip (2) above (103/3); flipped
deliberately with reasons, then recounted. Final:
`test_formal_monomorph.py` PASS=104 FAIL=2 — disposable clean
worktree at census base `ca1272479` measures 100/2 with identical
FAIL names (non-conforming-struct refusal wording, constants-only
module; removed after), so +4 new pins, zero delta.
`test_formal_imports.py` PASS=89 FAIL=13 — identical 13 names on
the same clean worktree (removed after). `test_formal_run.py`
PASS=1482 FAIL=0 (gb16, `--minutes 90`) — the given 1481/1
baseline was at the older `af53f0a5e` base; the clean
`ca1272479` worktree also measures 1482/0 (the sole FAIL was
fixed upstream between bases), zero delta from this lane.
`test_formal_specialization.py` PASS=23 FAIL=0;
`test_refusal_taxonomy.py` 366/366. Rows re-swept both
architectures post-change: 27 PASS both (round 10's closure
stands); 29 CODEGEN/DEPENDENCY both (`.bencher` → `time.mojo`
`min`, was in-file `keep` CODEGEN); 31 CODEGEN/DEPENDENCY both
at `-t 1500` (`std.memory.unsafe` → private
`_select_register_value`, was in-file `isnan` CODEGEN; at the
default bound the arm64 run is a TOOL timeout in the closure,
not a verdict); 33 PASS both. No other-refusal shape anywhere.
`tools/dangling_doc_refs.py --ratchet` exit 0. This doc stays:
rows 29/31 remain open at the dependency walls and concrete
programmes above; rows 23–25/28/30/32 true limits unchanged
(assessed only — no named programme of theirs is in this
lane's remainders); rows 26/27/33 are closed (26 PASS since
round 1, 27 round 10, 33 this round). No compiled-path file
was touched — `formal/monomorph.py`, `formal/imports.py`,
`formal/build.py` are formal-path tooling — so no stdlib
compile is owed, as in rounds 2–10. No gate/bootstrap/native/
full-check run (lane rules).

## 2026-12-15 (round 11): census on base `ca1272479` — W1 stack ancestry verified, rows 27/29/31/33 re-measured both architectures verbatim, rows 29/31/33 remainders owned in doc order

Lane `a20n544-step-22-verdicts-c` (branch
`work/a20n544-step-22-verdicts-c`, base `ca1272479`). Census before code.
Ancestry (`git merge-base --is-ancestor` against HEAD, all True): round-10
census `726955922`; locus 1 (dead FN originals, executable-only)
`3fd352266`; locus 2 (dynamic-display build slice) `ae5e86846`; round-10
final Status `e9fb04a58`. Siblings censused, not edited/duplicated: a DONE
(doc gone), b and d docs present and their lanes running (census only).

Rows 27/29/31/33 re-swept (`tools/formal_sweep.py -j1`, one `memslot
--gb 8` reservation per arch/file), both architectures:

- 27 `tile.mojo`: PASS both archs (1 moved other way vs baseline, 0
  sideways, no other-refusal shape) — round 10's closure stands.
- 29 `quick_bench.mojo`: CODEGEN both archs, verbatim first refusal:
  `QuickBench.run: \`keep\` is called, and it is imported from
  \`.compiler\`, so the call has to bind a symbol \`.compiler\` exports.
  That module does not export it …` (qualified bracket tail present).
- 31 `_format_float.mojo`: CODEGEN both archs, verbatim:
  `_write_float: \`isnan\` is called, and it is imported from
  \`std.utils.numerics\`, so the call has to bind a symbol
  \`std.utils.numerics\` exports. That module does not export it …`
  (qualified bracket tail present).
- 33 `none.mojo`: CODEGEN both archs, verbatim:
  `writer.write_string() is a method on a Writer — a multi-field struct,
  so on this path the receiver is the ADDRESS of a frame of 8-byte
  slots, not a file descriptor. …`

No row moved since round 10. Measured root causes for the three
remaining standalone refusals (unit probes, this round): (31)
`reflect.export_exclusions` files `_write_float` as `private`, which
outranks `generic-template`, so `monomorph.template_names` returns
only `FP` for `_format_float.mojo` (1 name) and round 10's dead-FN drop
never sees `_write_float` — private FN templates are outside its
population; (29) `template_names` returns `{}` for `quick_bench.mojo`
— `QuickBench.run[...]` are generic METHODS of a concrete struct, and
the drop covers only top-level FunctionDefs; (33) `NoneType.write_to`
is an existential (`Some[Writer]`) method of a concrete struct —
likewise outside the drop, and its concrete-witness axis already
builds by round 7's existential-witness work (cross-module method pin
prints 16).

Owned this round, in doc order: (1) row 31 — dead-original population
extended to private FN templates, plus the concrete `_write_float`
chain probed end-to-end (`simd.mojo`'s `_write_scalar` sites, existential
writer); (2) row 33 — existential method originals unbound in the image
drop executable-only, concrete axis re-pinned; (3) row 29 — generic
method originals unbound in the image drop executable-only (the file
axis), concrete axis measured against `keep`'s `inlined_assembly`
body (row 28's construct). Rows 23–25/28/30/32 stay documented true
limits (assessed only: none of their named programmes is in this
lane's scope or invited by its remainders). Baselines (given; fresh
counts owed at close, deltas only, zero-delta via disposable clean-wt
compares removed after): `test_formal_run` 1481/1 (sole FAIL
pre-existing on clean base), `test_formal_monomorph` 100/2 same names,
`test_formal_imports` 89/13 identical names. No code touched this
census commit.

## 2026-12-21: the undemanded-original wall is gone (rows 30 and 31; `std.bit`)

**Root cause.** A library compiled the uninstantiated body of every function
and method that is a template only by an annotation (`mut writer:
Some[Writer]`, `val: Scalar`) and of every generic method. Such a body has no
type for its inner generic call (`FormatStruct(writer, ...)`,
`is_negative(val)`), so one method nobody called refused the module and every
importer of it.

**Rule now** (`doc/ABI.md` "Generics", `formal/monomorph.py::
without_undemanded_originals`). A library leaves out the original of a
template, in either spelling, unless its own concrete code reaches it or an
importer demands it. A call with a concrete witness publishes a clone in the
importer's image, as before; a call that states none demands the ORIGINAL
(`ORIGINAL_DEMAND`, part of the library's identity), and that body then builds
or refuses for itself. Formatting a one-field struct that declares `write_to`
or `write_repr_to` is refused by name: it printed the field's word.

**Measured, arm64** (`--no-prove`; the starred ones on this change combined
with c864e1c60, which removes the demand walk's cost):

- 30 `builtin_slice.mojo`: past `Slice.write_to`; now refused because
  `Optional[Int]` has no word to spell `None` (a two-word `Optional`).
- `bit/__init__.mojo`: BUILDS; it was refused at `log2_floor`'s `is_negative`.
- `bit/bit.mojo`: past `is_negative`; refused through `std.sys.info` at row
  30's `Optional[Int]`. `bit/mask.mojo`* the same (it timed out before).
- 31 `_format_float.mojo`*: unchanged, `std.memory.unsafe` ->
  `SIMDLength.__rshift__` -> the private `_select_register_value`
  (`FORMAL_known_limits` 1.1).

**Remaining.** Row 30's two-word `Optional`. A clone published in the
importer's image still states no demand for the bare generic calls in its own
body (`_write_float` at a consumer struct calling `probe_nan`), pinned by
`test_a_private_template_demand_forms_but_the_chain_refuses`.

## 2026-12-21: row 27 through `unswitch.mojo` — the open display demand is gone; next wall is `tile`'s overload set

`std/algorithm/backend/unswitch.mojo` imports `tile`, and its build refused
`tile.mojo` with `'tile_size_remainder' has no home`. The demand
`tile[[tile_size, tile_size_remainder]]` was formed from the generic body of the
SECOND `tile_middle_unswitch_boundaries` overload, with both names open. Two
misses: the enclosing template's parameters were looked up by function name,
which answers for the first overload, and a local `comptime` was read as a type
name. `formal/monomorph.py::_DisplayScope` now spells a display's `comptime`
names by value and forms no demand from an open one; `comptime r = total % size`
folds (`mojo/middle/comptime.py::resolve_var`).

Measured: `tile[[size, rest]]` from a closed instantiation, a method and a
module-level alias builds and runs on arm64 and x86_64
(`test_a_display_spells_comptime_names_by_value`).

Remaining: `unswitch.mojo` is still CODEGEN. It now stops at `tile.mojo ...
exports nothing`, because `tile` is declared more than once with different
signatures. Next step: publish an overloaded template's clones under
per-signature symbols, then rebuild `unswitch.mojo`.
