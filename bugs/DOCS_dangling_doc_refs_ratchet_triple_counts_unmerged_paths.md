# DOCS: the doc-refs ratchet counts an unmerged path once per index stage, so a conflict resolution shows a phantom citation gain

`tools/dangling_doc_refs.py --ratchet` (the `doc-refs` gate job) reads the
candidate files with `git ls-files -z` in `candidates()`. For a path in the
UNMERGED state (a resolved-but-not-`git add`ed conflict, `UU`/`AA`/...), git
lists the path once per index stage — up to three (base, ours, theirs). The
walk then scans that file up to three times and its dangling-citation count
multiplies by the number of stages, so `--ratchet` reports a GAIN the content
does not contain.

## What I ran, what I saw (2026-12-12, branch `work/bug-mid-formal-eval-eq-mojo-bridge-red-o-12`)

After resolving a `git apply --3way` conflict in `test_formal_eval_eq_mojo_bridge.py`
in the working tree but before `git add`ing it, and with one of my own bug docs
deleted in the same tree:

    python3 tools/dangling_doc_refs.py --ratchet
    # ratchet: 1 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
    #   test_formal_eval_eq_mojo_bridge.py: 6 (baseline 2) — ...

The file's two real citations (both pre-existing, at their ceiling) were each
listed three times in the census (`--json`: the same `doc@lineno` three times
over — the file was scanned three times). On the identical content, with the
file staged (`git add`, clearing the unmerged state), the ratchet went green
with no ledger change.

## What I expected

The census is per FILE: "a check that answers differently for two checkouts of
one commit is not a check" (the tool's own `candidates()` docstring). The
committed content was unchanged throughout; only the index state differed, and
the verdict differed. A worker resolving a conflict who runs the gate check
before staging sees a red that their change did not cause — and the tool's own
remediation text suggests `--write-baseline`, which would bank the phantom
counts into the ledger.

## Next step

Deduplicate the candidate list in `candidates()` — the return is a list of
paths; `sorted(set(names))` (or `dict.fromkeys`) over the `git ls-files` output
makes the walk answer per file regardless of index state. The directory-walk
fallback already yields unique paths. Pin: a planted-corus case in
`test_dangling_doc_refs.py` with the same path counted once — or, simpler, a
unit test that `candidates()` has no duplicate entries (the existing negative
controls stay as they are).

Workaround until fixed: `git add` the resolved paths before running
`--ratchet`; a red naming one file whose census lists identical `doc@lineno`
entries two or three times is this bug, not a citation gain.