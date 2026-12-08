# SUITE: the doc-refs ratchet counts fixture paths inside `tools/test_swarm_rescue.py`

Found 2026-12-08 while checking this worktree's tree state.
`python3 tools/dangling_doc_refs.py --ratchet` exits 1 with:

    ratchet: 1 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
      tools/test_swarm_rescue.py: 12 (baseline 0) — five fixture stems
        (CODEGEN_foo, CODEGEN_foo_v2, alpha_beta_gamma_x, gimplerunner,
        unrelated_thing)

`tools/test_swarm_rescue.py` (added by master commit `8f5499c6a`, "the
dead-work survey") is a unit test whose fixtures are literal doc paths that do
not exist by design (for example a `bugs/CODEGEN_foo` path with a `.md`
extension). The scanner treats every `<stem>.md` token as a citation, so
twelve fixture strings are counted as dangling citations and the registered
`doc-refs` job (category `check`, `tools/suite.py:2202`) is red on a clean
master.

## What was expected

A tree with no deleted-doc citations passes `python3
tools/dangling_doc_refs.py --ratchet`. Test fixtures that name hypothetical
docs are not citations of docs that were deleted.

## Exact next step

Teach the scanner (or its per-file walk) to ignore doc-path literals in
`tools/test_*.py` fixture code — or, if that is too broad, add
`tools/test_swarm_rescue.py` to the named exemption the scanner already keeps
for deliberate citations, with the reason "unit-test fixture paths". Then
`python3 tools/dangling_doc_refs.py --ratchet` must exit 0 and
`python3 tools/suite.py doc-refs` must pass. Do not simply raise
`BASELINE['tools/test_swarm_rescue.py']`: that locks twelve non-citations in
as debt and hides the next real one in the same file.

Nothing in this worktree changed the file; the failure is inherited from
master `8f5499c6a`.
