# GIR self-host worklist part 7 part 3: close part 7 once both probe verdicts are `identical`

Split from `bugs/hard/GIR_selfhost_worklist-part7.md` (hard). Parts 1 and 2 put part 7's two landed
fixes under the self-hosted probe: part 1 the by-name padding half of `_gen_stmt_ExprStmt`
(`tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py`), part 2 the
`print(..., file=sys.stderr)` arm of `_gen_print`
(`tools/pydiff_corpus/funcs/42_print_file_stderr.py`). This part is the bookkeeping that closes the
chain; no generator code is left to change once their verdicts are in.

## Goal

Delete part 7 and its two parts in one commit once funcs/26, funcs/41 and funcs/42 each probe
`identical` against the built self-hosted binary, and leave no dangling citation behind.

## Acceptance

- The three probe verdicts are `identical` and are named in the closing commit message (the
  commands are parts 1 and 2's Done-when lines; do not re-run them without the integrator's binary).
- `bugs/hard/GIR_selfhost_worklist-part7.md`, `bugs/hard/GIR_selfhost_worklist-part7-part1.md` and
  `bugs/hard/GIR_selfhost_worklist-part7-part2.md` are `git rm`'d in that same commit — a fully fixed
  bug's doc is deleted, per `CLAUDE.md` `## Bug docs`, not left with a Status history.
- `bugs/hard/README.md`'s row `` | `GIR_selfhost_worklist-part7.md` | see doc | workers | `` is
  removed, and every other citation of the three paths (`grep -rn
  "GIR_selfhost_worklist-part7" --include=*.py --include=*.md .`) is rewritten to name the bug
  (keyword-name erasure on the self-hosted compiled path) or deleted.
- `test_gir_selfhost_worklist_part7.py` and `test_gir_selfhost_worklist_part7_part2.py` STAY in the
  tree as the pins, with their docstrings keeping the provenance the deleted docs carried (they are
  not registered in `tools/suite.py`, like the other self-host probe tests); likewise the two corpus
  programs and their `tools/pydiff_ok.txt` lines.

## Done when

`python3 tools/dangling_doc_refs.py --ratchet` exits 0 after the deletions (file
`tools/dangling_doc_refs.py`, command as given; it is the `doc-refs` gate job). This part is blocked
until parts 1 and 2 have each recorded `identical`; if either is still open, stop and report that
instead of deleting a doc whose work is not finished.

## Notes

- Do not delete the two test files or the corpus programs to make the ratchet quiet: they are the
  only observables of the two fixes, and deleting them would put the defects back to unobserved.
- `bugs/hard/GIR_selfhost_worklist.md`'s SPLIT line keeps naming part 7 — do not edit that parent
  worklist here; its own closure is a separate doc.
