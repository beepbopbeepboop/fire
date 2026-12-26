# TSTRING: a Template as a dict key is filed by its text (part 6)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

A `Template` used as a dict key must be keyed by the object itself, where the
compiled path currently files the key by its rendered text (`_repr_value` /
`mojo_template_repr` turns the key into a string, so distinct Template objects
with the same text collide). Measured on the compiled path:

```
t = t"a"
d = {t: 1}
print(d[t])
same = t"a"
print(1 if same in d else 0)
```

prints `1` then `1`; CPython prints `1` then `0` because `same` is a different
`Template` object and CPython's `Template` equality/hash is identity (looking
it up raises `KeyError`).

Make a Template key preserve object identity (and keep the ordinary key
spellings for int/str/container/tuple keys unchanged).

## Acceptance

- The program above prints `1\n0\n` and exits 0.
- Looking up the same Template object still finds its value; ordinary
  string/int/container dict keys behave as before.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part6 -- \
      python3 test_tstring_what_differs.py template_dict_key

It currently fails `template_dict_key` printing `1\n1\n` where CPython prints
`1\n0\n`; it must exit 0 with `PASS template_dict_key`.
