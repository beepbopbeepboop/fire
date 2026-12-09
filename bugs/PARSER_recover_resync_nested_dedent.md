# PARSER: recover-mode resync from a nested block eats the next statement and invents a DEDENT error

Filed 2026-12-08 while fixing the `_lazy_import_blockers` straight-line-pop
leak (a refused body leaking its lazy-import blocker into later statements
under `parse_module(recover=True)`). That fix is in; this is a
separate, pre-existing defect of `Parser._synchronize_top_level` that the
blocker fix exposed in the repro matrix but did not cause (the resync
artifacts below are identical before and after that fix).

## Summary

When the refused construct is nested (a `def` inside a `def`, a statement
inside a `try` body with handlers following), the SyntaxError propagates to
`parse_module(recover=True)`, which resynchronizes with
`_synchronize_top_level(start_pos)` from the OUTER statement's start. The
resync stops at the first plausible module-level token — which is still
inside the outer block (`return 1` reparsed as a module-level `ReturnStmt`) —
and the pending outer-block DEDENT then surfaces as a spurious
`Unexpected DEDENT`, swallowing the following legal statement.

Measured 2026-12-08 with `Parser(py_tokenize(src)).parse_module(recover=True)`
(after the `_lazy_import_blockers` fix, so no blocker leaks any more):

```
def outer():
    def inner():
        lazy import os
    return 1
lazy import sys
```
```
errors: ['3:9: lazy import not allowed inside functions',
         "5:0: Unexpected DEDENT('')"]
blockers: []
stmts: [('ReturnStmt', '', None)]        # `lazy import sys` is GONE
```

The same resync imprecision shows in the shallower try-body case (one extra
spurious error, following statement kept but the handler header reparsed as
statements):

```
try:
    lazy import os
except ValueError:
    pass
lazy import sys
```
```
errors: ['2:5: lazy import not allowed inside try/except blocks',
         "4:0: Unexpected INDENT('')"]
stmts: [('ExprStmt', ...), ('VarDecl', 'ValueError', ...),
        ('ImportStmt', 'sys', lazy=True)]
```

## Expected

Recovery records the one real error, resynchronizes at the next genuine
top-level statement (consuming the refused construct's remaining DEDENTs /
handler headers as part of the skipped construct), and parses the following
legal statement normally — no invented `ReturnStmt`/`VarDecl` statements, no
spurious INDENT/DEDENT errors, no swallowed statements.

## Next step

Teach `_synchronize_top_level` the refused construct's nesting: starting from
`start_pos`, consume tokens until indentation is back at module level AND
the next token begins a statement at that level, tracking INDENT/DEDENT
depth relative to the failure point rather than stopping at the first
non-INDENT token after a NEWLINE. The nested-`def` and try-body repros above
are the regression cases; add them to
`test_lazy_import_recovery_does_not_leak_blockers` (which currently asserts
only the blocker emptiness for the nested case, for exactly this reason) or
to `test_pep765_recovery_does_not_leak_finally_context`'s neighbourhood in
`test_new_syntax_parsing.py`.
