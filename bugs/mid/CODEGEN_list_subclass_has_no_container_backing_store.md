# CODEGEN: `class B(list)` has no container backing store (not a real list subclass)

Found 2026-12-24 while surveying CODEGEN_dict_subclass_repr_is_object_repr.md
(which fixed the dict/bytes-subclass repr; bytes shared the same backing-store
shape, list does not).

```python
class B(list):
    pass

def main():
    b = B()
    b.append(1)
    b.append(2)
    print(len(b))   # expect 2
    print(b)        # expect [1, 2]
```

- CPython: prints `2` then `[1, 2]`.
- Compiled: prints `0` then `<__main__.B object at 0x...>`.

The compiled struct for `B` has no `_data: MojoList *` backing field (it only
has the type id / present bits plus an `append` name captured as a field), so
`append`/`len`/iteration do not operate on list storage and repr falls back to
the generic object repr. Contrast `class D(dict)` / `class X(bytes)`, which do
get synthesized `_data` backing stores and work as container subclasses (their
repr gap was fixed in the commit that deleted
`bugs/mid/CODEGEN_dict_subclass_repr_is_object_repr.md`).

Next step: give a builtin-list subclass the same treatment as dict/bytes
subclasses — synthesize a `_data: MojoList *` backing field, wire
alloc/init/append/len/index/iter/extend/etc. to it, and then render repr via
the list repr. The repr part is trivial once the backing store exists; the
real work is the backing-store plumbing (mirror the dict/bytes subclass path).
Quick test: the program above expecting `2\n[1, 2]\n`.
