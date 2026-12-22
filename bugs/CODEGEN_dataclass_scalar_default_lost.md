# CODEGEN: a dataclass field's default is lost: floats always, any type when imported per file

Found 2026-12-22 while fixing floats that cross files. "Per file" is the build in which each
module is its own object and the importer sees extern declarations only; run two files that way
with `test_codegen_imported_method_none_return.run_per_file(name, {'helper': .., 'main': ..},
want, tmpdir)`, which compares the run with CPython.

## Measured

```python
from dataclasses import dataclass
@dataclass
class D:
    x: int
    y: float = 2.5
print(D(1).y)                           # CPython: 2.5    compiled, one file: 0.0
```

With `y: int = 7` one file is right. With the class in another file, per file, both print 0
(`D(1, 4).y` is right).

## Cause

`_gmp_emit_struct_accessors` writes a class-body default into a new instance from the class
attribute's global, and only when the field's C type equals the global's (`field_map[_aname] ==
self._global_var_types.get(..)`); that comparison is the first thing to check for the float.
Per file the definer's `_init_D` writes no default at all, and the importer has no class attributes
of the imported class.

## Next step

Fill an omitted field in the constructor call: `emit_calls._lower_struct_constructor`'s fieldwise
arm (`Assign positional args first`) knows which fields got no argument, and the field node has
the default. That covers both; the class-attribute seeding stays for `D.y`.
