# TEST: test_doc_refs_ratchet_regress.py asserts a ratchet exit 0 that master does not reach

**Where:** `test_doc_refs_ratchet_regress.py`, function
`test_gate_doc_refs_ratchet_red_on_master_fixed` (not registered in
`tools/suite.py`, so no gate job reports it).

**Seen:** on master `8b77b7c8b`, and unchanged after landing
`work/fix-gate-doc-refs-stale-verdicts`:

    $ python3 tools/memslot.py --gb 8 --label t -- python3 test_doc_refs_ratchet_regress.py
    ...
    File "test_doc_refs_ratchet_regress.py", line 48, in test_gate_doc_refs_ratchet_red_on_master_fixed
        assert result.returncode == 0, result.stdout + result.stderr
    AssertionError: ratchet: 4 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
      (two citations in bugs/OPEN_WORK.md, two in
       test_regress_land_fix_rescue_suite_gimplegenerators.py, one in
       test_signature_ctypes_blank_evidence.py)

Those four are the open citation campaign, i.e. the declared `expect=` state of
the `doc-refs` job in `tools/suite.py`, and none of them is the file this task
touched.

**Expected:** the assertion should agree with that declared state. The sibling
test in the SAME file, `test_ratchet_does_not_gain_after_doc_removal` (lines
33-39), already says so in its own comment: "It may still exit 1 because other
files (other workers' claims) still exceed their baselines; that is expected."
Two assertions in one file disagree about what the ratchet's exit code means.

Nobody sees this because the file is not registered, so it cannot rot into a
report — it just fails whenever anyone runs it by hand, which is what happened
here in a landing round it is unrelated to.

**Exact next step:** make `test_gate_doc_refs_ratchet_red_on_master_fixed`
assert the registry's contract instead of exit 0: the retired GATE doc under
`bugs/mid/` with the stem `GATE_doc_refs_ratchet_red_on_master` (deleted) must
be absent, and the ratchet output must not name any file the commit under test
touched (or, if the intended contract really is a clean ratchet, drop the
campaign's `expect=` in the same commit so the two states cannot disagree).
Register the file under the `doc-refs` job, or fold its still-true assertions
into `test_dangling_doc_refs.py` rather than leaving a third unregistered
checker of the same tool.
