# `isinstance` of a list-subclass read back through a `list`-typed slot answers False

Compiled path only. Found while fixing the list-subclass-in-list-typed-slot SIGSEGV
(the crash is fixed; this identity gap is not).

```python
class Kinded(list):
    pass

class G:
    def __init__(self):
        self.rows: dict[str, list] = {}

def main():
    g = G()
    g.rows['x'] = Kinded(['int', 'str'])
    k = g.rows.get('x')
    print(isinstance(k, Kinded))   # CPython: True   compiled: False
main()
```

`isinstance(Kinded([...]), Kinded)` directly is True, so the class identity is
kept on the struct. It is lost at the read: the dict hands back the struct
pointer, and the codegen cast it to `MojoList *` (`_cast` / `_cast_into` in
`mojo/backend_gimple/emit_resolve.py`). `mojo_listsub_word` now unwraps that to
the instance's hidden `_data` list so `len`/subscript work, and after that
unwrap the value is a plain list, so the class is gone.

Measured: with the unwrap disabled (pre-fix behaviour) the same program also
prints `False` — the gap predates the crash fix. It is not a regression of it.

## Next step

Keep the struct identity through a `list`-typed read. Options, in order of
preference:

1. Give `isinstance(x, C)` a runtime answer for a `MojoList *` that may be a
   list-subclass instance: keep the struct pointer alongside the unwrapped list
   (e.g. a registry from the `_data` list back to its owning instance, filled
   by `mojo_register_listsub_data`'s allocator path), and have the isinstance
   lowering consult it when the static type is `list`.
2. Or keep such a read word-typed (the `mojo_listsub_word` value stays an
   int64 word and the list accessors receive it through the word-dispatch
   entry points, which already unwrap and keep `isinstance` on words).

Quick test: the program above, CPython-checked (`True`). Put it next to
`test_list_subclass_in_list_typed_slot_reads_back_as_list` in
`test_gimple_runner.py` and extend that test's program with the isinstance line
once it passes.
