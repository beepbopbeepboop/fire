# CODEGEN: `d.values()` over a mixed dict loses the None slot's kind

## Symptom

A comprehension over a dict's values cannot tell a stored `None` from the
integer `0`:

```python
def probes():
    d = {"a": 0, "b": None, "c": 7}
    print("dictvals:", [v for v in d.values() if v is None])
    print("dictvals-none:", [v for v in d.values() if v is not None])
```

- CPython prints `dictvals: [None]` and `dictvals-none: [0, 7]`.
- The compiled path prints `dictvals: []` and `dictvals-none: [0, 0, 7]`
  (measured 2026-12-15, after the `is None` plain-int fix; before that fix the
  same program printed `[0, 0]` and `[7]`, also wrong).

Direct `d["b"] is None` is correct (`True`), so the loss is on the
`d.values()` iteration path.

## Measured (2026-12-15, reference compile only)

Generated C for the program above:

```c
_t11 = mojo_dict_values (d);
...
_t15 = mojo_list_get_int_fast_lenient (_t11, _t13);
v = (int64_t) _t15;
_t17 = mojo_word_is_none (v);   /* false: the None slot arrived as bare 0 */
```

`runtime/fire_runtime.c`'s `mojo_dict_values` DOES build a kinds row on the
result list (`mojo_list_set_kinds(out, kbuf)` with the dict slot kinds), but
the compile-time value has no `_word_mark_slot_kinds` mark: `_ldm_values`
(`mojo/backend_gimple/emit_methods.py`) only records `_elem_types[t] = _vt`
(the joined value ctype, `int64_t` for this mixed dict). `_compr_list_loop`
therefore takes its homogeneous int arm and reads each slot with the plain
int accessor, losing the runtime kind (None == bare 0 == int 0).

## Next step

1. In `_ldm_values` (or the dict value-kind tracker it reads), mark the result
   list `gen._word_mark_slot_kinds(t)` when the dict's value domain is not a
   single statically-known kind (a mixed value dict / one with a `None` store),
   or route `d.values()` reads through the boxed/tagged slot accessor the same
   way kinded lists do. Do NOT mark a homogeneous plain-int `d.values()` list:
   its single accessor is exact and the existing `containers/19`/`36` paths
   depend on it.
2. Pin it next to `test_dict_read_source_propagation.py` with the program
   above, expected `[None]` and `[0, 7]`; verify the pre-fix wrong output above
   still reproduces before the change.
