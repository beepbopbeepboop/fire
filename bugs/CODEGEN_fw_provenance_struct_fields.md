# CODEGEN: struct-field reads carry no fixed-width evidence — the game's probe loop pays a helper per `self.blocks_base` read

Status: open. Measured 2026-12-06, on master after 45db00cf5 (the
BUG-2026-035 D+B landing). Severity: minor (performance; the game's crawl
is already fixed by BUG-2026-036/035 — this is the remaining helper in the
hot probe loop).

## Measured state

The game's `World._idx_slot` shape (box3d/game `lib/engine_world.mojo:2472`,
`blocks_base: Int` field):

```mojo
struct Store:
    var blocks_base: Int

def probe(self: Store, chunk_key: Int64) -> Int64:
    var h = Int(Int64(chunk_key) & 8191)
    var base = 512 + h * 16
    return Int64(UnsafePointer[Int64](self.blocks_base + base)[0])
```

emits (dump, 2026-12-06):

```c
_t7 = h * _t6;          /* native — the parameter chain is fw (45db00cf5) */
_t9 = _t8 + _t7;        /* native */
_t11 = self->blocks_base;
_t12 = mojo_add_words (_t11, base);   /* <-- THE HELPER: field read has no evidence */
```

Every probe iteration pays the dynamic add for `blocks_base + base`.

## Root cause

`_fw_evidenced_operand` (emit_exprs.py) has four positive sources:
constants, fixed-width-annotated PARAMS, `_fw_temps`, `_fw_locals`. A
MemberExpr field read (`self.blocks_base`) matches none — struct fields
have no provenance tracking. The field's ANNOTATION (`blocks_base: Int`)
is recorded nowhere in a form the evidence gate can read
(`struct_field_types` holds C types, not the annotation spelling).

## Expected behavior

An fw-dtype-ANNOTATED field read is fw-evidenced (the annotation is the
contract — same argument as annotated parameters: real Mojo refuses an
out-of-dtype value at the field store, so a bignum 'I' box never reaches an
`Int64`-annotated field in a well-typed program), and the probe loop's
`blocks_base + base` goes native.

## Fix plan

1. A per-struct field annotation table (like `_cur_param_decl_ann` but
   struct-scoped): populated where StructDef fields are recorded — the
   annotation spelling as written, gated on `_FW_INT_DTYPE_ANN`.
2. `_fw_evidenced_operand` gains source 5: a MemberExpr whose struct
   resolves (via `gen._current_struct_name` for `self.x`, via the obj
   name's var_types for `other.x`) and whose field is in the table.
   Negative evidence still runs first (dyn/tagged/box marks on the read
   temp, pointer/char actual type).
3. FIELD WRITES need the same discard discipline as locals — fields are
   mutable: every field-store path (AssignStmt MemberExpr branch, the
   setattr dispatch, constructor field stores, `_lower_struct_constructor`)
   must clear the field's fw record when the stored value is not
   fw-evidenced, or a bignum written to an annotated field keeps the read
   side native — the silent-corruption class. Mirror the `_write_dest`
   central-discard reasoning: find the chokepoint(s) field stores funnel
   through and audit for bypasses (the `_with_bind_leaf`/`_compr_bind_target`
   lesson from 45db00cf5).
4. The contract note goes in the doc: bare-`Int` fields are NOT evidenced
   (the merged `f36675051` semantic call: `Int` is the interpreter's
   unbounded int — 74a87cd62). The game's `blocks_base: Int` would stay a
   helper under that reading; the game-side fix is to annotate it `Int64`
   (or the field table accepts `Int` if the owner re-decides — the 035 doc
   records the tension).

## Tests that prove the fix

- The `probe` shape above: dump asserts native `blocks_base + base` (no
  `mojo_add_words` in the body) for an `Int64`-annotated field; value
  build+run case in `test_regress_int64_native_arith.py`.
- Soundness rows: an fw-annotated field REBOUND to a bignum loses evidence
  (the next add goes through the helper and answers the bignum); a field
  written through each store path (assign, setattr, ctor) discards.
- pydiff unchanged; stdlib compile unchanged (the gate battery).