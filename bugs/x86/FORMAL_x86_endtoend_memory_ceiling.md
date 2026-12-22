SPLIT: FORMAL_x86_endtoend_memory_ceiling-part1, FORMAL_x86_endtoend_memory_ceiling-part3. Part 2 (the peak-measurement harness `tools/measure_proof_peaks.py` and its schema test) has landed; its doc is deleted.

# FORMAL: three generated proofs exceed the per-process `-M 6144` memory ceiling

## Symptom, measured

    python3 -m formal.x86_64_endtoend_test   (full run, measured 2026-11-19)
      wide_expr         terminates: FAIL lean exited -6: libc++abi: terminating due to uncaught excep…
      wide_recv         terminates: FAIL lean exited -6: libc++abi: terminating due to uncaught excep…
      list_literal_index  terminates: FAIL lean exited 1: error: (kernel) excessive memory consumption

Three of the thirteen full-run failures (`PASS=68 FAIL=13 of 68`). The first
two die in the interpreter (`lean::memory_exception`, rc -6); the third is the
kernel's own ceiling (`excessive memory consumption`, rc 1). All three are the
same limit: `formal/lean.py` runs every generated proof with
`-M LEAN_MEMORY_MB`, and `LEAN_MEMORY_MB = 6144` (line 291; `-M` applied at
line 315). `list_literal_index`'s run peaked at 6.6 GB — just over.

## Why this is a file property, not machine pressure

The ceiling is per-process and deterministic: two independent full runs of the
same tree produced byte-identical results (the same three failures, the same
counts 53/2/13), and a quiet machine does not change a `-M` rejection. These
are the generated files' proof COST, not the machine's state. The
`formal-x86-endtoend` marker's 2026-10-05 prose already named `wide_recv` as
the known case of this class; the other two are the same class arriving at the
same wall from different proofs.

`list_literal_index` is the newest of the three and got HERE because of the
general step lemma landing (commit `90797f88e`): the old rax-pinned walk used
to take its guard's TRAP arm (JZ → exit(2)) with a wrong ZF, so its success
path was never proved and its cost never paid. With the general
`x86_step_mov_rm64_imm32` the success path now elaborates (the
`x86_set_flag4` simp-set correction in the shift rows, commit `69bcf55b0`,
was the last elaboration blocker), and its per-step `hval` chain — the
47-successor, 26-lemma scale the coverage run reports — peaks above the
6144 MB the runner gives it.

## What the class means for the suite

Until the proofs cost less, these three can be neither `PROVED` nor a counted
hole: the file does not finish elaborating, so no `sorry` is ever counted.
They count in `FAIL=M` (the checked marker number) and nowhere else. Raising
`-M` for the three files is a measurable next data point (`list_literal_index`
needs just ~1 GB more than the current ceiling; `wide_recv`'s earlier
measurement hit the wall at the same 6144 with a longer proof), but the
structural fix is the proof cost: the per-step `hval` facts exist because one
`simp` over the whole chain did not finish in 1500 s on `wide_recv`
(`emit_value_facts`'s docstring records the measurement), so the cost moved
from wall-time to memory, and the three files above are where the memory form
bites.

## Next step

1. Measure each file's peak with a raised `-M` (e.g. `mem_mb=8192` through
   `formal.lean`'s existing parameter) to pin the number each needs.
2. Attack the cost where it is: the `hval` chain's simp set re-normalizes the
   nested `mem_write_bytes` `ite` at every step on the long paths — the same
   term the single-`simp` strategy died on; the per-step facts would be cheaper
   if the addresses they peel were reduced once and named.
3. Re-run the full suite and move the three toward `PROVED` or a counted hole
   as the cost drops; the marker's `FAIL=M` follows the run either way.

## Done when

`wide_expr`, `wide_recv`, and `list_literal_index` elaborate to completion
(`PROVED`, or `PROVED` with a counted hole named), and no generated proof in
the corpus is rejected by the `-M` ceiling.

## Status

- 2026-12-13, branch `work/a20n216-formal-x86-endtoend-memory-cei`
  (base `d0b3d0951`): real partial progress -- this doc's own remaining
  stem (`wide_recv`) gains the pins the earlier round on the unlanded
  branch `work/a20bn-formal-x86-endtoend-me` drafted, adapted to the
  current tree. No heavy Lean run was started; the sole remainder is
  the integrator's alone measurement below. The doc stays open: the
  Done-when above is not met for any of the three stems.
- Ancestor check against this base (prior rounds' pins for THIS doc):
  LANDED here -- the split (`c6d0a7102`), part 2's peak-measurement
  harness (`ec3abeed2`; its same-message twin `90ca2d918` is NOT an
  ancestor and is superseded by `ec3abeed2`, do not land it), part 3's
  per-proof ceiling mechanism + `wide_recv` entry (`467c5bbba`), and
  the over-8GB sibling's root pin (`862df32bf`, that doc's locus, not
  duplicated here). NOT ancestors, dispositions: `65f92a36a`
  (`wide_recv` freshness/ceiling pins, on `work/a20bn-...`) is adapted
  and lands this round (below) rather than cherry-picked, because the
  ceiling file and `PROOF_MEMORY_MB` have since gained the over-8GB
  root tests and the `bigbody_proof` entry (`21bdafe6d`, `e6697b3a0`).
  `32f33a43c` / `46b1db534` (`list_literal_index` entered at 6144 MB
  from a refused record) stay SUPERSEDED by the 2026-12-11
  refused-record decision; do not land them.
- Per-stem disposition on this tree:
  - `wide_expr`: owned by the over-8GB part-4 chain. Its committed
    record (peak 7987 MB, rc 1, 2026-12-10) carries no `text_sha256`
    and measures pre-split text; the fresh alone measurement and the
    FIT/GAP/REFUSED branch are that chain's integrator steps, not
    re-stated here.
  - `list_literal_index`: no longer a memory-ceiling failure. Its
    committed record (rc 1, peak 4813 MB under the 8192 harness limit)
    is a heartbeat exhaustion, owned by
    `bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`;
    its refused record correctly backs no table entry. Nothing in
    this doc's scope remains for this stem until that doc moves.
  - `wide_recv`: this doc's own remaining stem. Its record (peak
    6349 MB, rc 1, ran_at 2026-11-24, wall 2831.49 s, no `error`, no
    `text_sha256`) predates both harness fields and the 2026-12-11
    refused-record policy, so `_pinning_records` exempts it and its
    grandfathered 8192 entry could drift unnoticed. Landed this
    round, in `test_formal_lean_proof_memory_ceiling.py`:
    `test_wide_recv_record_is_fresh` (RED by design until the
    re-measurement: the committed record has no fingerprint),
    `test_wide_recv_freshness_accepts_a_record_of_the_current_text`
    (green; proves the check accepts the current text), and
    `test_wide_recv_ceiling_matches_policy` (green; pins 8192 while
    the record is refused -- asserted equal to
    `proof_ceiling_mb(6349)` as a recorded coincidence, not a
    derivation -- and switches branch-complete to the generic policy
    on a clean record, failing by design if the derived ceiling
    differs). `formal/lean.py`'s `PROOF_MEMORY_MB` comment now names
    these pins.
- Suite memclass (checked, NOT re-classed): `formal-x86-endtoend`
  carries its measured 6.1 GB peak into the `module` class (24 GB,
  3.9x by `--list`, not over-provisioned). No peak is taken from this
  round: the job is a counted `expect=` failure, not a PASSED run,
  so `--apply-peaks` would not trust a peak from it (only PASSED
  runs >= 2 s count), and no record in `formal/proof_memory_peaks.json`
  backs a suite class. Any future move is via
  `python3 tools/suite.py --apply-peaks build/suite.log` from a real
  gate log, or not at all.
- Exact integrator sequence to close this doc (alone on the box; the
  `wide_expr`/`list_literal_index` halves ride their sibling docs'
  own sequences and must land first or in the same landing):
  1. `wide_recv`: `python3 tools/memslot.py --gb 8 --minutes 160
     --label wide-recv-remeasure -- python3
     tools/measure_proof_peaks.py wide_recv` (the harness runs `lean`
     under `-M 8192`; ~47 minutes wall on the recorded run). Commit
     ONLY the resulting `formal/proof_memory_peaks.json` record --
     never hand-written, never re-classed without that measured
     peak -- then take exactly one branch: clean rc 0 makes
     `test_wide_recv_ceiling_matches_policy` apply the generic policy
     (entry at `proof_ceiling_mb(peak)` when it fits under
     `CEILING_MAX_MB`, absence otherwise; a derived value other than
     8192 fails the pin by design, so the re-derivation lands
     deliberately with the `formal/lean.py` comment reworked);
     refused rc != 0 backs no entry whatever the peak, and the
     grandfathered 8192 is re-decided in that commit, not silently.
     Either way the fresh record carries `text_sha256` and a named
     `error` or rc 0, turning `test_wide_recv_record_is_fresh` green
     and naming `wide_recv`'s corpus failure mode under its entry,
     which the current rc-1 record literally does not record.
  2. Rerun the ceiling test file: green on this stem's three tests
     is necessary, not sufficient -- the doc closes only when all
     three stems elaborate to completion per the sibling sequences.
     Only then delete this doc in the same commit, run
     `python3 tools/dangling_doc_refs.py --ratchet`, and regenerate
     any index citing it.
- Verification this round (all under `tools/memslot.py --gb 8`):
  baseline ceiling file 17 passed / 6 failed (the pre-existing
  freshness reds on the sibling stems: `wide_expr` x2,
  `list_literal_index` and `bigbody_proof` freshness against drifted
  emitter text, and the over-8GB root conjunction's two subtests);
  after this round, ceiling file + `test_measure_proof_peaks`:
  45 passed / 7 failed, the seventh being the new wide_recv
  freshness red -- the six pre-existing reds unchanged, none
  introduced elsewhere. The three new tests by name: freshness red
  at the missing fingerprint, the other two green. Suite memclass
  checks (`job_class_covers_its_measured_peak`,
  `job_class_covers_the_peak_the_last_run_recorded`, both
  `--apply-peaks` tests): 4 passed. No emitter, peaks-record or
  `tools/suite.py` change; no memclass re-classed; no harness
  record hand-written.
- 2026-12-14, branch `work/a20n293-formal-x86-endtoend-memory-cei`
  (base `d16cf2106`, HEAD == master at check, clean tree): planning
  round, `CONTROL-STATUS: PARTIAL`. No code, record, table or marker
  change; no Lean measurement started (the alone run is the
  integrator's, and the box was not alone: `tools/memslot.py` showed
  84.0 of 96.0 GB in use with a queue at every check this round).
  Only-new facts; the a20n216 entry above stands except where the
  bare-harness wording below supersedes its step 1.
- Ancestor check this round (`git merge-base --is-ancestor` vs
  master): the a20n216 pins described above as landing that round
  are now on master (`b40809b22`, land `89021f3c4`), so `65f92a36a`
  stays NOT an ancestor -- adapted there, superseded, do not
  cherry-pick it. Also ancestors: a20n226 `entry_ceiling_mb`
  (`b6c731d79`/`c0420eb41`), a20n228 corpus per-stem ceiling
  (`0caa3bc10`/`4d524a8d6`), a20n229 (`af8386b3a`), the launch
  contract `ed11d93bb`, and the a20n258 umbrella round
  (`42882eb0e`/`64cb6f865`). Still NOT ancestors, dispositions
  unchanged: `90ca2d918` (superseded twin of `ec3abeed2`),
  `32f33a43c`/`46b1db534` (refused-record entries, superseded
  2026-12-11, do not land), and the `list_literal_index` heartbeat
  lane `87a3cff1a` -- that stem remains blocked upstream there, so
  its half of this doc still rides that lane landing first.
- `wide_recv` text probe on this HEAD, twice via the harness
  `_generate`, identical (no Lean): 364641 chars, sha256
  `698d08b8...4791`, 1219 `all_goals sorry`. Committed record
  unchanged and still deciding nothing: 6349 MB, rc 1, ran_at
  2026-11-24, wall 2831.49 s, no `text_sha256`, no `error`;
  `entry_ceiling_mb` on it is `None` (refused), while the
  grandfathered 8192 table entry stands pinned by the tests below.
- Verification this round (all under `tools/memslot.py --gb 8`, no
  Lean): ceiling file -- 26 ran, 7 failure entries in 6 methods,
  every one at a freshness gate and none newer in kind than the
  a20n258 census (`wide_expr` freshness + policy, missing
  `text_sha256`; `list_literal_index` and `bigbody_proof` freshness
  against drifted text; the over-8GB root conjunction's two
  subtests at those same gates). For this doc's own stem, by name:
  `test_wide_recv_record_is_fresh` FAIL at the missing-`text_sha256`
  gate (by design until the re-measurement),
  `test_wide_recv_freshness_accepts_a_record_of_the_current_text`
  ok, `test_wide_recv_ceiling_matches_policy` ok (8192, equal to
  `proof_ceiling_mb(6349)` as the pinned coincidence). Corpus-memory
  pins green: `test_formal_x86_64_endtoend_memory_ceiling` 13 and
  `test_measure_proof_peaks` 28, all OK (41 ran). Suite memclass
  checks (`job_class_covers_its_measured_peak`,
  `job_class_covers_the_peak_the_last_run_recorded`, both
  `--apply-peaks` tests): 4 passed; `suite.py --list` still
  `formal-x86-endtoend` 6.1 GB -> `module` 24 GB (3.9x), 0
  over-provisioned -- no re-class made and no peak taken (an
  `expect=` job is not a PASSED run, so `--apply-peaks` would trust
  nothing from it). Ratchet pre-edit: exit 0, no file gains a
  citation (540 `bugs/`-prefixed across 131 files, 90 bare across
  46 files, all at or below baseline).
- Exact integrator sequence, corrected (supersedes the outer-wrap
  wording in the a20n216 entry's step 1 above, per `ed11d93bb` and
  a20n258: the harness books its own 8 GB reservation, inner
  `memslot --gb 8` around `lean` at `-M 8192`):
  1. `wide_recv`, alone on the then-current master: freeze the
     emitter and re-confirm sha256 `698d08b8...4791` above; if it
     differs, stop and re-probe -- a record of a different text
     decides nothing. Harness-direct, bare (do NOT wrap it in an
     outer memslot at the default or 150-minute limit; if fleet
     accounting requires a wrap, >= 160 minutes, per a20n229):
     `python3 tools/measure_proof_peaks.py wide_recv` (~47 minutes
     wall on the recorded run). Commit ONLY the harness-written
     `formal/proof_memory_peaks.json` record -- never hand-written,
     never re-classed without that measured peak -- then exactly
     one branch: clean rc 0 makes
     `test_wide_recv_ceiling_matches_policy` apply the generic
     policy (entry at `proof_ceiling_mb(peak)` when it fits under
     `CEILING_MAX_MB`, absence otherwise; a derived value other
     than 8192 fails the pin by design, so the re-derivation lands
     deliberately with the `formal/lean.py` comment reworked);
     refused rc != 0 backs no entry whatever the peak, and the
     grandfathered 8192 is re-decided in that commit, not silently.
     Either way the fresh record carries `text_sha256` and a named
     `error` or rc 0, turning `test_wide_recv_record_is_fresh`
     green.
  2. The `wide_expr` / `list_literal_index` halves ride their
     sibling sequences and must land first or in the same landing
     (`list_literal_index` only after `87a3cff1a` lands, on that
     lane's final text). Rerun the ceiling file: green on this
     stem's three tests is necessary, not sufficient -- this doc
     closes only when all three stems elaborate to completion per
     the Done-when above. Only then delete this doc in the same
     commit, run `python3 tools/dangling_doc_refs.py --ratchet` to
     zero-new, and regenerate any index citing it. The doc stays
     open.

- 2026-12-19 update: chain-priced `maxHeartbeats` landed in the emitter
  (see `bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`
  Status), and on this Linux ELF host the path tree now treats ELF
  GOT-mediated `call_rm64` / `jmp_rm64` as leaves.  The corpus text
  moved accordingly (`wide_recv` 362883 chars sha256
  `3d4d5286...cee67bfd5`, `wide_expr` 405806 sha
  `54dc9c2d...16081ea`, `list_literal_index` 306165 sha
  `34ab8aa7...5042c12`); the macOS-derived probes in earlier Status
  entries are historical.  No record or table entry changed; the three
  fresh measurements remain owed and the doc stays open.

- 2026-12-20, measured on this Linux ELF host: a bare run of
  `python3 tools/measure_proof_peaks.py wide_recv` (current text 362883
  chars sha256 `3d4d5286...cee67bfd5`, chain-priced budget 220000000)
  was ended by the inner memslot/memcap wall limit after 8940.8 s
  (rc 124; RSS observed ~5.7 GiB while running), and the harness
  refused to record it -- a wall-limit kill is not a measurement, so no
  record was written and the table is unchanged.  No heartbeat or memory
  refusal was printed: the old 2831 s / ~47 min refusal was the
  20000000-heartbeat abort, not completion cost.  The chain-priced
  budget lets the proof run past the harness's default 150-minute
  driver budget (149-minute inner cap), so `tools/measure_proof_peaks.py`
  now takes `--wall-minutes <driver budget>` (default 150 unchanged; the
  inner memcap limit stays one minute less), pinned by
  `test_measure_proof_peaks.py` (31 tests OK).  The fresh `wide_recv`
  record is still owed: re-run alone with a larger budget, e.g.
  `python3 tools/measure_proof_peaks.py --wall-minutes 720 wide_recv`.
  Doc stays open.
