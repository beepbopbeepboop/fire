# TSTRING: the formal backend cannot iterate a Template (part 8)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

The formal backend must lower iterating a `Template` the way CPython's
`Template.__iter__` yields its parts: each non-empty literal chunk and each
`Interpolation`, in order. Measured on the current formal path, a `for` loop
over a Template is not refused by name but is mis-lowered as a generic blob
walk (a `for part in t` program prints numbers and dies), so the iteration
must classify `TEMPLATE_KIND` and emit the runtime's parts/iteration path
(`mojo_template_parts_list` / `mojo_template_strings_list` /
`mojo_template_interpolations_list` exist in `runtime/fire_runtime.c`; check
whether a new runtime helper or an existing list view is the right one).
Non-Template iterables must be untouched.

## Acceptance

- This `.py` program builds on arm64 and x86_64 with `formal.first_build`,
  runs, exits 0, and prints CPython's
  `n=\nInterpolation(5, '5', None, '')\n`:
  ```
  t = t"n={5}"
  for part in t:
      print(part)
  ```
- Iterating a list/tuple/string still behaves as before.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part8 -- \
      python3 test_formal_tstring_differs.py iterate_template

It currently fails `iterate_template` on both architectures; it must exit 0
with `PASS=2 FAIL=0`.
