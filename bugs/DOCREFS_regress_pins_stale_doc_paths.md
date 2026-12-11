# test_doc_refs_ratchet_regress.py: two pins read bug docs at paths that no longer exist

**Found:** 2026-12-11, fixing the doc-refs gate job (`gate-doc-refs`, commit on `work/fix-gate-doc-refs`).

**Command:** `python3 test_doc_refs_ratchet_regress.py` (red on master, unrelated to the doc-refs ratchet itself).

**Output (abridged):**

    FileNotFoundError: .../bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md
      in test_gate_doc_refs_2026_12_10_gains_are_retargeted
    FileNotFoundError: .../bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md
      in test_gate_doc_refs_2026_12_11_gains_are_retargeted

**Expected:** every pin in the file passes on master, or the file says why a pin is retired.

**Cause:** these two pins open the eval_eq bridge docs by path to assert their citation text. Later rounds
moved or deleted those docs (`5aa601a29` deleted `...part2-part2-part3.md` from `bugs/mid/`; the
`...part2-part2-part2-part1.md` doc moved out of the `bugs/` root). The pins were not updated.

**Why nothing caught it:** `test_doc_refs_ratchet_regress.py` is not registered in `tools/suite.py`, so no
gate job runs it. The `doc-refs` job itself (the ratchet) is green and does not read these pins.

**Next step:** for each failing pin, `git log --oneline --all -- <old path>` to find the commit that moved or
deleted the doc. Either retarget the assertion to the doc's current location (if it is still open work), or,
if the doc was deleted with its fix, replace the path check with the fix commit's sha in the citing text
(the same shape `test_gate_doc_refs_e2263d592_gain_is_retargeted` uses). Then register the file in a gate
bucket (or in `doc-refs`' extra tests) so it cannot go stale silently.
