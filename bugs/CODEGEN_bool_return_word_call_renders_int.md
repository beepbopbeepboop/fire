# CODEGEN: a `_Bool`-returning method called through an erased word prints `1`/`0`, not `True`/`False`

## Symptom

A method whose body returns a comparison (`_Bool`) renders as the integer
`1`/`0` when it is called through an ERASED (word) receiver, where CPython
prints `True`/`False`. The compare inside the method is correct — only the
rendering of the returned `_Bool` through the word-call path is wrong. The
same method called through a TYPED receiver spells it correctly, so the two
call shapes disagree with each other as well as with CPython.

```python
class Node:
    def __init__(self, value, next_node=None):
        self.value = value
        self.next = next_node

    def tail(self):
        return self.next is None


class List:
    def __init__(self):
        self.head = None

    def push_front(self, value):
        self.head = Node(value, self.head)


def main():
    l = List()
    l.push_front(1)
    n = l.head          # an erased word (head is a word field)
    print(n.tail())     # CPython True; compiled 1
    m = Node(2)         # a typed Node* receiver
    print(m.tail())     # CPython True; compiled True (correct)
```

`python3 tools/pydiff.py --one <the file above>` reports `WRONG`, want
`True\nTrue\n`, got `1\nTrue\n` (measured 2026-12-15, this worktree, AFTER
the refs-field None-compare fix that re-enabled pydiff-ratchet; the same
`1` was measured at 1e321a0003, so the render gap is PRE-EXISTING and not
that fix's regression -- that fix closed the compare half of this program,
`m.tail()`'s False-for-the-box).

## Measured (2026-12-15, reference compile)

`Node_tail` returns `_Bool` and the compare inside it is right; the call
site through the erased word keeps the result as an integer word and
`print` renders it through the integer spelling:

```c
_Bool Node_tail (Node * self)   /* ... _t4 = <the correct compare> ... */

  /* n.tail(): the word-call path -- the _Bool arrives as an int64_t word
     and prints through the int arm */
  print(n.tail())   ->  1
  /* m.tail(): the typed-receiver path -- repr_bool spells it */
  print(m.tail())   ->  True
```

(The exact call-site emission was not isolated; the contrast above is the
measurement: same method, same return type, two receiver shapes, two
spellings.)

## Next step

1. Isolate the locus: a `_Bool`-returning method (or any `_Bool`-returning
   callable) invoked through an erased word receiver -- the bound-method /
   dispatch-call return path in emit_calls/emit_methods that keeps the
   result as `int64_t` without the `_Bool` spelling the print/repr consumers
   need. The typed-receiver path already spells it (`mojo_repr_bool`), so
   the fix is to carry the `_Bool`-ness across the word call's result (the
   return-type record the call site has -- `func_return_types` / the method's
   registered return -- should say `_Bool` at the word call site too).
2. Pin beside the typed-read/None-compare pins in test_gimple.py with the
   program above (both call shapes in one program, expected `True`/`True`
   vs CPython); verify the pre-fix `1` reproduces before the change.