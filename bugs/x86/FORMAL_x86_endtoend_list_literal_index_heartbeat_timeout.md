# FORMAL x86 endtoend list_literal_index: the `terminates` walk exhausts `maxHeartbeats` at step 89

## Symptom, measured 2026-12-11

    python3 tools/measure_proof_peaks.py list_literal_index

    list_literal_index: lean exited 1 after 4065.0s (4813 MB peak); it said:
      .../list_literal_index.lean:5102:4: error: (deterministic) timeout at
      `tactic execution`, maximum number of heartbeats (20000000) has been reached
    list_literal_index: rc=1 peak=4813 MB wall=4065.0s

The record this run produced (`ran_at` 2026-12-11T21:00:38Z,
`returncode` 1, `peak_rss_mb` 4813, `wall_s` 4064.99, `text_sha256`
`410241d0dc58b65f1204f0fd174fa0ef519ac0d83a44f261bc7fc41d6922c11c`) is
NOT in the tree. It lives in commit `d3174d47c` on branch
`work/fix-proof-bug-formal-x86-endtoend-list-literal-ind-2`. The run was
produced by the harness above under `tools/memslot.py --gb 8` with
`-M 8192`. This is the first whole-file measurement since the `hcnt{k}`
shift-count fix (`28050468c`). Against that record,
`test_list_literal_index_record_is_fresh` passes, because the error it
names is not the free-variables one.

## Status (2026-12-11)

Why the record was not landed at first: committing it made
`test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_table_matches_the_measured_peaks`
red on master. `formal/lean.py` still held `"list_literal_index": 6656`,
which is `proof_ceiling_mb(5018)` from the stale 2026-12-10 record. The
new peak 4813 gives `6144`, so the test failed with `6656 != 6144`.
Removing the entry instead gives a `KeyError` in the same test, since
the record still names the stem.

Resolved the same day by the part-2 round -- the decision this Status
deferred to the part-2 doc's branch 2 (a refused record cannot back a
ceiling; that doc is deleted with its fix): the entry is DROPPED, not
kept and tracked from the refused peak. Landed together in one commit:
the record from `d3174d47c` (verbatim harness output, its
`text_sha256` re-verified against the current emitter before landing);
the policy change -- `returncode != 0` records are exempt from
`test_table_matches_the_measured_peaks` and
`test_resolver_reads_the_table` through one `_pinning_records` filter,
because a refused run's peak is how far Lean got before it died, not
what the proof costs; and the `6656` entry removal, with the resolver
falling back to `LEAN_MEMORY_MB` for the stem. On that landing
`test_list_literal_index_record_is_fresh` and
`test_table_matches_the_measured_peaks` (the part-2 Done-when) both
pass, and the new pin
`test_refused_record_keeps_list_literal_index_out_of_the_table` is red
before the entry removal and green after. The `formal-x86-endtoend`
`expect=` prose now describes this verdict; the checked count stays
`3 of 68` -- the stem still fails the corpus, killed at the 1500 s wall
bound as the paragraph in `## What this is` says.

The exemption does cover `wide_recv` (`returncode` 1, peak 6349, table
8192, no `text_sha256`): its entry stays -- dropping it is a behavior
change for that stem, not this decision's to make -- but the
table-match test no longer pins it against its refused record. Flagged
here for wide_recv's own measurement line and the owner.

The 4813 MB peak is how far Lean got before the heartbeat abort at step
89, not the cost of elaborating the file, and is NOT entered in
`formal/lean.py::PROOF_MEMORY_MB` (the part-2 branch-2 decision: a
refused record cannot back a ceiling).

## What this is

The error is NOT the free-variables refusal the `hcnt{k}` fix removed:
that error was at `hval40` (generated line 2879, step 40), and this run
elaborated past steps 40, 60 and 86 — the three shift blocks
`test_formal_x86_endtoend_shift_count_elaborates.py` pins — and reached
step 89 of 98. Line 5102 of the generated text is the first tactic of
step 89's successor fact, inside the one `terminates` theorem (generated
lines 878-5539, the file's last command):

    have hs89 := by
      rw [h88] at hstep88        -- <- 5102:4, where the budget runs out
      exact Option.some.inj hstep88

`maxHeartbeats` is a per-command budget, and the file sets it once, for
the whole file, in `formal/x86_64_endtoend_test.py::_header` (line 3852:
`set_option maxHeartbeats 20000000`). One `terminates` command carries
all 98 step blocks plus the closing `simp`, so the budget accumulates
across every step and exhausts 437 lines from the end of the file. The
`rw` at 5102 is not itself expensive; it is where the cumulative count
crosses 20,000,000. A heartbeat timeout is not catchable by `try`
(`_header`'s own comment says so), so the `try (... all_goals sorry)`
guards around the step-lemma side conditions cannot admit their way out
of it — the file dies, as the `_BYTES` comment (line 1021) records for
the earlier `maxHeartbeats 4000000` exhaustion.

Why it surfaced only now: the pre-fix runs aborted at `hval40`'s
free-variables error (4683.7 s, 4915 MB) and never reached step 89, so
the cumulative budget was never exhausted on the record. The fix did
land on this text; it exposed the next limit behind it.

The corpus verdict is unchanged in kind: `formal-x86-endtoend` runs this
stem under the 1500 s `PROOF_WALL_S` bound, which kills it at 1500 s —
before either the heartbeat abort at ~4065 s wall or elaboration — so
the stem still counts as the one `list_literal_index` failure inside the
marker's checked `3 of 68` (`tools/suite.py`, `formal-x86-endtoend`
registration). That marker's prose described the pre-fix error
(4915 MB free-variables); it was updated with the part-2 landing
(2026-12-11), the checked count unchanged since the stem still fails
the corpus.

## Next step

Decide between raising the budget and splitting the command; do not do
both blindly, because they have different blast radii:

1. **Raise `maxHeartbeats` in `_header`** (line 3852). One line, but it
   is in every x86-64 endtoend file’s header, so it changes the
   generated text of every stem: the `wide_expr` and `wide_recv`
   records’ `text_sha256` fingerprints go stale, the hval cost baselines
   move, and every proof pays whatever wall/memory the extra budget
   actually consumes. How much headroom the file needs past step 89 is
   unmeasured — steps 89-97 plus the closing `simp` remain.
2. **Split `terminates` into several top-level commands**, one per chunk
   of steps, each with its own heartbeat budget. `CHAIN_BLOCK`
   (line 4078, `wide_expr` only) is not this: it cuts only the closing
   `rw` into `have hblk` runs inside the same command to release simp
   proof memory; it does not reset the heartbeat counter. A real split
   changes the theorem structure the walk emits (each chunk must state
   the state the next chunk starts from) and touches only the stems
   keyed into it.
3. **Reduce per-step cost** in the `hval{k}` proofs (`simp [...] <;>
   decide` sets in `emit_value_facts`), which lowers both the heartbeat
   count and the wall time. `test_formal_x86_endtoend_hval_cost_baseline.py`
   is the existing pin for generated-text size, not for heartbeat cost.

First measurement to make the decision (a heavy run, integrator’s slot):
copy the generated text, raise only the copy’s `maxHeartbeats` (e.g.
80,000,000) and re-run `lean` on the copy under
`tools/memslot.py --gb 8`. That one run names the file’s true total
heartbeat demand, wall and peak, and whether option 1 suffices at all
inside the 8192 MB ceiling. It changes no emitter text, so no record
goes stale from the experiment itself.

## Done when

`python3 tools/measure_proof_peaks.py list_literal_index` records
`returncode` 0 (counted `sorry` holes aside), the freshness test above
passes on the new record, and the `formal-x86-endtoend` corpus verdict
for the stem is quoted in the same commit that updates its `expect=`
prose/count.

## Planning guide (2026-12-11, worker round)

Round output: a planning guide, no code change. The fix choice (raise the
budget, split the command, or cut per-step cost) cannot be made from the
text alone, and its first measurement is a heavy lean run this round may not
run. Everything below was read from the tree; nothing was measured here.

### What is fixed in the code today

- The budget is `set_option maxHeartbeats 20000000` in `_header`
  (`formal/x86_64_endtoend_test.py:3852`, `_header` at line 3825). It is
  emitted once per file, so it covers the whole `terminates` command.
- `emit_terminates` (line 4081) emits ONE `theorem terminates`
  (`out.append("theorem terminates (n : UInt64) :")`), with one disjunct per
  leaf of the path tree, then a single nested `walk` (defined at line 4231,
  invoked at line 4754) that emits every step block into it.
- `_MAX_CHAIN_STEPS = 2000` (line 3191) is a refusal guard on total step
  count. It does not bound heartbeats; a 98-step file is far under it.
- `CHAIN_BLOCK = {"wide_expr": 16}` (line 4078) only splits the closing `rw`
  into `have` runs inside the same command. It does NOT reset the heartbeat
  counter, as the doc already says.

### Tests that pin the header or the step text (what a change must update)

- `test_formal_x86_64_endtoend_memory_ceiling.py`
- `test_formal_x86_endtoend_hval_cost_baseline.py`

Both reference `maxHeartbeats` or the text/sha256 pins that option 1
changes. Option 1 therefore goes stale on the `wide_expr` and `wide_recv`
fingerprints; the doc's option-1 paragraph already says so.

### Decision the owner needs to make

Measure first (the doc's own experiment, a heavy run, integrator's slot):
copy the generated `list_literal_index` text, set the copy's
`maxHeartbeats` to 80000000, and run `lean` on the copy under
`tools/memslot.py --gb 8`. Then choose:

- If the copy finishes within 8192 MB and well under `PROOF_WALL_S`:
  option 1 (`_header` budget), plus updating the two pins above in the same
  commit. Smallest diff.
- If it does not finish, or only at a cost that breaks the wall bound:
  option 2 (split). The split point is a step boundary: each `s{k}` is a
  named state in the walk, so a chunk can end by stating `s{k}` and the
  `hval{k}`/`hmem` facts in scope. That is an emitter change in `walk`, not
  a header change, and it needs its own quick pin.
- Option 3 (cheaper `hval{k}` proofs) is independent of both and has a
  seconds-scale pin already: `test_formal_x86_endtoend_shift_count_elaborates.py`
  elaborates the shift blocks one at a time. It does not cover step 89,
  so it is a per-step cost probe, not a fix on its own.

### Done-when status

The doc's `## Done when` needs a full `measure_proof_peaks.py
list_literal_index` run (about 4065 s wall at the last measurement). That is
not a quick test, so this round does not satisfy it and does not delete the
doc. The separate policy question (exempting refused records from
`test_table_matches_the_measured_peaks`, or keeping the entry) was
resolved 2026-12-11 by the part-2 round -- refused records are exempt
and the entry is dropped; see the Status above. The doc's own Done-when
still stands: it needs a `returncode` 0 record, which the heartbeat fix
above must produce.

## Status (2026-12-19, chain-priced budget landed)

Landed on master the chain-priced form the 2026-12-12 branch
(`43ba8884f`) fixed: `formal/x86_64_endtoend_test.py` now carries
`_HEARTBEAT_LIMIT = 20000000` and `_HEARTBEAT_CHUNK = 16`, and
`_header` emits `set_option maxHeartbeats
_HEARTBEAT_LIMIT * (ceil(emitted_steps / _HEARTBEAT_CHUNK) + 2)`
(flat `_HEARTBEAT_LIMIT` below one unit, byte for byte), with
`heartbeat_chunk` / `heartbeat_limit` testable knobs threaded through
`emit_terminates`.  The emitted step total is the sum over every path
because the one `terminates` command carries all of them.  Priced
values on this tree: `list_literal_index` 98 steps -> 7 units ->
`180000000`; `wide_expr` 914 steps -> 58 units -> `1200000000`;
`wide_recv` 220000000.  `test_formal_x86_endtoend_heartbeat_chunks.py`
(5 text tests green under `--gb 8`: pricing, 8x margin past the flat
20,000,000 that died at step 89, fork-rich path total vs node count,
short-chain byte-identical `ret42`, no counter-reset tactic) pins the
form.  The Lean pair in that file (`ifonly` flat vs priced at the same
40,000 unit price) needs the `lib/*.olean` build and has not been run
in this round; the whole-file `list_literal_index` record is still
owed.

Also landed on this Linux host: the path tree treats ELF extern
`call_rm64` / `jmp_rm64` (GOT-mediated trap calls, where Mach-O emits
`call_rel32` to a stub) as leaves in `_tree` and skips them in `_plan`'s
missing-form check; without that, generation of these stems died on
`no step lemma wired for: call_rm64`.

Updated pins: `test_formal_x86_endtoend_hval_cost_baseline.py` now
carries the host-format image pins (all structural fields identical on
both): Mach-O `wide_expr` 408833 / max native_decide 1231,
`list_literal_index` 308163 / 787 (pre-pricing 408831/308162 plus the
budget line's +2/+1); Linux ELF measured `wide_expr` 405806 / 1253,
`list_literal_index` 306165 / 799 (pre-pricing 405804/306164).
`test_formal_x86_64_endtoend_memory_ceiling.py`'s heartbeat pin now
asserts the priced budget and no `withCurrHeartbeats`; the ELF leaf
arms are pinned by `test_formal_x86_64_call_tree.py` (18 tests).
Current text
fingerprints: `wide_expr` 405806 chars sha256
`54dc9c2d...16081ea`, `list_literal_index` 306165 chars sha256
`34ab8aa7...5042c12`, `wide_recv` 362883 chars sha256
`3d4d5286...cee67bfd5`.  The recorded freshness hashes in the docs
above are from the macOS Mach-O emission and stay stale until the
alone harness runs on this tree.

Verification this round: `test_formal_x86_endtoend_heartbeat_chunks.py`
(TestBudgetIsPricedFromTheChain 5/5), `test_formal_x86_endtoend_hval_
cost_baseline` 2/2, `test_formal_x86_64_endtoend_memory_ceiling` 13/13,
`test_formal_x86_64_call_tree` 18/18, `test_formal_x86_64_endtoend_
maxrecdepth` 3/3, `test_formal_x86_endtoend_hmem_named_once` 6/6,
`test_formal_x86_endtoend_peel_named_once` 4/4, `test_formal_x86_
endtoend_shift_count_literal` 4/4, `test_formal_x86_endtoend_fork_hval`
PASS.  The doc stays open: `## Done when` still requires
`python3 tools/measure_proof_peaks.py list_literal_index` to record
`returncode` 0 (fresh text sha256 `34ab8aa7...`) and the corpus verdict.

- 2026-12-20 update: with the chain-priced budget landed, a bare harness
  run of the sibling `wide_recv` on this Linux ELF host outlived the
  harness's default 150-minute driver budget and was killed by its inner
  memcap limit at 8940.8 s (rc 124, RSS ~5.7 GiB; refused, no record).
  No heartbeat or memory refusal was printed.  The default 9000 s wall
  budget is therefore too short for post-heartbeat elaboration; the
  harness now accepts `--wall-minutes <driver budget>`
  (`tools/measure_proof_peaks.py`; inner memcap one minute less),
  pinned by `test_measure_proof_peaks.py` (31 tests OK).  The
  `list_literal_index` alone record is still owed and must be run with a
  budget above the default; doc stays open.
