# PARSER: bracket-param default ending in a STRING spins forever (unbounded memory)

## Symptom

`Parser._parse_bracket_param_default` re-parses a bracketed parameter's default
(`def f[T, y = "x"]`) from a token sub-stream (`_span`) built from the parent's
token list. `Parser._advance` never steps past the last token, and the span
carries no EOF token. A default ending in a STRING leaves the
implicit-concatenation loop in `_parse_primary` spinning forever, appending to
its list. Observed: 35 GB footprint at ~1-2 GB RSS, so memcap/memslot (which
read RSS) do not see it.

## Expected

The sub-stream is terminated with an EOF token, as `py_tokenize` terminates
every real stream, so the sub-parser stops at the end of the default.

## Where

`fire_compiler.py`, `Parser._parse_bracket_param_default`, the
`if not _span: return None` / `return Parser(_span)...` tail. On current
master the span is returned without an EOF token.

## Fix already exists, unlanded

Commit `53d6145dd` ("parser: terminate a bracket-default sub-stream with EOF
(unbounded memory growth)") on branch
`work/bug-suite-stdlib-dylib-missing-exports-s` appends
`Token("EOF", "", line=_last.line, col=_last.col)` to `_span` before the
sub-parser is built. It is 8 insertions to `fire_compiler.py` and adds no
test. It was not on master when this doc was filed (checked with
`git show master:fire_compiler.py`).

## Next step

1. Cherry-pick or re-apply `53d6145dd` onto master.
2. Add a regression test next to the parser tests (`test_*.py`) that parses
   `def f[T, y = "x"]` (or the smallest equivalent) under a 5 s
   `signal.alarm`, so a recurrence fails fast instead of consuming memory.
   It must fail (time out) before the fix and pass after.
3. Because this touches `fire_compiler.py` (shared AST/parser), the change
   owes a full `make gate` per CLAUDE.md. Integrator's job.
4. Delete this doc in the same commit as the fix.
