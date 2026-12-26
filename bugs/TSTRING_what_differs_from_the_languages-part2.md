# TSTRING: Mojo-source t-strings on the gimple compiled path (part 2)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

In a `.mojo` source file, a `t"..."` literal must lower as Mojo's rendered
`TString` text, like an f-string, rather than as a PEP 750 `Template`. The
compiled program

```
def main():
    x = 3
    print(t"v={x}!")
    print(String(t"v={x}!"))
```

must print `v=3!` on both lines. Today
`mojo/backend_gimple/emit_exprs.py::_lower_TstringLiteral` builds a
`MojoTStrTemplate *` for every source language; it prints the
`Template(strings=...)` repr on both lines.

The lowering has to ask the language of the source (the node/compiler's source
filename), the same way the f-string lowering in `_lower_StringLiteral` and
`mojo/middle/comptime.py` do. Python `.py` t-strings must keep building the
runtime `MojoTStrTemplate` (the behavior `test_tstring_gimple.py` pins).

## Acceptance

- The compiled `.mojo` program above prints `v=3!\nv=3!\n` and exits 0.
- A compiled `.py` program `x = 3; print(t"v={x}!")` still prints CPython's
  `Template(strings=('v=', '!'), interpolations=(Interpolation(3, 'x', None, ''),))`.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part2 -- \
      python3 test_tstring_what_differs.py mojo_gimple

It currently fails `mojo_gimple` with the `Template(...)` output above; it must
exit 0 with `PASS mojo_gimple`.
