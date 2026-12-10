# FORMAL x86_64: cross-module calls with defaulted arguments are refused

**Found by:** `test_formal_admitted.py`, group `subprocess-surface`, on
`--backend=x86_64` (2026-12-10, branch `work/bug-gate-formal-admitted-2`).
The gate job `formal-admitted` reports `spsurf-x86_64-run: the image did not build`.

## What I ran

    printf 'import subprocess\n\ndef main() -> int:\n    return subprocess.run(["./x"], capture_output=True, text=True, timeout=120, cwd="/tmp", check=True)\n' > r.mojo
    python3 fire.py build --formal --no-prove --backend=x86_64 -o r.aout r.mojo

## What I saw

    build: call subprocess.run(): 1 argument(s) for 14 parameter(s), which
    subprocess published it as `CompletedProcess * run (int64_t, ...)`, and
    'capture_output', 'text', 'timeout', ... have a default that only the
    callee's DECLARATION carries. ... Pass the argument explicitly.

The same program builds and runs on `--backend=arm64` (exit 0).

## What I expected

Both backends build the same program. A cross-module call that omits
defaulted arguments should materialize the callee's default expressions on
x86_64 as arm64 does, or the x86 refusal should not fire on a call the arm64
path accepts.

## Where

- `formal/model/calls.py` (the refusal text, ~L4090-4161): a deliberate
  refusal for a cross-module call whose defaulted parameters the caller cannot
  read. It says "Pass the argument explicitly" or "link by IMPORT".
- The tree spells `subprocess.run` with 2-5 keywords at 547 call sites, so
  "pass every argument" is not a workaround the tree can use.

## Next step

1. Find where arm64 fills a cross-module default (grep the arm64 call lowering
   for the manifest `default` entries) and confirm it reads the value from the
   published manifest rather than the source.
2. Make the x86_64 call lowering do the same, then remove the refusal for the
   defaulted case only (keep it for a missing required argument).
3. Regression: `test_formal_admitted.py`'s `subprocess-surface` group on
   x86_64 (or a smaller `r.mojo` above, built with `--backend=x86_64`).

Not fixed in `work/bug-gate-formal-admitted-2`: this is the x86 backend, not the
admitted-contract model.
