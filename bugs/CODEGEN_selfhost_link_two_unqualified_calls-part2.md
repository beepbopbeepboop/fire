# CODEGEN part 2: the compiler's lifted `conforms_to` predicates emit the qualified symbol

Part 2 of `bugs/hard/CODEGEN_selfhost_link_two_unqualified_calls.md`.
Class: easy (one regression test over two real compiler modules; the code fix
landed in `7a29a58ea`).

## Goal

Pin the `_conforms_to` half of the self-host link on the compiler's own
sources, not just on a synthetic repro. A single-translation-unit
(`do_imports=False`) compile of `mojo/backend_gimple/emit_calls.py` and
`mojo/backend_gimple/emit_infra.py` must lower each lifted
`*_conforms_to_pred` lambda body to a call to the defining module's qualified
symbol `mojo_middle_comptime_conforms_to_<hash>`, with a matching extern
declaration in the same output. No lifted body may emit a bare
`conforms_to(...)` call, and the alias receiver must not fall through to the
`(int64_t)0; /* ct param or undeclared: ... */` placeholder.

This is the real-source acceptance for the fix in `7a29a58ea`
(`_collect_body_import_bindings` now records plain `import M as A` targets and
`_lower_IdentExpr` answers the module marker). The defect was an undefined
`_conforms_to` symbol at link, referenced from `emit_calls`/`emit_stmts`/
`emit_infra`'s lifted predicates.

## Acceptance

- Compiling `mojo/backend_gimple/emit_calls.py` and
  `mojo/backend_gimple/emit_infra.py` with
  `gimple_codegen._run_pipeline(..., do_imports=False)` finds at least one
  `__GIMPLE ... conforms_to_pred_lambda` definition in each output (so a
  rename cannot make the test silently pass).
- For every such lifted body: the body contains a call to
  `mojo_middle_comptime_conforms_to_<hash>`, the same `<hash>` is declared by
  an `extern int64_t mojo_middle_comptime_conforms_to_<hash>` in the output,
  and no bare `conforms_to(` call appears in the body.
- The `emit_infra.py` docstring string `"Predicate for comptime
  ``conforms_to(T, Trait)`` folding"` does not count as a call: the check
  extracts the `__GIMPLE` function body, it does not grep the whole file.

## Done when

File: `test_codegen_selfhost_conforms_to_real_sources.py` (repo root).

Command: `python3 test_codegen_selfhost_conforms_to_real_sources.py`

The test passes on this tree with `7a29a58ea` and fails before it, when the
lifted body emitted `conforms_to (t, tr, _t2)` on a placeholder receiver. The
existing synthetic pin for the same fix stays
`test_codegen_selfhost_link_two_unqualified_calls_part1.py`.

## Notes

Measured on this tree under `tools/memslot.py --gb 8`:
`emit_calls.py` 11.7 s / 10 MB of C / 0.2 GB peak, lifted body
`_comptime_conforms_to_pred_lambda_1`; `emit_infra.py` 9.2 s / 7 MB / 0.2 GB,
lifted body `_conforms_to_pred_lambda_3`; both call
`mojo_middle_comptime_conforms_to_37bd8e` and both have the matching extern.
`emit_stmts.py` cannot be compiled as a single TU at all (it is refused for a
generator function, `_yield_from`), so it is not in this test; its lifted
predicate goes through the same `_collect_body_import_bindings` path. The
whole-closure `fire.py build fire.py` link stays the parent doc's final check.
