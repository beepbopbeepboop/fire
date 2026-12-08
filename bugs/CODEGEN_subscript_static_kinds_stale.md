# CODEGEN: subscript reads on heterogeneous lists pick their accessor from a compile-time kinds snapshot — in-place mutations (sort/reverse/del) move the slots and the snapshot still describes where the literal put them

Status: open. Measured 2026-12-07 after the list-ordering fix
(2637c866f). A PRE-EXISTING class: the reverse/del shapes predate that
fix (its diff touches neither the subscript lowering nor reverse); the
sort+subscript shape was newly EXPOSED by it (before, `.sort()` on a
mixed row was the TypeError Python raises, so the shape was unreachable).
The PRINT/repr half of the same staleness is fixed — `mojo_repr_list_kinds`
now reads the list's own row (2637c866f); this doc is the SUBSCRIPT half.

## Measured state (every row exits 0)

| shape | CPython | compiled | verdict |
|---|---|---|---|
| `ys = [1, 2.5]; ys.reverse(); print(ys[0])` | 2.5 | **4612811918334230528** (the double's IEEE bits as an integer) | WRONG — pre-existing |
| `zs = [1, 2.5, 3]; del zs[0]; print(zs[1])` | 3 | **1.5e-323** (the plain int 3 reinterpreted as IEEE bits) | WRONG — pre-existing |
| `ws = [3, 2**100, 2.5]; ws.sort(); print(ws[0])` | 2.5 | **4612811918334230528** | WRONG — exposed by 2637c866f |
| same program, `print(ws[2])` | 1267650600228229401496703205376 | **2.47235464649e-312** (the 'I' box as a double) | WRONG |
| `vs = [3, 2**100, 2.5]; vs.pop(0); print(vs[0])` | 2^100 | 2^100 | ok — COINCIDENCE (slot 0 stays 'i'-kinded; the answer is right for the wrong reason) |

The wrong accessor is chosen per slot from the compile-time snapshot:
the measured emission for `ws[0]` after the sort is
`mojo_list_get_int_checked(xs, _t10)` — an INT accessor for a slot that
now holds a double's bits — and the del case emits a DOUBLE accessor for
a plain int, whose word it then reads as IEEE bits.

## Root cause (direction — the fix round must measure)

A heterogeneous scalar literal records its per-slot kinds TWO times
(emit_exprs.py, the literal builder, ~10454-10490):

- the RUNTIME row (`mojo_list_set_kinds` at construction), which the
  runtime keeps in step with the slots — `_mojo_permute_by` swaps it,
  `mojo_list_reverse` rebuilds it, `remove`/`del` shift it through
  `_kinds_remove_byte` — and which travels with every copy and slice;
- a STATIC entry in `gen._struct_slot_kinds` (a compile-time snapshot),
  which `_list_repr_fn` AND the literal-index reads consult before the
  list-wide `_elem_types` ctype.

The snapshot cannot know about mutations, so after any in-place
reorder/shift the subscript emits the accessor the slot USED to need.
The repr consulted the same table until 2637c866f gave the runtime row
precedence there; subscripts have no such precedence.

Fix directions (measure, then choose):

1. subscript lowering for heterogeneous-list values reads the slot's
   LIVE kind at run time — a row-aware accessor dispatching on the list's
   own kinds row (`mojo_list_slot_kind` / `mojo_list_get_boxed` are the
   in-tree precedents) — so no compile-time fact can go stale; or
2. in-place mutation sites invalidate/refresh the value's static entry
   (the mutator set is small — sort/reverse/append/extend/insert/remove/
   pop/clear/del-item/slice-assign — but the row-sync must be verified
   for EACH before relying on it; pop/append/extend/insert are unverified
   even for the runtime row); or
3. the static table serves only provably-immutable values (struct format
   strings, tuples, literals never bound to a mutable name).

## Scope notes

- The repr half is FIXED (live-row precedence in `mojo_repr_list_kinds`,
  2637c866f) — do not re-fix it here; the element-repr thunk's precedence
  over the kind bytes is unchanged.
- The same static-table consult feeds `_list_repr_fn`'s helper selection
  and the literal-index reads; sweep EVERY consumer of
  `gen._struct_slot_kinds` for mutation staleness, not just subscripts.
- `print(xs)`/`print(xs[i])` after the same mutations: print(xs) is
  fixed; print(xs[i]) is this doc.
- Uniform-kind lists are untouched by the class (a permutation of equal
  bytes is the same bytes); tuples and struct formats are immutable.

## Tests that prove the fix

- The measured table as pydiff corpus rows and a three-engine
  test_runtime_diff row (the interpreter is pure Python and already
  right).
- Controls: uniform lists, tuples, struct-format unpacking, and the
  pre-mutation reads keep their current answers.
- One shape per mutating method (sort/reverse/append/extend/insert/
  remove/pop/clear/del-item/slice-assign) with a read AFTER the
  mutation — the row-sync verification for direction 2, or the exercise
  for direction 1.