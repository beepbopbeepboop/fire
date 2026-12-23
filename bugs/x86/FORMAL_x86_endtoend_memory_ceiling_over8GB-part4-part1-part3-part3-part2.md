# FORMAL x86 endtoend memory ceiling: update the formal-x86-endtoend expect= count when the post-entry verdict changed it

Part 2 of `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3.md`
(see its SPLIT line). This is the changed-count branch of that doc's marker
reconciliation. It depends entirely on part 1 of this SPLIT
(`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part1.md`),
whose Status records the FIT-CHANGED classification and quotes the integrator verdict
this edit must state. Sibling part 3 owns the unchanged and gap outcomes; if it took
effect, this part is inapplicable.

## Goal

When the post-entry corpus verdict's FAIL count differs from the leading count of
the `formal-x86-endtoend` `expect=` marker, update only that marker's prose in
`tools/suite.py` so the suite's count-checked anti-rot (a marker whose stated count
disagrees with a run is a FAILURE) states the observed count, and names each
remaining counted failure by the reason the verdict actually reported.

## Acceptance

- Precondition, checked first and not re-derived here: part 1 of this SPLIT is landed
  on this tree with a dated FIT-CHANGED entry in its Status quoting the verdict
  (date, printed `PASS=`/`FAIL=` summary line, `wide_expr`'s case verdict) and the
  fresh peak/derived ceiling behind the `PROOF_MEMORY_MB["wide_expr"]` entry.
  - No such entry (NOT-READY, GAP, FIT with no verdict yet, or FIT-UNCHANGED): make
    no `tools/suite.py` change, record a dated Status entry here naming which part-1
    classification applies and (for FIT-UNCHANGED) that part 3 owns it, and close
    this part inapplicable. Do not guess a count.
  - FIT-CHANGED but no verdict is quoted in part 1's Status: stop; this part cannot
    proceed without it. Finish `CONTROL-STATUS: PARTIAL` naming that missing verdict
    for the integrator's formal-x86-endtoend run under NOT DONE.
- Edit only the `formal-x86-endtoend` `expect=` prose in `tools/suite.py` (locate it
  by the test name at work time; at filing it is the `expect='3 of 68, ...'` string
  at `tools/suite.py:3728-3740`):
  - The leading "N of M" count becomes the verdict's observed FAIL count. M stays
    unchanged unless the verdict's own printed total changed it. Never derive N by
    arithmetic on the old prose.
  - Remove `wide_expr` from the `-M 6144` ceiling list only if the quoted verdict
    shows that ceiling is no longer its failure mode; otherwise keep it named with
    the reason the verdict reported for it.
  - Name each remaining counted failure's actual reason as the run reported it.
- Touch no other test's marker, and no `mem=`, `memwhy=` or registration. Introduce
  no new `bugs/<doc>.md` citation in the prose (a cited doc is deleted when its bug
  is fixed, and the registry checks citations resolve); keep the existing style of
  naming cases. Run `python3 tools/dangling_doc_refs.py --ratchet` only to confirm
  this change added no citation — do not bank unrelated baseline movement in this
  commit.
- Quote the verdict (date and summary line) in this doc's Status and in the commit
  message.

## Done when

Test: `tools/suite.py` registry listing for `formal-x86-endtoend` (pure Python
registry load; no Lean, no corpus run; seconds).
Command: `python3 tools/suite.py --list`

Done means: the command exits 0 and its `formal-x86-endtoend` entry shows
`EXPECTED-FAIL` with "expected to fail: <observed-count> of <total>" equal to the
FAIL count of the verdict quoted in part 1's Status (and, where that verdict shows
the `-M 6144` ceiling is no longer `wide_expr`'s failure mode, `wide_expr` no longer
listed as a ceiling case). A passing listing whose count does not match the quoted
verdict is not done. The count-agreement itself is then proved by the gate's own
next `formal-x86-endtoend` run (the checked-count anti-rot), which the integrator
runs; this quick test proves the marker states that verdict and the registry still
loads, which is all a light worker can show without the heavy run.

## Status

- Filed 2026-12-12 by the replan of
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3.md`.
  Not started. Gated on part 1 of this SPLIT recording a FIT-CHANGED classification
  with a quoted post-entry verdict.
- State verified 2026-12-12: the marker at `tools/suite.py:3728` still reads
  "3 of 68" naming `wide_expr` and `wide_recv` as the `-M 6144` ceiling cases (plus
  `list_literal_index` on the heartbeat bound), `wide_expr` is not in
  `PROOF_MEMORY_MB`, and no post-entry verdict exists on this tree, so there is
  nothing to update yet. `python3 tools/suite.py --list` exits 0 and prints that
  marker verbatim for `formal-x86-endtoend`.
- Exact next step: land part 1 of this SPLIT; if it records FIT-CHANGED, apply the
  prose rule above exactly once and quote the verdict in the commit message. If it
  records FIT-UNCHANGED or GAP, close this part inapplicable per Acceptance and let
  part 3 record the outcome.
- 2026-12-12 (worker bug-formal-x86-endtoend-memory-ceiling-o-6): precondition checked.
  Part 1 (`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part1.md`)
  is NOT-READY on this tree: its Status still records no FIT-CHANGED / FIT-UNCHANGED /
  GAP entry, `PROOF_MEMORY_MB` (`formal/lean.py`) has no `wide_expr` entry, and the
  only part-1 commit on master is the replan `119e040ba`. No post-entry verdict exists.
  Per Acceptance this part closes inapplicable: `tools/suite.py` is unchanged, and no
  count is guessed. The `formal-x86-endtoend` marker still reads "3 of 68" (now at
  `tools/suite.py:3776`; the `:3728` line cited above is stale). Part 3 owns the
  outcome once part 1 records one. Reopen this part when part 1 records FIT-CHANGED
  with a quoted verdict.
