# DOCS: `dangling_doc_refs.py` cannot see a gate doc named with a fanout `:`

**Area:** `tools/dangling_doc_refs.py` (the census and the `--ratchet`).
Not a gate job: the `doc-refs` check runs green while the hole is open.

## What I ran

    python3 - <<'EOF'
    import re
    REF = re.compile(r'bugs/((?:hard/|consolidated/)?[A-Za-z0-9_][A-Za-z0-9_./+-]*\.md)')
    print(REF.findall("see bugs/gate-bootstrap-stage2-dumps:fire_main.py.md and bugs/LAND-x.md"))
    EOF

## What I saw

    ['LAND-x.md']

The `bugs/gate-bootstrap-stage2-dumps:fire_main.py.md` citation is not extracted
at all. The same is true of the whole spelling family the gate ledger generates
for a fanout ITEM: `bugs/<fanout>:<file>.md` (`tools/suite.py` has a `_split`
that keys on that `:` — see the comment near line 7490 — and
`bugs/gate-bootstrap-stage2-dumps:*.md` docs were auto-filed by it at
`c0182fd365`).

## Why

`REF`'s character class after `bugs/` is `[A-Za-z0-9_./+-]`, which excludes
`:`; the `\.md`-suffixed match therefore never starts at the `:` spelling, and
the walker silently drops the citation. Consequence: a per-item gate doc can be
cited by any file with no ceiling, no `--ratchet` failure and no census row —
exactly the "surviving-citation" failure mode the module's own docstring says
the BARE_REF half exists to end.

Measured on this tree 2026-12-12 while adding
`FIRE_MAIN_DOC = 'bugs/gate-bootstrap-stage2-dumps:fire_main.py.md'` to
`test_bootstrap_stage2_dumps_skip.py`: `python3 tools/dangling_doc_refs.py
--by-file` reports that file at 4 citations both before and after the addition,
and `--ratchet` prints "no file gained a citation".

## What I expected

The addition to move the file's count from 4 to 5 (the doc was deleted with its
gate red, so it is exactly the class the census counts), or a census row naming
it.

## Exact next step

Let the class include `:` and re-measure — the change is one character in `REF`:

    REF = re.compile(r'bugs/((?:hard/|consolidated/)?[A-Za-z0-9_][A-Za-z0-9_./+:-]*\.md)')

Then, in the same commit, `python3 tools/dangling_doc_refs.py --write-baseline`
and read what moved: several files cite these item docs deliberately (the pins
that assert their ABSENCE — `test_bootstrap_stage2_dumps_skip.py`'s
`DELETED_DOCS`, `test_bootstrap_stage2_dumps_t_print.py`'s `STALE_DOC` /
`FIRE_MAIN_DOC`), and those are "the doc was deleted" citations the module's
`deleted_convention` skip is supposed to exempt. If that skip does not cover
them, the baseline grows by a small, hand-checkable number rather than being
left blind.
