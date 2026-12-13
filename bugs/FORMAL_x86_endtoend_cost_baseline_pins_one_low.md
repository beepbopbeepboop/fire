# FORMAL x86 endtoend cost baseline: both `chars` pins are one low, so the baseline test is red on a clean tree

Bug found 2026-12-12 while replanning
`bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md`. Not
fixed there (that round is a replan). No existing doc owns this red: the chain docs cite
`test_formal_x86_endtoend_hval_cost_baseline.py` in their Acceptance, but none records the
current one-char drift.

## Goal

Make `test_formal_x86_endtoend_hval_cost_baseline.py` green on the committed text by
setting `PINNED[stem]["chars"]` to the value the test itself measures, with no emitter
change, and decide (owner) whether the test should be registered in `tools/suite.py` so it
cannot rot between hand runs.

## What I ran, what I saw, what I expected

`python3 test_formal_x86_endtoend_hval_cost_baseline.py` on a clean tree at the branch
HEAD → `Ran 2 tests`, `FAILED (failures=2)`:

- `wide_expr`: `chars: pinned 525225, measured 525226`
- `list_literal_index`: `chars: pinned 308161, measured 308162`

Every other pinned field agrees. `_measure` defines `chars` as `len(text)` on the text
`E.emit_terminates(os.path.join(E.HERE, "examples", stem + ".mojo"))` produces, so the
expected pin is `525226` / `308162` on this tree. Both pins are one LOW.

The method-specific form is the same verdict, one test at a time:

    python3 -m unittest test_formal_x86_endtoend_hval_cost_baseline.TestCostBaseline.test_wide_expr
    python3 -m unittest test_formal_x86_endtoend_hval_cost_baseline.TestCostBaseline.test_list_literal_index

## Why it survived, and the history

- The test is **not registered in `tools/suite.py`** (`grep -n hval_cost_baseline
  tools/suite.py` → no match), so no bucket runs it; only workers run it by hand, and the
  last hand run that set these pins was wrong by one.
- `wide_expr`'s pin `525225` came from `554be63ef` ("cut wide_expr's closing rw into
  16-step have blocks"), whose Status entry
  (`bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`, round 5) records
  "488716 -> 525225 chars" and "updated to 525225". The pre-split pin was `488716`, so
  the arithmetic was `+1` short.
- `list_literal_index`'s pin `308161` came through the merge `5c1b4cdce` with the
  shift-count change (`28050468c`); the pre-change pin was `307717`, so that pin is also
  `+1` short of the measured `308162`.
- The same class of drift already happened once in the other direction: `2a40d5dc0`
  ("correct the cost-baseline pins (one char high)") fixed `488717`/`307718` to
  `488716`/`307717`, and the round-3 Status entry in the same hard doc says "the
  one-character origin was not isolated". So both directions are hand-arithmetic errors
  in the pin, not emitter changes; the fix is to read the number from the test, never
  compute it.

## Acceptance

- `PINNED["wide_expr"]["chars"] == 525226` and
  `PINNED["list_literal_index"]["chars"] == 308162` on this tree, and no other pinned
  field or emitter line changes. (Read the values from the failure messages or from
  `test_formal_x86_endtoend_hval_cost_baseline._measure`; do not recompute by hand.)
- `python3 test_formal_x86_endtoend_hval_cost_baseline.py` → 2 tests, OK.
- If `CHAIN_BLOCK` for `wide_expr` changes first (part 2 of the replan above), that
  commit updates `PINNED["wide_expr"]` to the NEW text's measured value and this doc
  then owns only the `list_literal_index` half; re-read the values before landing.
- Registration of the test in `tools/suite.py` is a gate change and the owner's call
  (the test is text-only, about 6 s, no Lean); if it is registered, the one-doc-per-bug
  rule says to note the registration here rather than open a second doc.

## Done when

Test: `test_formal_x86_endtoend_hval_cost_baseline.py`
(text-only emitter measurement, no Lean, about 6 s).
Command: `python3 test_formal_x86_endtoend_hval_cost_baseline.py`

Done means: 2 tests, OK, with only the two `chars` fields changed in the diff.

## Status

- Filed 2026-12-12 by the replan round of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md`.
  Not fixed there.
- State verified 2026-12-12: the two failures above on a clean tree; the pre-split history
  and the earlier one-char-high incident are as quoted. `tools/suite.py` has no
  `hval_cost_baseline` entry.
- Exact next step: set the two `chars` pins to the measured `525226` / `308162`, run the
  Done-when command, commit; raise the registration question with the owner in the same
  report.
