# CODEGEN: `list(d.items())` loses the pair kind, so `.sort()` and `sorted(list(...))` keep input order

Status: open, measured 2026-12-09 while fixing
`CODEGEN_dict_items_pair_variable_unpack_loses_key_kind` (deleted with that
fix; its regression is `gimple_saved_dict_items_pair_keeps_the_key_kind` in
`test_gimple_runner.py`). That fix made a SAVED items list carry its pair
metadata through assignment and through `sorted(<saved>)`; the `list(...)`
boundary is a different, still-open hole of the same family.

Measured (`tools/pydiff.py`, one file each):

    def main():
        d = {"b": 2, "a": 1, "c": 3}
        items = list(d.items())
        items.sort()
        for k, v in items:
            print(k, v)
    main()
    CPython  : a 1 / b 2 / c 3
    compiled : b 2 / ...        # input order, exit 0

    for k, v in sorted(list(d.items())):   # same wrong order

    # a literal list of pairs sorts correctly both ways:
    xs = [("b", 2), ("a", 1), ("c", 3)]; xs.sort()          # OK
    for k, v in sorted(xs): ...                              # OK

Generated C is the evidence:

    list(d.items()).sort() : mojo_list_sort (items, 0, 0, _t11);
    literal pairs .sort()  : mojo_list_sort (xs, MOJO_KIND_LIST, 0, _t21);
    sorted(list(d.items())): mojo_sorted_kind (_t12, 0);

Root cause (hypothesis, to confirm at the fix): `list(<items>)` goes through
`_lower_builtin_list` → `_lower_ctor_from_iterable`'s comprehension route,
whose result records no pair element kind — neither `_nested_elem_types`
nor the `_dict_items_*` trio — so consumers that derive the sort kind from
the list's recorded element type (the `.sort()` method arm in
`emit_methods`, and `_lower_builtin_sorted`'s generic branch in
`emit_calls`) answer kind 0 and order the pair pointers. Unpacking the
result still reads correctly because an unrecorded iterable falls back to
the boxed slot read; only the ORDER is wrong, silently.

Next step:
1. In the `list()`/`tuple()` ctor route, when the iterated source is a
   dict-items list (`av in gen._dict_items_val_elems`), record the pair
   shape on the result the way the creation sites do: the `_dict_items_*`
   trio together, and whatever `_nested_elem_types` entry a literal pair
   list carries, so both sort consumers derive `MOJO_KIND_LIST` without a
   new special case per consumer.
2. Pin both shapes above (`.sort()` method and `sorted(list(...))`, str and
   tuple keys) against CPython next to
   `gimple_saved_dict_items_pair_keeps_the_key_kind` in
   `test_gimple_runner.py`.
3. Check the neighbouring boundaries that rebuild a list from pairs
   (`tuple(d.items())`, a comprehension `[p for p in d.items()]` later
   sorted) and cover whichever reproduce.
