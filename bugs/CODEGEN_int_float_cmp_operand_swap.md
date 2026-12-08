# CODEGEN: the exact int-vs-float comparison work swaps operands without flipping the operator — every ordering compare with the DOUBLE on the left answers inverted

Status: open. Measured 2026-12-07 on the merged tree (3791842a5) while
verifying the single-store-locals fix: four shapes regressed against
CPython, all tracing to the int-vs-float exactness work of 5875b9c36
(that commit deleted its own bug doc along with the fix; this doc is the
residual it introduced). The fast-path
contract gate (9b088098a) and the bitwise lane (f0556ffb3) measured CLEAN
on the same tree (test_regress 28/28; the C-level and MOJO-level bitwise
batteries match CPython exactly) — this doc is the comparison family only.

## Measured state (all four exit 0 or garbage-exit-0, engines agree with CPython)

| shape | CPython | compiled | where it is measured |
|---|---|---|---|
| `print(1e-9 > 0)` | True | **False** | `tools/pydiff_corpus/min/float_arith.py` output line 4 |
| `first_negative([3, 0, -2, -9])` | 2 | **0** (`items[0] < 0` fires on 3) | `tools/pydiff_corpus/params/21_early_returns.py` output line 9 |
| `repr([v for v in values if v < 0])` over `[0, -1, 1, 255, -1000, 10**20]` | `[-1, -1000]` | **`[1, 255, 100000000000000000000]`** (the filter acts as `v > 0`) | `tools/pydiff_corpus/strings/15_str_repr_ints.py` output line 18 |
| `q = 2.5` / `if q > 1: q = [1, 2]` / `len(k())` | 2 | **4612811918334230528** (branch not taken; `len` of the un-rebound scalar box) | test_gimple.py `a_local_rebound_from_a_scalar_to_a_container_is_the_box` shape 5 — the suite's single gimple failure (481/482) |

pydiff overall on the merged tree: 288/291 OK, the three WRONG rows are the
first three above. Every `<`-with-double-left answer is the INVERSE of
CPython's — the signature of an operand swap without an operator flip.

## Root cause (measured; three sites, one commit)

### A. The lowering arm swaps without flipping (emit_exprs.py, `_lower_binary_tail`, the "Exact int-vs-float comparison" arm added by 5875b9c36)

When the left operand is `double` and the right is an int word, the arm
swaps `_lv/_rv` so the int leads the `mojo_cmp_ord` call — but keeps the
ORIGINAL operator, so the emitted call computes `int OP double` where the
source said `double OP int`. For ordering ops `R OP L` is the inverse of
`L OP R`, so the fast path answers inverted whenever it is decisive.
Measured emission for `items[i] < 0` (element coerced to double by the
legacy may-be-box coercion below, then intercepted here):

```c
_t8 = mojo_box_double (_t6);          /* element 3 -> 3.0            */
_t9 = (int64_t)0;
_t10 = mojo_box_from_double (_t8);
_t11 = mojo_cmp_ord (_t9, _t10, 0);   /* 0 < 3.0 -> TRUE, source: 3 < 0 */
```

Why the element reaches this arm at all: list elements carry the
maybe-none mark, so the exact may-be-box ordering arm (the one placed
before `_tagged_cmp_select`, gated on `_word_is_refs_none`/`_word_is_maybe_none`
exclusions) does not fire BY DESIGN, and the legacy coercion reads the
may-be-box word as a DOUBLE beside a non-double — which this arm then
intercepts. (The legacy double read is sign-exact, so for `< 0` the only
defect is the swap; exactness for huge elements near a nonzero boundary is
the pre-existing legacy-path limit, and the callee-side marking level is
bugs/CODEGEN_unmarked_param_bignum_cmp.md's territory — do not conflate.)

Fix direction: in the swap branch, map the operator through
`<`↔`>`, `<=`↔`>=` (equality ops are symmetric and need no flip) before
emitting, OR stop swapping and pass (double-box, int) with the original
operator — but then site B must be fixed first, because the runtime's 'd'
arm has the same defect for a left double box.

### B. The runtime's `mojo_cmp_ord` 'd' arm has the same swap for `ad` (fire_runtime.c, rewritten by the same commit)

The new 'd' arm computes `int_word OP nd` — int first — regardless of
which side the 'd' box is on. The `bd` case (double on the RIGHT) is
correct. The `ad` case (double box on the LEFT) computes `int OP double`
against a source `double OP int` — inverted, in both the fast-path switch
and the slow-path return mapping (`c < 0 ? (op == 0 || op == 1) : ...`).
This arm is reachable from the may-be-box ordering arm in the lowering,
which boxes the statically-double side and KEEPS source order — so
`2.5 > some_may_be_box_word` emits `mojo_cmp_ord(d_box, int, '>')` and
lands here.

Fix direction: compute the effective op once — `ad ? flip(op) : op` — and
use it in the fast switch and the slow mapping. (The equality 'd' arms are
symmetric and unaffected; the `_bi_cmp_double(b, a)` call in
`mojo_box_eq`'s 'd'-box-vs-plain-int branch — repaired at 3791842a5's
merge, where 5875b9c36's original spelling passed a `MojoBigInt *` to an
`int64_t` parameter and the merged tree could not build the runtime at
all — is equality, symmetric, correct.)

### C. The box-vs-box equality branch passes raw bits where a box word is required (fire_runtime.c, same commit)

`mojo_box_eq`'s both-boxed `'d'`-vs-`'v'/'i'/'b'` branch slow path calls
`_bi_cmp_double(i_box, ad ? bx->bits : ax->bits)`. The helper's second
parameter is dereferenced as a box (`((MojoBox *)(intptr_t)d)->bits`), but
the argument is the raw `bits` field — and of the WRONG box when `ad` (bx
is the int box; ax is the 'd' box). Dereferencing a raw int as a box
pointer is garbage-or-segfault. Should be `ad ? a : b` (the 'd' box's
word). Latent, not yet measured-crashing: it needs both sides boxed with
the int outside ±2^53 — but the call is wrong on its face.

Also in `_bi_cmp_double` itself: `ba = _bi_of_word(a)` MINTS a vector for
a plain-word `a` that is never freed (a leak per call; the pre-repair
`mojo_box_eq` spelling allocated and freed around the call), while for an
'I' box it BORROWS (freeing would be the use-after-free class the
`_bi_word_is_big` guards exist for). The fix round must free only when it
allocated — the `_bi_word_is_big` guard pattern is the in-tree template.

## Tests that prove the fix

- The four measured shapes green: the three pydiff rows (min/float_arith,
  params/21_early_returns, strings/15_str_repr_ints — currently WRONG) and
  the test_gimple shape (currently the suite's single gimple failure).
- An operator-flip battery: all four ordering ops × double-left/int-right
  AND double-right/int-left × {fast-path-decisive values, exactly-equal
  values, int outside ±2^53 both signs}, compiled vs CPython.
- A box-vs-box equality shape for site C ('d' box vs 'i'/'v'/'b' box, int
  outside ±2^53).
- Control group: the marked-word rows the cmp-order fix pinned, the
  int64-native-arith 28 cases, and the full pydiff corpus back to all-OK.
- A leak check for the plain-word `_bi_cmp_double` path (no ASan under
  gcc-15 in this tree — use the source-level instrumentation pattern the
  UAF rounds used, or a counted wrapper).