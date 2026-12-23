# CODEGEN: per file, a subclass of an imported class has none of its base's methods

Found 2026-12-22 while fixing floats that cross files. "Per file" is the build in which each
module is its own object and the importer sees extern declarations only; run two files that way
with `test_codegen_imported_method_none_return.run_per_file(name, {'helper': .., 'main': ..},
want, tmpdir)`, which compares the run with CPython.

## Measured

```python
# helper.py
class Box:
    def __init__(self, w):
        self.w = w
    def read(self):
        return self.w
# main.py
from helper import Box
class Sub(Box):
    def dbl(self):
        return self.w * 2
b = Sub(3)
print(b.read(), b.w, b.dbl())           # CPython: 3 3 6
```

Compiled: `AttributeError: 'Sub' object has no attribute 'read'`. The same with an int or a
float. A subclass in the same file as its base works across files.

## Cause

`_merge_struct_inheritance` copies a base's fields and methods into the subclass, from the
`StructDef`s of the unit. Per file the base is an extern, so nothing is merged: `Sub(3)` runs no
`__init__`, and `Sub`'s struct lacks `w`.

## Next step

Before the unit's merge, add the imported base's `StructDef` (`gen._parsed_import(module)`, which
already carries the float slots) to the list the merge reads, for `.py` homes only. The inherited
methods are then compiled again in this unit against `Sub`'s layout, as the definer does for its
own subclasses. The base's module globals resolve through its module, not this one: check a base
method that reads one. The generated C of the stdlib will change where a class derives from
another file's class; review those modules.
