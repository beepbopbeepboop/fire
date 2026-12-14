# GIR self-host worklist part 2 part 1 part 2 part 2: re-pin the unknown-arity pair's static measurement to HEAD

Split from `GIR_selfhost_worklist-part2-part1-part2` (hard). This part is the
parent doc's static half (its Done-when test), re-pinned to the emitted C at
HEAD. It depended on sibling part 1's `full_arg_pairs` mixed-kind
refusal, fixed in `b4c7e0669` (`tagged_mixed_name` counting a copy of a
tagged-mixed name, pinned by `copy_of_list_or_none_beside_list_concat`
in `test_codegen_mixed_kind_local.py`): at filing the whole-file compile
errored in `setUpClass` (measured 2026-12-14: 0 tests run, refusal at
`mojo/backend_gimple/emit_calls.py:13455`); it now gets past
`setUpClass` (2026-12-14, a20n353: 3 tests run, 2 pass, the remaining
`_var_slot` assertion is this part's re-pin job).

## Goal

Make `test_gir_selfhost_worklist_part2_part1_part2.py` pass at HEAD with its
assertions still linked and scoped — i.e. still measuring the
unknown-arity pass-through pair's producer and consumer, not weakened into
an anywhere-match that another arm can satisfy. The test has drifted three
times already (2026-12-11 kinds `'l','i'` -> `'l','l'`; 2026-12-12 fused
keep-None read; 2026-12-13 typed accessors replacing `mojo_word_subscript`);
expect it to need the same treatment again and let it fail loudly.

## Acceptance

- Producer: the pair build (`mojo_list_new()` + `append_str(_st)` +
  `append_word(_sv)`, `lower_call_arg_pairs` at `emit_calls.py:15597`, pair
  arm `out.append((_st, _sv))` at 15679 at replan measure — re-measure, lines
  drift) is linked to its own append: the first `out` append within the
  test's window after the build, asserted exactly, first kind byte `'l'`
  (load-bearing: the consumer reads a kind-`'l'` slot back as the bare list
  pointer). If HEAD's emitted bytes differ, pin the measured bytes and say
  so in the docstring; do not loosen the link.
- Consumer: scoped to the emitted body of
  `_expand_sole_spread_into_fixed_slots` (15906 at replan measure; pair reads
  `arg_pairs[_ai][0]` / `[1]` at 16093-16094), requiring both indices with
  each slot's own accessor (at the 2026-12-13 pin: index 0 via
  `mojo_list_get_str_checked`, index 1 via `mojo_list_get_int_fast`, after
  the fused keep-None load + `mojo_word_untyped_from_keep` + `mojo_box_word`
  + `(MojoList *)` cast). Re-derive the chain from a fresh emitted-C dump at
  HEAD; neither slot's pattern may be satisfiable by the other.
- The `_var_slot = -1` companion pin (the `**dict` binder's integer
  sentinel) stays untouched unless HEAD's emission actually changed it.
- Test docstring updated to the HEAD measurement (producer/consumer loci,
  kind bytes, accessor spellings), replacing the dated spellings it carries.

## Done when

    python3 tools/memslot.py --gb 8 --label part2-part1-part2-part2 -- python3 test_gir_selfhost_worklist_part2_part1_part2.py

3 tests OK (~30-50 s, ~0.7 GB measured class). No production code is expected
to change in this part; if the whole-file compile refuses on a name other
than `full_arg_pairs`, stop and record it in this doc's Status — that is
sibling part 1's shape again, not a reason to skip or weaken this test.
