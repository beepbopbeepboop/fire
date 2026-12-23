# CODEGEN: a forwarded tagged word is UNBOXED at the hop — the destination parameter is never tagged

Found 2026-12-22 while landing the tagged half of `CODEGEN_closure_float_param_evidence`
(fixed; that doc is deleted). The nested-def call-site boxing (`_box_lifted_closure_call_args`)
works for a direct call; a call that FORWARDS a parameter holding a box to another function's
parameter loses the box, at module level and inside closures alike.

## Measured (reference GIMPLE backend, `test_gimple_runner.compile_mojo_to_gimple_exe`, run vs CPython)

Top-level spelling:

```python
def g(a, b):
    print(a, b)

def h(x):
    g(x, False)

def main():
    h(True)
main()
```

- CPython prints `True False`; the compiled program prints `1 False`. (`b` is right: the
  `False` LITERAL tags it via `callsite_tagged_literal_params`. `a` is wrong.)

Nested spelling (the shape that started this):

```python
def main():
    def h(x):
        def g(a, b):
            print(a, b)
        g(x, False)
    h(True)
main()
```

- CPython prints `True False`; the compiled program prints `1 0`.

## Traced mechanism (top-level form, from the generated C)

1. `main`'s call boxes correctly: `_t3 = mojo_box_from_bool(_t2); h_9f63a2(_t3);` — `h`'s `x`
   is in `_param_box_names['h']` (the `h(True)` literal evidence).
2. `h`'s body UNBOXES at the forwarding hop: `_t4 = mojo_unbox_plain(x); g_2dbb98(_t4, _t3);`
   — `g`'s `a` is NOT tagged (no literal at `g`'s call sites names it: the argument is the
   IdentExpr `x`), so `emit_infra._keep_tagged_arg` / `_callee_param_is_tagged` answer "the
   slot is a plain word" and the box is flattened to the integer.
3. `g` prints the bare 1: `mojo_cstr_or_int_str(1)` → `1`.

The missing rule is DIRECTION. `infra_infer.forwarded_param_names` flags a function's parameter
when it is forwarded to a callee parameter that is ALREADY tagged (destination -> source; the
glob.py `dir_fd` case), and `module_gen._gmh_record_param_box_names`'s worklist iterates that
relation to a fixpoint over free functions. Here the chain starts at the SOURCE's own call-site
evidence (`h(True)` tags `x`); the DESTINATION (`g`'s `a`) is untagged by every existing rule,
so the hop unboxes. No rule propagates source -> destination.

For the nested spelling the same gap has one extra closure-specific layer: the forwarding
worklist only iterates free functions (`_pb_free`), and the closure boxed set is computed per
call from the source `FunctionDef` (`_box_lifted_closure_call_args` -> `param_boxed_names`),
so a propagated destination tag must be visible to that computation too.

## Next step

1. Add a source -> destination propagation pass: for every call in every body, when the
   argument is a whole `IdentExpr` naming a parameter of the enclosing function that is in
   that function's boxed set, and the callee parameter is unannotated with a plain-word slot,
   add the callee parameter to the callee's boxed set. Iterate to a fixpoint (chains f -> g -> h).
   The source-side eligibility should mirror `forwarded_param_names`'s "every reference is a
   whole argument / return / yield" disqualifier (a parameter the body also does typed
   arithmetic on keeps the raw word — the existing rule's safe direction).
2. Decide the destination-body question the existing rule sidesteps: a destination whose body
   does arithmetic on the parameter (`a + 1`) now reads a box. CPython's `True + 1` is `2`, so
   the tagged-word box helpers are the semantically right readers — but measure what
   `untyped_param_mixed_kinds`-style bodies already do with a boxed parameter before choosing
   propagate-vs-decline; decline keeps `1 False` (wrong) instead of risking an arithmetic
   corruption, propagate matches CPython where the runtime helpers cover the kind.
3. Make the propagated set visible to both call-site computations: the free-function
   `_param_box_names` rows (the worklist's table) AND the closure path
   (`_box_lifted_closure_call_args`'s `param_boxed_names(gen, inner, lifted)` — e.g. a
   `gen._forwarded_tagged_dest[callee_key]` table merged inside `param_boxed_names`, or a
   lifted-name row registerable from the propagation pass).
4. Regression: the two programs above (top-level + nested), each failing before the fix,
   compiled and run against CPython; keep the glob.py-shaped destination -> source case green
   (`forwarded_param_names`'s own docstring names it).

## Done when

Both measured programs print CPython's output (`True False`), and the existing
`forwarded_param_names` shapes (the `_glob2`/`_isdir` None-forwarding case its docstring
records) still pass.