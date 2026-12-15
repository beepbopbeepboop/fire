# CODEGEN: refs-only field storing bare 0 for None reads through `mojo_word_is_none`

## Symptom

`tools/pydiff_corpus/classes/12_linked_list_nodes.py` (listed in
`tools/pydiff_ok.txt`) no longer matches CPython on the current tree:

- `python3 tools/memslot.py --gb 8 --label pd12 -- python3 tools/pydiff.py classes/12_linked_list_nodes.py`
  reports `ERROR classes/12_linked_list_nodes.py` (measured 2026-12-15).
- Compiling and running the same file directly prints `False` for
  `print(ll.head is None)` where CPython prints `True`, then crashes with
  `AttributeError: value` in `LinkedList_to_list` dereferencing the NULL head.

## Measured (2026-12-15, reference compile)

`self.head = None` in `LinkedList.__init__` lowers to the refs-only bare 0:

```c
_t1 = mojo_box_none ();
_t2 = 0LL;
self->head = _t2;       /* field head is int64_t, refs-only convention */
```

but `self.head is None` lowers to a box-kind test:

```c
_t1 = self->head;
_t3 = mojo_word_is_none (_t1);   /* false for bare 0 -> "not None" */
_t4 = _t3 != 0;
if (_t4) goto bb_3; else goto bb_4;
```

`mojo_word_is_none(0)` is 0, so the None head is treated as a Node pointer
and `LinkedList_to_list` walks NULL. `LinkedList_to_list`'s `cur = self.head`
copy gets the same `mojo_word_is_none(cur)` lowering.

## Likely locus / next step

The field is a refs-only word (rule 1: non-None values are references, so the
bare 0 IS None), but `_lbt_boxed_none_compare`'s MemberExpr fallback
`_member_word_none_evidence` and `member_may_be_none_box`
(`mojo/backend_gimple/emit_exprs.py` / `emit_infra.py`) set `_maybe_none` for
any word field with a `None` store and do not see that the field's other
stores are references (`refs` class), so the compare asks the box kind
instead of keeping the bare-0 word compare. Reproduce with the single-TU
compile of `classes/12_linked_list_nodes.py`; fix the field/read classification
to keep the refs-only convention (word compare `== 0`) for such fields, and
re-run `tools/pydiff.py classes/12_linked_list_nodes.py` plus the sibling
`classes/13_binary_tree_inorder.py`.
