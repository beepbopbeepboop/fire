# A lambda parameter receiving a str through a higher-order call is typed int, so its append stores an int

**Found:** 2026-12-09 while re-measuring the module-global list append refinement.
It is NOT global-specific: the same program with a plain local list fails identically.

## Symptom

```python
def f(cb):
    cb('x')
def g():
    seen = []
    f(lambda x: seen.append(x))
    print(seen)
g()
```

prints a raw address instead of `['x']`. CPython prints `['x']`. The global-list variant
(`seen = []` at module level, `global seen` in `g`) failed the same way and is now fixed
for literal arguments (see Status); the local-list shape still fails.

## Cause (observed)

The lambda's parameter `x` has no compile-time type of its own. Its only type evidence is the
call `cb('x')` inside `f`, and nothing carried that argument type back to the lambda's parameter.
So `x` is lowered as `int64_t`, and the append takes the integer branch, which records an
`int64_t` element type for a str value.

Ruled out: the global-vs-local distinction as the whole story (both shapes failed before the
partial fix below); the write-through of append refinements to the global name
(`emit_methods._refine_list_elem`, which covers the module-global list shape above for
literal-typed appends).

## Expected

A lambda parameter that a higher-order function passes a `str` into is typed `char *` in the
lambda body, so the append stores the string and the print walks it as strings.

## Next step

1. The literal-argument grounding landed (Status below) only stamps a lambda handed directly
   to a top-level def at a call site the module walk reaches, and only in the module-global
   shape's test. Establish why the captured-local shape (`seen` a local of `g`, the `f(...)`
   call inside `g`) still lowers `x` as `int64_t` despite the stamp: whether the stamp is
   applied, whether `_lower_LambdaExpr`'s fallback reads it for a capturing closure, or
   whether captured-append seeding overrides it.
2. Non-literal arguments: `cb(name)` where `name` is a variable bound to a string is still not
   grounded. The existing `_gmi_arg_literal_ctype` already resolves an identifier to its single
   literal binder; the callee-side scan should use it (it needs the enclosing `scope_index` and
   the module `binding_index`, which the pass does not have yet).
3. Forwarded callables (`g(cb)` calling `f(cb)`) and non-`char *` argument types are not grounded.
4. Test each shape in `test_rowless_list_repr.py` `CASES` with expected `['x']`.

## Status

### 2026-12-09 — partial fix landed (literal call-site arguments, global shape)

Landed in `mojo/backend_gimple/module_gen.py`: `_gmi_lambda_callback_call_site_evidence`, run right
after `_gmi_closure_call_site_param_evidence`. For a call `f(..., lambda x: ..., ...)` to a top-level
def whose parameter `cb` (at that position) is called in `f`'s body with string LITERALS, the lambda's
unannotated parameters receive that `char *` through the existing node stamp
`_call_site_param_types`, which `_lower_LambdaExpr` already reads as a fallback behind the lambda
body's own inference (`_gmi_callable_param_literal_args` does the per-position unanimity check).

Measured with the stamp disabled vs enabled (2026-12-09, LAND adaption of
`work/bug-codegen-global-list-refined-in-funct-2`): the module-global shape
(`test_rowless_list_repr.py` case `global-list-lambda-callback-str`) fails printing a raw
address without the pass and prints `['x']` with it. The local-list symptom program above
still prints a raw address either way — that is the remaining work in Next step 1.

### What remains

- The captured-local shape above (`seen` local to the calling function).
- Non-literal arguments: `cb(name)` with `name` a variable bound to a string (measured: still
  prints a raw address in the global shape).
- A callable forwarded through a second function (`g(cb)` calling `f(cb)`) is not followed.
- Only `char *` is grounded; a container or double argument at the callable's call site is not.
