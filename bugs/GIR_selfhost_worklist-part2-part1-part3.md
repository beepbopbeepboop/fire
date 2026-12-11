# GIR self-host worklist part 2 part 1 part 3: make the unknown-arity pair and its consumer agree on one representation

Split from `GIR_selfhost_worklist-part2-part1` (hard). Once part 2's measurement names the word that
`mojo_word_subscript` rejects, the producer at `mojo/backend_gimple/emit_calls.py:13197`
(`out.append((_st, _sv))`) and the consumer at source lines 13359-13360 must read and write the
pair the same way. This part makes that fix.

## Goal

Make `add3(*args)` with `args` a list variable of unknown arity compile and run under the
self-hosted compiler with CPython's stdout and exit code. The fix belongs where the pair is built
or read, in `lower_call_args` and `_expand_sole_spread_into_fixed_slots`. It is not a `funcs/28`
special case.

## Decision this part must make first (from part 2's Status)

Part 2 records which word the binary rejects and its runtime kind. Choose one:

- If the rejected word is the pair itself: the consumer reads the pair through the wrong accessor.
  Fix the read to use the accessor the producer's kind implies.
- If the rejected word is a list that HOLDS the pair (an extra level of wrapping): the producer
  wraps the pair where the consumer does not expect it. Remove the extra wrap at 13197, keeping the
  single pass-through pair.
- If the rejected word is some other value: a slot in `arg_pairs` was written by another arm.
  Stop, and file a bug doc for that arm (part2-part2, part2-part3 or part2-part4), not a fix here.

Do not add a second pair representation beside the existing one. If a typed carry is needed, reuse
`_tuple_elem_value`'s accessor choice.

## Acceptance

- The program above (`def add3(a, b, c): return a + 10 * b + 100 * c`, `args = [1, 2, 3]`,
  `print(add3(*args))`, which CPython prints as `321`) prints CPython's output and exits 0 under the
  self-hosted binary, measured by
  `tools/selfhost_probe.py probe` (integrator job; not run by this part's test).
- `fire.py run` on the arm's program and on `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`
  still prints CPython's output (guarded by part 1's test).

## Done when

New test `test_gir_selfhost_worklist_part2_part1_part3.py` (added by this part). It runs
`gimple_codegen.compile_to_gimple` on `mojo/backend_gimple/emit_calls.py` with `do_imports=False`
and asserts the producer's append at the unknown-arity arm and the consumer's read of element `i`
use the same representation, as recorded in part 2's test. It FAILS on the pre-fix shape.

    python3 tools/memslot.py --gb 8 --label part2-part1-part3 -- python3 test_gir_selfhost_worklist_part2_part1_part3.py

The binary-level acceptance is the integrator's and is listed in the round's NOT DONE, not run by
this test.

## Notes

- This part depends on part 2's Status entry. Do not start it until that entry names the rejected
  word and its kind.
- Pool class: easy, if part 2's reading is one of the first two cases above. The third case is a
  different arm and is filed, not fixed.
