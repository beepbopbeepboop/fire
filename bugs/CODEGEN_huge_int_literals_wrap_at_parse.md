# CODEGEN/INTERP: bare out-of-int64 integer literals WRAP at parse time in both engines — `print(9223372036854775808)` prints -9223372036854775808

Status: open — PARTIALLY FIXED 2026-12-07 (5311667ca, merged here as
c6d247263): bare DECIMAL literals past int64 are now exact on all three
engines. Measured residual on the merged tree (section at the end):
hex/binary literals whose exact value reaches 2^64 still wrap, and
`-9223372036854775808 - 1` still wraps in the compiled path. 9aeda0d88
deleted this doc claiming the bug fully fixed; the measurement below
contradicts that, so the doc is restored as the residual's tracker.
Originally measured 2026-12-06 on master (after f24fd73fa). Severity:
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
## 2026-12-07: the decimal fix landed; the hex/binary and folding residual measured

5311667ca (merged as c6d247263) landed: `IntLiteral.raw` (a pre-existing
dataclass field) carries the source text, `_lower_IntLiteral`
(emit_exprs.py) parses it exactly for bases 10/16/8/2 and emits
`mojo_make_int_base(text, base)` when the exact value leaves int64, the
runtime's `mojo_make_int_base` gained a "fits uint64 but exceeds int64"
branch (2^63-class values), and `myinterpreter.eval_IntLiteral` uses the
text. MEASURED FIXED on the merged tree, three engines: bare decimal
`9223372036854775808`, `12157665459056928801`, decimal `2**64`
(`18446744073709551616`), decimal `2**100`, hex `0x8000000000000000`,
and the negative literal `-9223372036854775808` — all exact, and the
interpreter is exact on every shape (it was, after its own eval fix).

### The residual (measured 2026-12-07 on the merged tree, compiled path)

| literal in source | CPython | compiled | verdict |
|---|---|---|---|
| `0x10000000000000000` (hex 2^64) | 18446744073709551616 | **0** | WRONG |
| `0xFFFFFFFFFFFFFFFFFFFF` (hex 2^80-1) | 1208925819614629174706175 | **18446744073709551615** (2^64-1 — the top digits lost) | WRONG |
| `0b` + 65 ones (2^65-1) | 36893488147419103231 | **18446744073709551615** | WRONG |
| `-9223372036854775808 - 1` | -9223372036854775809 | **9223372036854775807** (INT64_MAX) | WRONG — and the STANDALONE `-9223372036854775808` is exact now, so the loss is in the compound shape |

Exit 0 on every row — the silent-wrong-value class, unchanged.

Mechanism (direction — the fix round must measure the exact sites):

- The base-N rows: `mojo_make_int_base`'s digit accumulation runs in a
  uint64, and stage 1's overflow escalation covers the DECIMAL path —
  a base-16/2/8 value whose digits reach 2^64 WRAPS the accumulator
  before any guard sees it (2^64 wraps to 0; the 80-bit hex keeps only
  its low 64 bits). The new "fits uint64, exceeds int64" branch only
  sees values that FIT the accumulator. Fix direction: generalize the
  overflow escalation to the base-N accumulation (or route base-N
  literals through the same decimal-string promotion the decimal path
  uses).
- The folding row: the standalone negation is exact, so the loss is in
  the compound `-literal - 1` shape — measure where the exact value is
  dropped (constant folding from the wrapped `IntLiteral.value`, or the
  minus arm folding before the raw-text path can fire).

`test_runtime_diff`'s `int_overflow_unbounded` NOTE (updated at the
merge) keeps the folding shape out of the row until this lands; the row
takes it — and the bases — when the residual is fixed.

### The landing's own defect, measured and fixed the same day (de7d0b088)

The new branch REPLACED `mojo_make_int_base`'s ordinary-path tail
(`int64_t v = (int64_t)acc; return neg ? -v : v;`) without restoring
it, so every SMALL `int(str)` — the ordinary case — fell off a non-void
function: undefined behavior returning |acc| by register luck, losing
the sign of every negative `int("...")` / `int("...", base)`. Measured
on the merged tree: `int("-1a", 16)` answered 26 and `int("-7")`
answered 7, flipping two pydiff corpus rows red (strings/34_int_base_
float line 4; flow/16_nested_try line 8 — `parse_pair("-7, 3")`
computed `7 // 3 = 2`). Non-negative small values looked right by
luck, which is why the rest of the corpus stayed green. gcc's
-Wreturn-type said so at every build; the verification only counted
errors. The ordinary-path tail is restored; all eight sign shapes
measure exact after it (including the huge negative decimal string),
and the corpus is back to 289/292 — the three filed
int-float-cmp-operand-swap rows, nothing else.

### Tests that prove the residual fix

- The four measured shapes as pydiff corpus rows (compiled vs CPython)
  and as engine-agreement rows: hex 2^64, the 80-bit hex, the 65-bit
  binary, and `-9223372036854775808 - 1`.
- The fixed decimals stay exact (the landing's rows above, unchanged).
- The interpreter stays the oracle for all of them (it already answers
  every shape exactly).
