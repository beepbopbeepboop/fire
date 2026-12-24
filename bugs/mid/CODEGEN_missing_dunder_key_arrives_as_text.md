# CODEGEN: a dict subclass's `__missing__` receives the key as text, not the object

Found 2026-12-24 while fixing the dict-subclass bool-key subscript read (landed
2026-12-24). That fix made the bool key FIND its entry; this is about what the
`__missing__` method is handed when the key is genuinely absent. Pre-existing
and orthogonal to the lookup: the read now agrees with the store, but the
method's argument is the key's spelling, not its object.

```python
class D(dict):
    def __missing__(self, k):
        return "miss:" + str(k)

def main():
    o = 3 > 4
    d = D()
    d["x"] = "v"
    print(d[o])
```

- CPython: prints `miss:False` (`k` is the bool object; `str(False)` is
  `False`).
- Compiled: prints `miss:0` — `k` arrives as the key's char* text. `isinstance`
  or `==` against `True`/`False` inside the method cannot work at all, and a
  program that branches on the key's type takes the wrong arm.

Scope: this is the compiled world's delivery contract for a dunder method's
key argument (`_ls_dict_subclass`'s miss branch calls the mangled method with
the key as `char *`; a `__getitem__` override receives it the same way). For
str and int keys the text coincides with CPython's `str(k)` (`"x"`, `"5"`), so
the gap is silent there; for bool (`"0"` vs `False`), None, and a non-integral
float it is a wrong answer. The tuple key's text is its repr, which does match
`str(k)`.

Next step: decide the contract, then implement. (a) Keep text delivery and
make the TEXT the display spelling per key kind — bool `True`/`False`, None
`None`, float its `repr` — so `str(k)` inside the method matches CPython;
`isinstance` still cannot work, and the decision should say so. The miss
branch already materialises a display string for word keys
(`_stable_missing_key`'s `_disp`, added 2026-12-24), so the hook exists; what
is missing is a bool/None/float display spelling for the char* key kinds.
(b) Deliver the key OBJECT (a boxed word) to the method — the honest fix for
`isinstance`, but it changes the method-call key ABI for every dunder that
takes a key, so it needs the `__getitem__`/`__contains__` overrides surveyed
first. Whichever is chosen, the quick test is the program above expecting
`miss:False\n` plus an `isinstance(k, bool)` case if (b).