# QA_formal_postcheckin part1: refresh the stale `formal-doc-truth` peak row, then close the lane record

Parent: `bugs/hard/QA_formal_postcheckin.md` (its SPLIT line names this part).

## Goal

Close the lane record's one remaining open item. The record (its 2026-12-13
resume round) keeps itself alive "solely for the integrator peak step": the
`formal-doc-truth` row of `MEASURED_PEAK_GB` in `tools/suite.py` still carries
the 2026-10-07 registration-era measurement `(0.08, 'measured')` — taken when
the subject test ran in 0.17 s — while the test has grown to 463 checks in
~0.5 s and peaks ~0.2 GB (memcap-wrapped direct run, 2026-12-13). Refresh the
row from a real measurement of the FIXED job, then delete the lane record,
which exists for no other purpose.

**Correction to the parent's prescription (measured 2026-12-13).** The parent
says: "once the `gate-formal-doc-truth` fix re-enables the job and a gate run
measures it green, `python3 tools/suite.py --apply-peaks` on that run's log
updates the recorded peak". That cannot work for this row. `trusted_peaks`
trusts only jobs that PASS in at least `MIN_MEASURED_SECS` = 2.0 s
(`tools/suite.py`), and this job runs ~0.5 s, so its peak is never trusted by
`--apply-peaks` from ANY log — the apply would print it under "NOT TRUSTED
(failed, or under 2s)" and change nothing — and the suite's `PEAK DRIFT`
notice, which judges only trusted peaks, never fires for it either. The
sanctioned path for sub-2 s jobs is the manual one the table's own comments
document: the comment block above the nine rows it calls "The nine of this
branch's never-measured 36 that `--apply-peaks` CANNOT record" — measure with
`procrun.tree_rss` (`tools/procrun.py`) polled at 20 ms instead of memcap's
500 ms (which rounds to 0.1 GB), one job at a time under `tools/memslot.py
--gb 8`, write the value to two decimals with a dated provenance comment. See
also the per-row provenance comments ("Added by --apply-peaks from a 1-job
run of this job alone") for the convention this row must follow.

**The prerequisite fix landed during this replan's session (measured on
master, 2026-12-13).** `b2e7e65a3` (landed as `562070486`, branch
`work/a20n188-gate-formal-doc-truth`) repaired the job the parent was
waiting on: the ABI census was re-synced from the live header scan and the
dylib export table (total 1200 -> 1221, word 584 -> 599,
`fire_runtime.c` 1283 -> 1309 KB, seven drifted `doc/ABI.md` citations
re-pointed), the job went green (463 passed / 0 failed, was 448/15),
`disabled=` was dropped, and `bugs/gate-formal-doc-truth.md` was deleted in
the same commit. That commit also deliberately left
`MEASURED_PEAK_GB['formal-doc-truth']` at `(0.08, 'measured')` — its
message: "--apply-peaks trusts only PASS suite runs >= 2 s, and no such
measurement can exist until the integrator's gate runs the re-enabled job;
peak drift is that run's notice, not a hand edit here." That bet is the one
this part does not take: a gate run yields a trusted measurement only if the
job happens to run at least 2 s (measured idle: 0.53 s), and the drift
notice judges the same trusted set. If the integrator's gate run happens to
record the row first, this part degenerates to verification and closure
(Step 1's first branch); otherwise the manual path is the only reliable
refresh.

**Prerequisite — stop rule.** Satisfied on master as of 2026-12-13
(`b2e7e65a3` deleted the filing and re-enabled the job green — above). The
rule that survives the move: before measuring anything, confirm ON YOUR
TREE that the job is enabled (no `disabled=` on its `tools/suite.py`
registration) and green (Step 1's run). If it is red — later landings can
re-drift the figures this job checks (`FORMAL.md` moved again after the
repair: `a20n189` expanded the §6 paragraph's prose but kept the
599/520/444 figures; the next runtime change may not be so careful) — stop
and report: a job red again is a new gate-formal-doc-truth-style bug (the
gate re-files it), and measuring a red job measures how far it got, not what
it needs.

## Steps

1. Check the row first:

       python3 -c "import sys; sys.path.insert(0, 'tools'); import suite; print(suite.MEASURED_PEAK_GB['formal-doc-truth'])"

   If it is no longer `(0.08, 'measured')`, the refresh already happened (a
   trusted gate measurement taken by `--apply-peaks`, or a hand edit): run
   the pin (Step 4) — it should be green — then go straight to Step 6
   (closure), recording in Status which run moved the row. Otherwise confirm
   the job is enabled and green: `python3 tools/suite.py formal-doc-truth`
   (single job, `tiny`).
2. Measure the green job the manual way the nine-row block documents:
   `procrun.tree_rss` polled at 20 ms, one job at a time under `python3
   tools/memslot.py --gb 8`, to two decimals. (`tools/memcap.py` shows the
   polling memcap itself uses; the 20 ms rate is what the block's rows used.)
3. Rewrite the row in `tools/suite.py`'s `MEASURED_PEAK_GB`: new two-decimal
   value, `how` stays `'measured'` (a direct measurement, not `derived` or
   `estimated`), and the row's comment carries the dated provenance (date,
   instrument, tree) per the block's convention, replacing or extending
   `# registered 2026-10-07, import-and-compare`. The class stays `tiny`:
   ~0.2 GB against a 4 GB ceiling. Only if the fresh measurement ever crosses
   a class boundary would the registration's `mem=` change (re-class per the
   ratchet and keep the `memwhy` truthful) — do not pre-edit it.
4. Prove the row moved: `python3 test_formal_doc_truth_peak_row.py` exits 0
   (the pin, committed RED at this replan — see Done when).
5. Sanity: `python3 test_suite.py`'s class-covers-peak ratchet passes. NOTE:
   the estate check inside it was red on master for 12 other lanes' files
   (measured 2026-12-13; fixed the same day by lane a20n197 — eight
   registered in `check`, four declared with measured reasons in
   `test_suite.py`'s `UNREGISTERED`, the estate row then reading
   0 undeclared; the formal-doc-index row of
   the same job is red too, `bugs/SUITE_formal_doc_index_stale.md`) — your
   landing must not add to either red, and fixing those 12+1 is not this
   part's work.
6. Close the lane in the same commit: `git rm bugs/hard/QA_formal_postcheckin.md`
   — the record's own retention clause says it is kept "solely for the
   integrator peak step", and a fully fixed doc is deleted per `CLAUDE.md`
   `## Bug docs` — and `git rm` this part doc too (the part's lifecycle).
   Then check `python3 tools/dangling_doc_refs.py --ratchet`: the ratchet
   itself is RED on master from pre-existing citation-campaign drift (25
   files over ceiling, measured 2026-12-13, with same-day baseline-sweep
   commits — an active lane owns that ledger). Your bar is therefore NOT
   "exits 0": it is that the drift list names no file this landing touched
   and adds no file to the list. Neither deletion can dangle (the pin test
   and its estate entry cite no doc paths, and the record is cited nowhere
   else — verified at replan), so nothing of yours should appear. Do NOT
   `--write-baseline` to quiet the pre-existing drift: that is the campaign
   lane's ledger, not yours to bank.
7. Park branch — integrator note, NOT part work: `park/qa-formal-postcheckin-2026-12-13`
   has zero unique commits against master (measured 2026-12-13:
   `git log --oneline master..park/qa-formal-postcheckin-2026-12-13` is
   empty), so deleting it is lossless; the parent said "per owner direction",
   and workers do not touch branches. Record the fact for the owner; do not
   act on it.

No stdlib compile is owed: the change is one row of `tools/suite.py`'s
measurement table plus doc deletions — not a compiled-path change (the
verification policy's stdlib step covers `fire_compiler.py`,
`gimple_codegen.py`, `module_loader.py`, `mojo/`). The quick tests are the
pin and, if wanted, the suite self-test above.

## Acceptance

- `MEASURED_PEAK_GB['formal-doc-truth']` in `tools/suite.py` carries a
  post-fix two-decimal measurement with a dated provenance comment; `how` is
  `'measured'`; the job's registered class is unchanged (`tiny`) unless the
  measurement crossed a class boundary, in which case the re-class is made
  and the `memwhy` kept truthful.
- `python3 test_formal_doc_truth_peak_row.py` exits 0.
- `bugs/hard/QA_formal_postcheckin.md` and this doc are `git rm`'d in the same
  commit, and `python3 tools/dangling_doc_refs.py --ratchet`'s drift list
  names no file this landing touched and adds no file to the list (the
  ratchet is pre-existing-red on master from campaign drift — see Step 6;
  do not bank it).
- The landing adds nothing to the estate red or the formal-doc-index red
  (both pre-existing; see the filed docs cited in Step 5).

## Done when

`test_formal_doc_truth_peak_row.py` (file at the repo root), run as:

    python3 test_formal_doc_truth_peak_row.py

exits 0 and prints `OK: formal-doc-truth peak row carries a post-fix
measurement`. The test was committed at this replan (2026-12-13) and is RED
there with exactly one failure: the row is still `(0.08, 'measured')`. It
runs in well under a second, imports `tools/suite.py` only, and is declared
in `test_suite.py`'s `UNREGISTERED` estate table (not registered in any gate
bucket). The test file must not be edited to pass; the fix is the row.

Escape edge, recorded so nobody papers over it: if a fresh manual measurement
truly confirms 0.08 GB, the row is already correct — record that verdict in
the part doc's Status (before deleting it) and let the controller retire the
pin; do not edit the test to accommodate it.

## Status

Created 2026-12-13 by the replan of `bugs/hard/QA_formal_postcheckin.md`.
Nothing landed yet. Measurements recorded above were taken on this tree at
master `b48c18f3b`, 2026-12-13: subject test 0.53 s wall (`/usr/bin/time -p`),
memcap peak 0.2 GB on a direct run, PASS=448 FAIL=15 exit 1 while disabled
and red; `MIN_MEASURED_SECS` = 2.0 and the trust rule read out of
`tools/suite.py`; park branch verified to carry zero unique commits;
`python3 tools/dangling_doc_refs.py --ratchet` is red on master (25 files
over ceiling — pre-existing campaign drift with same-day baseline-sweep
commits, not this replan's doing: the landing adds zero citations, verified
against both walker patterns, and none of this replan's files appear in the
drift list).

Master moved again during the session, and the doc above was written against
both states: `b2e7e65a3`/`562070486` (a20n188) deleted the gate filing,
re-enabled the job green (463/0) and left the row at 0.08 on purpose;
`44bc4f99a`/`8fdf5139e` (a20n189) expanded FORMAL.md §6's prose without
moving the figures; `23bf69e86` (a20n96) declared its own pin in
`test_suite.py`'s UNREGISTERED dict at line ~4781 — far from this replan's
end-of-dict entry, so the two merge cleanly; `bugs/OPEN_WORK.md` and
`tools/dangling_refs_baseline.py` are untouched since this replan's base, so
both filed SUITE reds and the ratchet drift stand.
