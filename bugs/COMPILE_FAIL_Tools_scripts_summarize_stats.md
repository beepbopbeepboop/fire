# COMPILE_FAIL: Tools/scripts/summarize_stats.py

Source: `/Users/mrs/net/Python-3.14.6/Tools/scripts/summarize_stats.py`

The earlier doc (`bugs/hard/` and `bugs/mid/` copies) was deleted on master by
11ce12c18 with the message "closure factory shapes verified", but the real file
still refuses. It is restored here because the bug is open.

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
