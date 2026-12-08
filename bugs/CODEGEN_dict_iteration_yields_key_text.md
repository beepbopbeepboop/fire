# CODEGEN: `for k in d` yields the key TEXT, so an int-keyed dict disagrees with `d.keys()`

Status: FIXED 2026-12-08 — the measured shape below now matches CPython. The
round applied the KEY DOMAIN to ITERATION, as the next step named. BOTH dict
walks decide from `emit_infra.dict_loop_key_domain` (i.e. `_dict_key_of`, the
same table `d.keys()`/`d.items()`/`sorted(d)` type their views with) — the
`for` statement (`emit_loops._gen_for_iter`) and the comprehension
(`_lower_comprehension`'s dict arm, which had its own copy of the walk and
still handed out text), so neither can drift from the other:

- `int` (an observed integer store, or an annotated `Dict[Int, V]` name) —
  the existing integer iterator (`mojo_dict_iter_key_int`), target `int64_t`;
- `str` — the text iterator (`mojo_dict_iter_key`), unchanged, the fast path;
- `mixed` (only the runtime knows each slot's kind: a dict that crossed a
  function boundary, an untyped key word) — the loop iterates the SAME
  `mojo_dict_keys` view `for k in d.keys()` does (`lower_dict_keys_view`), so
  the two spellings cannot disagree by construction. `_gen_for_list`'s /
  `_compr_list_loop`'s kinds-aware read then binds the key OBJECT (boxed
  word; every consumer already dispatches on it — print, f-strings,
  arithmetic, string methods, dict lookup, membership).

A tuple target over a mixed dict keeps the text iterator: its lowering
unpacks the key's CHARACTERS (`for a, b in {"xy": 1}`), which a boxed key
word cannot express, and an integer key there is CPython's TypeError the
iterator already raises. The `mojo_dict_order_indices` walk is unchanged.

The consumer ABI was checked against the boxed-word path that `.keys()` loops
have always used: stringification/`len`/`startswith`/`+`/`==`/`in`, use as a
dict key, arithmetic and comparison on the `int` domain, tuple-key
subscripting, and the comprehension/genexp/dict-comprehension spellings all
match CPython. `tools/pydiff.py tools/pydiff_corpus` is 292/292 OK after the
change.

The two key-OBJECT gaps this doc used to carry (a bool key reading back as
`1`, a bytes key's view yielding its text) are unchanged, together with a
third measured on this round (a boxed integer key filing a text entry), and
now live in `bugs/CODEGEN_dict_key_slot_loses_key_object_or_domain.md`.

## Done when

`test_gimple_runner.py`'s `gimple_dict_iteration_yields_key_objects` passes:
it CPython-compares every loop decision above (including the comprehension
spellings) plus the tuple-target refusal, and it FAILED before this round
(`for k in squares: print(k + 1)` printed `-21`, and `[k + 1 for k in
squares]` printed `-11`). Run:

    python3 tools/memslot.py --gb 8 --label x -- python3 test_gimple_runner.py

Two smaller gaps in the same views, measured on the same round and NOT fixed:

- `{True: 'x'}` reads its key back as `1`: the slot keeps `ikey` with no bool
  tag, so `keys()` cannot tell `True` from `1`. CPython keeps the last key
  OBJECT (`{1: 'a', True: 'b'}` is one entry keyed `True`); the slot has
  `key_from_str` for the same question in the repr domain, and a bool marker
  would be its sibling.
- A bytes key's view yields its TEXT (`['x']` where CPython prints `[b'x']`):
  the slot's `keykind == 1` domain has its content key but no object, the
  same shape the tuple key now answers with `_DictSlot.keyobj`.
