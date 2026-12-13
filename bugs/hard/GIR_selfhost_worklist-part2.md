SPLIT: GIR_selfhost_worklist-part2-part1, GIR_selfhost_worklist-part2-part2, GIR_selfhost_worklist-part2-part3, GIR_selfhost_worklist-part2-part4

# GIR self-host worklist part 2: funcs/28 "object is not subscriptable" in lower_call_args

Split from `GIR_selfhost_worklist` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`. The `arg_pairs: list` annotation already landed and did not clear it.

## Goal

Make `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` compile and run under the
self-hosted compiler with CPython's stdout and exit code, by fixing the one-pair path of
`lower_call_args` that the worklist names as the next suspect.

## Acceptance

- The self-hosted binary, run on `funcs/28_star_double_star_unpack.py`, exits 0 with CPython's output.
- The message `object is not subscriptable` no longer appears in the run.
- The doc records which value was being subscripted and why it was not a list (measured, not guessed).

## Done when

New test `test_gir_selfhost_worklist_part2.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`
against the binary built into `SELFHOST_OUT` and asserts verdict OK. It fails, and does not skip,
when `SELFHOST_OUT` is unset. Run under `tools/memcap.py --limit-gb 8`.

## Notes

- Start at `lower_call_args`, the one-pair path (a single `*args` or `**kwargs` argument pair).
  Print the type of the pair element when the subscript fails.
- Part 1 of this worklist does not cover this; part 7 covers the bare-statement keyword-packing
  case in `funcs/26`, which is a different site. Keep the fix scoped to `lower_call_args`.
