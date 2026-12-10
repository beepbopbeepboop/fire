# Current Status Summary

**Updated 2026-12-07.** The previous revision of this file (2026-12-02)
summarized the dict int-keys lane; its `_ik` design was later superseded by
the `_kw`-twin family (the BUG-2026-032 word-key work, e.g. 0b6f26410
"word-key dict slot reads re-emit through the _kw twins") and the current
dict reads go through `mojo_dict_subscript_tagged_kw` /
`mojo_dict_slot_boxed_kw` and the key-domain rule (strings/19). Every
"What Remains" item that revision listed is therefore superseded — the
corpus row it tracked (`tools/pydiff_corpus/containers/15_dict_int_keys.py`,
which covers store, read, `.get`, `in` and bool keys) passes inside today's
290/290 corpus. This revision summarizes the current tree.

## Completed (2026-12-06 → 07: the unbounded-int and comparison lineages)

### Interpreter (4139ff286)
- Integer arithmetic is UNBOUNDED: the int64 wrap removed from
  `+ - * ** & | ^ <<` and unary `- ~` (ten sites in `myinterpreter.py`);
  `/` keeps its codegen-typing wrapper deliberately.
- Pinned by test_interp_oracle's `int_overflow_unbounded_shifts_and_div_m1`.

### Compiled path — shifts and div/mod (99b8617e2)
- `_bi_shl`/`_bi_sar` + `mojo_bigint_shl`/`mojo_shl_word`/`mojo_sar_word`:
  `1 << 63`, `1 << 64`, `INT64_MIN // -1`, `INT64_MIN % -1` answered WRONG
  with exit 0 (native C UB, hardware-masked counts); now exact bignum
  answers, and a negative count raises ValueError with CPython's exact
  message. The fw contract holds: an `Int64`-annotated parameter keeps
  native C shifts (wrapping IS the dtype's semantics).
- Two runtime defects fixed en route: `_bi_to_i64`'s uint64-wraparound
  guard (`print(2 ** 64)` printed 0 since stage 1) and `mojo_box_int`
  unwrapping an 'I' box to its limb-vector pointer (`2 ** 200 >> 100`
  shifted the address).
- The bitwise coercion widened to the whole int family
  (`_SCALAR_INT_TYPES`): `char ^ (1 << 5)` — real std code — emitted
  `double ^ double` and failed stdlib-syntax AND stdlib-dylib.
- Pinned: pydiff `flow/41`, test_regress (`unbounded_shifts_and_div_m1`,
  `fw_shift_contract`, `narrow_bitwise_shift_coercion`), test_runtime_diff's
  three-engine `int_overflow_unbounded`.

### Compiled path — ordering comparisons (5db7e22a7)
- `mojo_cmp_ord` + `_bi_cmp_double`: ordering comparisons on 'I' boxes
  compared the box POINTERS (`2 ** 100 > 2 ** 99` printed False). Now exact
  limb ordering, NaN False for all four operators, and an exact
  bigint-vs-double comparison (CPython's rule — `2**53 + 1 > float(2**53)`
  is True). Statically-double operands convert via `mojo_box_from_double`
  (raw IEEE bits truncate at the call boundary).
- min/max's INT fold had the same pointer-comparison gap and routes through
  the same helper; the comparison tail subsumes `_tagged_cmp_select`'s int
  arm; compare chains ride along.
- Pinned: pydiff `flow/42`, test_regress `bignum_order_cmp`,
  test_runtime_diff ordering rows.

### Compiled path — single-store locals (81287974d)
- A local whose ONLY store in the whole function is a foldable-constant
  declaration IS that constant everywhere: `boundnames.single_store_names`
  counts stores whole-function (incl. nested defs; nested-position stores
  are ineligible; walrus/comprehension targets disqualify) and the
  VarDecl/Assign hooks seed exactly the qualified names into a NEW
  `_fw_const_locals` — not `_fw_locals` (the shift arm's contract gate
  reads that set alone). The integer scalar CAST propagates census
  plainness through the fixed-width boundary (`_fw_census_evidenced`);
  the bitwise recorder keeps excluding census names (no boundary, no
  seed). Pinned: test_regress's four `single_store_*` cases.

### Compiled path — the list-ordering family (2637c866f)
- The runtime's sort/extreme C compared element WORDS raw: an 'I' box
  ordered by its limb-vector heap address, so `sorted([2**100, 5,
  2**99])` came back in address order and list-form min/max FLIPPED
  between builds. `_mojo_sort_cmp`'s default arm now dispatches 'I'
  boxes through `mojo_cmp_word` (the comparison tail's exact answer);
  numeric-mixed rows order exactly (`_mojo_mixed_num_cmp` — promotion
  decides when the doubles differ, `_bi_cmp_double_bits` when it
  cannot); `_mojo_permute_by` resolves kinds per-pair from the row it
  permutes in step with the slots; `.sort()`/`sorted()` on a numeric
  mixed row no longer raises (CPython sorts `[1, 2.5]`).
- `mojo_repr_list_kinds` reads the list's OWN row when it exists: an
  in-place mutation moves the slots with the row, and a compile-time
  snapshot repr described each slot where the literal put it.
- `_bi_cmp_double` split into a raw-bits core + the box-word spelling,
  and its minted bigint side is freed when minted (the leak the
  int-float exactness work introduced).
- Pinned: pydiff `min/big_int_sorts.py`, test_runtime_diff's
  three-engine `bignum_list_ordering` row. The subscript-read half of
  the mutation staleness is fixed too: a literal-index read after
  sort/reverse/del/pop/slice-assign follows the list's live kinds row
  (pinned by `test_container_subscript_static_kinds.py` and the
  three-engine `subscript_after_inplace_mutation` row).

### Filed 2026-12-07 (measured, open)
- `CODEGEN_unmarked_param_bignum_cmp` — an unannotated param receiving
  a bignum is never marked; ordering compares run on the box POINTER
  (engine divergence: interp -2^101 vs compiled 10 for the `hole` shape).
- The exact int-vs-float operand swap — the exact int-vs-float work
  (5875b9c36) swapped operands without flipping the operator: every
  ordering compare with the DOUBLE on the left answered inverted
  (`1e-9 > 0` → False). Three sites measured; the fast-path gate and
  the bitwise lane measured clean. FIXED 2026-12-08 (source order
  preserved end to end: the exact arm no longer swaps, and
  `mojo_cmp_ord`'s 'd' arm is order-aware; its doc is deleted per the
  queue rule).
- Subscript reads after an in-place mutation (sort/reverse/del) picked
  their accessor from the compile-time kinds snapshot (pre-existing;
  exposed by the list-ordering fix). FIXED 2026-12-08: a value with a
  live kinds row reads its slots through the runtime, and slice-assign
  and `del x[a:b]` keep the row in step (`test_container_subscript_static_kinds.py`).
- `list.remove(<float>)` raised ValueError where CPython removes the element:
  the float needle was truncated to int64_t at the call site. FIXED
  2026-12-08: `mojo_list_remove_double` compares each slot in its own kind
  (`test_container_membership.py`). The same truncation hit `list.count` /
  `list.index` with a float needle: a `2.5` needle counted the integer 2,
  answering 0 / -1 (or the slot of a different value) silently. FIXED
  2026-12-08: `mojo_list_count_double` / `mojo_list_index_double`, the same
  per-slot rule (`test_container_membership.py`; its doc is deleted per the
  queue rule).

### Maintenance
- Runtime build repair (7404d898a): the merged int-float exactness work
  passed a `MojoBigInt *` to `_bi_cmp_double`'s `int64_t` parameter — a
  hard gcc-15 error that broke every runtime build on that tree.
- test_runtime_diff.py repair (8b0782938): merge d99e23004 left a
  94-line unparseable fragment of the 1900+-line file; rebuilt as the
  union of both parents' versions (a sweep found it the only corrupted
  .py in the merge diff).
- Peaks table re-measured (26610553b); live figures recounted after the
  header additions (240b6e44d — the rthdrscan ratchet was red at HEAD).
- test_gimple's `comptime_for_int_list_keeps_int64_t` re-pinned to helper
  semantics per the deferred f36675051/74a87cd62 call (the 1146911f6 flip
  was written against pre-drop evidence semantics).
- The stalled fire/master merge was completed under owner authorisation
  (08b414124; the `formal/macho.py` conflict was comment-level, resolved to
  the HEAD side).

## Verification state (2026-12-07, post-merge pass)

- pydiff corpus: **292 programs, OK 289 / WRONG 3** at this writing.
  The corpus reached 100% at arbitrary-precision stage 2 and held it
  through 2026-12-06; the three red rows are all the operand-swap
  regression (the exact-int-vs-float work swaps operands without
  flipping the operator: min/float_arith's `1e-9 > 0`,
  params/21_early_returns' `items[i] < 0`, strings/15's `v < 0`
  filter). Every row added since (flow/41, flow/42, min/big_int_sorts,
  min/big_int_bitwise) passes. (2026-12-08: the swap is fixed and the
  corpus measured 292/292 OK.)
- Suite subset **9/10** (stdlib-syntax, stdlib-dylib, interporacle,
  runner, runtimedylib, doc-refs green; int64-native-arith 28/28;
  runtimediff green — all rows including the repaired file's
  bignum_list_ordering and str_rebound_arith after the merge re-applied
  the str-box fix; gimple **481/482**, its single red being the same
  operand-swap shape, `a_local_rebound_from_a_scalar_to_a_
  container_is_the_box` shape 5 — that shape passes after the
  2026-12-08 fix).
- NOT run (owner's call): the full `make gate` / bootstrap chain. The
  accumulated codegen and runtime changes (shift arm, coercion widening,
  comparison tail, INT fold, the list-ordering machinery, the merged
  fire240-lineage runtime restoration, the str-box guards) have made the
  self-hosted binary's compiled codegen stale until the next bootstrap.

## What remains

The queue is `bugs/` — **51 open docs** (34 top-level + 17 in `bugs/hard/`),
indexed by `bugs/OPEN_WORK.md` for the formal side. This file does not
duplicate the list; the families, most recent first:

- **Bignum-coverage residuals** (measured 2026-12-06/07 while fixing the
  lineages above): the item-4 coercion-site sweep (`chr` never checked its
  bound, `range(2**100)` materialized and did not answer, `int(float)`
  saturated at INT64_MAX) is FIXED 2026-12-08 — `chr` raises CPython's
  ValueError, `int(float)` answers the double's exact integer and raises for
  inf/NaN, and a range bound that cannot be materialized refuses with a
  catchable OverflowError instead of OOM/hang. Its lazy-range direction
  (`r = range(2**100); r[0]` answers `0 1`) landed 2026-12-10: a range value
  carries start/stop/step, so indexing is lazy and only `list(range(...))`
  of an unmaterializable count refuses.
  `CODEGEN_unmarked_param_bignum_cmp` (an unannotated param receiving a
  bignum is never marked; ordering compares run on the box pointer),
  `CODEGEN_huge_int_literals_wrap_at_parse` (bare out-of-int64 literals
  USED to wrap at parse time in both engines; decimal literals are now
  exact on all three — the hex/binary-past-2^64 and the folded
  `-literal - 1` residual is measured in the doc).
  (`CODEGEN_bitwise_bignum` — `& | ^ ~` on 'I' boxes — was FIXED
  2026-12-07, f0556ffb3: the kind-dispatched `mojo_and_word`/`or_word`/
  `xor_word`/`bnot_word` helpers; its doc is deleted per the queue rule.
  The exact int-vs-float operand swap was likewise FIXED 2026-12-08 —
  source order preserved in the exact arm and in `mojo_cmp_ord`'s 'd'
  arm, both-'d' comparisons spelled — its doc deleted per the queue
  rule.)
- **fw-provenance follow-ups** (the BUG-2026-035 family): call_returns,
  struct_fields — both minor performance/corpus residuals.
  (single_store_const_locals landed 2026-12-07, 81287974d;
  module_globals landed with the annotated-declaration whole-module
  scan — an annotated fixed-width global whose every write is
  fw-preserving reads native in read-modify-write; corpus case26 as
  written (unannotated) stays dynamic until the single-write analysis
  lands — its doc deleted per the queue rule.)
- The arbitrary-precision (unbounded-int) project is complete: stages
  1-2 landed, the consumer sweeps measured, and every residual filed in
  its own doc above; its staged project doc is deleted per the queue
  rule.
- The gate/formal/GIR/GPU cluster and `bugs/hard/` are unchanged from
  earlier revisions.

Suggested order (owner's call): `CODEGEN_huge_int_literals_wrap_at_parse`
first, then the bignum residuals. (The operand-swap fix landed
2026-12-08, ahead of this list.)