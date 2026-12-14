# FORMAL x86 endtoend memory ceiling: halve wide_expr's CHAIN_BLOCK when the hoist has landed and the fresh peak still misses

Part 2 of `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md`
(see its SPLIT line). This is the next cost reduction of that doc's gap branch, promoted
from "file a doc for the tunable" to the work itself so the chain does not spend a round
filing one. It runs ONLY if the hoist has landed AND a fresh post-hoist `wide_expr` peak
still does not fit. Part 1 of this SPLIT owns the verdict and the gap record; if the hoist
has not landed, part 1 names it as the next reduction and this part is inapplicable.

Parents and siblings, NOT repeated here:
`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2-part1.md` (the
verdict, the gap record and the decision tree),
the shared-simp hoist part of the parent bug (landed 2026-12-12 as
`SIMP_HOIST` in `formal/x86_64_endtoend_test.py`; doc deleted with the fix),
`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1.md` (the
fresh measurement, an integrator run), and
`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1-part1.md`
(the fit entry, inapplicable when this part runs).

## Goal

Cut `wide_expr`'s closing `rw` into smaller `have` runs, ONE variable at a time:
`CHAIN_BLOCK = {"wide_expr": 16}` (`formal/x86_64_endtoend_test.py:4078`) to 8, and only
if the integrator's fresh peak of the 8-block text still misses 6554 MB, 8 to 4. Smaller
runs release each run's simp proof terms sooner, so the peak should drop; the peak is the
only accepted signal, and the integrator re-measures it between rounds.

This is the tunable the parent chain's round 5 named. It composes with the split already
in place (`_emit_leaf_rw` emits `have hblk<m>` at `CHAIN_BLOCK`) and with the hoist; it
must not revert either, and it must not change `list_literal_index` or any other stem.

## Acceptance

- Precondition, checked first, in this order:
  1. The hoist has landed: its Status says so and
     `formal/x86_64_endtoend_test.py` emits the hoisted shared-simp `have` per path.
     NOT landed: make no change, record a dated Status entry here naming the hoist as
     the next reduction, file nothing new, and close this part inapplicable.
  2. A fresh record exists for the CURRENT text (the freshness half of
     `test_wide_expr_ceiling_matches_policy` passes: `text_sha256` matches the current
     emitter; the helper is `_check_record_fresh`) and its peak is > 6554 MB
     (`proof_ceiling_mb(peak) is None`). Freshness red after the hoist landed: finish
     `CONTROL-STATUS: PARTIAL`, name the one measurement run (same command as the
     measurement doc) under NOT DONE, and do not pick a block size off a stale peak.
- Change exactly one variable per committed round: `CHAIN_BLOCK["wide_expr"]` 16 -> 8.
  The 8 -> 4 round happens only after the integrator's fresh 8-block record shows the
  peak still above 6554 MB; if that round's record fits, stop there and close this part.
  If even the 4-block record misses, record the measured peak and gap in Status and file
  exactly one new doc naming the next reduction — do not halve below 4 on a guess.
- Extend `BLOCKS = (2, 16)` in `test_formal_x86_endtoend_split_chain.py` to include the
  new block size, so the new shape is elaborated in Lean; before this part the size is
  not in `BLOCKS` and is therefore unproven.
- Update `PINNED["wide_expr"]` in `test_formal_x86_endtoend_hval_cost_baseline.py` in the
  same commit to the counts the NEW text produces — every count the change moves and
  nothing else. Do not guess: the method-specific baseline test's failure message states
  each measured value. The pin was red for `wide_expr` on an unrelated one-char
  drift (`chars` pinned 525225, measured 525226; corrected 2026-12-12 to the
  measured value, `list_literal_index` likewise 308161 -> 308162), so this part's
  commit must still make `TestCostBaseline.test_wide_expr` pass against the new
  text, and update the `list_literal_index` pin only if the new text moves it.
- The emitted file's `all_goals sorry` count (the counted holes) does not change: read it
  from the text before and after with
  `python3 -c "import sys; sys.path.insert(0, '.'); import formal.x86_64_endtoend_test as E; print(E.emit_terminates('formal/examples/wide_expr.mojo').count('all_goals sorry'))"`
  and record both counts in the commit message and Status.
- No `PROOF_MEMORY_MB` entry, no `CEILING_MAX_MB` change, and no edit of
  `formal/proof_memory_peaks.json`. The record becomes stale the moment the text
  changes; the integrator re-measures it (same command as the measurement doc) before the
  next block size is chosen.
- Quote in Status: old/new `chars`, the `all_goals sorry` pair, the new `CHAIN_BLOCK`
  value, the split-chain result, and (when the integrator's fresh record lands) its
  `peak_rss_mb`.

## Done when

Test: `test_formal_x86_endtoend_split_chain.py` — Lean elaboration of the split chain at
every block size in `BLOCKS` (now including 8, or 4 on the follow-up round) on `ifonly`;
about 1.7 GB peak, a few minutes.
Command: `python3 tools/memslot.py --gb 8 --label split-chain -- python3 test_formal_x86_endtoend_split_chain.py`

Done means: the command exits 0 with the new block size exercised by it (a size missing
from `BLOCKS` is not proven), AND
`python3 -m unittest test_formal_x86_endtoend_hval_cost_baseline.TestCostBaseline.test_wide_expr`
passes with the `PINNED["wide_expr"]` update in the same commit, AND the `all_goals sorry`
pair above is equal. The `<= 6554 MB` confirmation of the new text is the integrator's
re-measurement (heavy, alone under memslot) and is named under NOT DONE, not claimed here.

## Status

- Filed 2026-12-12 by the replan of
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md`.
  Inapplicable today: the hoist has not landed (its Status says "Not started. Gated on
  part 1's measured peak exceeding 6554 MB", and
  `formal/x86_64_endtoend_test.py` still carries only
  `CHAIN_BLOCK = {"wide_expr": 16}` with the comment that the split's peak is unmeasured),
  so part 1 names the hoist as the next reduction and files nothing new.
- State verified 2026-12-12: `BLOCKS = (2, 16)`;
  `PINNED["wide_expr"]["chars"]` is 525225 while the emitted text measures 525226
  (`python3 -m unittest test_formal_x86_endtoend_hval_cost_baseline.TestCostBaseline.test_wide_expr`
  → 1 test, FAIL, that one diff), which is the separate pin doc above, not this part's
  work.
- Correction 2026-12-12: that one-char pin drift is fixed — both `chars` pins now
  carry the values `_measure` reads from the emitted text (525226 / 308162) and
  `test_formal_x86_endtoend_hval_cost_baseline.py` passes (2 tests, OK); the
  separate pin doc is deleted with its fix.
- Exact next step: once the hoist has landed and the integrator's fresh post-hoist peak
  is still > 6554 MB, change 16 -> 8 exactly as above (one commit: constant, `BLOCKS`
  entry, `PINNED`, sorry pair), then hand the re-measurement to the integrator. If the
  hoist's own landing already fits, close this part inapplicable with a dated entry and
  do not halve the block.
