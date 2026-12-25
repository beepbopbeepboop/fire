# CODEGEN: a dict subclass's key iteration loses a bool key's boolness

Found 2026-12-24 while fixing the dict-subclass bool-key subscript read (landed
2026-12-24). The store side and `.keys()` are correct; the `for k in d` loop
over a SUBCLASS instance is not. Plain dicts are correct through both routes.

```python
class D(dict):
    pass

def main():
    o = 3 > 4
    d = D()
    d[o] = "v"
    for k in d:
        print(k)
    print(list(d.keys()))
```

- CPython: prints `False` then `[False]`.
- Compiled: prints `0` then `[False]` — the loop's key loses the bool, the
  `.keys()` view keeps it. The same loop over a PLAIN dict (`d = {}` then
  `d[o] = "v"`, or the literal `d = {o: "v"}`) prints `False` both before and
  after, so this is the subclass route only.

Cause (confirmed empirically, the exact consumer not yet read): the plain-dict
subscript store records the KEY DOMAIN with `gen._join_dict_key(obj_v,
node.target.index, it, idx_v)` (emit_stmts.py:3750, beside the value join);
the dict-subclass store arm (emit_stmts.py:3878-3888) does NOT — it stores
into `obj_v->_data` and records nothing, so the backing dict has no
`_dict_key_types` entry and `_gen_for_dict` (emit_loops.py:4605, reached for
the subclass at emit_loops.py:1644-1649) yields the key through its untracked
text path instead of the bool-aware one. The slot's runtime `keybool` mark IS
present (the store spells the key through the bool-marked constructor), which
is why the runtime-side `.keys()` view answers correctly and the codegen-driven
loop does not.

Next step: record the key domain in the subclass store arm — `_join_dict_key`
under the name that `_gen_for_dict`'s call site resolves (check whether the
record must hang off the instance name or the `->_data` expression; the plain
arm keys it off `obj_v`). Audit the subclass's other write paths (`.update`,
`setdefault`, `__setitem__` delegation) for the same missing join. Quick test:
the program above as one case expecting `False\n[False]\n`, next to the
existing dict-subclass cases in test_gimple_runner.py (case 21 family).