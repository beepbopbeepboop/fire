# FORMAL bridge lane: bigbody_proof's fresh peak exceeds the per-proof ceiling policy -- the table and the policy disagree

## What was seen (master, 2026-12-24)

- `python3 test_formal_lean_proof_memory_ceiling.py` under `tools/memslot.py --gb 8`:
  27 tests, 13 failures. Three are this bug: `test_bigbody_ceiling_matches_policy`,
  `test_table_matches_the_measured_peaks`, `test_resolver_reads_the_table`.
- `formal/proof_memory_peaks.json` `bigbody_proof`: `returncode` 0, `mem_limit_mb` 8192,
  `peak_rss_mb` 7270, `ran_at` 2026-12-24T05:40:22Z (fresh; text `e331cbeb...`).
- `formal/lean.py` `PROOF_MEMORY_MB["bigbody_proof"] = 8192` (its comment still cites the
  2026-12-13 record, peak 6246).
- Policy: `proof_ceiling_mb(7270)` = `ceil_to_512(7270 * 1.25)` = 9216 > `CEILING_MAX_MB`
  8192, so it returns `None`. The fit line is 6554 MB (`proof_ceiling_mb(6554) == 8192`,
  `(6555) is None`). The peak is 716 MB over the fit line.

So the table backs a stem whose fresh record the policy says must back no entry. The
inconsistency came from a record-only update (the re-measure) that did not move the
table, and no suite job runs `test_formal_lean_proof_memory_ceiling.py`.

## Why not just remove the entry

Removing the 8192 entry (tried on a rescue branch, `work/fix-rescue-formal-x86-endtoend-memory-ceiling-over8gb-part-2`,
archived at `refs/archive/work/fix-rescue-formal-x86-endtoend-memory-ceiling-over8gb-part-2`)
makes `bigbody_proof.lean` resolve to `LEAN_MEMORY_MB` 6144. The measured peak is 7270, and the
removed entry's own comment records the breach: the retained proof environment of the 1.14 MB
bridge proof crosses 6144 MB during the continuation chain, so later declarations report
excessive memory. That turns a config whose record rc=0 at -M 8192 into one known to breach. The
bridge typecheck sweep (`TestBridgeTypechecks` in `test_formal_eval_eq_mojo_bridge.py`) reaches it,
and no suite job runs that sweep. Whether the current text breaches at 6144 is unmeasured.

## Next step (a decision, not a code change)

Pick one, then make the table, the policy and the tests agree:

- (a) Cost-reduce the bridge proof so a fresh peak is <= 6554 MB; then the policy's entry (8192)
  is consistent again. Needs the proof-size work; measure with `tools/measure_proof_peaks.py bigbody_proof`
  (alone, under memslot).
- (b) Raise `CEILING_MAX_MB` to 9216. A machine-wide reservation change (`tools/memslot.py`
  budget is 96 GB, so the arithmetic fits, but every ceiling policy test moves with it); an owner
  decision.
- (c) Keep an explicit per-stem override that exempts `bigbody_proof` from the `None` rule, with a
  written reason and a test pinning it. Weakest: it is the special case the policy exists to stop.

Before any of these: measure `bigbody_proof` at `-M 6144` on the current text, so the choice
rests on a number rather than on the old comment's description.

Related gap: `test_formal_lean_proof_memory_ceiling.py` is registered in no suite job, which is
how the table went stale unseen.
