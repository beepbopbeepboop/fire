# A module-level list appended from a lambda is printed as a list of ints

**Found:** 2026-12-09 while fixing `gate:pydiff-ratchet`.

## Symptom

```python
def for_each(items, callback):
    for x in items:
        callback(x)
seen = []
for_each([1, ''], lambda x: seen.append(type(x).__name__))
print(seen)
```

prints raw addresses such as `[4375249064, 4375252800]`. CPython prints
`['int', 'str']`.

## Cause (observed)

The list is declared at module level, so the codegen types `seen` as
`list[int]` and emits `mojo_repr_list_ints(...)` for the print. The elements
are appended with `mojo_list_append_str` (the `type(x).__name__` result is a
`char *`), so the int walker reads the string pointers as integers. The same
program with `seen = []` inside `def main()` (as in
`tools/pydiff_corpus/funcs/34_callback_each_element.py`) uses the kinds-aware
`_mojo_repr_list` and prints correctly.

## Expected

The print of a list whose elements are appended with both int and str values
uses a walker that matches each element's kind, at module level as in a
function.

## Next step

Find where the module-level empty-list literal `seen = []` gets its element type
(the global type inference for `[]` plus an append from a lambda in another
function), and make an append of a `char *` element widen the list's element
type to `str`/mixed so `print` does not take the int path. Test: the program
above, with the expected output, in `test_rowless_list_repr.py`.
