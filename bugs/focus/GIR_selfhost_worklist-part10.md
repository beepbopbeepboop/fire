SPLIT: GIR_selfhost_worklist-part10-part1, GIR_selfhost_worklist-part10-part2

# GIR self-host worklist part 10: mojoc segfaults in gen_module_impl, depending on cwd

Split from `GIR_selfhost_worklist` (hard). The self-hosted `mojoc` intermittently segfaults inside
`gen_module_impl` on trivial programs, and always when the program sits in the binary's working
directory. Nothing in the worklist says which path is cwd-sensitive.

## Goal

Turn the cwd-dependent crash into a deterministic reproduction and fix the cause it names.

## Acceptance

- A trivial program run with the binary's cwd set to the program's own directory exits 0 every time
  (ten consecutive runs), the same as from any other directory.
- The doc records the lldb backtrace of one crashing run (ASLR left on, per the probe recipe), with
  the frame in `gen_module_impl` that reads the cwd-relative path or the uninitialised value.

## Done when

New test `test_gir_selfhost_worklist_part10.py` (added by this part). It writes a one-line program
into a directory under `.tmp/`, runs the binary in `SELFHOST_OUT` from inside that directory ten
times, and asserts every run exits 0 with the same output. It fails when `SELFHOST_OUT` is unset.
Run under `tools/memcap.py --limit-gb 8`.

## Notes

- Measure first: does the crash need the cwd to contain the program, or only a file named like a
  module? A cwd-relative module lookup that finds a file in cwd is the likeliest cause; check it.
- The intermittent part is the hard half. If ten runs cannot be made to fail deterministically,
  make the reproduction deterministic first (fixed input, fixed cwd) and record the rate.

## Status (2026-12-10): planning round — reproduction harness landed, root cause not yet measured

Landed: `test_gir_selfhost_worklist_part10.py` (the Done-when test). It fails when `SELFHOST_OUT`
is unset or holds no `mojo_selfhost`, and otherwise runs the binary ten times from the program's
own directory with `MOJO_HOME` removed from its environment. Verified here only for the
unset/missing failure paths (both exit 1). The crash itself was NOT reproduced: no self-hosted
binary exists in this worktree, and building one is an integrator job (~15 min, ~10 GB).

### What the code says (read, not measured)

The compiled binary has no source location of its own: `__file__` is `<bootstrap>`, so
`compiler_source_dir` answers the process CWD unless `MOJO_HOME` is set.

- `module_loader.py:30` `compiler_source_dir`: `_d = dirname(abspath('<bootstrap>'))` == CWD;
  `MOJO_HOME` overrides it only when set. This is the one place the cwd dependence is decided.
- `gimple_codegen.py:444-449` `_SELFHOST_DIR` is built from it. Every consumer then reads
  `_SELFHOST_DIR` as "the compiler source directory":
  - `mojo/backend_gimple/module_gen.py:980, 1022, 1039` (`_seed_selfhost_module_globals`,
    `_seed_selfhost_struct_dict_field_types`, `_seed_selfhost_return_elem_types`) run inside
    `gen_module_impl`'s pre-passes. With CWD = the program directory they scan that directory
    for `gimple_*.py`, find nothing, and seed empty tables.
  - `mojo/backend_gimple/emit_infra.py:2153-2154` `_is_py_sibling` and `:2207-2217`
    `_cand = _sd + '/' + mod + '.py'`: a bare import is resolved against CWD. This is the
    "file named like a module" path: a `<mod>.py` in the cwd is taken as a compiler sibling.
  - `mojo/middle/methods_shared.py:135, 202-232` and `mojo/middle/funcs_shared.py:3459, 3635`.
- `gimple_codegen.py:7014-7025` `_selfhost_load_gimplegen_class` tries `(_src_dir, _SELFHOST_DIR,
  '.', '..')`: the relative `'.'`/`'..'` entries are a second cwd dependence.
- `gimple_codegen.py:7672-7676` `_sh_sibling` uses a bare `os.path.isfile('fire_compiler.py')`
  when the entry has no directory component (the `filename` is relative to cwd).

### Measurements the next round needs (in order)

1. Build the binary once, keeping debug info: `python3 tools/memcap.py --limit-gb 30 -- env
   SELFHOST_PROBE_DEBUG=1 python3 tools/selfhost_probe.py build <DIR>`.
2. Reproduce with the harness: `SELFHOST_OUT=<DIR> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part10.py`. Record how many of the ten runs fail (the rate),
   and the rate with the program outside the cwd (run the binary from `/`, same program path).
3. Split the trigger. Put the program in a directory that also contains (a) nothing else, (b) a
   `gimple_codegen.py` copy, (c) a file named `<module>.py` for an import the program makes. Whichever
   of the three flips the result names the mechanism: (a) means the seeders in `module_gen.py`
   reading an empty `_SELFHOST_DIR`; (b) means `_selfhost_load_gimplegen_class`'s cwd candidates; (c)
   means `emit_infra.py:2217`.
4. lldb with ASLR on (per `tools/selfhost_probe.py` docstring): `lldb -b -o 'settings set
   target.disable-aslr false' -o 'run --dump-full part10_prog.mojo' -o 'bt 12' <DIR>/mojo_selfhost`
   run from the program directory, to name the `gen_module_impl` frame that reads the cwd path.

### Decision the measurement settles

- If the trigger is the seeders (step 3a): the fix is to stop reading `_SELFHOST_DIR` as a directory
  at all in the binary. Bake the real compiler-source directory into the binary at build time (the
  build already knows it: `gen._selfhost_src_dir` at `gimple_codegen.py:7684`), and make
  `compiler_source_dir('<bootstrap>')` return that constant instead of CWD. Remove the `'.'`/`'..'`
  and bare `fire_compiler.py` fallbacks in the same change, so there is one answer.
- If it is an import shadow (3c): `emit_infra.py:2153` and `:2207` must look only in
  `_SELFHOST_DIR` once it is correct, and must never take a bare module name from cwd.
- Pure-Python regression pin (no binary needed, add it with the fix): `module_loader.compiler_source_dir('<bootstrap>')`
  with `MOJO_HOME` unset, run from a directory that holds a `gimple_codegen.py`, must NOT return that
  directory.

### Gate for the fix

The quick test is the harness above with `SELFHOST_OUT` set (integrator-run), plus the pure-Python
pin. Byte-identical `--dump-full` output before/after on one succeeding program is the behaviour
check, since the fix must not change any compile that already works from the repo root.

### Replan (2026-12-11): split into parts

Part 1 (the `_selfhost_load_gimplegen_class` CWD candidates, `gimple_codegen.py`; FIXED: the `'.'`/`'..'`
candidates were removed, pinned by `test_gir_selfhost_worklist_part10_part1.py`) and part 2
(`compiler_source_dir('<bootstrap>')`
answering the CWD, `module_loader.py:30`), each with a pure-Python quick test that fails on the current tree.
Part 2 is FIXED (2026-12-11): `compiler_source_dir('<bootstrap>')` no longer answers the CWD; the compiler's
source directory is baked into `module_loader.BUILD_SOURCE_DIR` by `gimple_codegen.bake_build_source_dir` at
the import read in `emit_resolve._compile_imported_module`, and the `selfhost_fingerprint()` covers it. Its
doc is deleted. Part 1 is NOT fixed: `test_gir_selfhost_worklist_part10_part1.py` still fails on master.
This doc stays hard and keeps what the parts do not cover:

- The binary-level acceptance: the ten-run harness `test_gir_selfhost_worklist_part10.py` with `SELFHOST_OUT`,
  the trigger split (step 3 above), and the lldb backtrace (step 4). These need a built `mojo_selfhost` and are
  integrator work; nothing here has been measured on a binary yet.
- The `_sh_sibling` bare-name fallback at `gimple_codegen.py:7731-7732` (`os.path.isfile('fire_compiler.py')` when
  `filename` has no directory). Same class of bug; not reachable from the harness program. Not yet split.
- Whether the harness crash is caused by the seeders (`module_gen.py`) or by the import shadow (`emit_infra.py`)
  is still unmeasured. Parts 1 and 2 remove the CWD answer either way; the step-3 split decides whether
  `emit_infra.py` needs its own part.

## Status (2026-12-13): remainder fixes landed; binary acceptance blocked by a pre-existing self-host build break

Landed this round (the two pure-Python remainders above, plus one duplicate part 1 missed):

- `mojo/backend_gimple/emit_funcs.py`: `_selfhost_scan_gimplegen_extra_fields` still tried
  `(_src_dir, _SELFHOST_DIR, '.', '..')` — part 1 removed those entries only from
  `_selfhost_load_gimplegen_class`, and this function's docstring claimed "same fallback order" as it.
  The `'.'`/`'..'` candidates are deleted; the docstring now states why. (Static check for trigger (c):
  `emit_infra.py`'s `_is_py_sibling`/`_cand` already read only `gimple_codegen._SELFHOST_DIR`, which
  part 2 made correct, so no `emit_infra` change was needed.)
- `gimple_codegen.py`: the `_sh_sibling` bare fallback is gone. The entry decision is extracted as
  `_selfhost_entry_src_dir(filename)`: basename in the allowlist AND (entry's own directory is
  `_SELFHOST_DIR` — for a bare filename that is `abspath('')` == CWD, so bare-from-the-repo-root still
  qualifies — OR the entry's own directory holds a `fire_compiler.py` sibling). A bare `fire.py` in a
  directory that merely holds a stray `fire_compiler.py` copy no longer seeds GimpleGen.

Pinned by `test_gir_selfhost_worklist_part10_part3.py` (8 checks): scan decoy field leaked via BOTH
`'.'` and `'..'` before, absent after; entry cases (bare decoy CWD, bare from `_SELFHOST_DIR`, pathed
compiler tree, stage2 `'../fire.py'`, non-entry basename, plain user `fire.py`) all as specified.
Part 1's test also passes on this tree (commit `d99db1a2a` had already landed it; the "Part 1 is NOT
fixed" line in the Replan above is stale).

Measurements:

- Byte-identical output vs a pre-fix worktree at `a2e69e3f0`: a user program's `--dump-full`
  (101,804-byte `.ci`) and a bare-`fire_compiler.py` entry compile (546,132 chars, GimpleGen
  registered both sides) are both `cmp`-identical before/after.
- `tools/suite.py stdlib`: `stdlib-dylib` DISABLED under its own doc (not run); `stdlib-syntax`
  first run RESOURCE-capped at the 4 GB ceiling after 500/610 files passed, 0 failed; re-run with
  `MEMLIMIT_GB=8` PASS, exit 0, peak 2.6 GB (exit 0 there means 0 unexpected failures).
  `tools/suite.py modcache` PASS, exit 0, peak 1.1 GB.
- Self-host build attempted (`tools/memslot.py --gb 30 -- env SELFHOST_PROBE_DEBUG=1 python3
  tools/selfhost_probe.py build <dir>`): the dump succeeded, gcc failed with
  `conflicting types for 'jit_compile_and_execute'` — 6-parameter declarations
  (`char *, char *, int64_t x4`) vs the 7-parameter definition. This is PRE-EXISTING on this tree,
  not this change: a baseline `--dump-full fire.py` from the pre-fix worktree (peak 14.4 GB) produced
  a `fire.ci` with the same conflict (many 6-param declarations, a 7-param stub declaration, and the
  7-param definition `input_file, src, opt_flag, debug_flag, program_args, auto_gpu,
  gcc_extra_flags` from `fire.py`). This round's diff touches neither `fire.py` nor
  `myinterpreter.py`, and the smaller outputs above are byte-identical. (The matching mine-tree
  whole-closure dump did not complete — its shell was killed — so the baseline dump is the evidence.)

Remains (integrator work, unchanged):

1. Whoever owns the tree's self-host build break: make the generated declarations of
   `jit_compile_and_execute` agree with its 7-parameter definition. Until the tree builds, no
   `mojo_selfhost` exists to run the harness against.
2. Build once (`SELFHOST_PROBE_DEBUG=1`, recipe above), then
   `SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3
   test_gir_selfhost_worklist_part10.py` (ten runs from the program's own directory), the step-3
   trigger split (empty dir / `gimple_codegen.py` decoy / `<module>.py` decoy), and an lldb
   backtrace if anything still crashes.
3. On a green harness: delete this doc, drop `GIR_selfhost_worklist-part10` from the SPLIT line and
   the cwd-segfault line in `bugs/focus/GIR_selfhost_worklist.md`, drop its row in
   `bugs/hard/README.md`, and run `python3 tools/dangling_doc_refs.py --ratchet`.

## PARKED (2026-12-13): cold-resume record

Parked by owner directive 2026-12-13; accumulated work lands to master as-is and this task resumes
later from this section. Resume state, complete:

- **Where:** branch `work/a20cb-gir-selfhost-worklist-`, worktree
  `work/a20cb-gir-selfhost-worklist-`, claim name
  `a20cb-gir-selfhost-worklist-` (registered via `tools/control.py` by the parent for 24h; NOT
  released or renewed by this worker — the landing/resume owner handles the claim).
- **Committed:** `86bba5a6d` "GIR part10 remainder: drop last CWD compiler-source lookups"
  (parent `a2e69e3f0`; tree clean at park time, so no separate checkpoint commit was needed).
  This park commit moves this doc `bugs/hard/` → `bugs/xhard/` and appends this section only;
  README/OPEN_WORK/citations/gates/suite-registry untouched by design (landing stack regenerates
  the index).
- **What landed in `86bba5a6d`:**
  - `mojo/backend_gimple/emit_funcs.py`: `_selfhost_scan_gimplegen_extra_fields` no longer tries
    the `'.'`/`'..'` CWD candidates (the duplicate part 1 missed); docstring corrected to the
    `_src_dir` → `_SELFHOST_DIR` order. Static check: `emit_infra.py` already read only
    `_SELFHOST_DIR` (correct since part 2), so no change there.
  - `gimple_codegen.py`: `_sh_sibling` bare `os.path.isfile('fire_compiler.py')` CWD fallback
    deleted; the entry decision is extracted as `_selfhost_entry_src_dir(filename)` — allowlisted
    basename AND (entry's own dir is `_SELFHOST_DIR`, where a bare filename's `abspath('')` is the
    CWD, so bare-from-repo-root still qualifies — OR entry's own dir holds a `fire_compiler.py`
    sibling, preserving pathed, fresh-checkout, and stage2 `'../fire.py'` shapes). Call site and
    stale comments updated; `_run_pipeline` registers iff the helper returns a directory.
  - `test_gir_selfhost_worklist_part10_part3.py` (new pin, 8 checks) and this doc's 2026-12-13
    Status above.
- **Measured evidence (all this round, pre-park; nothing re-run for the park itself):**
  - part3 pin: FAIL before (scan decoy field `_part10_decoy_field` leaked via BOTH `'.'` and
    `'..'`), PASS 8/8 after; part1, part2, part2-bake tests PASS in the same final bundle.
  - Byte-identical vs pre-fix worktree at `a2e69e3f0`: user-program `--dump-full` `.ci`
    (101,804 bytes) and bare-`fire_compiler.py` entry compile (546,132 chars, GimpleGen
    registered both sides) — `cmp` clean both.
  - `tools/suite.py stdlib`: `stdlib-dylib` DISABLED under its doc (not run); `stdlib-syntax`
    RESOURCE-capped at the 4 GB ceiling on first run (500/610 files, 0 failed), then PASS exit 0
    with `MEMLIMIT_GB=8` at 2.6 GB peak (⇒ 0 unexpected failures). `tools/suite.py modcache`:
    PASS exit 0, peak 1.1 GB.
- **Blocking item — binary acceptance, still open:**
  - The self-host build on this branch's base (`a2e69e3f0`) fails in gcc:
    `conflicting types for 'jit_compile_and_execute'` (6-param declarations vs 7-param
    definition in `fire.py`). Proven pre-existing: the pre-fix baseline `--dump-full fire.py`
    generated a `fire.ci` with the identical conflict (evidence in the 2026-12-13 Status above).
    The matching mine-tree whole-closure dump never completed (shell daemon killed; orphaned
    memslot child terminated by exact pid) — labelled unverified, baseline dump is the evidence.
  - The parking directive notes sibling lanes carry identical fixes and that master `fd911352f`
    ("Self-host: jit_compile_and_execute sig gains gcc_extra_flags param; memo keeps list
    identity" — subject inspected via `git log` at park time, present on master/integ) addresses
    the signature. In this repo's history, `git log --all -S _selfhost_entry_src_dir` shows only
    `86bba5a6d` introducing that helper (checked at park time); do not assume the sibling fixes
    are in this branch — diff against master at resume.
  - Exact integrator next steps (unchanged from Status above): on a tree whose self-host build is
    green, build with `SELFHOST_PROBE_DEBUG=1` via
    `python3 tools/memslot.py --gb 30 --minutes 45 --label a20cb-gir-selfhost-worklist- -- env
    SELFHOST_PROBE_DEBUG=1 python3 tools/selfhost_probe.py build <DIR>`; run
    `SELFHOST_OUT=<DIR> python3 tools/memcap.py --limit-gb 8 -- python3
    test_gir_selfhost_worklist_part10.py` (ten runs from the program's own directory, MOJO_HOME
    stripped by the test); run the step-3 trigger split (empty dir / `gimple_codegen.py` decoy /
    `<module>.py` decoy) and an lldb backtrace (ASLR on, per `tools/selfhost_probe.py`) if anything
    still crashes. On a green harness: delete this doc, drop `GIR_selfhost_worklist-part10` from
    the SPLIT line and the cwd-segfault line in `bugs/focus/GIR_selfhost_worklist.md`, drop its row
    in `bugs/hard/README.md`, run `python3 tools/dangling_doc_refs.py --ratchet`.
- **Blockers:** none for the landed code. The only open scope is the binary-level acceptance
  above, gated on a green self-host build on the resume base. Nothing in this park round was
  re-verified; all measurements are the pre-park ones recorded above.

## Status (2026-12-13, a20n95 resume): pins re-verified on master; binary acceptance blocked on memslot admission

Branch `work/a20n95-gir-selfhost-worklist-part10` (base `661341353`). Unpark move alone:
`6ac464119` (`bugs/xhard/` → `bugs/hard/`). No code changed this round — move, the parent-doc
pointer fix in `bugs/focus/GIR_selfhost_worklist.md:115`, and this Status only — so no
compiled-path stdlib suite is owed; the doc's named quick tests below are the verification.

Re-verified on this base:

- Ancestry: `86bba5a6d` (part 3 remainder) and `fd911352f` (`jit_compile_and_execute` sig fix)
  are both ancestors of HEAD (`git merge-base --is-ancestor`, checked). Their presence is not a
  green build — the build itself was not exercised (admission below).
- Pins, all PASS: `test_gir_selfhost_worklist_part10_part1.py`,
  `..._part2.py`, `..._part2_bake.py`, `..._part3.py` (8/8). Main harness with `SELFHOST_OUT`
  unset FAILs exit 1 as designed.
- Byte-identical spot-check (isolated pair, temp worktrees at `a2e69e3f0` pre-fix and
  `86bba5a6d` post-fix, removed after): trivial one-line program `--dump-full` under
  `tools/memcap.py --limit-gb 8` exits 0 both sides; `prog.ci` is 30,650 bytes and `cmp`
  identical. The same program dumped on current HEAD differs in size (31,508 bytes) — expected
  after the sibling fixes since `86bba5a6d`, not a part-10 claim, and not chased here.

Admission attempt (honest queue facts; no sibling binary was invoked as proof):

- Enqueued the gb30 self-host build to a fresh absolute out-dir outside the tree:
  `python3 tools/memslot.py --gb 30 --minutes 45 --label a20n95-part10-selfhost -- env
  SELFHOST_PROBE_DEBUG=1 python3 tools/selfhost_probe.py build <DIR>` — ticket #3015,
  13 ahead in line, system used 106.8 GB at enqueue (cap 120 GB, so a 30 GB admission needs
  used ≤ 90 GB).
- Observed ~5 minutes: used fell to ~66–73 GB and the head tickets were admitted
  (reserved 78/96 GB, 18 GB free), but this ticket stayed WAIT with 6 tickets ahead
  (`bootstrap-stage1-transitive` gb24, the a20n82/a20n81 gb30 self-host builds,
  `a20n87-mojoc` gb30, `a20n91-...` gb24, the a20n92 gb30 self-host build) behind holders
  running ~15-minute builds. Not admitted within this slice.
- Stopped by killing only its own memslot wrapper, by exact pid after `ps` identification
  (verified no children; the job had not started). Ticket confirmed gone from the ledger;
  the out-dir is empty. Nothing was built.

Exact integrator steps (unchanged in substance from the PARKED record, now executable on a
base that contains both `86bba5a6d` and `fd911352f`):

1. When `python3 tools/memslot.py status` shows the queue can admit gb30 (system used ≤ 90 GB
   and this ticket at the head), build once to a fresh absolute out-dir:
   `python3 tools/memslot.py --gb 30 --minutes 45 --label a20n95-part10-selfhost -- env
   SELFHOST_PROBE_DEBUG=1 python3 tools/selfhost_probe.py build <DIR>`. If gcc fails again,
   record the first error verbatim — do not substitute any sibling lane's binary.
2. Ten-run harness from the program's own directory:
   `SELFHOST_OUT=<DIR> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part10.py`.
3. Trigger split (step 3 of the 2026-12-10 Status): empty dir / `gimple_codegen.py` decoy /
   `<module>.py` decoy, recording the pass/fail rate of each.
4. If anything still crashes: lldb, ASLR on, `bt 12` in `gen_module_impl` (recipe in the
   PARKED section / `tools/selfhost_probe.py` docstring).
5. On a green harness: delete this doc, drop `GIR_selfhost_worklist-part10` from the SPLIT
   line and the cwd-segfault line in `bugs/focus/GIR_selfhost_worklist.md` (checked
   2026-12-13: `bugs/hard/README.md` carries no part10 row), and run
   `python3 tools/dangling_doc_refs.py --ratchet` expecting zero NEW citations.
