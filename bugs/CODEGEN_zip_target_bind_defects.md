# Zip target binds are wrong in three shapes (found while fixing globcompiled)

Found 2026-12-15 by probing siblings of the `globcompiled` fix
(`_lbt_boxed_none_compare` fold restriction, branch
`work/fix-gate-globcompiled`). None of these is caused by that fix — the
`is None` shape already answered wrong at last-working `1c0c4660ce` (plain
word compare) and the culprit fold `4d144243c` masked it; the other two
shapes do not involve the None compare at all. No repo test pins any of
them (the bec8246d gate was red only in `globcompiled`).

All repros via `compile_mojo_to_gimple_exe` (the `test_gimple_runner`
helper), `python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`.

## 1. `a is None` on a zip target answers True for the integer 0

```python
xs = [0, 7]; ys = [10, 20]
print([a is None for a, b in zip(xs, ys)])   # compiled [True, False], want [False, False]
for a, b in zip(xs, ys):
    print(a is None, b is None)              # first iteration True False, want False False
```

Instrumented facts (`_lbt_boxed_none_compare` wrapper): comprehension
target `_shadow1_a` carries kind BOX (4) flags 12, not tagged, not in
`_dyn_word_locals` — the kind-read arm declines it (identity op on an
untagged BOX ident fails the second gate), the proven-int fold has no
evidence (fw negatives include BOX), so it falls to the word compare
against the bare-0 None word. Statement target `a`/`b` carry kind PLAIN
flags 0 with no evidence at all.

Next step: give zip element binds the same treatment list binds get —
when the slot's recorded element type is a proven int, the target is a
proven plain int (mark at bind, scoped like the enumerate-index marks in
`emit_loops._mark_loop_idx_int`). The comprehension pair-slot read marks
the temp BOX, and `mark_int_word` never demotes BOX, so that path needs
the slot-kind evidence consulted at the compare (or the bind to not
carry BOX for a proven-int slot) — decide from the pair-slot bind site
in `_compr_list_loop`'s tuple unpack.

## 2. Single-argument zip binds garbage / nothing

```python
for a in zip([0, 7]):
    print(a)                  # compiled prints two garbage pointer decimals
print([a for a in zip([0, 7])])   # compiled [], want [(0,), (7,)] (pairs)
```

Statement form binds the raw pair-list pointer; comprehension form
yields an empty list. Two-argument zip statement works (`0 10 / 7 20`).

Next step: `_gen_for_zip` (emit_loops.py:2298) and the comprehension
zip dispatch — a 1-sequence zip still yields 1-tuples; check where the
pair-synthesizing arm assumes >= 2 sequences / a tuple target.

## 3. Bare-element two-argument zip comprehension is empty

```python
print([a for a, b in zip([0, 7], [10, 20])])   # compiled [], want [0, 7]
```

The same comprehension with element `a is None` appends twice
(`[True, False]`), so iteration runs; appending the bare BOX-kind
element word drops/skips it. Compare `_gen_compr_append`'s handling of
the pair-slot BOX bind against the `is None` element shape.

Next step: dump the generated C for both element shapes and find where
the bare-element append diverges.
