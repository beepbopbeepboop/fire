# CODEGEN: Python integers are int64_t, so values past 2**63 wrap

Status: open. Measured 2026-12-03 as the last four non-design rows of
`tools/pydiff_corpus/` (plus they are the only reason `flow/19`, `flow/20`,
`strings/15` and `strings/33` differ).

## Measured state

Reproduce one: `python3 tools/pydiff.py tools/pydiff_corpus/flow/20_big_ints.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `flow/19_int_floor_mod_negative` | 15 | `801` | `185` |
| WRONG | `flow/20_big_ints` | 11 | `12157665459056928801` | `-6289078614652622815` |
| WRONG | `strings/15_str_repr_ints` | 11 | `100000000000000000000` | `7766279631452241920` |
| WRONG | `strings/33_int_from_str` | 16 | `99999999999999999999` | `7766279631452241919` |

Each is a Python `int` outside int64_t: `3 ** 40` (the row reaches it through
`3 ** 40 % 1000`), a literal `12157665459056928801`, and `int("1" + "0"*20)`.
The compiler's `int` is the C `int64_t` everywhere (the value model is "one
64-bit word"), so these wrap modulo 2**64 in arithmetic and in `int(str)`.

## The decision this needs

Python semantics require unbounded `int`. Three shapes are on the table, and
the choice decides the whole implementation. It is an owner-level decision
because it changes the value model, not one code path:

1. **Heap BigInt with a tagged word (recommended).** `int` stays a word; a
   value that does not fit becomes a heap `MojoBigInt` box (a new box kind
   `'I'`, beside the existing `'v'`/`'b'`/`'d'`). Arithmetic, comparisons,
   hashing, `repr`/`str`, `int(str)`, `int(float)` and the int/float
   coercion sites dispatch on the box. Small ints stay allocation-free, which
   is what keeps the compiler's own speed and the memory tripwires green.
2. `__int128` only: fixes the corpus rows but still wraps above ~1.7e38, so it
   is a stopgap, not Python semantics. Rejected unless the goal is narrowed.
3. Refuse at compile time: honest but does not close the rows.

The plan below assumes (1). It is deliberately staged so each stage is
independently green.

## Implementation plan (stage 1: representation and the arithmetic core)

Files, in order:

1. `runtime/fire_runtime.{c,h}`
   - `typedef struct { int64_t sign; int64_t n; uint32_t *limb; } MojoBigInt;`
     (base 2**32 limbs, little-endian; `sign` ∈ {-1, 0, 1}; `n == 0` is never
     allocated).
   - Constructors: `mojo_bigint_from_int64`, `mojo_bigint_from_str`,
     `mojo_bigint_from_double_bits` (truncate toward zero, raise on inf/nan as
     CPython does).
   - Arithmetic: `mojo_bigint_add/sub/mul/divmod/pow` (schoolbook is enough;
     `divmod` needs only `//` and `%` with Python's floor rule, which is the
     same sign correction the runtime's int `mojo_py_floordiv` already applies).
   - Comparison, `mojo_bigint_repr` (decimal by repeated division by 1e9),
     `mojo_bigint_hash` (CPython's own `mod 2**61 - 1` rule is not required for
     this tree; a stable hash over the decimal limbs is).
   - A box kind `'I'` holding `MojoBigInt *`. `mojo_is_boxed`, `_box_spelled_by_kind`,
     `mojo_box_int`, `mojo_box_word`, `mojo_isinstance_p` (type_id 2) and
     `mojo_repr_boxed` each get their `'I'` arm; `_int_slot_word` keeps the
     pointer (a big int has no 64-bit spelling, exactly like a double box).
   - `mojo_int_of_word` gains the `'I'` arm (its result is a word; a big value
     cannot be one — it must stay the box, so the signature needs the same
     "returns a word OR a box" contract `mojo_add_words` already has).

2. `mojo/backend_gimple/emit_exprs.py` + `emit_calls.py`
   - The arithmetic arms for `+ - * // % **` on `int`/`int` and the mixed
     int/word cases call new runtime entry points `mojo_int_add_words` etc.
     that do the int64 fast path first and fall back to BigInt on overflow
     (`__builtin_add_overflow`), returning a plain word or an `'I'` box.
   - Mark the result as a possible box (`_word_mark_dyn` / `_word_mark_boxed`)
     so every consumer's existing dyn-word dispatch handles it. This is the
     same contract the double box already has, and it is why the stage can be
     landed without touching most consumers.
   - `print`/`str`/`repr` already route a dyn word through
     `mojo_cstr_or_int_str` / `_mojo_type_name_word`; the `'I'` arms make them
     print the decimal.

3. `runtime` + codegen: `int(str)` and `int(float)`.
   - `mojo_int_of_word` currently parses with `strtoll` (wraps). Parse into a
     BigInt when the digit string does not fit (`mojo_bigint_from_str`), and
     return the `'I'` box.

4. Coercion sites that must refuse or convert rather than truncate:
   `range(x)`, list indices, `ord`/`chr` bounds checks, struct field stores of
   `int64_t`, `mojo_list_get_int` slots. Each already has an int64_t contract;
   the plan is to make the *conversion* sites raise `OverflowError` (CPython
   does for `len`/index) and keep the value boxes only where Python keeps ints.

## Tests that prove each stage

- `python3 tools/pydiff.py tools/pydiff_corpus/flow/19_int_floor_mod_negative.py tools/pydiff_corpus/flow/20_big_ints.py tools/pydiff_corpus/strings/15_str_repr_ints.py tools/pydiff_corpus/strings/33_int_from_str.py --show` — all four OK.
- A new `test_gimple_runner.py` case per operation at the boundary
  (`2**63 - 1 + 1`, `(2**64) // 3`, `-(2**70) % 7`, `int("9"*30)`, `str(2**100)`).
- `compile_stdlib.py` (610 passed, 0 unexpected, 0 skips) and
  `build_stdlib_dylib.py` (0 skips) — the compiler's own int arithmetic is the
  hottest path in the tree, so a slow box would show up in the runner wall
  time and in the memory tripwires.

## Why this is a project, not a row

The compiler compiles itself with these arithmetic paths. Every stage has to
keep the self-host chain green (the 3-stage bootstrap compares generated C byte
for byte), so the box kind and the overflow-only fallback must be introduced
before any op switches to them.

## 2026-12-03 stage 1 (landed): the `'I'` box and the unbounded producers

Corpus: `flow/19`, `strings/15`, `strings/33` closed; the whole corpus is
**288 programs, OK 285 / WRONG 3** (`flow/20`, `classes/21`, `strings/19`).

Landed, all in runtime + the two producer sites:

- `MojoBigInt`: sign + base-1e9 limbs (a limb product fits int64_t exactly, and
  the decimal spelling/parse are the limb digits). add/sub/mul, general
  divmod (digit-wise with a binary-search quotient, Python's floor rule),
  `pow` by squaring, `to_str`/`from_str`.
- Box kind `'I'` (`_bi_box`, `_box_new`): `mojo_repr_boxed`, `mojo_repr_box`,
  `mojo_repr_int`, `mojo_cstr_or_int_str`, `mojo_truthy_word`,
  `mojo_isinstance_p` (int), `mojo_box_eq`, `mojo_box_word`, `mojo_unbox_plain`
  and `mojo_list_append_word` each learned it. Small values stay bare words —
  nothing allocates unless the value leaves int64_t.
- Producers: `mojo_ipow` runs the uint64 fast path with `__builtin_mul_overflow`
  and boxes on overflow (`3 ** 40`, `10 ** 20`, `2 ** 63`); `mojo_make_int_base`
  promotes its decimal accumulation when the uint64 accumulate overflows, so
  `int("9"*20)` is exact.
- Consumers: `mojo_add_words`/`mojo_mul_word` add/multiply through the vectors
  when an operand is an `'I'` box; new `mojo_floordiv_word`, `mojo_mod_word`
  (limb divmod, float boxes keep float semantics) and `mojo_neg_word`; the
  header's `__mojo_floordiv`/`__mojo_floormod` delegate to them; the codegen
  marks the `**`/`int(str)` results and the word results as may-be-box, routes
  `//`/`%` on such a word through the helpers (the float select computed
  `3 ** 40 % 1000` in a double and lost every digit above 2**53), and lowers
  unary minus on such a word through `mojo_neg_word`.

### Residual (stage 2): plain-int arithmetic is still unchecked

`flow/20`'s `x = 1; for _ in range(40): x = x * 3` overflows an `int64_t`
multiply whose operands are both PLAIN words, and nothing in stage 1 changes
that: `+ - *` on two provably-int operands still emit the native C operator.
Closing it needs the checked helpers used at every int arithmetic site (the
runtime side already exists — `mojo_mul_word` would box on overflow once its
plain path uses `__builtin_*_overflow`) plus box-aware `<`, `>`, `max`/`min`
and every other consumer of an int word, because the result of such an op may
then be a box. That is the "every arithmetic site" stage the plan describes;
the producers, the representation and the consumers of an ALREADY-boxed value
are now in place for it.


## 2026-12-03 stage 2 (landed): the checked arithmetic sites

`flow/20` closed. Corpus: **288 programs, OK 287 / WRONG 1** (only
`strings/19`'s dict key domain remains, owner-approved for its own round).

- `mojo_add_words` / `mojo_mul_word` run the native operator on their plain
  path and fall back to the limb vectors when `__builtin_add_overflow` /
  `__builtin_mul_overflow` fires; `mojo_sub_words` is new with the same shape.
- Every int `+ - *` site in `_lower_binary_tail` now calls those helpers
  (`res_type == 'int64_t'`, both operands int words, not a narrow fixed-width
  dtype) and marks the result a dynamic word, so print/compare/repeat ask its
  kind. A boxed operand under `+ - *` also takes them (`_tagged_arith_select`):
  the double select's int arm computed from `mojo_box_int`, which is the VECTOR
  POINTER for an 'I' box, so `big * 2 - 1` printed the box address.
- `mojo_cmp_word` (new) orders two words including 'I' boxes and double boxes;
  it is the runtime half a box-aware `<`/`>` needs (the remaining consumer
  sweep the plan names; the corpus rows no longer exercise it).
- Marking `+` results may-be-box exposed one shape that had relied on a plain
  int word: `"y" * (width + 1)` — the tail's boxed-operand block turned the
  may-be-box count into a double and the string-repeat arm (which wants an int
  count) missed, emitting `char * * double` and failing two stdlib files
  (`std/benchmark/_progress.mojo`, `test/collections/string/
  test_string_span.mojo`). The str/list exception in that block now covers `*`
  as well as `+`, and `compile_stdlib` is clean again.

## 2026-12-06: the shift/div-mod gap landed; two runtime defects fixed; the residual operator sweep measured and filed

The compiled-path `<<`/`>>` + `INT64_MIN // -1` / `% -1` overflow gap
(its doc was deleted with the fix, per the queue rule) landed:
`_bi_shl`/`_bi_sar` on the limb vectors and the exported
`mojo_bigint_shl`/`mojo_shl_word`/`mojo_sar_word`
(runtime/fire_runtime.c — plain fast path with round-trip overflow
detection, bignum fallback, 'I'-box dispatch, negative count raises
ValueError exactly as CPython's message reads), the `INT64_MIN`/`-1` and
`-1`-divisor guards in `__mojo_floordiv`/`__mojo_floormod`
(runtime/fire_runtime.h), and the codegen shift arm in
`_lower_binary_tail` (fw-evidenced-by-contract sites keep native C — the
`+ - *` rule; a constant is a value, not a contract). Pinned by
`tools/pydiff_corpus/flow/41_int_overflow_shifts_div_m1.py`,
`test_regress_int64_native_arith.py`'s `unbounded_shifts_and_div_m1` +
`fw_shift_contract`, and `test_runtime_diff`'s `int_overflow_unbounded`
(now three-engine on the shift shapes).

Two runtime defects found en route, both fixed in the same landing:

- `_bi_to_i64`'s overflow guard was the uint64 boundary, not the int64
  one: `u > UINT64_MAX/1e9` let the accumulation `u*1e9 + d[i]` wrap
  uint64, and 2**64's limb pattern `[709551616, 446744073, 18]` wrapped
  to 0 and then PASSED the final fit check — `print(2 ** 64)` printed 0,
  silently, from stage 1 onward (the pow producer was wrong for every
  value whose limbs hit the gap). The guard is now `u > INT64_MAX/1e9`,
  which keeps `u*1e9 + d < UINT64_MAX` by construction and rejects early
  only magnitudes past INT64_MAX that the fit check would reject anyway.
- `mojo_box_int` unwrapped an 'I' box to `bx->bits` — the LIMB VECTOR
  POINTER — so every site that reads a may-be-box word as its integer
  computed on a heap address. Stage 2 routed `_tagged_arith_select`
  around it; the helper itself now keeps the box, the answer
  `mojo_int_of_word` and `mojo_box_word` already give ("an unbounded int
  is already an int"). Found through the shift shapes: the bitwise/shift
  operand coercion made `2 ** 200 >> 100` shift the ADDRESS (printed 0)
  and `2 ** 200 << 1` print 2x the address.

One codegen fix the marking exposed, landed with it: the may-be-box
operand coercion in `_lower_binary` reads a boxed word beside a bitwise
op as its integer via `mojo_box_int` — but its int-side test was
`TypeLattice.is_int_word`, exactly `int`/`int64_t`, so a NARROW or
unsigned int beside a bitwise op fell to the double branch and emitted
`double ^ double` — a gcc "invalid operand". Real: std/collections/
string's `_toggle_ascii_case` (`return char ^ (1 << 5)`, a marked shift
result beside a `UInt8`) failed stdlib-syntax AND stdlib-dylib on it.
The gap predates the shift arm (a `UInt8` beside a `+ - *` helper
result — also marked may-be-box — was the same shape); the test is now
the whole int family
(`_SCALAR_INT_TYPES`), matching what the tagged-word disjunct already
allowed. Python defines `& | ^ << >>` on ints of every width, so a
float box cannot legitimately reach them — the comment at the site says
exactly that, and the predicate now agrees with it.

The residual consumer sweep stage 2 named ("box-aware `<`, `>`, `max`/`min`
and every other consumer of an int word") is now MEASURED and filed, not
guessed:

- Ordering comparisons on 'I' boxes compare the box POINTERS as integers
  (`2 ** 100 > 2 ** 99` printed False; `(-2) ** 101 < 0` printed False;
  the rows that look right are heap-order coincidences) — FIXED the same
  day, see the next entry (the comparison tail routes may-be-box orderings
  through `mojo_cmp_ord`; min/max's INT fold rides it too). The runtime
  half (`mojo_cmp_word`) existed and is now called. Equality (`==`/`!=`),
  `max`/`min` and unary minus are correct.
- `& | ^` on 'I' boxes compute on the pointer word (`(2 ** 100) & 255`
  printed 128, the pointer's low byte) and `~` answers `-(pointer)-1` —
  filed 2026-12-06, FIXED 2026-12-07 (f0556ffb3): `~x == -x - 1`
  exactly, so `~` rides the existing `mojo_neg_word`; `& | ^` went
  through a limb base conversion with Python's infinite two's complement
  for negative operands, in the kind-dispatched `mojo_and_word`/
  `mojo_or_word`/`mojo_xor_word` helpers.

## 2026-12-06 (second landing): the ordering-comparison fix — `mojo_cmp_ord`

The residual above (ordering comparisons on 'I' boxes compare the box
POINTERS) is FIXED, its doc deleted per the queue rule. Landed:

- `mojo_cmp_ord(a, b, op)` (runtime/fire_runtime.{c,h}): answers the
  `< <= > >=` _Bool directly (op = the `_ORD_CMP_OPS` code) — so NaN is
  False for all four (a -1/0/1 encoding cannot express that, and the
  native C comparison it replaces was NaN-correct). 'I' operands compare
  exactly against each other (through `mojo_cmp_word`'s limb arm) and
  against a double through `_bi_cmp_double` — the double decomposed into
  its exact integer mantissa * 2**e, magnitudes compared through the
  limb vectors, which is CPython's exact int-vs-float rule (`2**53 + 1`
  vs float(2**53) answers True); ±inf decides by its sign; 'd' operands
  with no 'I' keep native double semantics; 'v'/'b' unbox; plain words
  are int words.
- The comparison TAIL arm (`_lower_binary_tail`, emit_exprs.py): an
  ordering comparison with a may-be-box/dyn operand on either side routes
  through the helper; a statically-double operand is first made a 'd' box
  (`mojo_box_from_double` — raw IEEE bits in an int64_t call parameter
  truncate at the call boundary). Placed BEFORE `_tagged_cmp_select`:
  tagged ⇒ may-be-box, so this subsumes its select — including its int
  arm's pointer gap for an 'I' inside a tagged word — while the
  none-possible words stay with `_tagged_cmp_select`'s TypeError guard.
  String/char sides, container kinds and none literals stay with the arms
  below that own them. Compare CHAINS ride along (`_lower_compare_chain`
  reuses the tail).
- min/max's INT fold (`_lnc_min_max_strings_arm`, emit_calls.py): the
  same pointer-comparison gap at a second site — the fold's comparison
  routes through the same helper when an operand is may-be-box/dyn
  (`min(2**100, 2**99)`, `max(-2**100, -5)` answer exactly now; the
  literal fold and the pure-float fold are untouched).

Three residuals the fix's verification measured and deliberately did not
fix — each with its own doc: the runtime list-ordering family (sorted(),
list-form min()/max(): `_mojo_sort_cmp`'s raw-word compares, and the
list-form max answer FLIPS BETWEEN BUILDS — heap-address order) was
`CODEGEN_sorted_bignum`, fixed 2026-12-07 (see the section below); the
min/max float fold (compares the box
word as a double, returns a double rather than the winner as itself) is
fixed; and the int-vs-float exactness above 2**53 (the native C promotion
in the tail's generic arm and the helpers' 'd' arms — `2**53 + 1 ==
9007199254740992.0` prints True) is fixed.

Pinned: pydiff flow/42_bignum_order_cmp.py; test_regress's
bignum_order_cmp; test_runtime_diff's int_overflow_unbounded ordering
rows (three engines).

## 2026-12-07 (third landing): the list-ordering machinery orders 'I' boxes by value

The 2026-12-06 second landing fixed the comparison TAIL and min/max's
INT fold; the runtime's sort/extreme C — which never re-enters codegen
per comparison — was the residual it named, and it is fixed now
(commit 2637c866f):

- `_mojo_sort_cmp`'s default arm dispatches an 'I' box (either side)
  through `mojo_cmp_word` — the comparison tail's exact limb answer, so
  `sorted([2**100, 5, 2**99])` and the list-form min/max order by value
  instead of by limb-vector heap address, and the between-builds flip is
  gone (equal bignums answer 0, so the stable insertion sort's tie
  behavior is unchanged). Plain words keep the native fast path;
  DOUBLE's bits reinterpretation and STR/BYTES' content compares are
  untouched.
- A kinds row mixing int-family and 'd' slots now orders exactly
  (`_mojo_mixed_num_cmp`: promotion decides when the doubles differ,
  `_bi_cmp_double_bits` when it cannot, NaN answers 0 so selection keeps
  the first element) — replacing the `(double)slot` promotion that
  compared box POINTERS as doubles. `mojo_list_sort` and `mojo_sorted_kind`
  let a numerically mixed row sort (CPython sorts `[1, 2.5]`); a
  str-beside-int row is still the TypeError Python raises.
- `_mojo_permute_by` resolves compare kinds per-pair from the row it
  permutes in step with the slots.
- `mojo_repr_list_kinds` reads the list's OWN row when it exists: an
  in-place `.sort()`/`.reverse()`/`del` moves the slots with the row,
  and a compile-time snapshot repr would describe each slot where the
  literal put it (`xs.sort(); print(xs)` rendered the double slot's bits
  as an integer).
- `_bi_cmp_double` split into a raw-bits core + the box-word spelling,
  and the minted bigint side is freed when it was minted (the leak the
  int-float exactness work introduced; `bugs/CODEGEN_int_float_cmp_operand_swap.md`
  carries the arm-level residuals of that work, still open).

The fix EXPOSED a pre-existing residual it does not own: subscript reads
after an in-place mutation still pick their accessor from the compile-
time kinds snapshot (`xs.sort(); print(xs[0])`), filed as
`bugs/CODEGEN_subscript_static_kinds_stale.md` with the measured table
and both fix directions.

Pinned: pydiff min/big_int_sorts.py; test_runtime_diff's
bignum_list_ordering row (three engines — CPython witnesses all three);
the stability shape (equal keys keep input order, observable via key=
tags); the mutation battery (sort/reverse/del + print) measured in the
fix round.

## 2026-12-07 (fourth measurement): the coercion-site sweep (plan item 4) — two defects filed

Plan item 4 ("Coercion sites that must refuse or convert rather than
truncate: range(x), list indices, ord/chr bounds checks, struct field
stores of int64_t, mojo_list_get_int slots") measured across three
engines. OK: list subscript with a bignum index (IndexError, as
CPython), list store/readback exact, `int(str)` exact. DEFECTS, all
pre-dating the 2026-12-07 merges: `chr` never checks its bound
(`chr(2**100)` and `chr(-5)` answer a garbage byte with exit 0 where
the interpreter and CPython raise ValueError — a `try/except` around
them never catches); `range(2**100)` does not answer at all (the
bound is materialized: OOM-killed pre-merge, still running at a 20 s
timeout post-merge; CPython's range is lazy); and `int(float)`
SATURATES at the int64 boundary instead of boxing (`int(1e300)`
answers INT64_MAX, `int(-1e300)` INT64_MIN, `int(1e30)` loses its
last 12 digits — plan item 3's constructor exists but the conversion
path clamps; any double outside ±2^63 is wrong). A struct's `Int64`
field store of a bignum is LENIENT in both engines (exact round-trip;
real Mojo refuses out-of-dtype at the call site — a decision to
record, not a wrong value). Filed as
`bugs/CODEGEN_bignum_coercion_site_gaps.md`
with the per-site root-cause directions and the proving tests; the
lazy-vs-refusal choice for range is the owner's. With this sweep
measured, no plan item of this project remains unlanded or unfiled.

