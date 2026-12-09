# TEST: `test_string_literal_lexing.py` crashes on master (`TstringLiteral.is_interpolated`)

Filed 2026-12-09 while fixing the PEP 750 t-string gimple lowering. The file is
not registered in `tools/suite.py`, so no gate runs it and the crash has been
invisible.

## What I ran

    python3 test_string_literal_lexing.py

on master (`1a218f6ad`) in a clean worktree.

## What I saw

    File ".../test_string_literal_lexing.py", line 722, in our_literal_flag
        return lit.value, lit.is_interpolated
                           ^^^^^^^^^^^^^^^^^^^
    AttributeError: 'TstringLiteral' object has no attribute 'is_interpolated'

The file stops at the first failing check (`main()` has no handler), so the
rest of the checks never run.

## Why

`our_literal_flag` (line ~719) assumes the statement's value is a
`StringLiteral`, and `FLAG_ROWS` (line ~735) has a t-string row,
`interpolated_t_string` (`a = t"v={v}"`, value `'t"v={v}"'`,
`is_interpolated=True`). `fire_compiler.Parser` now produces a
`TstringLiteral` with structured `parts` for a `t"..."` literal rather than a
`StringLiteral` with an `is_interpolated` flag, so the attribute does not
exist. (`body_that_starts_with_t_quote` is an ORDINARY string whose body
starts with `t'`, so it is unaffected.) The `is_interpolated` flag is
meaningful for f-strings only — a t-string is inherently interpolated and
carries `parts` — and the rows were written before the t-string parser
landed.

## Expected

`our_literal_flag` answers for a t-string too: read the node's `parts`
(`lit`/`expr` sequence) the way the interpreter's `_parse_tstring_parts`
does, or special-case `TstringLiteral` to return its source text and
`True`. Then the remaining `FLAG_ROWS` execute and the file either passes or
reports its real failures.

## Exact next step

Run the file; teach `our_literal_flag` about `TstringLiteral` for the
`interpolated_t_string` row; then decide whether to register the test in
`tools/suite.py` so it cannot rot unseen again.
