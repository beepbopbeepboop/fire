# GATE: the doc-refs ratchet is RED on master — a LAND doc cites a doc its own lane DROPped today

Found 2026-12-10 while replanning
bugs/hard/FORMAL_PEP750_tstring_proof_model.md (this lane touched none of the
files below; the red predates its commits).

## What was run

    python3 tools/dangling_doc_refs.py --ratchet

## What was seen

Exit 1, one file over its ceiling:

    bugs/LAND-formal-x86-endtoend-memory-ceil-4.md: 1 (baseline 0) —
    LAND-formal-x86-endtoend-memory-ceil-3.md

The citation is line 5 of that doc, the LAND template's own "**Original
work:**" sentence: "Fix the bug in
bugs/LAND-formal-x86-endtoend-memory-ceil-3.md at its ROOT CAUSE." The cited
doc was deleted by 899e06a32 ("DROP work/bug-land-formal-x86-endtoend-memory-ceil-3:
obsolete; master already adjudicated this work (077fc9afd)"), today, before
this lane's first commit; the baseline in tools/dangling_refs_baseline.py
still says 0 for the citing file.

## What was expected

The ratchet green — its whole contract is that "the corpus of dangling
citations can only shrink" (CLAUDE.md, `## Bug docs`). The `doc-refs` job in
tools/suite.py carries NO `expect=` marker (checked at registration,
tools/suite.py ~L2267), so this red FAILS the registered job rather than
being absorbed, and the gate stays red until the citation is fixed.

## Exact next step

One-line edit, easy class: in
bugs/LAND-formal-x86-endtoend-memory-ceil-4.md line 5, rewrite the citation to
name the BUG rather than the deleted doc's path — the DROP's own reason is the
symptom-naming the ratchet asks for ("name the BUG (its symptom, or the commit
that fixed it)"): the work was adjudicated obsolete on master by 077fc9afd and
the branch dropped by 899e06a32. Then re-run
`python3 tools/dangling_doc_refs.py --ratchet` (green) and commit. Do NOT
raise the baseline: the ceiling exists to make gains like this fail, and one
intentional exception is how the ratchet stops meaning anything.

## Notes

- The landing lane that DROPped ceil-3 is active in this area (master tip
  04a551cf7 integrates the ceil-3 landing), so whoever picks this up should
  check `python3 /Users/mrs/net/chatgpt/claude/mojo-reference/tools/control.py claims`
  first and coordinate rather than race the lane's own cleanup.
- Not filed as a part of the PEP 750 replan: different subject, different lane,
  and the fix touches a LAND doc the replan lane does not own.