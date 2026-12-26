# TSTRING: a name rebound from a t-string to a number crashes (part 5)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

A function that binds a name to a `t"..."` value and later to a number must
print the number, not crash. The measured program

```
def main():
    x = t"a"
    x = 1
    print(x)
main()
```

currently compiles the local `x` with the one C type
`MojoTStrTemplate *` and dies with SIGSEGV inside `mojo_template_repr` when the
`1` is printed. It must print `1` and exit 0, matching CPython. The binding of
a t-string must not force a single `MojoTStrTemplate *` type on a name whose
later assignments are numbers (join/box the slot kind as the codegen already
does for other mixed values, or widen the variable's C type).

## Acceptance

- The program above prints `1\n` and exits 0.
- A name that is only ever bound to a t-string keeps its existing Template
  behavior (the `test_tstring_gimple.py` program and the `tstring_*` rows in
  `test_formal_run.py` stay green).

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part5 -- \
      python3 test_tstring_what_differs.py rebind_template_then_number

It currently fails with exit 139 / SIGSEGV in `mojo_template_repr`; it must
exit 0 with `PASS rebind_template_then_number`.
