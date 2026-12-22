# FORMAL x86 endtoend memory ceiling: close verified-no-change or gap-inapplicable without touching the marker

Part 3 of `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3.md`
(see its SPLIT line). This is the no-edit branch of that doc's marker reconciliation:
the outcomes where `tools/suite.py` must not change and this line instead records
why. It depends entirely on part 1 of this SPLIT
(`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part1.md`),
whose Status records the classification (FIT-UNCHANGED, GAP, or not-ready) and quotes
the verdict on the fit branch. Sibling part 2 owns the changed-count edit; if it took
effect, this part is inapplicable.

## Goal

Close this reconciliation line honestly in the two outcomes that need no marker edit:

- Verified-no-change (FIT-UNCHANGED): a post-entry verdict's FAIL count equals the
  marker's leading count, so the marker already states the observed result — record
  the verdict and close without touching `tools/suite.py`.
- Gap-inapplicable (GAP): `wide_expr` never entered `PROOF_MEMORY_MB`, so no count
  change can follow from it — record that and close, leaving the gap itself to the
  parent doc's gap part.

## Acceptance

- Precondition, checked first and not re-derived here: part 1 of this SPLIT is landed
  on this tree with a dated classification entry in its Status.
  - FIT-CHANGED: make no change here and do not close as no-change; record which
    part-1 entry applies and that part 2 owns the edit, then close this part
    inapplicable.
  - NOT-READY (stale record) or FIT with no post-entry verdict quoted: make no
    change, record the dated state here, and finish `CONTROL-STATUS: PARTIAL` naming
    the missing measurement or the integrator's formal-x86-endtoend run
    (`python3 formal/x86_64_endtoend_test.py`, module class) under NOT DONE. This
    part stays open; a light worker must not start the heavy run.
- Verified-no-change branch (part 1 records FIT-UNCHANGED with its quoted verdict):
  - Make no count or prose change to the `formal-x86-endtoend` `expect=` marker, and
    no other `tools/suite.py` change.
  - Record in this doc's Status a dated entry quoting the verdict (date, printed
    `PASS=`/`FAIL=` summary line, `wide_expr`'s case outcome) and stating the marker
    already states that observed count. Close this part as verified-no-change.
- Gap branch (part 1 records GAP): make no `tools/suite.py` change. Record in this
  doc's Status a dated entry with the fresh peak, the derived ceiling (`None`), and
  that the parent doc's gap part
  (`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md`)
  owns the gap. Close this part as inapplicable on the gap branch.
- In neither branch: introduce no new `bugs/<doc>.md` citation anywhere, do not touch
  any other test's marker/`mem=`/`memwhy=`/registration, and do not delete the
  original hard doc or its SPLIT line in the closing commit (the integrator's
  landing handles the SPLIT lines' parts as they close).

## Done when

Test: `tools/suite.py` registry listing for `formal-x86-endtoend` (pure Python
registry load; no Lean, no corpus run; seconds).
Command: `python3 tools/suite.py --list`

Done means: the command exits 0 and the `formal-x86-endtoend` entry still shows
`EXPECTED-FAIL` stating the same count part 1's quoted verdict produced
(verified-no-change branch), or the marker is unchanged with the GAP record in
Status (gap branch) — and this commit's diff contains no `tools/suite.py` hunk. A
passing listing with no verdict/gap recorded in Status below is not done: the test
only proves the registry still loads and the marker was left stating the standing
count; the recorded classification is what proves this part. The gate's next
`formal-x86-endtoend` run (integrator) is what confirms count-agreement by running.

## Status

- Filed 2026-12-12 by the replan of
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3.md`.
  Not started. Gated on part 1 of this SPLIT recording FIT-UNCHANGED or GAP.
- State verified 2026-12-12: part 1's precondition is currently NOT-READY (stale
  `wide_expr` record, no `text_sha256`, peak 7987 MB from 2026-12-10; `wide_expr`
  absent from `PROOF_MEMORY_MB`), the marker at `tools/suite.py:3728` reads
  "3 of 68", and no post-entry verdict exists on this tree — so neither no-change
  branch can be taken yet and this part would finish PARTIAL today.
  `python3 tools/suite.py --list` exits 0 and prints that marker verbatim.
- Exact next step: land part 1 of this SPLIT, then take exactly one branch above off
  its recorded classification — FIT-UNCHANGED: record the quoted verdict here and
  close verified-no-change with no `tools/suite.py` diff; GAP: record peak/`None`
  here and close inapplicable; FIT-CHANGED: close inapplicable in favour of part 2.
