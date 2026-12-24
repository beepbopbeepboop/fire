# A `bool` local misbehaves as a number, a dict value/key and a list element

Plain locals, no tuple involved (found 2026-12-23):

```python
def run(n):
    o = n > 100
    print(-o)              # CPython 0, compiled False
    d = {"k": o, o: "v"}
    print(d["k"], d[o])    # CPython False v, compiled KeyError: None
run(0)
```

The compiled run stops at the `KeyError`, so these later uses in the same
function are unchecked and should be compared once it is fixed: `[o]` and
`append(o)` repr, `sum`, f-string, `str(o)`, `int(o)`, `[10, 20][o]`,
`"ab" * o`, `range(o)`, `isinstance`, and storing into a field first assigned
an int.

Quick test: add `tools/ratchet_cases/bool_local_uses.py` with the program
above and run `python3 tools/ratchet.py cases bool_local`.

The same happens to the answer of `any(...)` / `all(...)` as an element of a
tuple (measured 2026-12-24): `return any(a == 3 for a in out), 2` is printed as
`(1, 2)`, CPython `(True, 2)`.
