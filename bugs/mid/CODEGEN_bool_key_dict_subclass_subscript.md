# A bool key read from a dict SUBCLASS instance misses (compiled)

Found 2026-12-24 while fixing `CODEGEN_bool_local_uses_lose_boolness`.
Plain dicts are fixed; a dict subclass with `__missing__` is not.

```python
class D(dict):
    def __missing__(self, k):
        return "miss"

def run(n):
    o = n > 100
    d = D()
    d[o] = "v"
    print(d[o])
run(0)
```

- CPython: prints `v`.
- Compiled (`fire.py build`): prints `miss`, exit 0. The store and the read
  disagree about the key: the read misses the bool-marked entry.

Cause (not yet confirmed at the store side): `_ls_dict_subclass` in
`mojo/backend_gimple/emit_calls.py` lowers the key with
`gen._char_to_cstr(idx_type, iv)` — no `transient`, `word_ok` or `key_node`.
The bool-key arm in `_char_to_cstr` (`mojo/backend_gimple/emit_infra.py`) needs
all of those, so a `_Bool` needle falls to the plain cast. The plain-dict read
(`_ls_dict`) was fixed by passing `key_node`; this path was left out.

Next step: make `_ls_dict_subclass` take the key node and the same transient
ownership `_ls_dict` uses (the bool block is released by the store/read that
consumes it), then check the subclass STORE (`d[o] = ...` on a subclass) spells
the key the same way. Quick test: add the program above as a case to
`test_dict_mixed_join.py` (expected `v\n`) and confirm it fails first.
