SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part1, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part2, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part3

# FORMAL x86 endtoend memory ceiling: reconcile the formal-x86-endtoend expect= count after wide_expr enters PROOF_MEMORY_MB

Part 3 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`
(see its SPLIT line). This is the downstream half of that doc's fit branch,
split out because its input is a corpus verdict this part does not produce.
Depends on part 1 of this SPLIT (the `PROOF_MEMORY_MB["wide_expr"]` entry,
which exists only on the fit branch) and on an integrator-run corpus verdict
(see Goal). Siblings already on disk and NOT repeated here: part 2 of this
SPLIT (the gap branch; if it took effect, this part is inapplicable) and the
measurement doc
`bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`.

## Goal

After `wide_expr` enters `PROOF_MEMORY_MB` at its derived ceiling, make the
`formal-x86-endtoend` `expect=` marker in `tools/suite.py` state the count
the corpus actually produces, so the suite's count-checked anti-rot (a marker
whose stated count disagrees with a run is a FAILURE) cannot silently absorb
the change or falsely shortcut it.

Today the marker (`tools/suite.py:3633-3657`) reads "3 of 68" and names
`wide_expr` (with `wide_recv` and `list_literal_index`) as a per-process
`-M 6144` ceiling case. Whether the count drops, and by how much, is whatever
the corpus run after part 1 reports: `wide_expr` may now elaborate to PROVED
(or PROVED with a counted hole), or still fail for a different reason. Never
derive the new count by arithmetic on the old prose.

## Acceptance

- Preconditions, both required before any edit:
  1. Part 1 of this SPLIT has landed: `PROOF_MEMORY_MB["wide_expr"]` equals
     `proof_ceiling_mb(peak)` for the fresh record, with its strict test green.
     On the gap branch this part is inapplicable: close it with a dated
     Status entry here saying so (peak, derived ceiling `None`, part 2 owns
     the gap) and touch nothing in `tools/suite.py`.
  2. A corpus verdict from the `formal-x86-endtoend` suite job
     (`python3 formal/x86_64_endtoend_test.py`, module class) run by the
     integrator after part 1 landed, quoting its printed `PASS=`/`FAIL=`
     summary and `wide_expr`'s own case verdict. This is a heavy run a light
     worker must not start; if no post-part-1 verdict exists yet, finish
     `CONTROL-STATUS: PARTIAL` naming that exact job under `NOT DONE` and
     make no count guess.
- If the verdict's FAIL count differs from the marker's leading count:
  update only the `formal-x86-endtoend` `expect=` prose in `tools/suite.py`:
  the leading "N of M" count becomes the observed FAIL count (M unchanged
  unless the run's own total changed), and the reason prose is rewritten to
  match the verdict — remove `wide_expr` from the `-M 6144` ceiling list only
  if the run shows that ceiling is no longer its failure mode, and name each
  remaining counted failure's actual reason as the run reported it. Do not
  touch any other test's marker, `mem=`, `memwhy=`, or registration.
- If the verdict's FAIL count is unchanged: make no count change. Record the
  verdict (date, summary line, `wide_expr` case outcome) in a dated Status
  entry here and close this part as verified-no-change.
- Introduce no new `bugs/<doc>.md` citation in the marker prose (a cited doc
  is deleted when its bug is fixed, and `test_suite.py` checks citations
  resolve); keep the existing prose style of naming cases, and run
  `python3 tools/dangling_doc_refs.py --ratchet` only to confirm this change
  added no citation — do not bank unrelated baseline movement in this commit.

## Done when

Test: `tools/suite.py` registry listing for `formal-x86-endtoend` (pure
Python registry load; no Lean, no corpus run; seconds).
Command: `python3 tools/suite.py --list`

Done means: the command exits 0 and its `formal-x86-endtoend` entry shows
`EXPECTED-FAIL` with "expected to fail: <observed-count> of <total>" equal to
the integrator verdict quoted in this doc's Status, and (if the count
changed) no longer lists `wide_expr` as a `-M 6144` ceiling case. The
count-agreement itself is then proved by the gate's own next
`formal-x86-endtoend` run (the checked-count anti-rot), which the integrator
runs; this quick test proves the marker states that verdict and the registry
still loads, which is all a light worker can show without the heavy run.

## Status

- Filed 2026-12-11 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`.
  Not started. Gated on part 1 of this SPLIT (fit branch only) and on an
  integrator corpus verdict after it lands.
- Current state verified 2026-12-11: `wide_expr` is not in `PROOF_MEMORY_MB`,
  its only record is stale (7987 MB, no `text_sha256`, 2026-12-10), and the
  marker at `tools/suite.py:3648` reads "3 of 68". `python3 tools/suite.py
  --list` exits 0 and prints that marker verbatim for `formal-x86-endtoend`.
- Exact next step: if part 1 lands the entry, obtain the integrator's
  post-entry corpus verdict, then apply the count/prose rule above exactly
  once and quote the verdict in the commit message.
