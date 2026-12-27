# FORMAL x86 endtoend: wide_recv's peak record is stale (part 2)

Split from the FORMAL_x86_endtoend_stale_peak_records_other_stems family (the
hard parent doc was deleted with its bigbody_proof re-measure fix; hard — no
slot: opus).

## Goal

`formal/proof_memory_peaks.json`'s `wide_recv` record must be a fresh
harness-measured record of the proof text the current emitter produces. On
HEAD `8c30b0f9d` (2026-12-24) the committed record (ran_at
2026-12-24T06:48:32+00:00, peak 2867 MB, text_sha256 `aaba1308...`) is stale:
the current emitter produces `dca94c1f...`, so `_generate("wide_recv")`'s
text moved after the record was written (arm64 image-affecting codegen
landings, per the parent doc's Status).

Re-measure on the tree you are about to land, with the harness's own command:

    python3 tools/measure_proof_peaks.py wide_recv

Run it DIRECTLY, not inside a `tools/memslot.py --gb ...` wrapper: the
harness books its own reservation and wall budget, and an enclosing wrapper
puts memcap on the whole tree at its 20-minute default. Pass the stem
explicitly (a bare invocation writes every record). The harness refuses to
record a stale-on-arrival text (`assert_text_is_still_emitted`) or a
wall-killed run. It prints a `wide_recv: registration: ...` line naming the
`PROOF_MEMORY_MB["wide_recv"]` entry the measured peak implies; today the
table has `wide_recv: 6144` in `formal/lean.py` (the 2867 MB record derived
6144). Expected cost from the 2026-12-24 record: ~2.9 GB peak; run it on the
same host format the freshness test runs on (the proof text and fingerprint
are host-format-dependent).

## Acceptance

- `formal/proof_memory_peaks.json`'s `wide_recv` record is produced by the
  harness (schema passes `measure_proof_peaks.validate_record`: all
  `RECORD_FIELDS`, `mem_limit_mb` 8192, aware-UTC `ran_at`), and its
  `text_sha256` equals the sha256 of `_generate("wide_recv")`'s current text.
- `test_wide_recv_ceiling_matches_policy` passes: if the fresh record
  elaborates (`returncode` 0) at a peak deriving a ceiling other than 6144 MB,
  update `PROOF_MEMORY_MB["wide_recv"]` in the same commit and say why; if it
  is refused, the test's grandfathered branch pins the existing 8192 entry
  and the refusal is the next bug, not a table edit.
- The fix is committed, with the record and any table change together.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label stale-peak-part2 -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_wide_recv_record_is_fresh

`test_formal_lean_proof_memory_ceiling.py` (repo root) regenerates the proof
text through clang and compares its fingerprint against the committed record;
it starts no Lean and takes about 0.4 s. It ends `OK` and exits 0; today it
fails with `AssertionError: 'aaba1308...' != 'dca94c1f...'` (the second value
is the current emitter's text at HEAD `8c30b0f9d`; if a later landing moved it
again, the test names the new current value — re-measure on the landing tree).
