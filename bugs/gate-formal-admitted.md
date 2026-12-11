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

## Done when

`python3 test_formal_admitted.py` exits 0 (all 8 groups/tests above PASS, no
`expect=`/`disabled=` marker), and `python3 tools/suite.py formal-admitted`
is green. Then delete this doc in that commit and run
`python3 tools/dangling_doc_refs.py --ratchet`.

## Status

**2026-12-11 (work/bug-gate-formal-admitted, round 7): failure 2 — the sqlite3
group landed (12 of 21). Still red: 1 and 2. The truth group is green (65
contracts checked against CPython and the C library).**

- **12 `sqlite3` truth rows added** (`_truth_sqlite_*` in
  `test_formal_admitted.py`): `sqlite3_changes`, `_total_changes`,
  `_last_insert_rowid`, `_column_count`, `_column_type`, `_column_text`,
  `_column_int`, `_column_int64`, `_column_double`, `_errmsg`,
  `_enable_load_extension`, `_load_extension`. Each probe calls the C function
  itself, through ctypes, on its own in-memory handle. A probe through
  CPython's `sqlite3` wrapper would measure the wrapper, not `sqlite3_*`.
- **The library is the one CPython runs on.** `_sqlite_c()` tries
  `/opt/homebrew/opt/sqlite/lib/libsqlite3.dylib` first. That is what
  `_sqlite3.cpython-315-darwin.so` links (`otool -L`). The system
  `/usr/lib/libsqlite3.dylib` (3.54.0) does not export
  `sqlite3_enable_load_extension`. The probe refuses any candidate whose
  `sqlite3_libversion()` differs from `sqlite3.sqlite_version` (3.54.1 here).
- **The admissions now say the answer.** The twelve bare C names became
  sentences about the returned word (`rows changed by the most recent INSERT,
  UPDATE or DELETE`, `type code of a result column: 1 INTEGER, 2 FLOAT, 3 TEXT,
  4 BLOB, 5 NULL`, and so on) in `formal/hostmods/sqlite3.mojo`. Each row
  requires its marker phrase in the text. The emitted Lean's byte-identical
  check (168 proofs) still passes.
- **Two findings, both from the probes, neither a contract that was wrong:**
  - `sqlite3_changes` is NOT reset by a SELECT. It reports the count from the
    most recent INSERT, UPDATE or DELETE. The text already said that; the
    first probe expected 0 and was wrong.
  - A refused `load_extension` reports its reason through `pzErrMsg`, not
    `sqlite3_errmsg`. With `pzErrMsg` NULL the message is lost, so the probe
    passes an out-pointer and frees the string it gets back.
- **Regression pin:** the twelve pre-change bare names are added to
  `PRE_AUDIT_TEXT`, so `test_the_truth_probes_reject_the_pre_audit_text` requires
  each row to refuse its own old name. It caught one row (`last_insert_rowid`:
  "rowid" and "insert" are substrings of the old name), and the marker is now
  `rowid of` / `most recent`.
- **Still missing: 41 rows**, down from 53. `sqlite3`: `_ptr_to_string`,
  `sqlite3_busy_timeout` (needs a file-backed second connection holding a lock,
  so it goes in `TRUTH_NEEDS_TMPDIR`), `_close`, `_errstr`, `_exec`,
  `_finalize`, `_open` (its text says "or 0 on error"; a failed open returns a
  non-null handle that must still be closed, so the text needs a decision),
  `_prepare_v2`, `_step`. Then `asyncio` 2, `heap` 12, `runtime_helpers` 8,
  `strings` 10, as recorded in round 6. The `heap`/`runtime_helpers`/`strings`
  rows need contract texts that name the measured fact. That changes generated
  Lean, so it stays a design call (see round 6).
- **Failure 1 is still the controller's decision**, unchanged.
- Verified: `python3 test_formal_admitted.py` (under `tools/memslot.py --gb 8`)
  reports the two FAILs above; the truth group and the pre-audit test pass when
  run directly.

**2026-12-11 (work/bug-gate-formal-admitted-2, round 6): planning only, no code
change. Still red: 1 and 2. The file's run is PASS=27 FAIL=2 (re-measured on
fc96dc6c0).**

- **Failure 2 is 53 missing truth rows, not 88.** Measured from the failing
  group's own list: `asyncio` 2 (`create_task`, `run`), `heap` 12,
  `runtime_helpers` 8, `sqlite3` 21, `strings` 10. (`asyncio.sleep` and the
  `types` rows are already in `TRUTH`.) The `types` family is the 33 rows
  already landed; `subprocess.Popen` appears in the audit line only as an audited
  contract, not as a missing row.
- **Two of the 53 need a text decision before a probe can be written:**
  `asyncio.create_task` (what the handle is: an opaque handle, or an int the
  model keeps) and `asyncio.run` (return value: CPython returns the coroutine's
  value, the text says "its exit status"). Both are recorded above; neither has
  been decided, and this round did not decide them.
- **The other 51 are probe-able now, in four groups** (one probe family per
  group, same factory shape as `types`):
  1. `heap` pointer arithmetic and count access (`_ptr_add`, `_int_ptr_add`,
     `_ptr_to_int_ptr`, `_list_count_get/_set`): byte-level facts measured with
     `ctypes` on CPython, and the text must name the byte/element unit.
  2. `heap` libc allocation (`_malloc/_free/_calloc/_realloc/_memset/_memcpy_admitted`,
     `_string_concat_admitted`): the text is currently only `libc malloc` etc.,
     which states nothing a probe can measure. Each probe needs the text to say
     the measured fact (e.g. zeroed for calloc), so these rows change contract
     text. That changes the generated Lean, so the `emitted` group's
     byte-identical check (168 proofs) has to be re-baselined in the same commit.
     That is a design call; flagged, not made.
  3. `runtime_helpers` `mojo_list_*` (8) and `strings` `_sb_*`/`_str_to_ptr`/
     `qsort_strings*` (10): probes against CPython's list/`sort` behaviour and
     the buffer-length facts, reading each contract's text first.
  4. `sqlite3` (21): CPython's `sqlite3` module is the witness
     (`changes()`, `total_changes`, `last_insert_rowid`, column types, errstr,
     load-extension enablement). `_ptr_to_string` and `sqlite3_open/_close` need
     a scratch file, so they go in `TRUTH_NEEDS_TMPDIR`.
- **Failure 1 is still the controller's decision**, unchanged from round 5:
  (a) a `_SUBPROCESS_VALUE_ABSENT` row per name (`CalledProcessError`,
  `CompletedProcess`, `run`), all CPython-side reads; or (b) narrow the
  value-read walk to the Mojo surface. Both are recorded in the round 5 entry
  below. Nothing in this round changed `_spelled_surface`.
- Round 6 landed nothing in code. Verified: `python3 test_formal_admitted.py`
  (under `tools/memslot.py --gb 8`) exits 1 with the two FAILs above and the
  other 27 groups PASS.

**2026-12-11 (work/bug-gate-formal-admitted, round 5): failure 3 — fixed at the
root. Still red: 1 and 2. The file's run is now PASS=27 FAIL=2.**

- **Failure 3 (Lean `Char` literals) — root cause was the pin's key, not the
  literals.** `CHAR_LITERAL_RESOLUTION` keyed each literal by `file:line`.
  `lib/Extern.lean` grew by 21 lines above the conversion-byte block, so the
  same nine literals moved from 273-288 to 294-309 and the pin failed on text
  nobody changed. The 22 literals were re-checked by hand: the same nine in
  `Extern.lean` and the same twelve in `ProofLib.lean` (lines unchanged), all
  consumed as literals by `lean_code_regions`, none read as a prime. The pin
  is now `(file, trimmed source line, literal)`, produced by the new helper
  `char_literal_sites`, so an unrelated edit above a literal does not move it,
  while an edit to the literal's own line still fails the pin.
- **Regression test:** `test_char_literal_pin_ignores_lines_that_do_not_move_it`
  (registered in `GROUPS` order just before the trust-counts group) asserts that
  a literal's key is identical in a text shifted by two lines. It is new, so it
  did not fail before the change; the failure it pins is the group
  `the Lean library's trust counts are pinned`, which failed on the line-number
  key (`now:` lists `Extern.lean:294`, the pin lists `:273`) and passes now.
- **Still red, not touched this round:** failure 1 (`_SUBPROCESS_VALUE_ABSENT`,
  the controller's decision between an entry per name and narrowing the walk),
  and failure 2 (truth rows: `asyncio.create_task`, `asyncio.run`, `heap.*`,
  `runtime_helpers.*`, `sqlite3.*`, `strings.*`, each still needing its probe;
  `asyncio.run`/`create_task` also need the text decision recorded below).
  The job is not green; this doc stays.

**2026-12-10 (work/bug-gate-formal-admitted-4): failure 2 — first slice landed
(`asyncio.sleep`). Still red: 1, 2 (87 rows missing), 8.**

- `TRUTH['asyncio.sleep']` added to `test_formal_admitted.py`. It times
  `asyncio.run(asyncio.sleep(0.2))` on CPython's loop and requires elapsed ≥ the
  delay less the monotonic clock's resolution, then requires the admission to
  say "sleep" or "delay". Checked both ways: the real loop passes, and a no-op
  `asyncio.sleep` is refused with the measured 0.0002s.
- Not covered by this row, and still open: `asyncio.sleep`'s docstring says it
  "Returns the `delay` value as an admitted status word". CPython returns
  `None`. That is a return-shape claim, not the sleep assumption the row checks,
  so it is left for the same text decision as `asyncio.run`.
- Remaining `asyncio` rows (`run`, `create_task`) still need the decision
  recorded below (what the handle is; what `run` returns).
- Failure 1 (`_SUBPROCESS_VALUE_ABSENT`) is still undecided. Measured on this
  commit: the three names come from `_spelled_surface`'s value reads over every
  `.py` in the repo, and all of them are CPython-side reads, not Mojo-program
  reads: `-> subprocess.CompletedProcess` annotations in
  `test_regress_gpu_offload_validation_modular_part*.py` and
  `test_module_cache.py`, `run=subprocess.run` as a default in
  `tools/probe_triage.py:61`, and `except _subprocess.CalledProcessError` in
  `tools/elab_fail_census.py`. The model never compiles those. The open choice
  is between (a) a `_SUBPROCESS_VALUE_ABSENT` row per name saying they are
  CPython-side reads, and (b) narrowing the value-read walk to the Mojo surface.
  Not decided here; it is the controller's call.

**2026-12-10 (work/bug-gate-formal-admitted-2, round 2): failure 7 (`spctor`) — fixed.
Failures still red: 1, 2, 8. Failure 8 has been split out (below).**

- **Failure 7 (`subprocess`: `spctor: the image did not build`) — fixed at the
  root.** The cause was the hostmod, not the compiler. `CompletedProcess` in
  `formal/hostmods/subprocess.mojo` declared `__init__(self, returncode)`,
  but CPython's constructor is `(args, returncode, stdout=None, stderr=None)`.
  The compiler binds a keyword to the parameter it names and refuses one that
  names nothing, so `CompletedProcess(["a"], 7, stdout=1, stderr=2)` failed the
  build. The constructor now declares CPython's full signature (`args`,
  `stdout`, `stderr` accepted and not stored, since none is a word in this
  model), and `run`'s one construction site passes `args` through. Measured:
  the `spctor` program builds on arm64 and prints `7 3 30`, which is CPython's
  `returncode`, `CalledProcessError.returncode` and `TimeoutExpired.timeout`.
  Measured: `python3 test_formal_admitted.py` on this commit reports `subprocess
  PASS` and `admitted contracts: PASS=25 FAIL=3` (was PASS=24 FAIL=4); the three
  reds are 1, 2 and 8.
- **Failure 8 (`subprocess-surface`: `spsurf-x86_64-run: the image did not
  build`) — NOT the same cause, split out.** On x86_64 the first admitted `run`
  row (`capture_output`, `text`, `timeout`, `cwd`, `check` given; the rest
  defaulted) is refused by design in `formal/model/calls.py` (~L4090-4161):
  a cross-module call that omits defaulted arguments is refused on x86_64 because
  the callee's default expressions are not materialized. arm64 builds the same
  program. The fix is in the x86 call lowering, not the admitted model; filed
  separately as the x86_64 cross-module defaulted-arguments refusal (the
  `subprocess.run([...], capture_output=True, ...)` build failure above).
- Failure 1 and failure 2 are unchanged this round.

**2026-12-10 (work/bug-gate-formal-admitted-3): failures 3 and 4 — fixed.
Four of the eight are still red: 1, 2, 7, 8. The file's run is now
PASS=24 FAIL=4.**

- **Failure 4 (FORMAL.md's inventory) — fixed.** FORMAL.md row 8 now says 106
  across the ten modules the census finds (`asyncio`, `concurrent.futures`,
  `ctypes`, `heap`, `runtime_helpers`, `sqlite3`, `strings`, `subprocess`,
  `threading`, `types`), and §7a's table has a row for each of the six new
  modules with its counts (3, 12, 8, 21, 10, 33). The figures are the census's,
  read off `formal/admitted.py::counts_by_module()`, not re-typed from a copy.
- **Failure 3 (Lean `Char` literals) — fixed as a pinned resolution, not a
  ban.** `lib/` has 22 `'r'`/`'s'`/`'a'` literals (`Extern.lean` 273, 281-283,
  286-288; `ProofLib.lean` 1054, 1064-1078). Each is blanked by
  `lean_code_regions` as a literal, so none is read as a prime; the check now
  pins the list (`CHAR_LITERAL_RESOLUTION` in `test_formal_admitted.py`) and
  fails on any new or moved literal, or any literal the scanner leaves
  unconsumed.

Still open, unchanged this round: failure 2 (truth rows for `asyncio`, `heap`,
`runtime_helpers`, `sqlite3`, `strings`, and the `asyncio` text decision),
failure 1 (`_SUBPROCESS_VALUE_ABSENT` decision), failures 7-8 (`subprocess`
image builds; not investigated). The doc stays: the job is not green.

**2026-12-09 (work/bug-gate-formal-admitted): partial, 2 of 8 failures landed.**

Landed:

- **Failure 5 (truth: status 125 not RESERVED) — fixed.** Six hostmods
  (`fractions`, `heap`, `runtime_helpers`, `sqlite3`, `strings`, `types`) still
  had the pre-audit one-line `ADMITTED_EXIT_STATUS` docstring. They now carry
  the corrected wording the audit wrote into `subprocess.mojo` (RESERVED,
  INSIDE 0..255). Root cause: the 2026-10-04 correction was applied to
  `subprocess`, `sys`, `threading`, `ctypes`, `asyncio` only.
- **Failure 2 (no truth row) — partial, the `types` slice.** 33 truth rows
  for `types.*` added (`_types_witnesses` / `_types_function_problems` in
  `test_formal_admitted.py`): each type-object contract builds an object of
  that type and checks `type(w) is types.<Name>` on CPython; the four function
  contracts are checked by their behaviour. 52 rows total now pass the
  `truth` group. Still missing: **54 rows**, `asyncio` (3), `heap` (12),
  `runtime_helpers` (8), `sqlite3` (21), `strings` (10), `fractions` (0 — no
  work). Test `test_every_contract_has_a_truth_row` still fails on these.
- **Failure 6 (counts) — partial.** `ADMITTED_COUNTS["types"] = 33` added.
  Still missing rows: `asyncio` 3, `heap` 12, `runtime_helpers` 8, `sqlite3`
  21, `strings` 10 (and `fractions` 0).
- **Dedupe in `formal/hostmods/types.mojo`.** `BuiltinFunctionType` was
  defined twice (a re-export stub with a dangling comment at the end of the
  file); the second copy is removed. Declared admitted contracts: 107 → 106.
  Also removed a duplicated `"typing": 0` key in `ADMITTED_COUNTS`.

**2026-12-10 (work/bug-gate-formal-admitted-2): failure 6 (counts) — fixed.**
`ADMITTED_COUNTS` now has the rows for `asyncio` 3, `fractions` 0, `heap` 12,
`runtime_helpers` 8, `sqlite3` 21, `strings` 10 (each equal to the census's
declared count, 106 in all). `test_formal_admitted.py`'s `counts` group passes.
Failures still red: 1, 2, 3, 4, 7, 8.

Findings from reading the six modules' contracts against CPython, for the
truth-row work (`asyncio` is the first slice, not yet written):

- `asyncio.create_task` says it "returns an admitted task handle (a positive
  integer)". CPython returns a `Task` object, so its truth row cannot pass
  against the current text. The fix is a decision about what the model's
  handle IS, not a probe: either the text describes an opaque handle, or the
  model keeps an int and the probe is written against that. Decide before
  writing the row.
- `asyncio.run` says "returns its exit status". CPython returns the
  coroutine's value (`asyncio.run(c())` with `c` returning 7 gives 7). The text
  is wrong as a description of CPython, though it agrees for a coroutine that
  returns 0. Same decision: correct the text or the row.
- `asyncio.sleep` is measurable (elapsed ≥ delay) and is the easiest of the
  three; start there if the other two wait on the decision.

Still open (not touched this round):

- **Failure 4 (FORMAL.md §7 says 19; census is 106).** Row 8 of FORMAL.md's
  table and §7a still name the 2026-10-04 figure and the four-module list.
  Republish from the census once the counts table is complete, so the numbers
  are not written twice.
- **Failure 1 (`subprocess.` value reads not answered).** Needs the
  `_SUBPROCESS_VALUE_ABSENT` decision for `CalledProcessError`,
  `CompletedProcess`, `run` or the module-state fix. Not investigated.
- **Failure 3 (Lean library `Char` literals).** Not investigated. The
  prime-vs-literal resolution in `formal/admitted.py::lean_code_regions` is
  still unverified against the file.
- **Failures 7-8 (`subprocess` and `subprocess-surface` "image did not
  build").** Not investigated. The DEBUG output shows `_emit_mov_imm` /
  `getrlimit` lines from the compiled image build, so this is likely a codegen
  failure in the subprocess image, not a truth-row problem. Investigate
  separately, with `_run` in `test_formal_admitted.py` as the reproducer.

Next step for the remaining truth rows: the same factory pattern as
`types`. For `heap`/`runtime_helpers`/`strings` the `_ptr`/`_sb_*` functions are
byte-level host facts and need a probe against CPython's `ctypes` or
`sys.getsizeof`-style witnesses, not a type check; read each contract's text
before writing the probe, since the text is what the probe must confirm.

Pre-existing, unrelated to this round, observed in the same tree:
`test_formal_hostmods_census.py`'s `status docs cite hoststatus` fails on
`heap.mojo` and `strings.mojo` (their "Returns 0 on success" wording predates
this round). Filed as its own doc.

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
