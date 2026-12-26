# TSTRING: the formal backend refuses a field inside a format spec (part 11)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

A t-string format spec may itself contain replacement fields; CPython
evaluates them before constructing the `Interpolation`, so the Template holds
the substituted spec text. The formal backend currently refuses it by name
(`formal/model/strings.py::tstring_build_refusal`: "a FORMAT SPEC with its own
nested field ... Bind the width to a name..."). The program

```
x = 42
w = 5
print(t"{x:>{w}}")
```

must build and print `Template(strings=('', ''), interpolations=(Interpolation(42,
'x', None, '>5'),))` on arm64 and x86_64. The interpreter already substitutes
spec fields (`myinterpreter.eval_TstringLiteral` via `_format_fstring_body`),
and the gimple lowering has `_fstring_spec_value`; the formal emitters need
the same evaluation for the spec text (using the existing spec-expression
machinery/helpers, with its runtime helper registered for linking) before
calling `mojo_interpolation_new`.

## Acceptance

- The program above builds on arm64 and x86_64 with `formal.first_build`, runs,
  exits 0, and matches CPython's output above.
- A nested spec field whose value is only known at run time (through a
  function parameter) also produces the substituted spec text rather than the
  raw `>{w}` spelling.
- The `tstring_format_spec_*` rows in `test_formal_run.py` stay green.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part11 -- \
      python3 test_formal_tstring_differs.py spec_field

It currently fails `spec_field` on both architectures with the nested-spec
refusal at build time; it must exit 0 with `PASS=2 FAIL=0`.
