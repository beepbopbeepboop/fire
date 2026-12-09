# CODEGEN: an unannotated parameter that receives a bignum at the call site is never marked — ordering comparisons run native on the box POINTER (engine divergence)

Status: FIXED on branch work/bug-codegen-unmarked-param-bignum-cmp
(commit d465e3954, "mark bigint-receiving params may-be-box"), verified
2026-12-08 against the measured table below — see `## Done when` and
`## Status`. This doc is deleted in the commit where the named quick test
passes (CLAUDE.md: a fixed bug's doc does not stay in the queue).

Originally: open. Measured 2026-12-07 on master (b517e3ce9), found while
pinning the single-store-locals fix: a test shape whose nested-position
store needed the census's eligibility rule tripped over a DIFFERENT
pre-existing gap — the parameter itself was unmarked. Re-measured on the
merged tree (3791842a5, which landed the bitwise-lane value fix and the
int-vs-float exactness fix): every row of the table below unchanged —
the comparison rows still answer by pointer, the arithmetic rows still
answer right.

## Measured state

```mojo
def cmp2(a, b):
    return a < b

def mul2(a):
    return a * 2

def ge0(a):
    return a >= 0

def main():
    print(mul2(-2 ** 100))
    print(cmp2(-2 ** 100, 5))
    print(cmp2(5, -2 ** 100))
    print(ge0(-2 ** 100))
```

| shape | CPython | `fire run` (interp) | `fire build` (compiled) | verdict |
|---|---|---|---|---|
| `mul2(-2**100)` (`a * 2`) | -2535301200456458802993406410752 | same | same | ok — the arithmetic arm needs no marking: an unevidenced operand routes through `mojo_mul_word`, which dispatches on kind |
| `cmp2(-2**100, 5)` (`a < 5`) | True | True | **False** | WRONG |
| `cmp2(5, -2**100)` (`5 < a`) | False | False | **True** | WRONG |
| `ge0(-2**100)` (`a >= 0`) | False | False | **True** | WRONG |
| `ge0(2**100)` (`a >= 0`) | True | True | True | ok — heap-order coincidence (any box pointer is > 0) |

Every WRONG row exits 0, and the ENGINES DIVERGE (the interpreter is pure
Python and right) — a test_runtime_diff-class bug, not only a CPython one.
The comparison shapes are the same pointer-comparison class the
2026-12-07 cmp-order fix closed for MARKED words (its doc is resolved);
this is the marking level the tail fix could not reach.

A second measured shape, found the same way (a nested-position store test):

```mojo
def hole(a):
    if a > 100:
        a = 5
    return a * 2
```

`hole(-2 ** 100)`: CPython and the interpreter answer -2^101; the compiled
compiler answers **10** — `a > 100` compared the box POINTER against 100
(huge → True), took the branch, stored 5, and multiplied. (`hole(4)` = 8 is
right: the plain-word path.)

## Root cause (direction — the fix round must measure)

The comparison tail's kind-dispatched arm (`mojo_cmp_ord`, landed
2026-12-07) gates on `may_be_box`/`dyn` marks on the lowered operand. An
unannotated PARAMETER that receives an 'I' box at a call site carries
neither mark in the callee, so the arm does not fire and the comparison
falls to the generic native `_binop_into` — a pointer compare. The marking
mechanisms that SHOULD cover this and did not (measured: no
`mojo_cmp_ord` in the emitted C for any shape above):

- the 5c E1 mixed-call-site tagging ("an unannotated parameter that the
  call sites pass a scalar AND a reference to is the tagged word",
  `_plain_word_slot` accepting mixed first) — `hole`'s `a` receives 4 and
  -2^100 at two call sites in the same module and stayed unmarked;
- `_box_param_call_args` (the None-box padding at the call site) — boxes
  the ARGUMENT, evidently without recording the callee-side kind fact.

Open questions the fix round must answer: where parameter kind evidence is
collected (call-site tables? `_param_value_class`? cross-module visibility
gates?), why E1's mixed tagging did not fire for these shapes, and whether
the fix is the marking (so every gated read benefits) or the comparison
gate (consulting call-site evidence directly).

## Scope notes (measured, to keep the fix honest)

- Arithmetic is NOT affected (the helper arm routes on absence of evidence,
  not on marking) — `mul2` above is correct.
- Equality is not in this table yet — `==`/`!=` route through `mojo_box_eq`
  (kind-aware since arbitrary-precision stage 1) and measured correct on
  the cmp battery; confirm in the fix round, do not assume.
- Truthiness (`if a:`) on an unmarked bignum param: native word test —
  a box pointer is non-zero, so True coincides with CPython for every
  non-None value; None-box params are a separate 5c-shaped question.
- Bitwise `& | ^ ~` on unmarked bignums is NOT part of this bug: like the
  arithmetic arm it routes on absence of evidence and its helpers
  (`mojo_xor_word` and siblings) dispatch on box kind at runtime, so no
  callee-side mark is needed. Measured exact vs CPython on the merged tree
  at C level (`2**100 ^ 5`, `& 255`, `| 1`, `~`, and the negated operand
  for all five) and at MOJO level (the xorshift shape). Pre-merge these
  shapes were ALSO wrong — a base-conversion defect in the lane — but that
  was a value bug fixed upstream, not the marking gap; do not conflate.
  Registration note for the fix round: the bitwise helpers are not in
  `rt_sigs.py`/rt_call, so their arguments pass through `_emit_call`'s
  unbox coercion (harmless for 'I' via the `mojo_unbox_plain` fallthrough,
  but a gap worth closing in the same round).

## Tests that prove the fix

- The measured table as a pydiff corpus row (compiled vs CPython) and a
  test_runtime_diff row (three engines — the interpreter is already right,
  so the row fails until the compiled path lands).
- The `hole` shape (nested-position store + bignum argument) as a regression.
- The marked-word shapes the cmp-order fix pinned stay green (its rows are
  the control group: locals carrying marks must not regress).
- A dump-shape assertion: a call site passing a bignum to an unannotated
  parameter makes the callee's comparison emit `mojo_cmp_ord` (or whatever
  the fix's mechanism produces — pin the mechanism the fix lands).

## Done when

The quick test that proves this bug fixed is the `bignum_param_order_cmp`
case in `test_regress_int64_native_arith.py` (the file's other rows are
the marked-word control group):

    python3 tools/memslot.py --gb 8 --label x -- \
        python3 test_regress_int64_native_arith.py

It FAILS on the pre-fix tree (measured 2026-12-08 with the fix
reverse-applied: the emitted C lacks `mojo_cmp_ord`, and the doc's table
reproduces exactly — `cmp2(-2**100, 5)` answered False,
`cmp2(5, -2**100)` True, `ge0(-2**100)` True, all exit 0) and PASSES with
the fix (compiled output equals CPython on every row — both operand orders,
`ge0` on both signs, the `hole` shape both ways, forwarding, method-on-
temporary, keyword shapes — and the `mojo_cmp_ord` dump-shape assertion is
pinned by the case's must-contain marker). The whole file must stay green.

## Status

2026-12-08 (worker round, branch work/bug-codegen-unmarked-param-bignum-cmp-2):
the fix landed by the predecessor branch is verified against this doc's
measured table, and this doc's deletion by that branch is confirmed by the
named quick test passing.

- Fix mechanism matches the doc's root-cause direction: the fix is the
  MARKING, not a comparison-gate special case — a call-site evidence pass
  (`_pv_collect_bigint` in `mojo/backend_gimple/emit_infra.py`, modelled on
  `_pv_collect_tagged`) records parameters that receive a provably-big
  integer constant (exact capped evaluation, `_pv_const_int`) or forward an
  already-recorded parameter (3-round fixpoint), and `_reset_func` marks
  them may-be-box (`_word_mark_boxed`) at both `gen_func` and
  `_gen_struct_method`, mirroring the tagged/mixed-field architecture. Every
  gated read benefits (the ordering gate fires, emitting `mojo_cmp_ord`);
  plain-word arguments beside a big one stay correct with no call-site
  boxing half, because every reader dispatches on `mojo_is_boxed`. A
  constructor-call receiver (`Box().lt(x)`) resolves, and a forwarding call
  keeps the box verbatim instead of `mojo_unbox_plain`-ing it to its low 64
  bits (`_callee_param_is_tagged`).
- Measured (each run under `python3 tools/memslot.py --gb 8`):
  pre-fix (master's code, fix reverse-applied) the doc's four-row table
  reproduces exactly, WRONG rows included; post-fix the same program
  answers CPython exactly (`-2535301200456458802993406410752 / True /
  False / False`); `bignum_param_order_cmp` fails pre-fix (dump lacks
  `mojo_cmp_ord`) and passes post-fix; the full
  `test_regress_int64_native_arith.py` is green post-fix (38/38), the
  marked-word control rows included.
- Residuals stated by the fix's own docstrings, not claimed: bigints
  produced by CALLS (the return kind does not prove bigint), forwarding
  through local aliases, constants past `_pv_const_int`'s per-level caps,
  and cross-module call sites. A power-tower source exhausts the compiler
  at the collector's `**` (and, pre-fix, at the fold's `eval_const_int`) —
  filed separately as
  bugs/CODEGEN_const_pow_tower_unbounded_magnitude.md; it is a pre-existing
  class (master's fold path hangs on the same source), not a regression of
  this fix.
