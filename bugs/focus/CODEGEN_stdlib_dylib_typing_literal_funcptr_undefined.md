# Stdlib dylib exports an undefined `_typing_Literal`; every program aborts at load

Filed 2026-12-13 by the rescue lane `fix-rescue-codegen-nested-bracket-generic-call-stubs-to-zero`.

## Symptom

The nested-bracket regression test `test_elaboration_recursion_diagnostic.py::
test_nested_bracketed_call_in_instantiation_is_materialized` fails on current
master. The build succeeds (rc 0), but the produced binary aborts at load:

    dyld[...]: symbol not found in flat namespace '_typing_Literal'
    Abort trap: 6        (exit 134)

Repro (`.tmp/repro/t.mojo`, the test's own source):

    def ident[n: Int](x: Int) -> Int:
        return x + n

    def wrap[i: Int](x: Int) -> Int:
        return ident[7](x) + i

    def main():
        print(wrap[1](5))

    python3 fire.py build t.mojo -o t && ./t     # expect 13

## Measured

| tree | `fire.py build` | run |
|---|---|---|
| master `764f7f2ae` (fresh detached checkout) | rc 0 | prints `13`, exit 0 |
| master `eb9d35f3d` (fresh detached checkout) | rc 0 | aborts, `_typing_Literal` not found |
| master tip `beca55934` | not re-measured | the `eb9d35f3d` result was measured at the time of writing; re-check before fixing |
| branch `8dc2b48b6` (pre-reset rescue tip) | rc 0 | prints `13`, exit 0 |
| master `7db3febb0` (fresh worktree; re-measured 2026-12-13, lane a20n28) | rc 0 | aborts, `_typing_Literal` not found (exit 134); with the 2026-12-12 `build/` dylib from the main tree swapped in after the build, the same binary prints `13`, and the two-level / concrete cases print `37` / `121` |

The named nested-bracket test passes at `764f7f2ae` and fails at `eb9d35f3d`
and at `7db3febb0` — at the run step only (build rc 0). So the nested-bracket
code path is not the regression: with a pre-regression dylib the HEAD-built
binaries print `13` / `37` / `121`, exactly the CPython answers (stub-to-zero
would print `1` in each case). The failure is a link-time symbol problem in
the stdlib dylib that every program binds to.

## Where the undefined symbol lives

In the `eb9d35f3d` checkout — and identically in the freshly built dylib at
`7db3febb0` (`nm -u` shows `U _typing_Literal`; `nm` shows
`d __funcptr_typing_Literal`; the 2026-12-12 main-tree dylib has neither) —
`build/libmojostdlib.arm64.dylib` (rebuilt by the build) contains:

    U _typing_Literal                       (undefined reference)
    d __funcptr_typing_Literal              (defined data: a function pointer)

The binary's rpath points at that dylib, so the flat-namespace bind fails
when the program loads. The `build/` dylib from the branch tree (older base,
which predates `ffedede62`) has neither symbol. The name is the mangled form
of a Python-level `typing.Literal` that the monolithic dylib references as a
value. I have not yet traced which compiled module emits that reference; the
bisect below is meant to find it.

## Bisect status (NOT yet closed)

- Known good: `764f7f2ae` (repro prints 13).
- Known bad: `eb9d35f3d` (aborts).
- Candidate: `ffedede62` "COMPILE_FAIL summarize_stats round 7 checkpoint
  (PARKED): argparse into monolithic dylib" lies between them and touches
  `build_stdlib_dylib.py`, `mojo/middle/types.py`, `emit_resolve.py`.
- The build at `ffedede62` did not finish inside a 580 s cap on a loaded
  machine, so the candidate is UNPROVEN. Do not treat it as the culprit
  until a longer build confirms it.

## Ruled out

- The nested-bracket fix. It is present and passing at `764f7f2ae`, and at
  `7db3febb0` the HEAD-built binaries print `13` / `37` / `121` once bound to
  the pre-regression (2026-12-12) dylib (lane a20n28, 2026-12-13).
- A stale or shared cache. Both trees were built fresh in detached
  checkouts with separate `build/` dirs. (The `.gmojo` CAS is shared, but
  content-keyed.)

## Exact next step

1. Build the repro at `ffedede62` with a longer timeout, run in the
   background, under `tools/memslot.py --gb 8`:
   `git worktree add --detach .tmp/bisect ffedede62`, then
   `python3 fire.py build t.mojo -o t && ./t`.
2. If it aborts with `_typing_Literal`, build `ffedede62^` the same way.
   If that one prints `13`, `ffedede62` is the culprit: then inspect
   `build_stdlib_dylib.py`'s argparse path and the `mojo/middle/types.py`
   change in that commit.
3. Fix at the cause: a `typing.Literal` value inside the monolithic dylib
   must either be defined or not referenced as a function pointer. Do not
   stub the symbol or drop `argparse` from the dylib to make the test pass.
4. Pin with the named test, which fails before the fix and passes after.

Related but NOT the same bug: the stdlib-dylib lazy-undefined-references
work is claimed by lane `a20c-8`. Coordinate with it before editing the dylib
link path, since both concern undefined references from the stdlib dylib.

## Status

- 2026-12-13 (lane a20n28, LAND disposition of the rescue branch): the
  nested-bracket branch code is superseded on master (the fix landed as
  `c69448afe`; the branch-only tests were pinned by `9db1f25d6`) and is
  dropped; this doc — the rescue tip's only unlanded content — is landed by
  ADAPT so the `_typing_Literal` regression record survives. Re-measured at
  master `7db3febb0` in a fresh worktree: `test_elaboration_recursion_diagnostic.py::test_nested_bracketed_call_in_instantiation_is_materialized`
  builds rc 0 and aborts at run with `_typing_Literal` not found; the dylib
  built at HEAD carries `U _typing_Literal` + `d __funcptr_typing_Literal`;
  HEAD-built repros print `13` / `37` / `121` with the pre-regression dylib
  swapped in. The bisect above is still the next step; this bug remains open
  and is NOT fixed by the commit that lands this doc.
- 2026-12-13 (lane a20n58-codegen-stdlib-dylib-typing-li, branch
  `work/a20n58-codegen-stdlib-dylib-typing-li`): PARTIAL fix landed in this
  commit; the doc stays open. Bisect candidate `ffedede62` confirmed by
  locus (not by building `ffedede62^`): it adds `_colorize` to
  `CPYTHON_DYLIB_MODULES`, and host Lib `_colorize.py` line 12 spells
  `type BackgroundStyle = Literal["dark", "light"]`. The parser reads that
  as a stray `type` expression plus `BackgroundStyle = Literal[...]`, and
  lowering the subscript read the typing-imported `Literal` as a callable
  VALUE, registering `typing_Literal` in `_funcptr_builtins_needed` — the
  data-relocation funcptr static against a symbol no dylib TU defines.
  Landed:
  1. `mojo/backend_gimple/emit_calls.py` `_lower_subscript`: a typing-home
     `Literal[...]` (bare via `_top_from_import_homes`/`imported_symbols`,
     or `typing.Literal` qualified) answers the inert placeholder word
     WITHOUT lowering object or index — no extern, no funcptr static.
     A user-defined `Literal` generic still instantiates (verified).
  2. Removing the dyld abort unmasked the next load-time defect in the
     same TU: `_colorize`'s top level iterates
     `ANSIColors.__dict__.items()`. Fixed in `module_gen.py`: per-struct
     `__dict__` arms in `_gmp_class_attr_reader_arms` (class-body
     attribute words only — methods/dunders NOT included), unconditional
     (under `emit_struct_defs`) register-classes/reader emitters, and
     explicit registration calls from `<mod>_toplevel_ctor` before the
     top-level body (the Mach-O aggregator measured on `_colorize.o`
     runs the toplevel ctor BEFORE both registration ctors; the
     str-pool precedent in `_gmp_emit_toplevel_function`).
  3. `runtime/fire_runtime.c` `_class_lookup`: consult classattr readers
     before the missing-record bail.
  4. Pin: `test_p10_typing_literal_subscript_emits_no_undefined_funcptr`
     in `test_stdlib_dylib_lazy_undefined_refs_probes.py` (compiles host
     `_colorize.py` through the dylib per-module path; asserts no
     `typing_Literal`, the `__dict__` arm, and ctor registration order).
  Measured after the fix: pre/post `nm` on the `_colorize` object and on
  the full driver-built dylib — `U _typing_Literal` and
  `d __funcptr_typing_Literal` both gone (only weak `_typing_init`
  remains). The repro binary now LOADS past dyld binding and reaches
  `__colorize_toplevel`, where it dies on the NEXT defect: `Unhandled
  exception: AttributeError: __dataclass_fields__` via
  `_colorize_Theme_no_colors` → `_colorize_Argparse_no_colors` →
  `_mojo_dispatch_getattr` during `__colorize_toplevel` (dataclass
  `__dataclass_fields__` registration for the compiled Theme/dataclass
  classes — investigate where compiled dataclasses register that
  attribute and why dispatch getattr on it raises). The named test
  `test_nested_bracketed_call_in_instantiation_is_materialized` builds
  rc 0 and fails at run with that same AttributeError (no longer the
  dyld abort). Also measured: the `argparse` TU gcc skip
  (`_mojo_cb_*_expand_help_colorize` undeclared) is identical at base
  `c702cbcfd` in a fresh worktree — pre-existing, skip count unchanged
  (1 module skipped in driver dylib builds before and after).
  Verification: p10 probe passes; `python3 tools/suite.py stdlib` exit 0
  re-run after all changes (stdlib-syntax passed, peak 4.4 GB;
  stdlib-dylib disabled-known); `test_casesgen_dataclass_ctor_literal_union.py`
  passes. Done-when for full fix: `_colorize` top level completes
  (dataclass-fields defect above, then `Theme()`/`set_theme` at import),
  repro prints `13`, named test passes — then delete this doc.

### Status 2026-12-15 (GIR build lane, `gir-build`)

Independent finding on the same symptom: the host `python3` is 3.15.2, whose `_colorize.py`
carries a PEP 695 `type BackgroundStyle = Literal[...]` statement. The parser evaluated it
eagerly at module init, which is where `typing.Literal` was referenced as a function value.
`fire_compiler.py` now parses `type NAME[...] = expr` as a lazy alias (`is_type_stmt`, not
evaluated at init; covered by `test_gir_build_gimple_operands.py`). With it, `test_tsolve.py`
passes (the four ErasedAdoption/ErasedGetitem tests that aborted at load).
`build_stdlib_dylib.py` also leaves `_colorize` and `warnings` out of the driver dylib when
`argparse` does not compile, so the compiled `_colorize` top level (the `__dataclass_fields__`
defect recorded above) is not reached. That is a workaround for the load abort, NOT the fix
for the dataclass-fields defect: the done-when above is unchanged, so this doc stays.
- 2026-12-14 (lane a20n354-codegen-stdlib-dylib-typing-li, branch
  `work/a20n354-codegen-stdlib-dylib-typing-li`): PARTIAL fix landed in this
  commit — the first bounded slice (p13a) of the remaining sequence
  recorded in the sibling LAND doc's a20n348 Status; the doc stays open.
  Landed, adapted to current master (not cherry-picked from the subject
  branch, whose p13 predates master's dyn-word split):
  1. `runtime/fire_runtime.c` + `.h`: `_thread` lock handles
     (`mojo_lock_new`/`mojo_is_lock`, `acquire`/`release`/`locked`/
     `__enter__`/`__exit__` bound methods) and `_contextvars.ContextVar`
     handles (`mojo_contextvar_new`/`mojo_is_contextvar`, `get`/`set`/
     `reset` over one live value), registered-handle discipline with
     magics above the struct-tag range; bound in
     `_mojo_builtin_method_attr`, excluded in `mojo_boxed_is_str`.
     `mojo/middle/rt_sigs.py` regenerated (+4 signatures); header-scan
     census re-synced via the sanctioned `--fix` (fire_runtime.h
     1103 -> 1107 declarations; the five census-owned files).
  2. `mojo/backend_gimple/emit_methods.py`: in `_lmc_scalar_receiver`'s
     marker-module section (site re-checked after the class-ref dyn-split
     exclusion landed), `_thread`/`threading`
     `RLock`/`Lock`/`allocate_lock` -> `mojo_lock_new()` and
     `_contextvars.ContextVar(name)` -> `mojo_contextvar_new(name)`.
     Plus the adaptation master's split forces: a handle arm in
     `_lmc_dyn_word_container_split` (run-time `mojo_is_lock`/
     `mojo_is_contextvar` test -> `_lmc_dyn_object_call`). Measured
     need: `with lock:` already dispatched and worked, but direct calls
     (`lock.locked()`, `cv.set(7)`) took the container arm's scalar echo
     and answered the receiver/0 in a built binary, although the same
     shapes dispatched correctly in a single-TU compile. Non-handle
     words fall through every existing arm unchanged.
  3. `mojo/backend_gimple/emit_exprs.py`: `sys.flags.<flag>` arm in
     `_lower_MemberExpr` (int fields -> 0, subject table verbatim, plus a
     locally-binds guard); master's `sys.modules`/`sys.warnoptions` arms
     kept as-is.
  4. Pin: `test_p13a_lock_contextvar_sysflags_lowering` in
     `test_stdlib_dylib_lazy_undefined_refs_probes.py` (construction
     lowering, no `mojo_module_not_compiled`, and the handle-arm
     dispatch shapes for direct method calls).
  Measured: p13-shape repro fails on the branch base (all three shapes
  missing, 2 `mojo_module_not_compiled`) and passes after; a built
  program exercising `sys.flags`, `locked`/`acquire`/`release`, `with
  lock:`, and ContextVar `set`/`get`/`reset` prints `0 0 0 42 7 0` and
  exits 0 (before items 2's split arm it printed the lock handle's
  address for `locked()` and 0 for the post-`set(7)` `get()`); the
  runtime handles in isolation against the built dylib answer
  correctly including across a forced GC. Verification: p13a pin pass,
  p10 probe pass, `test_runtime_header_scan.py` 102 passed / 0 failed
  after `--fix`, `python3 tools/suite.py stdlib-syntax` exit 0,
  runtimediff job pass; dylib skip count unchanged — a driver build of
  the same program in a fresh detached worktree at the branch base and
  with this slice both skip exactly `_colorize` and `argparse` (2
  modules, 1 companion left out), so the slice adds no skip.
  Remaining for the full fix: the module-object registry (steps 1-rest
  and 2 of the a20n348 sequence: `mojo_register_module_object`,
  per-module accessors over live globals, replacing the seeded-null
  `sys.modules` stub), `_py_warnings` dylib membership with the
  path-anchored Lib-relaxed rule (step 5), and the full p13 pin; the
  done-when above and the LAND doc both stay until those land.
- 2026-12-14 (lane a20n367-codegen-stdlib-dylib-typing-li, branch
  `work/a20n367-codegen-stdlib-dylib-typing-li`): PARTIAL fix landed in this
  commit — step 5 of the recorded sequence plus the full p13 compile-side
  pin; the doc stays open. Reconciled first: the registry slice is already
  on master (`df3913047`, code `38acff983`) and the lock/contextvar/
  `sys.flags` slice above is on master (`13aefc1d3`, code `fdadb0470`), so
  the next bounded step was `_py_warnings` membership, not more registry
  wiring. Repro on the branch base (memslot gb8): `_py_warnings` is not a
  `CPYTHON_DYLIB_MODULES` member, is absent from `stdlib_modules()`, and
  `compile_module_to_c` on the host Lib file raises `RuntimeError` on its
  nested generator (`_warn_unawaited_coroutine__extract__esc`). Landed,
  adapted from subject-branch `28fe34b73`'s build_stdlib_dylib half:
  1. `build_stdlib_dylib.py`: `'_py_warnings'` appended to
     `CPYTHON_DYLIB_MODULES`; the Lib-anchor search factored into
     `_cpython_lib_roots()`; new `_is_cpython_lib_file(path)`
     (realpath-anchored under a Lib root, both spellings); and
     `compile_module_to_c`'s `relaxed_imports` is now the env
     `MOJO_DYLIB_RELAXED=1` OR `_is_cpython_lib_file(path)` — real Lib
     files only, so synthetic `.py` probes still refuse (pinned by
     `test_dylib_generated_cpp_refusal.py`, still passing).
  2. Pin: `test_p13_warnings_load_chain_has_no_bare_marker_dispatch` in
     `test_stdlib_dylib_lazy_undefined_refs_probes.py` — membership +
     path rule (real Lib file True, same-named synthetic False), the
     `warnings` module-object shapes, `_py_warnings` defining
     `_set_module`/`_processoptions`/`_setup_defaults`, and its toplevel
     carrying `mojo_lock_new ()`, the `sys.flags` constant and
     `mojo_contextvar_new` with no `mojo_module_not_compiled`.
  Measured after (all memslot gb8): p13 pin pass; p13a lock/module pins
  pass; p10 probe pass; refusal test pass; the nested-bracket named test
  passes (prints 13); `python3 tools/suite.py stdlib-syntax` exit 0
  (1 passed, peak 4.4 GB); `test_runtime_header_scan.py` passes (no
  runtime headers changed, so no census `--fix` owed); a forced driver
  rebuild (`fire.py build` of a trivial program, dylib deleted first)
  skips exactly `_colorize` and `argparse` (2 modules — the recorded
  baseline, unchanged) with 2 companions left out (`warnings` +
  `_py_warnings`, up from 1 by design: both now compile but are left out
  while the `argparse` anchor TU still gcc-skips, pre-existing), and the
  built binary prints 13 and exits 0. Remaining: the p11/p12 pins (LAND
  step 6, neither on master), the run-side proof inside the monolithic
  dylib (gated by that same pre-existing `argparse` TU gcc skip), then
  step 7's deletion of this doc and the LAND doc in one commit.
- 2026-12-14 (lane a20n378-land-codegen-stdlib-dylib-typi, round 5, branch
  `work/a20n378-land-codegen-stdlib-dylib-typi`): PARTIAL — the `argparse`
  TU gcc skip that gated step 7 is cleared; the doc stays open. Landed
  in `8650d45c4` (`mojo/backend_gimple/emit_methods.py`): typed and
  class-ref calls to methods inherited from a base the inheritance merge
  could not graft (both `_ActionsContainer(object)`/`ArgumentParser` and
  `ThemeSection(Mapping[str, str])`/sections abort the merge incomplete)
  composed phantom `<Subclass>_<method>` symbols no TU defines —
  7 sites in `argparse`, 14 in `_colorize`, measured this round.
  `_lmc_defining_struct` now resolves the defining struct through
  `_struct_bases` and both call paths bind to it (guard: signature
  candidates / method-name registration / home sigs, never
  `func_return_types`, which registers subclass keys for methods never
  emitted under the subclass name). Measured (memslot gb8): both TUs
  gcc rc 0; full driver 253 modules, 0 skips (temp-worktree baseline at
  `f0b0b3b5f`: exactly `_colorize` + `argparse`), companions in link,
  no `U _typing_Literal`; pin
  `test_p14_inherited_method_calls_bind_to_defining_struct`;
  `test_gimple.py` 500/0; `tools/suite.py stdlib-syntax` exit 0,
  `FAILED: 0 (0 expected, 0 unexpected)` unchanged; header scan 102/0.
  Run-side: a linked binary loads with every companion toplevel
  (`_colorize`'s `Theme.no_colors()` chain completes) and prints `13`
  for the nested-bracket shape. Remaining run-side loci (exact next
  steps, in order): (1) client-TU `warnings` calls — `warnings.simplefilter`
  takes the module-not-compiled marker stub (re-exported `_py_warnings`
  free-function home unresolved in link mode) and the
  `sys.modules["warnings"]` handle misses from-imported names
  (`filters` absent from warnings' globals struct/accessor);
  (2) `ArgumentParser(...)` construction dies at the
  `conflict_handler=''` cross-unit bound-call kwargs locus recorded in
  `the a20n467 summarize_stats compile-fail fix (5d928abd1 bound-call default padding; doc deleted on close)`. Done-when
  unchanged: full run-side p13, then delete this doc and the LAND doc
  together with the ratchet.
- 2026-12-14 (lane a20n382-land-codegen-stdlib-dylib-typi, round 6, branch
  `work/a20n382-land-codegen-stdlib-dylib-typi`): PARTIAL — locus (1) of
  the round-5 remainder landed; the doc stays open. Client-TU
  `warnings.simplefilter(...)` now resolves the `_py_warnings` re-export
  home in link mode (host Lib roots appended in candidate paths for
  dylib-member names only, `emit_resolve._dylib_member_host_roots`) and
  lowers to the definer's extern instead of the module-not-compiled
  marker stub; the `sys.modules["warnings"]` handle delegates its
  from-imported names (fn symbol / class tag / live home cell via the
  width-aware module-global registry + new
  `mojo_module_global_try_set`), scoped to member TU × member home.
  Pin `test_p15_client_warnings_calls_resolve_and_handle_delegates`
  (compile shape + linked run: direct call reaches the definer and is
  caught as its own `TypeError`; handle reads/writes land in the
  definer's cells). Driver rebuild 0 skips; `stdlib-syntax` exit 0;
  `gimple` job pass; header scan 102/0 after the sanctioned census
  `--fix`. Remaining, in order: the definer's `isinstance(lineno, int)`
  on word-0 (proven-int parameter locus), `_py_warnings`' scalar-stubbed
  `_wm.*` internal calls (module-handle typing locus), and the
  `conflict_handler=''` locus on its own doc. Done-when unchanged.
- 2026-12-14 (lane a20n386-land-codegen-stdlib-dylib-typi, round 7, branch
  `work/a20n386-land-codegen-stdlib-dylib-typi`): PARTIAL — locus (1) of
  the round-6 remainder landed; the doc stays open. Commit `39df662ee`.
  An unannotated parameter with an integer-literal default that its body
  validates with `isinstance(p, int)` (`_py_warnings.simplefilter`'s
  `lineno=0`) is now a tagged-word parameter
  (`param_default_int_tested_names`): integer arguments and the omitted
  default pad arrive as kind-'v' boxes (the pad arm in
  `_box_param_call_args` kind-boxes by `_param_kind_names` membership,
  the one arm that did not), cross-TU rows are recorded at import
  registration and re-applied after the recording pass's reset, and the
  body's value reads unbox — so `warnings.simplefilter('ignore')` from a
  linked client passes the definer's own validation while an explicit
  wrong-kind `lineno` still raises its `TypeError` (no static answer:
  the kind travels in the value). Pins `test_p15_*` (extended: both
  call spellings kind-box the pad; explicit `lineno=0`/`'x'`/`-3`
  verdicts) and `test_p16_int_default_isinstance_param_is_kind_boxed`
  (general shape, CPython-verified output). Verification (memslot gb8):
  `stdlib-syntax` exit 0; `test_gimple.py` 501/0 unchanged; driver
  forced rebuild 0 skips (baseline-compared); header scan 101/1
  identical on base (pre-existing census drift, no headers changed).
  Remaining, in order: `_py_warnings`' scalar-stubbed `_wm.*` internal
  calls (module-handle typing locus; `len(w.filters)` still reads 0),
  and the `conflict_handler=''` locus on its own doc. Done-when
  unchanged: full run-side p13, then delete this doc and the LAND doc
  together with the ratchet.
- 2026-12-14 (lane a20n392-land-codegen-stdlib-dylib-typi, round 8, branch
  `work/a20n392-land-codegen-stdlib-dylib-typi`): PARTIAL — the
  module-handle locus landed; the doc stays open. Commit `b849c423b`.
  `_py_warnings`' keyword calls through its `_wm` handle now bind to
  this TU's definers at compile time under a run-time
  `mojo_is_module_object` guard (`_lmc_module_handle_call`, gated by the
  `_mh_slots_and_defs` handle-slot analysis: None-initialised global
  installed only by parameter-storing setters), so `_add_filter`'s
  `*item, append` packing and `simplefilter`/`filterwarnings` defaults
  bind by signature instead of stubbing on the scalar receiver; calls
  without keywords keep the round-6 handle dispatch. Two companions the
  first run-side execution exposed: the round-6 accessor extras dropped
  every zero-arg re-export (`bool(_pts)` conflated a genuine `[]`
  signature with unknown — `_get_filters` et al. now answer), and
  warnings' `_Lock.__enter__` printed the weak auto-stub line via
  `_acquire_lock` (strong no-op lock primitives now in
  `fire_runtime.c`). Pins `test_p15_*` (extended: `len(w.filters)` 1,
  `_filters_version` 3 after client calls; handle probe is zero-arg
  `resetwarnings`) and `test_p17_module_handle_kwargs_calls_bind_to_definers`
  (real-TU compile shape, synthetic linked shape, negative control,
  `_setup_defaults` reachability). Verification (memslot gb8):
  `stdlib-syntax` exit 0; `test_gimple.py` direct 504/0; header scan
  102/0 after the sanctioned census `--fix`; driver-built dylib carries
  all companions with 9 lazy `_std_` refs unchanged (forced standalone
  build dies identically on base `bc0a84014`, pre-existing).
  Remaining, in order: builtin exception class tags (placeholder 0, so
  `filterwarnings`' category validation always raises and
  `_setup_defaults` cannot complete), startup defaults (the absent
  `_warnings` C import fake-succeeds, skipping `_setup_defaults` at
  load), dyn-call default padding through a handle, and the
  `conflict_handler=''` locus on its own doc. Done-when unchanged:
  full run-side p13, then delete this doc and the LAND doc together
  with the ratchet.
- 2026-12-14 (lane a20n395-land-codegen-stdlib-dylib-typi, round 9, branch
  `work/a20n395-land-codegen-stdlib-dylib-typi`): PARTIAL — the
  builtin-exception-tag locus landed; the doc stays open. Commit
  `809dd0876`. Builtin exception classes read as values now lower to
  their `_struct_type_id` tag word (`emit_exprs._lower_IdentExpr`,
  `_KNOWN_EXCEPTION_NAMES` extended with the Warning family and the
  rest of the hierarchy), the runtime files CPython's full builtin
  hierarchy in its class table under those tags
  (`_builtin_exc_rows`/`_ensure_builtin_exc_classes` in
  `fire_runtime.c`, mirroring the now-full `_BUILTIN_EXC_PARENT` in
  `mojo/middle/types.py`), `mojo_isinstance_type` answers class tags
  and builtin-type handles, `_issubclass_class_name` recognises the
  names, and `isinstance(x, type)` always asks the runtime instead of
  constant-folding to 0. So `filterwarnings`' category validation
  passes for warning categories (and still raises for `ValueError` /
  plain ints), and `_setup_defaults()` completes end to end through
  the handle. Pins `test_p18_builtin_exception_class_tags` (compile
  shape, CPython-verified synthetic linked run incl. shadowing and
  raise shapes, dylib filterwarnings run) and p17's updated dylib
  expectation (`setup-no-raise`, filters 5 then 6). Verification
  (memslot gb8): `stdlib-syntax` exit 0 with `FAILED: 0 (0 expected,
  0 unexpected)`; `test_gimple.py` direct 504/0 (one stale `_ctor_sym`
  expectation aligned to `79f4fc65b`'s stem-first ordering, measured
  identical on base); header scan 102/0 after the sanctioned census
  `--fix` (1326 -> 1331); driver rebuild 0 skips with 9 lazy `_std_`
  refs unchanged. Remaining, in order: startup defaults (the absent
  `_warnings` C import fake-succeeds, skipping `_setup_defaults` at
  load), dyn-call default padding through a handle, and the
  `conflict_handler=''` locus on its own doc. Done-when unchanged:
  full run-side p13, then delete this doc and the LAND doc together
  with the ratchet.
- 2026-12-14 (lane a20n396-land-codegen-stdlib-dylib-typi, round 10, branch
  `work/a20n396-land-codegen-stdlib-dylib-typi`): PARTIAL — the
  startup-defaults locus landed; the doc stays open. Commit
  `c5ae3d950`. Re-measured at load in a linked binary: p17's explicit
  `_setup_defaults()` completes, but `len(w.filters)` still started
  at 0 (`_filters_version` 1) because warnings.py's try-block
  `from _warnings import` emitted no C — the try fake-succeeded,
  `_warnings_defaults` read True, and the fallback was skipped.
  `_gen_stmt_TryStmt` (`emit_stmts.py`) now lowers a direct try-body
  from-import of a module with no resolvable home to a
  `ModuleNotFoundError` raise in relaxed compiles, gated on an
  ImportError-catching handler (`_absent_from_import_module` /
  `_try_catches_import_error`), so warnings.py's own
  `except ImportError` fallback runs `_setup_defaults()` at load.
  Companion (`module_gen.py`): `warnings._lock` is rebound only
  inside that try, so its own field stayed NULL once the try failed
  (measured: load-time `_setup_defaults` died in
  `mojo_dyn_cm_enter` on `with _wm._lock:`); the module-object
  accessor's own arm now delegates to the home cell while the field
  is zero (extras fallbacks, member×member variable homes),
  answering `_py_warnings._lock` as CPython's fallback does. Load
  state matches CPython with `_warnings` blocked: filters 5,
  `_filters_version` 6, `defaultaction` `default`. Pins
  `test_p19_startup_defaults_installed_at_load` (compile shape, the
  three gates as negatives, linked load run) and p15/p17 updated to
  load-installed defaults. Verification (memslot gb8):
  `stdlib-syntax` exit 0; `test_gimple.py` direct 504/0; header scan
  102/0 (no headers changed); forced dylib rebuild 0 skips; probes
  p13/p13a/p15/p16/p17/p18/p19 and the neighbouring named tests
  pass. Remaining, in order: dyn-call default padding through a
  handle, and the `conflict_handler=''` locus on its own doc.
  Done-when unchanged: full run-side p13, then delete this doc and
  the LAND doc together with the ratchet.
- 2026-12-14 (lane a20n397-land-codegen-stdlib-dylib-typi, round 11, branch
  `work/a20n397-land-codegen-stdlib-dylib-typi`): PARTIAL — the dyn-call
  default-padding locus landed; the doc stays open. Commit
  `37dbbde04`. Re-measured in a linked binary: direct calls pad, but
  every dynamic surface (module-handle slot, `sys.modules` handle,
  stored function value) that omitted trailing defaults either raised
  `AttributeError` (the module accessor never answered the module's
  own functions) or passed the written arity to a bare fnptr so the
  omitted slots read ABI garbage (`w.simplefilter('ignore')` raised
  the definer's TypeError). Landed: a runtime defaults registry
  (`mojo_fnptr_defaults_register` / `mojo_fnptr_call_padded`) consulted
  by the plain-fnptr arm of the `mojo_fnptr_call_N`/`_kw_N` helpers,
  populated at load by each defining module for its plain functions'
  trailing literal defaults (kind-boxed int / None / bool boxes and
  builtin-exception tags spelled as direct-call pads; variadic,
  generator/async, float-typed and non-literal defaults decline);
  own-function accessor arms through the `_funcptr_` globals; and the
  slot bind extended to no-keyword calls omitting trailing defaults
  of a same-TU definer. Pin `test_p20_dyn_call_pads_definer_defaults_
  through_handle` (compile shape, linked run over slot/handle/fnptr
  surfaces plus the warnings handle, CPython-identical output).
  Verification (memslot gb8): `stdlib-syntax` exit 0 with
  `FAILED: 0 (0 expected, 0 unexpected)`; `test_gimple.py` direct
  504/0; header scan 102/0 after the sanctioned census `--fix`
  (1110 -> 1112) with `doc/ABI.md` line citations re-pointed; doc
  truth 463/0; dylib rebuild 0 skips (2483/2485); probes
  p10–p20 (excl. pre-existing p9) pass. Remaining: the
  `conflict_handler=''` locus on its own doc. Done-when unchanged:
  full run-side p13, then delete this doc and the LAND doc together
  with the ratchet.
- 2026-12-14 (lane a20n398-land-codegen-stdlib-dylib-typi, round 12, branch
  `work/a20n398-land-codegen-stdlib-dylib-typi`): PLANNING — no code
  landed; the doc stays open. This lane now also holds the locus-3 stem
  (`bug:a20n467-summarize-stats (closed by 5d928abd1; doc deleted on close)`, claimed 24 h), so
  step 7's sole remaining blocker is owned here. Re-measured (memslot
  gb8, linked binary): `argparse.ArgumentParser(description="x")`
  still dies first at
  `Unhandled exception: ValueError: invalid conflict_resolution value: ''`
  (`_get_handler` <- `_ActionsContainer___init__` <- bound call <-
  `ArgumentParser___init__` <- `mojo_maybe_bound_call_kw_0` in the
  client). Generated C shows two kwargs-dropping hops: the client's
  marker-module construction emits `mojo_maybe_bound_call_kw_0(bound,
  kw)` and the runtime bound arm calls `fn(self)` only (callee takes
  self + 15 params); and argparse's own `superinit(...)` value call
  emits `mojo_bound_method_call_0(superinit)` because
  `_lower_bound_method_call_value` never lowers `node.kwargs`.
  Round 11's fnptr-defaults registry (plain functions, ≤8 params, no
  parameter names) covers neither. Exact closing sequence (runtime
  bound-method signature registry in `runtime/fire_runtime.{c,h}` +
  method registration emission in `module_gen.py` + kwargs arm in
  `_lower_bound_method_call_value`, pin p21, then the factory pin,
  then the verification set) is recorded in full in the LAND doc's
  round-12 Status; execute it there without re-investigating.
  Done-when unchanged: full run-side p13 green observed, then delete
  this doc and the LAND doc together with the ratchet.
- 2026-12-14 (lane a20n445-land-codegen-stdlib-dylib-typi, round 13, branch
  `work/a20n445-land-codegen-stdlib-dylib-typi`): STEP-7 ATTEMPT — NOT
  executed; sole remaining blocker is a20n427-owned in-flight work; this
  doc and the LAND doc both stay. No code landed this round.
  Ancestor-verified on master at this base: loci (1) `17f7dd49e`, (2)
  `b849c423b`, (2b) `809dd0876`, (2c) `c5ae3d950`, (2d) `37dbbde04`,
  (3) `d7ff88511`/`36937d0cb`/`519b2c5ad`/`7fcc52487`/`4ac6e391b`, a20n427
  interims via `bb634ad82`. Fresh (memslot gb8, cached builds only):
  factory pin `test_argparse_argumentparser_cross_unit_runs` FAILED with
  verbatim `Unhandled exception: AttributeError: reset` (`_check_help` <-
  `add_argument` <- `ArgumentParser___init__`): the colourless theme's
  `__getattr__` must answer `""` for `t.reset`; `conflict_handler` is
  gone. Probes p13/p15/p17/p18/p19/p20/p21: 7 passed. Sole blocker:
  branch `work/a20n427-compile-fail-tools-scripts-sum` commit
  `8d6ab5205` (typed-getattr `__getattr__` fallback + bound vararg
  packing), not an ancestor of master at measurement time, lane still
  running — do not duplicate. Closing sequence: (1) parent lands
  `8d6ab5205` and follow-ons to master; (2) factory pin re-run gb8 must
  print `hello` (record any next locus verbatim); (3) the 7 probes
  re-run green; (4) only then delete this doc and the LAND doc together
  + ratchet zero-NEW with citations fixed by symptom/closing commit.
  Done-when unchanged.
- 2026-12-14 (lane a20n447-land-codegen-stdlib-dylib-typi, round 14, branch
  `work/a20n447-land-codegen-stdlib-dylib-typi`): PARTIAL — step 7 NOT
  executed; blocked by the `ec65f01d9c` merge-resolution string-as-address
  regression owned by lane a20n446
  (`CODEGEN_python_stdlib_closure_compilation`); this doc and the LAND doc
  both stay. No code landed (a20n446's fixes not duplicated).
  Ancestor-verified (`git merge-base --is-ancestor`, all YES): `9c8f7926c`
  (a20n427 typed-getattr fallback + bound vararg packing), `788a8e2d0`
  (_mo_obj_name hoist + TypeLattice.is_int64), `469e98e25` (round 13),
  `ec65f01d9c`. Fresh runs (memslot gb8, cached builds only, no
  `--no-cache`): factory pin `test_argparse_argumentparser_cross_unit_runs`
  FAILED — verbatim `Unhandled exception: AttributeError: add_argument`
  (`mojo_raise` <- `mojo_raise_name_error` <- `mojo_obj_getattr` <-
  `_gimple_main`); the round-13 `AttributeError: reset` locus is gone
  (construction passes `_check_help`), the client `p.add_argument("inp")`
  getattr now fails. Probes p13/p15/p17/p18/p19/p20/p21: 1 passed
  (p13 compile-shape), 6 failed (p15, p17, p18, p19, p20, p21); p21
  verbatim run output `4335513992 / 4335514000 / defc / 7 / C2 / 9 /
  4335514200 / Y / 4335514216 / Q` vs expected `A / B / defc / 7 / C2 / 9 /
  X / Y / P / Q` — raw string pointers instead of strings, the exact
  string-as-address signature of the ec65 regression. Closing sequence:
  a20n446 lands the ec65 fix; factory pin re-run gb8 must print `hello`
  (re-measure the `add_argument` getattr after it); the 7 probes re-run
  green; only then delete this doc and the LAND doc together + ratchet
  zero-NEW. Done-when unchanged.
