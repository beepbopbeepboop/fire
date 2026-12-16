# `for x in enumerate(lst):` single-target binds the INDEX to x and drops the value

Found 2026-12-16 while fixing `CODEGEN_zip_bytes_literal_elab_element_type`
(that fix is landed; this is an unrelated PRE-EXISTING defect measured on the
same edge sweep — byte-identical wrongness before and after that fix, and it
does not involve bytes at all). Repros via `compile_mojo_to_gimple_exe`, run
under `python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`; the
interpreter (`python3 fire.py run`) is the parity reference and prints the
pairs.

```python
for x in enumerate(['a', 'b']):
    print(x)          # compiled: 0 / 1 (one decimal per line), want (0, 'a') / (1, 'b')
```

GENERAL, not bytes-specific: the str probe prints `0\n1\n` the same way
(measured), and so would any element type. What works: the TWO-target form
over str AND bytes alike (`for i, v in enumerate(['a', 'b'])` ->
`0 a` / `1 b`; `for i, v in enumerate([b'a', b'b'])` -> `0 b'a'` /
`1 b'b'`), the starred form (`for i, *rest in ...`), and the value forms
(`list(enumerate(...))` — for str/int/bytes; the bytes value form was a
separate defect — the element printed as its pointer decimal — fixed
2026-12-16 by routing bytes-valued pair specs to `mojo_repr_list_pairs_b`).

## Root (measured from the generated C / the lowering source)

- `_gen_for_enumerate` (`mojo/backend_gimple/emit_loops.py:3199-3210`): a
  bare single target takes the `elif isinstance(target, str): parts =
  [target, '_enum_val']` arm — the USER's name lands in the INDEX slot
  (`idx_var = parts[0]`, `raw_val = parts[1]` = an internal temp the user
  never sees), so the loop stores the index in x and the value is discarded.
  CPython — and this tree's own interpreter, measured `(0, 'a')` /
  `(1, 'b')` — binds the whole PAIR to a single target.

## Next step

1. Single-target semantics: bind the PAIR to the user's name. The pair
   representation the rest of this area already builds is the marked 2-slot
   runtime list (`mojo_mark_as_tuple`'d, `_lower_builtin_enumerate_value`
   emits exactly that shape), so the loop's target can be that list and the
   print/render path already knows it (`mojo_repr_list_pairs*`). Check the
   `_SIterEnumPair` in-TU arm (emit_loops.py:3169-3176) and
   `_gen_for_enumerate_generator` for the same single-target gap — the
   generator arm was measured only with two targets here.
2. Quick test: the str + bytes single-target repros above through
   `compile_mojo_to_gimple_exe`, exact stdout compare, plus the two-target
   and starred guards that must not move.