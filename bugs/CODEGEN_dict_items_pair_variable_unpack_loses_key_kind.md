# CODEGEN: unpacking a PAIR from a saved `.items()` value reads slot 0 as text, so a tuple/bool key comes back garbage or as an int

Status: open, measured 2026-12-08 while adding the dict-key OBJECT regression
test (`test_gimple_runner.py`'s `gimple_dict_key_slot_keeps_the_key_object`,
committed with the dict-key fix); this is a DIFFERENT, PRE-EXISTING bug in the
loop lowering. It is reachable for a tuple key on the tree BEFORE that fix,
so it is not caused by it.

Measured (`tools/pydiff.py`, one file each):

    # tuple key
    def main():
        d = {}
        d[(1, 2)] = "x"
        items = d.items()          # a SAVED value, not the call in the for
        for k, v in items:
            print(k, v)
    main()
    CPython  : (1, 2) x
    compiled : <three bytes of garbage> x        # exit 0

    # same loop written over the call itself is CORRECT
    for k, v in d.items():          # prints (1, 2) x
        print(k, v)

    # a bool key, same shape, reads slot 0 as an INT instead:
    d = {}; d[True] = 10; d[2] = 20
    items = d.items()
    for k, v in items: print(k, v)
    CPython  : True 10 / 2 20
    compiled : 1 10 / 2 20

The generated C for the saved-value case is the evidence:

    _t13 = mojo_list_get_int (items, _t11);      /* the pair */
    _t16 = mojo_list_get_str (_t14, 0);          /* slot 0 read as a char * */
    _t17 = mojo_list_get_boxed (_t14, 1);        /* slot 1 read boxed */

while the direct `for k, v in d.items()` case reads slot 0 through
`mojo_list_get_boxed`, which is why it is right.

Root cause: the pair metadata is keyed by the C NAME the `.items()` call
returned (`gen._dict_items_val_elems`, `_dict_items_int_keys`,
`_dict_items_mixed_keys`, set by `_lower_dict_method`'s items arm). A saved
value is a different name, so `_tuple_unpack_slot_elems`
(`mojo/middle/loops_shared.py`) sees no metadata; `gen._tuple_slot_types`
still supplies `'char *'` for slot 0 (it ends up copied from the str-keyed
pair shape), and `_gen_for_list`'s `_emit_target_assign`
(`mojo/backend_gimple/emit_loops.py`) takes its `suf == 'str'` arm. For a
tuple key the word is the `MojoList *`, `mojo_list_get_str` hands it back
declared `char *`, and `print` reads the tuple header as text. For a bool key
the word is the integer 1 and prints as `1`.

Next step:
1. Make the pair metadata travel through a plain assignment (propagate the
   `_dict_items_*` sets from the RHS name to the LHS temp in the assignment
   lowering, the same way `_elem_types` / `_nested_elem_types` are carried),
   OR have `_tuple_unpack_slot_elems` answer `int64_t` for slot 0 whenever the
   iterable's slot metadata is UNKNOWN — `_emit_target_assign`'s
   `boxed_slots` path (`mojo_list_get_boxed`) then answers the pair's own row
   correctly for every key domain, which is the rule the direct-call case
   already follows.
2. Test both: a tuple key and a bool key, saved-value and direct-call loops,
   against CPython, next to `gimple_dict_key_slot_keeps_the_key_object` in
   `test_gimple_runner.py`.
3. The same shape applies to `list(saved_items)[i]` unpacking and to a saved
   `.keys()` list handed to a function that iterates it (`_dict_items_*` is
   name-keyed in both cases) — cover the ones that reproduce.
