# CODEGEN: `b.get()` on an untyped parameter makes the parameter a dict

Found 2026-12-22 while fixing floats that cross files. "Per file" is the build in which each
module is its own object and the importer sees extern declarations only; run two files that way
with `test_codegen_imported_method_none_return.run_per_file(name, {'helper': .., 'main': ..},
want, tmpdir)`, which compares the run with CPython.

## Measured

```python
# helper.py: class Box with __init__(self, w) and get(self) returning self.w
# mid.py
def val(b):
    return b.get()
# main.py
from helper import Box
from mid import val
print(val(Box(3)))                      # CPython: 3    compiled per file: 0
```

`mid.gen.c` has `int64_t mid_val (MojoDict * b)` with the body `return 0`. The method named `read`
instead of `get` is right.

## Next step

`dict.get` needs at least one argument, so a call of `.get()` with none is evidence that the
receiver is not a dict. Drop it from the attribute evidence of
`mojo/middle/infra_infer.py::_infer_param_types` (check the other dict methods for the same:
`pop()` and `update()`).
