# CODEGEN: module-global updates carry no fixed-width evidence — corpus case26's `g_int = g_int + 1` stays dynamic

Status: open. Measured 2026-12-06, on master after 45db00cf5. Severity:
minor (performance / corpus residual; BUG-2026-035 follow-up family,
tracked in the box3d/game corpus checkout's own bug list for BUG-2026-035,
residual table).

## Measured state

Corpus case26 (box3d/game `bugs/codegen_corpus/corpus.mojo`):

```mojo
g_int = 0                      # module-level (top-level statement)

def case26_global_int_add(a: Int64, b: Int64) -> Int64:
    g_int = g_int + 1          # read + write of the MODULE GLOBAL
    return g_int
```

Phase-1 matrix after 45db00cf5: `mojo_add_words x1 + mojo_box_word x1` —
the global's read and the store both route through the dynamic path.
(`_fw_locals` is per-FUNCTION provenance; a module global is module-scoped
storage behind `_root_globals`/`_<mod>_globals`, written from anywhere in
the module including other functions' `global` declarations and the
BUG-2026-018 bare-name-onto-own-global path.)

## Root cause

No provenance tracking exists for module globals. The write paths are
several and cross-function: the top-level AssignStmt global arm, the
`_func_declared_globals` arm, the BUG-2026-018 un-shadowed-own-global arm,
`_write_dest`'s global-field branch — a global can be written from any
function in the module, so a per-function set cannot model it, and the
read side (`_lie_global_window`) has no evidence source either.

## Expected behavior

An fw-evidenced global goes native on read-modify-write. What counts as
evidence is the open design question below; the floor is: a global whose
EVERY write in the module is fw-evidenced (and which has a write at all —
a never-written global holds its initializer) is fw.

## The design question (decide at fix time)

The contract rule (45db00cf5) says a constant seeds no provenance on a
MUTABLE binding — `var x = 5 + 3 * 2` then an overflow loop must box. A
module global is mutable from every function in the module, so:

- (a) ANNOTATED global declarations only — does the language even have
  them? Top-level `var g_int: Int64 = 0` is a VarDecl with a type_ann the
  handler sees; if that spelling is accepted as the contract (same
  argument as annotated params/fields), the seed is sound and case26's
  UNANNOTATED `g_int = 0` stays dynamic (documented, like case04/05).
- (b) Module-wide single-write analysis — count every write of the name
  across the module (top-level + all functions); exactly one write, its
  RHS fw-evidenced, and no `global`-rebinding elsewhere -> fw. Sound but
  the store-count sweep must see EVERY write path (the exhaustiveness
  lesson of `_write_dest`).

(a) is the smaller, contract-consistent step; (b) would also clean
case26-as-written. The fix may land (a) and leave (b) as a follow-on.

## Fix plan (for (a), the floor)

1. Module-scoped `_fw_globals` set (gen-level, NOT per-function reset —
   it outlives individual function bodies; carry it in the lambda-lift
   snapshot or verify it needs none).
2. Seed: top-level `var NAME: <fw dtype> = <initializer>` where the
   initializer is fw-evidenced-or-constant (the annotation is the
   contract; a bignum initializer discards, like the VarDecl hook).
3. Discard: EVERY global-write path clears the name (`_write_dest`'s
   global-field branch is the natural central chokepoint — audit its
   callers for bypasses, the `_with_bind_leaf` lesson).
4. Re-assert: the global-store arms (AssignStmt 2113/2165 arms, `_write_dest`
   callers with fw-evidenced RHS) set it.
5. Read side: `_lie_global_window`'s temp gets fw evidence — or
   `_fw_evidenced_operand` gains a source for a global-window read of a
   member of `_fw_globals` (the read node is the IdentExpr; the gate can
   consult the set when `bare_global_read_plan` says the name owns here).

## Tests that prove the fix

- Annotated-global shape (`var g: Int64 = 0` + a function doing
  `g = g + 1`): dump asserts native; value build+run.
- Soundness rows: a bignum store to the global discards (next read-modify-
  write goes through the helper and answers the bignum); a write from a
  DIFFERENT function (incl. `global` + BUG-2026-018 bare-name shapes)
  discards.
- case26 as written stays dynamic until (b) lands — pinned, not regressed.
- pydiff unchanged; stdlib compile.