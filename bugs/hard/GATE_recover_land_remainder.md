SPLIT: GATE_recover_land_remainder-part1, GATE_recover_land_remainder-part4

# GATE: recover-land backlog remainder — OFF entry owner doc

## Status (2026-11-13, OPEN; remainder untriaged on current HEAD)

The OFF entry in `tools/gates.json` matching

    ^(mojoc|selfhost)$

previously named the deleted `bugs/mid/GATE_red_recover_land_2026-11-02` doc, which was removed
in `d44f44787` ("Fixed root cause (coro.module_qualifier missing as module
attribute)") while the OFF entry was left pointing at the deleted path. That
left 23 gated jobs skipped with no owning doc.

This doc re-establishes the owner for that OFF entry. The live remainder has
**not** been fully re-triaged on this HEAD: `build/suite.log` is not present in
this worktree and re-running all 23 jobs (including compiled-path/bootstrap
coverage such as `selfhost`, `mojoc`, `linkmode`, `bootstrap-stage1-transitive`)
is outside a light worker's budget. Treat every job in the pattern as still part
of the backlog until individually verified green and removed from the entry.

### 2026-11-18: `formal-sweep-truth` and `formal-sys` are green; both re-enabled

`work/bug-gate-recover-land-remainder-part3` verified this pair, and its landing
went stale while master re-enabled the same jobs from its own evidence:

- `python3 test_formal_sys.py` — `PASS=13 FAIL=0`; re-enabled in `2df09657e`.
  Re-run on this branch, same result.
- `python3 test_formal_sweep_truth.py` — `145 tests OK (skipped=10)` on this
  branch. It was red on master for two reasons, both fixed in `efb44e0a4`: the
  scratch-dir guard named a hard-coded `/tmp` in `tools/test_claim_release.py`,
  and `AXIOM_CLOSURE` still pinned the 2026-11-08 census (`Contracts` 9,
  `ProofLibSteps2` 11, `ProofLibSteps8` 6, `Refine` 32). Re-enabled in the same
  commit.

The branch therefore lands no `tools/gates.json` change: both names are already
out of the OFF entry on master, and its stale copy of the pattern must not
re-add `doc-refs`/`doc-refs-stale-verdicts`, which `fb746c0b1` turned back on.
What it does land is the pinning test (`test_gates_off_entries_name_a_doc.py`)
and the deletion of the part-3 backlog doc with its evidence.
The remaining jobs in the pattern are still untriaged.

### 2026-11-18: the runtime and utility jobs are green; all six re-enabled

`work/bug-land-gate-recover-land-remainder-par-3` assessed the part-5 branch
(`work/bug-gate-recover-land-remainder-part5`) against today's HEAD and
landed its runtime half, adapted:

- `python3 test_runtime_diff.py` — 69 passed, 0 failed.
- `python3 test_runtime_dylib.py` — 130 passed, 0 failed (the `fire_ssl.c`
  row is skipped: openssl/ssl.h is not installed on this machine).
- `python3 test_runtime_re.py` — engine vs CPython 48/48 + the compiled
  program matches.
- `python3 test_silent_noop_iter.py` — 28 passed, 0 failed.
- `python3 test_sqlite3_runtime.py` — 66 passed, 0 failed.
- `python3 test_suite.py` — green on this HEAD (the suite-self-test job).

`runtimediff`, `runtimedylib`, `runtimere`, `silentnoop`, `sqliteruntime` and
`suite-self-test` are out of the OFF entry, pinned by
`test_gates_runtime_jobs_not_off.py` (registered as `gates-runtime-not-off`,
in the check bucket), which fails if any of the six names an OFF entry again.
The part-5 backlog doc `GATE_recover_land_remainder-part5` (deleted) went with
this evidence.

Still OFF, still this doc's backlog: `mojoc`, `selfhost`. The part-5 branch's
`test_suite.py` UNREGISTERED declarations were dropped instead of landed:
all eight files are registered as named jobs on master, so declaring them
UNREGISTERED would trip the estate audit both ways.

### 2026-11-18: the five gimple codegen jobs are green; all five re-enabled

`gimplegenerators`, `gimplerunner`, `globcompiled`, `linkmode` and `modcache`
are green on current HEAD and have left the pattern (measured with
`tools/memslot.py --gb 8`):

- `test_gimple_generator_runner.py` — 515 passed, 0 failed
- `test_gimple_runner.py` — 634 passed, 0 failed
- `test_glob_compiled.py` — PASS (13 lines identical to CPython)
- `test_link_mode.py` — 56 passed, 0 failed
- `test_module_cache.py` — 183 passed, 0 failed

The last two reds were fixed on master after the gimple triage branch was cut:
`28b1029c0` re-records the coroutine PAD cleanup checkpoint on resume (the
`@contextmanager` `finally` UAF,
`gimple_user_contextmanager_param_restore_finally`), and `1a07cc096` links
and runs the elaborated `slice4` overload (the modcache failure).
`test_gates_gimple_jobs_not_off.py` pins that no OFF pattern matches the five
again, and the bootstrap pin now lists only `mojoc` as still owned by this
entry.

## Original context (carried over from the deleted `GATE_red_recover_land_2026-11-02` doc)

The `recover-land` round (branch `work/recover-land`, base `8b69d5a8b`) gated RED
on 2026-11-02 with 23 jobs failing. Known observations from that report:

- `gimple` had 4 pre-existing failures on master at the time of that report.
- `coro` failed on master without recovery commits; `doc-refs` passed on rerun
  but failed in the gate (cause unexplained in that report).
- Repeated error seen: `module 'mojo.middle.coro' has no attribute 'module_qualifier'`.
- `bootstrap-verify` / `bootstrap-validate` were reported as still running while
  these 23 were OFF.

## Next step

1. Re-run each job in the pattern (or consult a fresh full gate log) on current
   master/HEAD and narrow the OFF entry to jobs that are still red.
2. For each job proven green, remove it from the regex (or `gate on` when empty)
   in the same commit as the evidence.
3. Split unrelated failures into separate bug docs with their own OFF entries if
   needed, keeping every OFF entry's `doc` pointing at an existing file.

### 2026-11-22: `mojoc` was RESOURCE-CAPPED, not red -- and past the class

`mojoc` sits in this OFF entry, so it had not been run. Run directly with the
class it declares:

    python3 tools/suite.py mojoc --no-cache
    -> suite: 0 passed, 0 failed, 0 skipped, 1 resource-capped
       (728.9s wall, peak 8.0 GB)

The 8.0 GB is the `small` ceiling, so that verdict measured the CLASS, not the
job. Two places pinned it: `tools/suite.py`'s `mem='small'` and, more importantly,
the `Makefile`'s own `$(call memslot,mojoc,small)` -- the Makefile is what the
job actually runs, so changing only `suite.py` does nothing (measured: still
capped at 8.0 GB, 726.7s). Both now say `module` (24), with the memwhy recording
the measurement.

Re-run with the cap raised -- it now completes and is genuinely RED:

    suite: 0 passed, 1 failed, 0 skipped (550.7s wall, peak 9.5 GB)
    Compilation failed: mojo/middle/float8_dtype.py: In function '_alloc_DocstringCodeBlock':
      float8_dtype.py:249:17: error: invalid operands to binary >> (have 'double' and 'double')
      float8_dtype.py:249:17: error: invalid operands to binary << (have 'double' and 'double')
      float8_dtype.py:250:17: error: invalid operands to binary &  (have 'double' and 'double')

So the self-host compile (`fire.py build fire.py`) types `_decode`'s `bits`
parameter as `double` and then emits `>>`/`<<`/`&` on it. `bits` is bound from
`for bits in range(1 << total)` -- an Int -- and the same parameter also feeds
`2.0 ** (bits - bias)`, which is the likely unifier. NOT reproducible through
`fire.py build` on a standalone snippet carrying both shapes (two minimal repros
build clean), so it is specific to the whole-closure self-host compile; the next
probe should compile `float8_dtype.py` as part of the closure, or bisect which
other call site fixes the parameter's type.

`mojoc` therefore stays in the OFF entry -- but for a known, narrow reason now.

### 2026-11-22 (later): that reason is FIXED; the next one is `WordFacts`

Annotating the parameter -- `def _decode(bits: Int, fmt):` -- removes all three
`invalid operands` errors (measured: grep count 0 on a re-run, 739.0s). The body
already assumed an integer; the self-host compile was inferring `double` from
the parameter's use in `2.0 ** (bits - bias)`. Landed as `27809e6ef`.

The same re-run then fails later, at a DIFFERENT file:

    build_config.py:840:48: error: unknown type name 'WordFacts'

`build_config.py` is 487 lines and contains no `WordFacts`, and the largest
`#line ... build_config.py` directive in the generated `fire.ci` is 480 -- so the
reported `build_config.py:840` cannot come from that file's mapping at all.
Keeping the self-host build's scratch (`FIRE_KEEP_SCRATCH`, a temporary probe,
since reverted) shows `WordFacts` IS correctly declared there:

    .fire.build/fire.ci:1727: typedef struct WordFacts {
    .fire.build/fire.ci:1730: } WordFacts;
    .fire.build/fire.ci:2460/2785: WordFacts * fs_words;  WordFacts * _words;

and every use in it is a pointer or a helper (`_alloc_WordFacts`,
`_mojo_sizeof_WordFacts`, `_init_WordFacts`, `_mojo_repr_WordFacts`). So the
failing reference is in a DIFFERENT translation unit than `fire.ci`, not a
missing declaration in this one -- and it is NOT established that this is the
same family as the declined-fold `FormatStruct` blocker after all. The next
probe needs the gcc invocation's file list (or all the closure's `.ci` units
kept), not just the last scratch.

## Done when

`python3 tools/memslot.py --gb 8 --label gate-off-doc -- python3 -m unittest test_gates_off_entries_name_a_doc.py -v`
passes, proving every `tools/gates.json` OFF entry names an existing doc and
worker (so the recover-land entry is owned by a live doc, not a deleted path).

## PARKED 2026-12-13 (owner directive; cold-resume state)

Worker `a20bu-gate-recover-land-rema` (claim registered via tools/control.py,
24h, NOT released at park), worktree
`work/a20bu-gate-recover-land-rema`, branch
`work/a20bu-gate-recover-land-rema`, cut at `bdc029cd8`. This doc was moved
`bugs/hard/` -> `bugs/xhard/` by the park directive; `tools/gates.json` still
names the old `bugs/hard/...` path (park directive forbade touching it): on
resume/landing, retarget that `doc` pointer (or restore the path) in the same
commit that discharges the OFF entry -- `test_gates_off_entries_name_a_doc.py`
fails while the pointer dangles, by design.

Commits by this worker on this branch: `57470e80b` (the checkpoint below,
7 files) and the commit carrying this section. Nothing else; tree was clean
at park (three scratch repro scripts were deleted, not committed).

Master moved meanwhile: sibling bu2 (`a20bu2-gate-red-recover-land`) landed
via stack-10 (`f948483b9`, `8e4b7f46a`), and `bootstrap-stage1-transitive`
was re-enabled on master (`b921fa738`, `887340946`); master HEAD was
`ab3295591` at park. FIRST resume step: merge/rebase current master, then
re-read `tools/gates.json` and `test_gates_bootstrap_jobs_not_off.py` on the
new base before any disposition edit -- the OFF landscape may have shifted.

### What landed in 57470e80b

Remainder at branch point: `tools/gates.json` OFF `^(mojoc|selfhost)$` owned
by this doc. Both jobs were red on `bdc029cd8`, for two distinct defects,
both now fixed:

1. **`mojoc` -- `_SELFHOST_SIGS` arity drift.** `0380f37fa` (2026-12-12)
   added `gcc_extra_flags` as `jit_compile_and_execute`'s 7th parameter in
   `fire.py:1283` without updating the hand-written row in
   `gimple_codegen.py` (`_SELFHOST_SIGS`, was 6 params). Whole-closure
   compile died at gcc: `conflicting types for 'jit_compile_and_execute'`
   (definition `_Bool(char *, char *, int64_t x5)` vs the 6-param decl).
   Fix: row now declares 7 params (`char *, char *, int64_t x5`), comment
   updated. The drift pin in `test_gimple.py`
   (`handwritten_selfhost_signature_tables_match_the_source`) never checked
   this row (no subject for it): subjects now cover EVERY `_SELFHOST_SIGS`
   row -- WordFacts rows resolved off `mojo.middle.valueinfo.WordFacts`,
   free functions (`_merge_struct_inheritance`, `_compute_exc_descendants`,
   `_selfhost_syms`, `_selfhost_impl_py_files`,
   `jit_compile_and_execute` via `fire`) -- plus a completeness assertion
   (a table row with no subject fails the test), and
   `selfhost_emitted_return_type` caches per-module compiled C.

2. **`selfhost` -- async runtime not linked for sibling-only async
   generators.** With (1) fixed, `mojoc` passes but `selfhost`
   (`test_selfhost.py` -> `fire.build_executable`, single-TU inline path)
   failed at LINK: undefined `_mojo_dyn_async_lookup`,
   `_mojo_dyn_async_register`, `_mojo_dyn_async_unregister`,
   `_mojo_async_schedule_ready`, referenced from a sibling companion CAS
   object. Cause: `fire.py`'s `build_executable` linked
   `runtime/fire_async_runtime.cpp` only inside its own-companion
   (`if cpp_code:`) block keyed on `'fire_async_runtime.h' in c_code`;
   a sibling-only async generator has root `cpp_code == ''` and the
   header only in the sibling's text. Fix: `_needs_async_runtime_box`
   on `GimpleGen` (shared-by-reference like `_link_needs_cxx_box`:
   declared in `gimple_codegen.py`, added to `_PIPELINE_RESULT_ATTRS`,
   threaded in `emit_resolve.py`'s temp_gen sharing block), set in
   `module_gen.py`'s cpp prelude and in `emit_infra.py`'s
   `_compile_link_inline_cpp_unit` funnel when the companion text
   includes the header; `compile_to_gimple_with_cpp` gains the additive
   `async_runtime_out` out-param; `fire.py` links the runtime after
   collecting all companion objects, keyed on that answer OR the legacy
   textual checks. Pinned by `test_selfhost.py`:
   `sibling_async_gen_links_async_runtime()` (wired into `static_ok`).

### Measured evidence (all on bdc029cd8 + these changes unless noted)

- Baseline `mojoc` (pre-fix): suite FAIL, 2735.3s, peak 15.7 GB, gcc
  `conflicting types for 'jit_compile_and_execute'` (myinterpreter.py:26467,
  fire.py:1258) -- the defect above, nothing else.
- `mojoc` with fix (1) only: suite PASS, 3246.7s, peak 16.1 GB.
- Drift test standalone (AST-extracted from test_gimple.py): PASS.
  Full `test_gimple.py`: 486 passed / 10 failed, failure set IDENTICAL to
  a pristine-baseline worktree run at `bdc029cd8` (pre-existing: generator_
  unresolved_callee_honest_refusal, generator_next_on_assigned_var_
  compiles_via_cpp_path, user_defined_dunder_repr_is_called,
  gen_taking_middle_helper_is_never_reached_by_a_local_import,
  func_state_snapshot_covers_reset_func, callable_return_type_survives_
  its_carrier, len_of_a_local_declared_from_None_is_cast_into_its_int64_t_
  copy, prelude_sort_without_import_runs_the_real_sort,
  preseeded_ast_struct_tables_match_the_dataclasses,
  prelude_sort_runs_the_real_sort). Baseline comparison was run BEFORE
  fix (2)'s edits; re-run after merging current master (below).
- `selfhost` with fix (1) only, default 3600s cap: FAIL by memcap TIMEOUT
  at 3600.6s still inside gcc -O0 (load artifact, not a verdict). Re-run
  `--timeout 7200`: real FAIL at link, undefined symbols above
  (peak 15.0 GB, job 3944.3s) -- defect (2).
- Minimal repro (root imports sibling agen, root calls it,
  `MOJO_CORO=cpp`, `fire.build_executable`): RED pre-fix (same undefined
  symbols from the sibling CAS object), GREEN post-fix (links, runs).
  Same shape through link-mode `fire.py build`: built OK even pre-fix
  (driver.py's c_code-keyed condition happened to see the header there;
  driver.py deliberately untouched -- retest on resume if the shape
  changes).
- `test_gimple_async_runner.py` post-fix: 41 passed, 0 failed.
- The new `test_selfhost.py` pin standalone: PASS.

### UNVERIFIED at park (do not treat as proven)

- Final `python3 tools/suite.py mojoc selfhost --timeout 7200` rerun with
  BOTH fixes was RUNNING in the background at park: `mojoc` admitted after
  a ~2h memslot queue and still running; `selfhost` not yet started. Check
  `build/suite.log` in this worktree and
  `suite_final.log`
  first on resume; if neither shows a completed verdict, rerun the suite
  command (use `--timeout 7200`: at fleet load the default 3600s cap kills
  both jobs mid-gcc; `mojoc` best observed 3246.7s job time).
- `python3 tools/suite.py stdlib` NOT yet run (required: gimple_codegen.py
  and fire.py touched). Compare `skip <module>:` count and
  `FAILED: N (E expected, U unexpected)` U against a bdc029cd8 baseline
  worktree if either moved.
- Named quick test `test_gates_off_entries_name_a_doc.py` not run
  post-change (gates.json untouched by this worker, but the doc path in it
  now dangles after the park move -- see top of this section).
- Full `test_gimple.py` not re-run after fix (2)'s edits (drift test and
  async runner were; the edits add no generated-text change by
  construction, but measure it).

### Remaining steps, in order

1. Merge current master (see above); recheck gates.json + bootstrap pin.
2. Collect or rerun the mojoc/selfhost suite verdict (above). If both
   green: full-fix disposition -- remove the `^(mojoc|selfhost)$` OFF
   entry from `tools/gates.json`, DELETE this doc, fix citations
   (`test_gates_bootstrap_jobs_not_off.py` remainder logic,
   `bugs/hard/README.md` row if the hard copy remains,
   `bugs/xhard/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:55`,
   the deleted part5 predecessor doc (deleted by `8d17f3461`),
   `test_gates_runtime_jobs_not_off.py:3`,
   `test_gates_doc_refs_jobs_regression.py:5`), run
   `python3 tools/dangling_doc_refs.py --ratchet` clean, run the named
   quick test and the `gates-*` pins. If `selfhost` is red again, its
   suite.log section names the next defect -- that becomes the remainder.
3. Run `python3 tools/suite.py stdlib`; run full `test_gimple.py`
   (memslot 8) and confirm the same 10 pre-existing failures.
4. Watch item only: `driver.py:315` keys the same async-runtime link on
   client `c_code` alone; leave unless a link-mode repro fails.

### 2026-12-13 resume (a20n86): pins retargeted, spot checks green, gate verdict still owed

Branch `work/a20n86-gate-recover-land-remainder`. Unpark move in
`0bcfb5828` (this doc `bugs/xhard/` -> `bugs/hard/`, with the
`tools/gates.json` OFF-entry `doc` pointer retargeted in the same commit).

Ancestry on current HEAD: the parked checkpoint `57470e80b` (sig-arity +
closure-wide async linking) IS an ancestor of HEAD, and bu2's
`bootstrap-stage1-transitive` re-enable `8d17f3461` is too. Both fixes are
present in the tree: the 7-parameter `jit_compile_and_execute` row in
`_SELFHOST_SIGS`, and `_needs_async_runtime_box` / `async_runtime_out`
threaded through `gimple_codegen.py`, `fire.py` and the
`mojo/backend_gimple/` emitters, pinned by
`sibling_async_gen_links_async_runtime` in `test_selfhost.py`. The
`^(mojoc|selfhost)$` OFF entry is unchanged and still owned by this doc;
`test_gates_bootstrap_jobs_not_off.py` now lists only `mojoc` in
`REMAINDER_JOBS_STILL_OFF`, matching the bu2 landscape.

Real partial landings in this lane (no compiled-path files touched):

- `test_gates_bootstrap_jobs_not_off.py`: `REMAINDER_DOC` retargeted
  `bugs/xhard/...` -> `bugs/hard/...`. Without this the pin fails after
  the unpark move (it finds zero remainder entries by doc path).
- Prose citations retargeted xhard -> hard in
  `test_gates_runtime_jobs_not_off.py` and
  `test_gates_doc_refs_jobs_regression.py`, and the deleted part5
  predecessor citation in this doc replaced by its deleting commit, so
  this file adds no new dangling-citation ratchet entry.

Spot checks run on current HEAD (named tests only; no gate jobs):

- Done-when `test_gates_off_entries_name_a_doc.py`: PASS (direct
  unittest). The memslot-wrapped form stalled in the admission queue
  (fleet at the 120 GB system cap, 7 jobs ahead); the lane's own wrapper
  was identified by exact pid and terminated, and the same test was run
  directly instead.
- Gates pins combined (`test_gates_bootstrap_jobs_not_off`,
  `test_gates_runtime_jobs_not_off`,
  `test_gates_doc_refs_jobs_regression`,
  `test_gates_off_entries_name_a_doc`): 7 tests PASS.
- Sig-drift pin `handwritten_selfhost_signature_tables_match_the_source`
  (AST-extracted standalone, as at park): PASS.
- `sibling_async_gen_links_async_runtime` (standalone, minimal repro
  build, not the `selfhost` job): PASS.
- `python3 test_gimple_async_runner.py`: 41 passed, 0 failed.

Not run, and why the doc is NOT deleted: the `mojoc`/`selfhost` suite
jobs are out of scope for this lane (no gate runs), and no completed
verdict for them exists on current HEAD -- the parked final rerun's log
is gone with its worktree, and neither `build/suite.log` nor a final log
is present here. Parked evidence (`mojoc` PASS with fix (1) only on the
old base; fix (2) proven by minimal repro) plus the spot checks above do
not prove both whole-closure jobs green on today's HEAD, so the OFF
entry must not be removed on ancestry alone. Full `test_gimple.py` and
the stdlib suite were also not run in this lane (no compiled-path touch
here; both remain owed from the parked checkpoint before OFF removal).

Exact integrator steps:

1. Run `python3 tools/suite.py mojoc selfhost --timeout 7200` on landed
   master and read the `build/suite.log` sections.
2. If both PASS: remove the `^(mojoc|selfhost)$` OFF entry from
   `tools/gates.json`; update `test_gates_bootstrap_jobs_not_off.py`
   (drop the remainder-entry test and `REMAINDER_DOC` /
   `REMAINDER_JOBS_STILL_OFF`, keep the bootstrap-not-off pin); rewrite
   the remaining path citations (runtime/doc-refs pins,
   `bugs/xhard/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`)
   to name this bug / commit `57470e80b`; DELETE this doc in the same
   commit; run `python3 tools/dangling_doc_refs.py --ratchet` (zero new
   from these files), the Done-when test and the `gates-*` pins; run
   `python3 tools/suite.py stdlib` and full `test_gimple.py`, comparing
   against the parked baselines (stdlib `skip`/`U` counts; the same 10
   pre-existing `test_gimple.py` failures recorded in the PARKED section).
3. If either job is red: its suite.log section names the next defect --
   that becomes the remainder; keep this doc and the OFF entry, and
   split the defect into its own doc if it is unrelated to the two
   `57470e80b` fixes.