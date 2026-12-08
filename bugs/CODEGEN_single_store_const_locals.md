# CODEGEN: constant-derived locals stay dynamic (corpus cases 04/05) — the sound fix is single-store analysis, and the contract rule forbids the cheap one

Status: open. Measured 2026-12-06, on master after 45db00cf5. Severity:
minor (performance / corpus residual; BUG-2026-035 follow-up family,
tracked in the box3d/game corpus checkout's own bug list for BUG-2026-035,
residual table).

## Measured state

Corpus cases 04/05 (box3d/game `bugs/codegen_corpus/corpus.mojo`):

```mojo
comptime STRIDE: Int = 16

def case04_const_local_mul(a: Int64, b: Int64) -> Int64:
    var m = STRIDE            # m is bound ONCE, to a comptime constant
    return Int64(a * m)       # a * m -> mojo_mul_word (m has no evidence)

def case05_literal_fold(a: Int64, b: Int64) -> Int64:
    var x = 5 + 3 * 2         # x is bound ONCE, to the folded constant 11
    return Int64(x) + b       # Int64(x) + b -> mojo_add_words
```

Phase-1 matrix after 45db00cf5: case04 `mojo_mul_word x1`, case05
`mojo_add_words x1`.

## Why the cheap fix is forbidden

The contract rule (45db00cf5, pinned by `const_expr_init_not_fw`): a
constant seeds no provenance on a MUTABLE local. `var x = 1 + 2` followed
by `x = x * 3` in a loop must box on overflow — if the constant store
seeded fw, the loop's multiply would go native and wrap where CPython
bloats. pydiff does NOT cover that shape (flow/20 uses the Assign
spelling), so the cheap "constant RHS seeds fw" rule would pass the corpus
and still be wrong.

## The sound fix: single-store analysis

A local whose ONLY store in the function is a constant (or folded-constant)
initializer IS that constant everywhere — there is no later store that can
change it, so no overflow loop can reach it, and arithmetic on it is
arithmetic on the constant (which source 1 already evidences). The
analysis must close three holes:

1. **Closure captures.** A nested def writing a captured name mutates the
   outer local through the env pointer — the outer function's AST store
   count does not see it. Either count stores across every nested body
   that captures the name, or (simpler, conservative) EXCLUDE any name in
   any nested function's capture/used set from the single-store seed. The
   codebase has mutable-capture tests (test_general_mutable_closure_capture)
   — the exclusion must not break them.
2. **Re-declaration.** A `var` shadow inside a block counts as a store of
   the name (the `_bind_local_decl` shadow mechanism); a second declaration
   disqualifies.
3. **The store count must be flow-insensitive and whole-function** (loops
   count their body's stores once but the body executes — a store inside
   any loop or conditional disqualifies the "exactly one store" claim
   unless that store IS the declaration).

## Fix plan

1. A per-function pre-pass (where `_infer_local_var_types` runs — it
   already walks the body): count IdentExpr store targets per name across
   the function body (all branches/loops), minus names the nested-def
   capture sets touch.
2. Exactly one store, it is a VarDecl/first-assignment whose RHS folds
   (via `_eval_const_int_fold`) to a value that fits int64 -> the name is
   seed into `_fw_locals` at declaration time (the VarDecl hook's seed
   path, extended with this evidence).
3. Every later store still discards (the central `_write_dest` rule is
   unchanged — the seed only fires when there IS no later store).
4. Reads: unchanged (source 4, `_fw_locals`).

## Tests that prove the fix

- case04/case05 shapes: dump asserts native (`a * m`, `Int64(x) + b` with
  no helper); value build+run in `test_regress_int64_native_arith.py`.
- The forbidding shape, pinned the other way: `var x = 1 + 2` THEN a
  reassigning loop (`x = x * 3`) must box (two stores -> no seed) — the
  `const_expr_init_not_fw` row extended with the reassignment.
- Closure-capture row: a nested def capturing and writing the name ->
  no seed (conservative exclusion), value pinned.
- Block-shadow row: `var m = STRIDE` then a block-scoped `var m = ...` ->
  no seed for the outer m.
- pydiff unchanged; stdlib compile; the full regression file green.