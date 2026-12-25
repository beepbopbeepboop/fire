# TOOLS: `dangling_doc_refs.py --skip PATH` crashes in argparse

## What I ran
`python3 tools/dangling_doc_refs.py --skip nonexistent.txt` (while trying to
preview the ratchet excluding one path).

## What I saw
The option dies before the walk starts:

    File ".../argparse.py", line 1234, in __call__
        items.append(values)
    AttributeError: 'tuple' object has no attribute 'append'. Did you mean to use a 'list' object?

## Cause / expected
`tools/dangling_doc_refs.py::main` registers the repeatable `--skip` action
with `default=()` (near line 1199). argparse's `append` action calls
`.append(...)` on the existing namespace value, so a tuple default fails on
the first supplied `--skip`. The neighbouring `--doc` option uses
`default=None` and normalizes afterwards; `--skip` should use a list default
(or the same None-then-normalize pattern) so the repeatable option works.

## Next step (exact)
Change `default=()` to `default=[]` on `--skip` in
`tools/dangling_doc_refs.py::main`, and add a test to
`test_dangling_doc_refs.py` that invokes `--skip` on a path and asserts it
does not crash. Quick check:
`python3 tools/dangling_doc_refs.py --ratchet --skip nonexistent.txt`
should exit 0 on this tree without a traceback.
