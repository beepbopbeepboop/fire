# FORMAL x86 endtoend: bigbody_proof's peak record is stale (part 4)

Split from `bugs/hard/FORMAL_x86_endtoend_stale_peak_records_other_stems.md`
(hard — no slot: opus).

## Goal

`formal/proof_memory_peaks.json`'s `bigbody_proof` record must be a fresh
harness-measured record of the proof text the current emitter produces. On
HEAD `8c30b0f9d` (2026-12-24) the committed record (ran_at
2026-12-24T05:40:22+00:00, peak 7270 MB, returncode 0, text_sha256
`e331cbeb...`) is stale: the current emitter produces `fe514a57...`, so the
arm64 bridge proof text moved after the record was written (image-affecting
landings, per the parent doc's Status — the text embeds the linked image's
machine code, so a bigbody record is fresh only on the tree it lands on).

Re-measure on the tree you are about to land, with the harness's own command:

    python3 tools/measure_proof_peaks.py bigbody_proof

Run it DIRECTLY, not inside a `tools/memslot.py --gb ...` wrapper: the
harness books its own reservation and wall budget, and an enclosing wrapper
puts memcap on the whole tree at its 20-minute default. Pass the stem
explicitly (a bare invocation writes every record). The harness refuses to
record a stale-on-arrival text (`assert_text_is_still_emitted`) or a
wall-killed run. It prints a `bigbody_proof: registration: ...` line naming
the `PROOF_MEMORY_MB["bigbody_proof"]` entry the measured peak implies; today
the table has `bigbody_proof: 9216` in `formal/lean.py` and `CEILING_MAX_MB`
is 9216 (the 7270 MB clean record derived 9216). Expected cost from the
2026-12-24 record: 234.91 s wall, 7270 MB peak; the earlier 2026-12-13 record
cost 3086 s / 6246 MB, and a cold library can add its build before the proof.
Run it on the same host format the freshness test runs on (the proof text and
fingerprint are host-format-dependent).

## Acceptance

- `formal/proof_memory_peaks.json`'s `bigbody_proof` record is produced by the
  harness (schema passes `measure_proof_peaks.validate_record`: all
  `RECORD_FIELDS`, `mem_limit_mb` 8192, aware-UTC `ran_at`), and its
  `text_sha256` equals the sha256 of the current bridge proof text
  (`measure_proof_peaks._generate("bigbody_proof")`).
- `test_bigbody_ceiling_matches_policy` stays green: if the fresh peak derives
  a ceiling other than the table's 9216 MB, update `PROOF_MEMORY_MB`
  (and, if the peak crosses the fit line, the policy it is checked against)
  in the same commit and say why. If the record is refused, the refusal names
  its Lean error and is the next bug, not a table edit.
- The fix is committed, with the record and any table change together.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label stale-peak-part4 -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh

`test_formal_lean_proof_memory_ceiling.py` (repo root) regenerates the bridge
proof text through `formal.bridge_proof.generate_proof` and compares its
fingerprint against the committed record, then validates the record schema;
it starts no Lean and takes about 0.4 s. It ends `OK` and exits 0; today it
fails with `AssertionError: 'e331cbeb...' != 'fe514a57...'` (the second value
is the current emitter's text at HEAD `8c30b0f9d`; if a later landing moved it
again, the test names the new current value — re-measure on the landing tree).
