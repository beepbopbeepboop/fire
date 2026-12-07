# INTERP: the interpreter wraps `+ - * ** & | ^ <<` to signed int64, but not `// % >>` — diverging from CPython, from the compiled path, and from itself

Status: open. Measured 2026-12-06 on master (after 74a87cd62), with the
three-way table below produced by running each shape through all three
engines.

## Measured state

| shape | CPython | `fire run` (interpreter) | `fire build` (compiled) |
|---|---|---|---|
| `1 << 63` | 9223372036854775808 | **-9223372036854775808** | -9223372036854775808 |
| `1 << 64` | 18446744073709551616 | **0** | 1 |
| `-9223372036854775808 // -1` | 9223372036854775808 | 9223372036854775808 | -9223372036854775808 |
| `2 ** 100` | 1267650600228229401496703205376 | **0** | 1267650600228229401496703205376 |
| `3 ** 40` | 12157665459056928801 | **-6289078614652622815** | 12157665459056928801 |
| `x = 1; for _ in range(40): x = x * 3` | 12157665459056928801 | **-6289078614652622815** | 12157665459056928801 |

(The compiled column's two wrong rows are the compiled path's own gap,
filed separately: CODEGEN_int_overflow_gaps_shifts_div_m1.md. This doc is
the INTERPRETER's four wrong rows — bold.)

Reproduce the interpreter column:

```
$ python3 fire.py run /tmp/x.mojo     # x.mojo: print(2 ** 100)
0
```

## Root cause

`myinterpreter.py:10131` `_wrap_int` (`N._signed_int64(v)`), applied at the
`eval_BinaryOp` arms: `+`(10215) `-`(10216) `*`(10217) `**`(10231)
`&`(10233) `|`(10234) `^`(10235) `<<`(10236). Meanwhile `//`(10229),
`%`(10230) and `>>`(10237) are bare Python — UNBOUNDED. The interpreter is
therefore internally inconsistent: `x * 3` wraps where `x // 3` does not,
and `x << 63` wraps where `x >> 63` does not.

Three things say the wrap is not a coherent design:

1. **The inconsistency above.** A fixed-width language wraps `//`/`%` too
   (and traps or wraps `**` consistently); an unbounded one wraps nothing.
2. **The `/` arm's own comment** (10221-10227) documents WHY a wrap call is
   there at all: a bare `return left / right` emitted `mojo_div_double` into
   a return slot the self-hosted codegen types as `MojoString *` (the `/`
   branch is dual-typed: str-join | float-div), and `_wrap_int` gives
   codegen a call whose result it can type as a word — "it is a
   @staticmethod identity for non-int ... so Python semantics are
   unchanged". That is a CODEGEN-TYPING artifact, not semantics. The `+`
   arm is dual-typed the same way (str concat | int add), which is the
   plausible reason the wrap landed on the other arms too — but the
   semantic effect (wrapping) is real and wrong on every overflowing row.
3. **Nothing pins it.** `test_interp_oracle`'s corpus has no overflowing
   shape; `test_myinterpreter.py` tests none; `tools/pydiff_corpus/`
   compares the COMPILED path against CPython, never the interpreter. The
   one harness that exists to catch engine divergence —
   `test_runtime_diff.py` ("the interpreter is the ultimate correctness
   backstop ... a program that silently compiles to *different* behavior is
   the divergence this harness exists to catch") — has no overflowing shape
   either, which is exactly why the divergence survived to be measured.

The compiled path is pinned to CPython-unbounded by
`tools/pydiff_corpus/` (288/288, incl. flow/20's `x = x * 3` loop) and by
`bugs/CODEGEN_arbitrary_precision.md` stages 1-2 (the 'I' box). So the
repo's own value model is CPython-unbounded; the interpreter is the outlier.

## Expected behavior

`fire run` matches CPython on integer arithmetic (the oracle standard
`test_interp_oracle` already holds the interpreter to), and matches
`fire build` on every shape (the parity standard `test_runtime_diff` holds).
After both this doc and CODEGEN_int_overflow_gaps_shifts_div_m1.md are
fixed, all three engines agree on the whole table above.

## Fix plan

1. Remove `_wrap_int` from the eight SEMANTIC arms (`+ - * ** & | ^ <<`);
   keep it on `/` (the documented codegen-typing artifact — identity for
   non-ints, semantics unchanged).
2. The self-host risk is real and must be checked, not assumed: the reason
   `/` carries a wrap call is that myinterpreter.py is compiled by this
   compiler and the bare-expression codegen typing bit. The `+`, `*` and
   `&` arms are dual-typed the same way (str-join/repeat/set-algebra vs
   numeric). After removing the wraps:
   - compile myinterpreter.py through the self-host path (the `selfhost`
     suite job / `test_selfhost.py`) and fix any codegen-typing error the
     bare expressions expose — the fix belongs in the codegen typing or in
     a NON-semantic wrapper (e.g. an identity call codegen types as a word),
     never in reintroducing the wrap;
   - `test_myinterpreter`, `test_interp_oracle`, `test_runtime_diff` green.
3. Pin the fix where the gap let it through: add overflowing shapes
   (`2 ** 100`, `3 ** 40`, the `x = x * 3` loop, `1 << 63`, `1 << 64`) to
   `test_interp_oracle`'s corpus (interpreter vs CPython) and to
   `test_runtime_diff`'s corpus (interpreter vs compiled — after the
   companion doc's fix lands; until then those rows are interpreter-vs-CPython
   only).

## Tests that prove the fix

- `python3 tools/pydiff.py` unchanged (compiled path — untouched by this doc).
- `test_interp_oracle` with the new rows: interpreter == CPython on all six.
- `test_runtime_diff` with the new rows (post companion fix): interpreter ==
  compiled on all six.
- The six-row table above, reproduced by hand: all three columns equal.
- Self-host: myinterpreter.py still compiles and runs (the `selfhost` job).