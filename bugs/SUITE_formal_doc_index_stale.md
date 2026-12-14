# SUITE formal doc index: `suite-self-test` is red — the generated queue block in `bugs/OPEN_WORK.md` is stale

**Job:** `suite-self-test` (its `test_the_formal_doc_index_is_current` check runs `tools/formal_doc_index.py --check` and compares the rendered block with `bugs/OPEN_WORK.md` byte for byte).
Filed 2026-12-13 by the replan of `bugs/hard/QA_formal_postcheckin.md`, which ran the check and did not fix it: the fix is mechanical and outside that replan's scope.

## What was run, what was seen

On master `b48c18f3b`, 2026-12-13:

    python3 tools/formal_doc_index.py --check

exits 1 with

    FAIL  formal doc index: the block in bugs/OPEN_WORK.md is stale — a document was added or deleted, or an area or a title moved. Run `python3 tools/formal_doc_index.py --write`.

The rendered diff: the `FORMAL_arm64_instruction_coverage` row moved — the generated block places it under `bugs/hard/` in the `formal/arm64_proof_gen` section while `bugs/OPEN_WORK.md` still lists it under `bugs/xhard/` — and the document total fell 32 -> 31, so documents were added, deleted or moved without regenerating. Expected: `--check` exits 0.

## Exact next step

    python3 tools/formal_doc_index.py --write
    python3 tools/formal_doc_index.py --check   # now exit 0

and commit `bugs/OPEN_WORK.md` alone — the QA lane's `ed3bea09d` did exactly this for the seq2 replan docs. Two notes: the CLAIMED BY column is derived from `tools/control.py`'s registry at run time, so whoever runs `--write` bakes in their registry view (the tool's design, not a defect); and the check goes stale again on the next doc add/delete, which is what it exists to say — run `--write` in the same landing as any doc change, as the QA lane's `ed3bea09d` and this replan's own docs demonstrate.

The `suite-self-test` job is red for a second, unrelated cause on the same date — the estate check naming 12 undeclared test files (fixed 2026-12-13 by lane a20n197: eight registered in `check`, four declared with measured reasons in `test_suite.py`'s `UNREGISTERED`, the estate row then reading 0 undeclared). This doc is only the index row; the job goes green when this row also lands.

## Done when

`python3 tools/formal_doc_index.py --check` exits 0.
