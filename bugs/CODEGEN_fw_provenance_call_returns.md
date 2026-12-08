# CODEGEN: call results carry no fixed-width evidence — corpus case29's `_helper(a, b) + _helper(...)` stays dynamic

Status: PARTIALLY FIXED 2026-12-08 (in-module callees; imported callees still
open — see the Status entry at the end). Measured 2026-12-06, on master after
45db00cf5. Severity: minor (performance / corpus residual; part of the
BUG-2026-035 follow-up family, tracked in the box3d/game corpus checkout's own
bug list for BUG-2026-035, residual table).

## Done when

The bug is fully fixed when ALL of these hold:

- `test_regress_int64_native_arith.py` row `call_result_fw_native` (case29's
  shape) passes: the outer add is native, value 15.
- The soundness row `call_result_bignum_callee_dynamic` passes (a callee
  annotated `-> Int64` whose body returns a box handle stays dynamic).
- The method row `call_result_method_native` passes (`Struct_method` keys).
- The same native-outer-add shape holds when the callee is IMPORTED from
  another module (`from X import f` and the module-qualified call), pinned by
  a `test_link_mode.py` row or an equivalent cross-module dump test.
- pydiff unchanged for unannotated callees (they keep the helper), and the
  stdlib compile shows no new skips or unexpected failures.

## Measured state

Corpus case29 (box3d/game `bugs/codegen_corpus/corpus.mojo`):

```mojo
def _helper(x: Int64, y: Int64) -> Int64:
    return x + y

def case29_nested_calls(a: Int64, b: Int64) -> Int64:
    return _helper(a, b) + _helper(a + 1, b)
```

Phase-1 matrix after 45db00cf5: case29 emits `mojo_add_words x1` — the
inner `a + 1` is native (parameter evidence), but the OUTER `+` of the two
call results is the helper: a CallExpr result matches none of
`_fw_evidenced_operand`'s four sources.

## Root cause

The callee's RETURN ANNOTATION (`-> Int64`) is not recorded in a form the
call site can consult. What exists: `func_return_types[fn]` holds the C
type ('int64_t' — same for annotated and unannotated functions), and
`_return_ann_slot_types` (funcs_shared.py:1116) records per-slot C types
but ONLY for `-> tuple[A, B, ...]` annotations. There is no scalar
return-annotation registry keyed by callee name.

## Expected behavior

A call to a function whose return annotation is a fixed-width dtype
(`_FW_INT_DTYPE_ANN`) is fw-evidenced at the call site — the return
annotation is the callee's contract, exactly as a parameter annotation is
the callee's. The outer add goes native; case29 reaches 0 bad ops.

## Fix plan

1. A scalar return-annotation registry: `gen._fw_return_anns[fn_name] =
   True` recorded where the FunctionDef is emitted (the definer's own
   emission knows `_fn.return_type` — emit_funcs' `current_func_ret_ann`
   site is the model), mirroring how `_return_ann_slot_types` is keyed for
   calls (`f`, `Struct_method`). Cross-module callees: the registered
   signature path (`register_imported_symbol`) carries annotations — the
   table must be populated from the definer's module compile (the same
   sharing model `_return_ann_slot_types` already uses).
2. `_fw_evidenced_operand` source 5: a CallExpr whose callee name is in the
   registry. Negative evidence first, unchanged (a dyn-marked call result —
   e.g. the callee's body can return a bignum despite the annotation —
   hmm: NO. The contract argument says the annotation is trusted like a
   parameter annotation is: a bignum returned from an `-> Int64` function
   is the callee violating its contract, the same class real Mojo refuses.
   But the runtime fact differs from parameters: the callee CAN box its own
   return without any caller violation. Decision needed at fix time: trust
   the annotation unconditionally (parameter-consistent, matches the
   corpus case) OR require the callee's own return sites to be fw-evidenced
   (stricter, needs a body-side record). The corpus case works with
   either; the stricter one is the sound default if cheap.)
3. Methods (`Struct_method` keys) and aliased callees included, per the
   `_return_ann_slot_types` keying model.

## Tests that prove the fix

- case29 shape: dump asserts native outer add (no `mojo_add_words`); value
  build+run in `test_regress_int64_native_arith.py`.
- The stricter variant's soundness row (if chosen): a callee annotated
  `-> Int64` whose body returns a bignum — the call site's behavior pinned
  explicitly whichever way the decision goes.
- pydiff unchanged (unannotated callees keep the helper); stdlib compile.

## Status

**2026-12-08 — partial fix landed (in-module callees).**

Decision taken on the open question in fix-plan item 2: the annotation alone
is NOT trusted. `bigret` below is annotated `-> Int64` but returns a box
handle (`a + z`, `z` unbounded past 2**63); a native add of two such results
would be wrong. So a callee is registered only when EVERY `return` in its own
body is fw by construction (`emit_exprs.record_fw_return_fns`). The set is the
greatest fixpoint of that rule, so a callee calling another fw callee is
registered too. The rule is conservative: an int64-fitting literal, an fw
parameter (annotated, not rebound in the body, not demoted by the call-site
tables), `+ - * &` of those, or a call to a registered callee.

What landed:

- `emit_exprs.record_fw_return_fns` + `_fw_return_expr_ok` + `_fw_rebound_names`
  (the registry), called from `module_gen.gen_module_impl` after every
  call-site demotion table is final and before any body is lowered.
- `_fw_evidenced_operand` source 5: a call to a registered callee is fw
  evidence (`_fw_return_call_evidenced`).
- `callee_ret_key` (emit_exprs), the one key rule for a call site
  (`f`, `Struct_method`); `emit_calls._annotated_call_slots` now uses it too
  (a local that shadows a function name no longer reads its tuple slots).
- `test_regress_int64_native_arith.py`: `call_result_fw_native`,
  `call_result_bignum_callee_dynamic`, `call_result_method_native`.

What remains (the next step, not landed):

1. **Imported callees.** The registry is built from this module's own
   `stmts` only. A callee imported from another module (`from X import f`,
   the module-qualified `X.f(...)`, and the imported struct's methods) is not
   registered, so its call result stays dynamic. The next step is to build the
   registry over `all_functions` (own + `imported_stmts`) for the
   do_imports / link_imports path, and to verify the link-mode shape in
   `test_link_mode.py`. Confirm first that each imported FunctionDef's
   demotion-table key (`_int64_may_hold_*`) matches the key the definer's
   emission reads.
2. **Call-site-only evidence.** A method called through a receiver of an
   unknown type (`_quick_type` not a struct pointer) is not keyed, so it stays
   dynamic. Correct but conservative.
3. **Stdlib compile** and the pydiff check were not run by this round (quick
   tests only, per the worker task). The integrator runs them.