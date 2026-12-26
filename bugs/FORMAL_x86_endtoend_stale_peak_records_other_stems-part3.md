# FORMAL x86 endtoend: list_literal_index's peak record is stale (part 3)

Split from the FORMAL_x86_endtoend_stale_peak_records_other_stems family (the
hard parent doc was deleted with its bigbody_proof re-measure fix; hard — no
slot: opus).

## Goal

`formal/proof_memory_peaks.json`'s `list_literal_index` record must be a fresh
harness-measured record of the proof text the current emitter produces. On
HEAD `8c30b0f9d` (2026-12-24) the committed record (ran_at
2026-12-24T07:01:19+00:00, peak 2662 MB, returncode 0, text_sha256
`f8efc9ed...`) is stale: the current emitter produces `39fd3981...`, so
`_generate("list_literal_index")`'s text moved after the record was written
(arm64 image-affecting codegen landings, per the parent doc's Status).

Re-measure on the tree you are about to land, with the harness's own command:

    python3 tools/measure_proof_peaks.py list_literal_index

Run it DIRECTLY, not inside a `tools/memslot.py --gb ...` wrapper: the
harness books its own reservation and wall budget, and an enclosing wrapper
puts memcap on the whole tree at its 20-minute default. Pass the stem
explicitly (a bare invocation writes every record). The harness refuses to
record a stale-on-arrival text (`assert_text_is_still_emitted`) or a
wall-killed run. It prints a `list_literal_index: registration: ...` line
naming the `PROOF_MEMORY_MB["list_literal_index"]` entry the measured peak
implies; today the table has `list_literal_index: 6144` in `formal/lean.py`
(the 2662 MB clean record derived 6144). Expected cost from the 2026-12-24
record: 765.66 s wall (~13 min), 2662 MB peak; run it on the same host format
the freshness test runs on (the proof text and fingerprint are
host-format-dependent). Do not pass more than one stem.

## Acceptance

- `formal/proof_memory_peaks.json`'s `list_literal_index` record is produced
  by the harness (schema passes `measure_proof_peaks.validate_record`: all
  `RECORD_FIELDS`, `mem_limit_mb` 8192), written after the `hcnt{k}` fix
  commit (2026-12-10T13:18:23Z), and its `text_sha256` equals the sha256 of
  `_generate("list_literal_index")`'s current text.
- The fresh record elaborates (`returncode` 0) and its derived ceiling equals
  `PROOF_MEMORY_MB["list_literal_index"]`; if the fresh peak derives a
  different ceiling, update the table in the same commit and say why. This
  keeps `test_list_literal_index_clean_record_backs_its_entry` and the
  `list_literal_index` subcase of `test_over8gb_root_both_stems_elaborate_and_fit`
  green.
- The fix is committed, with the record and any table change together.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label stale-peak-part3 -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_list_literal_index_record_is_fresh

`test_formal_lean_proof_memory_ceiling.py` (repo root) regenerates the proof
text through clang and checks the record's fingerprint, `ran_at` postdate and
verdict; it starts no Lean and takes about 0.5 s. It ends `OK` and exits 0;
today it fails with `AssertionError: 'f8efc9ed...' != '39fd3981...'` (the
second value is the current emitter's text at HEAD `8c30b0f9d`; if a later
landing moved it again, the test names the new current value — re-measure on
the landing tree).
