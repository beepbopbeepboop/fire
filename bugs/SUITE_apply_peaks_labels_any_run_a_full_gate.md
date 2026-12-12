# `suite.py --apply-peaks` writes "a full `gate`" into MEASURED_RUN for ANY log

**Job:** none (tooling), hit while fixing the gate type-string-ratchet
(commit 90d612826).
**Symptom:** a one-job run rewrites the whole table's provenance sentence as
"a full `gate`, <date>, master <sha>" — a claim about a run that never happened.

## What I ran

    python3 tools/suite.py --no-cache type-string-ratchet
    python3 tools/suite.py --apply-peaks build/suite.log --dry-run
    python3 tools/suite.py --apply-peaks build/suite.log

## What I saw

`--dry-run` correctly listed one trusted row:

    type-string-ratchet    0.05 (estimated) -> 0.2 GB measured

but the real run also rewrote `MEASURED_RUN` (tools/suite.py, near line 455)
from the recorded "a 10-job targeted run ... not a full gate" to:

    MEASURED_RUN = ('a full `gate`, 2026-12-12, master 9104daad3, per-job peaks
                    from the run log (--apply-peaks)')

`build/suite.log`'s own first line says
`suite: tools/suite.py --no-cache type-string-ratchet` — one test, not the gate.

## Why it matters

`MEASURED_RUN` is the provenance of every row in `MEASURED_PEAK_GB`, and the
comment above it says a measurement with no run attached is a rumour. A tool
that stamps "a full gate" on a single-job log turns the table's provenance into
exactly that rumour, and the next `--apply-peaks` from another partial run
keeps restamping it, so the lie is sticky.

## What I expected

The provenance sentence to name the run that produced the log, or to be left
alone unless the log IS a full gate. `apply_peaks` (tools/suite.py:1484) sets
`run_label` unconditionally when the CLI passes none (line ~1516), reading only
`git HEAD`/`date`; it never looks at line 1 of the log (the command) or at how
many tests the run had.

## Exact next step

In `apply_peaks`, derive the label from the log instead of assuming:
read the `suite: <argv>` line and the test count from the same header the
`git HEAD`/`date` fields come from, and emit e.g.
"`tools/suite.py --no-cache type-string-ratchet`, 1 test, 2026-12-12, master
9104daad3" — or accept `--run-label` and refuse to write without one when the
log's argv does not contain `gate`. Add a case to `test_suite.py` pinning the
label for a one-test log (the estate-style fixture logs it already builds).
