# CODEGEN: call results carry no fixed-width evidence — corpus case29's `_helper(a, b) + _helper(...)` stays dynamic

Status: open. Measured 2026-12-06, on master after 45db00cf5. Severity:
minor (performance / corpus residual; part of the BUG-2026-035 follow-up
family, tracked in the box3d/game corpus checkout's own bug list for
BUG-2026-035, residual table).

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