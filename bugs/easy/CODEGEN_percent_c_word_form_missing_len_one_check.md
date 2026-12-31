# CODEGEN: the word-form `%c` arm accepts any-length string text

**Area:** `mojo_str_percent_word` (runtime/fire_runtime.c), the `%` helper the
codegen routes a literal template through when the one operand may spread
(`_percent_operand_may_spread` in mojo/backend_gimple/emit_exprs.py, added by
36c21241b). Found 2026-12-31 while verifying the SUITE_gimplerunner rescue;
NOT a suite-job red — no test covers the shape, the job is green over it.

## What was run

```
t = ("a", "ab")
print("%c/%c" % t)
```

compiled through `test_gimple_runner.compile_mojo_to_gimple_exe` (the tuple
held in a NAME reaches the run-time helper; a tuple LITERAL or a bare string
RHS does not — `isinstance(rhs, TupleExpr) -> False`, and a `char *` RHS is
neither a list nor an `int64_t` call result):

- compiled: `rc=0`, stdout `a/ab` — the multi-char element printed as text.
- CPython 3.15: `TypeError: format argument: %c requires an integer or a
  unicode character, not a string of length 2` (exit 1).
- single-char elements (`("a", "b")`) print `a/b` on both — CPython accepts a
  one-character string for `%c`.

## What is expected

CPython's rule, which the tree already implements for the OTHER `%c` paths:
`%c` accepts an int (code point) or a string of exactly ONE code point;
anything longer is a TypeError. The compile-time path is correct —
`'%c' % "ab"` (a literal RHS, `_lower_percent_format` -> `mojo_percent_c_str`
-> `_percent_c_from_str`) raises with CPython's exact message, measured. The
word-form helper's `conv == 'c' && kind == 2` arm instead takes
`text = (char *)(intptr_t)v` (the operand's own string, borrowed) and renders
it with no length check.

## Exact next step

In `mojo_str_percent_word`'s `conv == 'c' && kind == 2` arm, mirror
`_percent_c_from_str` (runtime/fire_runtime.c ~14565, `ncp != 1` ->
`_percent_c_string_error`): `mojo_str_codepoint_len(text) != 1` ->
`mojo_raise_type_error` with the keyless `_percent_c_string_error` wording
("format argument: %c requires an integer or a unicode character, not a
string of length %lld" — the message builder at ~20537 already has it; the
raise does not have to be that function, only the wording). The borrowed-text
arm is exactly the one the `owned_text` ownership flag beside it (added with
the 2026-12-31 leak fix) deliberately does NOT free — do not conflate the two
edits.

Pins: a `test_gimple_runtime_error` row for `t = ("a", "ab"); '%c/%c' % t`
(non-zero exit, the TypeError substring) and a `test_gimple_matches_cpython`
row for the accepted shapes (`('%c' % 97)` -> `a`, single-char tuple spread)
so the fix cannot over-refuse.

## Notes for the fixer

- Pre-36c21241b this shape was WORSE: `_lower_percent_format`'s arity
  mismatch (2 specs vs 1 name RHS) degraded to printing the raw template
  text (`%c/%c`). 36c21241b made it format for real; the length check is the
  missing last step, not a regression of a previously-correct behavior.
- The `%c`-on-int arm (`kind == 0`, `(int)v` through a `%c` spec) matches
  CPython and needs no change.
- Relation to the leak fix committed 2026-12-31 (d4b1edc34): same helper,
  adjacent arm. That commit's comment at the `owned_text` declaration names
  this arm as borrowed-text; this doc is the behavior gap beside it.