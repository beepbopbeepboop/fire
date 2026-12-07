# CODEGEN/INTERP: bare out-of-int64 integer literals WRAP at parse time in both engines — `print(9223372036854775808)` prints -9223372036854775808

Status: open. Measured 2026-12-06 on master (after f24fd73fa). Severity:
major (silent wrong value, exit 0) — the last uncovered shape of the
`CODEGEN_arbitrary_precision.md` value model.

## Measured state

| literal in source | CPython | `fire run` | `fire build` |
|---|---|---|---|
| `9223372036854775808` (2^63) | 9223372036854775808 | **-9223372036854775808** | **-9223372036854775808** |
| `12157665459056928801` (3^40) | 12157665459056928801 | **-6289078614652622815** | **-6289078614652622815** |
| `-9223372036854775808` | -9223372036854775808 | **9223372036854775808** | -9223372036854775808 |

The third row shows the engines also DISAGREE with each other: the
interpreter wraps the literal to INT64_MIN, then its unary minus — no
longer wrapping, since the interpreter int64-wrap divergence was fixed
2026-12-06 — flips it back to +2^63; the compiled path wraps it and its
negation wraps again to INT64_MIN.

Reproduce:

```mojo
def main():
    print(9223372036854775808)
```

Note what is NOT affected: the same value reached via a producer is
correct in both engines — `2 ** 63` (mojo_ipow box), `int("9223372036854775808")`
(mojo_make_int_base), `9223372036854775807 + 1` (the checked-add helper).
Only the BARE literal in source wraps.

## Root cause

`fire_compiler.py:173` `_parse_int_literal` parses an INT token to "its
signed 64-bit value" — the AST's `IntLiteral.value` is wrapped AT PARSE
TIME, so every consumer inherits the wrap. The docstring documents why it
is that way: the compiled (self-hosted) parser's `int(text, 0)` lowers to
a saturating C parse, so the digit-accumulation loop "wraps naturally in
the self-hosted int64 (and is exact bignum under CPython, then wrapped by
`_wrap_signed64`), so both paths agree" — self-host determinism was
chosen over CPython correctness, and the exact value is LOST at parse.

Nothing pins the wrapped values on the gimple/interpreter path (the
`0xFFFFFFFFFFFFFFFF -> -1` examples in the docstring are the parser's own
comments; the tests that pin -1/-2^63 for those tokens are the FORMAL
backend's, whose semantics are refusal and out of scope here). The
pydiff corpus has no bare-huge-literal row — strings/15 reaches its
out-of-int64 values through `10 ** 20` and `-(2 ** 63)` (producers), which
is why 288/288 never saw this.

## Expected behavior

CPython: a bare out-of-int64 literal is a bignum — `print(9223372036854775808)`
prints 9223372036854775808 in every engine, and the engines agree with
each other on every row above (the row-3 divergence goes away when both
stop wrapping).

## Fix plan (design — self-host determinism must be preserved)

The wrapped `value` cannot carry the exact number when the parser itself
is compiled (self-hosted int64 cannot hold 2^100). The SOURCE TEXT can —
char* fields are native to the compiled AST.

1. `fire_compiler.py`: `_parse_int_literal` keeps its wrapped-value
   return (every existing consumer, including the formal path's callers
   and the self-hosted parser, keeps working unchanged), and the
   `IntLiteral` node gains the token's source text (a new field with a
   default, so every existing construction site is unaffected; the parser
   fills it where the token text is in hand).
2. Interpreter (`myinterpreter.py` `eval_IntLiteral`): when the node
   carries text and the wrapped value is out of int64 range (or: always
   when text is present and the literal is decimal out-of-range), return
   the EXACT `int(text, base)` — Python ints there are unbounded now
   (the interpreter int64-wrap divergence, fixed 2026-12-06; pinned by
   test_interp_oracle's `int_overflow_unbounded_shifts_and_div_m1` and
   test_runtime_diff's `int_overflow_unbounded` rows).
3. Compiled (`emit_exprs.py` `_lower_IntLiteral`): when the value is out
   of int64 range and the node carries text, emit the bignum producer
   (`mojo_make_int_base`-family — the `int(str)` path's producer, which
   already builds exact bigints from decimal text) instead of the wrapped
   `LL` literal. In-range literals are untouched (the hot path).
4. Self-host consistency: both parser paths derive the SAME AST (text is
   the same token text everywhere; the value derivation is per-engine),
   so the stage-tree byte-identity is preserved. Verify with the selfhost
   job and a stage dump comparison if the fix touches generated C for
   in-range literals (it must not).
5. The docstring examples (`0xFFFFFFFFFFFFFFFF -> -1`) get updated to the
   new behavior; the FORMAL backend's pinned refusal semantics are
   untouched (different backend, different contract).

## Tests that prove the fix

- New `tools/pydiff_corpus/` rows (compiled vs CPython): the three rows
  above plus `0xFFFFFFFFFFFFFFFF`, `0x8000000000000000`, a huge decimal
  in an arithmetic expression (`12157665459056928801 + 0`), and the
  NEGATIVE-literal row (engine-vs-engine agreement).
- `test_interp_oracle` rows: the same literals, interpreter vs CPython.
- `test_runtime_diff` rows: interpreter vs compiled on the same literals
  (the row-3 divergence is the engine-agreement witness).
- In-range literal parity: pydiff unchanged (288/288 + the new rows).