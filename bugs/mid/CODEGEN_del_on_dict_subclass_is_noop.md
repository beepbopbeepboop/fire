# CODEGEN: `del d[k]` on a dict subclass instance is a silent no-op

Found 2026-12-24 while fixing the dict-subclass bool-key subscript read (landed
2026-12-24; that fix is about key SPELLING on the read side, this is a missing
statement arm). Not bool-specific: any key kind.

```python
class D(dict):
    def __missing__(self, k):
        return "miss"

def main():
    d = D()
    d["x"] = 1
    del d["x"]
    print(len(d))
```

- CPython: prints `0` (the entry is deleted).
- Compiled (`fire.py build` / the gimple harness): prints `1`, exit 0 — the
  `del` did nothing. A `del d["missing"]` is also a silent no-op where CPython
  raises `KeyError`.

Cause: `_gen_stmt_DelStmt` (mojo/backend_gimple/emit_stmts.py, the
`SubscriptExpr` target chain around line 6456-6524) has no dict-subclass arm.
For `d` an instance of `class D(dict)`, `ot` is the struct type (`D *`), which
matches none of `is_dict(ot)` / `is_list(ot)` / `is_int_word_or_voidp(ot)`, so
the target falls to the final `else` and is dropped with a
`DelStmt subscript on unsupported container type` debug note. The subscript
STORE (`d[k] = v`, the `_dsw_sn` arm at emit_stmts.py:3878) and the subscript
READ (`_ls_dict_subclass`) both route to the hidden `_data` backing store; the
delete was left out.

Next step: add the missing arm to `_gen_stmt_DelStmt` mirroring the store
arm's shape — `gen._dict_subclass_of(ot)` with no `__setitem__`/`__delitem__`
override, `dp = obj_v->_data`, then `_emit_dict_item_del(gen, dp, target.index)`
(emit_stmts.py:6370, which already spells the key with the key node and raises
on a miss). Check the subclass's own `__delitem__` dispatch first (the store
arm's `_lower_struct_subscript_dunder` pattern). Quick test: the program above
as a case expecting `0\n`, plus a `del d["missing"]` KeyError case, next to
the existing dict-subclass cases in test_gimple_runner.py (case 21 family).