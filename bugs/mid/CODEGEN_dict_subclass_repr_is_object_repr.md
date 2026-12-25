# CODEGEN: a dict subclass instance prints as an object repr, not the dict's

Found 2026-12-24 while fixing the dict-subclass bool-key subscript read (landed
2026-12-24). Unrelated to keys' spelling: the instance's own repr.

```python
class D(dict):
    pass

def main():
    o = 3 > 4
    d = D()
    d[o] = "v"
    print(d)
```

- CPython: prints `{False: 'v'}` — a `class D(dict)` with no `__repr__` of its
  own INHERITS dict's repr.
- Compiled: prints `<__main__.D object at 0x105625ff0>` — the generic object
  repr, as if the class had no container base. (Address varies per run.)

The contents are reachable and correct through the working views (`list(d.keys())`
prints `[False]`, `d["x"]` reads back), so this is the repr path only, not the
backing store. For a plain user class the object repr IS CPython's answer, so
the gap is specific to subclasses of a builtin container: the repr emission
does not consult `class D(dict)`'s inherited base. A `class B(list)` /
`class X(bytes)` subclass presumably shares the gap — unverified, check.

Next step: find where the generic `<__main__.NAME object at 0x...>` repr is
emitted (the object-repr fallback for a struct with no registered repr) and
give a builtin-container subclass the base's repr: for a dict subclass, render
the backing `_data` dict's repr (the runtime's dict repr over the slot table,
key spellings included — the `keybool` mark is already on the slots). Quick
test: the program above expecting `{False: 'v'}\n`, next to the existing
dict-subclass cases in test_gimple_runner.py (case 21 family); extend to a
list/bytes subclass case if the survey confirms they share the gap.