# TEST: test_print_frees_fresh_temp.py pins a producer `str(<literal int>)` no longer emits

Found 2026-12-28 while running the print-side pins next to the mixed-word
str-dispatch ownership fix (that fix is unrelated; this red is pre-existing
and verified identical with the fix reversed).

## What was run

```
python3 test_print_frees_fresh_temp.py
```

Two of its nine cases fail with the same assertion:

* `test_print_frees_str_conversion_temp` (`print(str(12))`)
* `test_print_frees_only_after_the_last_argument` (`print(s[1:4], str(12), s[::-1])`)

```
AssertionError: no printed temp from mojo_str_word_fresh in: <the generated C>
```

## What was seen

`print(str(12))` now emits

```c
_t2 = mojo_str_from_int (_t1);
mojo_print (_t2);
free (_t2);
```

`_stringify_value`'s plain-number gate (emit_infra.py: "A proven number that
cannot be a box is spelled as one") routes a literal int to
`mojo_str_from_int`; `mojo_str_word_fresh` is only for a word whose kind is
NOT proven plain. The test looks for a printed temp produced by
`mojo_str_word_fresh`, finds none, and fails before it can check the free.

The PROPERTY the file pins still holds for the new producer: the free above
is exactly one, after the print (measured — the compile above is from this
tree). `mojo_str_from_int` is in `_OWNED_REPR_FNS` /
`_FRESH_STRING_RETURNS`, so its temp is fresh-marked and the print path
releases it. What is stale is the producer NAME in the two expectations.

## Why it stayed red

The file is not registered in `tools/suite.py` (no bucket runs it), and the
gate went in with 5b702196b (2026-12-27, "codegen: str/print/repr of an int
parameter is a number, not a class") — so no job ever saw this file turn red.

## Expected

The test green, with the property still pinned: a fresh conversion temp is
freed exactly once after the last print.

## Exact next step

1. Point the two expectations at the producer the codegen actually emits for
   a literal int (`mojo_str_from_int`), and — better, so neither arm loses
   coverage — add the unproven-word shape (`def f(x): ...; print(str(x))`
   called with a plain int, or a dyn word) that still takes
   `mojo_str_word_fresh`, pinning BOTH producers' freed-after-print.
2. Re-run `python3 test_print_frees_fresh_temp.py` (expect PASS), then decide
   whether to register it in `tools/suite.py` (it is unregistered today,
   which is why the staleness went unseen).