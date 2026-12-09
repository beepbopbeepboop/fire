# CODEGEN: `test_gimple_cpp_core_arms.py` crashes in `_cpx_ident_expr` on a bare test double (pre-existing)

Filed 2026-12-09 while re-verifying the async-generator-as-value fix
(`CODEGEN_async_generator_value_in_coroutine_body_reads_globals`); hit by
running the neighbouring arm tests as a control. Present identically on
master (same line, master `cpp_core.py:3677`) and untouched by that fix.

## Measured state

```
$ python3 tools/memslot.py --gb 8 --label x -- python3 test_gimple_cpp_core_arms.py
...
  File "mojo/backend_gimple/cpp_core.py", line 3666, in _cpx_ident_expr
    _aa_base = ((gen._async_api or {}).get(e.name) or {}).get('base')
AttributeError: '_IGen' object has no attribute '_async_api'
```

`_cpx_ident_expr`'s compiled-async-function-as-value arm reads
`gen._async_api` directly, while its sibling arms in the same function use
`getattr(gen, '_async_api', None) or {}`. Production `GimpleGen` always
defines `_async_api`, so this only bites the test's `_IGen` double (which
sets other attributes but not `_async_api`); the file dies at its first
text case and no arm result is ever reported.

## Next step

Either read through `getattr(gen, '_async_api', None)` in that arm (the
sibling arms' own convention), or give `_IGen` the `_async_api = None`
attribute the file's other doubles already carry — then re-run
`test_gimple_cpp_core_arms.py` and confirm the whole file passes (its
later cases have never been observed green from this crash point).

## Done when

`python3 test_gimple_cpp_core_arms.py` runs to completion reporting its
pass/fail tally instead of raising `AttributeError`.
