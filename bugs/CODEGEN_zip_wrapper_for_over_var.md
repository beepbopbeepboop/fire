# `for <target> in <var>` over a variable holding a zip wrapper: by-value tuple element is not unpacked / printed

Found 2026-12-16 while probing whether the `enumerate`-wrapper variable fix
(`bugs/CODEGEN_enumerate_wrapper_for_over_var.md`, fixed and deleted the same
day) generalizes to the other iterator factories.  `map` single-target over a
variable already works; `product` is unavailable in the Python front-end; the
`zip` wrapper still fails.

Repro through `compile_mojo_to_gimple_exe` (run under
`python3 tools/memslot.py --gb 8 --label x -- python3 <mini>`):

```python
x = zip([1, 2], ['a', 'b'])
for i, v in x:
    print(i, v)
```

```python
x = zip([1, 2], ['a', 'b'])
for p in x:
    print(p)
```

Both also fail when wrapped in `def f(): ...; f()`.

- Multi target: gcc fails with `expected ')' before ',' token` at
  `MojoTuple_3e445695a414 (i, v);` — the whole tuple target is declared as one
  variable of the wrapper's by-value tuple element type, interpolated into the
  declarator.
- Single target: it compiles and links, but prints a raw decimal pointer twice
  (`1873702224\n1873702224\n`) where CPython/interpreter prints
  `(1, 'a')\n(2, 'b')\n`: `p` is bound as the by-value `MojoTuple_*` struct and
  `print(p)` falls into the `%s`/`sprintf` formatting path on it.

What was expected: `for i, v in x` prints `1 a\n2 b\n`; `for p in x` prints
`(1, 'a')\n(2, 'b')\n`; `next(x)` likewise returns the pair value.

## Root (measured, not guessed)

The `out-res` zip record (`elab_intu._seed_out_res_factory`, `kind='out-res'`)
carries its per-inner element types in `args`, not `multi_args`, and its
`__next__` returns the synthesized tuple STRUCT by value (`MojoTuple_...`,
with `_0`/`_1` fields), not a list-backed tuple pointer.  `_gen_for_struct_iter`
`_struct_iter_multi_slots` only knows `multi_args` and enumerate's list-backed
pair, so a variable-held zip wrapper gets no slot ctypes and falls to the
single-variable declarator; the single-target path has no case for a by-value
tuple struct either and binds/prints the struct as an integer-like word.

## Next step

1. In `_gen_for_struct_iter`, when the wrapper's `__next__` registered return
   `elem_type` is a synthesized tuple struct (a non-pointer struct in
   `struct_field_types` whose `_<i>` fields are the tuple slots), call `__next__`
   into a by-value struct temp and unpack each slot from `temp._<i>` with the
   field's registered ctype for a multi target (or for a single target
   materialize it into the marked pair list/slot record `_emit_enumerate_pair`
   builds, so printing/subscripting it matches the direct `zip(...)` loop).
2. Quick test: the two repros above (module scope and function scope) plus
   `next(x)`, exact stdout compare, next to
   `test_gimple_enumerate_wrapper_for_over_var.py`.
