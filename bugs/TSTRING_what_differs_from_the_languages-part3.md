# TSTRING: Mojo-source t-strings on the formal backend (part 3)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

The formal backend's `TEMPLATE_KIND` arms (`formal/arm64_codegen.py`,
`formal/x86_64_codegen.py`, the shared `formal/model/` helpers, and
`formal/build.py`'s `python_source` flag) must ask the language of the source.
For a `.mojo` program

```
def main():
    x = 3
    print(t"v={x}!")
    print(String(t"v={x}!"))
```

the t-string is Mojo's `TString` rendered text: both lines must print `v=3!`.
Today the formal build produces a `Template(strings=...)` repr on both lines.

Python `.py` t-strings must keep building `Template` values (the existing
`tstring_*` rows in `test_formal_run.py`). The Mojo-source rendering may use a
runtime helper or the existing f-string/text lowering, but it must not change
the Python-source Template behavior.

## Acceptance

- `formal.first_build` on the `.mojo` program above builds on arm64 and x86_64,
  runs, exits 0, and stdout is exactly `v=3!\nv=3!\n` on both architectures.
- Python `.py` t-string behavior is unchanged.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part3 -- \
      python3 test_formal_tstring_differs.py mojo_source

It currently fails `mojo_source` on both architectures with the `Template(...)`
repr; it must exit 0 with `PASS=2 FAIL=0`.
