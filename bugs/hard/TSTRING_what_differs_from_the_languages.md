SPLIT: TSTRING_what_differs_from_the_languages-part1, TSTRING_what_differs_from_the_languages-part2, TSTRING_what_differs_from_the_languages-part3, TSTRING_what_differs_from_the_languages-part4, TSTRING_what_differs_from_the_languages-part5, TSTRING_what_differs_from_the_languages-part10, TSTRING_what_differs_from_the_languages-part11
# Template strings: what still differs

The interpreter uses the host's `string.templatelib` classes, or its own of the
same behaviour on a host older than 3.14, and agrees with CPython 3.15 on the
programs of `test_tstring_gimple.py`. Open:

## Mojo source

`print(t"v={x}!")` in a `.mojo` file prints `Template(strings=...)` on all three
paths. The stdlib's `TString` (`std/format/tstring.mojo`) is `Writable`: it
writes the text with the fields filled in, `v=3!`, and `String(t"...")` is that
text. Every consumer of `TstringLiteral` has to ask the language of the source:
`myinterpreter.eval_TstringLiteral`, `emit_exprs._lower_TstringLiteral`, and the
`TEMPLATE_KIND` arms of `formal/`. In a Mojo file the literal can be what an
f-string is, as `mojo/middle/comptime.py` treats it already.

## The regular compiler

* `from string.templatelib import Template, Interpolation, convert` compiles
  the module as source: `isinstance(t, Template)` is False, `Interpolation(1)`
  prints `1`, and `Interpolation.__match_args__` raises AttributeError. The
  `type(t).__name__` is `int`. The
  names have to be the runtime's `MojoTStrTemplate` and `MojoTStrInterpolation`.
* A function that binds a name to a t-string and later to a number crashes: the
  name has the one C type `MojoTStrTemplate *`.
* A Template as a key of a dict: the key is filed by the object and lookup
  agrees with CPython, but reading the key back yielded its spelling —
  `for k in d` gave an `int` (the identity decimal) where CPython gives the
  `Template` (the slot lacked Template/Interpolation key-object provenance; fixed).
* `t"..." if c else 1` types the whole as a Template and crashes on the 1.

## The formal backend

A bare `.strings`, `.interpolations` or `.values` read is no longer refused
(fixed 2026-12-27, was part9): each answers the runtime's tuple view —
`mojo_template_strings_list` / `mojo_template_interpolations_list` /
`mojo_template_values_list`, the same helpers the compiled path calls for the
same reads — as a heap `MojoList` (`{data; len; …}`, not the frame blob's
`[count][elements…]`), classified as `TEMPLATE_LIST_KIND` with its element
suffix (chunks `str`, records `TEMPLATE_INTERP_KIND`, values
`TEMPLATE_VALUE_KIND`). What reads off them: `len` and truthiness off the
`len` field at offset 8, an element read off the `data` pointer with the
blob's own bounds check (negative indices wrap), an interpolation record's
`.value`/`.expression`/`.format_spec`/`.conversion` at the record's own
offsets, and `print` of an element through the runtime's word spelling. What
the tuple itself has no walk for is refused by name
(`template_list_refusal`): a store, an augmented store, a delete, a slice,
iteration (for-in and comprehension), a membership test, `print`/`printf` of
the tuple, `append`, and every operator but identity. Still refused: a
literal-base bare read (`(t"...").strings`), the bare element of
`interpolations` (`t.interpolations[i]` — the record word's consumers would
walk or print its address), and a subscript whose index is not a literal.
Iterating a Template is no longer a generic blob
walk (fixed 2026-12-26, was part8): `for part in t` emits the runtime's parts
view — `mojo_template_parts_list`, CPython's `Template.__iter__`: each
non-empty literal chunk and each Interpolation, in order — and walks it as a
heap `MojoList` (`{data; len; …}`, not the frame blob's `[count][elements…]`),
and each part prints through the runtime's word spelling
(`mojo_cstr_or_int_str`: the chunk's bare text, the Interpolation's
`Interpolation(...)` repr — the same helper the compiled path prints a dynamic
word with). A field inside a format spec is evaluated before the
Interpolation is built (fixed 2026-12-25, was part10).
