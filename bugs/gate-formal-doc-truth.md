# GATE: formal-doc-truth red on master — drifted fire_runtime.h line-span citations

Found 2026-12-15 while landing `bug-codegen-bytes-percent-c-operand-misr`
(the landing's own census repair is unrelated to this; see Status below).

**Job:** `formal-doc-truth` (`tools/suite.py`, registered with NO
`expect=`/`disabled=` marker, so the gate expects it green).

## What was run

`python3 test_formal_doc_truth.py` on a pristine `git archive master`
export (master `594fc890f`):

    doc truth: PASS=478 FAIL=39

After the bytes-%c landing (which repairs 6 of those 39 — the stale
FORMAL.md census figures — via `test_runtime_header_scan.py --fix`):

    doc truth: PASS=484 FAIL=33

## What was seen

The remaining 33 failures are ONE drift: six line-span citations point at
stale lines of `runtime/fire_runtime.h`, in two mirrored places —
`doc/ABI.md` and the `CITATION_LINES` table in
`test_formal_doc_truth.py` itself. Every one is a uniform +12:

| citation | says | live |
|---|---|---|
| `exc_setjmp_note` | 921 | 933 |
| `exc_wrap_note` | 922 | 934 |
| `mojo_raise_decl` | 929 | 941 |
| `exc_type_decls` | 942-944 | 954-956 |
| `exc_pending_decls` | 1050-1052 | 1062-1064 |
| `coroutine_boundary_comment` | 1023-1049 | 1035-1061 |

(plus each mirrored twice more as "--fix rewrites ... back" cross-checks).

The anchor `setjmp is emitted directly` sits at line 921 in `21f312352`
and at 933 from `337b7c378` on: twelve lines entered the header before
that block in the a20n494/a20n496 landings and every later header commit
kept the shift, while the citations were never re-pointed. The failure
lines themselves say who owns the fix: "`--fix` owns this".

This is a RECURRENCE of the class `829c57a8a` fixed the same morning
(there: three lines of drift in the exception-stack/cleanup-thunk block;
the sanctioned fixer re-pointed the citations, the job went green
517/0, and `bugs/gate-formal-doc-truth.md` was deleted with the fix).
The drift since then was simply never re-pointed.

## Expected

`python3 test_formal_doc_truth.py` green (PASS, FAIL=0), as the markerless
registration in `tools/suite.py` asserts.

## Next step

Run the sanctioned fixer and verify:

    python3 test_formal_doc_truth.py --fix     # re-points doc/ABI.md + CITATION_LINES
    python3 test_formal_doc_truth.py           # expect PASS, FAIL=0
    python3 tools/suite.py formal-doc-truth    # the registered job

The fixer rewrites ONLY the citation figures (it reported "2 citation
file(s) rewritten from the header anchors" on a dry run against a
disposable master export; the census figures in FORMAL.md are owned by
`test_runtime_header_scan.py --fix` and are already current). Review the
two-file diff, then delete this doc in the same commit per the bug-doc
rule. If the job must stay red until some lane's header work settles,
register it the sanctioned way instead (`expect='<why>'` with a reason,
or `disabled='bugs/<doc>.md'`) — a markerless red is the failure mode
this doc exists to end.

## Status

- 2026-12-15: filed by the bytes-%c landing lane. Measured on pristine
  master `594fc890f` (39 fails) and on the landing tip (33 fails, the 6
  census ones repaired there); `--fix` dry-run on a disposable export
  confirmed the next step clears all 33. Not fixed in the landing
  commit: the citation drift is a different area (doc/ABI.md + the
  doc-truth test's own table) from that task's claim, and no worker
  holds a claim on it.
