# test_doc_refs_ratchet_regress.py is registered in no gate bucket, so its pins can go stale silently

**Found:** 2026-12-11, fixing the `doc-refs` gate job (the 2d2d86707d filing).
The stale-pins finding that preceded this one was deleted with its fix
(commit b11b6f508 on `work/fix-gate-doc-refs`, cherry-picked from
0ca9bd266), and that commit's message already carried this follow-up with
no doc left to hold it.

**Command:** `grep -n test_doc_refs_ratchet_regress tools/suite.py`
(no matches), and `python3 test_doc_refs_ratchet_regress.py` run by hand.

**What happens:** the file passes when run by hand (`regression: PASS`),
but no suite job runs it. Two of its pins died with `FileNotFoundError`
on master before a worker happened to run the file by hand, and nothing
in the gate noticed, because the file is in no bucket. Its
`test_doc_refs_job_is_enabled` pin is likewise only exercised by hand.

**Expected:** the file runs in a bucket, like every other pin file in
this tree, so a pin that goes stale is a red job rather than a silent
`FileNotFoundError` found by the next worker who runs it manually.

**Next step:** register `test_doc_refs_ratchet_regress.py` in
`tools/suite.py` with a measured memclass (it is a subprocess walk over
the tree plus one `suite` import; measured peak on this tree is about
0.1 GB), in the `check` bucket next to `doc-refs`, and confirm
`test_suite.py`'s registry checks accept the measurement. Do not quote
deleted bug-doc paths in the registration comment.
