# CODEGEN: min/max's float fold compares the box WORD as a double and returns a double — `max(2 ** 100, 2.5)` prints a pointer-derived float

Status: open. Measured 2026-12-06 on master (after the cmp-order landing
of the same day). The INT fold's same pointer-comparison gap is FIXED
(that landing routed it through `mojo_cmp_ord` when an operand is
may-be-box/dyn — `min(2**100, 2**99)` and `max(-2**100, -5)` answer
exactly now); this doc is the float fold's residual, which the landing's
verification measured and deliberately did not fix (it changes the
RETURN KIND, a semantic call, not just the comparison).

## Measured state

| shape | CPython | `fire build` (compiled) | verdict |
|---|---|---|---|
| `max(2 ** 100, 2.5)` | 1267650600228229401496703205376 | **522052643136.0** | WRONG — a pointer-derived double |
| `min(2 ** 100, 2.5)` | 2.5 | 2.5 | ok — coincidence: the garbage double is always huge-positive, so min always picks the float side |
| `max(2 ** 100, 5)`, `min(2 ** 100, 5)` | exact | exact | ok — the INT fold, fixed |
| `min([2 ** 100, 5])`, `max([2 ** 100, 2 ** 99])` (LIST form) | exact | **UNSTABLE — flips between builds** (heap-address order in the runtime's extreme-index comparison) | WRONG — owned by `bugs/CODEGEN_sorted_bignum.md` (measured after this doc was first written, which claimed the list form kind-aware on one lucky build) |
| literal forms (`max(1.5, 2)` -> 2) | — | exact | ok — the compile-time literal fold returns the winner as itself |

Every WRONG row exits 0.

## Root cause

`_lnc_min_max_strings_arm` (mojo/backend_gimple/emit_calls.py) folds
numeric min/max into nested ternaries. Its DOUBLE arm (any argument typed
float) promotes EVERY operand with `gen._cast('double', ...)` — casting an
'I' box word to a double reinterprets the box POINTER's bits — compares
natively, and returns a `double`. Two defects in one: the comparison runs
on garbage, and the winner does not come back as itself (Python returns
the winning ARGUMENT: `max(2**100, 2.5)` is the int, and
`max(1.5, 2)` is the int 2 — the arm's own literal-fold comment says
exactly this, citing the CODEGEN_minmax_mixed_result_kind probe, but the
runtime fold cannot honor it for non-literal operands).

## Fix plan

1. When an argument is may-be-box/dyn, the fold must not promote to
   double: convert the statically-float operands to 'd' boxes
   (`mojo_box_from_double` — the cmp-order landing's tail arm does exactly
   this for the comparison helper), compare through `mojo_cmp_ord` (exact
   bigint-vs-double via `_bi_cmp_double`; the int-vs-float exactness above
   2**53 is `bugs/CODEGEN_int_float_compare_exactness.md`'s project —
   this fold inherits its fast path or routes through the same helper),
   and let the ternary SELECT THE WINNING WORD as it already does (the
   word model carries 'I' boxes, 'd' boxes and plain ints alike; the
   consumer prints by kind). The return type widens from 'double' to the
   word — check every consumer of the fold's result.
2. The pure-float, non-box case keeps the double fold exactly as it is
   (its promotion is exact for the values it handles and its return kind
   is right there).
3. The winner-as-itself rule for the MIXED literal case is already pinned
   by the compile-time fold; make the runtime fold honor it too (the
   ternary selection does, once the comparison is right).

## Tests that prove the fix

- The measured table as a pydiff corpus row + a test_runtime_diff
  three-engine row.
- Winner-kind rows: `max(2**100, 2.5)` prints the bignum (no `.0`),
  `min(2.5, 2**100)` prints 2.5, `max(2.5, 1.5)` stays a double (the
  pure-float fold untouched).
- The dump-shape assertion: a may-be-box min/max fold emits
  `mojo_cmp_ord` + `mojo_box_from_double`, a plain fold keeps the native
  comparison.