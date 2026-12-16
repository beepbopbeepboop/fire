# CODEGEN: module-scope `for x in <set>` reads a None member as the int 0

**State: open, found 2026-12-16** while verifying the rescue of
`CODEGEN_a_none_held_in_an_int64_local_is_indistinguishable_from_zero_in_membership`
(that bug's work is landed on master — set/dict None domains, None-held-local
membership, and the set-iteration fix of `e19fc408b` — and its doc was deleted
as fixed; this is a residual shape none of those landed changes covers).

A set bound to a MODULE-SCOPE name and iterated at module scope reads its
`None` member through the int accessor: the tag-3 slot spells as the int 0.
The same code inside `def main()` is correct (`e19fc408b`, "iterating a set
yields its None member as None, not the int 0").

## What was run

Probes through `compile_to_gimple` + `gcc -fgimple` (the
`test_gimple_matches_cpython` harness shape), on master `92a73a998`, each
under `python3 tools/memslot.py --gb 8`. Expected output is CPython's on the
same source (the oracle).

Measured matrix (compiled vs CPython):

| shape | result |
|---|---|
| `s = {None}` / `for x in s: print(x)` (module scope) | **DIVERGE**: `0` vs `None` |
| `s = {None}` / `for x in s: print(x == None, x is None)` (module scope) | **DIVERGE**: `False True` vs `True True` |
| `s = {1}` / `s.add(None)` / `for x in s: print(x)` (module scope) | **DIVERGE**: `1 0` vs `1 None` |
| `s = {None}` / `t = s` / `for x in t: print(x)` (module scope) | **DIVERGE**: `0` vs `None` |
| `for x in {None}: print(x)` (module scope, LITERAL iterable) | MATCH |
| `s = {None, 1}` / `print(0 in s, None in s)` (module scope, membership) | MATCH (`False True`) |
| `d = {None: 1}` / `for k in d: print(k)` (module scope, dict) | MATCH |
| `l = [None]` / `for x in l: print(x)` (module scope, list) | MATCH |
| `for x in {"a"}` / `{b"a"}` / `{1, 2}` (module scope, non-None sets) | MATCH |
| `def main(): s = {None}; for x in s: print(x)` | MATCH (the `e19fc408b` fix) |

So the gap is exactly: **module-scope set ITERATION through a bound name**
(literal bind, `.add`, or alias — however the None gets there). Membership,
dict/list iteration, the literal-iterable for, and the in-main form are all
correct.

## What was seen

The generated C for `s = {None}` / `for x in s: print(x)` at module scope
(the `_toplevel` function):

```c
mojo_set_add_none (_t1);            /* the tag-3 slot IS stored correctly */
...
_root_globals.s = _t3;
_t6 = _root_globals.s;              /* the read is a fresh temp chain   */
_t8 = (int64_t)_t6;
_t7 = (MojoSet *)_t8;
_t9 = mojo_set_iter_new (_t7);
...
x = mojo_set_iter_val_int (_t9);    /* the INT accessor: tag 3 reads 0  */
```

The set stores the None correctly (`mojo_set_add_none`); membership answers
it correctly. Only the iteration read is wrong, and only at module scope.

## Cause (measured, not guessed)

`_gen_for_set` (`mojo/backend_gimple/emit_loops.py`, ~line 5165) picks the
element read by `ginf.set_may_contain_none(gen, it_val)`; True routes to
`mojo_set_iter_val_boxed`, False to the typed arms ending in
`mojo_set_iter_val_int`. `set_may_contain_none`
(`mojo/backend_gimple/emit_infra.py` ~13039) looks the iterable's NAME up in
`gen._set_elem_kinds`. The `'n'` kind is recorded on the set literal's TEMP
by `_lower_set_literal` (`emit_exprs.py` ~14657,
`note_set_elem_kind(gen, t, 'n')`) and travels to a BOUND name through
`carry_value_info` (`emit_infra.py` ~3293) — which is why the in-main form
works: there the loop's iterable IS the local name `s`, and the lookup hits.

At module scope the binding is stored to `_root_globals.s` and every read of
`s` mints a fresh temp chain (`_t6` int64_t word → `_t7` cast), so the name
`set_may_contain_none` is asked about (`_t7`) has no kinds row — however the
row was recorded under `s`. The element TYPE survives the same round trip
(a module-scope str/bytes/int set iterates through its typed arm correctly,
so `gen._elem_of` resolves through the global read), but the kinds row does
not. Membership is unaffected because the None-needle arm answers from the
needle side (`mojo_set_contains_none`), not from the stored kinds.

## Expected

CPython's output on every DIVERGE row above (`None`, `True True`).

## Exact next step

Make the set's kinds row survive the module-global store/read round trip —
the same journey the element type already makes:

1. Find where the module-scope global read records the element type on the
   read temp (the str-set probe proves `_elem_of` resolves through the
   `_root_globals` read; that recording site is the model). Record
   `_set_elem_kinds` there too — or have `set_may_contain_none` resolve the
   iterable back to its bound name across the global-read chain (the
   `_root_globals.<field>` → temp coercion sites), or record the row under
   the global's field name at store time and consult it on read. Whichever
   shape matches how `_elem_types` already travels.
2. Verify the `.add(None)`-on-a-global and alias (`t = s`) rows too — they
   diverge through the same read, and the store side must record `'n'` under
   whatever name the read side consults.
3. Do NOT touch the in-main path (`e19fc408b`) or the literal-iterable form;
   both are correct and the fix must leave them byte-identical.

Tests that prove it (add to `test_gimple_runner.py` next to
`test_none_set_iteration_keeps_the_none_member`, via
`test_gimple_matches_cpython`): the four DIVERGE rows above (module-scope
literal bind, `.add`, alias, and the `== None`/`is None` forms), plus the
MATCH rows as controls (literal-iterable for, membership, dict/list,
in-main). Expected output is CPython's, so write the source and check it
with `python3` first.

## Not in this doc

The in-main set-iteration fix (`e19fc408b`) and the None-held-local family
(landed 2026-12-09..12, see those commits' decision records) are done; this
doc is only the module-scope iteration read. The self-hosted path's str-set
iteration caveat (the `module_gen.py` comments that route around
`mojo_set_iter_val_int`) is a separate known workaround, not this bug.