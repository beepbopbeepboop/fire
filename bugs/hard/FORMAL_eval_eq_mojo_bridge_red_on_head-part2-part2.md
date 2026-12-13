SPLIT: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part1, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3

# FORMAL: `bigbody_proof` has no measured peak or ceiling entry; record and register it (part 2 of 3)

Part of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2.md`
(step 4's remainder after rounds 11-15 landed the walk). Depends on part 1
(the frame-carry shrink changes the generated text, so a peak measured before
it is stale).

## Goal

Give `bigbody_proof` a measured peak and the ceiling the policy computes from
it, so the proof is checked at its correct `-M` instead of the corpus default
`LEAN_MEMORY_MB = 6144` firing (round 13: a ceiling firing is classified as
"the checker ran out", not a verdict; measured peak 6.1 GB). Today
`formal/proof_memory_peaks.json` holds only the three x86-64 stems and
`formal.lean.PROOF_MEMORY_MB` has no `bigbody_proof` entry, so
`proof_memory_mb("bigbody_proof.lean")` silently resolves to 6144.

## Acceptance

- `formal/proof_memory_peaks.json` gains a `bigbody_proof` record with the
  same fields as the existing records (`stem`, `peak_rss_mb`, `wall_s`,
  `lean_version`, `mem_limit_mb`, `ran_at`, `returncode`), `mem_limit_mb`
  8192, and `ran_at` after part 1's landing commit.
- If `proof_ceiling_mb(peak)` is not `None`,
  `PROOF_MEMORY_MB["bigbody_proof"]` equals it. If it is `None` (peer policy
  in `formal/lean.py`: needed ceiling over `CEILING_MAX_MB` 8192), the stem
  stays out of the table and this doc's Status records that outcome with the
  peak — mirroring the existing over-ceiling stems.
- Measurement path: generate `bigbody_proof.lean` through the bridge lane
  (`test_formal_eval_eq_mojo_bridge.py::_generate`, i.e.
  `formal.build.compile_formal(prove=True, check=False)`), run `lean` with
  an explicit `-M 8192` under `python3 tools/memslot.py --gb 8`, and take the
  peak from the wrapper's memcap line, extending
  `tools/measure_proof_peaks.py` for this stem or an equivalent harness with
  the same record semantics (a wall-killed run records nothing).
- This part fixes ceiling configuration only. Whether `bigbody` then passes
  Lean with 0 sorries is the integrator's `formal_sweep` verdict and is not
  claimed here.

## Done when

New method `TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_registered_and_fresh`
in `test_formal_lean_proof_memory_ceiling.py` (added in this part, mirroring
`test_wide_expr_record_is_fresh`). Run:

    python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_registered_and_fresh

Pure Python, no Lean process (the file monkeypatches `run_lean`); seconds.
It asserts the `bigbody_proof` record exists, is fresh relative to part 1's
commit, and that the table entry (or policy-mandated absence) matches
`proof_ceiling_mb(peak)`. Red today (no record), green after.

## Notes

- Round 13 measured the walked `bigbody` at 6.1 GB peak with `cont_6`..
  `cont_2` elaborating clean and the 6144 ceiling firing at `cont_1` + the
  theorem; part 1's shrink may move the peak, so re-measure after it lands.
- If the 8 GB memslot kills the measurement run before a peak line prints,
  finish PARTIAL naming the integrator suite job that must measure it; do not
  record a peak the wrapper did not print.
