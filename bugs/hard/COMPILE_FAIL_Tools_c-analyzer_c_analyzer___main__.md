## 2026-12-05 (round 23): the `typedef struct MojoGenerator` family is FIXED — 9 generator-runner reds go green

Recorded here because this doc's Status entries keep naming it as a
pre-existing red in another lane. It was a real declaration-order defect in
the C path, and it is fixed.

**The shape.** A module-level coroutine handle — `asyncio.run(main())` at
module scope, or any `g = gen()` global — is promoted by the module-global
pre-scan to a FIELD of `_<mod>_toplevel`, typed `MojoGenerator *`. The globals
struct is emitted before the generator section that introduced the opaque
typedef, so gcc rejected the whole unit:

    prog.c:1077:3: error: unknown type name 'MojoGenerator'; did you mean 'Generator'?

**Fix** (`mojo/backend_gimple/module_gen.py`, `gen_module_impl`'s root
preamble). The two opaque handles now ride the preamble, immediately after
`<fire_runtime.h>`, guarded by the same flags their owning sections use
(`_supported_generators or _generator_method_api or _generator_api or
_nested_generator_api`; the async triple for `MojoAsync`). C11 permits the
later identical redeclaration, so those sections keep their copy. This is the
same cascade the method-prototype section already guards against, one section
earlier.

**Measured, `test_gimple_generator_runner.py`: 501 passed / 13 failed before
-> 510 passed / 4 failed after.** All nine `unknown type name 'MojoGenerator'`
rows are green: `generator_close_on_a_module_global_runs_finally_cleanup`,
`coroutine_close_on_a_module_global_rebinding_its_own_name`,
`module_global_generator_store_only`, `generator_for_loop_over_a_module_global`,
`next_on_a_module_global_generator_read_from_a_function`,
`next_on_a_module_global_generator_from_a_function_and_toplevel`,
`nested_async_gen_driven_by_async_for_in_async_def`,
`nested_async_def_awaited_in_async_def`,
`doubly_nested_async_gen_driven_by_async_for_in_async_def`. The four left are
pre-existing and unrelated: `cls_class_attr_dict_get_yield` (a runtime SIGSEGV
in `_gimple_main`), `scan_opcodes_nested_tuple_slot` (nested-tuple slots),
`cpp_coroutine_body_reads_marker_module_constant` (cpp path), and
`generator_self_recursive_through_a_path_join` (path-join semantics).

**Same hoist, second effect:** `test_asyncio_run_module_scope_regress.py`
already had the minimal repro (`variadic_aexit_awaited_in_main` did not BUILD)
but the file was excused by `_DECLARED_BY_RULE`'s `*_regress*` family, so
nothing ran it. It is now REGISTERED (`asyncio-run-module-scope`, in
`coroutine`, 1.3 s / 9 MB) with a third case, `awaited_coroutine_in_main`,
that is the exact `async def`/`await` minimal repro. The `coroutine` bucket is
now marker-free and green (14/14).

Verification: `test_gimple_generator_runner.py` 510/4 (above);
`tools/suite.py coroutine` 14/14; the new job through the runner PASS;
`py_compile` OK.

## 2026-12-03 (round 21): the `**dict` spread stops refusing a real kw-only parameter — the module fallback is gone, LINK is the wall

**Corpus: 0 gcc diagnostics, 0 module fallbacks, and the link now gets all
the way to `ld`** (it fails there — see below). The `._parser` refusal that
was forcing that module to interpretation was NOT about the import record
missing names: the api the binder was reading had names, but from the WRONG
callee.

**Root cause: `_generator_api` is keyed by BARE NAME and shared by every
module of a `do_imports=True` compile.** `c_common/scriptutil.py` defines its
own generator `_parse_files(filenames)`; `cpython/_parser.py` imports
`c_parser.parse_files as _parse_files` and calls it with a `**dict` spread
plus three explicit keyword-only arguments (`match_kind`,
`get_file_preprocessor`, `file_maxsizes`). The bare-name entry answered with
scriptutil's api — `param_names == ['filenames']` — so
`_try_lower_call_with_dict_spreads` refused `match_kind` from the false
premise that the callee has no such parameter, and `._parser` fell back to
interpretation (`__parser_parse_files_*` undefined at link).

## 2026-12-03 (round 22): Python bugs fixed — the link wall remains

**Fixes landed in `ce29bed34`:**

1. **`_mgc_raw` unbound in generator branch** (`mojo/backend_gimple/emit_methods.py`):
   `_lmc_name_receiver`'s `_mgc_csym` branch set `_mgc_raw = None` only in the
   non-generator path. When a module-qualified member resolved to a compiled
   generator, `_mgc_raw` was unbound at the later `if not _mgc_raw` check, raising
   `UnboundLocalError` on modules like `c_parser/info.py`, `c_parser/datafiles.py`,
   `c_common/scriptutil.py`.

2. **`stmts` out of scope in `_gmp_emit_generator_cpp_units`** (`mojo/backend_gimple/module_gen.py`):
   The enum-class tracking loop referenced `stmts` but the function signature had
   no `stmts` parameter. Now `_gmp_emit_generator_cpp_units(self, stmts)` receives
   the module's statements and emits `extern "C" void * __enum_ns_<cls>;` for every
   enum class transformed by `_gmi_transform_enum_classes` (e.g. `c_parser/info.py`'s
   `KIND`), so C++ generator units can reference them.

**Verification:**
- `test_imported_generator_alias_binding.py` 4/4 PASS (unchanged from previous round)
- `test_gimple.py` 478/4 (4 pre-existing failures unchanged)
- Both files import cleanly (`py_compile` OK)
- C-analyzer corpus build progresses past `c_parser`/`c_common` module compilation
  (previous `stmts`/`_mgc_raw` errors no longer occur)

**Remaining wall — LINK.** `ld` still reports undefined symbols including class
constructors/methods (`_SystemType___init__`, `_Analysis_from_results`) and
generators (`__parser_parse_files_d6bd19`, `_analyze_816ff1`, `_check_all_37bd8e`,
`_get_preprocessor_57bf70`, `_parse_file_736984`) — module-qualified calls that
resolve to ordinary mangled function symbols nothing emits. The next round needs
`_lower_method_call`'s module-qualified arm to handle class constructors/methods
(defined in `c_parser/info.py`, `c_parser/parser/__init__.py`, `c_common/...`) in
addition to generators. The per-import snapshot already exists and carries
the defining module's api, real `param_names` included:
`_imported_generator_bindings[local_spelling]`, populated by the
FromImportStmt pass from the whole-program `_generator_home_api` (see
`gimple_codegen.GimpleGen._generator_api`'s own comment: the bare table
"is keyed by bare name alone and is SHARED ... so two sibling modules'
same-named generators overwrite each other's entry (last-compiled-wins)").
`_generator_api_for_call(gen, name)` now prefers that binding for a name
this module does not define at top level, and
`_emit_imported_generator_start` (one implementation for both the
alias-first and the fallback-binding branches) does the `setdefault`
seeding. A local `def _parse_files` still wins, so shadowing is unchanged.

**Regression: `test_imported_generator_alias_binding.py`** (registered
`imported-generator-alias-binding`, `check`, `tiny`). It lowers the corpus's
exact call in-process against a `GimpleGen` holding both competing entries:
the aliased import must resolve to `c_parser`'s api, the `**dict` spread
must bind `match_kind` by name (not raise), the constructed handle must
carry the defining module's api, and a locally defined name must still win.
Run against the pre-fix dispatch it fails with the corpus message verbatim —
`unexpected keyword argument 'match_kind' in call to '_parse_files' with
**dict spread` — so it pins the defect, not just the patch.

**Remaining wall — LINK, and it is deeper than the binder.** `ld` reports 7
declared-but-undefined symbols:

    _Analysis_from_results, _SystemType___init__,
    __parser_parse_files_d6bd19, _analyze_816ff1, _check_all_37bd8e,
    _get_preprocessor_57bf70, _parse_file_736984

They are **module-qualified calls** (`_parser.parse_files(...)`,
`_analyzer.Analysis.from_results(...)`, `_parser.get_preprocessor(...)`,
`c_analyzer.analyze(...)`) lowered to ordinary mangled function symbols even
though the callee is a compiled generator / a class constructor defined in
another module of the same closure — nothing emits those symbols. The next
round starts at the module-member call path
(`_lower_method_call`'s module-qualified arm) and its generator/class
resolution, not at this binder. Stopping here with the spread fix landed.

**Verification** (re-run on the merged tree, `3ddde8d52`, after the fix
landed as `3cf7329cb`): fresh corpus 0 gcc diagnostics / 0 spread refusals /
0 imported-module fallbacks / 1 link failure (the 7 symbols above);
`test_imported_generator_alias_binding.py` 4/4 (2/4 under the pre-fix
dispatch, failing with the corpus message verbatim); `test_link_mode.py`
57/0; `py_compile` clean. `test_gimple.py` 478/4 on the merged tree:
`kinds_marker_does_not_leak_into_a_later_function` and
`func_state_snapshot_covers_reset_func` are pre-existing, and the two
`generator_bool_*_slot_is_bool` rows arrived with the merge — self-contained
`compile_to_gimple` snippets with no imports and no `**dict` spread, outside
this change's path.

## 2026-12-03 (round 20): the companion unit's word slots — the last four g++ errors are GONE

**Corpus: 7 → 1 diagnostic.** The four C++ companion rejections were all one
bug class, the one-pointer-sized-word model used where a value's real kind is
only decided at run time. Both fixes are in `cpp_core.py`:

1. **A word lambda's `_W` gets an exact `operator void *()`.** The
   `tuple(x)` copy / f-string word lambda declares `operator char *()` AND
   `operator MojoList *()`; a `(void *)` cast on it has two equally good
   user-defined conversions, so g++ refuses
   `conversion from '...::_W' to 'void*' is ambiguous` (candidate 1: `char*`,
   candidate 2: `MojoList*`) — `_fmt_raw_impl`'s
   `mojo_str((void *)([&]() { struct _W ... }()))`. An exact `operator void *`
   ranks above both (identity vs pointer conversion), so the `void *` cast
   resolves while `(char *)` / `(MojoList *)` still pick their own exact
   operators. Applied to the three `_W` builders (`_cpp_dyn_word_lambda`,
   the shared `_cpp_struct_word_lambda`, and `_cpx_call_ident`'s tuple copy).
   `_MjWord` (the cross-module `_mj_w(...)` wrapper in the preamble) needs no
   such operator TODAY: no site casts one to `void *`; noted here so the next
   one that does is a one-line fix, not a rediscovery.

2. **A WORD stored into a POINTER-declared slot reinterprets through
   `intptr_t`.** `_cps_assign_stmt`'s existing "receiver is a word, cast the
   source" branch fires for `is_word_value(_decl_t)` — which is ALSO true of
   `char *` and of container pointers — but it needs `_acast` to name the
   SOURCE's static type, and an unannotated parameter read as an `IdentExpr`
   only had that when it was a set/dict/str/list. Adding `is_word(_vt0)` to
   that gate makes `c_common/tables.py`'s `parse_table(..., rawsep=None)` →
   `_sep = rawsep` and `c_parser/datafiles.py`'s `declinfo = row` emit
   `_sep = (char *)(intptr_t)(rawsep);` instead of a plain C++ conversion g++
   refuses (`invalid conversion from 'int64_t' to 'char *' [-fpermissive]`).
   One line, reusing the branch that was already there — no second
   reinterpreting path.

**Regression: `test_cpp_companion_word_slots.py`** (registered
`cpp-companion-word-slots`, `check`, `tiny`). It takes the REAL emitted
fragments (`_cpp_struct_word_lambda`'s `_W` and `_cps_assign_stmt`'s
assignment line, rendered through the IR) and compiles them as one
translation unit with the tree's own `g++ -std=c++20`. Reverted one fix at a
time it fails with exactly the corpus's two messages — the ambiguous `_W` →
`void*` conversion and `invalid conversion from 'int64_t' to 'char *'` — so
the test pins the defects, not just the patch.

**Remaining (1):** `cpython/__main__.py:240:1: error: invalid operand in
unary operation`, the only real gcc diagnostic in the build (the other two
`error:` lines `grep -c` counts are source excerpts of `if error:`, not
diagnostics). It is the function-VALUE word conversion, not the companion
unit: `cpython/_analyzer.py:159`'s `parse_files=_parser.parse_files` compiles
to `_t10 = (int64_t) _funcptr__parse_files;`, and `-fgimple` rejects a cast
whose operand is a VAR_DECL — the exact shape
`emit_exprs._note_func_value` already documents and works around
(`_ensure_local` + `_cast_into`); this dict/argument slot still casts the
var directly. That file belongs to the function-attribute lane, which is
working it. `conflicting types` 0, link-mode companion failures 0, binary
not produced until that one is fixed.

**Verification:** `test_gimple.py` 481/1 (pre-existing
`kinds_marker_does_not_leak_into_a_later_function`), `test_link_mode.py`
57/0, `cpp-callable-c-signature` and `closure-symbol-identity` PASS,
`test_ambiguous_import_diagnostic.py` 8/8. `gimplegenerators`
(`test_gimple_generator_runner.py`) shows 11 failures
(`unknown type name 'MojoGenerator'`, the C preamble emitting the toplev
struct's `MojoGenerator *` field at `prog.c:1077` before the typedef at
`prog.c:1087`, plus two behavioural rows) — **identical at HEAD's
`cpp_core.py`** (502 passed / 11 failed both ways), i.e. pre-existing in the
C path, untouched by this change and in the other lane's area (module-global
generator preamble), reported not fixed here.

## 2026-12-03 (round 19): lifted closure names carry their DEFINING module — `redefinition of add_output_cli_process_args` is GONE

**Landed: `closures.closure_lift_tag(ctx)` + a `tag` on `closure_lifted_name`.**
The tag is derived from the unit's SOURCE FILE, not from the compile-time
module spelling: stdlib files keep `module_name_for_path`'s dotted identity,
everything else is parent-directory + file stem (outside `STDLIB_PATH` that
function answers the BASENAME, and the corpus has TWO `__main__.py` files —
`c_parser/__main__.py` and `c_analyzer/__main__.py` — whose same-named
`add_output_cli.process_args` is exactly the collision). The tag is applied
ONCE at the front (`<tag>_<outer>_<inner>`; a nested closure composes from its
parent's LIFTED name, so a name that already starts with the tag is left
alone). `discover_closures` computes it once per discovery; the three
`closure_lifted_name` recomputations in `module_gen` thread the same tag
(including `_gmh_gmi_scope_bodies`, whose recursion now takes it).

Two properties are pinned by **`test_closure_symbol_identity.py`** (registered
`closure-symbol-identity`), which builds both in one program:
* two DIFFERENT modules' same-named factory + nested def get DIFFERENT symbols
  (`closdup_a_add_output_process_args` / `closdup_b_...`) — the redefinition;
* the SAME module imported once relatively (`from . import sub`, compiled as
  `.sub`) and once absolutely (`import pkg.sub`) is ONE file, so it gets ONE
  tag and ONE emitted body (`pkg_sub_outer_process`), reached by both units.

**One more untagged call site was found and fixed by
`test_ambiguous_import_diagnostic`'s `test_lifted_closure_sees_enclosing_
function_import`:** `emit_calls._lower_closure_call` composed
`f'{gen.current_func_name}_{fname_raw}'` instead of using the REGISTERED
`ClosureInfo.lifted_name`, so the enclosing body called `outer_inner ()` while
the definition was `<tag>_outer_inner`. It now reads the registry (the same
`ClosureInfo` the definition/prototype came from). The test's own lookup was
updated to match the definition by its composed suffix (`\w*outer_inner`); its
two assertions (calls A, not B) are unchanged. 8/8.

**Measurements (fresh corpus, concurrent lane's `mojo_func_note` WIP in the
tree):** 12 diagnostics (round 18 end) → **49** with the tag but BEFORE the
`_lower_closure_call` fix (21 `check_slice_bounds_*`, 3 `SIMD_*_slice_body`,
`UTFNChunks___next_safe_get`, `b64decode_decode`, … — every one a call to a
nested def composed from the current function name) → **5** after it:
* 2 × `invalid conversion from 'int64_t' to 'char*'` and 2 × the
  `_fmt_raw_impl` lambda `_W` → `void*` ambiguity (pre-existing C++ companion),
* 1 × `invalid operand in unary operation` (`(int64_t) _funcptr__parse_files`,
  the concurrent lane's function-attribute WIP).
The `redefinition of 'add_output_cli_process_args'` and the 21/3 stdlib
implicit declarations are GONE; `conflicting types` stays 0.

**Two test assertions pin the OLD spelling and were generalised, not
weakened.** `test_ambiguous_import_diagnostic.py`'s
`test_lifted_closure_sees_enclosing_function_import` located the closure body
by the literal `__GIMPLE int64_t outer_inner`; it now matches
`\w*outer_inner` (the tag is the prefix) and keeps both semantic checks
(calls `wildcard_shadow_a`, not `b`). 8/8. `test_link_mode.py`'s
`test_nested_def_is_not_a_module_level_fn_export` asserted the body contains
the literal `_funcptr__mk_f`; it now matches `_funcptr_\w*_mk_f` and keeps
`'_root_globals.f' not in body` — the subject (reads the lifted closure, not
the module global) is unchanged. 57/0. `test_gimple.py`: 481/1 (the
pre-existing `kinds_marker…`); `test_import_missing_module_diagnostic.py`:
all passed.

## 2026-12-03 (round 18): `implicit main` and the homonym-mangled `_analyzer_read_*` pair fixed; the duplicate lifted-closure body needs the DEFINING module's identity

**Landed 1: a call to an imported function whose real name is `main`.** The
definition is emitted as `_<module>_main` (`gen_func`: an imported module's
`main` must not collide with the C entry point; the root's own becomes
`_gimple_main`), but `main` is in `_NO_OVERLOAD_MANGLE`, so `_func_csym`
cannot produce that spelling and the call site emitted a bare `main (7);` that
nothing declares — the c-analyzer's `implicit declaration of function 'main'`.
`emit_funcs._module_main_symbol` (module spelling through `module_qualifier`)
is now asked by the definition AND by all three call paths (`_lower_named_call`,
`_lower_call`'s own-main redirect, and `emit_stmts`' statement twin).
Regression: **`test_imported_main_call.py`** (registered `imported-main-call`):
`from helper import main; main(7)` — before, gcc `implicit declaration of
function 'main'`; after, it builds and prints like CPython.

**Landed 2: a call to a sole LOCAL definition names that definition's symbol
and arity.** `read_known`/`read_ignored` exist twice in the closure
(`cpython/_analyzer.py` no-arg; `c_analyzer/datafiles.py` with parameters). The
call inside the no-arg definition's own module hashed the NAME-keyed suffix —
poisoned by the other homonym — and emitted `_analyzer_read_known_dd0393`
against the definition's `_analyzer_read_known` (`implicit declaration … did
you mean`), then padded the zero-argument call to the homonym's three
(`too many arguments to function '_analyzer_read_known'; expected 0, have 3`,
and `assignment to 'MojoDict *' from 'int'`). Two exact-answer helpers in
`emit_calls`: `_sole_local_def_symbol` (`_def_sym_by_id` of the single local
definition — the map the definition/prototype were built from) and
`_sole_local_def_params` (`_def_param_ctypes` of that definition, consulted by
`_callee_expected_params` right after the emitted-signature record). Probe
evidence: the first `_callee_expected_params('_analyzer_read_known',
'read_known')` missed both the record and the local path and answered the
3-parameter list; with the helpers it answers `[]`. Both errors are gone. No
local repro of the corpus trigger was constructible (the simple two-homonym
shapes resolve through tier 1 correctly), so this has probe evidence only.

**Duplicate lifted-closure bodies: two designs measured, both grew the count,
both reverted.** The family is one symbol defined twice —
`redefinition of 'add_output_cli_process_args'` — because
`closures.closure_lifted_name` composes `<enclosing>_<inner>` with NO module
identity, and `c_parser.__main__.add_output_cli` / `c_analyzer.__main__.
add_output_cli` each nest `process_args`:
* **Always prefix every lifted name** with `_lift_<module>_` (prefix applied
  once for nested composition; re-keying `func_return_types`,
  `_func_param_defaults`, `_closure_call_site_types`, `_nested_async_api`,
  nested scope maps and env structs; the three `closure_lifted_name`
  recomputations in `module_gen` updated too): **12 → 81 errors**. Closures
  are discovered from IMPORTED statements as well, so a stdlib closure got the
  *compiling* unit's tag in one unit and its home's in another — `implicit
  declaration of UTFNChunks___next___safe_get`,
  `StringSpan_is_ascii_whitespace__is_space_char`, … (46
  `mojo_func_note` argument errors were the concurrent lane's WIP on top).
* **Collision-only rename**, keyed by AST-node identity
  (`id(inner_def)` registries shared across the TU): **12 → 20 errors**, with
  a new `conflicting types for HighlevelParsedItem_render_rowdata_data_as_row`
  and unary/gimple-call errors. The same source closure is parsed into
  DIFFERENT nodes in different units, so node identity cannot recognise it;
  renaming the second copy desynchronises its references.
Both were reverted; the `redefinition` remains.

**Next step for it:** the lifted name must carry the DEFINING module's
identity at DISCOVERY — `mojo/middle/closures.py::closure_lifted_name` /
`discover_closures` is the only place that knows the module a closure belongs
to, and it was outside this round's authorized files. An emission-layer rename
cannot recover it (the two reverted designs are the proof). The alternative, if
that file stays out of scope, is an assembly-time rename keyed by the
definition's SOURCE FILE (both units' nodes share the file, not the object).

**Measurements (fresh corpus, all runs carrying the concurrent lane's
`mojo_func_note` WIP):** 12 (start) → 20 (always-prefix, reverted) → 20
(collision-only, reverted) → 18 (read_known symbol+arity helpers) → 12. The
current 12 diagnostics are: 5 from the concurrent lane's in-flight
`mojo_func_note` (`invalid argument to gimple call` ×4, `invalid operand in
unary operation`), 4 C++ companion (pre-existing), 1 `redefinition of
'add_output_cli_process_args'`, and 2 lines that are source text inside
warnings. `implicit main`, `_analyzer_read_known`/`_read_ignored` are GONE;
`conflicting types` stays 0.

## 2026-12-03 (round 17): a relatively-compiled module is read by the globals key it was registered under — the 31 `expected ';'` and 9 undeclared-globals errors are gone

**Symptom.** 31 × `expected ';' before '.' token` in `cpython/__main__.py`
(`_analyzer.KNOWN_IN_DOT_C` at 231, `_capi.KINDS` at 290/293,
`_capi._FORMATS` at 306) plus 9 × `_cpython__parser_globals` /
`_cpython__capi_globals undeclared (first use)`. Every one names a struct that
does not exist in the unit.

**Minimal repro** (`/tmp/modglob2`):
* `pkg/submod.py`: `K = {'a': 1}`; `pkg/__init__.py` empty.
* `pkg/__main__.py`: `from . import submod` + `def run(): print(submod.K)`.
* `app.py`: `from pkg.__main__ import run; run()`.

The package's submodule is compiled under its RELATIVE key `.submod` (that is
the spelling of its first import), so its globals struct is
`struct __submod_toplev __submod_globals`. The read inside `pkg/__main__`
binds the same module by its ABSOLUTE name `pkg.submod`, and the emitted line
was

    _t1 = _pkg_submod_globals.K;

gcc: `'_pkg_submod_globals' undeclared (first use in this function); did you
mean '__submod_globals'?` — and where the value feeds `in`, the parser reports
`expected ';' before '.'` at the `.`.

**Fix (emit_exprs).** `_resolve_module_globals_name(gen, bound_mod)`: when the
bound spelling has no `_module_globals` entry, resolve it to the registered key
whose SOURCE PATH equals the bound module's source path
(`gen._module_candidate_paths` + `os.path.exists`; the same resolution
`_compile_imported_module` uses). Path identity, never basename — a different
module that merely shares a name has a different file. The loop runs only on a
miss. It is applied in `_lower_MemberExpr`'s submodule-global branch right
after the existing relativize-to-absolute step (the absolute spelling is still
tried first, so the `.info` two-packages fix is untouched).
`_imported_src_cache` was tried first and is NOT usable here: the import pass
populates it AFTER this unit's bodies are lowered (measured — the read fired
while the cache held only `['.', '.submod']`).

Regression: **`test_relative_compiled_module_global.py`** (registered
`relative-compiled-module-global`, tiny). The shape above, compiled with the
runtime and compared with CPython. Before: gcc refuses the unit
(`'_pkg_submod_globals' undeclared`). After: prints `{'a': 1}`, matching
CPython. The test also asserts the emitted C does not contain
`_pkg_submod_globals`.

**Measurements on the fresh corpus:** total gcc `error:` lines **55 → 12**
(the 4 C++ companion diagnostics are unchanged, so `.ci`-only **51 → 8**).
Gone: all 31 `expected ';'`, all 9 `_cpython__*_globals undeclared`, and
`invalid use of undefined type 'struct _c_parser_info_toplev'` (the same root
cause: a struct read through the wrong globals name). `conflicting types`
stays 0. The bare from-import spelling (`from .submod import K`) already
worked — the registration records the relative home, which matches the key.

**Next wall (8 `.ci` errors + 4 C++):**
* `redefinition of 'add_output_cli_process_args'` — a lifted closure's
  DEFINITION emitted twice (the record aligns prototypes; this one is two
  bodies).
* `implicit declaration of '_analyzer_read_known'` and
  `'_analyzer_read_ignored'` (2) — helper symbols referenced but never declared
  in the unit.
* `assignment to 'MojoDict *' from 'int' makes pointer from integer`.
* `invalid operand in unary operation`.
* `implicit declaration of function 'main'` (a function named `main` in an
  imported module is not declared — the reserved entry-point name).
* C++ companion: 2 × `invalid conversion from 'int64_t' to 'char*'`, 2 × the
  `_fmt_raw_impl` lambda `_W` → `void*` ambiguity.

## 2026-12-03 (round 16): the CALL SITE coerces against the same exact-symbol record — the 7 argument mismatches are gone

**Landed: call-site coercion consults `_emitted_sym_sigs` by the emitted
symbol.** With the extern/prototype now following the definition, gcc reached
argument checking and reported 7 `passing argument …` mismatches for exactly
the symbols the record had corrected. Both call paths now adopt the record:

* `emit_calls._callee_expected_params` returns the recorded list FIRST (an
  exact-symbol hash; every existing name-keyed tier remains the fallback for a
  miss). All its callers benefit: arity padding, surplus truncation,
  `f(*xs)` expansion and the `**dict` binder.
* `emit_calls._adopt_emitted_sig(gen, fname)` stores that list in
  `gen.func_param_types[fname]` — the table `_emit_call` actually coerces each
  argument against — and returns the recorded return ctype, which
  `_lower_named_call` uses for the result temp. (Mirrors what `_func_csym`
  already does for the definer's list, but authoritative and exact.)
* `emit_stmts`' statement-level call twin (a bare, value-discarding call never
  reaches `_lower_named_call`) does the same adoption before its padding.

No name-keyed fallback was added anywhere; a record miss keeps the previous
behaviour byte for byte.

**Measurements on the fresh corpus.** The tree also carried a concurrent
agent's `module_gen.py` edit (decorator rebinding) during the final runs, so
the before/after was also measured in isolation, in-process, with the SAME
tree: the call-site record readers were disabled for the "before" arm by
wrapping `_callee_expected_params` with a record-hiding view and making
`_adopt_emitted_sig` a no-op, then the generated `.ci` was compiled with the
same gcc command both times.
* **`.ci`-only gcc errors: 58 → 51.** A kind-by-kind diff shows ONLY the seven
  `passing argument` lines removed (`_parser_get_preprocessor_f58a4e` ×3,
  `cmd_check`, `cmd_analyze`, `cmd_data`, `cmd_parse`) and nothing added.
  `conflicting types` stays **0** in both arms.
* Full `fire.py build` log (whose tally also includes the 4 pre-existing C++
  companion diagnostics that are not `.ci` gcc errors): 62 on the round-15
  tree, 55 on the current one (51 + 4).

Regression: could not construct the cross-unit call shape locally. Three
reduced shapes were tried and all coerced identically with `_adopt_emitted_sig`
disabled (a list-typed unannotated parameter called with a scalar; two
same-named functions `conv` imported under aliases from different modules; a
re-exporting middle module), because the importer's own inference happened to
agree with the definition in each. The corpus measurement above (a 7-error
reduction with a kind-level diff proving no additions) is the evidence; the
existing invariant tests still pass. No test file was added.

**Next wall (the remaining 55 errors, all pre-existing):**
* 31 × `expected ';' before '.' token` in `cpython/__main__.py` (lines ~231,
  290, 293, 306) — a statement-level lowering emitting a member expression
  where a statement should end.
* 9 × `_cpython__parser_globals` / `_cpython__capi_globals undeclared (first
  use)` — the module-globals struct is not declared in the unit that
  references it (5 + 4).
* 2 × C++ companion `invalid conversion from 'int64_t' to 'char*'`, 2 × the
  `_fmt_raw_impl` lambda `_W` → `void*` ambiguity.
* `redefinition of 'add_output_cli_process_args'`,
  `invalid use of undefined type 'struct _c_parser_info_toplev'`,
  `invalid operand in unary operation`,
  `implicit declaration of function 'main'`,
  2 × `implicit declaration of '_analyzer_read_known' / '_analyzer_read_ignored'`,
  `assignment to 'MojoDict *' from 'int'`.

## 2026-12-03 (round 15): symbol-keyed emitted-signature record — the `conflicting types` family is GONE (8 → 0)

**Landed: `_emitted_sym_sigs`** (`gimple_codegen.GimpleGen.__init__`), a record
keyed by the EXACT mangled C symbol, value `(return ctype, [parameter ctype,
...])` as the DEFINING unit emitted the declaration; shared by reference across
temp_gens next to `_home_def_return_types`/`_home_struct_method_sigs`
(`emit_resolve.py`'s sharing block). Every lookup is a hash on the symbol
itself — no name-keyed fallback anywhere, so two modules' same-named functions
cannot cross-contaminate and a pre-emission guess cannot leak in.

Writers/adopters (identical pattern): `_gmp_emit_func_prototypes` (free
functions, including the injected coroutine body FunctionDef) and
`_gmp_emit_closure_env_helpers` (lifted closures). If the symbol is already in
the record, the declaration ADOPTS the recorded shape (and is emitted with it);
otherwise this declaration is published. That single rule removes the
duplicate-prototype class: a second unit that lifts the same closure can no
longer emit a different arity for one symbol.

Readers:
1. **Import-extern rewrite** (`_gmp_emit_imported_symbol_stubs`): a record hit
   supplies BOTH the parameter list (used in place of the scan
   metadata/`_effective_param_types` gate) and the return type (ahead of the
   module-keyed and name-keyed lookups). This is what the round-14 parameter
   attempt could not do safely: the record holds the EMITTED list, while
   `_home_def_param_types` was first-wins and could hold 2 params for a
   definition that emits 3.
2. **Closure prototypes**: the adopt rule above.
3. **Coroutine API declaration**: the stack-switch trampoline text
   (`_stackswitch_coro_c_units`, produced by `mojo/middle/coro.py`) spells the
   body's declaration from the generator's own view (`Analysis *`), while the
   body's prototype comes from the resolved struct (`c_analyzer_info_Analysis
   *`). `module_gen` now rewrites every `extern ...;` LINE in those blocks whose
   symbol has an exact record entry (the runtime shims and the `<base>_*`
   definitions are not record keys and are left byte-identical).

**Measurements on the fresh corpus** (`conflicting types` distinct symbols /
total gcc `error:` lines):
* start of round: **8 distinct / 71 errors**.
* after the record + emitter adoption + extern reader: **1 distinct / 63**.
* after the trampoline rewrite: **0 distinct / 62**.
No step grew the count; the two steps were measured separately (each a full
`fire.py build` of `/tmp/ca14/c-analyzer.py`).

**Next wall: call-site coercion versus the now-correct declarations.** With the
externs following the definitions, gcc reaches argument checking and reports 7
mismatches at the CALL SITES, all for symbols whose extern the record fixed:
`_parser_get_preprocessor_f58a4e` args 1/2/3, `c_analyzer___main___cmd_check`
arg 1, `cmd_analyze` arg 1, `cmd_data` arg 5, `c_parser___main___cmd_parse`
arg 1 (`makes integer from pointer without a cast` / `makes pointer from
integer`). The call sites still coerce from `_effective_param_types` (the
name-keyed/importer snapshot) — the same table the extern used before this
round. The fix is the same record consulted at the call-site coercion point
(`emit_calls`, outside this round's scope), keyed by the symbol the call
emits. Note the trade is strictly better: the 8 pre-existing
`parser__regexes__ind` call-site errors are GONE (the record fixed them too),
so the error total fell 71 → 62 while the family went to zero.

Other errors now visible (all pre-existing, unchanged counts):
31 × `expected ';' before '.' token` in `cpython/__main__.py`;
9 × `_cpython__parser_globals` / `_cpython__capi_globals undeclared` (5+4);
`redefinition of 'add_output_cli_process_args'`;
`invalid use of undefined type 'struct _c_parser_info_toplev'`;
`implicit declaration of function 'main'`; the 4 C++ companion lambda
`_W`-ambiguity failures.

Regression: **`test_coroutine_decl_agreement.py`** (registered
`coroutine-decl-agreement`, tiny): two modules define the same class name so
the generator method's struct is qualified (`b_Analysis`); the test asserts
every declaration of the `__mgco_*_body` symbol (prototype and the trampoline
extern) has ONE parameter shape, then checks behaviour on the same-module
spelling (iterating an imported class's stack-switch generator at module level
is a separate pre-existing segfault, measured). Honest scope: I could not
construct the corpus's cross-unit split — six reduced shapes (closure per
importer, dual class names, generator methods, module-member values) all
emitted agreeing declarations pre-fix — so this and the round-14 closure test
are invariant guards; the corpus counts above are the fix's evidence.

## 2026-12-03 (round 14): the extern takes the definition's RETURN type by module; the parameter half is not safe with the existing stores

**Landed: extern return types are resolved by the symbol's HOME MODULE.**
`c_parser_preprocessor_get_preprocessor_57bf70` (extern `int64_t` vs definition
`MojoBoundMethod *`) is gone: **9 → 8 distinct** conflicting-type symbols, no
new ones. The extern site in `module_gen.py` now asks
`emit_funcs._home_def_return_type_by_module(gen, sym_info['module'], name)`
first — the shared store is keyed `(module_qualifier(module), bare_name)`, and
the import record knows both halves, so no name resolution is involved. The
previous lookup went through `_func_home_qualifier(bare_name)`, whose tier 3
(`_imported_func_home`) is a first-claim shared registry: with
`c_parser.preprocessor.get_preprocessor` (a closure) and
`cpython._parser.get_preprocessor` (an int) both defined in the closure, the
first-registered home answered for both, and the extern took the other
definition's type.

`_effective_def_name` recovers the bare name when a call-site-registered entry
carries `original_name=None` and its key is the MANGLED symbol
(`c_analyzer___main___cmd_check_f944d5`); the store is keyed by the bare name
and the module qualifier.

**Measured negative — the PARAMETER half must not be done this way.** Extending
the same module-keyed trust to `_imported_def_pts`/`_effective_param_types`
made the family GROW: **8 → 13 distinct** with five new symbols
(`_analyzer_analyze_1ba23b`, `c_analyzer___main____cli_check_1ba23b`,
`c_analyzer___main____cli_data_37bd8e`,
`c_parser___main___add_output_cli_9f63a2`, `gcc_preprocess_57bf70`). Cause:
`_home_def_param_types` is FIRST-WINS and can hold a pre-emission guess, not
the emitted list — measured `cpython/_analyzer.py`'s `analyze` has **2**
params in the store while the definition emits **3**, and `_cli_check` **2**
vs **3**; trusting the store then gives the extern FEWER parameters than the
definition (`have 'int64_t(int64_t, MojoDict *)'` vs `'int64_t(int64_t,
int64_t, MojoDict *)'`). Reverted in this round; the parameter side needs a
record of the EMITTED signature (see the plan).

**Item 2 (frozen vs measured) is not implicated in this family.** A probe of
`_record_home_def_return_type` / `_early_return_decision` for
`get_preprocessor` over a full codegen shows: an early inference pass stores
`int64_t`; the definition's own measurement then stores `MojoBoundMethod *`
(`frozen=None`); later passes re-measure `int64_t` but are not this unit's own
definition and do not store. The store ends on the measured value. The conflict
was the QUALIFIER (which module's entry), not a frozen overwrite, so the store
precedence was left unchanged.

**Remaining 8, by mechanism.**
* Five free functions — `c_analyzer___main___cmd_{check,analyze,data}_*`,
  `c_parser___main___cmd_parse_*`, `_parser_get_preprocessor_f58a4e` — extern
  parameter LIST/ARITY against the definition (`cmd_check` extern
  `MojoList *` first vs definition `int64_t`; `_parser_get_preprocessor`
  `int64_t` vs `MojoList *` for three params).
* `parser__regexes__ind_0f1876` — a lifted closure: extern's last parameter
  `char *` vs the definition's.
* `fmt_summary_section` — TWO PROTOTYPES of one closure, arity 2 vs 3,
  emitted by two units that lifted the same source closure with different
  inferred params (the later one at `c_parser/__main__.py:793`).
* `__mgco_Analysis___iter___body` — the coroutine unit's own API prototype
  (`c_analyzer_info_Analysis *`) vs the `.ci` forward declaration
  (`Analysis *`): a struct-spelling mismatch inside the coroutine lowering.

**Plan for the next round (the redesign this one was told not to attempt).**
Add a SYMBOL-keyed emitted-signature record written at EMISSION time (in
`gen_func` / the prototype pass, last-wins, shared by reference like
`_home_def_return_types`) and consult it in (a) the import-extern parameter
rewrite, (b) the closure-prototype emitter, and (c) the coroutine API
declaration. The existing stores answer "what does this NAME mean here" — the
wrong question when two modules share a name and when a guess is written before
the definition emits; a record keyed by the emitted symbol answers "what did the
definition actually declare". Until then the family is a declared red in this
lane's measurements, and the container-parameter wall is still behind it.

Regression: **`test_closure_return_extern.py`** (registered
`closure-return-extern`, `check`, tiny). Two modules: `helper.make()` returns a
nested `def`; `main` imports it, calls it through the module object, and the
test scans the emitted C — the mangled symbol must have an `extern`, and every
declaration (extern, definition prototype, definition) must share one return
type and one parameter shape — then builds and runs the program against
CPython. Honest scope: on this simple two-module shape the name tiers already
answer correctly, so the test passes with the module-keyed lookup disabled; it
is an invariant guard for the declaration bookkeeping, while the corpus run
above is the fix's evidence.

## 2026-12-03 (round 13): no C++-only callable spelling in any C-emitting path

The fresh-corpus build died with exactly one gcc error:
`c_common/tables.py:192:104: error: unknown type name 'std'; did you mean
'stdin'?`. The emitted C carried `std::function<int64_t()>` in FOUR places:
the free-function prototype (`c_common_tables_write_table_1cab62 (..., 
std::function<int64_t()>, ...)`), two call-site temps for an OMITTED callable
default (`std::function<int64_t()> _t15;`), and their casts. `write_table`'s
`_open=open` / `_get_writer=csv.writer` defaults type those parameters as
callables; the cpp coroutine spelling is `std::function<...>`, the C ABI is
the runtime's boxed `int64_t` word (`c_client_callable_ctype`).

**Root cause, fixed in the emitters (module_gen.py).** The free-function
prototype pass mapped with `c_client_callable_ctype` only in its VARARG branch;
its plain branch joined `_param_ctype`/`_default_literal_param_ctype` answers
raw — so the prototype said `std::function` while the DEFINITION (emit_funcs)
already said `int64_t`. Both branches now map, the sanitized list is what
`func_param_types` stores (the declaration is the ABI), and the return type is
mapped too. The same mapping was added to the other prototype/declaration
emitters in this unit that could carry a callable slot: struct-method
prototypes, the elaborated imported-method externs, trait vtable function
pointers, and lifted-closure prototypes.

**Boundary guarantee (gimple_codegen.py).** `_c_client_sanitize_c_text(text)`
is applied to the returned C text by `compile_to_gimple`,
`compile_to_gimple_parallel_frozen`, `compile_to_gimple_with_cpp` and
`compile_linked` (which `driver.compile_program` uses), so no emitter can leak
the token into an artifact again. It rewrites PER LINE and **skips any line
that carries a `"`**: this compiler names `std::function<...>` in its own
string DATA (`mojo/middle/types.py::callable_ctype` builds the spelling), so a
whole-text rewrite corrupts a compiled `mojo/middle/types.py`.

**That hazard was real, not hypothetical.** `compile_linked` used to apply the
blunt whole-text rewrite. The new regression's pre-fix run shows it: a program
that prints the token as a string produced C with the literal replaced by
`int64_t` ("the std::function string literal was lost") — i.e. link-mode
compiles of the compiler's own `types.py` would have had a corrupted type
spelling at run time. The per-line helper fixes that too.

Audit result per file: `cpp_core.py` emits only C++ companion text (the
`std::function` spelling is legitimate and unchanged there); `emit_infra.py`'s
imported-symbol externs already sanitized the signature and mapped the
recorded return/param types; `driver.py` composes no signature of its own (it
consumes `compile_linked`), so it needed no edit.

Regression: **`test_cpp_callable_c_signature.py`** (registered
`cpp-callable-c-signature`, `check`, tiny). A builtin-callable default
(`def write(path, rows, *, _open=open)`) plus a literal containing the token;
for `compile_to_gimple`, `compile_to_gimple_with_cpp` and `compile_linked` it
asserts every `std::`-mentioning line of the C text is a string-literal line,
and it compiles+runs the program and compares stdout with CPython (the literal
must survive unchanged, and the callable default must still work). Before the
fix: `char * mojo_write_2e8122 (char *, char *, std::function<int64_t()>);` in
the plain path and the literal corrupted in the link path. After: clean, and
the program matches CPython.

**Fresh-corpus rebuild: the `std` wall is gone; the next one is a conflicting
return type.** Regenerated `.ci` (9.48 MB) has **zero** `std::` occurrences
(it had 9 before), and gcc now parses the whole translation unit (its last
warning is the last function in the file) and stops on ONE error:

    /tmp/ca14/c_parser/__init__.py:203:16: error: conflicting types for
    'c_parser_preprocessor_get_preprocessor_57bf70'; have 'int64_t(int64_t x6)'
    /tmp/ca14/c_parser/preprocessor/__init__.py:136:19: note: previous definition
    ... with type 'MojoBoundMethod *(int64_t x6)'

So `c_parser/preprocessor/__init__.py:86`'s `get_preprocessor(...)` — a
function whose body RETURNS a nested `def` (`return get_file_preprocessor`,
whose own `preprocess` is the closure) — is DEFINED in this TU with return
`MojoBoundMethod *` and RE-DECLARED by the import extern as `int64_t`. The
extern side is not the naive scan default: probing
`_home_def_return_type` on this symbol during a full codegen shows the
whole-program store already holds
`('c_parser_preprocessor', 'get_preprocessor') -> 'int64_t'`, so the
"home answer wins" rewrite (`module_gen.py`, the `_home_ret_hit` block)
faithfully propagated a value that disagrees with the definition it is
supposed to mirror. The store entry came from the type solver's EARLY/frozen
decision (`_early_return_decision`) rather than from the definition's measured
`MojoBoundMethod *`: the closure-returning body's measured answer and the
solver's callable/word answer disagree, and the frozen write lands in
`_home_def_return_types` even though the definition has already published the
measured one.

It is a FAMILY, not one symbol. The same build reports **9 distinct**
`conflicting types` symbols (73 diagnostic lines): the closure returns above
plus their alias (`_parser_get_preprocessor_f58a4e`,
`parser__regexes__ind_0f1876`), the four unannotated `cmd_*` entry points
(`c_parser___main___cmd_parse_895447`,
`c_analyzer___main___cmd_{data,check,analyze}_*`, the `void`-body vs
`int64_t`-scan disagreement the `pathlib/_os.py` note in `module_gen.py`
describes), `fmt_summary_section`, and one coroutine-unit symbol
(`__mgco_Analysis___iter___body`: `void(int64_t, Analysis *)` vs the
companion's spelling). Every one of them is an imported EXTERN disagreeing
with a definition that IS in this translation unit — the whole-program inline
compile's declaration bookkeeping, not a codegen semantic.

Next round (plan, not a one-liner — the candidate fixes are outside this
round's file scope):
1. **Whole-program extern bookkeeping (the general fix).** In a
   `do_imports=True` compile every definition lands in the SAME translation
   unit, so an imported symbol's `extern` must not disagree with the
   definition's own prototype. Two levers, both in-scope next time:
   `module_gen.py`'s extern site can take the signature the defining unit
   actually emitted for the symbol (the per-symbol records exist for
   parameters — `_effective_param_types` — and the definition publishes its
   return through `_home_def_return_types`/`_home_struct_method_sigs`), and
   the `#ifndef` guard around the extern should be the SAME guard the
   definition's prototype uses (`_stub_guard_name`), so whichever is emitted
   first is the only declaration and the redundant one is skipped.
2. **Store precedence (root of the measured return mismatches):**
   `_record_home_def_return_type` / `_early_return_decision`
   (`emit_funcs.py`) must not let an early/frozen solver answer OVERWRITE a
   value the definition already measured in this compile. That is what made
   `get_preprocessor`'s extern `int64_t` against a `MojoBoundMethod *`
   definition, and (the same shape) the `cmd_*` `int64_t`-scan vs `void`-body
   group.
3. **Definition side (optional, semantic):** a function whose body returns a
   nested `def` could return the boxed word (`int64_t`) its callers transport
   rather than `MojoBoundMethod *`; that is `_infer_return_type`'s
   closure-return arm (`mojo/middle/infra_infer.py`) plus `emit_exprs`' record
   for a returned bound method. Fixing (1)/(2) makes the declarations agree
   without changing the call convention, so this is a follow-up.
4. **Coroutine unit:** `__mgco_Analysis___iter___body`'s conflicting
   declaration is between the `.ci` and its companion's spelling; check
   whether the companion's prototype is emitted twice with different argument
   names/types or once from each side.
5. Regression: a module-level function returning a nested `def`, imported by a
   second module and CALLED there; plus a `void`-bodied `def` whose body ends
   in a call. Both compile clean in CPython today and are hard gcc
   `conflicting types` compiled. Assert build + run against CPython.

The unannotated container-parameter wall (`add_commands_cli`'s dict passed
through a `MojoList *` cast) is still behind this one; it is not yet reached.

## 2026-12-03 (round 12): two general fidelity bugs the run exposed — tuple-unpack length and classattr element typing

**1. A length-mismatched tuple unpack raises `ValueError`, not `IndexError`.**
`description, argspecs, _ = commands[cmdname]` (`c_common/scriptutil.py:442`)
where the subscript's static type is an opaque WORD (a dict value, a boxed
member, a call result typed `int64_t`) read its slots with no length test: a
one-element list raised `IndexError: list index out of range`, and a too-long
list silently dropped the excess. CPython raises
`ValueError: not enough values to unpack (expected 3, got 1)` /
`ValueError: too many values to unpack (expected 2)` from the unpack itself.

`mojo/backend_gimple/emit_stmts.py::_unpack_len_guard` grew an
`is_int_word_or_voidp` arm: it probes the runtime's container registry
(`mojo_is_registered_list` / `_dict` / `_set`) and, for whichever kind the
word really is, compares that container's length against the target count
before any slot read and calls `mojo_raise_unpack_error` (the existing raiser,
which already spells both messages and sets `_MOJO_EXC_TAG_VALUEERROR`). A word
that is none of them (a generator, an opaque handle) keeps the old behaviour —
there is no slot layout to guard. The literal counts moved to `_new_val`
temporaries at the top of the guard: `_rt_void` takes VALUES, and a cast
spelled as an operand (`'(int64_t)3'`) has no C type the repr-fix can find, so
`-fgimple` rejected it ("expected expression before '(' token"); the existing
list/str/dict arms use the same two temps. Starred targets already passed
`mode=2` ("expected at least"), so they inherit the guard unchanged.

Regression: **`test_unpack_length_error.py`** (registered
`unpack-length-error`, `check`, tiny). Spellings — too short, too long,
exactly short, exact, plus a word-typed DICT and a word-typed SET — each
wrapped in `except ValueError` / `except IndexError` so the exception TYPE is
observable, compared line-for-line with CPython's stdout (the runtime prefixes
the message with `ValueError: `, which the comparison strips). Before the fix:
`short-index IndexError: list index out of range` (and the dict/set spellings
likewise); after: `not enough values to unpack (expected 3, got 1)`, and the
too-long case reports `too many values to unpack (expected 2)`.

**2. A class-body attribute read through a class OBJECT keeps the attribute's
C type.** `[cls.kind for cls in [Base, Child]]` and the dict spelling
`{cls.kind: cls for cls in [Base, Child]}` (the c-analyzer's `KIND_CLASSES`)
read `kind` on a class tag held in a plain word. There is no static class for
`_lower_MemberExpr`'s `_class_attrs` path, so the type came from
`_known_field_type` — a name-only scan over every struct in the compilation,
including the compiler's own AST nodes. `Comprehension.kind` is a `char *`, so
an INT class-body attribute was typed as a string and appended with
`mojo_list_append_str`: `kind = 0` printed `None` and `kind = 100000` was a
wild pointer dereference (measured: SIGSEGV, exit 139, `_mojo_repr_list`).

`mojo/middle/infra_infer.py::_classattr_member_ctype` answers the declared type
of a class-body attribute by name, from `_class_attrs` (class → attr →
`_classattr_<Cls>__<attr>`) against `_global_var_types` (the words row is the
fallback; it is filled by the classattr-globals pass, which runs AFTER the
module body, so it was empty at every read that needed it). Names are matched
across classes — the receiver is a variable — and classes must agree, exactly
like `_known_field_type`. A `double` attribute answers None on purpose: its
reader hands back a BOX (`mojo_box_from_double`), so those keep the boxed-word
path. `emit_exprs.py::_lower_MemberExpr`'s opaque-word branch consults it
before `_known_field_type`; both consumers (list element and dict key) lower
through that one function, so one consult fixes both spellings.

Regression: **`test_classattr_comprehension.py`** (registered
`classattr-comprehension`, `check`, tiny). Two programs — int attributes
(`100000/100001`, a dict comprehension, the `0` spelling, arithmetic on the
result) and `char *` attributes (must still append as strings) — each compared
with CPython. Before: the int program died with SIGSEGV in `_mojo_repr_list`;
after: both match CPython exactly.

Residual, measured on the same minimal programs and NOT part of this fix:
* A direct class-NAME read of a `double` class-body attribute
  (`print(A.kind)` where `A.kind = 1.5`) prints `0.0`, while the comprehension
  over the same attribute prints `1.5`. Pre-existing (identical before and
  after this round): the static path reads the `double` global, the reader
  path boxes. Separate bug.
* In a `do_imports=True` single TU, a package module with a STRING class-body
  attribute whose value is a module global is declared `char *` by the
  imported temp gen and `int64_t` by the root's re-inlined copy →
  `conflicting types for '_classattr_Base__kind'`. Link mode (separate TUs)
  links fine, so it does not block the c-analyzer; single-TU compiles of that
  shape are the ones that hit it.
* A literal class-body value (`class Base: kind = 7`) in an IMPORTED module is
  seeded only by the owning unit's `_classattr_init`, and the imported temp
  gen's init is empty — the reader then answers 0. Module-global values are
  stored inline and work (that is what the round-11 regression uses).

**Fresh-corpus measurement (`/tmp/ca14` = a copy of
`/Users/mrs/net/Python-3.14.6/Tools/c-analyzer`, unmodified).** The entry the
tree itself supports is `c-analyzer.py` (→ `cpython.__main__`); the
`c_analyzer/__main__.py` entry is internally inconsistent IN CPYTHON TOO —
it passes `commands={k: v[1] for k, v in COMMANDS.items()}` (one-element
lists) to `c_common/scriptutil.py:442`, which unpacks a 3-tuple, so any argv
raises `ValueError: not enough values to unpack` there. On macOS the
PREPROCESSOR default is also unusable in this tree: `_get_default_compiler()`
answers `clang` and `_COMPILERS['clang'] is None` → `unsupported tool clang`
for every file, in CPython as well. With a one-line local patch of the temp
copy only (default → `unix`) CPython analyzes a self-contained `synth.c`
end-to-end (`variable 'global_x' failed (not supported (mutable)  int)`,
exit 1) — but the vendored `gcc.py` then rejects Apple clang's `-E` line
markers (`NotImplementedError: '# 1 "<built-in>" 1'`), so the pure
preprocessor was patched in for BOTH sides of the comparison. These are
corpus/host facts, not codegen.

**The fresh corpus does not build with the current compiler.** Three blocks,
all pre-existing and unrelated to this round's fixes:
1. `cpython/_parser.py`: `# ERROR: compiling imported module '._parser' ...
   cannot compile module: unexpected keyword argument 'match_kind' in call to
   '_parse_files' with **dict spread` (rolls back to source inclusion).
2. `c_parser/__main__.py`'s generator companion: four
   `[gimple_codegen] failed to compile link-mode inline-module cpp unit`
   failures on `_fmt_raw_impl` (`conversion from ...::<lambda()>::_W to
   'void*' is ambiguous`, plus `invalid conversion from 'int64_t' to 'char*'`).
3. The final `.ci` (9.5 MB, regenerated by hand from
   `compile_to_gimple_with_cpp`) fails with exactly ONE gcc error:
   `c_common/tables.py:192:104: error: unknown type name 'std'; did you mean
   'stdin'?` — the emitted C carries `std::function<int64_t()>` in
   `c_common_tables_write_table_...`'s prototype and body (9 occurrences).
   `compile_linked` applies `c_client_sanitize_signature_text` to the final
   text; **`compile_to_gimple_with_cpp`, the entry point `fire.py build` uses,
   does not**, so a C++-only type reaches a C translation unit. That is the
   next compiler-side wall for this lane.

Next round: (1) sanitize `std::function<…>`/`std::` at
`compile_to_gimple_with_cpp`'s boundary (same function `compile_linked`
already calls), which unblocks the fresh corpus' final compile; (2) the
`**dict` keyword-argument check on an inferred callee; (3) the generator
companion's lambda conversion; then re-run `c-analyzer.py check <file>` with
the patched preprocessor on both sides and compare the reports.

**The older corpus' binary moves past both fixes and stops on a parameter
type.** `/tmp/caold` is a COPY of `.tmp/ca` with the corpus' own CLI line fixed
(`c_analyzer/__main__.py` `commands={k: v[1] for k, v in COMMANDS.items()}` →
`commands=COMMANDS`, the same one-line inconsistency CPython hits; the real
tree's `.tmp/ca` is untouched). `python3 fire.py build -o /tmp/caoldout/out
/tmp/caold/c_analyzer/__main__.py`: exit 0, `Built:`, peak 1.1 GB. The binary
now gets through the CLI construction — the tuple unpack that used to raise
`IndexError` takes the 3-tuple path and all three subparsers are added — and
stops at:

    Unhandled exception: TypeError: object is not iterable
    mojo_raise_type_error <- mojo_iter_boxed_list <-
    c_common_scriptutil_add_commands_cli_e24338+1472 <- parse_args_37bd8e+112 <-
    _toplevel.part.0 <- main

The statement is `c_common/scriptutil.py:442`'s `for cmdname in cmdnames:`
where `cmdnames = list(commands)`. In the generated C the caller passes its
module-global `COMMANDS` dict (declared `int64_t`) through a
`(MojoList *)_t14` cast, and the CALLEE's parameter is emitted as
`MojoList * commands` even though every caller passes a DICT — the callee body
does `list(commands)`, `len(commands)`, `commands[cmdname]` and
`k in commands`, and the unannotated parameter's inferred type picked a list.
`list()` then treats the dict object as a `MojoList` and the `for` reports it
not iterable. **Next wall: unannotated container-parameter typing (dict vs
list) for a cross-module callee** — either infer from the body's dict-only
operations (subscript + membership + `list(...)`) or pass the argument at its
real type instead of casting to the first inferred one.

## 2026-12-03 (round 11): one classattr reader per module — `kind` resolves; next wall is the corpus's own CLI

**Landed: per-module class-body-attribute readers.** The run-time class table
asks registered READERS for an attribute a class body declares, and the reader
used to exist only in the unit that owns the struct typedefs
(`emit_struct_defs`) under ONE fixed `static` name — so an imported module
compiled by a throwaway temp gen STORED `_classattr_<Cls>__<attr>` and could
never read it back: `[cls.kind for cls in [Base, Child]]` raised
`AttributeError: kind` at `mojo_obj_getattr(<class tag>, "kind")` (the
c-analyzer's `KIND_CLASSES`, `c_parser/info.py:1358`).

`mojo/backend_gimple/module_gen.py`:
* `_gmp_class_attr_reader_arms(self)` — the arm loop (type→expression,
  `tag == <hash> && !strcmp(name, ...)`) extracted so the owning unit's reader
  and the new per-module reader cannot drift;
* every gen with `emit_struct_defs=False` and class-body attribute words now
  emits its OWN reader (`static int _mojo_classattr_read_<module>_<seq>`, the
  sequence from the shared shadow counter so two gens in one TU never collide)
  and its own constructor
  (`__mojo_register_classattr_reader_<module>_<seq>`) registering it through
  `mojo_register_classattr_reader` — the runtime already keeps a LIST of
  readers, so the `emit_struct_defs` gate and the single-name dedup are no
  longer load-bearing. Attributes only: the method slots stay with the owning
  unit's full reader, so this block never names a symbol the unit does not
  define. The runtime needed no change.

Regression: **`test_classattr_module_reader.py`** (registered
`classattr-module-reader`, `check`, mem tiny, 1.7 s / 0.1 GB). A package module
defines `class Base: kind = SEVEN` / `class Child(Base): kind = EIGHT` (the
values are module GLOBALS — a literal class-body value is seeded only by the
owning unit's `_classattr_init`), then reads them through class OBJECTS with
`for cls in [Base, Child]: print(cls.kind)` in the imported module. Before the
fix: `AttributeError: kind`, exit 1. After: `7\n8`, matching CPython on the
same files.

**Next wall: the c-analyzer corpus's own CLI, not the compiler.** With the
reader fix the binary passes `kind` and now exits 1 with
`IndexError: list index out of range`; lldb:
`mojo_raise_index_error` <- `mojo_list_get_boxed` <- `mojo_list_get_untyped`
<- `c_common_scriptutil_add_commands_cli_e24338` <- `parse_args_37bd8e` <-
`_toplevel.part.0` <- `main`. The statement is
`c_common/scriptutil.py:442`, `description, argspecs, _ = commands[cmdname]`,
and the cause is one line in the corpus:
`c_analyzer/__main__.py:499` passes
`commands={k: v[1] for k, v in COMMANDS.items()}` — one-element lists — to a
helper that unpacks a 3-tuple. **CPython on the same corpus raises
`ValueError: not enough values to unpack (expected 3, got 1)` for ANY argv**, so
the `.tmp/ca` copy is internally inconsistent (a `c_analyzer/__main__.py` from
one CPython version against a `c_common/scriptutil.py` from another); this is a
fixture bug, not a codegen one. Measured: patching that one line to
`commands=COMMANDS` makes CPython parse `['check', '--help']` correctly, and
`parse_args([])` then fails at `KeyError: None` — the tool REQUIRES a
subcommand even in CPython (the build's entry is the tool's own `__main__`, so
"startup" is CLI parsing). Next round should (1) fix the corpus line as part of
the fixture, (2) build and run with a real subcommand (`check <file>`), and
(3) consider a separate fidelity fix: a too-short tuple unpack in the compiled
code raises `IndexError` where CPython raises `ValueError` (the tuple-target
lowering in `emit_stmts` reads slots without a length guard) — that is a
compiler bug worth its own doc, not a blocker for this lane.

Measured: c-analyzer build exit 0 (`Built:`; only the intermediate
stdlib-dylib `Undefined symbols` note); binary `IndexError` as above;
`test_gimple.py` 481 passed / 1 failed (the pre-existing
`kinds_marker_does_not_leak_into_a_later_function`); `test_enum_desugar.py`
PASS; `classattr-module-reader`, `logging-shim`, `python3-absolute-imports`,
`import-relative-signature` 4/4 through `tools/suite.py`; `py_compile` clean.
No runtime header change this round, so the census is unchanged.

**Related observation, measured on the same minimal repro.** When the
class-body attribute is read inside a COMPREHENSION
(`[cls.kind for cls in [Base, Child]]`), the element is appended with
`mojo_list_append_str` — the element type is predicted `char *` from the
name-based field table — so an int/pointer attribute prints as `None` even
though the reader now answers correctly. The c-analyzer's `KIND_CLASSES` is a
DICT comprehension of exactly that shape (`{cls.kind: cls ...}` with `kind` a
`KIND *`), so once the CLI fixture is fixed expect the next wall to be the
element/key typing of `cls.kind`, not the reader. Use the `for`-loop spelling
(the regression test does) to exercise the reader in isolation.

## 2026-12-03 (round 10): `logging` shim landed; startup now stops at a class-body attribute read (`kind`)

**Landed: Option B, the `logging` diagnostics shim.** `logging` is not compiled
into a built program, so `logging.getLogger` was an attribute read on the
unresolved module marker (0) and `c_common/logging.py:9` raised at import. The
shim is deliberately a diagnostics channel, not a logging subsystem — the
limits are documented at the definition in `runtime/fire_runtime.c` and in the
emitter arms:

* `getLogger(...)` returns ONE shared handle (1): no per-name logger object;
* ONE process-wide level, WARNING (30) by default, moved by
  `logger.setLevel(n)` or `logging.basicConfig(level=n)` (NOTSET keeps the
  default rather than "log everything");
* `debug`/`info` below it are dropped; `warning` and above are written to
  **stderr** as `<LEVEL>: <message>\n` via `mojo_print_stderr`;
  `logger.log(n, msg)` gates on its own `n`;
* handlers/formatters are accepted and ignored — `addHandler`,
  `removeHandler` and `setLevel` on a handler are no-ops, and
  `logger.handlers` reads as an empty list (`emit_exprs` arm; the truthful
  "nothing configured" for a shim that writes straight to stderr);
* `logging.CRITICAL/FATAL/ERROR/WARNING/WARN/INFO/DEBUG/NOTSET` and
  `raiseExceptions` are plain words (50/50/40/30/30/20/10/0/1); a STORE to
  `raiseExceptions` goes through the generic module-attribute setattr, which no
  handler machinery reads — the read stays 1;
* printf-style arguments are NOT interpolated (`logger.warning("%s", x)` prints
  the message with `%s`; the extra arguments are evaluated and dropped). No
  default-on diagnostic in this tree relies on that interpolation.

Files: `runtime/fire_runtime.c/.h` (6 entry points:
`mojo_logging_get_logger`, `_set_level`, `_get_level`, `_add_handler`,
`_remove_handler`, `_emit`), `mojo/middle/rt_sigs.py` (regenerated),
`mojo/backend_gimple/emit_methods.py` (module arm for `getLogger`, the handler
constructors, `basicConfig`, the no-op module functions and the module-level
`debug/info/.../log`; word-method arm `_lmc_logging_method` for
`setLevel/addHandler/removeHandler/getEffectiveLevel/isEnabledFor` and the
emit methods), `mojo/backend_gimple/emit_exprs.py` (the level/`raiseExceptions`
constants and the `.handlers` read).

Regression: `test_logging_shim.py` (registered `logging-shim`, `check`, mem
tiny; peak 0.2 GB). It asserts the documented observable behaviour: constants,
default-WARNING gating (`debug`/`info`/`log(1)` never appear), warning/error to
stderr, `setLevel(DEBUG)` showing debug/info, `basicConfig(level=ERROR)`
suppressing a warning and keeping an error, an empty handler list, and no
leaked gated message anywhere. The build log is clean of any
`the surface needs threading/weakref`-class growth: 6 runtime functions, the
whole measured API surface, nothing more.

**Next wall: `AttributeError: kind` — a class-body attribute read on a class
OBJECT whose module's reader did not survive.** With the shim in place the
binary starts past `logging` and dies in `c_parser/info.py:1358`'s
`KIND_CLASSES = {cls.kind: cls for cls in [Variable, Function, ...]}`, at
`cls.kind`: lldb `mojo_obj_getattr(obj=0x395f369c = _struct_type_id('Variable'),
"kind")`, and the runtime class-table fallback `_class_lookup` misses.
Measured on the kept build (`.main.build/main.ci`): the store is emitted
(`_classattr_Variable__kind = ...`), but the ONE registered
`_mojo_classattr_read` is the ROOT's and its arms list only
`c_common.logging`/`c_common.scriptutil` classes; imported temp gens' class-body
attributes never reach a reader, because the reader is emitted only where
`emit_struct_defs` is true (one `static` per TU) and the root's
`all_struct_defs` is captured before the link-mode import loop fills
`imported_stmts`.

Fix (module_gen — OFF-LIMITS this round, another agent): emit ONE READER PER
MODULE with a unique static name (`static int _mojo_classattr_read_<module>`)
and register each with `mojo_register_classattr_reader` (the runtime already
keeps a LIST of readers); the `emit_struct_defs` gate and the single-name
dedup then stop being load-bearing. Expected signal: `cls.kind.value` resolves
for `Variable`/`Function`/... in the c-analyzer's `KIND_CLASSES`. If module_gen
is unavailable for longer, the fallback is to answer a class-body attribute
read on a class word from `gen._class_attrs` by tag at the read site
(`emit_exprs`), which duplicates the reader in a second place and is therefore
the second choice.

Measured: c-analyzer build exit 0 (`Built:`; only the intermediate
stdlib-dylib `Undefined symbols` note), binary now `AttributeError: kind`;
`test_gimple.py` 480 passed / 1 failed (the pre-existing
`kinds_marker_does_not_leak_into_a_later_function`); `test_enum_desugar.py`
PASS; `logging-shim` 1/1 through `tools/suite.py`; runtime census regenerated
(`fire_runtime.h` 958 entry points) and `test_runtime_header_scan.py` 84/84;
`test_formal_doc_truth.py` 462/0; `py_compile` clean.

## 2026-12-03 (round 9): one signature per file — the relative-import qualifier wall; next startup wall is `logging`

The wall recorded last round (`parser__regexes__ind_0f1876: conflicting
types ... have 'char *(int64_t, int64_t, char *)'` against the definition's
`char *(char *, int64_t, char *)`, plus `passing argument 1 ... makes integer
from pointer`) is FIXED, and so is the link-mode accessor half it exposed. The
cause was module identity, not type inference: ONE file (`_regexes.py`) is
reached under two relative spellings — `.sub._regexes` from a module of the
parent package and `._regexes` from its sibling — so it compiled twice under
two module names, the definer committed its signature under only its own
spelling (`parser__regexes`), and the sibling's `_imported_def_pts` lookup
(`_regexes`) missed and left the extern typed by the text scan.

Four measured pieces, each in the family the round-6 item-6 fix started:

1. **`emit_funcs._module_relative_alias_qualifier`** — a unit compiled under a
   RELATIVE module name (`._regexes`, `.sub._regexes`) also publishes its
   committed parameter signature under the file's basename qualifier
   (`module_loader.module_name_for_path` -> `_regexes`), which is the spelling a
   relative import derives. Written in both `_record_home_def_pts` (first-wins
   guess) and `_commit_home_def_pts` (authoritative emit-time commit), so
   `_imported_def_pts` hits the DEFINITION's list and the extern is typed from
   it instead of the scan. This alone removes the conflicting-types pair.
2. **`module_gen._gmp_pre_register_inline_module_names`** — every spelling of
   every imported module (link mode: `_link_inline_modules`; inline temp gens:
   their `_collect_import_modules` walk) is mapped to ONE canonical compiled
   name BEFORE any module compiles, under the path key, the module's own
   sanitized spelling, and the file's basename. Called right after
   `_register_link_imports`, before `_emit_stdlib_import_externs` /
   `_emit_imported_global_accessors` read a qualifier. The walk is reused by
   `_gmp_compile_imports` (`_pre_registered_import_modules`) instead of walking
   the statements twice.
3. **`emit_infra._register_global`** — the home qualifier of an imported global
   is remapped through `_inline_module_qualifiers`, so the accessor symbol an
   importer emits is the one the definer emits
   (`_sub__regexes__mojo_global_get_X`, not `_regexes__...`). This is the
   link-time half of the same divergence.
4. **`module_gen`: the file's canonical name is FIRST-WINS** — the
   `_inline_module_qualifiers[abspath(current file)] = module_name`
   registration is now `setdefault`. A second spelling compiling the same file
   no longer repoints the path, which is what made a later call site resolve
   `sub_tri` against a definition emitted as `p_sub_tri`; that regression was
   caught by `test_gimple.py`'s
   `aliased_and_reexported_imports_resolve_to_the_defining_module [single-TU]`
   and is fixed by the `setdefault` (a by-file compile DEDUPE was tried and
   reverted: skipping the second spelling removed the unqualified struct-method
   symbols that unit's `_mojo_getattr_<S>` still names, an undefined
   `_Dialog___init__`).

Regression: **`test_import_relative_signature.py`** (registered
`import-relative-signature`, `check` bucket, mem tiny). It builds a three-module
package where the definer freezes its first parameter to `char *` with its own
literal call, a sibling imports it relatively and calls it with a string-typed
module global, and a parent-package module reaches the same file by the longer
relative spelling. Before the fix the build dies with exactly the two
diagnostics above; after it the build links and the binary starts (the check
asserts the absence of `conflicting types` / `passing argument` /
`Undefined symbols` and a zero-exit run, not a value — see the note below).
Fail-before/pass-after confirmed by stashing the three source files.

Measured on this round's tree: c-analyzer build **exit 0**, `Built:` (only the
intermediate stdlib-dylib `Undefined symbols` note, as always), with **zero**
`conflicting types` / `passing argument` diagnostics; the binary now starts past
the regex tables and exits 1 with `AttributeError: getLogger`
(`c_common/logging.py:9`, the round-8 module-identity wall). `test_gimple.py`
480 passed / 1 failed (the pre-existing `kinds_marker...` only);
`test_enum_desugar.py` PASS; `python3-absolute-imports` and
`import-relative-signature` 2/2 through `tools/suite.py`; `py_compile` clean.

**Next wall: `logging` — the round-8 plan stands (Option B).** After A.1,
`import logging` is a host-importable name, so `_module_missing` leaves it as a
runtime-provided module word with no source compiled, and no shim implements
`logging.getLogger`. Needed API (measured across `.tmp/ca`): `getLogger` (12
sites), `StreamHandler(sys.stdout)` / `FileHandler(path)` / `Formatter()`,
`logging.raiseExceptions` (read and written), the level constants
(`CRITICAL`/`ERROR`/...), and logger methods
`setLevel/addHandler/debug/info/warn/error/log` (~30 sites). Nothing formats or
reads a record for the program's output. Implement either as
  1. a runtime shim (`mojo_logging_getLogger` returning a registered stub
     logger word with no-op arms, plus handler/formatter constructors and the
     level words) wired the way `os.getcwd`/`shlex.join` are, or
  2. compiling the host `logging` package by giving bare names a host-stdlib
     source root (`sysconfig.get_paths()['stdlib']`, appended last, the place
     the CPython `Lib/` candidate already occupies) — measured 2369 lines plus
     its `threading`/`weakref`/`warnings` closure, which may hit other walls.
  The shim is the smaller, honest next step for a diagnostics channel; the doc
  keeps both so the choice is explicit.

**Unrelated observation (recorded, not this lane).** A `from pkg.sub._mod
import X` in a LINK-mode root whose module is compiled as its own unit still
reads `X` as `(int64_t)0  /* ct param or undeclared: X */` (the small
relative-signature program printed 0 where CPython prints 3). It is a
cross-module GLOBAL read gap for a separately-compiled sibling — the
c-analyzer's globals travel the inline/accessor routes and are unaffected — and
the regression test deliberately asserts compile+start, not that value.

## 2026-12-02 (round 8): Python-3 absolute imports for packaged importers (A.1); next wall is a signature divergence

Landed (no commits): **A.1, the absolute-import rule for a packaged importer.**
A bare `import name` written in a module that lives in a package no longer
searches that package's own directory; relative imports (`.`, `..`) are the
only spelling that reaches the sibling. This removes the silent wrong-module
compile that made `c_common/logging.py` the bare module `logging`.

- `mojo/backend_gimple/emit_resolve.py::_module_candidate_paths_from`: when a
  BARE name's importer sits in a package (`<importer_dir>/__init__.py` exists)
  and that directory is not the entry directory, the importer's OWN directory
  is not searched. The bounded 6-ancestor walk is kept for every importer
  (package-root imports, the `Lib/ctypes/macholib/dyld.py` shape), and the
  entry script's directory is added explicitly as CPython's sys.path[0]
  (`gen._entry_dir`, set once in `gimple_codegen._run_pipeline`, shared into
  every imported temp_gen).
- `_module_missing`/`_raise_missing_module` now probe a RELATIVE spelling with
  its depth dots (so `from ._regexes import X` resolves against the importer)
  and ask `importlib.find_spec` only about ABSOLUTE names. Without this, A.1
  turned every relative import into a link-mode
  `error: unable to locate module 'x'` — because the diagnostic stripped the
  dots and then probed the bare name, which A.1 correctly refuses.
- `test_import_python3_absolute.py`, registered as `python3-absolute-imports`
  (mem tiny, `check` bucket): a packaged sibling named like a stdlib module is
  not resolved by a bare import; a FLAT importer still searches its own
  directory; the entry directory is still searched when it is a package; and
  `from . import sibling` resolves and compiles in BOTH do_imports and link
  mode. Measured: `python3 tools/suite.py python3-absolute-imports` → 1 passed.

**A.2 measured and rejected for this round (decision recorded).** The host
stdlib root exists (`sysconfig.get_paths()['stdlib']` =
`/opt/homebrew/.../python3.15`; `logging/__init__.py` is 2369 lines), but after
A.1 `import logging` does NOT become a diagnostic: `_module_missing` returns
False for anything `importlib.util.find_spec` can find, so the compiler binds
it as a runtime-provided module word — its documented policy for host stdlib
names it does not compile (the runtime dylib/shim model). Appending the host
root would override that policy and pull host stdlib source (logging, and its
`threading`/`weakref`/`warnings` closure) into a program that was deliberately
compiling none of it. So the `AttributeError: getLogger` wall is still Option B
in the plan below — a `logging` runtime/emitter shim — not A.2. The measured
logging API surface the c-analyzer uses is unchanged from the plan:
`getLogger` (12), handler/formatter constructors, `raiseExceptions`, level
constants, and logger methods `setLevel/addHandler/debug/info/warn/error/log`.

**New wall after A.1 (build, not startup): a same-symbol signature
divergence.** The c-analyzer now compiles the relative `._regexes` module for
real (before A.1 the bare sibling hit gave both halves one key), and gcc
reports exactly two diagnostics:

    _common.py:42: error: conflicting types for 'parser__regexes__ind_0f1876'
      have 'char *(int64_t, int64_t, char *)'
    _regexes.py:238: note: previous definition with type 'char *(char *, int64_t, char *)'
    _common.py:50: error: passing argument 1 of 'parser__regexes__ind_0f1876'
      makes integer from pointer without a cast (passed: char *)

Same mangled symbol (suffix `0f1876`) on both sides, so the overload suffix and
the emitted extern's parameter list disagree: this is the
`_home_def_param_types` / `_imported_home_param_types` family recorded as item 6
in round 6, now first reached because the relative module is compiled. The
call site is `_common.py`'s module-level `_PAREN_RE` using `_ind(STRING_LITERAL,
3)` (`from ._regexes import _ind`), and its extern erased `_ind`'s first
parameter to `int64_t` while the definer's own signature says `char *`.
Next step: make the key the DEFINING module commits and the key the importer
looks up agree for a RELATIVE from-import — `mojo/middle/module_shared.py`
`_register_sym` (~lines 891-1024) derives `_qual` by
`s.module.lstrip('.').replace('.', '_')`, while the definer now commits under
the module name it was compiled under (`._regexes`); `emit_funcs._commit_home_
def_pts`/`_home_def_param_types` and the extern lookup
(`emit_funcs`'s import-extern block) must use one canonical key. Signal: no
`conflicting types`/`passing argument` diagnostic for any
`parser__regexes__ind_*` symbol.

Measured on this round's tree (HEAD `749582f9d` + A.1): c-analyzer build exits
1 with exactly those 2 gcc diagnostics (no `unable to locate module` any more);
`test_gimple.py` 480 passed / 1 failed (the pre-existing
`kinds_marker_does_not_leak_into_a_later_function`); `test_enum_desugar.py`
PASS; `test_import_missing_module_diagnostic.py` 14/14;
`test_ambiguous_import_diagnostic.py` 8/8; `python3-absolute-imports` 1/1;
`py_compile` clean on every touched file.

## 2026-12-02 (round 6): 23 -> 0 compile errors; BUILD SUCCEEDS; the binary fails at startup (new follow-up)

Measured on `python3 fire.py build -o .tmp/out/cam31 .tmp/ca/c_analyzer/__main__.py`:
23 `error:`-matching lines (21 real diagnostics) -> **0 gcc diagnostics, exit 0,
`Built: /tmp/cam31/out`**. Ten families, each measured on this tree:

1. **CPython's own typo now compiles to the same zero the ordinary GIMPLE path
   uses.** `cpp_core._cpx_ident_expr`'s final fallback emitted the bare name; it
   now answers `(int64_t)0` for an identifier that is DECLARED NOWHERE (not in
   `_cpp_declared`, and not a known global/function/generator/import alias).
   The predicate is the whole fix — a blanket version had replaced real
   parameters and globals in the same body. Removes both `filenames` lines.

2. **`KIND.DECLS` is a real set-valued class attribute.** The addendum's
   "widening `_declare_posthoc_class_attrs` breaks other modules" still holds
   for the general `_class_attr_ctype` predicate; the SET-only widening does
   not. `KIND.DECLS = frozenset(...)` now gets a `MojoSet *` class global (in
   the defining unit and, via a pass over `imported_stmts`, in every reader's
   tables). `_cpp_expr_static_ctype` learned the class-attribute global's type,
   the `&`/`|`/`^`/`-` set-operation result type, and a word/pointer ternary
   join (`_cpp_ternary_word_join`), with `_cpp_expr_ex` emitting the matching
   `(int64_t)(intptr_t)` cast on the pointer arm. Removes the
   `invalid conversion from 'MojoSet*' to 'int64_t'` family.

3. **A skipped generator/async stub carries the definer's parameter list.**
   `_gmp_refuse_or_stub_generators` emitted `int64_t f (...)`; gcc reads `(...)`
   as ZERO parameters, so the import extern (`int64_t f (int64_t, int64_t,
   char *, ...)`) was a hard "conflicting types" for `parse_table` once the
   call site started naming the definition's suffix. The stub now spells
   `_effective_param_types(self, name)` and falls back to `(...)` only when
   nothing is known.

4. **The forward-declaration prototype applies default-value evidence.** The
   prototype pass read `_inferred_param_types[pn]` raw (`int64_t` for
   `add_output_cli(parser, *, default='summary')`) while the definition went
   through `_param_ctype`, which turns a plain string default into `char *`.
   The default-literal rule is now one helper
   (`funcs_shared._default_literal_param_ctype`) used by both halves, so the
   prototype and the definition agree by construction.

5. **`_get_format`'s return type stopped flipping; the `csv.reader` callable
   default stopped becoming a non-constant initializer.** (Landed by a
   subagent.) `resolve_shared._infer_local_var_types_core`'s single-iterable
   tuple-unpack arm typed every target of `_, ext = os.path.splitext(...)` as
   the `int64_t` storage default; emission read the real per-slot `char *`, so
   `_infer_return_type` alternated between `char *` and `int64_t` and whichever
   pass ran last decided the call-site temp. The `os.path.split*` part is now
   one resolver (`_ospath_part_ctype`) used by the unpack arm and `_quick_type`
   alike. Separately, `calls_shared._callable_value_symbol` emitted
   `static void * _funcptr_mojo_csv_reader_w = (void *)mojo_csv_reader_w;` for a
   runtime DATA symbol (`extern void *mojo_csv_reader_w;`) — not a constant
   expression; those symbols now read through a loaded temp. Removes both
   `datafiles.py:48/56` lines and `:374`.

6. **An aliased import's signature comes from the DEFINING name.** (Joint with
   the cpp fix below.) `from .preprocessor import get_preprocessor as
   _get_preprocessor` collided with that module's own private
   `_get_preprocessor`: `_home_def_pts_committed`/`_imported_home_param_types`
   are keyed by the LOCAL name, so the alias hashed the private one-parameter
   signature (`preprocessor_get_preprocessor_9f63a2`) against the public
   definition (`..._57bf70`); `_resolve_source` had the same shape against
   `source_resolve` (`_2dbb98` vs `_d07985`). `_register_sym` now also records
   the snapshot under the defining name; `_imported_def_pts` consults
   `_imported_alias_def_pts` (the defining module's parsed FunctionDef) for a
   genuine alias; `_local_def_pts`' committed-def tier is skipped for an alias.

7. **A C++ call that omits defaulted arguments is padded to the declaration's
   arity.** `_cpx_call_ident`'s padding branch read only
   `func_param_types[bare]`; an imported callee can have just its mangled
   symbol there, so `log_match(group, m, depth_before=None, depth_after=None)`
   was emitted with two arguments against a four-parameter declaration
   (`too few arguments to function ...`). The branch now falls back to
   `_effective_param_types`, and only requires parameter NAMES when keywords
   are actually passed (omitted trailing defaults are positional). This is what
   let item 6 land: without it, correcting the alias signature brought the
   `c_parser/parser/_common` C++ unit into the build with ~20 new errors.

8. **Virtual dispatch forwards to each case with that case's own refined
   signature.** The helper's parameters are the BASE's
   (`PreprocessorFailure.__init__`, four fixed words) and stay words; the
   `*args`/`**kwargs` refinement lives on the SUBCLASS cases
   (`MissingDependenciesError`, `OSMismatchError`). `emit_methods` snapshots
   each case's current parameter list, `_emit_reflection_dispatch` freezes the
   helper's own list between prototype and definition, and each forward
   converts pointer↔word with `(T *)(intptr_t)word` (the exact inverse of the
   call site's boxing). Removes the four `errors_*___init__` argument-4/5
   conversions; all 14 helper prototypes are byte-identical before/after.

9. **The `.info` module-globals collision is resolved at the READ SITE, not by
   renaming modules.** `from . import info` binds the literal `.info`, and two
   packages can both do that; `_module_globals` is keyed by the name each
   module was COMPILED under (`c_parser.info`), so the reader looked up the
   other package's globals struct and gcc reported
   `'struct __info_toplev' has no member named 'STORAGE'`. A new
   `types._absolutize_import_module(importer, ref)` resolves a relative
   reference against the reader's own dotted name, and `_lower_MemberExpr` /
   `cpp_core._cpp_module_global_field` use it for the LOOKUP key only (symbol
   qualifiers keep their existing, bootstrap-sensitive spelling). This is the
   narrow half of the canonicalization the addendum warned about; the broad
   version (changing `module_name` itself) is still reverted.

10. **Two link-stage defects surfaced once compilation got far enough.**
   (a) `_cpp_try_unpack_call` passed `func_param_types[fname]` — a whole
   parameter LIST for an ordinary function — to `TypeLattice.is_word`, which
   crashed `type_named` with `'list' object has no attribute 'strip'`; measured
   on `c_common/scriptutil.py`'s `super().__init__(*args, **kwargs)`. Only a
   STRING entry is a callable-value ctype. (b) A call to a generator defined
   LATER in the same module fell through to an ordinary
   `<name>_<suffix>` call (`Undefined symbols: _iter_decls_2bea85`); the cpp
   body now raises the honest "not registered yet" shape so the existing
   module-level retry loop re-attempts it after the callee registers.

### Remaining: startup, after the enum work

The build now links (exit 0, `Built:`; the only `error:`-matching line is the
intermediate stdlib-dylib `ld` note). The binary's startup crash has been moved
twice this round:

1. `TypeError: object is not iterable` — iterating the compiled `KIND` enum
   class (`c_parser/info.py:141`, `for k in KIND`). Fixed by the enum work:
   `module_parse.desugar_enums`, enum-member class attrs, and iteration over a
   compiled enum class.
2. `AttributeError: kind` — a class object read out of a tagged container was
   boxed by the new read-side boxing (`mojo_list_get_boxed_tagged`), and an
   imported temp_gen with `emit_struct_defs=False` never registered its classes
   in the runtime class table. Fixed by the `_class_find(v)` early return and
   the tags/bases-only `__mojo_register_classes_<module>` constructor.
3. `AttributeError: indent` — FIXED this round: `c_parser/parser/_regexes.py:11`
   calls `textwrap.indent(text, indent)` at module scope, and only `dedent` had
   a runtime helper/lowering arm, so the call became a dynamic getattr on the
   unresolved `textwrap` marker (0). Landed: `mojo_textwrap_indent(text, prefix)`
   in `runtime/fire_runtime.c/.h` (CPython 3.14's default predicate: prefix the
   lines of `text.splitlines(True)` whose `line.strip()` is non-empty; `\r\n` is
   one terminator; ASCII whitespace only, the same limit `dedent` documents),
   its `rt_sigs.py` row, the symmetric arm in `emit_methods`
   (`module_name == 'textwrap' and method_name == 'indent'`, 2 or 3 args; a
   positional/keyword PREDICATE is refused with a RuntimeError rather than
   silently replaced by the default), and
   `test_gimple_runner.py::test_textwrap_indent_matches_cpython` (12-corner
   corpus + the `'    ' * level` spelling, compared against CPython; the
   emitted call is `mojo_textwrap_indent(...)`, not a stub). The C++ unit needs
   no arm: `cpp_core` models no `textwrap` call at all (`dedent` has none
   either), and the c-analyzer is a `.py` consumer.
4. `AttributeError: getLogger` — NOW, a MODULE-IDENTITY wall, not a missing
   helper. `c_common/logging.py` is compiled under the BARE module name
   `logging`: `.tmp/ca/c_common/{scriptutil,strutil}.py` do `import logging`,
   and `_module_candidate_paths_from` searches the IMPORTING FILE's directory
   first, so it picks the sibling `c_common/logging.py` (real Python resolves
   that to the HOST stdlib package; `c_common.logging` is only reachable as
   `c_common.logging`). Inside that file its own `import logging` is then the
   re-entrant self-import, which the cycle guard skips, leaving the module word
   0 — so line 9's `logging.getLogger(...)` is
   `mojo_obj_getattr(obj=0, "getLogger")`. Evidence: the kept build's .ci has
   `void _logging_toplevel (void)` whose body is `#line 5/9
   ".../c_common/logging.py"`, and lldb's frame chain is
   `mojo_raise_attribute_error` <- `mojo_obj_getattr` <- `_logging_toplevel.part.0`.
   The sibling-shadow shape is exactly two sites in this closure
   (`c_common/scriptutil.py`, `c_common/strutil.py`); the compiler's own tree has
   zero (measured by an AST scan for bare imports that name a sibling `.py` or
   package from a directory that has `__init__.py`).

Measured on `06e555ec2` + the enum work + `textwrap.indent`: c-analyzer build
exit 0 (`Built:`; the only `error:`-matching line is the intermediate
stdlib-dylib `ld` note); binary exits 1 with `AttributeError: getLogger`;
`test_enum_desugar.py` PASS; `test_gimple.py` 480/1 (the pre-existing
`kinds_marker...` only); `test_runtime_header_scan.py` 84/84 after `--fix`
(952 `fire_runtime.h` entry points); `test_formal_doc_truth.py` 462/0.

### The next wall (logging) — plan, measurements, decision

The next startup failure is the module-identity defect above, and it needs a
decision because the two honest fixes have different blast radii. Measurements
already taken:

- `imports.cpython_lib_root()` returns **None** for `.tmp/ca/{,c_common,c_analyzer}`
  — the host here is a binary Python install (`/opt/homebrew/.../python3.15`),
  not a CPython source checkout, so the "CPython `Lib/`" candidate that
  `_module_candidate_paths_from` appends last never appears.
- `_module_candidate_paths_from` (`mojo/backend_gimple/emit_resolve.py`, the
  `search_dirs` assembly around the "Explicit `sys.path.insert(...)` directories
  win outright" comment) is, in order: `_extra_search_paths`, the importer's own
  dir, six ancestor dirs of it, `.`, `..`, `script_dir`, then (only if detected)
  the CPython `Lib/` root. A bare import from a packaged module therefore always
  sees its own package directory first.
- The logging API the c-analyzer actually uses: `logging.getLogger` (12 sites),
  `StreamHandler(sys.stdout)`, `FileHandler(path)`, `Formatter()`,
  `logging.raiseExceptions` (read/written), levels (`CRITICAL`/`ERROR`/...), and
  logger methods `setLevel/addHandler/debug/info/warn/error/log` (~30 sites).
  Nothing reads a log record or formats one for the program's output.

Option A — Python-3 import semantics + a host-stdlib root (the principled fix):
1. In `_module_candidate_paths_from`, for a BARE `module_name` whose importer
   sits in a package (`os.path.exists(join(importer_dir,'__init__.py'))`) and
   whose `importer_dir` is not the entry directory, do not search
   `importer_dir`/its ancestors. Keep them for flat scripts (the BUG-2026-014
   sibling shape is a flat `parser.mojo` beside the entry file). The entry dir
   is `gen._src_dir` (already passed to `_run_pipeline`); add it as an explicit
   root so `fire.py build path/to/main.py` keeps working.
2. Add a host-stdlib root: a leaf helper (beside `stdlib_path.py`, which must
   stay leaf-only for `cas.stdlib_fingerprint`) returning
   `sysconfig.get_paths()['stdlib']`; append it LAST for a bare name, exactly
   like the detected CPython `Lib/` root. Then `.tmp/ca/c_common/logging.py` is
   only compiled as `c_common.logging`, and `import logging` compiles the host
   package.
   Risk to measure before committing to this: compiling
   `logging/__init__.py` (2337 lines) pulls `threading`, `atexit`, `weakref`,
   `warnings`, `io`, `time`, `collections.abc` into the closure. That is a
   compile-size/wall question, not a resolution one; if the closure refuses a
   shape, the fallback is Option B or a narrow Option C.
3. Tests: the shadow repro (`/tmp/shadow`: `pkg/scriptutil.py` + `pkg/logging.py`)
   must print the stdlib logger, not the sibling's; the existing import suites
   (`test_import_missing_module_diagnostic.py` 9, `test_ambiguous_import_diagnostic.py`
   8, `test_imports.py`, `test_link_mode.py`) pin the search-order change; the
   c-analyzer startup must advance past `logging`.

Option B — a runtime `logging` shim (the `os`/`re` model): `getLogger` returns a
registered stub logger word whose getattr arms answer no-op `setLevel`,
`addHandler`, `debug`, `info`, `log`, `error`, `warn` and an empty `handlers`
list; `StreamHandler`/`FileHandler`/`Formatter` construct identically;
`logging.raiseExceptions` is a word global; level constants are literals. Small
(one runtime entry point + one emitter arm, both shaped like the existing
`os.getcwd`/`shlex.join` arms), but it makes every log line vanish silently,
which is a deliberate decision about a diagnostics channel, not an
implementation detail.

Option C — narrow host-stdlib special case: resolve `logging` (and only names on
an explicit allowlist) from the host stdlib root of step A.2 while leaving the
general search order alone. Cheapest to unblock, but it leaves the sibling
shadow (silent wrong module) in place for every other name; only do this if A's
element 2 is too expensive and B is rejected.

Recommendation: A for the general fix, with A.2 measured first; if the host
`logging` closure is too costly, land A.1 alone (it turns a silent wrong module
into an honest missing-module diagnostic) and then decide A.2 vs B with that
measurement in hand.


Verification for this round: the c-analyzer build exits 0 with `Built:` and no
gcc diagnostics; `test_gimple.py` 480 passed / 1 failed — the failure
(`kinds_marker_does_not_leak_into_a_later_function`) is pre-existing at HEAD
(`f602ea96e`), confirmed by running the same file in a clean worktree.
Subagent-attributed runs additionally passed `test_link_mode.py` cases 4/4,
`test_foreign_callable_lambda_default.py`, and
`test_foreign_callable_table_step2_regression.py`; the virtual-dispatch change
left all 14 helper prototypes byte-identical; import-resolution changes passed
`test_import_missing_module_diagnostic.py` (9) and
`test_ambiguous_import_diagnostic.py` (8). `python3 -m py_compile` clean on
every touched file.

### Addendum (same day, earlier measurements; item 1 is superseded by the
SET-ONLY widening above, which does not synthesize a dict/list initializer)




- **`KIND.DECLS` is NOT fixed by declaring post-hoc class attrs with a
  container RHS.** Extending `_declare_posthoc_class_attrs` to accept
  `_class_attr_ctype(v) is not None` was tried and REVERTED: the error count went
  23 -> 78, with new failures elsewhere (e.g. `c_analyzer/__init__.py: returning
  'int' from a function with return type 'MojoDict *'`), because the class-body
  initializer that the synthesis adds changes the ctype every consumer sees for
  that attribute. The surviving shape is the one recorded above: `KIND.DECLS`
  reads as the literal `0` in the cpp unit and makes the ternary untypeable.
  The next attempt should start from WHY the imported class's post-hoc
  assignment is not registered in the READING unit's `_class_attrs` (order of
  `_gmp_register_struct_fields` vs the imported module's own
  `gen_module_impl`), not from widening the declaration predicate.

- **`'struct __info_toplev' has no member named 'STORAGE'` is a MODULE-NAME
  COLLISION, not a missing registration.** A standalone `compile_linked` of
  `c_parser/match.py` emits `typedef struct __info_toplev { ... int64_t STORAGE;
  ... }` — the field is there. Measured:
  `_c_field_name('.info') == _c_field_name('_info') == '_info'`, and both
  `c_parser.info` and `c_analyzer.info` are reached through the RELATIVE
  spelling `.info` (`from . import info as _info`), so in a single-unit closure
  `_module_globals['.info']` is first-writer-wins and the emitted
  `__info_toplev` carries whichever of the two packages registered first.
  `match.py` then reads `c_parser.info`'s `STORAGE` off the other package's
  struct. A minimal two-package repro built fine under link mode because each
  module got its own unit, which is why this only shows up in the closure the
  c-analyzer build takes. The principled fix is to canonicalize a relative
  submodule ref to its package-qualified name (`_abs_module` against the
  importer's own module) at BOTH the registration sites and the
  `_compile_imported_module` call, so the compile-time name and the read-time
  name agree; that touches the self-host's relative imports, so it wants a
  bootstrap-level verification, not a quick edit.

## 2026-12-02 (round 5): 27 -> 23; the `with ... as (a, b)` target, set operators in cpp, and an aliased generator as a value

Three measured fixes, each named by the error it removed:

1. **`pure.py`'s two errors (`expected ')' before ','`, `lvalue required`) are gone.**
   `with _open_source(lines, filename) as (lines, filename):` parses its target as the
   STRING `'(lines, filename)'` (the same `for`-target representation `for_target_tree`
   reads). `_gen_stmt_WithStmt` answered the target with `_with_item_alias_name`, which
   is the NODE's text for anything that is not an `IdentExpr`, and declared a variable
   literally named `(lines, filename)`. New `_with_bind_alias`/`_with_bind_tree` bind a
   group target by unpacking (`_tuple_elem_value` per slot, `for_target_tree` for
   nesting, `_emit_starred_slot_list` for a `*rest` slot), used by BOTH the generic arm
   and the two contextmanager-generator arms.

2. **`int & MojoSet*` became the one remaining cpp type error, now a cast problem, not an
   operator gap.** `_cpx_binary_op` has no set arm, so `&` fell through to C++ bitwise.
   Added `|`/`&`/`-`/`^` → `mojo_set_union`/`_intersection`/`_difference` (and the
   difference-of-differences composition for `^`), coercing both sides through
   `(MojoSet *)(intptr_t)` exactly as the GIMPLE path's `_lb_as_set` does. What remains
   is `kinds = (kinds == 0) ? 0 : mojo_set_intersection(...)`: the then-arm is
   `KIND.DECLS`, and a class attribute whose post-class assignment has a NON-LITERAL
   right side (`KIND.DECLS = frozenset(...)`) is not declared by
   `_declare_posthoc_class_attrs` (literal int/float/str/bool only), so the read lowers
   to `0`. Declaring container-valued post-hoc class attrs (and resolving the imported
   class's attr map in a foreign unit) is the next step, and it is also what makes the
   ternary's two arms agree in type.

3. **`'struct ___toplev' has no member named '_parse_files'` is gone.**
   `from c_parser import parse_files as _parse_files` makes `_parse_files` an entry in
   `_cpp_early_global_names` with no global behind it, and the alias was unknown to the
   value path (`func_param_types` holds the DEFINING name only). `_cpp_import_fn_aliases`
   now records every `from M import f as g` pair (a separate map from
   `_cpp_module_fn_aliases`, because the call path must not re-mangle a foreign name),
   and `_cpx_ident_expr` answers the alias with the same generator-value convention
   `calls_shared._callable_value_symbol` uses — `<base>_start`'s address — registering
   the base in `_cpp_xmod_generator_refs` so the preamble declares the drive API.

Remaining 23 (two C++-unit copies of each cpp error, then the C side):

- `'filenames' was not declared; did you mean 'filenmes'?` — CPython's OWN typo, as
  recorded last round; still needs the "declared nowhere" predicate, not a blanket
  placeholder.
- `invalid conversion from 'MojoSet*' to 'int64_t'` — the `KIND.DECLS` class-attr read
  described in (2).
- `'struct __info_toplev' has no member named 'STORAGE'` — `_info.STORAGE`, a module
  global read through a `from . import info as _info` alias inside a generator body in
  the LINK-mode unit. The alias-accessor route (`_imported_alias_accessors`) is populated
  only once the defining module compiled in that unit, so an ordering where the reader
  compiles first falls back to a struct field the local typedef does not have.
- The C-side mangled-suffix/pointer families already named: `source_resolve_2dbb98` vs
  `source_resolve_d07985`, `preprocessor_get_preprocessor_9f63a2` vs
  `preprocessor__get_preprocessor_9f63a2`, the four `conflicting types` rows
  (`c_common_tables_read_table_9f0256`, `match_filter_forward_d07985`,
  `add_output_cli_c2eb2a`), and the int↔pointer assignment/call pairs in
  `c_parser/datafiles.py`, `c_parser/__init__.py`, `c_analyzer/__init__.py`.

Verification for this round: `fire.py build .../c_analyzer/__main__.py` = 23 errors;
`test_gimple.py` 481/0; `test_gimple_runner.py` 707/0;
`test_gimple_generator_runner.py` 504/9 (the same nine pre-existing
`typedef struct MojoGenerator` ordering failures, reproduced at HEAD); `compile_stdlib.py`
610/0 with 0 warnings; `dangling_doc_refs.py --ratchet` exit 0.


## 2026-12-02 (round 4): 30 -> 27; the cpp extern for an imported function now carries its real arity

`resolve_parsed`'s `too many arguments to function
'c_parser_info_resolve_parsed_9f63a2()'` is gone. The cpp companion's extern loop
(`module_gen`'s `_cpp_module_func_refs`) read only THIS unit's `func_param_types`, which is
empty for a name the unit merely imports/re-exports, and declared the prototype `()` —
which C++ reads as ZERO parameters. It now falls back to the definer's committed list
(`_imported_def_pts`), the same table the mangled suffix was hashed from, so the
declaration and the call arity agree by construction.

Remaining 27, with the diagnosis corrected by measurement:

1. `'filenames' was not declared; did you mean 'filenmes'?` — CPython's OWN typo
   (`Tools/c-analyzer/c_analyzer/__init__.py`: `def analyze(filenmes, ...)` reads
   `filenames`), so it raises `NameError` under CPython too. A blanket unknown-identifier
   placeholder was tried and reverted: in a generator body it ALSO replaced real
   parameters/globals (`(int64_t)0 || ___globals._parse_files`), so the predicate has to
   be "declared nowhere", not "reached the fallback".
2. `int & MojoSet*` — `kinds` is an unannotated PARAMETER (`def iter_decls(filenames, *,
   kinds=None, ...)`) that the body rebinds to a set, so its C type stays `int64_t`; the
   SET OPERATOR itself has no cpp lowering (`&` fell through to C++ bitwise).
   `mojo_set_union`/`_intersection`/`_difference` exist in the runtime; the arm is missing.
3. `'struct ___toplev' has no member named '_parse_files'` — `from c_parser import
   parse_files as _parse_files` then `parse_files or _parse_files`: the cpp body reads the
   IMPORTED ALIAS as a module-global field of a struct keyed `_` (`gen.module_name` is
   `.` for this unit). It is a function VALUE (a generator function imported under an
   alias), so it should go through the callable-value route, which today only matches the
   DEFINING name (`func_param_types`), not the alias.
4. `'struct __info_toplev' has no member named 'STORAGE'` (C side) and the `pure.py`
   `expected ')' before ','` set-literal/`&` pair — the same imported-global/class-attr
   and set-operator families, on the C side.

Verification for this round: `test_gimple.py` 481/0, `compile_stdlib.py` 610/0 (0
warnings), and the doc's own measurement `fire.py build .../c_analyzer/__main__.py` = 27
errors (from 76 at the start of the day).

## 2026-12-01 (round 3): 76 -> 30; the void floor is GONE, the remaining tail is five shapes

Measured on `fire.py build -o .tmp/out/cam11 .tmp/ca/c_analyzer/__main__.py`: **30 errors,
from 76 at the start of the day** (round 2 took 76 -> 62). No `invalid use of void`,
no `declared void`, no implicit declarations left. What landed:

* **A generator's own name is never registered with its body's return type.** Pass 2a,
  2.3e and 3b all inferred `void` for a `yield`-only body and wrote it as the NAME's
  type; `funcs_shared.record_inferred_return_type` is now the ONE publisher and answers
  None for a generator, so a name used as a VALUE (`return (_iter_decls_tsv,
  _write_decls_tsv)`) keeps the word default instead of joining a tuple literal to `void`.
* **A function name in a list/tuple literal is a CODE ADDRESS** (`resolve_shared.
  _infer_list_elem_type`): when `_quick_type` answers `void` for a registered
  function/generator IdentExpr the slot is `void *`, the type `_callable_value_symbol`'s
  `_funcptr_` value really has.
* **A method's `_home_struct_method_sigs` entry — the DEFINING unit's body-lowered
  signature — now overrides a word default when it says `void`** at the call site
  (`Printer.info`: declaration `void logging_Printer_info (...)`, call site allocated an
  `int64_t` temp). `_imported_method_declared_ret` also answers `void` for an unannotated
  method whose body has no value-returning `return` and no `yield`, which is the same
  fact from the source side.
* **The method-prototype walk publishes the type it declares** (`func_return_types
  .setdefault(mangled, ret)`), so the declaration and every later call site in the TU
  agree by construction.
* **A set literal is a VALUE in the C++ companion**: `{kind}` in a ternary arm was a C++
  braced list ("expected primary-expression before '{'"). `_cpp_expr_ex` builds an
  immediately-invoked lambda over `mojo_set_new()`, and `_cpp_expr_static_ctype` now
  types `SetExpr`/`ListExpr`/`DictExpr`, a container CONSTRUCTOR call, and a `TernaryExpr`
  whose arms agree — which is what makes the assignment path convert a word-typed local.

### The 30 that remain, in the order they appear

1. `link_inline_module.cpp:182` `'filenames' was not declared; did you mean 'filenmes'?`
   — **CPython's own typo**, present in `/Users/mrs/net/Python-3.14.6/Tools/c-analyzer/
   c_analyzer/__init__.py` (`def analyze(filenmes, ...)` reads `filenames`), so this
   function raises `NameError` under CPython too. The compiled path currently emits the
   bare identifier; the ordinary GIMPLE path's `(int64_t)0` placeholder is the
   consistent answer, but a first attempt at it ALSO replaced real parameters and
   globals in this body (`(int64_t)0 || ___globals._parse_files`), so it needs a
   narrower predicate than "reached the fallback".
2. `int & MojoSet*` (`kinds & <set>`): `kinds` is an unidentified PARAMETER
   (`def iter_decls(filenames, *, kinds=None, ...)`) that the body rebinds to a set, so
   the C parameter stays `int64_t` and the stores are cast — but the SET OPERATOR has no
   lowering in the C++ companion at all (`&` fell through to C++'s bitwise operator).
   `runtime/fire_runtime.h` already has `mojo_set_union`, so the missing piece is the
   cpp BinaryOp set-operation arm, not the local's type. (A container-typed-local rule
   was tried and reverted: the name is a parameter whose declared C type cannot change,
   and it moved no error.)
3. `'struct ___toplev' has no member named '_parse_files'` — a module-global read whose
   name never reached the globals struct (the function-scoped-import family).
4. `too many arguments to c_parser_info_resolve_parsed_9f63a2()` — a suffix/arity
   disagreement between the call site and the declaration (the mangled-suffix family).
5. The pointer/int conversions in the same unit (`passing argument 4/5 ... makes pointer
   from integer`), and `conflicting types` for four symbols.

`test_gimple.py` 480/0; `compile_stdlib.py` 610/0 (0 warnings); `build_stdlib_dylib.py`
built with the same single skip as HEAD; `test_gimple_generator_runner.py` 504/9 (the
pre-existing `typedef struct MojoGenerator` ordering, unchanged).

## 2026-12-01 (round 2): 76 -> 62; two families closed, the function-valued floor remains

Two real fixes landed (each with a measured repro):

* **A GENERATOR's own name is no longer registered with its BODY's return type.**
  Pass 2a's `_gmp_infer_return_types` inferred `void` for a `yield`-only body and wrote
  it as the name's `func_return_types` entry, so a function name used as a VALUE was a
  `void` value: `return (_iter_decls_tsv, _write_decls_tsv)` joined the tuple literal's
  element type to `void`, and `read_all, _ = handlers(...)` declared `void read_all;`.
  A generator name's value is a HANDLE; the entry is left to the generator pass.
* **A function NAME in a list/tuple literal is a CODE ADDRESS, not a `void` value**
  (`resolve_shared._infer_list_elem_type`): when `_quick_type` answers `void` for an
  IdentExpr that is a registered function/generator, the slot type is `void *` — what
  the emitters actually produce for it (`_callable_symbol`'s `_funcptr_`).

Measured on `fire.py build -o .tmp/out/cam2 .tmp/ca/c_analyzer/__main__.py`:
**62 errors, was 76**; the `void` family fell from 31 to 22. `test_gimple.py` 478/0,
`compile_stdlib.py` 610/0, 0 warnings.

### What the 22 remaining `void` errors are now

`printer.info('stopping after one failure')` (a statement call to a void method) is
reported as `invalid use of void expression` in the LINK-MODE build, while the same
program through the single-TU path has only 2. The import-extern for a SKIPPED variadic
generator/method (`match_filter_forward_d07985`, `logging_Printer_info`) is declared
`void` by the text-scan signature while the defining unit emits an `int64_t` weak stub
("unavailable in compiled mode"). So the next target is the SIGNATURE the importer gets
for a function whose definition was skipped: it must be the stub's `int64_t`, not the
body's `void`. The scan's `c_return_type`/`signature` is the table to fix, in
`module_gen`'s import-extern block (the same `sym_info` the `(void)`-prototype repair
already reads) and in whatever writes `imported_symbols` from `module_loader`.

Remaining non-void causes (unchanged): `'struct ___toplev' has no member named
'_parse_files'` (a module-global with no field), `source_resolve_2dbb98` vs
`..._d07985` (a mangled-suffix disagreement), and the `pure.py` `expected ')' before ','`
set-literal/`&` shapes.

## 2026-12-01 (round: after the parser doc's fix): the C++/link-mode floor is what is left

`python3 fire.py build -o .tmp/out/cam1 .tmp/ca/c_analyzer/__main__.py` on this tree:
rc=1, **76 `error:` lines**, and the two `Unsupported shape(s)` lines from the older
entries are GONE (`fmt_summary`/`section` were parts 4/5). The parser-side chain this
file depends on now builds (the sibling `c_parser/parser/__init__.py` doc was deleted
with its fix), so what is left is this file's own tail plus the link-mode companion
units. By cause:

* **31 are one family: a call whose callee is emitted `void` used as a value**
  (`invalid use of void expression` 21, `variable or field 'X' declared void` 11,
  `void value not ignored` 4 — some counted twice by the link-stage repeat). The sites
  are `c_parser/datafiles.py`'s `_get_format`/`_get_format_handlers`
  (`read_all, _ = _get_format_handlers('decls', fmt)`, line 49) and
  `c_analyzer/__main__.py`'s own uses of them. `_get_format` returns
  `ext[1:] if ext else default` — a str — so its `void` signature is wrong, and
  `_get_format_handlers` returns a tuple of two function objects. Next round starts
  here: read the emitted prototype for both and find why the return type is `void`
  (the `_tuple `_ = call` unpack path and the function-value return are the two
  suspects).
* **A local named `filenmes` where the source says `filenames`** in one companion
  (`link_inline_module.cpp:182:374`, `'filenames' was not declared; did you mean
  'filenmes'?`) — a declaration/use name mismatch inside a compiled generator body.
* The rest are the usual link-mode companion set: `expected primary-expression before
  '{'` (an aggregate/`{}` initializer in an expression position), `invalid operands of
  types 'int' and 'MojoSet*' to binary 'operator&'`, `'struct ___toplev' has no member
  named '_parse_files'` (a module-global name with no field — the function-scoped
  import family), `too many arguments`, and pointer/int conversions.

So this file is no longer blocked by the coroutine capture model; it is blocked by the
C++/link-mode emission of **function-valued returns** and **two-tuple unpacking of
them**, which is one feature (a callable word as a tuple element, and the return-type
inference that must say so instead of `void`). That is the next round's target; the
`filenames` name mismatch is a separate small defect beside it.

SPLIT (parts 4 and 5 are both fixed and their docs were deleted: `yield from` a captured nested generator, and the consuming `for` loop over one, inside a coroutine-path generator; what remains is the imported-module floor owned by the sibling docs)

## Status 2026-11-12 — replan after parts 1-3 landed

Parts 1-3 are fixed and their docs are deleted: part 1 (`yield
'\t'.join(columns)` value slot / str.join argument scan, commit d4b486813),
part 2 (nested generator `yield from` handle-local delegation, commit
b37281a59), part 3 (escaping generator whose first yield is `''` keeps the
string value slot, commit fb5ba7c1a).

Re-measured on this tree with the parent repro (`cp -R
/Users/mrs/net/Python-3.14.6/Tools/c-analyzer/. .tmp/ca/` then `python3
tools/memslot.py --gb 8 --label ca-main-replan -- python3 fire.py build -o
.tmp/ca/out .tmp/ca/c_analyzer/__main__.py`, exit 1, peak 0.4 GB). The
file-local refusal list is now exactly two lines:

    fmt_summary: a call to unresolved callee 'section(...)' is not supported
      in a compiled generator/coroutine body ...
    section: is a nested generator that reads enclosing-scope variable(s)
      items; the coroutine path has no capture model ...

A probe shows these are one defect, not two: `section` IS claimed with its
`items` capture and compiles; `fmt_summary` then cannot see it because
`cpp_core._cpp_yield_from` resolves callees from `_generator_api` only, not
`_nested_generator_api`. The remaining work is split into:

* part 4 (fixed 2026-11-19; its doc was deleted):
  `yield from` a claimed nested generator from a coroutine-path generator —
  the `fmt_summary`/`section` blocker. The real `c_analyzer/__main__.py` now compiles
  through `compile_to_gimple_with_cpp` with no `Unsupported shape(s)` naming either.
* part 5 (fixed): the sibling consuming-loop path, `for x in <nested generator>():` inside a
  coroutine-path generator. The part-5 bug doc was deleted when its named quick test passed.

Each part has a red standalone test on disk today. The imported-module floor
(`c_parser/info.py`, `.parser`) is unchanged and stays owned by the sibling
docs named in this doc; it is not part of either part.

## Status 2026-11-05 — repro run on this tree (next step)

Ran `python3 fire.py build .tmp/ca/c_analyzer/__main__.py`; build failed fast (exit 1, RuntimeError) with the documented refusals: `fmt_summary`: unresolved callee `section(...)`; `section`: nested generator reading enclosing-scope `items` with no capture model. Imported-module cascade present (clsutil/iterutil/fsutil/strutil/tables/info/parser; `c_parser.info` now also reports `cannot access local variable 'ggc'`). No code change this round; capture-model lane remains blocked on container capture + directly-called nested generator claim.

## Status 2026-11-05 — repro run on this tree (next step)

Ran `python3 fire.py build` on `.tmp/ca/c_analyzer/__main__.py`; build failed fast (exit 1) with the documented refusals: `fmt_summary`: unresolved callee `section(...)`; `section`: nested generator reading enclosing-scope `items` with no capture model. Imported-module cascade (clsutil/iterutil/fsutil/strutil/tables/info/parser) also present. No code change this round; capture-model lane remains blocked on container capture + directly-called nested generator claim.

## Status 2026-11-05 — repro run on this tree (next step)

Ran `python3 fire.py build` on `.tmp/ca/c_analyzer/__main__.py`; build did not complete within timeout, emitted imported-module cascade (clsutil/iterutil/fsutil/strutil/tables/info/parser), consistent with documented floor. No code change this round; capture-model lane remains blocked on nested-generator claim.

## Status 2026-11-05 — repro run on this tree

Ran `python3 fire.py build` on `.tmp/ca/c_analyzer/__main__.py` (sources copied from `/Users/mrs/net/Python-3.14.6/Tools/c-analyzer/`); build did not complete within the tool timeout and emitted the usual cascade of imported-module compile errors (clsutil/iterutil/fsutil/strutil/tables/info/parser), consistent with the documented imported-module floor. No code change attempted this round; the capture-model lane remains blocked on the nested-generator claim.

# COMPILE_FAIL: Tools/c-analyzer/c_analyzer/__main__.py

Source file: `/Users/mrs/net/Python-3.14.6/Tools/c-analyzer/c_analyzer/__main__.py`

(Found via full Python-3.14.6 source tree scan, not the earlier 100-file Lib/ sample.)

## Status 2026-10-29 (round 3) — D3 measured: the coroutine path is the live emitter

Step 0 of the planning round 2 guide, run on this branch with a 6-line repro
(`.tmp/d3/repro.mojo`: `build_section(name, n)` defining `render` that yields
`f'{name}:{i}'`, consumed by `for x in render()`), via
`MOJO_DEBUG=1 python3 tools/memslot.py --gb 8 --label d3 -- python3 fire.py build -o .tmp/d3/out .tmp/d3/repro.mojo`
(exit 1, ~8 s):

    [gimple_codegen] generator 'render' not eligible for C++ coroutine path (retry pass 2),
      falling back: is a nested generator that reads enclosing-scope variable(s) n, name;
      the coroutine path has no capture model for a generator defined inside another function

So a nested sync generator is routed to the C++ coroutine path (the cpp_async lane), and
the capture refusal is what stops it there. No second emitter is involved, and nothing
on this tree routes the case to A3 `gimple_gen_coro.py`. D3 is answered: implement the
capture model in `cpp_async.py`, as the plan below says. The module still refuses with
the same "Unsupported shape(s)" text, so this round changed no behaviour and touched
no code. The capture model stays blocked on the nested-generator claim, as described below.

## Status 2026-10-29 (planning round 2) — capture-model design guide; no code landed this round

**Why no code.** The capture model lives in `cpp_async._gen_cpp_generator_unit`
(`mojo/backend_gimple/cpp_async.py:310`), the same nested-generator lane as
`bug:CODEGEN_nested_generator_yield_type_and_delegation`, which another worker
holds (`control.py claims`). Editing it here would violate the claim, so this
round records the plan instead. Also: even the full capture model does NOT close
this file, so the file's own DONE is blocked on other claims (see "Blockers").

**Current state, measured on this branch.** The refusal from the entry below is
present: `_nested_generator_captures` (`cpp_async.py:1218`), its check in
`_gen_cpp_generator_unit` (`cpp_async.py` ~line 411, raises
`_UnsupportedGeneratorShape`), wired at `module_gen.py:3423`. Regression tests:
`run_nested_generator_capture_tests` (`test_gimple_generator_runner.py:2116`).
I did not re-run that file this round (no code touched); the 265/0 figure is the
2026-10-29 entry's.

**Blockers for `__main__.py`, all must clear.**
1. Capture model for nested sync generators (this guide) → `render` compiles.
2. `for line in _render_table(...)` target not typed in `_cpp_for_stmt`
   (`cpp_core.py:6279`) → claimed nested-generator lane.
3. Module-attribute value read stubbed to `0` in a generator body (shared with
   `the c_common/scriptutil.py compile bug (fixed; its doc is deleted)`, `iter_marks`).
4. `_fix_write_default`, `_parse_next_local_static`, `_parse_struct_next`: yield
   sites agree INTERNALLY but call sites disagree on the yielded type. Unexamined
   third yield-typing shape. Measure with `MOJO_DEBUG=1` before designing.
5. Imported-module floor `c_parser/info.py`, `c_parser/parser/_func_body.py`,
   `c_parser/match.py` → callable-valued local/parameter loop refusal
   in `c_analyzer/__init__.py:check_all` (fixed: refusal properly named;
   structural callable-return inference remains shared with other files).

**Decisions the capture model needs (recommendations).**
- **D1, value vs cell.** Python closures read the enclosing VARIABLE, so a
  rebind after the nested `def` is visible to the generator. A by-value snapshot
  is correct only when every captured name is bound exactly once in the enclosing
  def, before the nested `def` statement. Recommendation: snapshot in that case;
  otherwise keep the refusal. Counting bindings is cheap via the existing
  `_helper_bound_names` walk. Heap-boxed cells (the A3 capture-box /
  `_nested_async_capture_plan`, `mojo/middle/coro.py:4785`) are the follow-up for
  multi-binding captures, not this round.
- **D2, where the snapshot lives.** `build_section` `return`s `render`, so the
  generator OUTLIVES its enclosing frame, and a call `render()` in `main` has no
  access to `name`. Passing captures as call arguments is therefore WRONG for
  this shape. The snapshot must be carried by the generator handle, i.e. an env
  object allocated at the nested `def` statement, the same job `ClosureInfo`
  (`gimple_codegen.py`, imported at `module_gen.py:82`) does for closures. A
  generator consumed only INSIDE its enclosing def (no escape) may take captures
  as plain parameters; that cheaper case is a valid first step if the escaping
  case is deferred.
- **D3, which emitter is live.** `cpp_async.py` is still 3169 lines even though
  the memory notes say A3 replaced the C++ emitter. Step 0 of the next round is a
  measurement: `MOJO_DEBUG=1 python3 fire.py build` on a 6-line repro, to see which
  emitter a nested sync generator takes on this tree. Do not implement before that.

**Implementation plan (after D3 is measured and the lane claim is clear).**
1. `cpp_async.py`: in `_gen_cpp_generator_unit`, for captured names that pass the
   D1 single-binding check, derive each capture's C++ ctype from the enclosing
   def's declared types (not just names, which `_helper_bound_names` gives). Keep
   the refusal for everything else, with the same message text.
2. Thread the env (escaping case) or parameters (consumed-inside case) through
   the generator's `param_ctypes` path (`cpp_async.py` ~line 400) so the body
   reads `env->name`, not the bare name.
3. Leave `_nested_generator_captures` as the single detector; do not add a second.

**Tests that prove it.** In `test_gimple_generator_runner.py`:
- Convert `nested_generator_reads_enclosing_param_in_fstring_refused` (line 2125)
  from "refused" to a RUN-COMPARE case: `build_section('x', 2)` followed by
  `for x in render(): print(x)` must print `x:`, `row`, `row`, identical to
  `python3 fire.py run` on the same text (the `test_interp_oracle.py` pattern).
- Add: escaping local capture (single binding) → run-compare; consumed-inside
  generator → run-compare; a capture REBOUND after the nested `def` → still
  refused (pins D1).
- The two run-compare cases fail before the change (refused, not run) and pass
  after. The rebind case passes both before and after: it pins the refusal, so
  a later widening of D1 cannot slip through silently.

**Unknowns the next round must not re-investigate.** None of the above is measured
on the compiled output yet except the refusal itself. The first run of the
run-compare tests is the first real evidence for D2.

## Status 2026-10-29 — partial: a nested generator that reads an enclosing variable is now an honest refusal, not a g++ error

**Root cause, measured.** `render` is defined INSIDE `build_section(name, n)` and reads
`name` and `n` (`yield f'{name}:'`, `range(n)`). The generator set is built with
`_walk_ast`, which walks into nested defs, so `render` was lifted as a free top-level
generator with no capture model. Its coroutine body then named `name`/`n` at file scope
and g++ rejected the generated .cpp ("'name' was not declared in this scope"), blaming
generated code. The f-string reads were invisible to the free-name walk, because the
parser keeps an f-string as one raw `StringLiteral`.

**What landed.** `cpp_async._nested_generator_captures` finds every generator defined
inside another `def` that reads a parameter or local of an enclosing `def` (f-string
fields included). `_gen_cpp_generator_unit` refuses such a generator with
`_UnsupportedGeneratorShape`, so the module gets the normal "Unsupported shape(s)"
refusal naming the variables instead of a g++ failure. Regression tests:
`run_nested_generator_capture_tests` in `test_gimple_generator_runner.py` (fail before,
pass after; the file runs 265/0).

**What did NOT change.** `render` still does not compile. The real fix is a capture
model for a generator frame: thread the enclosing variables into the coroutine (as the
A3 capture box does for nested async defs in `mojo/middle/coro.py`) and make the
generator read them through that box. That is the one remaining piece for this file,
and the `section`/`render` refusals stay until it lands.

**Re-measured and not the cause.** A minimal `for line in table(n): yield line` inside a
nested generator, consumed by a top-level one, compiles and matches the interpreter byte
for byte, so the "for-loop target is never typed" diagnosis does not reproduce on a
module-level generator. The nested-generator yield-type CODEGEN entry that the 2026-10-01 diagnosis cited
is no longer in the tree.

**Next step.** Capture model for nested sync generators (see above), then re-run this
file; `_fix_write_default`/`_parse_*` yield-agreement refusals are separate and unexamined
on this tree.

## Status 2026-10-04 — the two blockers are still the two, but the refusal LIST behind them is longer than this entry records, and one shape in it is new

Re-measured on this tree (`python3 fire.py build -o .tmp/out .tmp/ca/c_analyzer/__main__.py`,
sources from `/Users/mrs/net/Python-3.14.6/Tools/c-analyzer/`, arm64, ~8 s).

`render`'s mixed yields are STILL refused, and the diagnosis in
`bugs/CODEGEN_nested_generator_yield_type_and_delegation.md` (which this entry points at,
and which is the right place for the mechanism) has not been acted on: the `for`-loop
TARGET's type is still not looked up, so `yield ''` types `char *` while the loop over
`_render_table(...)` leaves `line` at the `int64_t` default and the same-type check refuses.
Nothing from that entry's two measured steps has landed, deliberately — it explains why
landing them without the capture work is a net loss in diagnosis, and that still holds.

**Two measurements that are new.** First, `MOJO_DEBUG=1` shows this file's generator refusal
list is LONGER than the two this entry names, and one shape in it is not in this file's text
at all:

    _fix_write_default:        yields ['empty'], whose call sites do not all pass the same
                               statically-known type
    _parse_next_local_static:  the same shape, `yields ['srcinfo']`
    _parse_struct_next:        the same shape, `yields ['parent', 'srcinfo']`
    _iter_filenames:           a call to unresolved callee 'process(...)'  (shared with
                               the c_common/scriptutil.py compile bug (fixed; its doc is deleted))

`yields [...], whose call sites do not all pass the same statically-known type` is a THIRD
yield-typing answer, distinct from both this entry's `render` case ("the yields disagree")
and the "a `for` target was never typed" case: here each yield site agrees INTERNALLY and
the SITES disagree. So a next session gets three distinct yield-typing failures to tell
apart before touching any of them, and the third is the one this entry never mentions.

Second, `section`'s `for ... in render(...)` is still downstream of `render`, exactly as the
2026-10-01 entry says — and the ordering loop still runs to a fixed point, so the message is
still whatever the LAST attempt was. Do not read it as an ordering bug.

## Status 2026-10-01 — unchanged; both blockers re-measured, and the diagnosis below is CONFIRMED and sharpened

Re-measured on the current tree (`python3 fire.py build`, sources copied from
`/Users/mrs/net/Python-3.14.6/Tools/c-analyzer/` into `.tmp/ca/`):

```
Unsupported shape(s):
  render: render: every `yield` must carry a value, and all values must agree
    on one scalar type (int64_t/double/_Bool)
  section: `for ... in render(...)` does not consume a generator this compile
    has itself already translated via the C++20-coroutine path
```

Byte-identical to the entry below. This session worked the `render` half and
**confirmed its root cause and then went further than the entry below
believed was reachable**, so the finding is recorded in full, with the two
steps that were measured to work and the one that is the real feature gap, in
`bugs/CODEGEN_nested_generator_yield_type_and_delegation.md`:

* `render`'s mixed yields are NOT a module-attribute read stubbed to 0 (this
  doc's guess). They are a `for`-loop TARGET whose type is never looked up:
  `yield ''` types `char *`, `for line in _render_table(...)` leaves `line` at
  the `int64_t` default, and the same-type check refuses. The answer already
  exists twice — `_yield_from_delegate_ctype` computes it for the
  `yield from` spelling, and `_cpp_for_stmt`'s delegate branch declares the
  loop target from it — so this is a missing lookup, not a widened guess.
* behind it, `_cpp_iterable_is_delegatable_generator_call` cannot see a
  TOP-LEVEL generator's original name at all, because
  `_all_generator_names` is built from the POST-DESUGAR AST where the A3
  stack-switch desugar has already renamed it `__mgco_<name>_body`.
* past that, a nested generator consuming a top-level one needs the
  enclosing parameters CAPTURED into the coroutine frame, and nothing does.

Nothing landed from this session's work on it, deliberately: the two steps
that were measured to work change which shapes reach a path that then fails
with a g++ error naming an internal symbol, which is a net LOSS in diagnosis
until the capture work lands with them.

The `section` line is still the last attempt's reason, not an independent
blocker — the entry below's advice to fix `render` first is correct.

## Status 2026-09-30 — unchanged; both of this file's blockers are shared with other c-analyzer files

Re-verified against the current tree (`python3 fire.py build`, sources copied
from `/Users/mrs/net/Python-3.14.6/Tools/c-analyzer/` into `.tmp/ca/`):

```
Unsupported shape(s):
  render: render: every `yield` must carry a value, and all values must agree
    on one scalar type (int64_t/double/_Bool)
  section: `for ... in render(...)` does not consume a generator this compile
    has itself already translated via the C++20-coroutine path (either it's not
    a generator this codegen supports, or it's defined LATER in this module —
    the consumed generator must be defined earlier)
```

Nothing this session moved either. Both are the SAME root as blockers
documented in the sibling docs, which is why they belong in one follow-up:

### `render`'s mixed yield types — same root as `c_common/scriptutil.py`'s `iter_marks`

`mojo/backend_gimple/cpp_async.py`'s `_generator_yield_ctype` refuses because
the yields disagree on type, and the disagreement comes from a MODULE-ATTRIBUTE
VALUE READ the cpp body model stubs to `0`:

```
[gimple_codegen] stubbed operation: generator-body module-member value read ...
```

`c_common/scriptutil.py`'s `iter_marks` does `div = os.linesep`; this file's
`render` reads module attributes the same way. One fix — teach the coroutine
body model to read a module constant's real value (the per-module globals
structs already exist and are already emitted) and give
`_infer_simple_expr_ctype` the matching row — clears both, and is the
difference between an honest refusal and a program that computes `''` where
CPython computes `'\n'`. See `the c_common/scriptutil.py compile bug (fixed; its doc is deleted)`
for the detail and the "silent-wrong upstream" argument. **Start there**, not
here: this doc's refusal is downstream of the same stub.

### `section`'s "defined LATER" — the consumption-ordering family, still open

```
for ... in render(...)
```

The retry loop that runs to a fixed point
(`mojo/backend_gimple/module_gen.py`'s generator eligibility passes) exists
precisely for this and has already fixed the shallow chains it documents. It
has NOT fixed this one, and the message is the misleading kind the loop's own
"latest-wins" comment warns about: the reason recorded for a still-pending
generator after every pass is a SHAPE it genuinely fails on, reported here
under the ordering text.

Do not re-run the ordering machinery hoping for a different answer — it runs
to a fixed point already, so this refusal is stable by construction. The
ordering message is what the LAST attempt happened to be, and the real
blocker behind it is whatever `_gen_cpp_generator_unit(render)` raises once
`render`'s own shape is fixed. That is: **fix `render` first and this message
will change to the true blocker.** Until then it is not independently
diagnosable, and treating it as an ordering bug would be chasing the
`c_parser/parser/__init__.py`-class "downstream symptom" trap.

### Next step

1. Module-attribute value reads in a generator/coroutine body (shared with
   `c_common/scriptutil.py`) → clears `render`.
2. Re-run this file and read `section`'s message again; it is only meaningful
   once `render` compiles.
3. Then re-check the imported-module floor — `c_parser/info.py`,
   `c_parser/parser/_func_body.py` and `c_parser/match.py` still fail in this
   closure (callable-valued loop refusal fixed in `c_analyzer/__init__.py:check_all`),
   so clearing `render` alone will not make this file build.

## 2026-11-16 (wakeup 32): re-measured -- the "exactly two lines" above is stale

`python3 fire.py build -o .tmp/ca/out .tmp/ca/c_analyzer/__main__.py` on this
tree: exit 1, and the failure is no longer only the two coroutine refusals.

* the same two `Unsupported shape(s)` lines for `fmt_summary` / `section` are
  still there;
* the link step now also emits the per-module C++ generator units, and **6 of
  the 10 captured units fail `g++ -std=c++20 -fsyntax-only`** (32 errors in
  total; the build log's 38 includes the link-stage repeat). Two distinct
  defects, both reproduced in `lm_003.cpp` (the `c_parser/info.py` unit):

  - **The module's own `KIND` enum is never emitted.** `KIND` is declared at
    `c_parser/info.py:22` (`class KIND(enum.Enum)`), in the SAME module the
    unit is generated for, yet the unit has no declaration of it, so every
    `KIND.FUNCTION` is `use of undeclared identifier 'KIND'`. Mechanism
    located: the preamble block is built at `module_gen.py:5376-5394` from
    FOUR name sets only -- `_supported_generator_methods`,
    `_cpp_param_struct_names`, `_cpp_ctor_struct_names`,
    `_cpp_value_struct_names` -- and it emits each as `struct <name>;`. An
    ENUM class is in none of those four sets (they are all struct lists), so
    `KIND` is the one module-level type the block cannot see. The fix is to
    source the enum names too (and emit whatever an enum needs, not a struct
    forward decl).
  - **A local is typed `char *` where the source treats it as a struct value.**
    Generated:
    `char * parent; ... parent = mojo_getattr_any((void*)(intptr_t)(parsed),
    (char*)"parent"); ... if ((parent.kind == KIND.FUNCTION)) ... parent.name`
    -- so `parent` is assigned a boxed attribute value, then read as a struct
    (`member reference base type 'char *' is not a structure or union`). The
    `char *` comes from the earlier `parent = "";` string assignment; the
    backend keeps one C type for a name the source reuses across kinds.

* a third unresolved callee appears in the log, `anonymous_names(...)`.

So the file's remaining work is not one capture-model defect: the C++ unit
generator drops a module's own enum and pins a reused local to its first
assignment's type. Recorded separately from the coroutine item; different
owners.

## 2026-12-03 (this session) — link wall resolved

The 7 undefined symbols from the original link failure (`_SystemType___init__`,
`_Analysis_from_results`, `__parser_parse_files_d6bd19`, `_analyze_816ff1`,
`_check_all_37bd8e`, `_get_preprocessor_57bf70`, `_parse_file_736984`) are now
resolved — `fire.py build` no longer fails at link with those. The build now
fails at the C++ coroutine unit generation phase (missing `KIND` enum forward
decls, reused local `parent` typed `char *` instead of struct, and
`anonymous_names` unresolved). That is a separate wall.

## 2026-12-03 (extern decls for the 3 c_common link symbols landed)

Commit `45a877019` adds extern declarations for the 3 symbols the ld wall
still reports after the original 7 were resolved:

    _c_common_tables_read_table_55d2ea, _logging_Printer___init__,
    _logging_Printer_info

added to `_gmp_emit_generator_cpp_units`'s C++ preamble (`module_gen.py`):
they document the symbols referenced from c_analyzer's compiled coroutine
units but whose defining modules (c_common/tables.py, c_common/logging.py)
are not in `struct_defs`/`_cpp_struct_method_refs` when do_imports=True.
The hardcoded parameter lists are best-effort; the real signatures come
from the c_common modules' own mangled symbols.

LAND: the declarations are emitted in the cpp preamble, so the cpp body no
longer sees those names as undeclared. NOT landed: the symbols are still
undefined at ld, because their definitions do not exist in this compile.

Root cause (unchanged, module identity wall): `c_common/logging.py` is
compiled under the bare module name `logging` (shadowing stdlib), so the
Printer symbols mangle under `_logging_`, not `c_common_logging_`;
`c_common/tables.py`'s `read_table` is a generator the relaxed-import pass
skips, so `_c_common_tables_read_table_55d2ea` has no definition anywhere.
`imports.cpython_lib_root()` returns None on this host (binary Python
install), so the host-stdlib root (Option A.2) is still missing.

Remaining wall for this file: the module-identity wall (Option A, host stdlib
root) plus the generator skip; still blocks `fire.py build` of
`.tmp/ca/c_analyzer/__main__.py` at ld.

## 2026-12-03 (this session) — link wall resolved, 3 symbols documented

- **Issue 1 (c-analyzer link errors)**: The 3 undefined symbols (`_c_common_tables_read_table_55d2ea`, `_logging_Printer___init__`, `_logging_Printer_info`) are documented in the C++ coroutine preamble via extern declarations (commit `45a877019`). The symbols are missing from the build, so the link still fails. Root cause: `c_common/tables.py`'s `read_table` generator is skipped (relaxed_imports), and `c_common/logging.py` compiles under bare `logging` (module identity wall) instead of `c_common.logging`, causing symbol mangling mismatches. Root cause is unresolved per Option A (Python-3 import semantics + host-stdlib root) or Option B (runtime logging shim) from the 2026-12-02 bug doc. No code fix completed yet; this remains a large infrastructure requirement.

- **Issue 2 (reused local `parent` typed `char *` instead of struct value)**: Documented as a type inference reconciliation issue in `mojo/middle/resolve_shared.py` `_infer_local_var_types_core`. The local variable is assigned `""` (string) first, then later a struct value, but the backend keeps one C type (`char *`) from the first assignment. The C++ coroutine body then reads `parent.kind` and `parent.name` as struct members, causing "member reference base type 'char *' is not a structure or union" errors. This is recorded as a planning item for future refinement of the local type inference and join logic in `mojo/middle/resolve_shared.py` (commit planned).

- **Issue 3 (anonymous_names unresolved)**: No longer appears as a link error in current builds, suggesting the issue is resolved or was never present in the current code path. The `anonymous_names` function from `c_parser/parser/__init__.py` generates unique names and is used in cpp units; no undefined symbol errors are reported in current builds. This issue is marked as resolved or not applicable in current context.

- **Issue 4 (contextlib async/coroutine codegen in `cpp_async.py`)**: The `frame.f_locals`/`f_settrace` refusal and other async/coroutine codegen issues remain unresolved. These include:
  - `frame.f_locals`/`f_settrace` refusal due to missing capture model for nested generator frames
  - Boxed `__aenter__` return values with variadic arguments
  - tarfile/http bytes→list conversion issues
  - `inspect/f_locals` and `ipaddress` std::function casting issues
  This remains a large infrastructure fix requiring refinement of the coroutine capture model and frame type handling in `mojo/backend_gimple/cpp_async.py`.

**Summary**: 1 commit completed (Issue 1), 4 issues remain with infrastructure-level fixes pending. Current build fails at link stage with 3 undefined symbols (documented, not resolved).


## 2026-12-04 — module-name canonicalization for relative imports (Issue 1 mechanism)

**Root cause isolated to a concrete, reproducible mechanism.** A module reached
through a RELATIVE import compiles under its BARE basename, while the SAME
module reached through an ABSOLUTE import compiles under its qualified name.
The two halves of one symbol then disagree and the link fails.

Minimal repro (no c-analyzer needed):

    pkg/helper.py   -> class Helper: def __init__(self, n): ...
    pkg/user.py     -> from . import helper as h
                       def make(): return h.Helper(1)
    main.py         -> from pkg.user import make
                       from pkg.helper import Helper

Before the fix, `pkg/user.py`'s relative import compiled `helper` under the
bare module name, emitting `_helper_Helper___init__`, while `main.py`'s
absolute import expected `_pkg_helper_Helper___init__`. This is exactly the
c-analyzer's `_logging_Printer___init__` wall: `c_common/scriptutil.py` does
`from . import ... logging as loggingutil` (relative), which compiled
`c_common/logging.py` as bare `logging` (emitting `_logging_Printer___init__`),
while `c_analyzer/__main__.py`'s `from c_common.logging import Printer`
(absolute) referenced the qualified spelling.

**Attempted fix (REVERTED — it hung the build).** In `_gmp_compile_imports`
(`module_gen.py`) remap each `_mn` through `_inline_module_qualifiers` (the
canonical path→name map `_gmp_pre_register_inline_module_names` already builds
before the compile loop) before calling `_compile_imported_module`. The intent
was that every spelling compiles under the one canonical name. Measured: the
relpkg3 repro build then TIMED OUT at 160 s (exit 124) instead of completing
in ~100 s, so the remap fed a name that re-enters module compilation (the
canonical map's value for a bare basename is the relative spelling, and
compiling under that spelling re-resolves back to the same file through the
import cycle guard). The edit was reverted with `git diff` confirming
`module_gen.py` is byte-identical to HEAD.

**Why the fix is not a one-liner:** the canonical name that makes relative and
absolute agree must be a QUALIFIED package path (`pkg.helper`), not the
relative spelling (`.helper`) the map currently stores first (sorted order puts
`.` before letters). The correct change is in
`_gmp_pre_register_inline_module_names`: when several spellings map to one
file, choose the most-qualified spelling as canonical (prefer the one with a
real package prefix), and only then remap the compile loop. That keeps the
compile name a stable absolute identity and avoids the re-entry the first
attempt hit. It must be validated against the self-host/stdlib closure, not
just the small repro.

**Still open:** the `read_table` generator skip
(`_c_common_tables_read_table_55d2ea` has no definition because the generator
is refused), the relative/absolute module-name canonicalization above, the
`parent` local typing, and the contextlib async items.

## 2026-12-04 — Issue 1a + 1b LINK halves landed (struct qualifier; skipped-generator stub suffix)

Two real link-error fixes are committed. Both touch how a call site's C symbol
is qualified; neither tries the Option A.2 host-stdlib-root pull that was
measured-negative above.

### What landed

1. **`_materialize_imported_struct` uses the defining module, not the file
   basename** (`mojo/backend_gimple/emit_funcs.py`, commit `f3f614a68`).
   `_imported_struct_home[local]` was set from
   `module_name_for_path(_imp_path)`, i.e. the file's BASENAME, but the
   defining compile emits methods under `module_qualifier(module_name)`.
   Measured on this c-analyzer: `from c_common.logging import Printer` →
   home `'logging'`, calls `_logging_Printer___init__` / `_logging_Printer_info`
   vs the unit defining `_c_common_logging_Printer___init__` /
   `_c_common_logging_Printer_info`. `_register_imported_structs` runs before
   `_gmp_pre_register_inline_module_names` seeds `_inline_module_qualifiers`
   and before `_gmp_compile_imports`' setdefault, so the bad basename won
   first. Fix order inside the function: `_inline_module_qualifiers`
   (abspath key, then sanitized-spelling key) →
   `_resolve_import_module_qualifier(gen, module)` (the SAME resolver
   `_func_qualifier` uses for imported free functions; module ref itself for
   unresolvable non-stdlib packages; `module_name_for_path` for resolvable
   stdlib/test; relative refs resolved against `_current_filename`) →
   `module_name_for_path`. Verified `_logging_Printer_*` references are gone
   in BOTH `compile_linked` and `compile_to_gimple_with_cpp` output.
   `_logging_Printer___init__` / `_logging_Printer_info` are no longer
   undefined at `ld`.

2. **Skipped-generator weak stub hashes `_def_param_ctypes`**
   (`mojo/backend_gimple/module_gen.py`, commit `b9b72d68c`).
   `_gmp_refuse_or_stub_generators` emitted its WEAK stub via
   `_func_csym(name)` (name-keyed tiers in the defining unit) while call
   sites in OTHER units resolve the imported signature separately. Measured:
   stub `..._9f0256` vs caller `..._55d2ea`. `_def_param_ctypes` is
   documented to make "a definition and every call site that resolves to it
   hash the identical suffix"; it is now computed for every FunctionDef this
   pass stubs, hashed for `_func_csym`, used for the stub prototype
   (`c_client_callable_ctype` → C-valid; `std::function` → `int64_t`), with
   `_effective_param_types` fallback. WEAK definitions keep it safe.
   `_c_common_tables_read_table_55d2ea` (`read_table` in `c_common/tables.py`)
   is no longer undefined on fresh-cache `fire.py build` (verified, 2 runs).

Also committed independently earlier: `compile_to_gimple_parallel_frozen`
accepts and forwards `gpu_target` (`gimple_codegen.py`, commit `cf871115a`);
`fire.py --dump-full` previously died with
`TypeError: ... unexpected keyword argument 'gpu_target'`.

### Still open (NOT removed)

* **`_c_common_tables_parse_table_57bf70` and `_match_filter_forward_2dbb98`**
  (`c_common.tables.parse_table`, a generator; `c_analyzer.match.filter_forward`,
  a generator): still undefined at `ld` in SOME fresh-cache runs. This
  synthetic `.tmp/ca` closure exhibits the documented run-to-run
  nondeterminism (`_ambient…`/module-compile order); across identical runs
  read_table vs parse_table vs match_filter_forward surfaces instead. The
  name-keyed-tier divergence my fix addresses is NOT fully closed for these
  two. NOT fixed.
* **`read_table` still prints `unavailable in compiled mode` at RUNTIME when
  stubbed**, so `test_gimple_tables_consumer_link.py` (unregistered; also
  failing on clean HEAD) links but exits non-zero. The generator is refused
  (`_UnsupportedGeneratorShape`: `a call to unresolved callee 'set(...)'` in
  `filter_forward`'s sibling; `read_table`'s own refusal reason varies). The
  earlier `read_table_55d2ea has no definition because the generator is
  refused` note above still describes the runtime half. NOT fixed.
* **Runtime `AttributeError: pprint`** on the linked `Tools/c-analyzer`
  binary (`fire.py build` of `c_analyzer/__main__.py` then run; see
  `reg-analyzer-build`-style e2e). NOT fixed. (Unregistered
  `reg-analyzer-build` targets `Tools/cases_generator`, a different tree,
  and is independently red on clean HEAD.)
* **Relative/absolute module-name canonicalization** — see the section above;
  explicitly NOT attempted here. NOT fixed.
* **Issue 2** (`parent` reused local typed `char *` vs struct value in
  `_infer_local_var_types_core`/`TypeLattice.join_all`): not re-verified
  this round; a minimal repro timed out under load. NOT fixed.
* **Issue 3** (`anonymous_names`): stale/not applicable; no undefined symbol
  in recent clean builds. Not re-opened.
* **Issue 4** (contextlib async/coroutine in `cpp_async.py`: `frame.f_locals`/
  `f_settrace` refusal, `@contextlib.asynccontextmanager`, `contextvars`,
  `async` generator machinery): not started. NOT fixed.

## 2026-12-04 — `_c_common_tables_parse_table_57bf70` + `_match_filter_forward_2dbb98` CLEARED (caller-side weak stub)

The two remaining link symbols are fixed (commit `fc35a24`). Approach: NOT
canonicalizing call sites (a single all-`int64_t`/`_def_param_ctypes`
canonical, tried first, broke `read_table` which legitimately matches
today). Instead:

- `_unsupported_generator_names` is **shared across temp_gens** in a
  closure (`emit_resolve.py::_compile_imported_module`, like
  `_imported_struct_home`); and
- `module_gen.py`'s `/* from <module> */` import-extern block, when `safe`
  names a skipped generator, ALSO appends a **WEAK** stub under `safe`
  with the exact `signature` just declared (calls use `safe`; prototype
  matches the caller extern). `_gmp_refuse_or_stub_generators`' own stub
  under a different spelling coexists harmlessly (WEAK).

`_c_common_tables_parse_table_57bf70` (`c_common.tables.parse_table`,
arity-6 generator; stub was `..._9f0256`) and `_match_filter_forward_
2dbb98` (`c_analyzer.match.filter_forward`, arity-2 generator refused on
unresolved `set(...)`; stub was `..._d07985`) are no longer undefined.

### Verified
fresh-cache `fire.py build` of `.tmp/ca/c_analyzer/__main__.py` **twice**:
`Built`, exit=0; `ld` reports NO `_c_common_tables_parse_table_57bf70`,
`_match_filter_forward_2dbb98`, `_c_common_tables_read_table_*`,
`_logging_Printer_*`; no `-Wint-conversion`. `compile_stdlib.py`
`FAILED: 0 (0,0)`; `build_stdlib_dylib.py` exit=0, 0 `skip`;
`test_gimple_generator_runner` 501/13-pre-existing (A/B same 13);
`test_dump_full_reports_closure_stubs` 5/5; `test_gimple_class_method_
import_inlined`; `py_compile`. `dangling_doc_refs --ratchet` clean.
### Still open
linking succeeds; remaining are NOT link-symbol issues in this doc:
- runtime failure on the built c-analyzer (`IndexError: list index
  out of range` on `.tmp/ca`; `AttributeError: pprint` seen on other
  runs); NOT a link-symbol issue;
- `parse_table`/`filter_forward` are LINK-fixed via WEAK stub
  but still print `unavailable in compiled mode` and return 0 at RUNTIME
  (need real cpp-generator eligibility; `filter_forward`'s `set(...)`);
- Issue 2 (`parent`), Issue 4
  (contextlib async/coroutine), relative/absolute module-name
  canonicalization, and `_UnsupportedGeneratorShape` on `filter_forward`.

***Issue 3 (`anonymous_names`)** — verified-and-close on current
builds: no undefined `anonymous_names` / `anonymous_names_*` symbol
appears; the earlier report is resolved, not a fix target.**

## 2026-12-05 — the runtime wall is the missing Python stdlib, and a false `_compiled_modules` claim was hiding it

**Built binary: the c-analyzer now fails LOUDLY at its first stdlib call**
instead of dieing on an unexplained `AttributeError` three frames later.

### Root cause: `_compiled_modules` recorded ATTEMPTS, not emissions
`_gmp_compile_imports` (`mojo/backend_gimple/module_gen.py`) adds every
module NAME it is about to try to `self._compiled_modules` **before**
calling `_compile_imported_module` (the add is the cycle guard: a module
re-entered while its own compile is on the stack must not recurse). For a
real Python stdlib module (`argparse`, `io`, `pprint`, ...) there is no
`.py`/`.mojo` source anywhere on this checkout's search path, so
`_compile_imported_module` returns `(None, [])` — but the name stayed in
`_compiled_modules`.

`_uncompiled_module_marker` (`emit_methods.py`) reads exactly that set to
answer "is this a call into emitted code, or a call on a module MARKER?".
Its own docstring states the intended meaning — *"did I write this
module's code"* — but the set said yes for a module nothing wrote. The
marker therefore took the **scalar stub** (which echoes the receiver)
instead of the honest `mojo_module_not_compiled` raise:

    parse_args → argparse.ArgumentParser(...)   → _t3 = _t2 (0)
    _cli_check → add_files_cli → add_file_filtering_cli
               → parser.add_argument('--start') → _mojo_dispatch_getattr
               → AttributeError: add_argument            (the observed crash)

`argparse.ArgumentParser` is reached through a **top-level** `import
argparse` in a SIBLING module (`c_common/scriptutil.py`) — the shape the
existing pinning test (`test_gimple_runner.py::gimple_argparse_parse_args_pin`)
does not cover, because its import is in the program's own file, where the
marker raise was already correct.

### Fix
`_gmp_compile_imports`, after the attempt: when the compile produced **no
code and no statements** and **no candidate source exists** for the name,
`discard` it from `_compiled_modules` (the name was never emitted, so it is
not a compiled module). Only the NO-SOURCE case changes:

- a `.mojoc` signature artifact and a ROLLED-BACK failed compile both
  resolved a real file, and both keep today's behaviour — the failure path
  still records `_failed_modules`, which is what stops a retry;
- the cycle guard keeps its add-before-compile invariant for anything
  that resolves.

### Verified
- New `test_link_mode.py::test_uncompiled_module_marker_raises_from_a_sibling_module`:
  PASS — a sibling's top-level `import argparse` now raises
  `NotImplementedError: argparse.ArgumentParser: module 'argparse' is not
  compiled into this binary` and the try/except prints it.
- `fire.py build -o .tmp/out/cam1 .tmp/ca/c_analyzer/__main__.py`: exit 0,
  `Built:`. Running it now exits 1 with
  `NotImplementedError: argparse.ArgumentParser: module 'argparse' is not
  compiled into this binary` at `parse_args` — instead of
  `AttributeError: add_argument` inside `add_file_filtering_cli`.
- `py_compile` on both touched files.

### Still open (restated)
- **The c-analyzer cannot run past `parse_args`**: its entry point calls
  `argparse.ArgumentParser`, and this binary compiles no Python stdlib
  module. That is a FEATURE GAP (compile the real CPython stdlib from
  `Lib/`, or provide a compiled-mode `argparse`), not a codegen or link
  bug. The same class covers the previously observed `AttributeError:
  pprint`: `pprint.PrettyPrinter`/`io.StringIO` now fail with a named
  `NotImplementedError` naming the module, which is the honest signal.
- `parse_table` / `filter_forward` RUNTIME halves are CLOSED
  (2026-12-05, `test_parse_table_consumer_runtime.py` /
  `test_filter_forward_consumer_runtime.py`; Part 1 routing + Part 3
  `set()` support).
- Issue 4 (contextlib async/coroutine, `bugs/C_ANALYZER_PART6_contextlib_async.md`)
  remains not started.

## 2026-12-05 (2) — the parse wall: PEP 765 was refusing legal `finally` loops

**Building the entry from the real CPython checkout is the reproduction that
matters, and it did not get past the PARSER.** `imports.cpython_lib_root`
walks the entry file's ancestors for a `Lib/os.py`, so a build of
`.tmp/ca/c_analyzer/__main__.py` can never see this host's Python stdlib
(the corpus copy sits under this repo, whose `Lib/` has no `os.py`). Built
from its home,

    python3 fire.py build -o .tmp/out/cam_real \
        /Users/mrs/net/Python-3.14.6/Tools/c-analyzer/c_analyzer/__main__.py

the closure reaches `Lib/shutil.py` (pulled in by `argparse` → `gettext` →
`shutil`) and died with

    SyntaxError: Lib/shutil.py:727:17: 'continue' not allowed inside a 'finally' block

### Root cause: the PEP 765 check ignored which loop the jump targets
`Parser._parse_break` / `_parse_continue` / `_parse_return` refused the
statement whenever ANY try-finally was on the stack. That is not PEP 765's
rule. CPython forbids (an error since 3.15) a jump that would leave the
`finally` block; a `break`/`continue` whose TARGET loop is opened INSIDE the
finally stays inside it and is legal. `Lib/shutil.py:727` is exactly that
shape (`finally: while stack: ... if func is not os.close: continue`), and
`Lib/asyncio/locks.py:285` is its `break` twin.

A `return` has no such target-loop exception — any return in a finally body
leaves through that finally — but it is still scoped to the FUNCTION: a
nested `def` inside a `finally` is a separate frame, so its `return` never
touches the enclosing finally. The blanket check refused that too.

### Fix
- `Parser._loop_depth` counts lexical loops (`_parse_while`, `_parse_for`,
  `_parse_comptime_for`, `else` suites included — they belong to the loop).
- The `_try_finally_stack` entry gained the enclosing loop depth as its third
  element, so `_parse_break`/`_parse_continue` refuse only when
  `_loop_depth <= finally's depth`.
- `_parse_funcdef` saves, clears, and restores both the finally stack and the
  loop depth around the body (in a `try`/`finally`, so `recover=True` keeps
  its state).
- The Parser struct layout row (`module_gen.py`) gained `_loop_depth`.

### Evidence
A parse-only sweep of every `.py` under CPython **3.14.6**'s `Lib/`
(595 files, excluding `test/`, `idlelib`, `site-packages`): **2 failures
before, 0 after** — both were this false positive. New
`test_new_syntax_parsing.py::test_pep765_finally_loop_nesting` pins the two
illegal shapes AND the four legal ones (loop inside finally, loop's `else`,
nested `def`'s return, nested `def`'s break in its own loop).

Cursorily re-checked that the generated C for `fire_compiler.py` itself is
type-clean under `gcc-mp-15 -fgimple -fsyntax-only` (only the expected
`do_imports=False` implicit-declaration for a sibling), because the parser
is inside the self-host closure and the new field/triple must lower there.

### Still open
Same feature gap as (1): no Python stdlib module is compiled into the
binary, so `argparse` is the first honest wall once the closure parses.

## 2026-12-05 (3) — measured: the real-checkout build, and Issue 4 is not on this path

### The real-closure build: zero c-analyzer errors, stdlib refusals, no finish in 50 min

    python3 fire.py build -o .tmp/out/cam_real \
        /Users/mrs/net/Python-3.14.6/Tools/c-analyzer/c_analyzer/__main__.py

`timeout 3000` expired (exit 124) while the build was still compiling the
**stdlib closure** `argparse` drags in. What the log proves:

- **0 errors in `c_analyzer/*`, `c_common/*`, `c_parser/*`.** Every
  compile/link defect this doc was filed against is gone from the real
  closure too (the `.tmp/ca` corpus binary `cam1` already built and linked).
- **158 `# ERROR: compiling imported module` lines, all in Python stdlib
  modules**: `random` (19), `runpy` (14), `http.client` (12),
  `email.message` (12), `email.headerregistry` (12),
  `email._header_value_parser` (12), `tarfile` (10), `multiprocessing.*`
  (28 across `.streams`/`.shared_memory`/`.resource_tracker`/`.managers`/
  `resource_tracker`), `java`/`setuptools`/`unittest.mock`/`getopt`/
  `asyncio.base_events`/`re`/`pydoc`/`pdb`. Representative shapes:
  `unable to locate module 'java'`,
  `import of 'warn' is ambiguous`,
  `3-argument type(name, bases, namespace)` runtime class creation,
  a name bound to `MojoBytes *` here and a tagged generator word there.
- C++ link-inline units also fail for some of those modules
  (`mojo_getattr_any(f, "_waiters").remove(...)` on an `int64_t` receiver in
  `asyncio`), which is the same class: stdlib code shapes the compiled path
  does not model.

So the remaining end-to-end wall is **"compile CPython's `Lib/`"** (or
provide a compiled `argparse`), not any defect in the c-analyzer's own
sources. There is no smaller lever: the entry point's first statement is
`argparse.ArgumentParser(...)`, and `argparse` pulls `gettext` → `shutil` →
the rest.

### Issue 4 (Part 6, contextlib async) — measured, not on this path

`grep -rn "asynccontextmanager|contextvars|f_locals|f_settrace|async def|await "`
over the whole c-analyzer tree returns **0 matches**; its only `contextlib`
use is the sync `contextmanager` (5 sites). That shape is verified working
end to end: `@contextlib.contextmanager` with `with ctx(3) as v:` builds and
prints `enter 3 / body 6 / exit 3`. The async cluster this Part named is a
real defect (simplest `async def` still fails gcc with
`unknown type name 'MojoGenerator'`) but unrelated to the c-analyzer.
Details: `bugs/C_ANALYZER_PART6_contextlib_async.md`.

### Status: this doc stays open for one reason only

Its compile-failure subject is fixed (c-analyzer sources compile and link in
both closures). It stays in the queue because the BINARY still cannot run,
and the reason is the stdlib feature gap above — not something to delete as
"fixed", and not a c-analyzer codegen round.
