# COMPILE_FAIL: Tools/scripts/summarize_stats.py

Source: `/Users/mrs/net/Python-3.14.6/Tools/scripts/summarize_stats.py`

The earlier doc (`bugs/hard/` and `bugs/mid/` copies) was deleted on master by
11ce12c18 with the message "closure factory shapes verified", but the real file
still refuses. It is restored here because the bug is open.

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
