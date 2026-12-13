# COMPILE_FAIL: Tools/scripts/summarize_stats.py

Source: `/Users/mrs/net/Python-3.14.6/Tools/scripts/summarize_stats.py`

The earlier doc (`bugs/hard/` and `bugs/mid/` copies) was deleted on master by
11ce12c18 with the message "closure factory shapes verified", but the real file
still refuses. It is restored here because the bug is open.

## Status (2026-12-12, sixth round — PARTIAL: alloc-by-tag + os.name landed; run dies at argparse, a dylib-content gap)

Landed this round:

- Runtime alloc-by-tag registry (`mojo_register_struct_alloc` /
  `mojo_struct_alloc_by_tag`) and home-TU registration emission for every
  emitted struct allocator (`module_gen._gmp_emit_struct_accessors`,
  constructor per struct). Importing-TU allocation in
  `_lower_imported_struct_ctor` and the `collections.Counter` arm
  (`_lower_counter_ctor`): allocate the tagged home struct, store the
  dict argument at the measured `_data` word offset (2, from the dylib
  `Counter___len__` disassembly `ldr x0,[x0,#0x10]`), or dyn-dispatch
  `__init__` for other shapes; unregistered tags keep the old stub
  answer exactly. Verified with a rebuilt dylib (`build_stdlib_dylib.py`,
  249 modules): `Counter` construction is now tagged, `len(c)` dispatches
  to the home `__len__` and reads the stored `_data` (2 and 0 -- pinned in
  `test_counter_tagged_construction_and_len_cross_unit_runs`).
  `total()`/`most_common()` reach the home implementations but crash
  inside the dylib's own `Counter.values()` (`_DictEntryIter`
  instantiation stubbed in the dylib build; a native in-TU Counter
  program also answers wrong there) -- a pre-existing dylib-build
  defect, not dispatch.
- `os.name`: entry added to `_BUILTIN_MODULE_CONSTANTS` (the table every
  cross-unit module-constant read already composes through), and
  `Path.parents` on the char* path representation (`mojo_path_parents`
  runtime helper + the `.parents` member arm): module init now passes
  both (`print(os.name)` and the parents repros match CPython; pinned).
  Entry-module `__file__` now reads `mojo_argv0()` (argv[0] as invoked)
  instead of the `"<bootstrap>"` sentinel -- imported modules keep the
  sentinel the self-hosted compiler detects compiled mode by.
- Marker-arm module-class construction (`argparse.ArgumentParser(...)`
  shape): tagged alloc-by-tag attempt with dyn `__init__` (kwarg twins),
  falling through to the existing module-not-compiled raise only when no
  home allocation is registered. `gen._lower_imported_struct_ctor`'s
  gate also routes `Counter` through the dict-store path.

Real file stages now: refusal **none** -> g++ **clean** -> link **clean**
-> run: passes module init (os.name, Path.parents, SOURCE_DIR), dies in
`main()` at `argparse.ArgumentParser(...)` -- "module 'argparse' is not
compiled into this binary": argparse is not in the rebuilt dylib at all
(no symbols, no registration), so no allocation path can reach it. That
is the gate-stdlib-dylib content gap (its step is DISABLED by its own
doc), not a summarize_stats-shaped defect. Next step there: get
argparse (and the `_DictEntryIter` instantiation Counter.values needs)
actually compiled into the dylib, after which this file's construction
and method calls dispatch through the paths landed here.

Tests: factory suite **31 passed** (Counter len pin instead of
total/most_common, os.name pin, missing-attr AttributeError guard pin).
Neighbours 8/8 suite jobs pass. `tools/suite.py stdlib`: stdlib-syntax
PASSED (wrapped attempt RESOURCE-capped at the job's own ceiling under
load, passed on retry); stdlib-dylib DISABLED by its doc as before.
The dylib in `build/` was rebuilt locally to verify (gitignored, not
committed); the registration emission must land with a gate dylib
rebuild to take effect there.

## Status (2026-12-12, fifth round — PARTIAL: allocation locus root-caused; fix needs dylib-visible alloc registration)

Trim typing (round-4 item 1) is fixed and pinned. Item 2 (cross-unit
dispatch) is root-caused to the allocation side, measured this round:

- `Counter({...})` in an importing TU lowers to a bare dict literal
  (`mojo_dict_new` + sets, measured in the generated C): the ctor gate
  at `emit_calls.py` (`func_return_types.get(fname) == f'{fname} *'`)
  routes to `_lower_imported_struct_ctor`, a stub that answers its first
  argument unchanged -- the dict. No `_alloc_Counter`, no `__init__`
  call, no type tag, no `_data` wrapper struct. The home TU's
  `_alloc_Counter`/`__init_Counter` are TU-local symbols in the dylib
  (`t`, not exported; only the hashed `__init__` overloads are `T`), and
  the importing TU has no layout for Counter in `struct_field_types`
  (dylib modules are opaque there), so it cannot synthesize the
  allocation either. That is why the receiver arrives at every
  dispatcher as a plain `MojoDict` (tag reads 0) and `total` misses in
  the ordinary path too (verified: `c.total()` in a plain program).
- Exact next step: (a) runtime alloc-by-tag registry
  (`mojo_register_struct_alloc(tag, fn)` + `mojo_struct_alloc_by_tag`)
  in `runtime/fire_runtime.{c,h}`; (b) home-TU emission registering
  `_alloc_<S>` for `_dict_subclass_structs` (module_gen struct emission)
  so the dylib exports the registration; (c) `_lower_imported_struct_ctor`
  allocates via the registry when the class is a registered
  dict-subclass, stores the dict argument at offset 8 (`_data`, the
  synthesized first field after the type-id header), and calls the home
  `__init__` extern selected through `_struct_method_signatures`.
  Needs a dylib rebuild (stdlib-dylib is DISABLED by its own doc --
  coordinate there). `os.name` is the sibling gap: module-variable
  reads have no cross-unit path at all (no module-global lookup in the
  runtime); do not widen miss semantics to chase it.

Tests: factory suite 28 passed (trim pin added). Neighbours 8/8.
stdlib-syntax PASSED (one load RESOURCE cap, passed on retry);
stdlib-dylib DISABLED as before.

## Status (2026-12-12, fourth round — PARTIAL: trim typing fixed; runtime blocked by the cross-unit dispatch gap)

Landed this round:

- Histogram trim typing (the round-1 finding, now fixed at its locus):
  a list of tuples built by appends records its elements' per-slot types
  (`_elem_tuple_slots`, agree-or-drop on disagreement, in the append and
  refine arms), subscript reads propagate them onto the element temp
  (`_tuple_slot_types`), and the scalar-word subscript then routes
  through `_ls_list`'s per-slot arm. `rows[start][1] == 0` now reads slot
  1 through the int accessor; the plain trim repro prints
  `[('<= 2', 3, 3)]` matching CPython (new pin
  `test_list_of_tuples_inner_slot_typed_by_slot_not_joined`).

Root-caused but NOT fixed (pre-existing, ordinary-path verified):

- Cross-unit attribute dispatch. Measured with a runtime probe in
  `mojo_getattr_any`: 515 dispatchers register, the lookup for
  `Counter.total` reaches the loop with the receiver word pointing at a
  plain `MojoDict` (used=2, cap=8 -- Counter instances constructed from
  another TU materialize as dicts with no type tag), so no tag-based
  dispatcher can identify it and every lookup misses. The in-unit
  `_mojo_dispatch_getattr` miss path likewise never consults other
  units, which is why `print(os.name)` raises `AttributeError: name` in
  any compiled program (module-variable reads have no cross-unit path
  at all). A depth-guarded fallback from the in-unit miss path to
  `mojo_getattr_any` was implemented, measured (both repros still miss:
  os has no dispatcher arm for module variables, Counter has no tag to
  match), and reverted as no-benefit risk. Next step: make imported
  dict-subclass construction allocate the tagged subclass struct
  (`__alloc_Counter` + `__init__` through the imported-class registry
  instead of the dict-base allocation), and/or give the runtime a
  cross-unit module-global read; then `Counter.total/most_common` and
  `os.name` resolve through the existing dispatchers.
- The compiled binary currently dies at module init on that same
  `os.name` read (`if os.name == "nt"` at summarize_stats top level),
  before any section runs -- so CPython-identical end-to-end output
  waits on the item above, not on anything generator-shaped.

Tests: factory suite **28 passed** (trim pin added). Neighbour suite
jobs pass (8/8 incl. `nested-async-generic`). `tools/suite.py stdlib`:
stdlib-syntax PASSED (one wrapped attempt RESOURCE-capped at the job's
own 4 GB ceiling under fleet load; passed on retry); stdlib-dylib
DISABLED by its own doc, as before.

## Status (2026-12-12, third round — PARTIAL: real file builds and links; runtime blocked by two pre-existing cross-unit gaps)

Measured: `python3 fire.py build .tmp/summarize_stats.py` now exits 0 --
text compile, g++ and link all clean, no refusals. The three round-2 g++
sites are fixed:

- KeysView range-for: dict-view annotations (`KeysView`/`ValuesView`/
  `ItemsView`, bare or qualified) resolve to `MojoList *` in
  `mojo/middle/infra_infer.py` (views materialize as lists here), struct
  method calls returning containers now type through
  `_infer_simple_expr_ctype` (`mojo/middle/exprtypes.py`), and a method
  call returning `MojoList *` as a `for` iterable takes the cached-local
  indexed loop in `_cpp_for_stmt` instead of a range-for over a pointer.
- `lambda *_:` Table arg: the padder heap-wraps the lambda's
  `std::function` behind a `mojo_vararg_fn_new` trampoline (the word a
  C-unit caller dispatches), and enum-member defaults pad through the
  coroutine body's own enum-read lowering instead of the C-unit
  unavailable-callable stub temp (`_t2` undeclared). Tuple-target
  comprehensions over list-returning calls unpack per slot
  (`_cpp_for_stmt` list-call arm + comprehension slot renaming), and
  `&=` on a set/list local lowers to `mojo_set_intersection` (+
  `mojo_set_to_list` back-conversion for list locals). Word locals bound
  from struct-method calls on untyped/struct receivers are recorded as
  object-word locals, so their later method calls dispatch dynamically
  instead of stubbing to 0.

What still blocks CPython-identical RUNNING (both verified pre-existing
on the ordinary C-unit path, independent of generators):

1. Cross-unit attribute dispatch: `collections.Counter` methods
   (`total`/`most_common`) raise `AttributeError` at run time even in a
   plain non-generator program (`c.total()` on a word receiver). The
   dylib's `_mojo_getattr_Counter` has the arms, 515 dispatchers register,
   yet `mojo_getattr_any` misses with the receiver's tag reading 0 (its
   first word is neither a type tag nor a box -- Counter's runtime
   representation across units is not the tagged struct the dispatcher
   expects). The in-unit `_mojo_dispatch_getattr` miss path also never
   consults other units, so `os.name` fails the same way in any compiled
   program (`print(os.name)` repro). A depth-guarded fallback to
   `mojo_getattr_any` was tried and reverted: it changed no measured
   outcome (both still miss) while widening miss semantics for every
   program. Next step: identify Counter's cross-unit representation
   (dict-erased subclass?) and teach the lookup/dispatcher to recognize
   it, or provide the module-global cross-unit read `os.name` needs.
2. The round-1 histogram trim bug (`rows[start][1] == 0` typed as a
   string read over `list[tuple]`), still present, still ordinary-path.

Tests: `test_regress_codegen_generator_closure_factory.py` **27 passed**
(new round-3 pins: `test_keysview_method_range_for_in_generator_runs`,
`test_lambda_starargs_table_arg_and_enum_default_runs` (via `fire.py`
link-mode build), `test_augassign_intersection_on_word_receiver_runs` --
all build-and-run against CPython). Neighbour suite jobs pass
(`coro-nested-capture`, `nested-async-generic`,
`reg-nested-generator-for-in-coroutine`, `imported-generator-alias-binding`,
`closure-return-extern`, `imported-default-padding`,
`closure-symbol-identity`); the yield-from negative case and the
str/bool-capture escape cases fail identically on the round-1 commit
(verified on clean worktrees). `tools/suite.py stdlib`: stdlib-syntax
PASSED (one RESOURCE-capped attempt under fleet load, passed on retry);
stdlib-dylib DISABLED by its own doc, as before.

## Status (2026-12-12, second round — PARTIAL: both part_iter shapes compile and run; real file now fails only in the pre_succ unit's C++)

Measured with `MOJO_DEBUG=1 python3 fire.py build .tmp/summarize_stats.py`:
the module now **text-compiles whole** (no refusal), reaches g++, and
g++ rejects exactly three sites, all in `iter_pre_succ_pairs_tables`' unit
(gen.cpp lines 362/372 in the measured build):

1. `for opcode in opcode_stats.get_opcode_names():` lowers to a range-for
   over an `int64_t` -- `get_opcode_names -> KeysView[str]` resolves to the
   word in the C unit, so the extern says `int64_t`. Next step: resolve
   dict-view annotations (`KeysView`/`ItemsView`/`ValuesView`) to their
   materialized container type in `_resolve_type` (`mojo/middle/types.py`)
   and check the view iteration lowering against CPython.
2. `Table(cols, lambda *_: pred_rows)` in that unit: the lambda is emitted
   as `((std::function<int64_t(MojoList *)>)(lambda))` and the ctor-arg
   padder casts it to the `int64_t` slot -- an invalid C++ cast; and the
   `JoinMode.CHANGE` enum temps (`_t2`/`_t4`) are referenced inside the
   nested ctor lambdas without a declaration in scope. Next step: word
   lambdas (`*args`) passed into word slots must heap-wrap the
   `std::function` (the factory `_clo` pattern in
   `_try_compile_closure_factory`) instead of casting it, and enum-member
   temps must be hoisted to the coroutine frame scope.
   Even past g++, that unit is semantically stubbed today
   (`Counter.total()`/`most_common()` on opaque locals answer 0/empty),
   so CPython-matching output for the pre/succ section needs the
   `collections.Counter` return typing (`get_predecessors -> Counter[str]`
   also resolves to `int64_t`) -- same `_resolve_type` neighbourhood as (1).

`iter_optimization_tables` (mixed gate + its own unit) and `iter_parts`
(capture) are clean: no refusal, no g++ error in their units.

What landed this round (the shared root: generator values stored in
instance attributes), each gate measured with a minimal repro first:

- Escaping lowering (`mojo/middle/coro.py`): inner generators are now
  collected at any block depth in the owner's own scope
  (`_collect_scoped_inner_gens`; trampoline replaces the def in its
  containing statement list; the rebound check walks every level of the
  def's path), and a capture-free generator that ESCAPES as a value now
  moves too (trampoline for all escaping candidates). This is what closed
  `iter_parts` in the real file.
- Consumer scan (`_struct_tagged_consumers_ok`): moved-name references
  inside the trampoline are plumbing; bare value references (moved or
  nested) that flow constructor-arg -> `__init__` param -> `self.<attr>`
  are accepted when every read of that attribute is a `for`-loop member
  call. A `list()` consumer of the same stored generator still refuses
  (new test).
- Closure values (`emit_exprs._closure_value`): a variadic nested def
  takes the `MojoVarargFn` wrap with or without an env (`has_env` 0/1);
  a capture-free trampoline previously answered as a bare funcptr whose
  (list, dict) signature positional calls cannot fill.
- Runtime signatures (`cpp_async._cpp_generator_sig_lines`): struct-pointer
  yields register vkind 0, so `mojo_gen_call_with` finds a signature for
  struct-yielding moved generators (previously TypeError at run time).
- Member calls on word receivers (`emit_methods._lower_method_call`): a
  plain int-word receiver now takes the runtime-kind split
  (`_lmc_dyn_object_call` dispatch vs ordinary lowering), excluding
  module-alias receivers whose specialized arms lower arguments themselves
  (`asyncio.run` -- a regression there was caught and fixed by gating).
  Previously `obj.part_iter(...)` on a word receiver was echo-stubbed
  (arguments dropped, receiver answered unchanged).
- Box transparency (`runtime/fire_runtime.c`, `module_gen` dispatchers):
  `_mojo_struct_type_tag` and `_mojo_is_struct_word` follow kind-'o' boxes,
  and every generated `_mojo_dispatch_*` unboxes `obj` on entry, so a
  tagged struct word matches `case Section():` and reads fields through
  the real instance in the C unit (previously cast the box header).
- C++ emission nits found by g++ on the real file: `_Bool`->`bool` in
  `_cpp_pad_struct_method_call_args` casts; trusted function return types
  at yield sites (a `yield helper()` returning a struct now tags `obj:`);
  struct-pointer call returns in `_cpp_assign_cast_type` (word locals get
  the reinterpret cast); preamble typedef BFS seeded from struct-method
  refs' receiver+return structs (`OpcodeStats` was used undeclared).

Tests: `test_regress_codegen_generator_closure_factory.py` **24 passed**
(new: `test_iter_parts_list_branch_stored_generator_runs`,
`test_mixed_struct_generator_stored_on_section_runs` -- both build, link,
run, and match CPython; `test_mixed_stored_generator_list_consumer_still_refused`).
Neighbour suite jobs pass (`coro-nested-capture`, `nested-async-generic`
-- after the module-alias gating fix above --,
`reg-nested-generator-for-in-coroutine`, `imported-generator-alias-binding`,
`closure-return-extern`, `imported-default-padding`,
`closure-symbol-identity`); `reg-nested-generator-yield-from-in-coroutine`'s
negative case and `test_nested_generator_str_capture.py`'s escape case fail
identically on the round-1 commit (verified on clean worktrees, pre-existing).
`tools/suite.py stdlib`: stdlib-syntax PASSED (348s under load, peak 4.0 GB);
stdlib-dylib DISABLED as before.

## Status (2026-12-12 — PARTIAL: histogram factory blocker closed; two part_iter blockers remain)

Measured with `MOJO_DEBUG=1 python3 fire.py build .tmp/summarize_stats.py`
(source copied from `/Users/mrs/net/Python-3.14.6/Tools/scripts/`): the build
still exits 1 naming `iter_optimization_tables, iter_parts`, but the reasons
changed. The 2026-12-09 blocker (1) is gone -- there is no longer an
`unresolved callee 'calc_histogram_table(...)'`. What remains:

1. `iter_optimization_tables`: `yields instances of two different structs,
   which is only compiled when every consumer is a for loop over this
   generator`. It yields `Table` and `Section`; `_struct_tagged_consumers_ok`
   (`mojo/middle/coro.py`) accepts a tagged-word slot only when every
   `IdentExpr` reference to the generator name is a for-iterable call. Its
   only reference is the bare value in `Section(..., iter_optimization_tables)`,
   stored as `part_iter` and consumed at line 1444 by
   `for part in obj.part_iter(base_stats, head_stats)` (then recursed into
   `output_markdown`'s `match`). Next step: generator functions as
   first-class values in instance attributes -- resolve the member-call
   consumer to this generator's tagged API (`base`/`struct_tags`), or lower
   the escaping-through-constructor shape in `_lower_escaping_generators`.
   Relaxing the consumer scan alone would be unsound: the member-call loop
   would read the tag box as a struct pointer.
2. `iter_parts` (in `Section.__init__`, inside the `isinstance(part_iter,
   list)` block): `reads enclosing-scope variable(s) part_iter`. It is
   stored as `self.part_iter = iter_parts` and later called via
   `obj.part_iter(...)`, so `_compile_nested_generator_closures`
   (direct-statement + directly-called-by-name only) cannot claim it.
   Next step: thread the capture (`part_iter: MojoList *` is already in
   `_GENERATOR_PARAM_CTYPES`) through the attribute-stored call -- the
   same mechanism as (1): the member-call start dispatch must supply the
   captured list snapshot taken when `Section.__init__` ran.

What landed this round (blocker (1) from 2026-12-09, measured gate by gate):

- `mojo/middle/coro.py`: `_lift_capture_free_nested_scopes` excluded ANY
  `param_defaults`; its docstring said non-literal defaults. Literal
  defaults now lift (`_is_literal_default`, incl. the parser's
  `IdentExpr('None')` spelling for `= None`, measured). Mutable
  (`b=[]`) and enclosing-name (`b=x`) defaults still stay nested and
  refuse on the cpp path, as before. `calc_histogram_table` now lifts to
  `__lift_optimization_section_calc_histogram_table_<hash>`; the
  generator call with `den` omitted pads `_mj_w(0)` (verified in a
  linked repro whose closure is invoked at run time).
- `mojo/backend_gimple/cpp_async.py`: `_infer_helper_param_ctypes` gated
  every parameter to `_HELPER_SCALAR_CTYPES`, so `calc(stats: Stats)`
  measured `ann='Stats *'`, no call sites, no usage type -> refused.
  `_supported_helper_ctype` now admits scalar/container, known-struct
  pointers and `std::function<...>` for parameters and returns. The
  factory trampoline now casts word args to the typed pointer parameters
  and boxes a pointer result (`(Stats *)(intptr_t)_a0`,
  `(int64_t)(intptr_t)(...)`); before, g++ rejected the raw int64_t call.
- `mojo/backend_gimple/cpp_core.py`: `_cpp_immutable_constant_default`
  accepts the `IdentExpr` None/True/False spellings the ordinary lowerer
  reads as constants (the `den` default node measured as
  `IdentExpr(name='None')`, not a `NoneLiteral`).
- `mojo/middle/coro.py` + `cpp_core.py`: lifted closure factories are
  recorded in `_LIFTED_CLOSURE_FACTORIES`; a call-of-call on one
  (`f(1)(2)` in a generator body) dispatches through
  `mojo_fnptr_call_N` instead of emitting `(MojoBoundMethod *)(args)`,
  which g++ rejects. Measured before: `expression cannot be used as a
  function` on the lifted call.

Tests: `test_regress_codegen_generator_closure_factory.py` 21 passed,
including new `test_stats_param_factory_with_none_default_compiles_and_runs`
(the summarize shape: `Stats` closure param, `str | None = None` default,
omitted + explicit calls, closure invoked -- output matches CPython) and
updated padded-default tests (a literal-default helper/factory now lifts;
the keyword-argument helper now compiles via lifting and binds `b=3`,
verified by running it). Targeted suite jobs (`coro-nested-capture`,
`nested-async-generic`, `reg-nested-generator-for-in-coroutine`,
`imported-generator-alias-binding`, `closure-return-extern`,
`imported-default-padding`, `closure-symbol-identity`) pass;
`reg-nested-generator-yield-from-in-coroutine` fails on its
negative-shape refusal TEXT and fails identically on the base commit
without this change (pre-existing message drift, verified by running
that case on a clean cf4aa5a36 worktree), as does
`test_nested_generator_str_capture.py`'s escape case. `tools/suite.py
stdlib`: stdlib-syntax PASSED (115s, peak 2.2 GB); stdlib-dylib is
DISABLED on this tree (`bugs/gate-stdlib-dylib.md` open), so no dylib
skip count could be taken.

Separate pre-existing bug found while verifying (not this doc's blocker,
but it stands between "builds" and "output matches CPython"): the compiled
histogram trim loop never trims. `rows[start][1] == 0` over
`rows: Rows = list[tuple]` of `(str, Count, Ratio)` is typed as a string
read (`mojo_list_get_str` + `mojo_cstr_cmp_word`) in the C unit, so a
zero count never compares equal. Reproduces with no generator and no
factory at all (ordinary compilation of the same body), so it is a
heterogeneous-tuple element-typing bug in the C unit, independent of the
part_iter work above.

## Status (2026-12-09 — PARTIAL: factory shape compiles; the real file still refuses)

Measured on master with a one-module build, `MOJO_DEBUG=1 python3 fire.py build
summarize_stats.py` under `tools/memslot.py --gb 8`. The build exits 1 with
`cannot compile module: function(s) iter_optimization_tables, iter_parts`.

What is fixed:

- The closure-factory shape `Table(..., calc_hist(k, d), ...)` inside a
  generator compiles (`test_regress_codegen_generator_closure_factory.py`).
- A nested generator's struct construction now reflects in the C unit. Before
  this round, `s.tables[0].title` raised AttributeError at run time (see
  `test_nested_generator_struct_is_reflected_in_c_unit`).
- The `callable_ctype` helper is on master (`mojo/middle/types.py`).

What still refuses, one blocker per generator:

1. `iter_optimization_tables` (and `iter_specialization_tables`,
   `iter_pre_succ_pairs_tables`): `a call to unresolved callee
   'calc_histogram_table(...)'`. The factory's closure is annotated
   `calc(stats: Stats) -> Rows`, so the closure-factory gate in
   `mojo/backend_gimple/cpp_async.py` (`_try_compile_closure_factory`, the
   `params_C` and return-ctype checks near lines 1568 and 1592) refuses any
   non-int64 parameter or return. The callable value is still
   `_CPP_CALLABLE_CTYPE` / `_CPP_CALLABLE_CTYPE_1ARG` (int64 only).
   Next step: widen those two gates to pointer-shaped params and returns, use
   `callable_ctype(...)` (already on master) for the factory's value slot, and
   route the call-site dispatch in `cpp_core.py` through the same signature.
   Measure with the one-module build before and after.
2. `iter_parts`: `a nested generator that reads enclosing-scope variable(s)
   part_iter; the coroutine path has no capture model for a generator defined
   inside another function`. This is a separate gap (generator closures over
   enclosing locals). Not started.
3. The stack-switch lowering also reports `param 'base_stats' type 'Stats'
   (v0 scalar-only)` for the three nested `iter_*` generators. It is a fallback
   reason, not the refusal itself, and it needs the same typed-param work as (1).

Verification commands for the next round:

    python3 test_regress_codegen_generator_closure_factory.py
    cd <scratch dir> && MOJO_DEBUG=1 python3 <worktree>/tools/memslot.py --gb 8 -- python3 <worktree>/fire.py build <worktree>/.tmp/summarize_stats.py

The real file must build, and its output must match CPython before this doc is
deleted.
