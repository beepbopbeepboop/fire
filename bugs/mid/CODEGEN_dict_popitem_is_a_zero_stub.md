# CODEGEN: `dict.popitem()` is a zero stub — it answers 0, removes nothing, and never raises on an empty dict

## Measured (2026-12-29)

    d = {'a': 1}
    print(d.popitem())
    e = {}
    try:
        print(e.popitem())
    except KeyError as ex:
        print('caught', ex)

CPython: `('a', 1)` then `caught 'popitem(): dictionary is empty'`.
Compiled (`fire.py build`, same tree): `0` then `0`, exit 0 — the try block
never fires, and the first row is a bare 0 where CPython answers the pair.

## Root cause

The `popitem` arm of `_lower_dict_method` (mojo/backend_gimple/emit_methods.py,
`if method == 'popitem':`) emits only the frozendict guard and returns
`'int64_t', gen._new_val('int64_t', '0')`. There is no runtime call, no
removal, no pair, no raise — the method is unimplemented, and it is silent
about it. (Found while working the no-default `.pop` cluster; `popitem` is a
different method with a different fix, so it gets its own doc.)

## Next step

* Runtime: a `mojo_dict_popitem(MojoDict *d)` that removes the entry CPython
  removes (the runtime already tracks insertion order — `seq` per slot and
  `mojo_dict_order_indices` — which is the order `.items()` iterates; CPython's
  popitem is documented "arbitrary" and implemented last-inserted-first),
  answers the (key, value) pair, and raises the real catchable KeyError with
  CPython's own message `'popitem(): dictionary is empty'` on an empty dict
  (the raise machinery the subscript family uses; the frozen-dict TypeError
  order follows `_dict_del_k`). The pair answer follows the model's pair
  convention — the `.items()` pair machinery (`mojo_mark_as_tuple`, the kinds
  row, the pair repr walkers) is what `k, v = d.popitem()` and
  `print(d.popitem())` already resolve against for `.items()`.
* Codegen: the arm calls it and marks the result as the pair word (the marks
  the `.items()` arm puts on its pair temp), so unpacking, print and the
  tuple/kinds machinery answer by kind.
* Registration surface for the new runtime name: `runtime/fire_runtime.c` +
  `.h`, `python3 tools/gen_rt_sigs.py`, `gimple_codegen._RUNTIME_FUNCS` +
  `._KNOWN_SIGS`, a ladder rung in `test_runtime_header_scan.py`, then
  `python3 test_runtime_header_scan.py --fix` (no `_kw` twin needed:
  popitem takes no key).

## Test

Ratchet case in `tools/ratchet_cases/`: the two programs above — the pair row
(`('a', 1)`), the empty-dict raise (must RAISE in both engines), an unpack
row (`k, v = d.popitem(); print(k, v)`) and a post-pop `len` row. Run
`python3 tools/ratchet.py cases -j 1 <name>`.
