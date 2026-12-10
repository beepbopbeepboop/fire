# Gate: formal-admitted is red on master (when actually run)

**Job:** `formal-admitted`. Found while fixing `formal-sweep-truth`
(2026-12-09, branch `work/fix-gate-formal-sweep-truth`); not filed by a gate
ledger entry, because at the 977999923c gate the job appears to have been
served a replayed PASS (`checked_run.py`): run fresh, it fails on unmodified
master HEAD `e43cf3e46` exactly as it fails with the sweep-truth fix applied
(verified both ways, identical 8 failures).

**Two states:** this doc exists = the job is red when run and this is the work.
Delete it when the job is green on master. (No `disabled=` marker was added by
the finder — registration is the integrator/controller's call.)

Reproduce: `python3 tools/suite.py formal-admitted` (69s, exit 1;
`python3 test_formal_admitted.py` directly shows the same 8 FAILs).

## The 8 failures (measured 2026-12-09 on HEAD e43cf3e46)

1. `the modelled surface covers what the tree spells` — tree reads
   `subprocess.` values `CalledProcessError, CompletedProcess, run` that
   nothing answers; message says record in `_SUBPROCESS_VALUE_ABSENT` or fix
   the module-state gap (`FORMAL_module_state_no_storage.md (deleted)`).
2. `every admitted contract has a truth row` — 88 admitted contracts with no
   truth row (`asyncio.*`, `heap._*_admitted`, `runtime_helpers.mojo_list_*`,
   `sqlite3.*`, `strings._sb_*`, `types.*Type`, ...).
3. `the Lean library's trust counts are pinned` — `lib/` now contains `Char`
   literals (`'r'`/`'s'`/`'a'` in `lib/Extern.lean:273-288`,
   `lib/ProofLib.lean:1054-1078`, from the PEP 750 merge `e3a1c653bf`),
   making `formal/admitted.py::lean_code_regions`' character-literal branch
   reachable; the check demands the prime-vs-literal resolution be verified
   against the file before trusting the census. (Census numbers themselves
   still pass in the same run: site counts, attribution and the source-half
   census all agree — so this looks like a "convert the ban into a pinned
   resolution check" fix, following the prime-name precedent in the same
   file. This one failure shares the sweep-truth root cause merge.)
4. `FORMAL.md's inventory is the census` — FORMAL.md §7 says 19 admitted
   contracts; there are 107.
5. `truth` — hostmod contract texts (`fractions`, `heap`,
   `runtime_helpers`, `sqlite3`, `strings`, `types`) do not say status 125 is
   RESERVED by this tree / inside 0..255.
6. `counts` — `ADMITTED_COUNTS` has no rows for `asyncio` (3), `fractions`
   (0), `heap` (12), `runtime_helpers` (8), `sqlite3` (21), `strings` (10),
   `types` (34).
7. `subprocess` — `spctor: the image did not build`.
8. `subprocess-surface` — `spsurf-x86_64-run: the image did not build`.

## Next steps

- Failures 2, 4, 5, 6 are one piece of work: give the 88 contracts truth rows
  (or record why not), add the `ADMITTED_COUNTS` rows, and republish
  FORMAL.md §7's admitted-contract count from the census (107).
- Failure 1: decide `_SUBPROCESS_VALUE_ABSENT` entries vs fixing the
  module-state gap; failures 7-8 (`subprocess` image builds) may share that
  cause — check them together.
- Failure 3: verify `lean_code_regions` resolves `'r'` etc. as literals and
  the 5 prime-ending declaration names still resolve (the same run's
  attribution/source-half PASSes are evidence it does), then replace the
  reachable-branch ban with a pinned check on the new literals.
- First-bad commit not bisected: the gate's replay cache masked the job, so
  there is no clean last-green/first-red pair. Bisect with `--no-cache` runs
  if the split above needs it.
