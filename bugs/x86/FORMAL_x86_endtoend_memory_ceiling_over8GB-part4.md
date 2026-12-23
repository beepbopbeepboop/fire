SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part2

# FORMAL x86 endtoend memory ceiling over 8GB: re-measure both stems and enter the fits in PROOF_MEMORY_MB

Part 4 of bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB.md (see its SPLIT line).
Depends on parts 2 and 3 (each stem independently: a stem whose part did not
land, or whose peak did not drop, stays out of the table and this part reports
that instead of forcing it in).

## Goal

Close the parent doc's step 2: after the part 2 / part 3 cost reductions,
re-measure each stem's real Lean peak and give every stem that now fits its
per-proof ceiling. The measurement is the heavy step (2231 s / 1587 s wall in
the 2026-11-24 records) and belongs to the integrator's run, not a fast-tier
test; the harness already wraps each `lean` in `tools/memslot.py --gb 8`:

    python3 tools/measure_proof_peaks.py wide_expr
    python3 tools/measure_proof_peaks.py list_literal_index

A stem fits iff its record ELABORATED (`returncode` 0) and
`formal.lean.proof_ceiling_mb(peak)` is not `None`, i.e. measured peak
≤ 6554 MB (ceil_to_512 of peak × 1.25 ≤ `CEILING_MAX_MB` 8192; 6555
already returns `None`) -- with the refused-record override of the
2026-12-11 correction below applying to every stem: a fresh record with
`returncode != 0` backs no entry whatever its peak (the one reading is
`formal.lean.entry_ceiling_mb(rec)`, landed a20n226), so "fits" means an
elaborated record at peak ≤ 6554 MB. For each fitting stem, add
`PROOF_MEMORY_MB[stem] = proof_ceiling_mb(peak)` in `formal/lean.py` and let
the refreshed record in `formal/proof_memory_peaks.json` carry the new peak,
returncode, and wall time. A stem still over 6554 MB stays out of the table —
`test_table_matches_the_measured_peaks` already asserts exactly that — and
this part then reports the remaining gap (measured peak vs 6554) rather than
raising `CEILING_MAX_MB`, which is the machine-wide memslot reservation and
not this bug's to move.

If a stem now elaborates to `PROVED` (or `PROVED` with a counted hole) in the
corpus run, update the `formal-x86-endtoend` `expect=` marker in
`tools/suite.py` in the same commit so its checked count matches the new run;
the marker's anti-rot check fails the gate on a stale count either way.

## Acceptance

`formal/proof_memory_peaks.json` holds fresh records for both stems (this
part's measurement run); every ELABORATED stem with
`entry_ceiling_mb(rec) is not None` (equivalently `proof_ceiling_mb(peak)`
on a `returncode` 0 record) has `PROOF_MEMORY_MB[stem]` equal to that
ceiling, and every stem above 6554 MB, or with a refused record, is absent
from the table with the gap (or refusal) stated in this doc's Status.
The parent doc's Done-when — both stems elaborate to completion and no
generated proof is rejected by the `-M` ceiling — is met for the stems that
entered the table; a stem that did not fit keeps the parent doc open with the
new measured numbers.
## Status — part 1 (wide_expr), re-measured 2026-12-10

Re-measured with the full 9000 s budget under the 8 GB memslot (the earlier
1200 s stop was a tool background cap, not the proof; the run completed in
5642 s): peak 7987 MB, returncode 1 (the proof exceeds the Lean `-M 8192`
heap and does not complete). 7987 > 6554, so wide_expr does NOT fit and is
absent from PROOF_MEMORY_MB. Gap: 7987 - 6554 = 1433 MB over the per-proof
ceiling. The parent stays open. Part 2 (list_literal_index), re-measured 2026-12-10 with the full 9000 s
budget under the 8 GB memslot (completed in 4718 s): peak 5018 MB,
returncode 1 (not PROVED under -M 8192). 5018 <= 6554, so list_literal_index
FITS and PROOF_MEMORY_MB["list_literal_index"] = 6656 is set (this corrects
the parent doc's stale estimate of 6963 MB / 8704 MB ceiling). The rc=1 is
not a -M 8192 RSS rejection (5018 < 8192); if it is an elaboration gap it is
separate from this memory bug. The expect count is NOT increased: the doc
updates it only when a stem elaborates to PROVED, and this stem exits 1 under
-M 8192 (the new -M 6656 ceiling is lower, so a corpus run would need
confirming before any expect change).

Part 4 is complete: both stems measured (wide_expr 7987 gap; list_literal_index
5018 fits). The parent stays open: wide_expr did not fit and both stems exit 1
(not PROVED under -M 8192), so the parent's Done-when (elaborate to
completion) is not met.

Correction (2026-12-10, part1 doc round 6): the wide_expr figure above
measured the PRE-split text. Its run started 2026-12-10T10:23:11Z (`ran_at`
11:57:13Z minus `wall_s` 5641.98), before either Decision B split commit
(253aeeff2 10:42:13Z, 554be63ef 11:45:33Z), and the measuring tree
(110db3d1a) carries no `CHAIN_BLOCK` — so the split text has never been
measured and 7987 MB says nothing about it. `ran_at` could not catch this:
it is stamped when the record is WRITTEN, not when the text is generated.
The harness now records the text's `text_sha256` and
`test_wide_expr_record_is_fresh` compares it against the current emission
(red until the re-measurement is committed); details in
`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`'s Status.
The "does NOT fit" conclusion holds for the text measured; the current text
needs its own measurement before part 1 can close.

Correction (2026-12-11, part-2 round): the `PROOF_MEMORY_MB["list_literal_index"]
= 6656` entry recorded above was REMOVED by the part-2 decision -- a refused
record cannot back a ceiling (its peak is how far Lean got before it died, not
what the proof costs), and the fresh 2026-12-11 measurement of the stem is
refused too (heartbeat timeout at step 89 of 98, peak 4813 MB, filed as
`bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`). The stem
now falls back to `LEAN_MEMORY_MB`; the fit question ("5018 <= 6554") is moot
while every record of the stem is refused. See that doc's Status.

## Status — 2026-12-13, a20n229: prerequisites (a)(b) landed; both stems still blocked on integrator measurements (planning)

Branch `work/a20n229-formal-x86-endtoend-memory-cei` (base `4d524a8d6`,
equal to master at round start). PLANNING round, `CONTROL-STATUS:
PARTIAL`: no code, record, table or marker change landed this round, no
memclass re-classed, no record hand-written, and no Lean measurement
started -- both fresh measurements are the integrator's alone runs. The
Goal/Acceptance fit rule in this doc is qualified this round to the
elaborated-only reading (above); the earlier readings in this Status
(7987 MB gap on the pre-split text, 5018 MB fits / 6656 entry, "Part 4 is
complete") are superseded by the corrections above and by what follows.

- Ancestor check against this base: LANDED on master -- the umbrella
  a20n203 reconciliation (`7af3f6cf1`, in `6f57a5122`), the Decision B
  split (`253aeeff2`), the shared-simp hoist (`e9c9f0b47`), the harness
  text fingerprint (`b3b57e5f4`), the `bigbody_proof` entry, prerequisite
  (a) a20n226 (`b6c731d79`/`c0420eb41`: `formal.lean.entry_ceiling_mb`
  is the one record->entry reading and `registration_line` routes
  through it), and prerequisite (b) a20n228 (`0caa3bc10`/`4d524a8d6`:
  `proof_memory_mb_for_stem` is the one table lookup and the corpus
  resolves each case's ceiling through it). NOT ancestors, adapted here
  not cherry-picked: `c05b6ee9b` (the prior planning round of this doc;
  its "`entry_ceiling_mb` does not exist on master" and outer-wrap
  sequence are superseded by (a)/(b) having landed), `cd50c5232`,
  `f0a8dc7be`, `fa1ffbddd`, `6cb88fc19`.
- Current state re-measured under `tools/memslot.py --gb 8`, text probes
  only, no Lean run started: `wide_expr` text 408831 chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk`, 1736 `all_goals sorry`; `list_literal_index` text
  308162 chars, sha256
  `eaf44d641f45cc0c7cf6604aacb9a216e4df0add4d1801d6e82abbbb54c319e4`,
  928 `all_goals sorry` -- both identical to the a20n203/a20n225/
  a20n226/a20n228 probes. Committed records are both stale and both
  refused: `wide_expr` 7987 MB, returncode 1, no `text_sha256`
  (pre-split, pre-hoist); `list_literal_index` 4813 MB, returncode 1,
  heartbeat timeout at step 89 of 98, sha256 `410241d0...`, no longer
  the current text's fingerprint. `entry_ceiling_mb` is `None` for
  both, so neither stem belongs in `PROOF_MEMORY_MB` today (the table
  is the grandfathered `wide_recv` 8192 and `bigbody_proof` 8192) and
  both fall back to `LEAN_MEMORY_MB` -- correct, because no elaborated
  fresh record backs an entry for either.
- Named test verdicts (2026-12-13, under `--gb 8`):
  `python3 test_formal_lean_proof_memory_ceiling.py` -- 26 ran,
  7 failures, the identical set to the a20n226/a20n228 census:
  `test_wide_expr_record_is_fresh` and
  `test_wide_expr_ceiling_matches_policy` (missing `text_sha256`),
  `test_list_literal_index_record_is_fresh` (fingerprint mismatch),
  `test_wide_recv_record_is_fresh` and `test_bigbody_record_is_fresh`
  (sibling stems, not this doc), and
  `test_over8gb_root_both_stems_elaborate_and_fit` on both stems at the
  same freshness gates. Cost-baseline pins
  (`test_formal_x86_endtoend_hval_cost_baseline.py`): 2/2 OK.
  `python3 tools/suite.py --list` exits 0 and prints
  `formal-x86-endtoend` unchanged (`mem=module`, EXPECTED-FAIL,
  "3 of 68"): no stem elaborates to PROVED, so no marker edit is made
  or guessed here -- the count reconciliation is the part3-part3
  sibling's, taken only off a post-entry corpus verdict. A `ps` walk
  at check time showed no measurement in flight.

Integrator sequence, in order (alone on the box, never both stems in one
batch; supersedes the outer-wrap wording in earlier rounds):

1. Freeze the emitter and confirm both text sha256s above still hold;
   if either differs, stop and re-probe.
2. `wide_expr`, harness-direct (bare invocation books its own 8 GB
   reservation, inner 149-minute cap around `lean -M 8192`, 9000 s wall
   budget): `python3 tools/measure_proof_peaks.py wide_expr`. Do not
   use an outer `--minutes 150` wrap; if fleet accounting requires a
   wrap, use >= 160. Commit only the harness-written record.
3. `list_literal_index`: do not re-measure before the heartbeat fix in
   `bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`
   lands (its experiment -- a raised-`maxHeartbeats` copy run under
   `--gb 8` -- decides raise-vs-split, and its Done-when is a
   returncode-0 record). After that fix lands and the emitter is final,
   the same harness-direct alone run for this stem.
4. Rerun the named test under `--gb 8` and take exactly one row per
   stem via `entry_ceiling_mb(rec)`: FIT (returncode 0, ceiling not
   `None`) -- enter `PROOF_MEMORY_MB[stem]` at that ceiling in
   `formal/lean.py`, update the policy comment, never raise
   `CEILING_MAX_MB`; for `list_literal_index` rework
   `test_refused_record_keeps_list_literal_index_out_of_the_table` in
   the same commit (it fails by design on a returncode-0 record). GAP
   (returncode 0, ceiling `None`, peak > 6554 MB) -- no entry; record
   `peak - 6554` MB and the % still needed, with the next reduction
   owned by the stem's own part doc, one variable at a time, then
   re-measure alone. REFUSED (returncode != 0) -- no entry whatever
   the peak; record returncode/`error`/peak and quote no gap
   percentage. A freshness red (missing or mismatched `text_sha256`)
   takes no verdict at all. A post-entry corpus verdict, not
   arithmetic, then decides any `formal-x86-endtoend` expect= change
   (part3-part3 sibling).
5. Memclasses move only via `--apply-peaks` from a PASSED run of at
   least 2 s; never re-class from a per-proof or refused peak.

This doc closes only when BOTH stems hold fresh harness records from
final-emitter trees AND both entry decisions are taken (fit entries
present; gap/refused absences pinned), i.e. the named test is green for
both stems; the other stems' freshness reds are their own lines. The
parent doc's Done-when (both stems elaborate to completion) remains its
own condition. NOT DONE: both measurements, any `PROOF_MEMORY_MB` or
marker change. Doc stays open. No compiled-path files touched this
round (documentation only), so no stdlib compile is owed.
- CONTROL-STATUS: PARTIAL

## Status — 2026-12-14, a20n329 round 2: both stems still blocked on integrator measurements; heartbeat lane 87a3cff1a still unlanded (planning)

Branch `work/a20n329-formal-x86-endtoend-memory-cei` (base
`6675a7444`, an ancestor of `master` at `2a30150fe` when checked; the
locus files for this doc are identical between base and master tip, so
the readings below hold at the master tip checked). PLANNING round,
`CONTROL-STATUS: PARTIAL`: no code, record, table, marker or memclass
change landed this round, no record hand-written, and no Lean
measurement started -- both fresh measurements remain the integrator's
alone runs under load (84.0 of 96.0 GB in use at check time).

- Ancestor check vs master, re-run this round: prerequisites (a)
  `b6c731d79`/`c0420eb41` and (b) `0caa3bc10`/`4d524a8d6`, plus
  `7af3f6cf1`, `253aeeff2`, `e9c9f0b47` and `b3b57e5f4`, are ancestors
  of master (and of this branch's base). The heartbeat lane
  `87a3cff1a` is an ancestor of neither master nor this base; the only
  branch containing it is `work/a20au-formal-x86-endtoend-li`, and the
  tree carries no `HEARTBEAT_BUDGETS` table or raised-budget line from
  it. That commit's own message records its prescribed raised-budget
  copy experiment as inconclusive (wrapper wall timeout rc 124 after
  14517.5 s under load, peak-before-kill 3.9 GB, no heartbeat or memory
  error printed), with the alone returncode-0 record still owed -- so
  landing that lane is necessary for the list stem but not sufficient
  for an entry, which still needs a fresh elaborated record.
- Text and record probes under `tools/memslot.py --gb 8`, identical to
  the a20n229 readings (emitter frozen for these stems since): the
  wide stem's text is 408831 chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk`, 1736 `all_goals sorry`; the list stem's text is
  308162 chars, sha256
  `eaf44d641f45cc0c7cf6604aacb9a216e4df0add4d1801d6e82abbbb54c319e4`,
  928 `all_goals sorry` (the pre-heartbeat text, confirming that lane
  has not landed in-tree). Committed records are unchanged and both
  refused: wide 7987 MB returncode 1 with no `text_sha256`; list
  4813 MB returncode 1 (heartbeat timeout at step 89 of 98) with
  `text_sha256` `410241d0...`, no longer the current text.
  `formal.lean.entry_ceiling_mb` is `None` for both records, so
  neither stem belongs in `PROOF_MEMORY_MB` today (the table remains
  the grandfathered `wide_recv` 8192 and `bigbody_proof` 8192; both
  stems fall back to `LEAN_MEMORY_MB` 6144) -- correct, because no
  elaborated fresh record backs an entry for either.
- Named test verdicts (2026-12-14, under `--gb 8`):
  `test_formal_lean_proof_memory_ceiling.py` -- 26 ran, 7 failures,
  the identical set to a20n229 (`test_wide_expr_record_is_fresh`,
  `test_wide_expr_ceiling_matches_policy`,
  `test_list_literal_index_record_is_fresh`,
  `test_wide_recv_record_is_fresh`, `test_bigbody_record_is_fresh`,
  and `test_over8gb_root_both_stems_elaborate_and_fit` on both stems).
  Cost-baseline pins
  (`test_formal_x86_endtoend_hval_cost_baseline.py`): 2/2 OK.
  `python3 tools/suite.py --list` exits 0 and prints
  `formal-x86-endtoend` unchanged (peak 6.10 GB measured, class
  `module` 24 GB at 3.9x, 0 jobs over-provisioned, EXPECTED-FAIL with
  the checked `3 of 68` count): no stem elaborates to PROVED, so no
  marker edit is made or guessed here. Targeted memclass checks in
  `test_suite.py` (the full `suite-self-test` job is DISABLED in the
  registry and was not run wholesale): 30 passed, 0 failed across
  `test_every_compiler_job_is_capped`,
  `test_a_job_class_covers_its_measured_peak`,
  `test_over_provisioned_classes_are_reported_not_silently_kept` and
  `test_every_job_over_the_debt_line_says_why`. A process walk at
  check time showed no measurement in flight, and
  `tools/dangling_doc_refs.py --ratchet` exits 0 (no file gained a
  citation).

The a20n229 five-step integrator sequence stands unchanged, with one
gate now explicit in front of it: (0) the heartbeat lane `87a3cff1a`
lands on master (or is superseded by an owner decision recorded in
its own lane) -- its landing changes the list stem's text, so both
text sha256s above must be re-probed afterwards and differ at least
for the list stem, while the wide stem is claimed byte-identical
there and must still be re-confirmed; (1) freeze the emitter and
confirm the re-probed sha256s; (2) the wide stem harness-direct alone
run (`python3 tools/measure_proof_peaks.py wide_expr`, no outer time
wrap, or >= 160 minutes if fleet accounting requires one), committing
only the harness-written record; (3) the list stem, only after step
0, the same harness-direct alone run; (4) exactly one row per stem
via `entry_ceiling_mb(rec)` -- FIT enters `PROOF_MEMORY_MB` at that
ceiling (never raising `CEILING_MAX_MB`), GAP/REFUSED stays out with
the reason recorded here, and any expect-count change is taken only
from a post-entry corpus verdict; (5) memclasses move only via
`--apply-peaks` from a PASSED run of at least 2 s, never from a
per-proof or refused peak.

This doc closes only when both stems hold fresh harness records from
final-emitter trees AND both entry decisions are taken, i.e. the
named ceiling test is green for both stems. NOT DONE: the heartbeat
landing, both measurements, and any `PROOF_MEMORY_MB`, marker,
memclass or record change. Doc stays open. No compiled-path files
touched this round (documentation only), so no stdlib compile is
owed.
- CONTROL-STATUS: PARTIAL

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py` (existing; pure Python, loads
`formal/proof_memory_peaks.json` and asserts the table matches it — no Lean run)
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

- 2026-12-19 update: the heartbeat chain-priced budget landed (see
  `bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`
  Status).  On this Linux ELF host both stems' emitted texts moved:
  `wide_expr` 405806 chars sha256 `54dc9c2d...16081ea`, budget
  1200000000; `list_literal_index` 306165 chars sha256
  `34ab8aa7...5042c12`, budget 180000000.  The 2026-12-14 text probes
  quoted in the Status sections above (408831/308162 on macOS Mach-O)
  are superseded; both fresh harness measurements remain the integrator
  alone step, so the doc stays open with no record/table/marker change.

- 2026-12-20 update: the post-heartbeat `wide_recv` sibling run on this
  Linux ELF host was ended by the harness's default wall limit after
  8940.8 s (rc 124, RSS ~5.7 GiB, no record written) without a heartbeat
  or memory refusal.  The harness default (150-minute driver budget,
  149-minute inner memcap limit) is therefore not established as enough
  for any post-heartbeat stem.  `tools/measure_proof_peaks.py` now takes
  `--wall-minutes <driver budget>` (default 150 unchanged; inner limit
  one minute less), pinned by `test_measure_proof_peaks.py` (31 OK).
  The two alone measurements, their FIT/GAP/REFUSED decisions and any
  post-entry corpus verdict/marker edit remain owed; doc stays open.
