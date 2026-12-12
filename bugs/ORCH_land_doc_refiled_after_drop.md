# ORCH: a DROPped land question is re-queued, and its LAND doc is re-filed

**Area:** orchestration (`tools/swarm.py`'s rescue survey, `tools/integrate.py`'s
`pick_candidates`/`land_doc`) — the controller checkout, not this tree's
compiler.

## What happened

The LAND doc for the rescued branch `work/fix-rescue-diagnostics-mlir-annotations-part1`
has been DROPped three times:

| when | commit | what |
|---|---|---|
| 2026-12-10 15:44 | `37b7b2a40` | "drop ... (obsolete; master has its only change)" — deletes the doc |
| 2026-12-11 05:29 | `50d8cf388` | "land DROP: ... is already on master" — deletes the doc again |
| 2026-12-11 16:44 | `ccbbdd82e` | "land: ... cannot land (worker says nothing, not DONE, and no bug doc is left to con); the doc is the work" — **re-files it** |
| 2026-12-11 (this round) | land-drop commit on `work/bug-land-fix-rescue-diagnostics-mlir-ann` | third DROP, plus `test_regress_land_fix_rescue_diagnostics_mlir_annotations_part1.py`, which fails if the doc comes back |

The assessment is not in dispute: the branch's only non-merge commit
(`a1ddad4a3`, the bracket-default EOF parser fix) is patch-equivalent to
`eb4bffb82` on master (`git cherry master` marks it `-`), its tip's merge tree
is identical to its master parent (`git diff 5907b57a0^2 5907b57a0` is empty),
and the original MLIR-annotations claim is closed and its docs deleted. A
worker keeps being dispatched at a branch with nothing left to land.

## Why it loops (two independent paths, both with no place for a DROP to live)

1. **`integrate.pick_candidates` → `land_doc`.** For a task in
   `exited-ok`/`exited-err` whose verdict is not `DONE`, that is ahead of
   master, and whose claims have no doc on master, the `stuck_out` branch files
   a LAND doc ("without a LAND doc these commits would sit for ever"). Deleting
   the doc in the DROP commit is exactly the condition that re-arms it. The
   observed gap was ~11 h (05:29 → 16:44), i.e. a slow loop, not a one-off.
   `integrate.py` already carves one exception around LAND docs
   (`not os.path.basename(p).startswith("LAND-")` in the deleted-doc check) but
   nothing records `dropped` on the task.

2. **`swarm.py`'s rescue survey (Phase 1 groups at ~line 430, Phase 2 queues
   `fix-rescue-<slug>` at ~line 486).** It groups a family when the state is not
   `integrated`, the verdict is not `DONE`, the branch is ahead, and the claim
   has no doc on master — explicitly counting `abandoned`/`superseded` as work
   still to carry ("the prelude-sort family: every attempt abandoned, branches
   holding commits, the doc never on master"). It suppresses only via
   `st["rescued"][key]` with `head == branch_head(branch)` and a task that is
   still in the registry or queue; when that task is **pruned**, the code
   deliberately re-arms ("A stale marker: the rescue task is GONE ... re-arm the
   family"). The DROP decision is invisible to both tests: the branch head has
   not moved, and the doc's absence is indistinguishable from "never fixed".

So every DROP on a branch whose task can never be `DONE` produces: drop the
doc → the rescue survey queues another rescue at the same tip (or
`pick_candidates` re-files the doc) → another dead attempt exits without DONE →
another LAND doc. The pin in the third DROP commit makes the *doc's*
resurrection loud, but nothing in the controller acts on it.

## What was expected

A DROP is terminal for that branch tip. `integrate.land_doc`'s own header says
"decide what it is worth now, then act on the decision", and `## Bug docs` in
CLAUDE.md says a resolved LAND doc is deleted; neither is meaningful if the
controller re-asks.

## Exact next step (controller checkout, `mojo-reference/tools/`)

Give a DROP decision a machine-readable home and consult it in both places:

1. Write it when the land worker's commit deletes a LAND doc whose message
   records a DROP (or add `control.py drop NAME [--head SHA]`, called by the
   land worker before it exits): a `"dropped": {"<claim or branch>": "<head>"}`
   table in `swarm.json` (same file as `"rescued"`), keyed by the branch (or by
   the family claim plus the head it assessed — a moved branch is a new
   question).
2. `swarm.rescue_survey`: skip a family whose `dropped` head equals
   `branch_head(branch)`, before the `st["rescued"]` marker logic (so a pruned
   rescue task does not re-arm it).
3. `integrate.pick_candidates`/`land_doc`: skip a task whose branch is in
   `dropped` at its current head, instead of filing the doc again.
4. A smoke test: drop → run both passes → no new `fix-rescue-` task and no LAND
   doc; then move the branch head by one commit → the question may be asked
   again.

Deleting the `work/...` ref in the DROP commit is the other possible answer, but
it is the integrator's decision, not the land worker's (the rules forbid
touching other branches) — and the tip is already preserved under
`refs/archive/`, so a delete would lose nothing if the owner prefers it.

## Verification of this round's DROP

Under `tools/memslot.py --gb 8`: the new pin fails 1/4 while the doc exists and
passes 4/4 after; `test_new_syntax_parsing.py` 201 passed, 0 failed;
`test_mlir_annotation_diagnostic.py` 27 tests OK.
