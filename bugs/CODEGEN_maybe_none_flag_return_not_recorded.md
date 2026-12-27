# A method returning a maybe-none-FLAGGED word is not recorded, so its call site stays unmarked

The 2026-12-27 fix for `CODEGEN_not_on_unannotated_none_typed_as_int` (doc
deleted with the fix) made the method-call path consult
`_ret_boxed_word_funcs` — the record emit_stmts' return handler writes when
the returned word is a BOX/DYN KIND — and mark the result `maybe_none`. Two
shapes of the SAME mechanism still miss the record, because the handler's
condition tests the word's KIND, not its maybe-none FLAG:

1. **A method returning a field that can hold `None`** (the field read is
   marked `maybe_none` — a flag, kind PLAIN — by
   `emit_exprs._lme_struct_field`'s `field_may_hold_none` arm, so the
   handler never records the method):

       class G:
           def __init__(self):
               self.sol = None
           def get_sol(self):
               return self.sol
       g = G()
       v = g.get_sol()
       if not v: print('not-v-ok')
       else: print('BAD')
       print(v is None)

   Measured 2026-12-27 (post-fix tree): compiled `BAD / False`, CPython
   `not-v-ok / True`. Instrumented (`_ret_boxed_word_funcs` read right
   after emission, before the post-pipeline clear in `_run_pipeline`):
   `[]` — `G_get_sol` absent, while the control shape (`return
   self.d.get(k)`) records `Store_stored`.

2. **A transitive method wrapper** (`return self.a(k)` where `a` is
   recorded): the inner call site now marks the result `maybe_none` (the
   fix), but the handler's kind test does not see the flag, so `b` is not
   recorded and the outer call site gets an unmarked word:

       class Store:
           def __init__(self):
               self.d = {}
           def a(self, k):
               return self.d.get(k)
           def b(self, k):
               return self.a(k)
       s = Store()
       s.d['a'] = None
       v = s.b('a')
       if not v: print('not-v-ok')
       else: print('BAD')
       print(v is None)

   Measured 2026-12-27: compiled `BAD / False`, CPython `not-v-ok / True`.
   Instrumented: `_ret_boxed_word_funcs == ['Store_a']` — `Store_b` absent.

## Next step

Record functions whose returned word carries the maybe-none FLAG, in a set
the METHOD-call path consults (the mark is `maybe_none`, same as the
kind-based arm). Do NOT extend `_ret_boxed_word_funcs`' membership itself:
the free-function channel (`emit_calls._lnc_boxed_word_ret`) applies the
boxed+tagged+dyn TRIPLE to every name in it, and the boxed mark's BIND-box
flag makes the bind unwrap the word (`mojo_box_word`) — see
`CODEGEN_free_func_none_result_unboxed_at_bind`. A separate set (or a split
condition at the same record site, emit_stmts' `_gen_stmt_ReturnStmt`, the
`_ret_boxed_word_funcs.add` block) keeps the free channel's behavior frozen.

Check the transitive chain's EMISSION ORDER: `b`'s record depends on `a`'s
body (and call site inside it) being emitted first — source order does, but
verify the reverse-order shape (`b` defined before `a`) before pinning a
test, or make the record order-independent (a pre-pass over bodies, the
`_gmp_collect_boxed_return_names` shape).

Quick test: the two repros above, each compared with CPython on the same
text (the `test_method_none_result_truthiness.py` CASES shape).