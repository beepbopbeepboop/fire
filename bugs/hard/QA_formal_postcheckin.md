SPLIT: QA_formal_postcheckin-part1

# QA formal post-checkin lane — PARKED 2026-12-13

Status: RESUMED 2026-12-13 (a20n73, branch
`work/a20n73-qa-formal-postcheckin`) — PARTIAL, see the resume round
at the end. One integrator step remains.

- Branch: park/qa-formal-postcheckin-2026-12-13
- Worktree: park/qa-formal-postcheckin-2026-12-13
- Claim/lane: (post-checkin QA formal) session ses_d91fcac03ffeQxdnUvpbkY7iwW
- Base: ab32955919abd19062393228790f2a820e5c894a (master HEAD at park-branch creation)
This record was written at park time in the qa-park worktree on branch
`park/qa-formal-postcheckin-2026-12-13` (based on master `ab3295591`);
the lane's own fixes were committed directly on master in the main
checkout, listed below. No claim was released by this park.

## Lane

POST-CHECKIN quality agent for the 41-branch a20 stack merge
`d8de1ba24` (plus 6 earlier integrator landings): verify the
auto-merged overlap areas on current master, fix reds at the root
with small commits directly on master, report pre-existing failures
(proven at `d8de1ba24^1`) without fixing them. Targeted checks only;
no `make gate`/`bootstrap`/`native`/full `check` was run by this lane.

## Direct fix commits on master (this lane)

- `ed3bea09d` check: regenerate formal doc index for seq2 replan docs
  (`bugs/OPEN_WORK.md` only).
- `2f2252730` check: retarget ratchet-regress pins for ceil-6 and
  dylib-part3 docs deleted in stack (`test_doc_refs_ratchet_regress.py`).
- `33c2ea2ff` check: FORMAL.md fire_runtime.c figure 1280 -> 1283 KB.
- `bdc029cd8` check: sync suite-self-test censuses with re-enabled jobs
  and landall2 gir pins (`test_suite.py`).
- Parent/integrator follow-up (not this lane): `87ac5c956` check:
  847f30dc pin stays-gone (finding doc left with fix 52d161910) — the
  prescribed fix for the one pre-existing red below, applied after
  this lane's report. Present on master at park time; this lane did
  not re-verify it after parking.

## Item dispositions

### 1. Tstring auto-merge overlap — DONE (PASS), with method caveat

`python3 test_formal_run.py` tstring rows (21 rows: format_spec
both-arch, member/conversion/len refusals, literal-base rows):
PASS=141 FAIL=0, EXIT 0 — all rows green, including the census
groups that run before the builds.

Where the reruns stopped:

- Attempt 1 (main checkout): invalidated by this lane's own 900s
  `timeout` wrapper (SIGTERM via memcap, no verdicts captured).
- Attempt 2 (main checkout, memslot `--minutes 120`): still in the
  census phase after ~15 min because every census function walks the
  22 nested untracked `.claude/worktrees` (3.5 GB) inside the main
  checkout. This lane killed its own identified tree by exact pid
  (SIGTERM 48589, label `postcheckin-tstring2`, tree confirmed
  exited) rather than let it run to the 120 min cap.
- Attempt 3 (clean temp worktree at `bdc029cd8`, identical tracked
  content, since removed): completed green as above. Verdict is
  therefore from a clean worktree at that HEAD, not from the main
  checkout (whose census walk is polluted by nested worktrees).
  Master advanced after that run (stack-landall3 etc., integrator
  gating); tstring rows were not re-run on the later HEAD.

### 2. `formal-doc-truth` + `rthdrscan` — DONE on master (`33c2ea2ff`)

Both re-enabled jobs failed on one stale figure: `FORMAL.md` §1 said
`runtime/fire_runtime.c` is 1280 KB; the stack grew the file
(1310500 -> 1313721 bytes) so it measures 1283 KB. Figure updated;
direct runs green (102/102 and 463/463), suite rerun PASS.

### 3. Dangling-doc ratchet + regress pytest — DONE on master (`2f2252730`), one pre-existing red since fixed by parent (`87ac5c956`)

- `tools/dangling_doc_refs.py --ratchet`: PASS (540 bugs/-prefixed,
  90 bare, at/below baseline).
- `pytest test_doc_refs_ratchet_regress.py`: initially 3 failed /
  28 passed.
  - `9f6376bc`: stack-caused stale pin (ceil-6 LAND doc deleted by
    in-stack DROP `50bfaddf9`). Fixed by inverting to stays-gone.
  - `02ba526c`: stack-merge truth conflict (dylib grandparent doc
    deleted by in-stack `8a7210684`, fixed upstream `0c2181b70`).
    Fixed by inverting to stays-gone. Both re-ran green.
  - `847f30dc`: **pre-existing, proven** — identical AssertionError
    on `d8de1ba24^1` in a temp worktree (same run also showed
    `9f6376bc` passing pre-stack, proving the other two were
    stack-caused). Root cause recorded by this lane: the
    `--apply-peaks` finding doc was deleted by its fix `52d161910`
    (2026-12-12, pre-stack) while the test (added `52a8ccfbc`)
    asserted it stays. Per lane instructions it was reported, not
    fixed, by this lane; parent then landed `87ac5c956` applying
    exactly the prescribed stays-gone inversion. Not re-verified
    by this lane after that commit (parked).

### 4. `formal-read-before-store` + `suite-self-test` — DONE on master (`bdc029cd8`)

- `formal-read-before-store`: PASS as-is.
- `suite-self-test`: was FAIL on three stale censuses in
  `test_suite.py`: budgets-residue rows and estate UNREGISTERED
  entries for the two GIR worklist pins landed by stack-landall2
  (`test_gir_selfhost_worklist_part2_part2_part1.py`,
  `..._part2.py`, one `timeout=300` literal each), and both
  disabled-job censuses (17 names -> 12 after `linkmode`,
  `doc-refs-stale-verdicts`, `formal-doc-truth`,
  `formal-read-before-store`, `rthdrscan` were re-enabled).
  Synced; suite rerun 5/5 PASS (including preflight).

### 5. `formal_doc_index --check` — DONE on master (`ed3bea09d`)

Was FAIL (stale after `430935112` landed three seq2 replan docs);
regenerated with `--write` (42 documents), `--check` PASS.
Re-verified PASS on a later HEAD (claim-column drift noted by the
tool is non-failing by design).

## Pre-existing failures proven (evidence)

- `847f30dc` (item 3): fails identically at `d8de1ba24^1`
  (`AssertionError` at the finding-doc-exists assertion, line
  1481/1488 in that tree); finding doc deleted pre-stack by
  `52d161910`. Disposition since: fixed on master by parent
  `87ac5c956` (not re-verified by this lane).
- No other failure was classified pre-existing. The `02ba526c`
  pre-stack failure was a *different* assertion (part1 doc still
  existed pre-stack), so it was treated as a stack-merge conflict
  and fixed.

## What remains unverified

- Item 1 on current (post-`bdc029cd8`) master HEAD, and in the main
  checkout proper (nested `.claude/worktrees` census walk).
- `87ac5c956` (the 847f30dc fix): existence confirmed at park time;
  its test was not re-run by this lane.
- Suite `PEAK DRIFT` notice for `formal-doc-truth` from the item-4
  rerun: suite informational only (job passed); `MEASURED_PEAK_GB`
  table update (`--apply-peaks`) was left to the integrator's gate
  step and not done by this lane.
- Full gate/bootstrap/native were never run by this lane (per
  instructions); landall2/landall3 gates are the integrator's.

## Exact next steps to close the lane

1. On current master, run the 21 tstring rows from item 1 (direct
   command in the lane report; memslot `--gb 8`). If the main
   checkout census walk over `.claude/worktrees` is still the
   blocker, use a clean worktree at HEAD and record that method,
   as this lane did.
2. Run `pytest test_doc_refs_ratchet_regress.py -q` to confirm
   `87ac5c956` closed the last reported red (expect 31 passed).
3. Let the integrator's gate apply `--apply-peaks` for the
   `formal-doc-truth` peak drift (or confirm it already did).
4. Merge or delete branch `park/qa-formal-postcheckin-2026-12-13`
   and this file (`bugs/hard/QA_formal_postcheckin.md`) per owner
   direction; do not release the lane's claim from this record
   alone.

## DONE on master vs still open

DONE on master: items 1 (PASS, caveat above), 2, 4, 5; item 3
ratchet + two stack-caused pins. Still open at park: item-3's
third pin pending re-verification of parent `87ac5c956`; item-1
re-run on latest HEAD; peak-drift table (integrator's step).

## Resume round 2026-12-13 (a20n73) — PARTIAL

Branch `work/a20n73-qa-formal-postcheckin`, base master HEAD
`5df4a257a`. Step 0: this record moved back from the parked
directory to `bugs/hard/QA_formal_postcheckin.md` in `74b1ff1a4`.

- Item 1 (tstring rows on current master): DONE. All 35 current
  tstring rows (a superset of the parked 21) via
  `test_formal_run.py` under memslot `--gb 8`: PASS=155 FAIL=0,
  exit 0, memcap peak 1.3 GB. The census groups that run before
  the builds are included in that count.
- Item 3 third pin (`87ac5c956`, the 847f30dc stays-gone
  inversion): DONE, confirmed closed. The first rerun of
  `test_doc_refs_ratchet_regress.py` (26 failed / 6 passed) was
  diagnosed to this lane's own move: resuming re-entered this
  record in the ratchet walk as a live citer, and its one
  citation of its own old parked path was the sole file over
  baseline (the walk named only this record, 1 over a 0
  baseline). Retargeting that citation to the `bugs/hard/` path
  made the walk green, and the full regress file then passed:
  32 passed in 59.58 s under memslot `--gb 8`, including the
  847f30dc pin.
- Peak-drift table for `formal-doc-truth`: NOT absorbed — this
  is the one remaining item, an integrator step. It is not a
  mechanical `--apply-peaks` edit on this tree: the suite job
  is currently disabled (its registration names the
  gate-formal-doc-truth bug doc, filed at gate `264098acae`,
  first bad `6f6217521f`, after the re-enable in `c08a911fa`;
  that doc was deleted with its census repair on 2026-12-13,
  branch `work/a20n188-gate-formal-doc-truth`),
  so a single-job suite run reports DISABLED and produces no
  trusted measurement, and a direct run of
  `test_formal_doc_truth.py` under memslot `--gb 8` is red on
  this HEAD (PASS=448 FAIL=15, exit 1; e.g. FORMAL.md now says
  the runtime source is 1283 KB where it measures 1302 KB, and
  the published entry-point counts trail the runtime ABI
  table). Memcap peak for that direct run was 0.0 GB against a
  recorded 0.08 GB. `--apply-peaks` trusts only PASS runs of
  at least 2 s in the suite log, and no such measurement can
  exist while the job is disabled and red, so a hand edit of
  the table would bypass the trust rule. Exact remaining step
  for the integrator: once the `gate-formal-doc-truth` fix
  re-enables the job and a gate run measures it green,
  `python3 tools/suite.py --apply-peaks` on that run's log
  updates the recorded peak; until then the recorded 0.08 GB
  stands.

No stdlib compile is owed for this round (docs-only touches,
plus the verification runs above). No gate, bootstrap, native
or full check was run. This record is retained, not deleted,
solely for the integrator peak step above; every other item
in its next-steps list is verified done.
