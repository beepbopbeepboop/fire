# PARSER: `_lazy_import_blockers` pops are straight-line, so a refused body leaks the blocker (recover mode)

Filed 2026-12-08 while fixing the identical leak in `_try_finally_stack`
(commit 73cac95f7, `PARSER: PEP 765 finally context no longer leaks past a
refused finally body`). Same root pattern, different stack, different
symptom (PEP 810 lazy imports rather than PEP 765 finally jumps), so it is
filed here rather than folded into that fix — all four sites should be
fixed together, in the one pattern `_parse_while` already uses for
`_loop_depth`.

## Summary

Four parser sites append to `self._lazy_import_blockers`, parse a block,
then pop on the straight-line path:

- `fire_compiler.py` `_parse_funcdef` (~6033 append `"functions"`, ~6054 pop)
- `_parse_struct` (~6321 append `"classes"`, ~6323 pop)
- the trait parse (~6689 append `"classes"`, ~6691 pop)
- `_parse_try` (~6718 append `"try/except blocks"`, ~6813 pop)

`_parse_block()` can raise `SyntaxError`. Under
`parse_module(recover=True)` (the LSP diagnostic path) parsing then
continues at the next statement with the stale blocker still on the stack,
so a later, perfectly legal top-level `lazy import` is refused as though
it were still inside the construct that failed:

```
try:
    pass
finally:
    return 1
lazy import os
```

Measured 2026-12-08 with `Parser(py_tokenize(src)).parse_module(recover=True)`:

```
errors: [":4:5: 'return' not allowed inside a 'finally' block",
         '5:1: lazy import not allowed inside try/except blocks']
blockers after: ['try/except blocks']
```

The control (`lazy import os` alone) records no error and leaves the
blocker list empty. Note `_parse_funcdef` already wraps its body in
`try/finally` to restore `_try_finally_stack`/`_loop_depth` on exactly
this reasoning (its comment says so) — the `_lazy_import_blockers.pop()`
just below that `finally:` is the one cleanup still on the straight-line
path there.

Note the same `_parse_try` also skips its `self._lazy_import_blockers.pop()`
when the *try body or a handler* raises, not only the finally body: the
append precedes the whole try parse.

## Expected

`parse_module(recover=True)` on the repro records exactly one error (the
real PEP 765 refusal) and retains the `lazy import os` statement; the
parser's `_lazy_import_blockers` is empty at end of module. A refused
function/struct/trait body likewise leaves no `"functions"`/`"classes"`
blocker behind for the statements that follow.

## Next step

Make each append/pop pair exception-safe — `try: <parse> finally: pop()` —
at all four sites, mirroring `_parse_while`'s `_loop_depth` handling and
`_parse_funcdef`'s stack restore. For `_parse_try` the try/finally must
span from the append at the top of `_parse_try` to the existing pop just
before the `TryStmt` return (a raise in the body, a handler, the else, or
the finally must all pop exactly once). Add a recovery-mode regression to
`test_new_syntax_parsing.py` next to
`test_pep765_recovery_does_not_leak_finally_context` (which pins the
`_try_finally_stack` twin of this bug): the repro above, asserting one
recorded error, the retained lazy-import statement, and
`p._lazy_import_blockers == []` afterwards — plus one case through a
refused nested `def` body asserting no `"functions"` blocker survives.
