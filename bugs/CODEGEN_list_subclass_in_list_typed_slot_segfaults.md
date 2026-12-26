# A `list` subclass instance read from a `list`-typed slot segfaults

Compiled path only. Since 56983fd64 a `class K(list)` instance is a struct with a
hidden `_data: MojoList *`. Word dispatch unwraps it, but a slot STATICALLY typed
`list` hands the struct pointer to the `MojoList *` accessors, which read the
struct's type tag as the list's data pointer.

```python
class Kinded(list):
    pass

class G:
    def __init__(self):
        self.rows: dict[str, list] = {}

g = G()
g.rows['x'] = Kinded(['int', 'str'])
k = g.rows.get('x')
print(len(k), k[0], k[1])      # CPython: 2 int str
```

Compiled: SIGSEGV in `mojo_list_get_boxed`. Unwrapping at the store is wrong
(`isinstance(k, Kinded)` must still answer True), so the fix is either for a
`list`-typed read to unwrap, or for a value of a list subclass to keep such a
slot word-typed. Quick test: the program above against CPython.

The compiler itself hit this with its `_RuntimeKinded(list)` marker (stage2
`--dump` segfault) and no longer uses a subclass.
