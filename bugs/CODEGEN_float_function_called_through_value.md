# CODEGEN: a function that takes or returns a float is wrong when called through a value

Found 2026-12-22 while fixing floats that cross files. "Per file" is the build in which each
module is its own object and the importer sees extern declarations only; run two files that way
with `test_codegen_imported_method_none_return.run_per_file(name, {'helper': .., 'main': ..},
want, tmpdir)`, which compares the run with CPython.

## Measured

```python
# helper.py
def apply(f, x):
    return f(x)
def half(x):
    return x / 2
# main.py
from helper import apply, half
print(apply(half, 3.0), half(5.0))      # CPython: 1.5 2.5
```

Per file: `4310127796 2.5` (before 2026-12-22: `3 5`). `fs = [half]; fs[0](3.0)` prints a large
number. Methods are right: `f = b.read; f()`.

## Cause

`half` is `double (*)(int64_t)`, and `mojo_maybe_bound_call_1` calls it as a function from words
to a word. `half`'s parameter stays a word because it escapes (`exact.open_params` for
`value_fns`), but `/` makes its return a `double` whatever the evidence says.

## Next step

Give free functions the entry methods already have: `module_gen._word_entry` emits
`_mojo_word_<symbol>`, which takes and returns words and boxes a `double`. Point
`_funcptr_<symbol>` at it when the signature has a `double`, and check the readers of
`_funcptr_` that call with the typed signature (same file, `sorted(key=..)`).
