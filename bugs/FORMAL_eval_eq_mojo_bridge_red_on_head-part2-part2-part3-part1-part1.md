# FORMAL: measure the `bigbody_proof` peak and commit its record to `formal/proof_memory_peaks.json`

Part 1 of 1 of the replan of
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1.md`
(see its SPLIT line). The original doc's remaining work is exactly one job —
the measurement and its record commit — so the replan files it as one part.
The overlapping measurement doc (same job, from the part2-part2-part2 replan
chain; `bugs/hard/` since the 2026-12-12 reorganisation) was DELETED by this
landing's commit per the one-doc-per-job rule: everything still true in it is
carried here, and the hard-chain duplicates it named are in the
record-commit deletion list under Steps.

## Goal

`formal/proof_memory_peaks.json` has no `bigbody_proof` entry (it holds
`list_literal_index`, `wide_expr`, `wide_recv` only), so nothing can register
a ceiling for `bigbody_proof` yet and
`proof_memory_mb("bigbody_proof.lean")` silently resolves to the corpus
default 6144 — a ceiling firing there is misread as "the checker ran out",
not a verdict (round 13). This part produces the record by running the
measurement harness, never by hand, and commits it together with the
`PROOF_MEMORY_MB` outcome its `registration:` line names.

The frame-carry prerequisites that blocked the original doc are ALL LANDED
(verified 2026-12-12 on this tree, generation only):

- the frame-carry split's own SPLIT line
  (`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`)
  records all three of its parts landed: the walk planning (part 1,
  `c42edd88e`), the cont arm carries citing their `{S}_arm<k>_frame` lemmas
  (part 2, 2026-12-12), and the uncited `{S}_mem_frame` emission removed
  (part 3, 2026-12-11);
- `formal/arm64_proof_gen.py` contains no `simp (disch := omega)
  [UInt64.toNat_sub` inline frame-step simp; `_ret_and_terminal` cites the
  chain blocks' `{S}_win_frame` lemmas (`_gen_win_frame`), and
  `_emit_cont_arm`'s carry cites the `{S}_arm<k>_frame` lemmas
  (`_gen_arm_frame_lemma` / `_emit_arm_frames`);
- `python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset`: 26 tests,
  OK (generation only, ~2 s, 0.2 GB), including
  `test_no_mem_frame_is_emitted_uncited`,
  `test_every_cont_arm_declares_an_arm_frame_lemma` and the `{S}_win_frame`
  pins.

The original doc's STOP-and-report rule is therefore moot: nothing in this
family is pending that changes the generated text. Regenerate at measurement
time anyway — the freshness test is the guard against any later emitter
change.

## Acceptance

- `formal/proof_memory_peaks.json` gains a `bigbody_proof` record with every
  field `validate_record` requires: `stem`, `returncode`, `peak_rss_mb`,
  `wall_s`, `lean_version`, `mem_limit_mb` (8192), `ran_at`, `text_sha256`,
  `error`.
- The record's `text_sha256` equals the sha256 the current emitter produces
  (`tools/measure_proof_peaks.py::text_sha256` over
  `formal/bridge_proof.py::generate_proof` output), so a later emitter change
  makes the record visibly stale. Regenerate at measurement time; do not
  reuse any fingerprint or byte count from older notes.
- The peak comes only from the wrapper's printed peak line. A run ended on
  the wall limit, or one with no peak line, records NOTHING (the harness
  already refuses both: `measured_peak_mb`). Never hand-write a record.
- The registration outcome the harness's printed `registration:` line names
  is applied IN THE SAME COMMIT as the record: if it names an entry (record
  `returncode` 0 and `proof_ceiling_mb(peak)` not `None`),
  `PROOF_MEMORY_MB["bigbody_proof"]` equals that ceiling in `formal/lean.py`
  beside the existing stems, with the policy constants (`proof_ceiling_mb`,
  `CEILING_MARGIN`, `CEILING_MAX_MB`, `ceil_to_512`) unchanged; if the
  ceiling is `None`, or the record is refused (`returncode` != 0, which
  `_pinning_records` exempts), the stem stays out and `formal/lean.py` is
  untouched. `test_table_matches_the_measured_peaks` checks every
  returncode-0 record against the table the moment it lands, so the record
  and its entry cannot be split across commits. Do not choose a value by
  hand.
- Whether `bigbody` passes Lean with 0 sorries is NOT claimed here; that is
  the integrator's `formal_sweep` verdict.

## Steps

For whoever holds the run (the integrator or a heavy lane a light worker
must not run it — see Measurement):

1. Confirm the prerequisites above are still landed on the tree you measure
   on (grep `formal/arm64_proof_gen.py` for the inline simp;
   `TestBridgeSimpset` green). If a later change re-inlined a carry, STOP
   and report it; do not measure.
2. Run the measurement ALONE, under the memory wrapper, with nothing else in
   flight on the lane.
3. Record the printed `registration:` line in this doc's Status. Do not
   hand-edit a peak the wrapper did not print.
4. Commit `formal/proof_memory_peaks.json` together with the registration
   outcome (Acceptance above) and the doc deletions below.
5. In that commit, `git rm` the docs the commit completes, per the
   one-doc-per-job rule and each doc's own Steps: this part; the SPLIT'd
   original `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1.md`;
   the sibling registration doc
   `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`
   (its decision is applied here, per its own Steps); the overlapping
   measurement docs
   `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md`
   and
   `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md`
   (same measurement job; the duplicate was resolved at this landing). Before deleting a parent doc (`...part2-part2-part3.md`,
   `...part2-part2.md`), check its own Status for work this commit does not
   complete — do not delete a doc that still carries open work; say in
   Status what you left and why.
6. Run `python3 tools/dangling_doc_refs.py --ratchet` and fix every
   citation it names, and regenerate the index with
   `python3 tools/formal_doc_index.py --write` (deleting docs makes
   `bugs/OPEN_WORK.md` stale until it runs), in the same commit.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_bigbody_record_is_fresh`
(pure Python plus the emitter text regeneration the freshness helper already
does; no Lean run; seconds). Command:

    python3 -m unittest test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh

Use the method-specific command, not the whole file: the whole file is also
red on unrelated stems (`test_wide_expr_record_is_fresh` is red for a
pre-existing reason — the `wide_expr` record predates `text_sha256`; it
belongs to `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`,
not here). Red today with exactly the documented reason — "'bigbody_proof'
not found ...: formal/proof_memory_peaks.json has no bigbody_proof record"
(verified 2026-12-12) — not a stale-fingerprint failure. Green once the
record is committed with a fresh fingerprint. Secondary, must stay green:
`test_bigbody_freshness_accepts_a_record_of_the_current_text`, and once the
record lands, `test_table_matches_the_measured_peaks` (it checks the new
record against the table from the moment it lands — hence the same-commit
rule above).

## Measurement (heavy, integrator only)

    python3 tools/memslot.py --gb 8 --label bigbody-measure -- python3 tools/measure_proof_peaks.py bigbody_proof

One Lean elaboration. Its dry run (verified 2026-12-12) prints the argv
under `memslot --gb 8 --minutes 149 --label measure-bigbody_proof`,
`lean -j 4 -M 8192 -T 200000 <generated bigbody_proof.lean>`; the harness
wall budget is `MEASURE_WALL_S` 9000 s and sibling stems took 26-37 minutes
each; `bigbody` is larger. A light worker must NOT run it: if the controller
has not allowed a heavy run, finish `CONTROL-STATUS: PARTIAL` with this
command named under NOT DONE for the integrator. If the run is wall-killed,
the harness records nothing: re-run, and record nothing by hand either. A
memcap MEMORY breach IS a measurement and records its peak.

## Notes

- Round 13 measured the walked `bigbody` at 6.1 GB, before the frame-carry
  shrink. Only the peak measured here counts. The registration boundary is
  pinned by `test_bigbody_registration_boundary`: peak 6554 MB -> entry
  8192; peak 6555 MB -> `None`, stem stays out; an 8 GB breach (8192 MB)
  also stays out.
- This part does not claim `bigbody` passes, and does not change the policy
  in `formal/lean.py` beyond the entry the `registration:` line names.
- The original doc's 2026-12-11 coordination flag (two live lanes requesting
  the same measurement with different prerequisite readings) is resolved by
  the facts: both frame-carry prerequisites landed, so both readings agree
  the measurement precondition holds. The dedup half of the flag is carried
  by this SPLIT: this part is the measurement lane, the overlapping
  duplicate is resolved at this landing, and the hard-chain duplicates are
  deleted in the record commit (Steps 5-6).

## Status

- Filed 2026-12-12 by the replan of
  `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1.md`.
  Not started.
- State verified at filing (generation only, memslot 8 GB, peak 0.2 GB):
  `TestBridgeSimpset` 26/26 OK; the Done-when test red with exactly "no
  bigbody_proof record"; `test_bigbody_freshness_accepts_a_record_of_the_current_text`
  green; dry-run argv as above; current generated text snapshot 1 142 691
  bytes / 15 078 lines, `text_sha256`
  `46cb279a44e8edbff07123b497824da6572b3ae2c135faaa6440385ac57a1ae8`
  (informational only — regenerate at measurement time).
- The overlapping measurement doc in the part2-part2-part2 chain was
  `git rm`'d by the landing commit (one-doc-per-job rule; everything still
  true in it is carried by this doc), and the sibling SPLIT lines now name
  this part.
- Landed on master 2026-12-12 by the LAND task for this replan branch
  (ADAPT, not a verbatim merge): the branch was 5 commits ahead of the
  merge base `a7eb7126b` and conflicted only in the generated
  `bugs/OPEN_WORK.md`, which was regenerated on master rather than merged
  (master was 18 commits past the base at this landing).
  Re-verified at landing on master `1ed69e2dc` (generation only, memslot
  8 GB, peak 0.2 GB): `TestBridgeSimpset` 26/26 OK; the Done-when test
  still red with exactly "no bigbody_proof record";
  `test_bigbody_freshness_accepts_a_record_of_the_current_text` green;
  dry-run argv unchanged. Current generated text snapshot: 1 142 691
  bytes / 15 078 lines, `text_sha256`
  `fae35bb509c657011435aa0c7cd39f95c6b3b6989a880fdae4f31eca0e37a4c1`
  (the same fingerprint the branch recorded — informational only,
  regenerate at measurement time). One correction vs the original filing:
  master moved the sibling registration doc from `bugs/mid/` to
  `bugs/hard/` (commit `57d6a01a5`), and Steps 5 above names the hard path;
  the overlapping measurement doc was moved the same way (`2db751c57`) and
  is deleted by this landing. The measurement itself remains NOT done: it
  is the integrator's heavy run under Measurement above.
- 2026-12-12, LAND of the rescue branch
  `work/fix-rescue-formal-eval-eq-mojo-bridge-red-on-head-part2-part`
  (ADAPT; its LAND doc is deleted by that commit): the branch's code/test
  commits `38ddc48dc` and `22db35661` are landed — `measure()` now refuses
  a record whose proof text the emitter changed under the run
  (`assert_text_is_still_emitted`, regenerated after the run),
  `validate_record` rejects a non-ISO-8601 `ran_at`, and
  `test_bigbody_record_is_fresh` checks the committed record's shape as
  well as its fingerprint. Verified under memslot 8 GB:
  `test_measure_proof_peaks.py` 21/21 OK (including the new stale-text and
  no-peak-line pins, both absent/failing on pre-change master);
  `test_bigbody_record_is_fresh` still RED with exactly "no bigbody_proof
  record" and `test_bigbody_freshness_accepts_a_record_of_the_current_text`
  green. The branch's other two commits are dropped as obsolete against
  master: its doc-only audit (`5262c8e23`) targeted the duplicate doc
  deleted by `1705c0e68` and recorded a since-superseded fingerprint, and
  its `DOCREFS_gir_listvar_...` filing (`15f7b4565`) describes a file and
  citation no longer on master (`dangling_doc_refs.py --ratchet` exits 0).
  The measurement itself remains NOT done: it is the integrator's heavy
  run under Measurement above.
