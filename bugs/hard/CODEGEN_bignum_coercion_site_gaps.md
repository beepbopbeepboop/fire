SPLIT: CODEGEN_bignum_coercion_site_gaps-part3 remains open (part 1, the lazy bignum-bound range VALUE answering r[i]/len, is fixed: the MojoRange record in runtime/fire_runtime.c, 2026-12-10; part 2, the bignum range-for walking the counter over box addresses, is fixed: emit_loops._gen_for_range's bignum mode, mojo_range_is_big in runtime/fire_runtime.c, 2026-12-10)

# CODEGEN: the bignum coercion sites — `chr` never checks its bound and `range(2**100)` does not answer at all (the item-4 sweep of the arbitrary-precision plan)

Status: PARTIAL (2026-12-08) — see the Status section at the end. Measured 2026-12-07 on master while executing the coercion-
site sweep — item 4 of the unbounded-int (arbitrary-precision) plan
("Coercion sites that must refuse or convert rather than truncate:
range(x), list indices, ord/chr bounds checks, struct field stores of
int64_t, mojo_list_get_int slots") and plan item 3's `int(float)` half.
Three defects, all pre-dating the 2026-12-07 merges (measured identically
before and after), all exit 0 or worse — no crash the caller can reason
about.

## Measured state (the sweep, three engines)

| site / shape | CPython | interpreter | compiled | verdict |
|---|---|---|---|---|
| `[1,2,3][2**100]` (subscript, bignum index) | IndexError | IndexError | IndexError | **ok** — answers as CPython does |
| `chr(65)` control | A | A | A | ok |
| `chr(2 ** 100)` | ValueError | ValueError | **a garbage byte, exit 0** | **WRONG — no bound check at all** |
| `chr(-5)` | ValueError | ValueError | **a garbage byte, exit 0** | **WRONG — same site** |
| `r = range(2 ** 100); print(r[0], r[1])` | `0 1` | `0 1` | **does not answer**: pre-merge OOM-killed (SIGKILL, exit 137); post-merge still running at a 20 s timeout | **WRONG — the bound is materialized, CPython's range is lazy** |
| `struct` `Int64` field: `p.f = 2**100`, then read back | (no Python equivalent — real Mojo refuses an out-of-dtype value at the call site) | stores the exact value, reads it back exact | same | **lenient** — the two engines agree, nothing corrupts; the contract deviation is recorded for the fix round's decision, not silently a wrong value |
| `xs[0] = 2**100` then `xs[0]` (list store/readback) | exact | exact | exact | ok |
| `int("1" + "0"*25)` | exact | exact | exact | ok — the stage-1 producer |
| `int(2.7)`, `int(-2.7)` | 2, -2 | same | same | ok — truncation toward zero |
| `int(1e300)` | the exact 301-digit integer | exact | **9223372036854775807 (INT64_MAX), exit 0** | **WRONG — the conversion SATURATES at the int64 boundary instead of producing an 'I' box** |
| `int(-1e300)` | the exact 302-character integer | exact | **-9223372036854775808 (INT64_MIN)** | **WRONG — same site** |
| `int(1e30)` | 1000000000000000019884624838656 (31 digits) | exact | **9223372036854775807** | **WRONG — any double past the int64 range, not just 1e300** |

The chr rows are the silent-wrong-value class: a `try/except ValueError`
around `chr(2**100)` never catches, because nothing raises — the print
emits whatever byte the unbounded value (or the box's word) truncates
to. The range row is the worst property of its class: no output at all,
the machine pays for the attempt.

## Root cause (direction — the fix round must measure)

Not yet located; the sweep's first questions per site:

- **chr**: what `chr(x)` lowers to in the compiled path (a runtime
  helper? an inline cast?) and where a 0..0x110000 range check belongs.
  CPython's message is exact (`chr() arg not in range(0x110000)`), and
  the interpreter raises — the compiled path must join them. The bignum
  argument's word (an 'I' box) must not be read as a code point on the
  way: the check runs on the VALUE, so a helper that unboxes through
  the kind dispatch is the shape to measure first.
- **range**: what `range(x)` lowers to (a list-materializing builder? a
  range object whose construction walks the bound?) and where the
  bound's magnitude enters it. The corpus's ordinary `for i in range(n)`
  loops compile and run — the failure is specific to a bound that cannot
  be materialized. Fix directions: (1) a refusal guard at the
  materialization site raising the CPython-shaped error — honest and
  small, but not CPython's lazy semantics for `r[0]`/`r[1]`; (2) a lazy
  range representation (start/stop/step + arithmetic getitem/iteration)
  — the CPython answer, a real feature whose consumers (every
  `for i in range(n)` site, the stdlib's range shapes) must stay green.
  Owner's call which semantics land.
- **int(float)** (plan item 3's other half — stage 1 landed
  `mojo_bigint_from_double_bits` as a constructor, but the CONVERSION
  path clamps): `int(1e300)` answers INT64_MAX and `int(-1e300)`
  INT64_MIN — the double→int conversion saturates at the int64 boundary
  instead of running the value through the bigint constructor and
  keeping an 'I' box when it does not fit. `int(1e30)` (31 digits, past
  int64) is wrong the same way, so the site is "any double outside
  ±2^63", not a 1e300 special case. First questions: where the compiled
  `int(x)` on a 'd' operand lowers (the `mojo_int_of_word` family? a
  direct cast?), and why the fit-failure path clamps rather than boxes.
  CPython's exact answer is the double's exact value (1e300 is not
  representable as an int64, and Python says so with 301 digits); inf/
  nan must raise OverflowError/ValueError as CPython does — measure
  whether the compiled path has those raises at all.
- **struct Int64 field store**: enforcing the dtype contract (real
  Mojo's refusal) would break whatever stdlib stores out-of-dtype today;
  keeping the lenient box costs a contract deviation. Decision, not
  measurement — record the call either way.
- `ord` needs no sweep row of its own: its argument is a one-character
  string, so a bignum cannot reach it.

## Tests that prove the fix

- The chr shapes as a pydiff corpus row and a three-engine
  test_runtime_diff row (the interpreter is already right): caught
  ValueError with CPython's exact message, and `chr(65)`/`chr(0)`
  controls unchanged.
- The int(float) shapes: `int(2.7)`/`int(-2.7)` controls, `int(1e30)`,
  `int(1e300)`, `int(-1e300)` exact against CPython, and the inf/nan
  raises if the compiled path gains them.
- The range shape per the fix round's chosen semantics: `r[0]`/`r[1]`
  answering `0 1` (lazy), or the refusal as a caught exception matching
  CPython's error class — plus a memory-ceiling run proving the process
  survives inside its memclass instead of being Killed, and the
  ordinary corpus range loops staying green (compile + run, and not slow
  at a 10**9 bound if direction 1 lands).
- The struct-field decision pinned either way: a regression asserting
  the chosen behavior (refusal raises; leniency stores exact — the
  measured today's answer).

## Status (2026-12-08)

Landed from the finished branch `work/bug-codegen-bignum-coercion-site-gaps`
(commit c4e54abe5, merged onto master 2026-12-08):

- **chr**: `mojo_chr` rejects `code < 0 || code > 0x10FFFF` with CPython's
  ValueError; a float argument raises TypeError (the lowering boxes a double
  so its kind survives the call). Regression: `test_gimple_bignum_chr_bounds_match_cpython`.
- **int(float)**: `mojo_int_of_double` truncates while the value fits and
  otherwise boxes the exact integer; inf raises OverflowError, NaN ValueError.
  Regression: `test_gimple_int_of_float_bignum_is_exact_and_raises_matches_cpython`.
- **range(2**100)**: a bound that cannot be materialized REFUSES with
  OverflowError("Python int too large to convert to C ssize_t") instead of
  OOM/hang; a bignum step still yields its exact at-most-two elements.
  Regression: `test_gimple_range_bignum_bound_refuses_instead_of_materializing`.
- **struct Int64 field store**: pinned as LENIENT (the decision recorded
  above): `test_gimple_struct_int64_field_bignum_store_is_lenient_matches_cpython`.
- Three-engine row `bignum_coercion_sites` (test_runtime_diff) and pydiff
  `flow/43_bignum_coercion_sites.py`.

Still open: **direction 2 — lazy range objects** (`r = range(2**100); r[0]`
answers `0 1` in CPython). The refusal above is direction 1; lazy semantics
are a feature decision for the owner and are not started.

