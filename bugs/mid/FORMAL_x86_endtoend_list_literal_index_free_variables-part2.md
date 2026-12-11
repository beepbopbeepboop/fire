# FORMAL x86 endtoend list_literal_index: decide its PROOF_MEMORY_MB entry from the part-1 record

Part 2 of bugs/hard/FORMAL_x86_endtoend_list_literal_index_free_variables.md (see its SPLIT line).
Depends on FORMAL_x86_endtoend_list_literal_index_free_variables-part1 (the fresh record).

## Goal

`formal/lean.py::PROOF_MEMORY_MB` currently holds `"list_literal_index": 6656`.
Nothing in the tree backs that number: the only `list_literal_index` record in
`formal/proof_memory_peaks.json` is a refused run (`returncode` 1), and the
parent doc says the entry was never supposed to be entered from a refused run.
Make the entry follow from the fresh record by the existing policy, and make
the `formal-x86-endtoend` `expect=` marker's count agree with the corpus verdict.

## Acceptance

- Using the part-1 record's `peak_rss_mb`, compute
  `formal.lean.proof_ceiling_mb(peak)`.
  - If it is not `None`, `PROOF_MEMORY_MB["list_literal_index"]` equals that
    value.
  - If it is `None` (the peak does not fit the 8192 MB ceiling), the entry is
    REMOVED, and the gap is recorded as a bug doc naming the measured peak.
    The stem is not given a ceiling it does not fit.
- The `6656` value is not kept on the strength of the old refused record.
- If part 1's record is a clean elaboration, the `formal-x86-endtoend`
  `expect=` count in `tools/suite.py` is updated in the same commit, and the
  corpus verdict (from the `formal-x86-endtoend` suite job, which the integrator
  runs) is quoted in the commit message.
- `bugs/hard/FORMAL_x86_endtoend_list_literal_index_free_variables.md` is deleted
  in the commit that records the verdict, once the fix is verified end to end,
  and `python3 tools/dangling_doc_refs.py --ratchet` is run in that same commit
  with any citation fixed.

## Done when

`python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_table_matches_the_measured_peaks`

This test already exists and passes today. It must still pass after the entry is
set or removed; it fails if the table and the record disagree about the stem.

## Status (2026-12-11, ind-2 worker round)

Blocked on part 1, and nothing in this part can be decided from the tree yet.

- The only `list_literal_index` record is `formal/proof_memory_peaks.json`
  `ran_at` 2026-12-10T13:17:45Z (05:17:45 PST). The `hcnt{k}` fix is
  `28050468c` at 05:18:23 PST, so the record predates the fix by about 40 s and
  is stale by part 1's own criterion. Its `peak_rss_mb` is 5018 and
  `returncode` is 1.
- `test_table_matches_the_measured_peaks` passes today only because the stale
  5018 MB peak gives `proof_ceiling_mb(5018) = ceil_to_512(6272.5) = 6656`,
  which is the `6656` in the table. The value is backed by the refused record,
  which the acceptance forbids. It must not be kept on that basis, but removing
  it without a new record would make the Done-when test fail, since the record
  still names the stem.
- Part 1 has not produced the fresh record: its `test_list_literal_index_record_is_fresh`
  does not exist yet, and its measurement is a heavy run the integrator owns
  (`python3 tools/measure_proof_peaks.py list_literal_index`, under memslot,
  roughly 26-78 minutes).

Decision once part 1 records a fresh measurement:

1. `returncode` 0 with `peak_rss_mb` P: `proof_ceiling_mb(P)` gives the entry.
   If that is not `None`, set `PROOF_MEMORY_MB["list_literal_index"]` to it, and
   update the `formal-x86-endtoend` `expect=` count in `tools/suite.py` to the
   corpus verdict. If it is `None`, remove the entry and file a bug doc naming P.
2. `returncode` non-zero: the named Lean error is a new bug doc (part 1). Remove
   the `6656` entry in the same commit, because a refused record cannot back a
   ceiling, and the Done-when test's record then needs the same change.
3. Either way, delete `bugs/hard/FORMAL_x86_endtoend_list_literal_index_free_variables.md`
   and run `python3 tools/dangling_doc_refs.py --ratchet` only when the
   verdict is recorded and the named test passes.
