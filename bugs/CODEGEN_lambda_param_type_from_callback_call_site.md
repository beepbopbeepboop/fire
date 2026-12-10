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

1. DONE 2026-12-09 (see Status): the captured-local shape. Cause was not the lambda body but the
   enclosing function's element kind for `seen`: `_seed_captured_append_kinds` typed the appended
   `x` with `_quick_type`, which reads an unannotated lambda parameter as `int64_t`, so `g` printed
   `seen` with `mojo_repr_list_ints`.
2. DONE 2026-12-10 (see Status): non-literal arguments. The callee-side scan now resolves an
   identifier argument through `_gmi_arg_literal_ctype`.
3. Forwarded callables (`g(cb)` calling `f(cb)`) and non-`char *` argument types are not grounded.
4. Test each shape in `test_rowless_list_repr.py` `CASES` with expected `['x']`. DONE for the
   literal, captured-local and non-literal shapes; forwarded callables are still missing.

## Done when

`python3 test_rowless_list_repr.py` passes with a case for every shape in this doc, all with
expected `['x']`: the literal argument (`global-list-lambda-callback-str`), the captured local
(`local-list-lambda-callback-str`), and the non-literal identifier argument
(`global-list-lambda-callback-name`, `local-list-lambda-callback-name`). It still needs a case for a
callable forwarded through a second function (`g(cb)` calling `f(cb)`) before the bug can be closed.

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

### 2026-12-09 — captured-local shape fixed (Next step 1)

Root cause for the local-list shape: the lambda body was already typed `char *` (the callback stamp
worked), but the ENCLOSING function `g` chose its print repr for `seen` before the lifted body was
emitted. `emit_calls._seed_captured_append_kinds` typed the append value with `_quick_type`, which
calls an unannotated lambda parameter `int64_t`, so the captured list got no `char *` kind and `g`
printed it with `mojo_repr_list_ints`. The seed now reads an unannotated lambda parameter's type from
the same `_call_site_param_types` stamp that `_lower_LambdaExpr` falls back to.

Quick test: `test_rowless_list_repr.py` case `local-list-lambda-callback-str` FAILED before the fix
(`[4365416128]` vs CPython `['x']`) and passes after. The existing case `global-list-lambda-callback-str`
still passes. `test_python_source_mut_capture.py` and `test_closure_capture_comptime_func_params.py`
pass (quick regression for the touched capture path).

### What remains (after this landing)

- Non-literal arguments (Next step 2): `cb(name)` with `name` a string variable is still not grounded.
- Forwarded callables (Next step 3): `g(cb)` calling `f(cb)` is not followed.
- Non-`char *` argument types (Next step 3).
- Next step 4: only the two shapes above are in `test_rowless_list_repr.py` `CASES`; the rest are not.

### 2026-12-10 — non-literal identifier arguments (Next step 2)

`module_gen._gmi_callable_param_literal_args` now takes the module's `binding_index` and resolves an
identifier argument of a call made directly in the callee's own body through
`_gmi_arg_literal_ctype`, against the callee's `scope_index`. A call inside a nested def still
resolves literals only, because a name there may be bound by that nested scope. The
evidence it feeds is unchanged: a unanimous `char *` at every call, else no stamp.

Quick tests: `test_rowless_list_repr.py` cases `global-list-lambda-callback-name` and
`local-list-lambda-callback-name` both printed a raw address before the fix (`[4304385760]`,
`[4368905936]` vs CPython `['x']`) and pass after. The whole file passes.
`test_closure_capture_comptime_func_params.py` passes (4/4) as the regression for the touched path.

### What remains

- Forwarded callables (Next step 3): `g(cb)` calling `f(cb)` is not followed.
- Non-`char *` argument types (Next step 3): only a `char *` callback argument is grounded.
