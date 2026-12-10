# GATE: the `doc-refs` job is red on master (two dangling FORMAL citations) and carries no marker

**Status: open. Found 2026-12-09 by the `bug-land-codegen-globals-subscript-store-2`
worker while running the ratchet its task requires; NOT fixed there because both
citations live inside docs other workers have claimed (rule 5), and no existing
doc covers the red registered job. This doc is the tracker, not an assignment
for a new lane.**

## What was run

    python3 tools/dangling_doc_refs.py --ratchet

on a pristine worktree of master (`git worktree add --detach` at 977999923,
before any of the globals-overflow landing), and again on the landing branch.
Identical verdict both ways: exit 1, `2 file(s) cite MORE deleted docs than
tools/dangling_refs_baseline.py allows`, the same two entries. (`--by-file`
prints the exact stems and line numbers; this doc deliberately does not
reproduce the dangling spellings — a new file has a 0 ceiling in the ratchet,
so quoting them here would add the very red it tracks.)

## What was seen

1. `bugs/FORMAL_arm64_universal_theorem_cannot_discharge_two_out_of_image_calls.md`
   line 4 cites the PEP750 t-string proof-model doc by its pre-move
   `bugs/`-rooted path. The doc lives at
   `bugs/hard/FORMAL_PEP750_tstring_proof_model.md`, and the path-form walk
   resolves `bugs/<name>.md` against `bugs/` only, so the old spelling dangles
   even though the bare stem resolves through the `hard/` file.
2. `bugs/hard/FORMAL_PEP750_tstring_proof_model.md` line 107 cites the runtime Template doc that was never filed — `RUNTIME_PEP750_Template_Interpolation.md` was never created and never deleted: no file by that name exists anywhere in the tree (`find . -name 'RUNTIME_PEP750_Template_Interpolation*'` returns nothing), so that citation has pointed at nothing since the day it was written. (The stem is spelled bare here on purpose: the bare walk skips any line carrying a deleted-convention word — "deleted" is on this same line — while a `bugs/`-prefixed spelling would dangle for the path-form walk, which has no such skip.)

The registered job `doc-refs` (tools/suite.py, `test('doc-refs', [PY,
'tools/dangling_doc_refs.py', '--ratchet'], cache=True, ...)`) carries NEITHER
`expect=` NOR `disabled=`, so the gate reports it FAILED, not EXPECTED — an
undeclared red in a tree whose registry table claims none. CLAUDE.md's
registry discussion says the ratchet was "marked 2026-11-09 with a whole-job
condition while the citation campaign is open"; the current registration has
no marker, so either the marker was dropped when the campaign closed and
these two citations drifted in after, or that description is stale. Either way
the tree and the description disagree today.

## What was expected

Either the two citations fixed (the ratchet's own guidance: name the BUG —
the symptom or the fixing commit — rather than the doc path), or the job
marked so the red is declared. Not both red and unmarked.

## Exact next step

Both files are inside claimed docs (bugs/OPEN_WORK.md: the arm64 doc under
`bug-formal-arm64-universal-theorem-canno`, the PEP750 doc under
`bug-mid-formal-pep750-tstring-proof-mode-2`), so the fix belongs to those
lanes or to the controller:

1. arm64 doc line 4: repoint the path to `bugs/hard/FORMAL_PEP750_tstring_proof_model.md`
   (a one-word path fix; the citation then resolves), or rephrase to name the bug.
2. hard/FORMAL_PEP750 doc line 107: the cited doc never existed — drop the
   path and carry the one fact it stood for (the runtime needs a Template
   struct/constructor) inline, which the sentence already mostly does.
3. If neither lane lands soon, mark `doc-refs` with `expect=` and a whole-job
   condition naming this doc, the way the registry did on 2026-11-09 — then
   delete the marker (and this doc) when the citations are fixed.

## Notes

- The globals-overflow landing (branch
  `work/bug-land-codegen-globals-subscript-store-2`, merge 744f60a84) swept
  the ratchet for what IT deleted: its one gained citation
  (bugs/CODEGEN_none_literal_unboxed_positions.md pointing at the globals doc
  this landing removed) was rewritten to name commit d1dc1b738 instead. After
  that sweep the only entries above the ceiling are the two pre-existing ones
  here.
- The ratchet's stale-ledger note (`docs/tagged_generator_mixed_type-box.md:
  0 (baseline 1)`) is advisory, not a failure; it was left alone deliberately
  so this landing does not bank the two FORMAL entries into the baseline.
