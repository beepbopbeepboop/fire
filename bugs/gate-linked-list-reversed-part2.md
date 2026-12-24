# Gate: materialize the forward=False _LinkedListIter mention

Split from `bugs/hard/gate-linked-list-reversed.md` (hard — no slot: opus).
Part 2 of 4: no backward iterator instantiation existed in the translation
unit.

## Goal

`LinkedList.__reversed__`'s return annotation is a DIRECT generic mention
`_LinkedListIter[Int, origin_of(self), forward=False,]`, not a
`Self.<alias>`. Elaboration substituted the enclosing parameters but never
enqueued the named instantiation, so `ret_type` erased to `int64_t` and no
`forward=False` `_LinkedListIter` existed anywhere in the TU.

1. In `mojo/backend_gimple/elab_intu.py`, add
   `_eval_direct_annotation_mentions` (called from `_materialize`) to
   rewrite top-level leaf direct annotation mentions into their mangled
   names and enqueue them as nested keys. Drop trailing-comma empty pieces
   and read `name=value` bracket arguments (`forward=False`) by parameter
   name.
2. In `elaborate.py` (and the mention splitter in
   `emit_resolve._materialize_generic_struct_mentions`), drop empty mention
   pieces and synthesize embedded `name=value` entries into the existing
   `kw_names` path in `bind_type_args`; teach `_deduce_prefix_from_rest`
   the `MutAnyOrigin` spelling and normalize an origin EXPRESSION
   (`origin_of(self)`, `x.origin`) to it.

## Acceptance

- `elaborate.bind_type_args` binds
  `['Int', 'origin_of(self)', 'forward=False']`,
  `['Int', 'MutAnyOrigin', 'forward=False']`,
  `['Int', 'origin_of(self)', 'forward=False', '']` and the positional
  `kw_names` spelling to `{'mut': 'True', 'ElementType': 'Int',
  'origin': 'MutAnyOrigin', 'forward': 'False'}` (and still binds the
  legacy `MutOrigin` spelling).
- The linked client C for a program using `reversed(LinkedList[Int])`
  contains a materialized `_LinkedListIter...forward...False___next__`
  instantiation (pre-fix: `forward_5_False` occurred 0 times).

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label llrev-part2 -- python3 test_linked_list_reversed_mention.py

It passes with `PASS  direct forward=False _LinkedListIter mention binds and
materializes` (exit 0).
