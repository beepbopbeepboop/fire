# `len` of a dict-subclass read back through a `dict`-typed slot is an address

Compiled path only. The dict twin of the list-subclass-in-list-typed-slot SIGSEGV (that crash is
fixed for lists; the same root cause is open for dicts).

```python
class Kd(dict):
    pass

class G:
    def __init__(self):
        self.rows: dict[str, dict] = {}

def main():
    g = G()
    d = Kd()
    d['a'] = 5
    g.rows['x'] = d
    k = g.rows.get('x')
    print(len(k), k['a'])   # CPython: 1 5   compiled: 4375798784 5
main()
```

Measured on this branch. The dict store is `mojo_dict_set_struct` (raw struct
pointer, kind 5). The read is `mojo_dict_get_int` cast to `MojoDict *`.
`mojo_dict_subscript_boxed` unwraps through `_dictsub_unwrap`, so `k['a']` is
right; `mojo_dict_len` does not unwrap, so `len(k)` reads the struct header.

## Next step

The list fix (`mojo_listsub_word`, `_listsub_word_for_list` in
`mojo/backend_gimple/emit_resolve.py`) is the template: add
`mojo_dictsub_word` in `runtime/fire_runtime.c` that returns
`_dictsub_unwrap((MojoDict *)w)`, declare it in `fire_runtime.h` and
`gimple_codegen.py`'s signature table, and call it from `_cast`/`_cast_into`
for a word cast to `MojoDict *`. Check the `isinstance` identity question
(CODEGEN_list_subclass_isinstance_through_list_slot) the same way.

Quick test: the program above against CPython, added to `test_gimple_runner.py`
next to `test_list_subclass_in_list_typed_slot_reads_back_as_list`.
