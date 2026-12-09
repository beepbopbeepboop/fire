# RUNTIME: mojo_list_extend double-stamps the kinds row when both lists have one

**Job:** none (found 2026-12-09 while fixing the `int64-native-arith` gate
job — its red was the comparison arms in `emit_exprs.py`, landed with its doc
deleted; this extend case is a different defect in the same regression file
`test_container_subscript_static_kinds.py` and is still red on master).
**Symptom:** after `d.extend(...)` on a list that already carries a per-slot
kinds row, the appended slots read back with the WRONG kind — a double slot
prints as the raw IEEE-754 bit pattern decimal, and the row ends up LONGER
than the list.

## Reproduce

`test_container_subscript_static_kinds.py::extend_mixed` (the file is not
registered in `tools/suite.py`; run it directly):

```
python3 test_container_subscript_static_kinds.py
```

measured 2026-12-09 on master `9af9040ce` (with the gate-int64-native-arith
fix applied — the failure is identical WITHOUT it, verified by reversing that
patch): `PASS=14 FAIL=1 of 15`.

```python
def f():
    d = [1, 2.5]
    d.extend([9, 8.5])
    print(d[3])   # CPython: 8.5   compiled: 4620974692658839552
    print(d[2])   # 9 (correct)
```

`4620974692658839552` is the IEEE-754 bit pattern of 8.5 read as an integer —
slot 3 is described as `'i'` after the extend.

## Where it is (root cause measured)

`runtime/fire_runtime.c`, `mojo_list_extend` (~line 18568). Two defects stack:

1. The append loop pushes every src slot through `mojo_list_append_int`, which
   goes to `_list_append_described(l, raw, 'i')` (~line 5071): when the
   destination HAS a kinds row it stamps one `'i'` byte per appended slot.
   So the src slot's OWN kind is never carried — a `'d'` slot lands in dst
   described as `'i'` (its raw bits stored verbatim, which is why the value
   is recoverable but mis-kinded).
2. The inherit block at the end (~line 18601) then does
   `_kinds_append(dr, sr->kinds, strlen(sr->kinds))` whenever BOTH rows exist
   — appending src's whole row ON TOP of the bytes the appends already
   stamped. For `d = [1, 2.5]` (row "id") extended with `[9, 8.5]` (row
   "id"): the appends grow dst's row to "idii" (4 bytes, in sync, slot 3
   wrongly 'i'), then the inherit makes it "idiiid" — 6 bytes for a 4-slot
   list. Reading slot 3 takes kinds[3] = 'i' → the raw word → the decimal
   above. The row/slot desync also mis-describes every later index.

The inherit block's own comment ("extend does not call
`mojo_list_inherit_kinds` because the destination is not fresh") shows the
intent was for it to DESCRIBE slots the appends left undescribed — true only
when dst had NO row before the appends (`_list_append_described` raw-pushes
then, and the `mojo_list_set_kinds(dst, sr->kinds)` branch fires). The
both-rows-exists branch double-stamps.

## Next step

In `mojo_list_extend`, replace the `mojo_list_append_int` loop with a per-slot
kinded push: when src has a kinds row, read `sr->kinds[i]` and push the slot
with its OWN kind byte (`_list_word_push(dst, k, src->data[i], k)` — the same
primitive `_list_append_described` uses); when src has no row, keep the raw
push. Then make the inherit block fire ONLY when dst had no row before the
appends (snapshot `mojo_list_repr_elem`/row presence before the loop, or drop
the `_kinds_append` branch entirely once the per-slot push describes every
appended slot). Keep the `dst == src` copy path and the repr_fn inherit as
they are.

Regression: `extend_mixed` in `test_container_subscript_static_kinds.py` must
pass, and the shapes the inherit block's comment protects must keep passing —
`[0, *s]` and `[*s]` (fresh dst, spread inherit), `ys.extend(ys)` self-alias
(`slice_assign_self_alias` / containers/07), and the 14 currently-green cases
in that file. `test_runtime_diff.py` and the stdlib compile are the broader
nets (extend is hot in stdlib code paths).

## Related

The sibling STORE-path bug — a subscript store keeping the list's static
kind (`a[0] = "y"` on an all-int list printing the string's address) — is
fixed, with its regression cases in `test_regress_list_slot_store_kind.py`;
that bug's own "Related" section also named a plain-append kinds-row desync
doc that no longer exists on this tree (one of the 5 dangling citations
`test_suite.py`'s dangling-refs check names — cited here by description, not
by path, so this doc adds no new dangling citation). Distinct code path
(extend), same invariant: one kind byte per slot, matching the slot's value.