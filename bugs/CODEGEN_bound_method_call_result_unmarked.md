# A call through a BOUND METHOD VALUE does not consult the return records, so its result stays unmarked

The 2026-12-27 fix for `CODEGEN_not_on_unannotated_none_typed_as_int` (doc
deleted with the fix) made the named-method call path
(`emit_methods._lower_struct_method_call`) consult
`_ret_boxed_word_funcs` and mark the result `maybe_none`. A call through a
bound-method VALUE (`f = s.stored; f('a')`) goes through a different path
and still hands an unmarked word to the bind:

    class Store:
        def __init__(self):
            self.d = {}
        def stored(self, k):
            return self.d.get(k)

    s = Store()
    s.d['a'] = None
    f = s.stored
    v = f('a')
    if not v: print('not-v-ok')
    else: print('BAD')

Measured 2026-12-27 (post-fix tree): compiled `BAD`, CPython `not-v-ok`.
The callee IS recorded (`_ret_boxed_word_funcs` contains `Store_stored`,
instrumented post-emission) — the bound-method call path simply never reads
the set: `_ret_boxed_word_funcs` has exactly four references in the tree
(the init in gimple_codegen, the record site in emit_stmts'
`_gen_stmt_ReturnStmt`, the free-function consumer
`emit_calls._lnc_boxed_word_ret`, and the new method-call arm), none in the
bound-method / fnptr-call lowering.

## Next step

At the bound-method call-result site (the path `f('a')` takes —
`_lower_bound_method_call` / the `mojo_fnptr_call_N` dispatch, wherever the
call's result word is produced for a value obtained from
`mojo_bound_method_new`), look the callee's recorded name up — the bound
method carries its C symbol — and mark the result `maybe_none` exactly as
`_lower_struct_method_call`'s `_ret_boxed_word_funcs` arm does (same two
keys: the bare name and the qualified symbol).

Quick test: the repro above compared with CPython on the same text, added
to `test_method_none_result_truthiness.py` (its CASES shape).