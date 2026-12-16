# SUITE: wrapped `bugs/` paths in `.md`/`.py` are invisible to `find()`

**Area:** tools/dangling_doc_refs.py
**Filed:** 2026-12-15, while fixing the `.mojo` dangling-walk finding.

## What was run

The `.mojo` fix settled the wrapped-line class by skipping a bare match whose
previous physical line ends mid-way through a `bugs/` path (so a wrapped tail
is not falsely reported as a bare citation). A diagnostic that instead joins
continuation lines over every tracked `.md`/`.py` candidate (stripping a
comment leader from the next line) compared against the current line-by-line
`find()`.

## What was seen

Current line-by-line `find()` reports 537 prefixed dangling citations;
joining continuation lines reports 815 — roughly 278 pre-existing wrapped
citations across 95 `.md`/`.py` files are currently invisible. Examples include
`compile_stdlib.py` (a path split after `bugs/CODEGEN_comptime_bracket_` with
the rest on the next line), `fire_compiler.py`, `formal/model/*.py`,
`test_gimple.py`, and many backend files. The wrapped citation's first line
has no complete `bugs/` path, so `REF` misses it; the second line has only the
tail, so it is not a prefixed citation either. Some of the existing
`BARE_BASELINE` entries were in fact orphaned wrapped tails (the `.mojo` fix's
skip drops 8 stale entries and lowers 5 counts under `--write-baseline`).

Joining globally would raise the ratchet baseline by hundreds of citations in
one change, so the `.mojo` fix deliberately did not do that; the wrapped-line
decision for `.md`/`.py` remains open.

## What was expected

A wrapped citation of a deleted doc in a `.py` docstring/comment or `.md`
paragraph should be visible to the census/ratchet, and a wrapped citation of a
live doc should resolve rather than be counted as a bare tail. The tool's
line-based `find()` does neither for wrapped prefixed paths.

## The exact next step

1. Owner decision: either join continuation lines in `find()` for all
   suffixes (exposing the ~278 citations across 95 files, which then need
   retargeting or a deliberate `--write-baseline` raise), or keep the
   line-based walk and accept that wrapped prefixed citations stay unseen.
2. If joining: implement one shared helper used by `find()` (and keep
   `bare_find()`'s skip or replace it with the joined resolution), retarget
   the exposed citations in a sweep, then run `--write-baseline` and commit
   the regenerated ledger.
3. Add a planted-corpus regression next to
   `test_dangling_doc_refs.MojoCitationsAreWalked` for a wrapped prefixed
   citation of both a dangling and a live doc, and run
   `test_dangling_doc_refs.py` plus `--ratchet`.
