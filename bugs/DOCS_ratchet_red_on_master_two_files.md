# DOCS: the doc-refs ratchet is red on master for two citations that predate this branch

**Area:** `tools/dangling_doc_refs.py --ratchet`, and the two files it names.
**Jobs:** `doc-refs` is red; `doc-refs-ratchet-regress` is red too, because its
first assertion requires the ratchet to exit 0, so none of its own pins run.

Found while landing the emitted-C clang compatibility
(`bug:CODEGEN_cross_arch_dylib_generic_instances_unlinked-part3-part1-part1`).
Nothing in that landing touches either file; the output is byte-identical with
and without that branch's own doc deletion.

## What I ran

    python3 tools/dangling_doc_refs.py --ratchet; echo rc=$?

## What I saw

    ratchet: 2 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
      <the colon-fanout finding doc>: 1 (baseline 0)
      test_suite_formal_receiver_spelling_regression.py: 1 (baseline 0)
    rc=1

(The tool prints the missing stem after the dash; the two stems are elided here
on purpose, because writing them in this doc would make THIS doc a third
citation of a document that does not exist — the same false positive as cause 1
below. The first file's path is elided the same way now: that doc has left with
its fix, so spelling it here would be a citation of a doc that does not exist.)

Same output at `988191f9d` ("integrate fix-proof-bug-gate-formal-shlex") before
and after the part-1 doc deletion, so both are pre-existing on master.

## Why, per file

1. The colon-fanout finding doc — since deleted with its fix: REF's character
   class now carries the `:` of the fanout-item spelling, so the extraction
   hole is closed — showed the extraction hole with a fenced example that
   contained a `bugs/`-prefixed `.md` path for a document that did not exist
   (the example name is `LAND-x`). The ratchet read that example as a live
   citation of a deleted doc, so the doc whose subject was the ratchet's
   blindness was itself a ratchet red.
2. `test_suite_formal_receiver_spelling_regression.py:5` still cites the gate
   doc that the landing commit `8a9207a11` ("integrate
   bug-gate-formal-receiver-spelling") deleted. That landing skipped the second
   half of a doc deletion — retargeting the citations — which is exactly the
   failure mode CLAUDE.md's `## Bug docs` section describes.

## Consequence

`make check` cannot be green: `doc-refs` fails, and
`test_doc_refs_ratchet_regress.py` dies at

    assert result.returncode == 0, f'ratchet red after ...'

before it ever executes its own citation pins. Any worker whose change needs
those jobs green (or whose change edits one of the pinned documents) is blocked
until these two are fixed.

## Exact next step

- (2) is a one-line fix in that test file: rewrite line 5 to name the BUG (its
  symptom or the commit `8a9207a11`) instead of the deleted doc path, the same
  retarget its own landing did for other files. It belongs to the
  `gate:formal-receiver-spelling` lane, which is why it is filed here rather
  than edited.
- (1) landed with the finding doc's own fix: REF now extracts the `:` spelling
  (the fanout-item citation family), the census counts the per-item pins, and
  the ledger carries their raised ceilings. The doc left with the fix.
- Do NOT `--write-baseline` these two rows without that reasoning: it would
  bank a hole the open doc exists to close.
