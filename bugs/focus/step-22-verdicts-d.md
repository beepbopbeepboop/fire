# step-22 verdicts (chunk d)

| # | file | verdict | message (first 100 chars) | reason / fix | commit |
|---|------|---------|---------------------------|-------------|--------|
| 34 | ../new-modular/Mojo/stdlib/std/builtin/type_aliases.mojo | T | (both archs, round 11) BUILDS rc=0 -- was: the module-level comptime binding 'Never' is initialized from an MLIR type template | RESOLVED for this file (round 11 locus (ii), 2026-12-15): `Never`/`EllipsisType` admitted as OPAQUE compile-time tokens (`OPAQUE_MLIR_TOKEN_BINDINGS`, `formal/model/layout.py`) -- no folded word, usable in type/bracket positions, refused at every read that needs a word (pinned). `type_aliases.mojo` builds on both architectures |  |
| 35 | ../new-modular/Mojo/stdlib/std/format/repr.mojo | T | value.write_repr_to() is a method call on a value, and this backend lowers only add, append, clear,  | `value.write_repr_to(...)` on `repr[T: Writable](value: T)`: the refusal now names the trait-bound generic parameter instead of guessing the receiver is `'int'` (round 8, 2026-12-15). Round 16 (locus iii-2): consumer-image publication for trait-bound FN-template instantiations LANDED (bare + bracketed pin shapes build and run both archs; defining library declines, filter + unconditional original drop). Standalone `repr.mojo` as entry is unchanged (no consumer, defining module) |  |
| 36 | ../new-modular/Mojo/stdlib/std/memory/alloc.mojo | T | ThinAllocation_1_T_1_T.write_to: `FormatStruct` is called, and it is imported from `std.format._util | `FormatStruct(writer, ...)` with `writer: Some[Writer]`: existential, never bound (16e Q2, B1). Round 12 (locus iii): with a concrete witness the existential method NOW clones cross-module and its defining library builds symbol-less instead of `no function definitions` (divert landed, pinned); the effectful-`__init__` inline wall is LANDED (round 15, locus iii-1: `CONSTRUCTION_INIT_STEPS`, pin shape builds and runs both archs) -- shared with rows 39-next/30. Standalone `alloc.mojo` has no witness in-file, so the row's first construct is unchanged and the row now waits on a concrete witness only |  |
| 37 | ../new-modular/Mojo/stdlib/std/origin/__init__.mojo | T | (both archs, round 11) BUILDS rc=0 -- was: the module-level comptime binding 'ImmStaticOrigin' is initialized from an MLIR attribute template | RESOLVED for this file (round 11 locus (ii), 2026-12-15): the row-37 decision is OPAQUE origin tokens (not MLIR-attribute lowering) -- `ImmStaticOrigin`/`OriginSet` admitted as tokens with no word, reads refuse (pinned); parametric templates exempt since round 7. `origin/__init__.mojo` builds on both architectures, which also unblocks row 40's alias |  |
| 38 | ../new-modular/Mojo/stdlib/std/os/path/path.mojo | M | path.mojo imports 'std.sys.info', which cannot be built either: Slice.write_to: `FormatStruct` is called ... (both archs, round 14 census) | ADVANCED (round 10, 2026-12-15): the round-9 `...pathlike` import stop is fixed -- `_reexport_defining_module` now composes a relative consumer spelling by FILE PATH (`..pathlike`), and the chain builds past both `PathLike` and round 1's `getpwnam` re-export (`std.pwd` followed to its defining module) to the row's ORIGINAL construct: generic `stat[PathLike]` (`os/fstat.mojo:179`) called bare from generic `getsize[PathLike: stdPathLike]` (`path.mojo:398`) as `stat(path.__fspath__())` -- argument type is a trait-method return, and the caller itself is generic with no concrete instantiation in the file (nested-instantiation programme, locus iii). See Status rounds 10/14 | f62e67127 |
| 39 | ../new-modular/Mojo/stdlib/std/random/_rng.mojo | C | _rng.mojo imports 'std.os.os', which cannot be built either: Slice.write_to: `FormatStruct` is called ... (both archs, round 10; advanced PAST `isnan`) | ADVANCED (round 10, 2026-12-15): `isnan(range)` in `_RandomState.random_float64` now binds -- chunk c's provenance admission (`bf325383b`) plus this lane's (i-b): the bare walks read a struct METHOD as its own scope (`_scoped_node_walks`; the method's `Float64` params settle `range`, measured reader-empty before) and `SIMDLength` is admitted as a value annotation for the real `isnan` width (formal-local supplement in `instantiate`'s kind check). The file's next wall is locus (iii)'s: `std.os.os` -> `Slice.write_to`'s `FormatStruct(writer: Some[Writer], ...)` existential. Field-type inference (400ce6db0) and alias message (round 1) stand -- see Status rounds 2/6/10 | 400ce6db0 |
| 40 | ../new-modular/Mojo/stdlib/std/sys/arg.mojo | C | argv returns a frame address, and the returned-frame convention needs a caller to reserve a block ... argv is this image's ENTRY (both archs, round 11; advanced PAST Span construction) | ADVANCED (round 11 locus (ii), 2026-12-15): `Span[StaticString, ImmStaticOrigin]` now BINDS -- opaque tokens (row 37) + `instantiate` completion for Span's deduced `mut` prefix and defaulted `address_space` (measured: EVERY Span[...] construction demand failed exact-arity before, MutOrigin included) + `Self._PointerType` expansion in the inlined `__init__`. The standalone file build now stops at the returned-frame convention for `argv` (multiword Span return from this image's entry). Round 18 MEASURED as a library import: the entry-frame wall does not fire (bind audit instead); `Pointer.unsafe_dangling()` lowered to the fresh word (both backends, pinned), leaving exactly one provider decision -- `KGEN_CompilerRT_GetArgV` on the formal link line. Classification (round 4, 25fc064bc) stands, gap clause narrowed -- see Status rounds 11/18 | 25fc064bc |
| 41 | ../new-modular/Mojo/stdlib/std/utils/_serialize.mojo | T | _serialize_elements[serialize_fn, True] is a compile-time explicit-parameter list on a generic, not  | `_serialize_elements[serialize_fn, True]`: `serialize_fn` is a comptime FUNCTION-valued parameter; no runtime word. Classification fixed (round 3, d37f7d208). Round 17 (locus iii-3): declared-function provenance admission LANDED -- concrete bracketed demands publish forwarded clones in the consumer (both pin shapes build and run both archs). Standalone file unchanged (forwarded placeholder, no concrete caller in-file; classification intact) | d37f7d208 |

T=5 M=1 S=0 C=2

## 2026-12-13: PARTIAL -- row 38's message fixed (f62e67127, branch work/a20n02-step-22-verdicts-d); rows 39/40 verified already-diagnosed; T rows re-measured

All eight rows re-measured 2026-12-13 on this tree with
`fire.py build --formal --no-prove --backend=arm64` (memslot-wrapped).
No row builds that did not build before; what changed is row 38's
diagnosis, which was false about the file it named.

**Row 38 (the landed fix, verdict C -> M).** `path.mojo` now stops at
`_user_home_path`: "`getpwnam` is called, and it is imported from
`std.pwd` ... **`std.pwd` binds `getpwnam` only by re-export**". Before,
`model.export_rule_for` read `std/pwd/__init__.mojo` for a FunctionDef,
found none (a package `__init__` defines nothing; line 25 is
`from .pwd import getpwnam, getpwuid`), answered ABSENT, and the refusal
claimed "declares no function or struct named `getpwnam` at all ... an
alias or a re-export spelled in the importer, or a misspelling". The same
false answer fired for `std.memory`/`Pointer` (building `std/pwd/pwd.mojo`
directly) and `std.sys`/`is_gpu` (building `std/os/fstat.mojo`). Fix:
`EXPORT_RULE_REEXPORTED` in `formal/model/strings.py`; `export_rule_for`
and `_imported_callee_refusal` in `formal/model/module.py` recognise a
name bound by a top-level from-import in the defining module's own source
(either spelling of an aliased re-export) and say the symbol is the
defining submodule's, forwarded under the package's name; the parallel
reader `formal/build.py::_export_rule_for` takes the same answer.
Remaining for row 38: the underlying build failure is unchanged --
`std.pwd`'s `.pwd` submodule does not build on this path (its chain
reaches `_DLCallable.__call__`'s `Pointer` call, now diagnosed at the
`std.memory` re-export) -- and behind `getpwnam` sits the row's original
`stat`, a bare call to the generic `stat[PathLike]` in `os/fstat.mojo:179`,
which is the bare-call-to-a-generic-template inference gap named in the
refusal message itself.

**Row 39 (verified, no change this round).** The alias half is already
landed upstream (`formal/imports.py::check_library_free_calls` passes
`alias_of`; `test_formal_monomorph.py::test_a_refusal_for_an_aliased_import_names_the_alias_and_the_real_name`
is headed "step 22 row 39"): the message opens "`PhiloxRandom` is this
file's own alias for `Random` (`from .philox import Random as
PhiloxRandom`)" and then gives the generic-template reason. What remains
is exactly that reason: `_PhiloxWrapper.__init__`'s bare
`PhiloxRandom(seed=seed)` assigns a field declared `PhiloxRandom[10]`
(`Random[rounds: Int = 10]`, `philox.mojo:54`), so the inference shape is
"bare template call whose type argument is a declared field type" --
scoped and measured in the formal bare-call inference note the refusal
message names, not a row-38-shaped message fix.

**Row 40 (verified, no change this round).** The message now names
element 2 alone ("element 1 `StaticString` is a type this image knows;
and element 2 `ImmStaticOrigin` is a bare name this image cannot
resolve", `formal/model/layout.py::_comptime_param_element_sentence` +
`_UNRESOLVABLE_NAME_SHAPES`, with `StaticString` put in
`BYTE_BLOB_TYPE_CTORS` in `formal/model/types.py` for this file). It is
correctly diagnosed as row 37's limit propagating: `ImmStaticOrigin` is
`Origin[_mlir_attr[...]]()` in `std/origin/__init__.mojo`, which does not
build. Making `sys/arg.mojo` build needs builtin origin bindings (opaque
origin tokens for the `Origin[_mlir_attr[...]]` aliases) or the row-37
MLIR-attribute lowering -- size M, dependent on that decision.

**T rows re-measured unchanged.** 34 (`Never` MLIR type template), 35
(`value.write_repr_to()` on a generic receiver), 37 (`AnyOrigin` MLIR
attribute template) and 41 (`_serialize_elements[serialize_fn, True]`,
function-valued comptime parameter) refuse at the same first construct
with the same reasons. 36 (`memory/alloc.mojo`) now stops earlier, at
`_alloc_bytes`'s `abort` imported from `std.os` -- diagnosed by the new
row-38 message, since `std.os` binds `abort` only by re-export; the
`FormatStruct(writer, ...)` existential (`writer: Some[Writer]`) in
`ThinAllocation_1_T_1_T.write_to` is unchanged behind it.

**Tests run 2026-12-13.** New
`test_formal_imports.py::test_a_reexported_name_is_not_reported_absent`:
PASS (direct). Neighbours direct: `test_the_refusal_says_a_module_declares_no_such_name`
PASS, `test_a_callee_the_module_declares_nowhere_names_that` PASS,
`test_merge_master_definitions_regression.py` PASS,
`test_refusal_taxonomy.py` PASS (365/365). Two pre-existing failures,
identical on a pristine HEAD worktree and therefore not this change:
`test_a_call_to_a_name_the_module_does_not_declare_says_so` and
`test_the_export_refusal_names_the_rule_that_actually_applied` (both
expect message phrases that exist nowhere in the current source).
Live spot-checks: the eight `fire.py build --formal` runs above; only
the row-38 (and, incidentally, row-36) message text changed. No
`fire_compiler.py`/`gimple_codegen.py`/`module_loader.py`/
`mojo/backend_gimple/*`/`mojo/middle/*` file was touched, so no
stdlib-suite run was owed; full `test_formal_imports.py` was not run
(build-heavy), only the tests named above.

## 2026-12-13 (round 2): PARTIAL -- row 39's field-type inference landed (400ce6db0, branch work/a20n142-step-22-verdicts-d); rows 38/40 measured programme-sized and unchanged

**Row 39 (landed).** The remainder round 1 named — "bare template call
whose type argument is a declared field type" — is implemented in
`formal/monomorph.py` only:

* `annotated_construction_demands` gained the field arm: `self.f = Base(...)`
  in a method of a struct declaring `var f: Base[...]` states the same
  demand as `x: Base[...] = Base(...)`, through the one shared
  `demand_for` validation (so the two spellings cannot drift).
* The annotation-spelling rule (`_ANNOTATION_TYPE_ARG_RE`) now admits an
  integer literal — a comptime-VALUE argument (`Random[10]`), whose text is
  its spelling; `instantiate` remains the admission test.
* `inferred_demands_for` (the imported-module entry) takes the same reader,
  translating the consumer's spelling through `local_defining_names`
  (`PhiloxRandom` -> defining `Random`, row 39's alias), admitted by
  `instantiate` under that entry's tolerate-unreadable policy.
* `rewrite_instantiation_uses`' annotated arm resolves through
  `local_defining_names` too (it previously looked the consumer spelling up
  in a demap keyed by defining names, so an aliased annotated construction
  was never rewritten).

Live measurement, before/after on `_rng.mojo` (`fire.py build --formal
--no-prove --backend=arm64`, memslot gb8): before, the build stopped at
`_PhiloxWrapper.__init__`'s `PhiloxRandom(seed=seed)` with the
generic-template refusal. After, it passes that construct and stops at
`_RandomState.random_float64`'s `isnan(range)` — a bare call whose
argument `range` has no written type (`var range = max - min`): that is
the general bare-call inference programme (the refusal's own
`bugs/FORMAL_a_bare_call...` note, 123 measured files), not this row.
`_rng.mojo` therefore still does not BUILD; row 39's named construct is
resolved and the file's verdict stays open on the next one.

**Row 38 (measured, unchanged, programme-sized).** Re-measured:
`path.mojo` still stops at `_user_home_path`'s `getpwnam` (round 1's
re-export message). Behind it, `std/pwd/pwd.mojo` building directly
stops at `pwd.mojo imports '._linux', which cannot be built either:
_DLCallable.__call__: Pointer ... std.memory binds Pointer only by
re-export` — the chain runs through `std/pwd/_linux.mojo` into the
`_DLCallable` machinery, and behind `getpwnam` sits the generic
`stat[PathLike]` bare call (`os/fstat.mojo:179`), the same general
inference programme as row 39's `isnan`. Neither half is a ~1h slice.

**Row 40 (measured, unchanged, dependent).** `sys/arg.mojo` still refuses
at `Span[StaticString, ImmStaticOrigin]`, element 2 unresolved, exactly
as round 1 diagnosed: `ImmStaticOrigin` is `Origin[_mlir_attr[...]]()` in
`std/origin/__init__.mojo` (row 37, T), which does not build. Builtin
origin bindings are the row-37 decision (opaque origin tokens vs
MLIR-attribute lowering), not a slice of this doc.

**T rows** (34, 35, 36, 37, 41) not re-measured this round; round 1's
readings stand.

**Tests run 2026-12-13 (round 2).** New
`test_formal_monomorph.py::test_a_declared_field_type_settles_a_bare_construction`:
PASS (both architectures; unit pins for the reader, `own_annotation_demands`
and the aliased `inferred_demands_for` translation, a library build case,
and a manifest assertion that `Pair[Int]` is published). Neighbours direct,
all PASS: `test_a_type_argument_in_a_local_annotation_is_a_demand`,
`test_a_bare_local_construction_with_no_annotation_is_still_refused`,
`test_a_library_with_an_annotated_construction_publishes_it`,
`test_an_annotated_construction_is_a_demand_only_when_it_can_be_named`,
`test_a_module_that_applies_its_own_template_publishes_it`,
`test_a_refusal_for_an_aliased_import_names_the_alias_and_the_real_name`,
`test_a_bare_call_to_an_imported_generic_is_still_refused`,
`test_a_bare_call_to_an_imported_template_is_inferred_from_argument_annotation`,
`test_a_keyword_argument_decides_a_bare_calls_type_argument` (9/9);
`test_refusal_taxonomy.py` PASS (366/366);
`test_formal_imports.py` named tests PASS
(`test_a_reexported_name_is_not_reported_absent`,
`test_the_refusal_says_a_module_declares_no_such_name`,
`test_a_callee_the_module_declares_nowhere_names_that`,
`test_an_imported_generic_is_refused_as_an_export_gap`), run through that
file's own harness (it is not pytest-fixture-shaped; full file not run,
build-heavy). Live spot-checks: `_rng.mojo` (advances, above), `path.mojo`
and `sys/arg.mojo` unchanged, `philox.mojo` unchanged and identical on a
pristine HEAD worktree (its `std.math`/`fma` re-export refusal predates
this change). No compiled-path file was touched
(`formal/monomorph.py` + its test only), so no stdlib-suite run was owed.

## 2026-12-14 (round 3): PARTIAL -- row 41's element classification fixed (d37f7d208, branch work/a20n307-step-22-verdicts-d); all rows re-measured, row 39 assessed not small

**All eight rows re-measured** on this tree with `fire.py build
--formal --no-prove --backend=arm64` (memslot gb8). No row builds that
did not build before; every first-construct reading is identical to
round 2 except row 41's message text (below), confirmed by a
baseline-compare of all eight refusal lines before/after this round's
change: only row 41's line differs, rows 34-40 byte-identical.

**Row 41 (landed, message classification).** Before, the refusal called
element 1 `serialize_fn` "a bare name this image cannot resolve to a
declaration" and appended the two-shapes clause (a TYPE, or a `comptime`
ALIAS whose initializer does not fold) -- both false: `serialize_fn` is
declared outright as the generic's own comptime parameter with a
function type (`serialize_fn: def[T: Writable](elem: T) capturing[_] ->
None`, in `_serialize_elements` and in the enclosing `_serialize`).
Fix, in `formal/model/layout.py` only: `_comptime_param_element_kind`
gains a `'function-param'` kind, backed by the callee's declaration
table (`_function_valued_comptime_params` reads
`comptime_param_annotations` for `def[`/`def(`/`def (` spellings, fed
from the `callee_defs` `multi_index_refusal_for` already receives), and
`_comptime_param_element_sentence` appends `_UNRESOLVABLE_NAME_SHAPES`
only when a true `'name'` element remains. The refusal now reads
"element 1 `serialize_fn` is a function-valued comptime parameter of
`_serialize_elements`, a callable supplied at compile time, not a type
and not a runtime word; element 2 `True` is a literal that folds". The
build still refuses -- forwarding a function-valued comptime parameter
(`_serialize_elements[serialize_fn=serialize_fn, compact=True]` in
`_serialize`) has no runtime word / comptime-parameter binding on this
path; that binding, in the monomorph instantiation pipeline, is row
41's remaining programme.

**Row 39 (assessed, deliberately not taken).** The next construct is
`isnan(range)` where `var range = max - min` and both operands are
`Float64` parameters of `random_float64`. The tempting slice -- a
BinaryOp arm in `_declared_types_in_scope` Pass 2 (`formal/monomorph.py`,
whose CallExpr arm already resolves `var a = <call>` through the
callee's declared return type) -- crosses that reader's stated R1
doctrine in `_declared_type_of_expr`: types are read "from declarations
only — never from a body". Settling `range` from its initializer needs
operator-result typing rules (arithmetic over same-typed operands,
comparison -> `Bool`, mixed widths, transfers) adopted as a decision,
with positive/negative pins and a sweep baseline over the bare-call
programme's files. That is a doctrine round, not a classification slice;
the exact locus and shape are recorded here so that round starts from
them.

**Rows 34/35/36/37/38/40 (re-measured, unchanged).** 34: `Never` MLIR
type template at the module-level comptime binding. 35:
`value.write_repr_to()` on a `T: Writable` receiver -- no trait-bound
generic receiver in either backend's lowered-method set. 36: stops at
`_alloc_bytes`'s `abort` with round 1's correct re-export message;
behind it the `FormatStruct(writer: Some[Writer])` existential. 37:
`AnyOrigin` MLIR attribute template, the decision that also gates 40.
38: stops at `_user_home_path`'s `getpwnam` (round 1's re-export
message); the chain runs `std.pwd` -> `._linux` -> `_DLCallable`'s
`Pointer` (the `std.memory` re-export), and behind `getpwnam` sits the
generic `stat[PathLike]` bare call in `os/fstat.mojo:179` -- the same
bare-call inference programme as row 39. 40: `ImmStaticOrigin`
unresolved because `std/origin/__init__.mojo` (row 37) does not build;
builtin origin bindings are that decision.

**Tests run 2026-12-14 (round 3).** New pin
`test_formal_run.py::sub_multi_index_comptime_params_names_a_function_valued_parameter`:
PASS (both architectures; `refuse_without:` pins the true classification
present and "bare name"/"two shapes" absent). Neighbours direct, all
PASS: the seven other `sub_multi_index_comptime_params*` rows (128
PASS with the pin vs 127 baseline, memslot gb8);
`test_refusal_taxonomy.py` PASS (366/366). Live spot-checks: the eight
`fire.py build --formal` runs above with the before/after line-diff
described. No compiled-path file was touched (`formal/model/layout.py`
refusal text + its pin), so no stdlib-suite run was owed.

## 2026-12-14 (round 4): PARTIAL -- row 40's builtin-origin classification fixed (25fc064bc, branch work/a20n389-step-22-verdicts-d); all rows re-measured both archs, rows 34/37 verified already precise

**All eight rows re-measured fresh** on this tree with `fire.py build
--formal --no-prove --backend=arm64` and `--backend=x86_64` (memslot gb8),
before and after this round's change, plus a pristine-HEAD baseline in a
temp worktree (removed after). No row builds that did not build before;
every first-construct reading is identical to round 3 except row 40's
message text: the baseline-compare shows only row 40's refusal line
changed (both architectures), rows 34-39 and 41 byte-identical to the
baseline on both.

**Row 40 (landed, message classification).** Before, the refusal called
element 2 `ImmStaticOrigin` "a bare name this image cannot resolve to a
declaration" and appended the two-shapes clause ("this path cannot tell
them apart: a TYPE ... or a `comptime` ALIAS whose initializer does not
fold") -- and that same clause then contradicted itself by telling the
reader this element is exactly the second shape. Worse, the clause
carried its `std/sys/arg.mojo` measured-on example appended to EVERY
bare-name refusal in the corpus, whatever file raised it. Fix, in
`formal/model/layout.py` only: `_comptime_param_element_kind` gains an
`'origin-alias'` kind, backed by the closed `BUILTIN_ORIGIN_ALIASES` table
(every `comptime` origin alias `std/origin/__init__.mojo` binds, measured
lines 31-130 -- `ImmOrigin`/`MutOrigin` to `Origin[mut=...]`,
`ImmStaticOrigin` to `Origin[_mlir_origin=__mlir_attr[...]]()`, and the
nine between them), asked
after the type and function-param arms so a name this unit actually
declares still wins; `_comptime_param_element_sentence` names the alias
and its binding, and appends `_BUILTIN_ORIGIN_GAP` (rows 37/40:
`std/origin/__init__.mojo` does not build because its module-level
`AnyOrigin` binding is an MLIR attribute template refused at that binding,
so no alias defined there has a usable binding; closing it needs builtin
origin bindings or that lowering, not a declaration in the importing
file) instead of the two-shapes clause.
`_UNRESOLVABLE_NAME_SHAPES` loses the hardcoded example and is generic
again, appended only when a true `'name'` element remains. The refusal
now reads "element 2 `ImmStaticOrigin` is a builtin origin alias
(`std/origin/__init__.mojo` binds `ImmStaticOrigin` to
`Origin[_mlir_origin=__mlir_attr[...]]()`), a compile-time origin token
this image has no binding for ... That is the builtin-origin gap
(step-22 rows 37/40)". The build still refuses -- `Span[...]` as a value
has no word on this path either way; the builtin-origin bindings (opaque
origin tokens for these aliases) vs the row-37 MLIR-attribute lowering
remain that decision, size M, and row 40's build half is gated on it.

**Rows 34/37 (verified already precise, no change this round; the
suggested slice was already landed).** Fresh full-text readings: row 34
refuses with "initialized from an MLIR type template: `__mlir_type.`!kgen.never`` names an MLIR TYPE, not a value", row 37 with "initialized
from an MLIR attribute template: `__mlir_attr[...]` assembles an MLIR
attribute ... there is no MLIR on this path". The kind word is the node's
own (`is_mlir_type_template` -> "type", else "attribute") at the
module-level `comptime` binding walk in `formal/model/layout.py` (the
`kind = "type" if is_mlir_type_template(node) else "attribute"` arm), so
the template kind is already named precisely at the refusal; what remains
for both rows is the programme behind it (MLIR type/attribute lowering,
or opaque bindings for the aliases/modules that spell them), not a
classification slice. Row 37's decision gates row 40's build half.

**Rows 35/36/38/39 (re-measured unchanged, programme-sized; loci for the
next rounds).** 35: `std/format/repr.mojo:29` `value.write_repr_to(string)`
on `repr[T: Writable](value: T)` (`repr.mojo:16`) -- a trait-bound generic
receiver with no lowered method set in either backend; needs trait-bound
generic-receiver lowering (the `Writable` method set instantiated per
receiver type), not a message. 36: stops at `_alloc_bytes`'s `abort` with
round 1's correct `std.os` re-export message; behind it
`std/memory/alloc.mojo:741` `FormatStruct(writer, "ThinAllocation")` with
`writer: Some[Writer]` (`alloc.mojo:735`) -- the existential is never
bound (16e Q2, B1). 38: stops at `_user_home_path`'s `getpwnam` (round 1's
re-export message); the chain runs `std.pwd` -> `._linux` ->
`_DLCallable`'s `Pointer` (the `std.memory` re-export), and behind
`getpwnam` sits the generic `stat[PathLike]` bare call in
`os/fstat.mojo:179`. 39: next construct is still `_RandomState.random_float64`'s
`isnan(range)` with `range`'s type unwritten -- the operator-result typing
doctrine round recorded in round 3 (`_declared_type_of_expr`'s R1
"declarations only" rule in `formal/monomorph.py`), the same general
bare-call inference programme as row 38's `stat`. None of these is a ~1h
classification slice; each is recorded here with its locus so the next
round starts from the measurement, not a guess.

**Tests run 2026-12-14 (round 4).** New pin
`test_formal_run.py::sub_multi_index_comptime_params_names_a_builtin_origin_alias`:
PASS (both architectures; `refuse_without:` pins the origin-alias
classification and the builtin-origin gap present, "bare name"/"two
shapes" absent). Neighbours direct, all PASS: the eight other
`sub_multi_index_comptime_params*` rows (129 PASS with the pin, memslot
gb8), including the two all-origin-alias spellings
(`pick[ImmOrigin, ImmStaticOrigin]`) and the re-pinned all-names row,
which now spells two true bare names (`pick[Foo, Bar]`) and pins the
generic two-shapes clause with the arg.mojo example absent;
`test_refusal_taxonomy.py` PASS (366/366). Live spot-checks: the sixteen
`fire.py build --formal` runs above (8 rows x 2 architectures) with the
before/after + temp-worktree baseline line-diff described -- only row
40's line differs. No compiled-path file was touched
(`formal/model/layout.py` refusal text + its pins), so no stdlib-suite
run was owed.

## 2026-12-15 (round 5): census at `40c294dfa` -- ancestry verified, all 8 rows re-measured both architectures, no row moved (census commit, before any code)

Lane `a20n466-step-22-verdicts-d` (branch
`work/a20n466-step-22-verdicts-d`, base `40c294dfa`). Ancestry of
every prerequisite this doc and the step-22 context name, verified
with `git merge-base --is-ancestor` against HEAD (not trusted from
the table above): `f62e67127` (row 38's re-export message),
`400ce6db0` (row 39's field-type inference), `d37f7d208` (row 41's
function-param classification), `25fc064bc` (row 40's origin-alias
classification), `116b86409` (a20n455 landing: row 22's
literal-isinstance fold `260c9cc8e` + row 17's fold-locals
`eb82935c5`, both ancestors), and `dc5c085f8` (a20n450 interim
landing: step22a locus 1 mixed-key dict refusal `f6b62cce0` +
locus 3 name-bound tuple needles `8bd16be82`, both ancestors).
Step22a locus 2 (parameter string concat) is NOT on this base: it is
green only in a20n450's still-running lane, per chunk a's own
"What remains" -- not a prerequisite this doc may assume. Chunk c's
round-4 landing `5d4423980` (the `sqrt`/`count_leading_zeros` name
exception dropped in `formal/monomorph.py::instantiate`) is likewise
an ancestor; chunk c's remaining item 1 (provenance-threaded
bare-inferred value-function admission) is still open there and is
the same machinery row 39's `isnan` needs (see loci below).

Siblings censused on this base (their docs not edited here): chunk a
rows 1-11 stand as its table + locus 1/3 landings record; chunk b
rows 12-22 stand with rows 17/22 advanced to their named walls
(row 17: the `Float32` explicit-conversion programme; row 22:
function-local imports, then tree-valued `ast`); chunk c rows 23-33
stand with the round-4 remaining list (provenance threading, origin
inference for row 29, row 31's concrete `_write_float`
instantiation, row 27 comptime-parameter iteration, row 33
by-reference frame receivers).

**All eight rows re-measured fresh** on this tree with `fire.py
build --formal --no-prove --backend=arm64` and `--backend=x86_64`,
all sixteen builds inside ONE `tools/memslot.py --gb 8` reservation
(peak 0.2 GB). Every row refuses on both architectures, and within
each row the arm64 and x86_64 refusal lines are byte-identical.
Every first construct is identical to round 4's reading; no row
advanced and none regressed, so no new code locus is implied by the
measurement itself -- the open loci are round 4's, restated precisely
below as the work list for the code rounds that follow this census.

| row | both-arch first construct (unchanged from round 4) |
|---|---|
| 34 | module-level comptime binding `Never` initialized from an MLIR type template (`__mlir_type.\`!kgen.never\``) |
| 35 | `value.write_repr_to()` method call on a `T: Writable` generic receiver (`std/format/repr.mojo:29`) |
| 36 | `_alloc_bytes`: `abort` binds `std.os` only by re-export (round 1's message); behind it `FormatStruct(writer, ...)` with `writer: Some[Writer]` (`alloc.mojo:741`) |
| 37 | module-level comptime binding `AnyOrigin` initialized from an MLIR attribute template (`__mlir_attr[...]`) |
| 38 | `_user_home_path`: `getpwnam` binds `std.pwd` only by re-export (round 1's message); chain `std.pwd` -> `._linux` -> `_DLCallable`'s `Pointer` (`std.memory` re-export); behind it the generic `stat[PathLike]` bare call (`os/fstat.mojo:179`) |
| 39 | `_RandomState.random_float64`: bare `isnan(range)`, `range = max - min` with both operands `Float64` parameters -- type unwritten (round 3's doctrine locus) |
| 40 | `Span[StaticString, ImmStaticOrigin]`, element 2 `ImmStaticOrigin` a builtin origin alias with no binding (row 37's gap) |
| 41 | `_serialize_elements[serialize_fn, True]`, element 1 a function-valued comptime parameter (round 3's classification) |

**Open loci, in the order the code rounds will take them.**

1. Row 39 (and, sharing the machinery, row 38's `stat` and chunk
   c's row 31): settle `range`'s type for the bare-call inference
   reader. Exact locus: `formal/monomorph.py::_declared_types_in_scope`
   Pass 2 + `_declared_type_of_expr` (the R1 "declarations only --
   never from a body" doctrine round 3 recorded). The slice is an
   operator-result arm restricted to operands whose declared types
   are already in scope (same-typed arithmetic preserves the type;
   comparison yields `Bool`; mixed widths refuse), with
   positive/negative pins and a sweep baseline over the bare-call
   programme's files. Admission of the resulting bare-inferred
   demand must still go through chunk c's provenance rule (no
   name-keyed exemption; the reader only *states* the demand).
2. Rows 37/40: builtin origin bindings -- opaque origin tokens for
   the `BUILTIN_ORIGIN_ALIASES` table's aliases (round 4,
   `formal/model/layout.py`) so `ImmStaticOrigin` &c. fold as known
   comptime tokens instead of missing words, vs the row-37
   MLIR-attribute lowering. The decision is recorded in round 4;
   the opaque-token arm is the bounded slice, and it must refuse
   (not fold) wherever a token would have to materialize as a
   runtime word.
3. Row 34: the same opaque-token question for `Never`
   (`__mlir_type.\`!kgen.never\``) at the module-level `comptime`
   binding walk in `formal/model/layout.py` -- an opaque MLIR type
   token binding vs lowering. Must refuse at every use that needs
   a runtime word.
4. Row 41: forward a function-valued comptime parameter through
   the monomorph instantiation pipeline
   (`_serialize_elements[serialize_fn=serialize_fn, compact=True]`
   in `_serialize`) -- a comptime-parameter binding with no runtime
   word, in `formal/monomorph.py`'s specialization machinery.
5. Row 35: trait-bound generic-receiver lowering -- instantiate the
   `Writable` method set (`write_repr_to`) per concrete receiver
   type at `repr.mojo:29`, in the backend method tables both
   architectures share.
6. Row 36: the existential `Some[Writer]` is never bound (16e Q2,
   B1) -- `FormatStruct(writer, ...)` at `alloc.mojo:741` needs
   existential monomorphisation at its callers, behind the
   `std.os`/`abort` re-export chain (round 1's message locus,
   `formal/model/module.py` + `formal/build.py::_export_rule_for`).
7. Row 38 remainder: the `std.pwd` -> `._linux` -> `_DLCallable`
   `Pointer` chain publishes nothing on this path; behind
   `getpwnam`, the `stat[PathLike]` bare call is locus 1's
   programme at `os/fstat.mojo:179`.

Rows 34/35/37 classification was verified precise in round 4 and
re-confirmed by this census's first-construct readings; nothing in
this round changes a table row. Baselines for this lane's deltas:
`test_gimple` 517/0 and `test_formal_run` PASS=1451 FAIL=0 on this
base; every code locus below is measured against those.

## 2026-12-15 (round 7): locus 2 landed (template half) -- a parametric MLIR comptime binding is a template, not the blocker; row 37 now names the concrete `ImmStaticOrigin`

**Locus 2, bounded arm.** `refuse_module_level_mlir_templates`
(`formal/model/layout.py`, the ONE module-level walk both backends
share via `formal/build.py:_prepare_functions`) refused every
module-level `ComptimeVarStmt` whose initializer contains an MLIR
template -- including PARAMETRIC bindings. Row 37's first construct
was therefore `AnyOrigin`, whose binding is parametric
(`comptime AnyOrigin[*, mut: Bool] = Origin[_mlir_origin=
__mlir_attr[…]]()`): a template no use site reads as a value. The
blockers behind it are the CONCRETE bindings (`ImmStaticOrigin`,
`OriginSet`). Fix: a `ComptimeVarStmt` with non-empty
`comptime_params` is exempt at the binding walk. Measured safe on
both architectures: the parametric binding alone now builds (a
template, exactly as a struct template's body builds
uninstantiated); a bare read of it still refuses ("does not fold to
a compile-time constant" -- `collect_module_symbols` records it as
a `comptime` site with no value, so nothing fabricates a word for
it); a bracketed instantiation still refuses at the use ("calls a
name this unit does not compile, so the brackets cannot be bound");
a concrete MLIR binding still refuses at the binding. No fabricated
word is reachable through the exemption.

**Row 37 re-measured live** (both architectures, identical):
`origin/__init__.mojo` now refuses at the module-level comptime
binding `ImmStaticOrigin` (concrete, `__mlir_attr[…]`), no longer at
the parametric `AnyOrigin` template. Row 40's gap clause
(`_BUILTIN_ORIGIN_GAP`) corrected to say so -- it previously asserted
the `AnyOrigin` binding "is refused at that binding", which this
round makes false. **What remains for rows 37/40 is the decision
itself:** opaque origin tokens (admitting the concrete
`ImmStaticOrigin`/`OriginSet` MLIR bindings as compile-time tokens
that refuse wherever a runtime word would be needed, and binding
origin parameters in the specialization pipeline) vs MLIR-attribute
lowering. That is the programme round 4 named, size M, and it is
not a classification slice -- recorded here as the genuine blocker,
with the template half now landed so the programme starts at the
concrete bindings.

**Tests run 2026-12-15 (round 7).** New pins
`test_formal_run.py::parametric_comptime_mlir_template_binding_builds_as_a_template`,
`..._instantiated_still_refuses`, `..._read_bare_still_refuses`: all
PASS both architectures, with the two pre-existing concrete pins
(`limit_module_level_comptime_mlir_template`,
`limit_module_level_comptime_nested_mlir_template`) still PASS, and
the row-40/row-41 neighbours
(`sub_multi_index_comptime_params_names_a_builtin_origin_alias`,
`..._names_a_function_valued_parameter`) still PASS -- selected-case
run under memslot gb8: PASS=127 FAIL=0 (including the always-run
sub-suites). Live: `origin/__init__.mojo` refuses at
`ImmStaticOrigin` on both architectures (above). No compiled-path
file was touched (`formal/model/layout.py` refusal walk + its pins),
so no stdlib-suite run was owed for this locus.

## 2026-12-15 (round 6): locus 1 landed -- the declared-type reader settles `range` (row 39 reader half); admission is chunk c's provenance programme

**Locus 1, as scoped in round 5 item 1, landed in
`formal/monomorph.py` only.** Two measured arms, both reading
declarations only (R1 preserved -- no body reading added):

* **Operator-result arm** (`_declared_type_of_expr` rule 6 +
  `_declared_types_in_scope` Pass 2): an operator expression whose
  operand types are themselves read from declarations now states its
  result type -- `+ - * & | ^` over two same-typed operands keep the
  type, `<<`/`>>` keep the left operand's type, comparisons over
  same-typed operands are `Bool`, `and`/`or` over `Bool` are `Bool`,
  unary `-`/`+` keep the type, `not` is `Bool`. Mixed widths and a
  literal beside a typed operand refuse (no promotion guessed);
  `/`, `//`, `%`, `**` are excluded rather than guessed at. A
  `var r = max - min` with no annotation now enters the scope table
  as the operands' declared type, and an inline `isnan(max - min)`
  argument reads the same way in `_bind_from_annotations`.
* **Scalar-alias decomposition**: the SIMD/Scalar binder now applies
  the closed `_SCALAR_ALIAS_DTYPES` table (every
  `comptime X = Scalar[DType.…]` alias `std/simd.mojo` binds at
  lines 120-240, measured, plus the `Byte = UInt8` chain) to an
  alias-spelled annotation exactly as to the bracketed spelling:
  `x: Float64` binds isnan's `dtype` to `DType.float64` at width 1,
  where before it bound the whole alias name or nothing.

Live, at decision level: row 39's exact shape (`var range = max -
min` over `Float64` parameters, bare `isnan(range)`) now infers
`("DType.float64", "1")`; the inline spelling infers the same;
`Float32`/`Int32` alias arguments bind their dtypes; mixed widths
(`Float64 - Float32`), a literal side (`a - 1.0`), and a generic
caller over the enclosing template's own `T` all still infer
nothing. **What this does not close:** `_rng.mojo` still refuses at
`isnan` on both architectures (re-measured live this round, same
message) -- now at the ADMISSION, not the unwritten type.
`isnan[dtype: DType, width: SIMDLength, //]` is a comptime-VALUE
parameter template, so `instantiate` refuses its bare-inferred
tuple by design and `_bare_call_demand` reads that as not-a-demand;
admitting it (uniformly, by provenance, no name list) is chunk c's
remaining item 1, still open on master -- the genuine external
block for row 39's build advance, named precisely so the next round
starts from it rather than re-deriving it. Row 38's `stat` and chunk
c's row 31 share that block; their reader halves are this round's
arms.

**Tests run 2026-12-15 (round 6).** New pin
`test_formal_monomorph.py::test_a_bare_call_over_an_operator_result_binds_the_element_dtype`:
PASS (row-39 shape, inline shape, alias shapes, mixed/literal/generic
negatives, and the operator rules incl. the excluded `/`/`**` at
decision level). Neighbours direct under memslot gb8, all PASS
(12/12 with the pin): the SIMD dtype pin, the bare-SIMD build-and-run,
the bracket-qualification pin, the no-name-exception pin, the
argument-annotation inference, the still-refused generic, the keyword
inference, the bare-local-construction refusal, round 2's field-type
pin, the annotation-demand pin, and the aliased-import refusal.
Live spot-check: `_rng.mojo` refuses at `isnan` on both architectures,
unchanged text (above). No compiled-path file was touched
(`formal/monomorph.py` + its test + this doc), so no stdlib-suite run
was owed for this locus; the lane baselines (`test_gimple`,
`test_formal_run`) are re-run once at the end of the lane's remaining
loci, per the amortized-gate rule.

## 2026-12-15 (round 8): locus 5 classification half landed (row 35 names the trait-bound receiver); remaining rows assessed to their genuine blockers; lane verification tallies

**Locus 5, bounded arm (row 35).** The refusal for
`value.write_repr_to(string)` (`std/format/repr.mojo:29`, receiver
`value: T` of `repr[T: Writable]`) ended "...would be a guess about
what it means on `'int'`" -- the kind machinery's default classification
of an uninstantiated template parameter, asserted about a receiver the
source declared as trait-bound generic. Fix: `receiver_trait_bound(fn,
expr)` in `formal/model/methods.py`
reads the declaration the AST carries (`comptime_params` +
`comptime_param_annotations` + the parameter's annotation) and answers
`(type_param, bound)` for a direct parameter receiver; both backends
pass it (`receiver_trait=M.receiver_trait_bound(self._cur_fn, obj)`,
arm64 and x86_64 alike) into the shared `value_method_refusal`, whose
generic arm now names "the trait-bound generic parameter `T`, bounded
by `Writable`" and states the method set is the bound's, instantiated
per concrete type this path does not here have. Direct parameters
only (a field/local derived from one is a different missing fact, not
claimed); `AnyType`-only bounds say so. Live on both architectures:
`repr.mojo` refuses with the trait-bound wording, no `'int'` guess.
**What remains for row 35 is the lowering itself:** instantiating the
`Writable` method set per concrete receiver type at the trait-bound
call sites -- the programme, not a message slice.

**Remaining rows, assessed this round to their named blockers (no
bounded slice separated; each is recorded so the next round starts
from measurement, per round 5's loci 3/4/6/7).**

* Row 34 (`Never`/`EllipsisType`, concrete `__mlir_type` bindings):
  same concrete-token programme as rows 37/40's remainder -- admitting
  MLIR type/attribute bindings as opaque compile-time tokens that
  refuse wherever a runtime word would be needed. Round 7 landed the
  template half; the concrete half is the one remaining decision
  (opaque tokens vs MLIR lowering), gating rows 34/37/40 together.
  Message verified precise at census (round 5).
* Row 41 (`_serialize_elements[serialize_fn=serialize_fn,
  compact=True]`, `_serialize.mojo:132`): forwarding a function-valued
  comptime parameter through specialization cloning
  (`mojo/middle/comptime.py::specialization_name` is the recogniser
  both backends ask; the clone must substitute the caller's comptime
  parameter for the callee's, ultimately the concrete function at
  `_serialize`'s instantiation site). Compiled-path-adjacent
  (`mojo/middle/*`) -- a programme, correctly refused and precisely
  classified since round 3.
* Row 36: stops at `_alloc_bytes`'s `abort` (round 1's correct
  `std.os` re-export message); behind it `FormatStruct(writer, ...)`
  with `writer: Some[Writer]` (`alloc.mojo:741`) -- the existential is
  never bound at `ThinAllocation.write_to`'s definition (16e Q2, B1);
  binding it needs caller-side existential monomorphisation.
* Row 38: stops at `_user_home_path`'s `getpwnam` (round 1's correct
  message); the chain `std.pwd` -> `.pwd` -> `._linux` ->
  `std.ffi` `_DLCallable`'s `Pointer` call publishes nothing on this
  path, and behind `getpwnam` the generic `stat[PathLike]` bare call
  (`os/fstat.mojo:179`) is admission-blocked by the same chunk-c
  provenance programme as row 39 (its reader half is locus 1).

**Lane verification (2026-12-15, one memslot gb8 reservation for the
batch; tallies re-measured for formal-run/gimple the same day).**
`test_formal_run.py` full: **PASS=1455 FAIL=0** -- baseline 1451 + 4,
the four being this lane's new pins (3 parametric-template cases,
round 7; 1 trait-bound receiver case, round 8), FAIL delta 0.
`test_gimple.py` full: exit 0, 540 `PASS` lines / 0 `FAIL` measured on
this tree (spawn baseline 517/0; no compiled-path file was touched by
this lane -- `formal/*` tooling only -- and `test_gimple.py` imports
only `formal.diagnostics` of the `formal/` tree, so the FAIL delta is
0 by construction and by measurement). Neighbours: `test_formal_specialization.py`
PASS=23 FAIL=0; `test_refusal_taxonomy.py` PASS (366/366 checks);
`test_formal_monomorph.py` named neighbours 12/12 incl. locus 1's pin
(list in round 6); selected `test_formal_run` cases for rounds 7-8
PASS with FAIL=0 in both runs (127 and 122 including the always-run
sub-suites). Live spot-checks both
architectures: `repr.mojo` trait-bound wording (above),
`origin/__init__.mojo` at `ImmStaticOrigin` (round 7), `_rng.mojo` at
`isnan` admission (round 6). No `fire_compiler.py`/`gimple_codegen.py`/
`module_loader.py`/`mojo/backend_gimple/*`/`mojo/middle/*` file was
touched in any round of this lane, so no stdlib-suite run was owed;
no gate/bootstrap/native/full-check was run (lane rules).

**Doc disposition: stays open.** Rows 34/35/36/37/38/40/41 remain
refused at their named blockers above, and row 39 at chunk c's
provenance admission. This lane landed: locus 1 (row 39 reader:
operator-result types + scalar-alias decomposition), locus 2 template
half (rows 37/40: parametric MLIR bindings exempt, row 37 now names
`ImmStaticOrigin`), locus 5 classification half (row 35 names the
trait-bound receiver). The remaining work is three named programmes,
in dependency order: (i) chunk c's provenance-threaded bare-inferred
admission (unblocks row 39's build advance and row 38's `stat`
behind its chain); (ii) the concrete MLIR-token decision -- opaque
origin/type tokens vs lowering (rows 34/37/40); (iii) existential /
trait-bound method-set instantiation (rows 35/36), with row 41's
function-valued specialization forwarding beside (iii). Census,
baseline and per-locus evidence are in rounds 5-8 above.

## 2026-12-15 (round 9): census at `210a16edb` -- a20n466 + chunk-c ancestry verified, rows 34-41 re-measured both architectures verbatim, rows 36/38 moved, loci for this lane restated precisely

Lane `a20n496-step-22-verdicts-d` (branch
`work/a20n496-step-22-verdicts-d`, base `210a16edb`). Census before
code. Ancestry (`git merge-base --is-ancestor` against HEAD, all
True): a20n466's lands -- `f62e67127` (row 38's re-export message),
`400ce6db0` (row 39's field-type inference), `d37f7d208` (row 41's
function-param classification), `25fc064bc` (row 40's origin-alias
classification), `af3cd8651` (locus 1 reader), `ccd47a39a` (locus 2
template half), `062b36fa2` (locus 5 classification + close-out);
chunk c's lands since round 8 -- `bf325383b` (c locus 1,
provenance-threaded bare-inferred admission), `f484ee1fd` (c locus 2,
origin inference + function-type return reading), `3db66776f` (c
locus 3, dylib nested-instantiation demands), `6bed7c745` (c locus 4,
comptime List-parameter binding), `e0f3579c8` (c locus 5 measured
split), `0552e3785` (existential-witness demands), `6f273e44e`
(executable-path nested demands), `66edaddfe` (variadic slice),
`c6e8635b7` (pin flips consequent on the executable fixpoint); and
the re-export-following lands `3ff355d82`/`6b4b850ae`/`ce44d244f`.
None of chunk c's machinery is duplicated in this lane; locus (i)
below is the part of it rows 39/38 still wait on, measured here for
the first time on the real files.

**All eight rows re-measured fresh** with `fire.py build --formal
--no-prove --backend=arm64` and `--backend=x86_64`, all sixteen
builds inside ONE `tools/memslot.py --gb 8` reservation (peak
0.2 GB). Every row refuses on both architectures (rc=1, one refusal
line each), and within each row the arm64 and x86_64 lines are
byte-identical (500-char openings compared verbatim). Six rows are
unchanged from round 8; two MOVED:

| row | both-arch first construct (verbatim opening) |
|---|---|
| 34 | `the module-level comptime binding 'Never' is initialized from an MLIR type template: __mlir_type.\`!kgen.never\` names an MLIR TYPE, not a value` (unchanged) |
| 35 | `value.write_repr_to() is a method call on a value, and this backend lowers only add, append, clear, close, read, write (on a file descriptor) and the string methods ... its receiver is the trait-bound generic parameter \`T\`, bounded by \`Writable\`` (unchanged) |
| 36 | MOVED: `ThinAllocation_1_T_1_T.write_to: \`FormatStruct\` is called, and it is imported from \`std.format._utils\`, so the call has to bind a symbol \`std.format._utils\` exports. That module does not export it ...` -- no longer round 1's `_alloc_bytes`/`abort` `std.os` re-export stop; the re-export-following lands carried the `alloc.mojo` library build to `ThinAllocation.write_to` (`alloc.mojo:741`, `writer: Some[Writer]`), where the bare `FormatStruct(writer, ...)` construction's witness is still the existential parameter itself |
| 37 | `the module-level comptime binding 'ImmStaticOrigin' is initialized from an MLIR attribute template: __mlir_attr[...]` (unchanged) |
| 38 | MOVED: `path.mojo imports '...pathlike', which is not a stdlib or sibling module, and no such file exists` -- a NEW stop before round 1's `getpwnam` message: `path.mojo:25` spells `from .. import PathLike as stdPathLike, getuid`, `std.os` binds `PathLike` only by re-export (`from .pathlike import PathLike`, `std/os/__init__.mojo:49`), and `formal/imports.py::_reexport_defining_module` concatenates the consumer-relative spelling `..` with `.pathlike` into `...pathlike` (three dots = grandparent package, which has no `pathlike`). Behind the import: round 1's `getpwnam` chain, then `stat[PathLike]` (`os/fstat.mojo:179`) |
| 39 | `_RandomState.random_float64: \`isnan\` is called, and it is imported from \`std.utils.numerics\`, so the call has to bind a symbol \`std.utils.numerics\` exports. That module does not export it ...` (same text as round 6, but its cause is now measured: chunk c's reader+admission lands are ancestors, and the demand is still not stated because `inferred_demands_for` (`formal/monomorph.py:2987`) passes `enclosing=None` for every non-`FunctionDef` statement -- a struct METHOD's body is read at module scope, so `random_float64`'s `Float64` parameters (and `var range = max - min` over them) are invisible to `_declared_types_in_scope`; `_bracketed_calls_pair` has the same shape for own templates. `_existential_units` in the same file already walks methods as scopes and names this limitation) |
| 40 | `Span[StaticString, ImmStaticOrigin] is a compile-time explicit-parameter list on a generic, not a subscript: ... element 2 \`ImmStaticOrigin\` is a builtin origin alias` (unchanged) |
| 41 | `_serialize_elements[serialize_fn, True] is a compile-time explicit-parameter list on a generic ... element 1 \`serialize_fn\` is a function-valued comptime parameter of \`_serialize_elements\`` (unchanged) |

**Open loci, in the order this lane attacks them (round 8's (i)-(iii),
restated with the census measurements).**

1. (i-a, row 38) `_reexport_defining_module` relative-spelling
   concatenation: a consumer-relative `module_spelled` (`..`) must
   compose with the defining package's `.pathlike` re-export by
   FILE PATH (relativize the defining file against the consumer),
   never by string concatenation -- `...pathlike` names the wrong
   package. Locus: `formal/imports.py::_reexport_defining_module`
   (the single-dot entry arm).
2. (i-b, row 39; shares machinery with row 38's `stat` and chunk c
   rows 29/31) method-scope bare-inferred demands: both bare walks
   (`inferred_demands_for`, `_bracketed_calls_pair`) must read a
   struct method as its own scope (enclosing = the method), with the
   enclosing generic STRUCT's parameters added to the
   `_enclosing_template_params` guard so a method of a generic struct
   cannot bind the struct's own parameter. Admission itself is chunk
   c's landed provenance rule -- not duplicated here.
3. (ii, rows 34/37/40) concrete MLIR-token decision: admit the
   closed concrete bindings (`ImmStaticOrigin`, `OriginSet`,
   `Never`, `EllipsisType`) as opaque compile-time tokens -- recorded
   with no folded word, usable in type/bracket positions, refused at
   every read that needs a runtime word -- vs MLIR lowering. The
   opaque arm is the bounded slice; the parametric exemption
   (round 7) is its precedent.
4. (iii, rows 35/36 + 41) trait-bound/existential method-set
   instantiation and function-valued specialization forwarding:
   row 36's `FormatStruct(writer: Some[Writer])` now stops INSIDE
   the defining library's instantiated `ThinAllocation.write_to`;
   row 35's `value.write_repr_to()` on `T: Writable`; row 41's
   `_serialize_elements[serialize_fn=serialize_fn, compact=True]`
   forwarding in `_serialize`. Chunk c's existential-witness demands
   (`0552e3785`) are ancestors and are the machinery to measure
   against first (concrete-caller minimal shapes) before any new
   forwarding is built.

Baselines for this lane's deltas (given; fresh counts owed per
touched file at close): `test_formal_run` isolated 1459/0 at
`27deb359c` (parent re-verifying at HEAD concurrently -- this lane
reports its own tree's numbers), `test_formal_monomorph` 83/3 (same
three pre-existing names, chunk c round 6). No code touched this
census commit.

## 2026-12-15 (round 10): locus (i) landed -- relative re-export composition by path (row 38 advances to `stat`); method-scope bare demands + SIMDLength admission (row 39 advances past `isnan`)

**(i-a) Row 38's import spelling.** `_reexport_defining_module`
(`formal/imports.py`) concatenated the consumer-relative spelling
with the defining package's re-export entry (`..` + `.pathlike` =
`...pathlike`). A relative `module_spelled` now composes by FILE
PATH: the defining file (its package directory ascended by the
entry's dots) relativized against the CONSUMER, returned in the
consumer's own relative spelling (`..pathlike` from
`std/os/path/path.mojo`), recursing with the consumer path fixed so
multi-hop chains relativize against the same file. An absolute
consumer spelling composes by component ascent (`..top` from `pkg`
is `top`), and no consumer path declines rather than fabricating.
Measured live (both architectures): `path.mojo` now builds past
BOTH the `PathLike` import and round 1's `getpwnam` re-export chain
(`std.pwd` followed to its defining module by the ancestor lands)
and stops at the row's original construct --
`getsize: \`stat\` is called, and it is imported from \`..fstat\`` --
where `getsize[PathLike: stdPathLike]` (`path.mojo:383`) calls the
generic `stat[PathLike]` (`os/fstat.mojo:179`) bare on
`path.__fspath__()`: the argument's type is a trait-method return
and the caller is itself generic with no concrete instantiation in
the file, so no demand is stated (chunk c locus 3's
instantiated-body machinery needs a concrete `getsize` caller;
recorded under locus (iii) below).

**(i-b) Row 39's method scope + the `SIMDLength` width.** Two
measured walls stood between chunk c's landed admission
(`bf325383b`) and `_rng.mojo`'s bare `isnan(range)`:

1. Both bare walks read a struct method at MODULE scope:
   `inferred_demands_for` passed `enclosing=None` for every
   non-`FunctionDef` statement, so `random_float64`'s `Float64`
   parameters were invisible to `_declared_types_in_scope` --
   direct measurement: `infer_bare_call` with enclosing=the method
   binds `("DType.float64", "1")`, `inferred_demands_for` over the
   same file stated `{}`. Fix: `_scoped_node_walks`
   (`formal/monomorph.py`), the one scope walk behind both readers
   (the scope `_existential_units` already used): a method is its
   own scope, struct-level non-method nodes keep the module walk
   with method-body nodes excluded by identity (no call read in
   two scopes), and `_enclosing_template_params` gains the
   enclosing STRUCT's parameters (text read) so a method of a
   generic struct cannot bind the struct's own parameter.
2. The real `isnan` annotates `width: SIMDLength`, which
   elaborate's scalar allow-list classifies `type`, so the
   bare-inferred literal `1` refused admission as "a value in a
   type's position" (measured on the real declaration; the pin's
   `width: Int` shape never hit it). `SIMDLength`
   (`std/builtin/simd_length.mojo`: MLIR-index wrapper, implicit
   `IntLiteral` init, used only as a length annotation) is a
   comptime VALUE type; `instantiate`'s kind check now admits it
   via a formal-local supplement
   (`_FORMAL_VALUE_BRACKET_ANNOTATIONS`) -- formal-local because
   elaborate's list also serves the compiled path's instance
   reader, whose conservative `value -> refuse-to-guess` answer
   this lane does not change. Bracketed provenance still refuses.

Measured live (both architectures, identical): `_rng.mojo` now
advances PAST `isnan` and stops at a dependency wall --
`_rng.mojo imports 'std.os.os', which cannot be built either:
Slice.write_to: \`FormatStruct\` is called ...` -- locus (iii)'s
existential, shared with row 36. Row 39's named construct is
resolved; the file's verdict stays open on that wall.

**Tests run 2026-12-15 (round 10, memslot gb8).** New pins
`test_formal_imports.py::test_a_relative_reexport_spelling_composes_by_path`
(relative `..impl`, absolute `pkg.impl`, climbing `top.impl`,
no-consumer decline; registered) and
`test_formal_monomorph.py::test_a_bare_call_in_a_struct_method_infers_from_the_method_parameters`
(imported method shape builds-and-runs both archs, unit demands
for both walks, generic-struct neighbour empty, `SIMDLength`
admission + bracketed refusal; registered): PASS. Neighbours
direct, all PASS: `test_a_reexported_name_is_not_reported_absent`,
`test_the_refusal_says_a_module_declares_no_such_name`,
`test_a_callee_the_module_declares_nowhere_names_that`,
`test_a_bare_call_over_an_operator_result_binds_the_element_dtype`,
`test_a_bare_inferred_value_function_instantiation_builds_and_runs`,
`test_bare_inferred_provenance_admits_a_value_function_uniformly`,
`test_no_sqrt_or_count_leading_zeros_name_exception`,
`test_the_bracket_workaround_is_qualified_to_types`,
`test_a_bare_keep_call_with_an_inferred_origin_builds_and_runs`.
Live spot-checks both architectures: `path.mojo` at `stat`
(above), `_rng.mojo` past `isnan` at `std.os.os`/`Slice.write_to`
(above). No compiled-path file was touched (`formal/imports.py`,
`formal/monomorph.py` are formal-path tooling; elaborate's
allow-list deliberately unchanged), so no stdlib-suite run is owed
for this locus. Full-file counts are re-run once at lane close.

## 2026-12-15 (round 11): locus (ii) landed -- opaque MLIR tokens (rows 34/37 files BUILD), instantiate completion for deduced/defaulted brackets (row 40 advances past Span construction)

**The decision, taken: opaque tokens, not MLIR lowering.** The four
builtin concrete MLIR bindings are admitted as opaque compile-time
tokens in the closed `OPAQUE_MLIR_TOKEN_BINDINGS` table
(`formal/model/layout.py`, name to template kind, measured
provenance per entry): `Never`/`EllipsisType`
(`type_aliases.mojo:18,22`), `ImmStaticOrigin`/`OriginSet`
(`origin/__init__.mojo:123,132`). The binding walk exempts exactly
those (name, kind) pairs; every other concrete MLIR binding still
refuses at the binding (pinned with a non-builtin name). Safety is
the parametric exemption's argument (round 7): a token is recorded
as a `comptime` site with no literal, so no read can fabricate a
word -- a bare read refuses "does not fold" (pinned), and the token
is usable in the type/bracket positions the source spells it in.
Measured live, both architectures: **`origin/__init__.mojo` and
`builtin/type_aliases.mojo` BUILD (rc=0)** -- rows 37 and 34's
files are resolved; their table verdicts stay T as the census
classification, with the resolution recorded here.

**Row 40's real wall was not the token.** Measured with minimal
probes: EVERY `Span[...]` construction refused multi-index before
this locus (`Span[Int, MutOrigin]` included, imported or not) --
`instantiate` demanded exact arity (4 declared: deduced `mut`,
`T`, `origin`, defaulted `address_space`) against 2 supplied, so
no Span instantiation ever published. `instantiate` now completes
a short bracket through elaborate's own readers
(`_deduce_prefix_from_rest`, then `bind_type_args` for provable
trailing defaults, asked `full_prefix`): a deduced prefix that
cannot be read and has no default keeps today's arity refusal --
never `bind_type_args`' as-written fallback, which would bind the
wrong instantiation under the caller's name for a source bracket.
The deduction reads the origin alias's fixed `mut` through
`elaborate._ORIGIN_ALIAS_MUT`, extended with the measured builtin
aliases (`ImmStaticOrigin` -> False from its `!lit.origin<false>`
attribute, the `Any`/`Unsafe`/`Untracked` pairs: elaborate.py --
compiled-path-shared, additive entries only; full `test_gimple`
and stdlib counts are owed at lane close and recorded there).
Unit-measured: `Span[StaticString, ImmStaticOrigin]` instantiates
with `mut=False`, `Span[Int, MutOrigin]` with `mut=True`,
`address_space` defaulted.

**Span's `__init__` third wall.** With Span publishing, `arg.mojo`
reached construction inlining: `Self._PointerType.unsafe_dangling()`
read `Self` as a free name. `_init_store_value` now expands a
DECLARED `Self.<comptime alias>` to the alias's own expression
(deep-copied, bounded) before the receiver/free-name walks, and
`_init_type_position_names` treats a member callee rooted at a type
constructor as type position (the `Pointer[...].unsafe_dangling()`
shape). Measured live, both architectures: `arg.mojo` advances
past construction AND `external_call[...]` to
`argv returns a frame address ... argv is this image's ENTRY`
(the returned-frame convention: multiword Span return from the
entry function of a standalone build; as an imported library that
wall is unmeasured and is row 40's remainder). Recorded, not
landed: the same-module shape of the Self-alias read still refuses
at the class-constant read walk in the `__init__`'s own compile
(measured with synthetic Holder shapes, both same-module and
cross-module -- Span escapes it because its instantiated
`__init__` inlining is what runs, not a standalone compile); a
callee-position arm for that walk was built, measured to move the
refusal to name placement, and reverted as unproven -- the
constant-walk exemption for type-valued aliases in callee position
is the named next locus if a same-module consumer needs it.

**Probe artifact recorded (not landed):** an out-of-stdlib consumer
spelling `from std.collections import Span` binds
`formal/hostmods/collections.mojo` (the 1-line CPython host stub)
through the resolver's leaf fallback, before module_loader's
stdlib pass -- demands then read `{}`. Stdlib-internal consumers
(arg.mojo) resolve correctly. A `std.*` leaf-capture guard in
`first_source` is the follow-up; it is resolver-wide and not this
locus.

**Refusal text updated to the narrowed truth:**
`_BUILTIN_ORIGIN_GAP` no longer claims the origin module does not
build; the element sentence reads "an opaque compile-time origin
token (admitted as a token; it binds no word)".

**Tests run 2026-12-15 (round 11, memslot gb8/gb16).** New/updated
pins PASS both architectures (formal-run selected run
PASS=130 FAIL=1 before the pin replacement below; the FAIL was the
same-module Self-alias construction shape, replaced by the unit
pin): `limit_module_level_comptime_mlir_template` (spells the
non-builtin `WidgetSet`), `..._nested_mlir_template`,
parametric-template trio, NEW
`opaque_mlir_token_type_binding_builds_as_a_token`,
`opaque_mlir_token_attribute_binding_builds_as_a_token`,
`opaque_mlir_token_read_bare_still_refuses`,
`sub_multi_index_comptime_params_names_a_builtin_origin_alias` +
`..._with_nothing_resolvable_says_so` (needles updated to the
narrowed gap). `test_formal_monomorph.py` NEW
`test_instantiate_completes_a_deduced_prefix_and_trailing_defaults`
(deduced `mut` per alias, trailing defaults, unreadable-prefix
refusal) and `test_self_comptime_alias_expands_in_an_init_right_hand_side`
(expansion + free-name control): PASS. Live spot-checks both
architectures: `origin/__init__.mojo` rc=0,
`type_aliases.mojo` rc=0, `arg.mojo` at the entry-frame wall
(above). `elaborate.py` is compiled-path-shared (additive table
entries only): lane-close verification owes the full `test_gimple`
count and the stdlib-compile verdicts; see this lane's final entry.

## 2026-12-15 (round 12): locus (iii) landed the bounded slice -- demand-emptied libraries build symbol-less; rows 35/36/41 remaining walls measured to their exact loci and pinned

**(iii-a) Landed: the empty-library divert.** An existential
method demanded per witness is dropped from its defining library
(chunk-c round 7) and cloned in the consumer image. When that drop
emptied the library entirely, the backend refused
`no function definitions to compile` -- c locus 1's recorded next
shape. `compile_formal_dylib` now diverts a post-drop empty
`ordered` to the existing `_namespace_library` symbol-less path
(empty trie, publishable constants, slot split, declared traits):
the module's remaining API is its declared types, whose layout
consumers read from source, and the clone in the consumer is the
only definition. Measured minimal shape (both architectures): an
existential `write_to` constructing a FormatStruct-shaped struct,
called with a concrete witness cross-module -- holderlib now
builds, the clone publishes, the call rewrites, and the build
advances to the FormatStruct construction inline (below). A
direct dylib build with NO demand keeps its body and its refusal
(the divert asks post-drop emptiness, not source shape).

**The three remaining walls, each measured minimal-shape-first
(both architectures, identical):**

1. *Effectful `__init__` inlining (rows 36, 39-next, c-row-30).*
   `FormatStruct.__init__` is `writer.write_string(name)` plus a
   store -- not a straight line of stores -- so
   `init_body_stores` refuses by name at the construction site in
   the witness clone. Closing sequence: effectful statements in
   inlined constructor bodies (the stores contract both backends'
   construction emitters consume), or an out-of-line `__init__`
   call fallback when the body is not straight-line. Standalone
   `alloc.mojo`/`builtin_slice.mojo` additionally have no witness
   in-file, so their rows' first constructs (round 9/10) stand
   until a concrete caller exists in the build.
2. *Trait-bound generic receiver (row 35).* A bare or bracketed
   call to an imported `show[T: ReprLike]` whose body dispatches
   `value.bump_repr(...)` refuses in the DEFINING library at the
   generic body, naming the trait-bound parameter. Dropping the
   original under demand was built and measured to move nothing:
   the clone compiles in the defining library, where the concrete
   receiver type (consumer-defined) does not exist -- the same
   reason existential clones publish in the CALLER's image.
   Closing sequence: consumer-image publication for FN-template
   instantiations whose bodies dispatch on a bound receiver (the
   witness machinery generalized from `Some[Trait]` parameters to
   trait-bound template parameters).
3. *Function-valued forwarding (row 41).* Imported bracketed
   `outer[cb=sink](v)` refuses at the call site ("calls a name this
   unit does not compile"); same-module forwarding refuses inside
   the forwarder at `inner[cb=cb, compact=True]`, correctly
   classifying `cb`. Closing sequence: admit a bracketed demand
   whose function-valued element names a declared concrete
   function (provenance by that declaration, never by name list),
   substitute it through the clone, and flip both pins.

**Tests run 2026-12-15 (round 12, memslot gb8).** NEW pins in
`test_formal_monomorph.py` (all registered, both architectures):
`test_an_existential_method_constructing_a_format_struct`
(empty-lib wall absent, inline wall named),
`test_a_trait_bound_generic_receiver_refuses_in_the_defining_library`
(bare + bracketed needles),
`test_a_function_valued_forwarding_bracket_still_refuses` (both
shapes' needles): PASS. Neighbours direct, all PASS:
`test_a_by_reference_receiver_and_same_module_existential_writer`,
`test_existential_witness_demands_and_instantiation`. No
compiled-path (gimple) file was touched this locus
(`formal/build.py` symbol-less divert + pins); the elaborate
table extension from round 11 remains the lane's only
compiled-path-adjacent change, owed its full counts at close.

## 2026-12-15 (round 13): lane close-out -- full verification tallies on this tree, final row states, doc disposition

**Final row states (re-measured this round, both architectures,
byte-identical refusal lines within each row):** 34 BUILDS rc=0;
37 BUILDS rc=0; 35 unchanged trait-bound refusal; 36 unchanged at
`ThinAllocation.write_to`'s `FormatStruct` (no witness in-file);
38 at `getsize`'s generic `stat` bare call; 39 past `isnan` at
`std.os.os` -> `Slice.write_to`'s `FormatStruct`; 40 past Span
construction at the standalone-entry frame-return wall; 41
unchanged at the function-valued bracket. Rows 34/37-40 advanced
or resolved this lane; 35/36/41 stand at their round-12 loci.

**Verification (2026-12-15, memslot gb8/gb16 throughout; own-tree
counts, parent re-verifying at HEAD concurrently):**

- `test_formal_run.py` full: **PASS=1480 FAIL=0** (given baseline
  1459/0 at `27deb359c`; delta is intervening landings plus this
  lane's 3 opaque-token pins; the one needle this lane's gap-text
  change invalidated was updated and the full file re-run green).
- `test_formal_monomorph.py` full: **PASS=92 FAIL=2** -- the 2 are
  pre-existing by name (`a bare call with a non-conforming struct
  is refused`, `a constants-only module builds and its constants
  read back`; the third pre-existing name flipped upstream in
  a20n492). No new failure.
- `test_formal_specialization.py` PASS=23 FAIL=0;
  `test_refusal_taxonomy.py` PASS (366/366).
- `test_gimple.py` full: **531 passed, 1 failed** -- the failure
  (`callable_return_type_survives_its_carrier`) reproduced
  IDENTICALLY on a disposable worktree at lane base `210a16edb`
  (531/1, same case, same output): zero delta from this lane,
  including the round-11 `elaborate.py` origin-alias table
  extension (the lane's only compiled-path-adjacent change).
- `compile_stdlib.py` (stdlib-syntax): **PASSED 610, FAILED 0
  (0 expected, 0 unexpected)** -- the elaborate extension is clean
  on the stdlib-syntax sweep. `stdlib-dylib` was not run: the
  suite registered it `disabled=` against the then-open gate red
  (gate-wide known state since re-enabled, not this lane's to move).
- `test_formal_imports.py` full: **PASS=90 FAIL=12** (102 tests).
  Eleven of the 12 FAILs reproduce byte-identically (same names,
  same messages) on the lane-base worktree. The twelfth,
  `the largest swept file is classified in a bounded time`, PASSES
  on base and FAILs here on the 600 s bound: cause measured --
  base refuses bindings.mojo at 96 s on the same
  relative-re-export composition bug locus (i-a) fixes
  (`..conversions`); with the fix the build proceeds into the
  legitimate deep dep chain (840 s to refusal under the machine's
  current full load; `std/utils/variant.mojo` alone exceeds
  600 s on BOTH trees under this load, and Span instantiations
  now actually publish/compile post-completion). No functional
  delta; the bound wants a re-run at the gate under normal load.
- No gate/bootstrap/native/full-check was run (lane rules).
  `tools/dangling_doc_refs.py --ratchet` exit 0 (checked at
  census; this doc stays, no citation changes since).

**Doc disposition: STAYS OPEN.** Rows 34/37 are resolved for
their files (opaque tokens, builds pinned). Rows 38/39/40
advanced to their next named walls. Rows 35/36/41 stand at the
round-12 loci with refusal-hold pins and closing sequences.
This lane (a20n496) landed, in order: census (round 9); locus
(i) relative-reexport composition + method-scope bare demands +
SIMDLength admission (round 10); locus (ii) opaque MLIR tokens +
instantiate completion + Self-alias init expansion + origin-mut
table (round 11); locus (iii) symbol-less divert for
demand-emptied libraries + three measured programme pins
(round 12). Remaining, in order: (iii-1) effectful `__init__`
inlining (rows 36/39-next); (iii-2) consumer-image publication
for trait-bound generic instantiations (row 35, then row 38's
`stat` behind its generic caller); (iii-3) function-valued
bracketed demand admission (row 41); row 40's entry-frame return
as a standalone build (unmeasured as a library import).

## 2026-12-15 (round 14): census at `ca1272479` -- a20n496 stack ancestry verified, rows 34-41 re-measured both architectures verbatim, row 38 moved (census commit, before any code)

Lane `a20n545-step-22-verdicts-d` (branch
`work/a20n545-step-22-verdicts-d`, base `ca1272479`). Ancestry
(`git merge-base --is-ancestor` against HEAD, all YES):
`f9c49bf7c` (a20n496 locus (i)), `30285ef28` (a20n496 locus (ii)),
`f79e50989` (a20n496 locus (iii) bounded slice), `9eff2cf5a`
(a20n496 close-out). Loaded machine note: during this census the
memslot ledger showed 64-80 GB reserved by sibling lanes and
~74-77 GB system used; the first combined arm64+x86_64 sweep hit
the memcap 20-minute wall after row 35 x86_64 (peak 0.2 GB, a TIME
failure not a verdict), so rows 36-41 x86_64 were re-run in two
further gb8 reservations and completed.

**All eight rows re-measured fresh** with `fire.py build --formal
--no-prove --backend=arm64` and `--backend=x86_64` (memslot gb8,
peak 0.2 GB). Within each row the arm64 and x86_64 openings are
byte-identical. Rows 34/37 BUILD (rc=0) both architectures;
35/36/39/40/41 unchanged from round 13; **row 38 MOVED**:

| row | both-arch first construct (verbatim opening) |
|---|---|
| 34 | BUILDS rc=0 (unchanged) |
| 35 | `value.write_repr_to() is a method call on a value ... its receiver is the trait-bound generic parameter \`T\`, bounded by \`Writable\`` (unchanged) |
| 36 | `ThinAllocation_1_T_1_T.write_to: \`FormatStruct\` is called, and it is imported from \`std.format._utils\` ... That module does not export it` (unchanged) |
| 37 | BUILDS rc=0 (unchanged) |
| 38 | MOVED: `path.mojo imports 'std.sys.info', which cannot be built either: Slice.write_to: \`FormatStruct\` is called, and it is imported from \`std.format._utils\` ...` -- no longer round 13's `getsize`/`stat` stop as the FIRST construct; the build now stops in a dependency (`std.sys.info` -> `Slice.write_to`) at locus (iii-1)'s FormatStruct wall before its own `stat` construct is reached. Whether `stat` itself now binds is NOT established by this measurement (the dependency wall fires first) and is re-measured under (iii-2)/(iii-1) below |
| 39 | `_rng.mojo imports 'std.os.os', which cannot be built either: Slice.write_to: \`FormatStruct\` is called ...` (unchanged) |
| 40 | `argv returns a frame address ... argv is this image's ENTRY` (unchanged; library-import shape unmeasured -- measured under locus (iii-2) order item 4 below) |
| 41 | `_serialize_elements[serialize_fn, True] is a compile-time explicit-parameter list on a generic ... element 1 \`serialize_fn\` is a function-valued comptime parameter` (unchanged) |

**Scope for this lane, in recorded order (round 13 remainder):**
(iii-1) effectful `__init__` inlining (rows 36/39-next/38-dependency);
(iii-2) consumer-image publication for trait-bound generics (row 35;
also gates row 38's `stat`); (iii-3) function-valued bracketed
admission (row 41); row 40 entry-frame return as a library import
(measure first). Baselines given for this lane's deltas:
`test_formal_run` 1480/0 (a20n496 in-lane; own fresh counts owed),
monomorph 92/2, imports 90/12 (11 identical + bounded-time delta
under load -- load noted when measuring), specialization 23/0,
taxonomy 366/366, gimple 531/1 identical-on-base (the 1 is the
callable-carrier window regression owned by lane a20n542 -- report
delta only, do not chase). No code touched this census commit.

## 2026-12-15 (round 15): locus (iii-1) landed -- effectful `__init__` statements inline as ordered steps (pin shape builds and runs both archs); rows 36/38/39 first constructs unchanged (no witness in-file)

**Landed: `CONSTRUCTION_INIT_STEPS`.** An `__init__` body of stores plus
discarded-result CALL statements now inlines at the construction site
in body order. `formal/model/init.py`: `init_body_steps` (the walk
`init_body_stores` now filters -- its contract unchanged for
`struct_ctor_field_value` and every other store reader) emits
`("effect", expr)` steps; `struct_construction_plan` returns the new
`CONSTRUCTION_INIT_STEPS` shape ONLY when an effect step exists, so
every straight-line body keeps its exact `CONSTRUCTION_INIT` payload.
The effect transform (`_init_effect_value`) is the store rules asked of
a statement: `Self.<alias>` expansion, framed-construction refusal,
receiver rewrite against the block (`self.m(…)` lifts, `self.f`
loads), parameter substitution ONLY for a stable binding (a bare name
or a literal -- anything else would evaluate the caller's expression at
the effect's position, once per read, and refuses by name), the
dead-blob check, and the method lift `_rewrite_method_calls` performs
on every spelled body (unique owner by name, bare-name receiver;
type-rooted callees left to the emitters as stores leave them).  A
receiver-writeback mutator effect (one-field mutator, no declared
return) refuses by name in the model: its writeback is planned per
call site in a spelled body, and an inlined effect is in none.
`one_word_construction` now returns `(effects, value, refusal)`:
effects before the final store emit before the value (the
`FormatStruct` shape); an effect after the final store refuses by
name (the word is already in the result register).  A nested-frame
bring-up refuses an effectful nested constructor by name rather than
dropping it.  Both backends emit steps in `_emit_frame_constructor`
and effects in the one-word path; no other plan consumer changed
(the build pass asks only for the refusal).

**Tests (round 15, memslot gb8).** The round-12 pin
`test_an_existential_method_constructing_a_format_struct` FLIPPED to
build-and-run: prints `11` both architectures (witness counted once
by the inlined `writer.write_string(name)`), plus in the same test:
a framed two-field effect between stores reading back an earlier
store (`12`), an unstable-parameter-binding refusal, a
post-final-store one-word effect refusal, and a writeback-mutator
effect refusal -- all PASS both architectures.  Neighbours PASS:
`test_a_by_reference_receiver_and_same_module_existential_writer`,
`test_existential_witness_demands_and_instantiation`.  Live
spot-checks (arm64): rows 36 and 39 refuse at the SAME first
constructs as the census -- standalone `alloc.mojo` has no witness
in-file and row 39's dependency (`std.os.os` -> `Slice.write_to`)
refuses at its OWN FormatStruct construction demand before any
inline is reached, so (iii-1) is measured on the pin shape and is
not claimed on the real files.  Touched files are formal-path only
(`formal/model/init.py`, both formal backends, the pin, this doc);
the compiled-path (gimple) slices were NOT touched, so the stdlib
sweep is not owed for this locus -- full formal counts are re-run
once at lane close.

## 2026-12-15 (round 16): locus (iii-2) landed -- trait-bound FN-template instantiations publish in the consumer image (pin builds and runs both archs, both spellings); row 38's `stat` and row 35 standalone unchanged

**Landed: consumer-image publication for trait-bound dispatch
templates.** `formal/monomorph.py`: `trait_bound_definitions` (top-level
FN templates whose body dispatches a method on a direct parameter
typed by a trait-bound type parameter -- round 8's
`receiver_trait_bound` is the one dispatch recogniser),
`trait_bound_demands` (bare-inferred + bracketed readers filtered to
those definitions, admitted by `instantiate` itself; plus a ctor-var
bare arm for single-type-parameter templates, measured missing:
`var w = W(); show(w, c)` stated no demand through
`inferred_demands_for`).  `formal/imports.py`:
`_trait_bound_demands_attributed` + `_trait_bound_clone_fixpoint`
(the existential machinery's twins: first-owner attribution, clone
fixpoint over clone bodies, 32-round bound) publish clones in the
CONSUMER on both paths -- appended extra sources in
`build_module_dylib`, appended statements in
`imported_instantiations` -- rewritten to the mangled name
`instantiate_all` already produces.  The defining library declines:
demands whose bound witness base is not declared in the defining
module are filtered from `mine`/`mine_bare` before identity/nested
fixpoint, and the original FN template body drops unconditionally in
a dylib compile (measured necessary: a bare demand states no `mine`
entry for the old drop rule, so the uninstantiated body compiled and
refused at the bound receiver in every image; a local-witness
instantiation in `mine` still publishes its clone).  Bounded slice:
FN templates, direct-param dispatch; struct-template bound methods
are the recorded next shape.

**Tests (round 16, memslot gb8).** The round-12 pin FLIPPED to
build-and-run both architectures, bare and bracketed spellings
(print `11` = CPython), plus the generic-forwarder neighbour
(a generic caller over the enclosing template's own parameter still
refuses -- now at the frame-word rule through two clones, either
precise refusal pinned).  Neighbours PASS:
`test_existential_witness_demands_and_instantiation`,
`test_a_demanded_function_template_drops_its_body_in_the_defining_library`.
Live spot-check (arm64): row 35 standalone (`repr.mojo` as entry)
refuses at the SAME trait-bound construct -- it is the defining
module with no consumer, so consumer publication does not apply;
row 38's `stat` is a generic-forwarder shape (generic `getsize`
calling generic `stat`, no concrete caller in-file) and is measured
again at lane close.  Formal-path files only; stdlib sweep not owed
for this locus.

## 2026-12-15 (round 17): locus (iii-3) landed -- function-valued bracketed demands publish forwarded clones in the consumer (pin builds and runs both shapes/archs); row 41 standalone unchanged

**Landed: declared-function provenance admission.**
`formal/monomorph.py`: `function_valued_definitions` (top-level FN
templates declaring a function-valued comptime parameter),
`function_valued_demands` (bracketed calls whose function-valued
element -- read positionally, the parser's presentation of
`cb=sink` -- names a function DECLARED in or imported into the
consumer; other elements are type spellings or value literals;
admission is `instantiate` itself under that provenance), and
`rewrite_function_valued_uses` (the demand reader's own per-site
recomputation, the existential pattern).  A forwarded placeholder
element (`cb=cb` inside a generic forwarder) states no demand -- its
element is the enclosing template's parameter, not a declared
function.  `formal/imports.py`:
`_function_valued_clone_fixpoint` grows the scope with clone bodies
(the concrete outer clone's `inner[cb=sink, compact=True](v)` states
the inner demand only with the original consumer in scope, where
`sink` is declared), attributed first-owner; clones publish in the
CONSUMER on both paths (appended statements executable-side including
the same-module shape attributed to the file itself; extra sources
library-side).  Bounded slice: FN templates, bare-identifier
function-valued elements, positional element alignment.

**Tests (round 17, memslot gb8).** The round-12 pin FLIPPED to
build-and-run both architectures: imported `outer[cb=sink](1)`
prints `7`, same-module forwarding prints `7` (CPython-checked).
Neighbours PASS:
`test_the_bracket_workaround_is_qualified_to_types`,
`test_no_sqrt_or_count_leading_zeros_name_exception` (value
specializations of FN templates are NOT admitted by this reader --
only a declared-function element earns the demand).  Live
spot-check (arm64): row 41 standalone refuses at the SAME forwarded
placeholder bracket with round 3's classification intact -- no
concrete caller in-file, so no demand; the row's remaining shape is
a concrete `_serialize` instantiation in a consumer (tensor.mojo).

## 2026-12-15 (round 18): row 40 measured as a library import -- entry-frame wall does not fire; `Pointer.unsafe_dangling()` lowered (pin PASS both archs); row stands only on the KGEN provider

**Measurement first (both architectures).** A consumer calling
`argv()` imported from `std.sys.arg` builds the arg library to the
BIND AUDIT, not to the entry-frame return wall: the audit named
exactly 2 symbols nothing provides -- `KGEN_CompilerRT_GetArgV` and
`unsafe_dangling`.  So the standalone-entry frame wall is an artifact
of entry position, not of the function: library-side, `argv`'s
frame return follows the returned-frame convention like any other
frame-returning export.  The remaining walls are a provider
(`KGEN_CompilerRT_GetArgV` is the Mojo compiler-rt entry point; this
link line has no provider for it, and fabricating one would invent
argv's answer) and a lowering (`unsafe_dangling`).

**Landed: the lowering.** `Pointer.unsafe_dangling()` is a
`@staticmethod` whose contract is a dangling but well-aligned word,
never dereferenced and never a sentinel
(`std/memory/pointer.mojo:1222`) -- underspecified by design, so the
fresh-word convention's 0 is a legitimate materialization (a
dereference faults at 0, loudly). `model.unsafe_dangling_is_call`
(shared predicate, beside `debug_assert_is_call`) + both backends'
`_emit_call` intercepts emit the word instead of a BL against a
symbol nothing defines.  Narrow: member callee named
`unsafe_dangling` rooted at the type name `Pointer`, no arguments.
This is Span.__init__'s inlined default store shape -- every
`Span[...]` default construction in any image was emitting that
dangling call.

**Tests (round 18, memslot gb8).** NEW pin
`test_pointer_unsafe_dangling_materializes_as_the_fresh_word`:
the library-import consumer above refuses ONLY at the KGEN bind
(`KGEN_CompilerRT_GetArgV` present, `unsafe_dangling` and
`frame address` absent), both architectures -- PASS.  Neighbour
PASS: `test_self_comptime_alias_expands_in_an_init_right_hand_side`.
The same-module `Self._Ptr` Holder shape still refuses at the
class-constant read walk (locus ii's recorded remainder, measured
again this round in three shapes) -- not this locus.  Row 40's
remainder is now exactly one provider decision:
`KGEN_CompilerRT_GetArgV` on the formal link line.

## 2026-12-15 (round 19): lane close-out -- verification tallies on this tree, final row states, doc disposition

**Final row states (re-measured this round, both architectures,
byte-identical openings within each row):** 34 BUILDS rc=0; 37 BUILDS
rc=0; 35 unchanged trait-bound refusal as a standalone entry (the
defining module with no consumer -- the consumer shape is landed,
round 16); 36 unchanged at `ThinAllocation.write_to`'s `FormatStruct`
demand (no witness in-file); 38 unchanged at the census dependency
wall (`std.sys.info` -> `Slice.write_to` `FormatStruct` demand; its
`stat` construct is a generic-forwarder shape with no concrete caller
in-file); 39 unchanged past `isnan` at `std.os.os` -> `Slice.write_to`;
40 unchanged entry-frame refusal standalone (library-import shape
measured round 18: stands only on the KGEN provider); 41 unchanged at
the forwarded placeholder bracket (concrete-consumer shape landed,
round 17).  No live row file moved this lane -- every locus landed on
its measured minimal shape and is pinned there; the real files' first
constructs are witness/consumer/provider absences, not the walls the
loci removed.

**Verification (2026-12-15, memslot gb8/gb16 throughout; machine at
68-90 GB reserved by sibling lanes during these runs; own-tree
counts, baselines as given for this lane):**

- `test_formal_run.py` full (suite job): **PASS=1481 FAIL=1** -- the
  sole FAIL was `constr_refuse_a_no_field_struct_with_an_init_whose_body_is_not_stores`,
  the iii-1-flipped pin, since flipped to a build case
  (`constr_no_field_struct_init_effect_inlines`, printf oracle) and
  PASS in subset both architectures (subset PASS=121 FAIL=0).  Full
  re-run after the flip was not repeated; expected 1482/0 by
  construction (given baseline 1480/0 + intervening lands).
- `test_formal_monomorph.py` full: **PASS=101 FAIL=2** -- the 2 are
  the baseline's pre-existing names (`a bare call with a non-conforming
  struct is refused`, `a constants-only module builds and its constants
  read back`).  A third FAIL seen mid-lane
  (`a declared field type settles a bare construction`) was bisected
  to test-file corruption from a pin-edit script (three pre-existing
  tests' `struct Holder:` gained `[T]`), repaired and re-PASSed; not a
  code regression (base and iii-2/iii-3 PASS fresh-CAS, HEAD FAIL only
  with the corrupted test source).
- `test_formal_specialization.py` PASS (suite job);
  `test_refusal_taxonomy.py` PASS (suite job).
- `test_gimple.py` full: **533 passed, 2 failed** -- `callable_return_type_survives_its_carrier`
  (the given baseline's 1, lane a20n542's, not chased) and
  `int_dispatch_on_struct_ordinary_path` (text check: generated C
  carries both `Value___int__` and `mojo_make_int`), reproduced
  IDENTICALLY on a disposable worktree at lane base `ca1272479`
  (single-case compare: got `42`, both symbols present) -- zero delta
  from this lane (no compiled-path file was touched).
- `test_formal_imports.py` full: **PASS=89 FAIL=13** -- reproduced
  byte-identically (same 13 names, incl. the bounded-time largest-swept
  case under 68-90 GB reserved load) on a disposable worktree at lane
  base `ca1272479` run in full: zero delta.
- `compile_stdlib.py` (stdlib-syntax): **PASSED 602, FAILED 8 (0
  expected, 8 unexpected)** -- the same 8 files (`test_simd`, `test_span`,
  `test_product`, `test_exp`, `test_math`, `test_tanh`, `test_memory`,
  `test_numerics`; gcc-stage errors) reproduced identically on lane
  base `ca1272479` in a full disposable-worktree run: zero delta.
  (Given baseline 610/0 was a20n496's older base; intervening lands
  moved the base.)  `stdlib-dylib` not run (registered disabled,
  gate-wide state).
- `tools/dangling_doc_refs.py --ratchet` exit 0 (zero NEW; doc stays).
- No gate/bootstrap/native/full-check was run (lane rules).

**Doc disposition: STAYS OPEN.** Rows 34/37 resolved for their files.
This lane (a20n545) landed, in order: census (round 14, `ef5029dc4`);
(iii-1) effectful `__init__` inlining as `CONSTRUCTION_INIT_STEPS`
(round 15); (iii-2) consumer-image publication for trait-bound
FN-template instantiations (round 16); (iii-3) function-valued
bracketed admission by declared-function provenance (round 17);
row 40 measured as a library import + `Pointer.unsafe_dangling()`
lowering (round 18); verification + two pin repairs (round 19).
Remaining, precisely: row 35's standalone-entry compile of the
defining module's own trait-bound body; rows 36/38/39's concrete
witnesses in-file (the `Slice.write_to`/`ThinAllocation.write_to`
`FormatStruct` demands in defining libraries with no concrete caller
in the file); row 38's `stat` behind its generic caller; row 40's
`KGEN_CompilerRT_GetArgV` provider on the formal link line; row 41's
concrete `_serialize` consumer (tensor.mojo); struct-template
bound-receiver dispatch (iii-2's recorded next shape); the
same-module `Self._Ptr` class-constant locus (ii's remainder).

## 2026-12-21: `FormatStruct(writer, ...)` no longer refuses the defining module (rows 36, 38, 39)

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

**Measured, arm64** (`--no-prove`, this change combined with c864e1c60, which
removes the demand walk's cost):

- 36 `alloc.mojo`: past `ThinAllocation.write_to`; refused in
  `memory.mojo::_malloc[Byte]`, whose `pop.aligned_alloc` writes its result
  type as a dialect object in a bracket.
- 38 `path.mojo` and 39 `_rng.mojo`: past `Slice.write_to`; both refused
  through `builtin_slice.mojo` because `Optional[Int]` has no word for `None`.
- Of the other files the 2026-12-21 sweep refused at an `Allocation`, `Slice`
  or `ComplexSIMD` `write_to`/`write_repr_to`, none stops there now. Most stop
  at `_malloc[Byte]`; `traits/*`, `builtin/value.mojo` and
  `builtin/globals.mojo` stop at `_builtin_targets.mojo`'s `_metal_m1_target`
  attribute template; `python/numpy.mojo` stops at `Optional[Int]`.
- `complex/__init__.mojo` stops at `_Global._deinit_wrapper`'s
  `dealloc(ThinAllocation(...).unsafe_with_layout(...))`: a bare generic call
  whose argument type is a method's declared return type on a construction,
  which the bare-call reader does not infer.

**Remaining, by files moved:** `pop.aligned_alloc` in `_malloc`, then the
two-word `Optional[Int]`, then the target attribute templates.
