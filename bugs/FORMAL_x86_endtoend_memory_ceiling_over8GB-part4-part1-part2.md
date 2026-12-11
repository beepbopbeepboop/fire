# FORMAL x86 endtoend memory ceiling: hoist the shared simp set out of the wide_expr hblk chain

Part 2 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`
(see its SPLIT line). Runs ONLY if part 1's measured peak of the split text
is still above 6554 MB. If part 1 fits, close this part with a commit that
says so and file nothing.

## Goal

Option A from the parent doc's plan. In `formal/x86_64_endtoend_test.py`'s
`emit_terminates`, the 11 `rw [x86_exec_go_exit_step …]` path chains repeat a
~25-name `simp` list at every step (10 distinct `hc*` branch facts, `hdec4`,
4-8 `x86_*` defs); only the `hsK` state equation changes. Emit one `have` per
path holding the shared names, and make each step's simp call reference it, so
each step's simp proof terms are smaller and the text shrinks by ~165 KB of
the 525 KB text.

Note the split from part 1 is already in place: `_emit_leaf_rw` emits
`have hblk<m>` blocks at `CHAIN_BLOCK`. The hoist must compose with that, not
replace it.

## Acceptance

- The emitted `wide_expr` text is smaller; `PINNED["wide_expr"]["chars"]` in
  `test_formal_x86_endtoend_hval_cost_baseline.py` is updated in the same commit
  to the new measured value. Every other pinned count is unchanged, and
  `all_goals sorry` counts do NOT change (they are the counted holes).
- The shared-name list is emitted once per path, and each step's `simp` call
  uses it. The hoisted form must elaborate; the Lean check below is the proof.
- Do not raise `CEILING_MAX_MB`, and do not touch `PROOF_MEMORY_MB` (part 3).
- Text-only lines drop by ~165 KB; the peak effect is unmeasured here. The
  peak is measured in part 3 (heavy, alone under memslot).

## Done when

Test: `test_formal_x86_endtoend_split_chain.py` (Lean elaboration of the split
chain at `chain_block=2` and `chain_block=16` on `ifonly`, under
`python3 tools/memslot.py --gb 8`, about 1.7 GB peak).
Command: `python3 tools/memslot.py --gb 8 --label split-chain -- python3 test_formal_x86_endtoend_split_chain.py`

The hoisted text must still elaborate with 0 errors in that test. Also run
`python3 test_formal_x86_endtoend_hval_cost_baseline.py` (text-only, fast) so the
pin change is checked, but the named Done-when test is the split-chain test.

## Status

- Filed 2026-12-10 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`.
  Not started. Gated on part 1's measured peak exceeding 6554 MB.
- 2026-12-10 (worker round, gate check; no emitter change landed). Gate
  checked against `formal/proof_memory_peaks.json`: the `wide_expr` record is
  still the pre-split measurement (peak 7987 MB, `ran_at` 2026-12-10T11:57:13Z,
  no `text_sha256`). So part 1's peak for the split text is unmeasured and
  this part's gate ("runs only if the measured split-text peak > 6554 MB") is
  unresolved. Option A is NOT applied: it would change the 525225-char text
  that part 1's pending integrator measurement must read, invalidating that
  ~2 h run. `test_formal_x86_endtoend_hval_cost_baseline.py` passes (2/2) on
  the current text. Next: once part 1's record carries `text_sha256` and the
  peak is known, if it exceeds 6554 MB, implement option A (shared simp set
  hoisted per path, `PINNED["wide_expr"]["chars"]` updated, verified by
  `test_formal_x86_endtoend_split_chain.py` under memslot --gb 8).
