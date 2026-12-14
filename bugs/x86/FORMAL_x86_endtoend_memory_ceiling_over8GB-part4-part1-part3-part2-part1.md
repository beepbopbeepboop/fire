# FORMAL x86 endtoend memory ceiling: record the wide_expr gap from the fresh peak and name the next reduction (gap branch)

Part 1 of `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md`
(see its SPLIT line). This is the verdict-and-record half of that doc's gap branch: it
consumes the fresh measurement and produces the recorded gap plus the next-reduction
decision. Part 2 of this SPLIT owns the `CHAIN_BLOCK` reduction, taken only when the hoist
has landed and a fresh peak still misses. Parents, dependencies and siblings, NOT repeated
here:

- the fresh measurement (an integrator Lean run, already filed):
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1.md`;
- the fit branch (the `PROOF_MEMORY_MB` entry), owned by
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1-part1.md`;
- the hoist (the next reduction when it lands; landed 2026-12-12 as
  `SIMP_HOIST` in `formal/x86_64_endtoend_test.py` — one `have hsimp<p>`
  bundle per path in `_emit_leaf_rw` — its doc deleted with the fix):
- the original hard doc whose `## Status` must carry the same record:
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`.

## Goal

Take the fit/gap verdict from the FRESH `wide_expr` record, and when the peak does not
fit, record the exact gap where the next worker will find it and name the next reduction
exactly once. No code change, no Lean run.

Fits iff `formal.lean.proof_ceiling_mb(peak_rss_mb)` is not `None` (`formal/lean.py`),
i.e. peak <= 6554 MB at `CEILING_MARGIN = 1.25` / `CEILING_MAX_MB = 8192`. The peak must
come from a record whose `text_sha256` equals the sha256 of the text the CURRENT emitter
produces: a stale record decides nothing, however recent its `ran_at`.

## Acceptance

- Precondition, checked first: run the Done-when command. It is RED today at
  `_check_record_fresh` (`wide_expr`'s record has no `text_sha256`; peak 7987 MB, `ran_at`
  2026-12-10T11:57:13Z, the pre-split text). RED means NOT-READY:
  - Record a dated Status entry here stating the record's committed `peak_rss_mb`/`ran_at`
    for identification only (no verdict may be quoted from them).
  - Touch nothing in `formal/lean.py` (`PROOF_MEMORY_MB`, `CEILING_MAX_MB`) and do not
    hand-edit `formal/proof_memory_peaks.json`.
  - Finish `CONTROL-STATUS: PARTIAL`, naming the measurement doc above and its command
    under NOT DONE. The run is the integrator's (about 2 h, 8 GB, alone under memslot); a
    light worker must not start it.
- GAP branch (command green and `proof_ceiling_mb(peak)` is `None`):
  - Add no entry to `PROOF_MEMORY_MB` and do not raise `CEILING_MAX_MB`. This commit's
    diff contains no `formal/lean.py` hunk; the policy test's absence half proves the
    state (`wide_expr` absent, `proof_memory_mb("wide_expr.lean") == LEAN_MEMORY_MB`).
  - Compute the three recorded numbers with one command, never by hand, so the doc and
    the record cannot drift:
    `python3 -c "import json; from formal import lean as L; r = json.load(open('formal/proof_memory_peaks.json'))['wide_expr']; p = r['peak_rss_mb']; print('peak=%d over=%d pct=%.1f ceiling=%r' % (p, p - 6554, (p - 6554) / p * 100, L.proof_ceiling_mb(p)))"`
    Record the printed `peak`, `over` (`peak - 6554` MB) and `pct` (one decimal: the %
    reduction still needed) in this doc's Status AND in the original hard doc's
    `## Status`. The stale 7987 MB figure (1433 MB / 17.9%) must not be recorded: it
    measured the pre-split text.
  - Next reduction, exactly once (the parent doc's decision tree, part 2 of this SPLIT is
    already on disk for the last case):
    1. Hoist NOT landed (its Status does not say landed, and
       `formal/x86_64_endtoend_test.py` still emits no shared-simp `have` per path):
       name the hoist doc above as the next reduction in both Status entries and file
       nothing new — do NOT duplicate it under `bugs/`.
    2. Hoist landed but no fresh post-hoist record exists yet: the measurement is the
       next step; name its command in both Status entries and file nothing new.
    3. Hoist landed and the fresh post-hoist peak is still above 6554 MB: part 2 of this
       SPLIT owns the `CHAIN_BLOCK` reduction; say so in both Status entries. Do not
       file another doc for it.
- FIT branch (command green and `proof_ceiling_mb(peak)` is not `None`): make no change
  and add no policy test. Record a dated Status entry here and in the original hard doc
  with the fresh peak and derived ceiling, and that the fit branch is owned by the fit
  part above; close this part inapplicable. Do not delete the original hard doc or its
  SPLIT line.
- In every branch: do not touch `formal/x86_64_endtoend_test.py` (part 2) and do not run
  `tools/measure_proof_peaks.py` here.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_ceiling_matches_policy`
(pure Python plus the emitter text regeneration the freshness helper does; no Lean run;
about a second on a stale record, a few seconds on a fresh one).
Command: `python3 -m unittest test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy`

Use the method-specific command, not the whole file: the whole file is also red on
unrelated stems (`bigbody_proof`), which must not mask this part.

Done means: the command is green with the gap recorded (peak, `peak - 6554`, one-decimal
%) in both Status entries and the next reduction named exactly once, or (fit) green on
the entry half with the inapplicable entry recorded and no code change. A red freshness
check is NOT-READY, not done, and no verdict may be quoted from a stale peak.

## Status

- Filed 2026-12-12 by the replan of
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md`.
  Not started. Gated on the fresh measurement above.
- State verified 2026-12-12 (`python3 -m unittest
  test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy
  test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_record_is_fresh`):
  2 tests, both FAIL at `_check_record_fresh` — `'text_sha256' not found` in the
  `wide_expr` record (peak 7987 MB, `ran_at` 2026-12-10T11:57:13+00:00, wall 5641.98 s,
  returncode 1), in 0.001 s. So the classification is NOT-READY: no branch can be taken
  and nothing from the 7987 MB peak may be recorded.
- Next reduction as of the same state: the hoist (the parent bug's
  shared-simp part, since landed 2026-12-12 with its doc deleted) then said
  "Not started. Gated on part 1's measured peak exceeding 6554 MB", and
  `formal/x86_64_endtoend_test.py`'s `CHAIN_BLOCK = {"wide_expr": 16}` still carries the
  comment that the split's peak is unmeasured. So if the fresh peak misses, decision-tree
  step 1 applies: the hoist is the next reduction, filed nothing new.
- Exact next step: the integrator runs the measurement doc's command alone and commits
  the record; rerun the Done-when command; then take exactly one branch above (on GAP,
  use the one-command arithmetic and record in both docs).
