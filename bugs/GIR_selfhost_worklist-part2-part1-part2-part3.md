# GIR self-host worklist part 2 part 1 part 2 part 3: re-pin the sibling pair-agreement test's consumer assertion

Split from `GIR_selfhost_worklist-part2-part1-part2` (hard). The parent doc
is the measurement part of the unknown-arity `*args` pair; its sibling part 3
(`test_gir_selfhost_worklist_part2_part1_part3.py`, parent
`GIR_selfhost_worklist-part2-part1`) pins that producer and consumer agree on
ONE pair representation. That test's producer half is sound (the append
linked to the `(_st, _sv)` build, kind `'l'`), but its consumer half is an
anywhere-match over the whole emitted file: some
`mojo_list_get_untyped(arg_pairs, i)` word subscripted by
`mojo_word_subscript` anywhere satisfies it. At HEAD the consumer
(`_expand_sole_spread_into_fixed_slots`, `emit_calls.py:15906`; pair reads at
16093-16094 at replan measure) no longer subscripts the pair word at all —
it reads slots 0/1 through the typed accessors
`mojo_list_get_str_checked` / `mojo_list_get_int_fast` after the fused
keep-None load — so the anywhere-match is either failing or vacuous via
some other function's subscript. The parent doc's Status (2026-12-13) names
exactly this update: "part3's own re-pin should mirror this round".

## Goal

Re-pin `test_gir_selfhost_worklist_part2_part1_part3.py`'s consumer assertion
to the scoped, per-slot reads sibling part 2 measures, so the agreement
test fails if the consumer stops reading the pair the producer stores —
instead of passing on an unrelated subscript elsewhere in `emit_calls.py`.

Depends on sibling part 1's `full_arg_pairs` mixed-kind refusal fix,
landed in `b4c7e0669` (`tagged_mixed_name` counting a copy of a
tagged-mixed name, pinned by `copy_of_list_or_none_beside_list_concat`
in `test_codegen_mixed_kind_local.py`): at filing the whole-file
compile errored in `setUpClass` on that refusal (measured 2026-12-14,
same refusal as sibling part 2); that compile now gets past
`setUpClass`. Coordinate the
emitted-C patterns with sibling part 2
(`GIR_selfhost_worklist-part2-part1-part2-part2`): reuse its
`consumer_slice` / per-index accessor patterns (import from the sibling test
module where the registration allows, else mirror them with a cross-reference
comment) — do not invent a third spelling of the same chain.

## Acceptance

- Producer half unchanged in strength: the pair arm's own append (first
  `out` append after the `(_st, _sv)` build) is under kind `'l'`.
- Consumer half scoped to the emitted body of
  `_expand_sole_spread_into_fixed_slots`: requires the fused keep-None read
  (`mojo_list_get_untyped_keep_none` + `mojo_word_untyped_from_keep` +
  `mojo_box_word` + `(MojoList *)` cast) at both pair indices, each with its
  own typed accessor, as sibling part 2 pins at HEAD. The whole-file
  anywhere-match (`ELEMENT_READ` + any `mojo_word_subscript` in the file)
  is deleted, not loosened.
- Test docstring updated: the consumer no longer "subscripts that word with
  `mojo_word_subscript`"; state the HEAD chain and why the `'l'` producer
  kind is what makes it read the pair.

## Done when

    python3 tools/memslot.py --gb 8 --label part2-part1-part2-part3 -- python3 test_gir_selfhost_worklist_part2_part1_part3.py

2 tests OK (~30-50 s, ~0.7 GB measured class). No production code expected
to change; this test also stays in `test_suite.py`'s UNREGISTERED table
under `_GIR_WORKLIST_PART_REASON` like its siblings — do not register it as
a gate job from this part.
