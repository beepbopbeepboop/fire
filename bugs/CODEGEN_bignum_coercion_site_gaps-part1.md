# CODEGEN: lazy `range` value for a bignum bound — indexing answers like CPython (part 1 of 3)

Part of the split of `bugs/hard/CODEGEN_bignum_coercion_site_gaps.md` (direction 2: lazy range objects).

## Goal

In the compiled path, `r = range(2 ** 100)` must build a lazy range value instead of materializing the bound, so that `r[0]` and `r[1]` answer `0` and `1` exactly as CPython does. The interpreter already does this (it uses CPython's own `range`), so this part is compiled-path only.

Current behaviour: `mojo_range` (`runtime/fire_runtime.c`, around line 23466) builds a real `MojoList`, and the `range` lowering in `mojo/backend_gimple/cpp_core.py` (around lines 5937-5942) calls it for every `range` value. The bignum bound is refused at that site with OverflowError (the 2026-12-08 landing), so `r[0]` never runs.

Scope of this part: the VALUE representation and indexing only (`r[i]`, `len(r)`). Iteration in `for` loops is part 2. Changing `list(range(...))` and the corpus row is part 3.

## Acceptance

- `r = range(2 ** 100); print(r[0], r[1])` prints `0 1`, with exit 0, in the compiled binary.
- `r = range(2 ** 100, 2 ** 100 + 5); print(r[0])` prints `1267650600228229401496703205376` (CPython's value).
- `len(r)` for a bignum-bound range raises OverflowError with message `Python int too large to convert to C ssize_t` (CPython's message), and the process does not hang or allocate.
- Ordinary int64 ranges (`range(5)`, `range(10, 0, -3)`) are unchanged: they still build the existing list-backed value, and `test_gimple_runner.py` tests for them still pass.
- The existing refusal test `test_gimple_range_bignum_bound_refuses_instead_of_materializing` is updated in this commit: its `r = range(2 ** 100)` / `len(r)` expectation stays OverflowError, and the `r[0]` shape is added to pin the new behaviour.

## Done when

Test: `test_gimple_runner.py::test_gimple_range_bignum_lazy_getitem_matches_cpython` (add it next to `test_gimple_range_bignum_bound_refuses_instead_of_materializing`). Run:

    python3 -c "import test_gimple_runner as t; t.test_gimple_range_bignum_lazy_getitem_matches_cpython()"

It must compile the program with `fire.py build`, run it, and require stdout to match CPython's output for the Acceptance shapes. Run it under `python3 tools/memslot.py --gb 8 --label range-lazy -- <cmd>`.

## Status (2026-12-10): planning round — design and implementation guide

Not fixed. Nothing in the code changed this round; the output is the measured
state and a guide the next round can execute without re-investigating.

### Measured state (compiled binary, `memslot --gb 8`, probe via `test_gimple_runner.compile_mojo_to_gimple_exe`)

| shape | result |
|---|---|
| `r = range(2**100); print(r[0], r[1])` | exit 1, uncaught OverflowError from `mojo_range` (refusal, not lazy) |
| `r = range(2**100, 2**100+5); print(r[0])` | exit 1, same refusal |
| `for i in range(2**100): print(i); break` | prints `0`, exit 0 (correct by accident: the counted-loop path never reads the bound as a list) |
| `for i in range(2**100, 2**100+3): print(i)` | WRONG: prints the start `1267650600228229401496703205376` then `4338864609`, `4338864610`, ... (the counter steps the box ADDRESS's low word). Silent wrong answer — part 2 scope; fixed on master by 3907b1e07 (`mojo_range_is_big` / `mojo_range_big_more` / `mojo_range_big_next`) |
| baseline `test_gimple_range_bignum_bound_refuses_instead_of_materializing` | PASS (the refusal semantics are what ships today) |

The bignum convention the lazy value must follow is already in the runtime:
a bignum travels in an int64 WORD as the address of an `'I'` MojoBox
(`_range_bound_word`, `runtime/fire_runtime.c` ~23485; `_bi_box` ~3804,
`_bi_of_word` ~3825). `print` of such a word already prints the exact value
(the `for_start` probe above). The `_bi_add`/`_bi_mul`/`_bi_sub` helpers
(~3546-3590) do the exact arithmetic a lazy `r[i] = start + i*step` needs.

### Why a sentinel inside MojoList is rejected

A lazy range could be a `MojoList *` with a marker (e.g. `cap < 0`, `data`
pointing at a bound record). Rejected: generated code reads `->len` and
`->data` inline, not only through functions:
`mojo/backend_gimple/emit_calls.py:2219, 2316, 2443` (`{cont}->len`) and
`mojo/backend_gimple/emit_resolve.py:5718` (`{val}->len`). A sentinel there
returns a garbage length silently. The marker would also have to be honoured
by every `_elem_put` / repr walker that trusts `MojoList *`.

### Decision: a distinct `MojoRange` value with its own static type

Recommended (the one to execute):

1. **Runtime** (`runtime/fire_runtime.c`, `runtime/fire_runtime.h`):
   `typedef struct { int64_t start, stop, step; int64_t count; } MojoRange;`
   where start/stop/step are int64 WORDS (bignum = `'I'` box word, as above)
   and `count` is the exact element count, or -1 when it does not fit int64
   (the `_range_count` contract, same 128-bit span). Functions:
   - `void *mojo_range_lazy(int64_t start, int64_t stop, int64_t step)` —
     builds the record; step 0 raises ValueError (`_range_count` already does).
     Only called when at least one bound is boxed; ordinary int64 ranges keep
     `mojo_range`/`mojo_range3` (acceptance: unchanged).
   - `int64_t mojo_range_len(MojoRange *r)` — raises OverflowError
     `Python int too large to convert to C ssize_t` when `count < 0`
     (CPython's message); never allocates.
   - `int64_t mojo_range_get(MojoRange *r, int64_t i)` — normalises a negative
     index against `count` (IndexError `range object index out of range` on
     miss), then returns `start + i*step` as a WORD: a plain word when it fits
     int64, else a freshly boxed `'I'` word computed with `_bi_*` helpers. A
     `count < 0` range with an index that does fit can still be answered
     exactly (the count is only needed for `len` and negative indices).
2. **Lowering** — `mojo/backend_gimple/cpp_core.py:5937-5953` (`range` call)
   and `mojo/backend_gimple/emit_calls.py:16149-16160`. DECISION NEEDED
   (readings laid out): the static type of `range(...)` must be decided at
   compile time, but a bound may only be a bignum at run time.
   - Reading A (recommended): if every bound is statically `int64_t` (a
     literal, a `len()`, an int-typed local), keep `mojo_range`/`mojo_range3`
     and the `MojoList *` type exactly as today (acceptance: ordinary ranges
     unchanged). If any bound is statically untyped/boxed (`object`, an
     unannotated parameter, a `**` result), lower to `mojo_range_lazy` and type
     the value `MojoRange *`. `_elem_put` is not called for the `MojoRange *`
     arm.
   - Reading B: always `MojoRange *`. Simpler, but changes every ordinary
     range's representation and every consumer of it: a much larger round.
   Measure first which bound shapes are statically boxed in the test corpus
   (`2 ** 100` is a `**` result: check its static type in
   `gimple_exprtypes.py`). The guide assumes A.
3. **Consumers of a `MojoRange *`-typed value**: `len(r)` → `mojo_range_len`
   (`cpp_core.py:5819` is the `len` site, add a range arm); `r[i]` → the
   subscript sites `cpp_core.py:7479-7603` (they call `mojo_list_get_int`
   on a `MojoList *` cast — add a range arm that calls `mojo_range_get`).
   The `for` loop over a range-typed name is part 2 (`cpp_core.py:13439`
   counted loop, `:15060`).
4. **Ownership/typing**: a `MojoRange *` local must be recognised wherever the
   codegen checks for `MojoList *` for a range-derived name, or it will fall
   through to the generic path. Search `'range'`-typed locals in
   `gimple_exprtypes.py` / `emit_infra.py` before assuming the type flows.

Tests (add next to `test_gimple_range_bignum_bound_refuses_instead_of_materializing`
in `test_gimple_runner.py`):
- `test_gimple_range_bignum_lazy_getitem_matches_cpython` (the Done-when test):
  `r = range(2**100); print(r[0], r[1])` → `0 1`;
  `range(2**100, 2**100+5)[0]` → `1267650600228229401496703205376`.
- `len(range(2**100))` raises OverflowError with CPython's message, no hang.
- The refusal test's `list(range(2**100))` shape stays OverflowError (part 3).
- Ordinary `range(5)`, `range(10,0,-3)` unchanged (existing tests).

Next round's first step: implement `mojo_range_lazy`/`mojo_range_len`/
`mojo_range_get` in the runtime with the one `r[0]` path, make the Done-when
test pass, then the `len` arm, then the `MojoList *` → `MojoRange *` split in
`emit_calls.py`. Commit each landed piece with its own dated Status line.

### Status (2026-12-10, round 2): Reading A is impossible — premise corrected

The round-1 guide's decision (Reading A: pick `MojoRange *` when a bound is
statically boxed) cannot be implemented as written, because the compiler never
sees a bignum statically. Measured with `gimple_codegen.compile_to_gimple` on
`r = range(2 ** 100); print(r[0], r[1])`, the generated C is:

    _t3 = mojo_ipow (_t1, _t2);      /* 'mojo_ipow': int64_t result, rt_sigs.py:592 */
    _t5 = mojo_range (_t4, _t3);     /* MojoList * r */

The bound `2 ** 100` is an `int64_t` WORD at the C level. Whether it is a
bignum is only known at run time, from `mojo_is_boxed(w)` /
`bx->kind == 'I'` (`_range_bound_word`, `fire_runtime.c` ~23469). Every
static-type rule in the guide therefore resolves `range(...)` to `MojoList *`
for bignum and int64 bounds alike. Nothing in this round changed in the code.

### Decision needed (readings laid out)

The value has to carry its representation at run time. Which shape:

- **R1 (recommended): runtime-tagged range value.** `mojo_range`/`mojo_range3`
  return the existing `MojoList *` for int64 bounds (unchanged) and a
  `MojoRange *` record for a boxed bound. The `void *`-returning range result
  is then tagged, and every consumer that reads `MojoList` inline must check
  the tag first. Consumer inventory, measured: `emit_calls.py:2219, 2316,
  2443` and `emit_resolve.py:5718` (inline `->len`), 177 `mojo_list_get_int`
  sites in `mojo/backend_gimple/`, plus repr and iteration walkers. The tag can
  be the first word of `MojoRange` aliasing `MojoList`'s `data` slot, so a
  missed site reads a magic pointer and fails loudly rather than silently.
  Cost: the widest change in this lane; it needs its own round per consumer
  family, with the rule that a tagged value reaching an unhandled site raises
  an explicit error (`mojo_range_unsupported_shape`), never a silent wrong
  answer.
- **R2: refuse the lazy shape at the consumer.** Keep the OverflowError
  refusal for `r = range(bignum)` as shipped. Declare this bug out of scope
  for lazy values and close the doc with the refusal as the decided semantics.
  This is what the 2026-12-08 fix already implements. Cheap, but it does not
  satisfy the acceptance list (`r[0]` must print `0`).
- **R3: lazy record as a MojoList with a sentinel `len`.** Rejected (see the
  round-1 guide): `->len` reads inline return a garbage length silently.

Question for the owner: R1 or R2? Under R1 the next round starts with the
runtime record and the tag check (`mojo_range_lazy`, `mojo_range_len`,
`mojo_range_get`, the tag) and then one consumer family per round. Under R2
this bug doc is deleted with a pinning test for the current refusal, and the
lazy-value work is filed as a feature.

### Status (2026-12-10, round 3): re-checked against master after part 2 landed

Assessed by the LAND-codegen-bignum-coercion-site-gaps-pa-4 round (this branch
carried the round-1/round-2 docs above, which were not on master). Findings:

- Nothing of part 1 is implemented on master: `grep MojoRange|mojo_range_lazy`
  over `runtime/` and `mojo/` is empty; `test_gimple_range_bignum_lazy_getitem_matches_cpython`
  does not exist. The measured refusal shape (`r[0]` → OverflowError) is still the
  current behaviour, so the round-2 measurement still stands.
- Part 2 landed on master (3907b1e07): the range-for loop now decides at entry
  whether a bound is an unbounded int (`mojo_range_is_big`) and walks it with the
  exact word helpers (`mojo_range_big_more`, `mojo_range_big_next`). Its doc was
  deleted. Part 1's `mojo_range_get` can reuse those helpers rather than adding
  new ones; the round-2 plan's dependency on a `MojoRange` for the for-loop is
  no longer true.
- The decision in "Question for the owner" (R1 vs R2) is still OPEN. No code
  should land under part 1 until the owner answers it.
