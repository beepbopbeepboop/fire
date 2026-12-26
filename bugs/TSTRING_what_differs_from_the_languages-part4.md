# TSTRING: `string.templatelib` import names are the runtime types (part 4)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

In the regular (gimple) compiler, `from string.templatelib import Template,
Interpolation, convert` must bind the source names to the runtime's
`MojoTStrTemplate` / `MojoTStrInterpolation` types instead of compiling
CPython's `string.templatelib` Python module as source (or leaving `convert`
unresolved). The measured failures on

```
from string.templatelib import Template, Interpolation, convert
t = t"n={1}"
print(isinstance(t, Template))
print(Interpolation(1))
print(Interpolation.__match_args__)
print(type(t).__name__)
print(type(Interpolation(1)).__name__)
print(convert(1, "r"))
```

are `isinstance(t, Template)` False, `Interpolation(1)` printing `1`,
`Interpolation.__match_args__` raising AttributeError, `type(t).__name__` and
`type(Interpolation(1)).__name__` both `int`, and `convert` unavailable in
compiled mode.

`Template` and `Interpolation` have to name the runtime's `MojoTStrTemplate`
and `MojoTStrInterpolation`; `convert` has to be callable with CPython's
behavior for the conversion it is given.

## Acceptance

- The program above prints:
  `True`, `Interpolation(1, '', None, '')`,
  `('value', 'expression', 'conversion', 'format_spec')`,
  `MojoTStrTemplate`, `MojoTStrInterpolation`, `1` — one per line.
- Python t-strings that never import `string.templatelib` keep working
  (`test_tstring_gimple.py`).

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part4 -- \
      python3 test_tstring_what_differs.py templatelib_names

It currently fails `templatelib_names` (prints `False`, `1`, `AttributeError`,
`int`, `int`, and an unavailable-convert message); it must exit 0 with
`PASS templatelib_names`.
