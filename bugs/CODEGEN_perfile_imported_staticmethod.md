# CODEGEN: per file, calling an imported class's static or class method raises AttributeError

Found 2026-12-22 while fixing floats that cross files. "Per file" is the build in which each
module is its own object and the importer sees extern declarations only; run two files that way
with `test_codegen_imported_method_none_return.run_per_file(name, {'helper': .., 'main': ..},
want, tmpdir)`, which compares the run with CPython.

## Measured

```python
# helper.py
class M:
    @staticmethod
    def f(x):
        return x * 2
    @classmethod
    def g(cls, x):
        return x + 5
# main.py
from helper import M
print(M.f(3), M.g(3))                   # CPython: 6 8
```

Compiled: `AttributeError: f`. In `main.gen.c` the receiver is
`_t1 = (int64_t)0;  /* ct param or undeclared: M */` and the call goes through
`_mojo_dispatch_getattr`.

## Cause

`emit_funcs._register_imported_structs` materializes an imported Python class only when the unit
constructs it (`_py_classes`). A class that is only named has no entry, so `M` lowers to 0.

## Next step

Materialize a class that is the object of a call (`M.f(..)`) as well, and lower the call to the
definer's symbol (`helper_M_f (double)`, `helper_M_g (cls, double)`); the importer's prototype
must drop `self` for a static method. Per-file rows for both spellings, int and float.
