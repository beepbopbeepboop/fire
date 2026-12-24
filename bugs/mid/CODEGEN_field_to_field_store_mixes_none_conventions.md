# A field-to-field store transfers the None convention mismatched (bare 0 into a box field)

`x.f = y.g` copies the word verbatim. When the two fields spell `None`
differently -- `g`'s None is the bare 0 (a refs field, stage 5c rule 1) and
`f`'s None is the shared box (a word field whose stores prove nothing else)
-- the stored word is "None" under the source's convention and the integer
0 under the destination's, so every later reader of `f` misreads it.

    class Node:
        def __init__(self, v):
            self.v = v
            self.next = None      # only None store of `next` -> word field, None = BOX
    class List:
        def __init__(self):
            self.head = None      # None + Node stores -> refs field, None = bare 0
        def push(self, n):
            n.next = self.head    # copies head's bare 0 into next's box field
            self.head = n
    ll = List()
    n = Node(1)
    ll.push(n)
    print(ll.head.next is None)   # CPython: True; compiled: False

Measured 2026-12-24 (reference-compiled vs CPython). The generated C shows
both halves: `List__init__` stores `self->head = 0LL` (refs convention) and
`Node__init__` stores `self->next = mojo_box_none()` (box convention), while
`List_push` copies the word bare -- `_t1 = self->head; n->next = _t2;` --
with no conversion. The read side then answers correctly for the word it
was handed (`mojo_word_is_none(0)` is False: a bare int 0 is not None under
the box convention), so the loss is entirely at the store.

The classification the store would need already exists per field:
`emit_infra.field_value_class` / `struct_member_none_store` answer each
field's None convention ('refs' -> bare 0, otherwise the box for a word
field). What is missing is the store site consulting BOTH fields.

## Next step

In the MemberExpr-target store lowering of `_gen_stmt_AssignStmt`
(mojo/backend_gimple/emit_stmts.py, the `isinstance(node.target,
gimple_ctypes.MemberExpr)` arms), when the RHS is a read of another struct
field (`y.g`, receiver struct known) and the two fields' None conventions
differ (source refs / destination word-box, via `field_value_class`),
convert the stored word at the store: the source's bare 0 becomes
`mojo_box_none()` in the destination. The reverse mismatch (source box /
destination bare 0) needs the mirror rule. The doc's repro above is the
quick test; the existing refs-none corpus (classes/12 linked-list family)
must stay green -- those fields keep one convention end to end and must not
pick up a conversion.

Found while fixing the None-in-word-field truthiness bug
(CODEGEN_none_in_word_field_reads_true, fixed 2026-12-24 -- that doc is
deleted with the fix): its `refs_head` shape exercises this store, and the
truthiness fix deliberately leaves it alone (the `is None` compare of a
nested field read is outside that doc's scope, which records direct-read
`is None` as already right).