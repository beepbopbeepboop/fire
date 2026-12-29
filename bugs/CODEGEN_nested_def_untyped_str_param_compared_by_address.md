# A str passed to an unannotated nested-def parameter is compared by address

The parameter is typed as a bare word, so a `str` built at run time and stored
through it into a list is compared by pointer: `not in` misses an equal string,
and printing the list shows numbers.

```python
def make(p):
    return p + ' *'

def gen(names):
    cands: dict = {}

    def note(k, t):
        cl = cands.get(k)
        if cl is None:
            cands[k] = [t]
        elif t not in cl:
            cl.append(t)

    for n in names:
        note('x', make(n))
    print(cands['x'])

gen(['A', 'B', 'B'])
```

CPython prints `['A *', 'B *']`; `fire.py build` prints three entries, the last
two as addresses. Annotating `note(k: str, t: str)` gives the right answer, which
is what `_note_struct_cand` in `mojo/backend_gimple/module_gen.py` does now.

Next step: in the parameter-type inference for nested defs, take the argument
types at the call sites (or make the list store and `mojo_word_contains` carry
the string kind for a word that is a registered str).
