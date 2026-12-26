# TSTRING: `t"..." if c else 1` types the whole as a Template (part 7)

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` (hard — no
slot: opus).

## Goal

A conditional expression with a Template in one arm and a number in the other
must keep both arm values. The measured program

```
def main(c):
    x = t"a" if c else 1
    print(x)
main(0)
main(1)
```

currently types the whole conditional as `MojoTStrTemplate *` and crashes on
the `1` arm (SIGSEGV in `mojo_template_repr`). It must print `1` for `c=0` and
`Template(strings=('a',), interpolations=())` for `c=1`, matching CPython.
The conditional's value type/lowering has to join/box the Template and number
arms rather than assuming a Template.

## Acceptance

- The program above prints `1\nTemplate(strings=('a',), interpolations=())\n`
  and exits 0.
- A conditional whose two arms are both Templates still prints its Template.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label tstring-part7 -- \
      python3 test_tstring_what_differs.py template_or_int_conditional

It currently fails with exit 139 / SIGSEGV in `mojo_template_repr`; it must
exit 0 with `PASS template_or_int_conditional`.
