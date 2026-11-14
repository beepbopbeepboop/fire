# DOCS: a landed fix left a stale bug-doc citation that trips the doc-refs ratchet

Found 2026-11-14 while replanning
`CODEGEN_selfhost_link_two_unqualified_calls`; unrelated to that doc.

## What I ran

```
python3 tools/dangling_doc_refs.py --ratchet
```

## What I saw

```
ratchet: 1 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
  test_selfhost_closure_parses.py: 1 (baseline 0) — <part-3 doc of the
  CODEGEN_dict_slot_reads_refuse_compiler_sources bug, deleted by bc683f4e4>
```

`test_selfhost_closure_parses.py:19` says its controls come from the already
deleted part-3 doc of
`CODEGEN_dict_slot_reads_refuse_compiler_sources.md` (the path is the exact
one the ratchet names). That part-3 doc was deleted by the commit that fixed
it (`bc683f4e4`, "parser: accept keyword names in trait/assign contexts and
lambda params"), which also added `test_selfhost_closure_parses.py`. The
citation and the deletion landed in the same commit, so the test comment now
points at nothing.

## What I expected

`--ratchet` exits 0: no file gains a dangling bug-doc citation. A doc deleted
with its fix has to be un-cited in the same commit (CLAUDE.md, "Deleting a doc
has a second half, and it is the half that gets skipped").

## Exact next step

In `test_selfhost_closure_parses.py:19`, replace the deleted-doc path with a
citation of the BUG or the fixing commit (for example "Controls from the
`CODEGEN_dict_slot_reads_refuse_compiler_sources` fix (bc683f4e4)"), or delete
the sentence if the path was all it said. Do not raise
`tools/dangling_refs_baseline.py` for this file: the citation is stale, not
deliberate.

## Done when

```
python3 tools/dangling_doc_refs.py --ratchet
```

exits 0.
