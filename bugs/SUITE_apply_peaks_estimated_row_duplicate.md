# --apply-peaks appends a duplicate row for a job whose table row is `estimated`

**Area:** `tools/suite.py` (`apply_peaks_to_source`), the gate's peak table.
**Filed from:** the review landing of gate-type-string-ratchet, 2026-12-31.

## What I ran

On the review branch of gate-type-string-ratchet, after the job's first
measurement since its re-enable:

    python3 tools/suite.py type-string-ratchet          # 1 passed, peak 0.2 GB
    python3 tools/suite.py --apply-peaks build/suite.log

## What I saw

The run reported PEAK DRIFT (table said `(0.05, 'estimated')`, the run
measured 0.2 GB). `--apply-peaks` appended a new row at the end of
`MEASURED_PEAK_GB` — `'type-string-ratchet': (0.2, 'measured')` — but
left the old `'type-string-ratchet': (0.05, 'estimated')` row in place
about 130 lines above it. The dict literal then holds TWO rows for one
job; the old one is dead source (Python keeps the last key), but it reads
as a live claim that the job is estimated at 0.05 GB.

## What I expected

`apply_peaks_to_source`'s own docstring: "An existing row has its number
and provenance rewritten in place, keeping its trailing comment; a new row
goes in just before the dict's closing brace". The existing row should have
been rewritten in place, not duplicated.

## Cause

The row-matching regex in `apply_peaks_to_source` (~line 1562) matches only
the `measured` and `derived` provenances:

    row = re.compile(r"^(\s*'" + re.escape(name) + r"':\s*)\([0-9.]+,\s*"
                     r"'(?:measured|derived)'\)", re.M)

An `estimated` row fails that match and falls to the append branch. The
existing apply-peaks test (`test_suite.py`, the
`--apply-peaks: the log's peaks into MEASURED_PEAK_GB` section, ~line
8286) builds its synthetic table from `measured`/`derived` rows only, so
the gap is unpinned — this is not intended behavior.

## Recurrence

Three `estimated` rows remain in the table (`runtimere`, `globcompiled`,
`tsolve`); each grows a duplicate the next time its job is measured and
the drift is applied.

## Next step

Widen the regex alternation to `(?:measured|derived|estimated)` — the
sub already rewrites the provenance to `'measured'` and keeps the trailing
comment — or delete the old row explicitly in the same surgery. Pin it in
the apply-peaks test with an `estimated` row in the synthetic source:
one row per job after the rewrite, provenance `measured`, trailing
comment preserved.

(The one instance hit on the review branch was cleaned by hand in the
same landing — dead row removed, its comment carried onto the measured
row, commit "suite: record type-string-ratchet's first measured peak" —
so this doc is about the tool for future runs, not about that row.)