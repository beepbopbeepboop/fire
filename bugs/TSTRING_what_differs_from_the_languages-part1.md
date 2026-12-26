# TSTRING: Mojo-source t-strings on the interpreter path (part 1)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

In a `.mojo` source file, `t"..."` is the Mojo language's rendered text
(`TString` is `Writable`), not Python's PEP 750 `Template`. Running

```
def main():
    x = 3
    print(t"v={x}!")
    print(String(t"v={x}!"))
```

through `fire.py run` must print `v=3!` on both lines. Today
`myinterpreter.eval_TstringLiteral` returns a `Template(...)` repr for `.mojo`
files as well as `.py` files (measured:
`Template(strings=('v=', '!'), interpolations=(Interpolation(3, 'x', None, ''),))`).

The consumer has to ask the source language (`self.filename` ending in `.py`),
the way `eval_StringLiteral` handles Mojo f-strings and
`mojo/middle/comptime.py` already treats the literal as text. Python `.py`
t-strings must keep returning the host/runtime `Template` (the behavior
`test_tstring_gimple.py` pins).

## Acceptance

- `fire.py run` on the `.mojo` program above prints `v=3!\nv=3!\n` and exits 0.
- A `.py` program `x = 3; print(t"v={x}!")` still prints CPython's
  `Template(strings=('v=', '!'), interpolations=(Interpolation(3, 'x', None, ''),))`.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part1 -- \
      python3 test_tstring_what_differs.py mojo_interpreter

It currently fails `mojo_interpreter` with the `Template(...)` output above; it
must exit 0 with `PASS mojo_interpreter`.
