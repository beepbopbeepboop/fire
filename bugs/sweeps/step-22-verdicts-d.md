# step-22 verdicts (chunk d)

| # | file | verdict | message (first 100 chars) | reason / fix | commit |
|---|------|---------|---------------------------|-------------|--------|
| 34 | ../new-modular/Mojo/stdlib/std/builtin/type_aliases.mojo | T | the module-level comptime binding 'Never' is initialized from an MLIR type template: __mlir_type.`!k | module-level `comptime Never = __mlir_type.`!kgen.never``: an MLIR type, not a value |  |
| 35 | ../new-modular/Mojo/stdlib/std/format/repr.mojo | T | value.write_repr_to() is a method call on a value, and this backend lowers only add, append, clear,  | `value.write_repr_to(...)` is a method call on a generic value; the backend lowers a fixed set of methods and a trait-bound generic receiver has none |  |
| 36 | ../new-modular/Mojo/stdlib/std/memory/alloc.mojo | T | ThinAllocation_1_T_1_T.write_to: `FormatStruct` is called, and it is imported from `std.format._util | `FormatStruct(writer, ...)` with `writer: Some[Writer]`: existential, never bound (16e Q2, B1); the alloc row moved from `dealloc` to here after 16d |  |
| 37 | ../new-modular/Mojo/stdlib/std/origin/__init__.mojo | T | the module-level comptime binding 'AnyOrigin' is initialized from an MLIR attribute template: __mlir | module-level `comptime AnyOrigin = __mlir_attr[...]`: an MLIR attribute template, no MLIR on this path |  |
| 38 | ../new-modular/Mojo/stdlib/std/os/path/path.mojo | M | getsize: `stat` is called, and it is imported from `..fstat`, so the call has to bind a symbol `..fs | message fixed (f62e67127): the build now stops at `_user_home_path`'s `getpwnam` and says `` `std.pwd` binds `getpwnam` only by re-export `` instead of the false "declares no function or struct named `getpwnam` at all". `stat` (generic, `os/fstat.mojo:179`) is still behind it -- see Status | f62e67127 |
| 39 | ../new-modular/Mojo/stdlib/std/random/_rng.mojo | C | _PhiloxWrapper.__init__: `PhiloxRandom` is called, and it is imported from `.philox`, so the call ha | `_rng.mojo:32` is `from .philox import Random as PhiloxRandom`: an ALIAS in the importer. The message is true (`.philox` has no `PhiloxRandom`) but offers 'an alias' only as one possibility when the source is exactly that; needs aliased relative-import resolution, and then the message should say the importer aliases it. Size S-M |  |
| 40 | ../new-modular/Mojo/stdlib/std/sys/arg.mojo | C | Span[StaticString, ImmStaticOrigin] is a compile-time explicit-parameter list on a generic, not a su | `Span[StaticString, ImmStaticOrigin]`: `ImmStaticOrigin` is a bare comptime name from the builtin origin module that this image cannot resolve. Needs builtin origin aliases. Size M |  |
| 41 | ../new-modular/Mojo/stdlib/std/utils/_serialize.mojo | T | _serialize_elements[serialize_fn, True] is a compile-time explicit-parameter list on a generic, not  | `_serialize_elements[serialize_fn, True]`: `serialize_fn` is a comptime FUNCTION-valued parameter; no runtime word |  |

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
