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
