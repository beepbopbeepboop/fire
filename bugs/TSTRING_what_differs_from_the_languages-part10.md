# TSTRING: the formal backend refuses `+` on Templates (part 10)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

Adding two Templates must build and produce the concatenated Template the
interpreter and `test_tstring_gimple.py`'s CPython oracle expect:

```
a = t"a{1}"
b = t"b"
print(a + b)
```

prints `Template(strings=('a', 'b'), interpolations=(Interpolation(1, '1', None,
''),))`. Today the formal operator table refuses `+` on a Template
(`formal/model/values.py::string_operator_refusal` / `TEMPLATE_KIND`), although
the runtime already provides `mojo_template_concat` (see
`mojo/middle/rt_sigs.py` and `runtime/fire_runtime.c`). Lower `+` on two
Templates through that helper in both emitters (and register the helper for
the link-line scan), keeping the refusal for other Template operators and for
Template + non-Template.

## Acceptance

- The program above builds on arm64 and x86_64 with `formal.first_build`, runs,
  exits 0, and matches CPython's output above.
- `t + 1` / non-identity comparisons on a Template still refuse by name as
  before (the existing refusal rows).

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part10 -- \
      python3 test_formal_tstring_differs.py concat

It currently fails `concat` on both architectures with the operator refusal;
it must exit 0 with `PASS=2 FAIL=0`.
