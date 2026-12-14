SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part2 (landed 2026-12-12: shared-simp hoist as SIMP_HOIST; doc deleted with the fix), FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3

# FORMAL x86 endtoend memory ceiling: re-measure wide_expr and enter it in PROOF_MEMORY_MB if it fits

Part 1 of bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4.md (see its SPLIT line).
Independent of part 2 (the other stem).

## Goal

Re-measure the real Lean peak of the `wide_expr` stem after the parent doc's
cost reductions (parts 1-3 of FORMAL_x86_endtoend_memory_ceiling_over8GB have
landed), and either enter it in the per-proof ceiling table or record the gap.

Last measured 2026-11-24: peak 7987 MB, returncode 1, wall 2231 s, recorded in
`formal/proof_memory_peaks.json`. That record predates the cost reductions, so
it is stale.

Fits iff `formal.lean.proof_ceiling_mb(peak)` is not `None`, i.e. peak <= 6554 MB.
At 7987 MB it does not fit today, so the cost reduction must bring the peak down
by at least 18% (7987 -> 6554) for the stem to enter the table.

## Acceptance

- `formal/proof_memory_peaks.json` has a fresh `wide_expr` record from this
  measurement: `peak_rss_mb`, `returncode`, `wall_s`, `ran_at` updated, produced by
  `python3 tools/measure_proof_peaks.py wide_expr` (the harness wraps `lean` in
  `tools/memslot.py --gb 8`).
- If `proof_ceiling_mb(peak)` is not `None`: `PROOF_MEMORY_MB["wide_expr"]` in
  `formal/lean.py` equals that ceiling, and if the corpus run now elaborates to
  `PROVED` (or `PROVED` with a counted hole), the `formal-x86-endtoend` `expect=`
  count in `tools/suite.py` is updated in the same commit.
- If the peak is above 6554 MB: `wide_expr` stays absent from `PROOF_MEMORY_MB`,
  and this doc's Status records the measured peak and the remaining gap
  (`peak - 6554` MB, and the % reduction still needed). Do NOT raise
  `CEILING_MAX_MB`.
- The measurement is a heavy step (about 37 minutes wall, 8 GB). It must run
  alone, under the memslot wrapper, not in a parallel batch with the other stem.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py` (pure Python, no Lean run).
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

The existing `test_table_matches_the_measured_peaks` already passes on the stale
record, so it does not prove this part. Add one assertion to that file,
`test_wide_expr_record_is_fresh`: the JSON has a `wide_expr` record whose
`ran_at` is later than the commit that landed the parent doc's part 2/3 cost
reduction (find it with `git log --oneline -- formal/x86_64_endtoend_test.py`,
and use that commit's author date). The test then passes only after this
measurement is committed.

## Status

- Filed 2026-12-09 by the replan of FORMAL_x86_endtoend_memory_ceiling_over8GB-part4.
  Stale baseline: peak 7987 MB (2026-11-24), needs a >= 18% cut to fit.
- 2026-12-10 (this round): re-measured. `python3 tools/measure_proof_peaks.py
  wide_expr` (lean under `memslot.py --gb 8`, `-M 8192`) recorded peak
  7987 MB, returncode 1, wall 2619.86 s, `ran_at` 2026-12-10T05:44:06+00:00
  in `formal/proof_memory_peaks.json`. The peak is unchanged at memcap's
  0.1 GB reporting resolution (the 2026-11-24 record was also 7.8 GB ->
  7987 MB): parts 2/3 did not move `wide_expr`'s peak. It does not fit:
  `proof_ceiling_mb(7987)` is `None` (needed ceiling 10240 MB > 8192 MB),
  so `wide_expr` stays absent from `PROOF_MEMORY_MB` and `CEILING_MAX_MB`
  is not raised. Remaining gap: 7987 - 6554 = 1433 MB over the fit line,
  i.e. a further 17.9% peak reduction is needed before this stem can
  enter the table. The `formal-x86-endtoend` `expect=` marker is
  unchanged: returncode is still 1, so the corpus case still fails and
  its checked count still matches; no corpus run was made this round.
  `test_wide_expr_record_is_fresh` (in
  `test_formal_lean_proof_memory_ceiling.py`) now passes; it failed on
  the stale record. Harness fix landed first (1bc7a2178): `job_argv` now
  passes `--minutes 150` to memslot, without which memcap's default
  20-minute wall would have killed this run at 1200 s and recorded the
  peak as reached at the kill.
- 2026-12-10 (planning round, no peak re-measure): the generated-text
  composition of `wide_expr` was read straight from
  `formal.x86_64_endtoend_test.emit_terminates` (text only, no Lean):
  488716 chars, 7476 lines. By line kind: `x86_exec_go_exit_step` lines
  182350 chars (892 lines, 37% of text); `try` 87802 (1736 lines);
  `all_goals` 49458 (1891); `exact` 46030 (179); `rc` 30610 (1231 lines,
  the byte-list `def`); `have hstep` 15270 (178); `obtain` 11761 (178);
  `rw` 11075 (344); `have hmem` 7950 (155); `have hs` 5029 (178). The
  only `have hval` is 5, `by_decide` 914, `native_decide` 1874.
  The proof is 11 `rw [x86_exec_go_exit_step …]` chains (one per path), each
  step of the form `x86_exec_go_exit_step (by decide) (by simp [hsK,
  UInt64.ofNat, hcA, …, hdec4, x86_eff_addr, x86_flags_add, …, x86_set_reg])
  hK`. The `simp` set is the SAME ~25-name list repeated at every step of
  a path (10 distinct `hc*` branch facts, `hdec4`, 4-8 `x86_*` defs), only
  the `hsK` state equation changes. Each `simp` call elaborates its own
  rewrite proof term, and the whole chain is one term, so the 178-step
  chain holds 178 simp proofs live at once. The `try`/`all_goals sorry`
  pairs (1736 `all_goals sorry`, the counted holes the corpus records) are
  the side-goal fallbacks of each `hstep`'s `by` blocks; they are not
  changed by anything below and must stay counted.
  Plan for the cost reduction (not yet executed; the peak is the only
  signal, so each option needs one heavy `measure_proof_peaks.py wide_expr`
  run by the integrator to be accepted):
  1. Decision A: hoist the shared simp set. Emit one `have` per path,
     `hsimp<p> : <the shared names as a simp-lemma list>` (or a
     `simp only [...]` `macro`/`attribute` closure), and make each step
     `by simp [hsK, hsimp<p>]`. Text effect: `x86_exec_go_exit_step` lines
     drop from ~285 chars to ~70 each (about 165 KB of the 488 KB text).
     Peak effect: unmeasured. Hypothesis: small, because the repeated text
     is not the repeated proof work.
  2. Decision B: split the 178-step `rw` chain into per-block `have`s
     (e.g. one `have` per 16 steps, each closing its block's `rw`), so the
     simp proof terms of one block are released before the next. This is
     the change most likely to move the PEAK rather than the text, and the
     one the 18% target actually needs if A alone is short.
  3. Implementation files: `formal/x86_64_endtoend_test.py` (`emit_terminates`
     at the `rw [x86_exec_go_exit_step` emitter, around `emit_terminates`'s
     `emit_value_facts`/chain code, ~line 3985-4260); the pin in
     `test_formal_x86_endtoend_hval_cost_baseline.py`'s `PINNED["wide_expr"]`
     must be updated in the same commit (chars, and a new count for the
     shared-hoist lines). Do not change `all_goals sorry` counts.
  4. Tests that prove it: (a) `test_formal_x86_endtoend_hval_cost_baseline.py`
     with updated pins (text-only, fast); (b) the measured peak via
     `python3 tools/measure_proof_peaks.py wide_expr` run by the integrator
     under memslot, which must give <= 6554 MB (`proof_ceiling_mb` not None)
     to enter `PROOF_MEMORY_MB`; if it does, `test_formal_lean_proof_memory_ceiling.py`
     and the `formal-x86-endtoend` count in `tools/suite.py` move together.
  Recommendation: land option 1 and option 2 as separate commits, each with
  its own text pin update, and run the heavy measurement once after both
  (the peak is the only accepted signal, so measuring each alone costs two
  ~40-minute runs). Do not re-measure the current text expecting a
  different peak.
- 2026-12-10 (round 3, refinement of the plan; no emitter change landed).
  - Pin drift fixed: `test_formal_x86_endtoend_hval_cost_baseline.py` was red
    on master too (`wide_expr` pinned 488717 measured 488716; `list_literal_index`
    pinned 307718 measured 307717), so both pins were one character high
    at landing (c8dc72f59). Corrected to the measured values. The one-character
    origin was not isolated; no emitter change is involved since 12-08.
  - The lemma the Decision B split must respect (`lib/X86.lean`, ~3589):
    `x86_exec_go_exit_step : 0 < fuel -> st.rip ≠ exit -> x86_step st code =
    some st' -> x86_exec_go_exit st code exit fuel = x86_exec_go_exit st' code
    exit (fuel - 1)`. The fuel is not a variable at the leaf: after j rewrites
    it is the nested literal `100000 - 1 - … - 1`, and each `(by decide)` closes
    its `0 < …`. So a block `have hblkK : x86_exec_go_exit s_a code exit F_a =
    x86_exec_go_exit s_b code exit F_b := by rw [rules_a..b]` must spell F_a/F_b
    as those nested literals (or as `100000 - a`, closed by the `rfl` that
    `rw` tries). The state names `s_a`, `s_b` exist at every step (the walk's
    `nxt = s%d`), but the leaf's `rules` list (`walk`'s `rules` argument, a list
    of strings) carries no state names today, so the split needs the walk to
    record `(rule, state_after)` pairs. Not yet done.
  - Why no emitter change landed this round: the only acceptance signal is the
    peak, and this round has no way to check that a split elaborates. A
    rewrite of a 178-step chain into `have` blocks is not checked by any quick
    test here (`formal-x86-endtoend` runs the whole corpus, and no small
    program produces a >16-step path). Landing it unchecked would put unverified
    Lean text on master. The next round must first land a small Lean check
    that elaborates a split chain (block size forced to 2 on a short program)
    under `memslot --gb 8`, then the block split at `wide_expr`, then the
    integrator's one heavy `measure_proof_peaks.py wide_expr` run.
  - The doc is not deleted. The fit line is still 6554 MB and the record is
    7987 MB, so the bug is open.
- 2026-12-10 (round 4, Decision B infrastructure landed; `wide_expr` NOT yet
  split, peak NOT re-measured). Landed in `formal/x86_64_endtoend_test.py`:
  - `_Rule(str)`: each walk step rule now records the two state names it runs
    between (`before`, `after`). The state is NOT recoverable from the
    step index: the walk's `k` is the global instruction index, not the path
    depth (on `ifonly` the path has 25 rules at a leaf whose `k` is 29), so
    `rules[j]` cannot be assumed to read `s_j`. Text-identical everywhere.
  - `_emit_leaf_rw(emit, steps, tail, exit_addr, block)`: both leaf closers
    (halt leaf, exit `node.addr`; step leaf, exit `0`) go through it.
    `block=None` emits the old single `rw` byte for byte (checked: `ifonly`,
    `condassign`, `both`, `multi_export` identical to HEAD).
    `block=B` emits `have hblk<m> : x86_exec_go_exit <before> rc <E> (100000 - 1
    … ) = x86_exec_go_exit <after> rc <E> (…) := by rw [...]` per run of B
    steps, then `rw [hblk0, …, tail]`. The fuel literal must be parenthesised:
    unparenthesised `x86_exec_go_exit s rc E 100000 - 1` parses as
    `(x86_exec_go_exit …) - 1` (HSub on `Option X86State`, the first failure
    seen).
  - `emit_terminates(path, chain_block=None)`.
  - Lean check (`test_formal_x86_endtoend_split_chain.py`, 3 tests, OK):
    `ifonly` with `chain_block=2` elaborates in `lean` with 0 errors, the same
    as the unsplit text (both under `memslot --gb 8`, peak 1.7 GB). Also
    A standalone two-step `have` block with a literal fuel also elaborates.
    `lib/*.olean` were built in this worktree by
    `formal.lean.ensure_library` (untracked, not committed).
  - Quick tests run: `test_formal_x86_endtoend_split_chain.py`,
    `..._hval_cost_baseline.py`, `..._fork_hval.py`, `..._hmem_named_once.py`,
    `test_formal_lean_proof_memory_ceiling.py`: all pass.
  Still missing, in order: (1) pick the block size for `wide_expr` (B is
  unmeasured; 16 is the doc's suggestion) and pass `chain_block` for it from
  the `wide_expr` emission, in one commit with its `PINNED["wide_expr"]`
  `chars` update (the text grows by the `have` lines); (2) the `wide_expr`
  Lean elaboration of the split text, which is heavy and so belongs to the
  integrator; (3) the heavy peak measurement
  `python3 tools/measure_proof_peaks.py wide_expr` (integrator, alone under
  memslot). Option A (hoisting the shared simp set) is still not done. The doc
  stays open: the peak still says 7987 MB, which does not fit 6554 MB.
- 2026-12-10 (round 5, Decision B landed for `wide_expr`; peak NOT re-measured).
  - `formal/x86_64_endtoend_test.py`: new `CHAIN_BLOCK = {"wide_expr": 16}`.
    `emit_terminates(path, chain_block=None)` now falls back to the stem's entry
    when no block is passed, so the corpus, `measure_proof_peaks.py` and the
    cost pins all emit the same text. Other stems are unchanged
    (`test_default_is_unchanged` still holds for `ifonly`).
  - `wide_expr` text: 488716 -> 525225 chars, 62 `have hblk` runs (the 178-step
    chain in 16-step blocks plus the closing `rw`). `PINNED["wide_expr"]["chars"]`
    updated to 525225; every other pinned count is unchanged.
  - Lean check: `test_formal_x86_endtoend_split_chain.py` now elaborates `ifonly`
    at B=2 AND B=16 (`ifonly`'s 25-step leaf is cut into two runs at 16, the
    size `wide_expr` uses). 3 tests OK under `memslot --gb 8`, peak 1.7 GB.
    Also green: `hmem_named_once`, `fork_hval`, `test_formal_lean_proof_memory_ceiling`.
  - NOT verified: `wide_expr`'s own Lean elaboration of the split text (heavy,
    integrator's), and its peak. `formal/proof_memory_peaks.json` is still the
    7987 MB record from before this split, so it is stale for the new text.
    Next, in order: (1) integrator runs `python3 tools/measure_proof_peaks.py
    wide_expr` alone under memslot; (2) if it still exceeds 6554 MB, option A
    (hoist the shared simp set) is next, and the block size (16) is a tunable
    in `CHAIN_BLOCK`; (3) if the peak fits, enter `PROOF_MEMORY_MB` and update
    the `formal-x86-endtoend` count per the Acceptance section above.
  - The doc stays open.
- 2026-12-10 (round 6, the record is now fingerprinted; `wide_expr` still
  NOT measured on the split text — the named quick test is RED by design
  until the re-measurement lands).
  - The timeline this round established, because every earlier round
    inherited a wrong premise: the `wide_expr` record in
    `formal/proof_memory_peaks.json` (peak 7987 MB, `ran_at`
    2026-12-10T11:57:13Z, wall 5641.98 s, commit 110db3d1a) measured the
    PRE-split text, not the split text. Its run started at 10:23:11Z
    (`ran_at` minus `wall_s`), before either Decision B commit (253aeeff2
    10:42:13Z, 554be63ef 11:45:33Z), and the measuring tree (110db3d1a)
    carries no `CHAIN_BLOCK`/`chain_block`/`_emit_leaf_rw` at all. So the
    split text has never been measured; the 7987 MB figure says nothing
    about it, and the parent doc's "Status — part 1, re-measured 2026-12-10"
    entry is corrected in place with the same finding.
  - Why `test_wide_expr_record_is_fresh` did not catch it: `ran_at` is
    stamped when the record is WRITTEN, and the proof text is generated when
    the run STARTS. A run that began before a text change and finished after
    it records a stale peak that passes any `ran_at` check — exactly this
    run (started 10:23:11Z, written 11:57:13Z, threshold c8dc72f59
    2026-12-09). The test was green on it.
  - Landed (b3b57e5f4 + this commit): `tools/measure_proof_peaks.py` records
    `text_sha256` — the sha256 of the exact proof text written to the file
    Lean read (written `encoding="utf-8"`; the text carries `⟨⟩`, `·`, `∃`) —
    required and format-checked by `validate_record`;
    `test_measure_proof_peaks.py` pins the field (fixture, bad-record cases,
    the sha256 contract). `test_wide_expr_record_is_fresh` now compares the
    record's fingerprint against the sha256 of the text the CURRENT emitter
    produces for `wide_expr`, regenerated through the harness's own
    `_generate` (clang, no Lean), and
    `test_freshness_accepts_a_record_of_the_current_text` proves the check
    accepts a record that carries the current text's fingerprint.
  - The named quick test is RED on the current record BY DESIGN: the record
    carries no fingerprint (it predates the field), so the doc's "Done when"
    ("the test then passes only after this measurement is committed") is not
    met — and the test now says so, with the re-measure command in its
    failure message, instead of passing on a stale record. It goes green when
    the measurement below is committed. Verified: the file runs 9 tests, 8
    pass; the one failure is the stale-record detection, and the synthetic
    fresh-record test passes in the same run.
  - Still missing, in order: (1) the integrator runs
    `python3 tools/measure_proof_peaks.py wide_expr` alone under memslot
    (the pre-split text measured 5642 s wall at 8 GB; the split text is
    larger, budget ~2 h) — the new record carries the split text's
    fingerprint and the named test goes green with it; (2) if the peak still
    exceeds the fit line (6554 MB), option A (hoist the shared simp set) or
    a smaller `CHAIN_BLOCK` is next, per the Acceptance section; (3) if it
    fits, enter `PROOF_MEMORY_MB` and update the `formal-x86-endtoend` count.
  - The doc stays open.
