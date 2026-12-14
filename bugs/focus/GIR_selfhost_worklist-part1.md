SPLIT: GIR_selfhost_worklist-part1-part1, GIR_selfhost_worklist-part1-part2

# GIR self-host worklist part 1: containers/34 segfaults the self-hosted compiler

Split from `GIR_selfhost_worklist` (hard). Its open crash: `containers/34` segfaults in the
self-hosted binary with `mojo_set_sorted(NULL)` reached from a typed `except`.

## Goal

Make `tools/pydiff_corpus/containers/34_list_copy_independent.py` compile and run under the
self-hosted compiler with the same stdout and exit code as CPython, by removing the NULL
`mojo_set_sorted` call that the typed-except path emits.

## Acceptance

- The self-hosted binary, run on `containers/34_list_copy_independent.py`, exits 0 and prints
  what CPython prints (no SIGSEGV, no `mojo_set_sorted` NULL dereference).
- The worklist's earlier "descendant-list fix" is re-traced on the current binary; the doc
  records where the NULL comes from (which dict/list slot is unset) rather than assuming it.

## Done when

New test `test_gir_selfhost_worklist_part1.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/containers/34_list_copy_independent.py`
against the binary that `tools/selfhost_probe.py build` produces in `SELFHOST_OUT`, and asserts the
verdict is OK. Run it under `python3 tools/memcap.py --limit-gb 8 -- ...`. The test skips
nothing silently: if `SELFHOST_OUT` is unset it fails with a message saying which env var to set.

## Notes

- Re-trace first with lldb (the probe's documented recipe, ASLR left ON). Do not trust the
  earlier trace: the worklist says it still crashes on mojoc31 after the source fix.
- The fix belongs in the generator path that lowers typed `except`; do not special-case the
  test program.
- Source of truth for the worklist line: `bugs/focus/GIR_selfhost_worklist.md` (SPLIT line names
  this part).

## PARKED 2026-12-13 (owner directive) — cold-resume state

Parked mid-work by owner directive 2026-12-13. Accumulated work is checkpointed on
branch `work/a20ca-gir-selfhost-worklist-` in worktree
`work/a20ca-gir-selfhost-worklist-`; claim
`a20ca-gir-selfhost-worklist-` (registered by parent, NOT released). Base: master
`b02161c90`. Checkpoint commit: **`677172e68`** (8 files, +187/-44). This doc move is
the following commit. Resume from this section + commit `677172e68`; do not redo the
traces below.

### What landed in 677172e68 (each item: defect → fix)

1. **Sig-arity build break (prerequisite).** `0380f37fa` added `gcc_extra_flags` as a
   7th parameter to `fire.jit_compile_and_execute` without updating
   `gimple_codegen._SELFHOST_SIGS` (6 params) → self-host build died with
   `conflicting types for 'jit_compile_and_execute'` (build1 log,
   `build/selfhost-a20ca/build.log:583313`). Fix: 7th `int64_t` row + comment.
2. **Async-link build break (prerequisite).** `fire.build_executable` only linked
   `fire_async_runtime.cpp` when the root module's own `.ci` mentioned
   `fire_async_runtime.h`, inside the `cpp_code` gate. Sibling companion objects
   (separate TUs, CAS objects) reference `mojo_dyn_async_*` invisibly to that check →
   link failed `undefined symbols ... _mojo_dyn_async_lookup` (build2 log). Fix:
   hoisted out of the gate; also triggered by companion `.cpp` text and by `nm -u`
   undefined async symbols in already-linked companions; sets `cxx_link`.
3. **Sorted descendant lists (this bug's own lineage).**
   `test_gir_selfhost_worklist_part1_part1.py` FAILed on HEAD (2 failures): the b27
   rewrite of `_compute_exc_descendants` (mojo/middle/types.py) dropped eabf165b8's
   final `sorted()` step, so values were insertion-ordered lists. Fix: restore the
   sorted-at-the-end loop + docstring. (Consumers re-sort, so dispatch was unaffected;
   the table contract was the regression.)
4. **Frozenset global ctypes.** Added `MojoSet *` rows to
   `mojo/middle/global_ctypes.py::_DISPATCH_TABLE_GLOBAL_CTYPES` for `_BUILTIN_NAMES`
   (fire_compiler), `_BINDING_FIELDS`, `_NON_BINDING_STR_FIELDS`,
   `_UNCHECKED_READ_FIELDS`, `_KEYWORDS`, `_PY_BUILTIN_NAMES`, `_RUNTIME_NAMES`
   (unknown_decl_check.py). Without a row the module struct types them `int64_t`.
   Verified in isolation: reference compile of unknown_decl_check.py now declares
   them `MojoSet *`. **Effect in the whole-closure binary: NOT sufficient alone** —
   see (6).
5. **`itcursor.cursor_for` boxed-None miss.** lldb trace (build4 binary, `.py` probe):
   `KeyError: 'full'` from `itcursor.remaining(gen, rec=0x0)` at itcursor.py:179,
   called from `emit_calls._lower_builtin_len:8214` for an ordinary `len(list)`.
   `_all.get(cname)` miss returns boxed None → `_rec is None` false →
   `_as_dict(box)` null → remaining(null). Fix: membership test
   (`if cname not in _all`) before the get.
6. **`unknown_decl_check._known_names` word-OR union (the .mojo blocker).** lldb on
   build5 at unknown_decl_check.py:340: `known` MojoSet used=0, cap word garbage;
   `scan.bound` used=1. Disassembly of `_unknown_decl_check__known_names` showed the
   first two `|` links correctly calling `mojo_set_union`, but the LAST link —
   `_stdlib_declared_names(module_loader.STDLIB_PATH)` via the function-local
   `import module_loader` — is a dynamic call returning an untyped word, so the
   final `|` tail-calls `_mojo_or_word` (bitwise OR of two set pointers).
   Fix in 677172e68: name import `from module_loader import STDLIB_PATH` +
   `_as_set(...)` around the stdlib scan (pattern already used by
   `_compiler_runtime_names`). **UNVERIFIED in a binary** — see verdicts.

Also landed: `test_gir_selfhost_worklist_part1.py` (this doc's named test: probe
containers/34 under `SELFHOST_OUT`, asserts `identical` verdict and no
`mojo_set_sorted(` in either `.ci`; fails loudly naming `SELFHOST_OUT` when unset —
verified) + its two `test_suite.py` census rows (budget count 1; UNREGISTERED
reason; both census checks PASS when run targeted).

### Measured verdicts (all under tools/memslot.py in the worktree)

Reference side:
- part1_part1: **FAIL 2/4 before fix 3** (values unsorted), **PASS 4/4 after**.
- part1_part2: PASS (before and after; no `mojo_set_sorted(` in reference
  containers/34 compile).
- test_unknown_decl_check: ok, before and after fixes 4/6.
- CPython `_known_names()` after fix 6: size 3657, contains print/list/len/type_of.
- test_suite census checks (`test_no_stale_per_child_budget_is_left_as_a_literal`,
  `test_every_test_file_is_registered`): PASS with the new test's rows.
- `tools/dangling_doc_refs.py --ratchet`: PASS (pre-deletion state).
- py_compile of all touched files: ok.

Binaries (all `tools/selfhost_probe.py build`, DEBUG=1, absolute out-dir required —
a relative out_dir fails the copy-back step inside the temp cwd, build3):
- build1 (pristine HEAD): FAIL gcc `conflicting types for 'jit_compile_and_execute'`.
- build2 (+fix 1): FAIL ld undefined `_mojo_dyn_async_*` / `_mojo_async_schedule_ready`.
- build3 (+fix 2): **Built OK**, then probe-copy failed on relative out_dir (my error).
- build4 (+fix 2, absolute out-dir): **built OK**; probe containers/34 FAIL
  `use of unknown declaration 'list'` rc=1, 2406 diff lines. Manual `.py` run:
  `KeyError: 'full'` (trace → fix 5). Manual two-line `.mojo`: print/x undeclared.
- build5 (+fixes 1,2,3,4,5): **built OK**; probe **still FAILs** identically
  (unknown declaration). lldb: known empty (fix 6 is the remaining cause).
- build6 (+fix 6): **was RUNNING at park time; not waited on. VERDICT UNKNOWN.**
  First resume step: check `build/selfhost-a20ca/build6.log` and the binary mtime
  (`build/selfhost-a20ca/mojo_selfhost` is build5's unless build6 overwrote it);
  if build6 died with the park, rebuild.

GCdev binaries (`90`) are NOT usable evidence: their cas runtime
dylibs are missing/stale (mojoc88 `.ci` output was binary garbage under a substitute
dylib). One useful mojoc88 fact: disassembly shows `_gen_stmt_TryStmt` correctly
calls `mojo_list_sorted_str` (no `mojo_set_sorted` there), and it did not crash on
containers/34 `.py` — the typed-except descendant path itself looks fixed upstream
(eabf165b8 + b3d7f8c13 + b27); the blockers above are what stand between that and a
green probe.

### Exact remaining items (in order)

1. **Build6 verdict.** If `build6.log` lacks `built .../mojo_selfhost`, rebuild:
   `SELFHOST_PROBE_DEBUG=1 python3 tools/memslot.py --gb 30 --minutes 240 --label
   a20ca-gir-selfhost-worklist- -- python3 tools/selfhost_probe.py build
   work/a20ca-gir-selfhost-worklist-/build/selfhost-a20ca`
   (absolute path mandatory).
2. **Named test.** `SELFHOST_OUT=<abs build dir> python3 tools/memslot.py --gb 8 --
   python3 test_gir_selfhost_worklist_part1.py`. Bar: verdict `identical`, rc=0,
   no `mojo_set_sorted(` in `.ref`/`.ci`. If still unknown-declaration: lldb-break
   at unknown_decl_check.py:340, print `((long*)known)[1]`; disassemble
   `_unknown_decl_check__known_names` tail for `mojo_set_union` vs `_mojo_or_word`.
   If `KeyError: 'full'` recurs on `.py`: retest fix 5 (build5 never reached it —
   probe dies at the .mojo check first).
3. **Stdlib gate for touched closure files** (fire.py, gimple_codegen.py,
   mojo/middle/*, unknown_decl_check.py): `python3 tools/suite.py stdlib` exit 0;
   watch `skip <module>:` count and `FAILED: N (E expected, U unexpected)` U-count
   vs HEAD. Do NOT run gate/bootstrap/native.
4. **Disposition.** If (2) identical + (3) clean: FULL FIX — delete this xhard doc in
   the fix commit, remove/regen its citations (bugs/hard/README row +
   `tools/dangling_doc_refs.py --ratchet` until clean; the landing stack
   regenerates indexes, but the doc's own deletion bar stands), remove the
   containers/34 bullet from `bugs/focus/GIR_selfhost_worklist.md`. Else PARTIAL
   (dated Status entry in this doc, now under bugs/xhard) or PLANNING per
   CLAUDE.md bug-round outcomes. Commit only this bug's files, explicit adds,
   never `build/` artifacts.

### Blockers / caveats

- No known blocker beyond build6 being unverified; memslot queue for a 30 GB build
  was 15–30 min at park time. Fixes 4/5 are unverified *in a binary* (build5
  included them but probe died earlier at unknown-decl; fix 5's `.py` path was
  never retested on build5 — resume can test build5's binary on a `.py` scratch
  copy before rebuilding if build6 is lost).
- The original segfault (`mojo_set_sorted(NULL)` from typed except) did NOT
  reproduce on any binary built here: failures were the three build/probe breaks
  above, each traced to root. Treat the doc's acceptance (identical verdict) as
  the bar, not crash-absence.

## Status 2026-12-13 (xhard resume, branch `work/a20n75-gir-selfhost-worklist-part1`) — PLANNING, blocked on build admission

Move commit: `0e87bd7a7` (this doc `bugs/xhard/` → `bugs/hard/`, alone). Base:
master `5df4a257a`. No code change this slice; no probe/test verdict observed —
nothing below claims one.

### Established this slice (measured, not assumed)

- Checkpoint `677172e68` is an ancestor of current master (`git merge-base
  --is-ancestor` verified), so fixes 1–5 are already on master. Spot-checked in
  the tree: 7-param `_SELFHOST_SIGS` row + comment (`gimple_codegen.py`),
  sorted-at-end loop (`mojo/middle/types.py:3835`), `MojoSet *` rows
  (`mojo/middle/global_ctypes.py:88,93`), `cname not in _all` membership
  (`mojo/middle/itcursor.py:97`).
- **Fix 6 was superseded upstream** by `776a762fc` (part9-part2 checkpoint):
  `_known_names()` and its `|` union no longer exist. Current form is
  `_known_name_sets()` returning a tuple of component frozensets
  (`unknown_decl_check.py:225-236`), tested separately by the caller
  (`:422-441`); module-level unions were likewise replaced by `update` builds
  (`:105-130`). The `_mojo_or_word` union defect is therefore closed by
  construction on current master, not merely patched.
- **One residual suspect remains in that rewrite:** `_known_name_sets` still
  does `import module_loader` + `module_loader.STDLIB_PATH` (`:232,236`) —
  exactly the function-local module-import pattern `_compiler_runtime_names`
  warns is a null module in the compiled compiler (`:213-217`). If the binary
  probe still reports unknown declarations, this line is the first suspect;
  the fix is the name import `from module_loader import STDLIB_PATH`
  (optionally `_as_str(...)` around the argument), mirroring `:216`.
- Admission, not code, blocked verification: a `memslot --gb 30` self-host
  build (absolute out-dir `build/selfhost-a20n75`) queued with 20 jobs ahead
  (FIFO head waiting since 13:57) and system used 118.7 GB against the 120 GB
  system cap; the 8 GB reference-half tests were likewise cap-blocked (sneak
  backfill is vetoed by the system cap). Own queued wrappers stopped by exact
  pid after `ps` identification. Reference-half verdicts in the PARKED section
  above remain checkpoint-tree evidence only; they were NOT re-run on current
  master this slice.

### Exact integrator steps (in order)

1. Rebuild the build6-equivalent on current master (absolute out-dir
   mandatory): `SELFHOST_PROBE_DEBUG=1 python3 tools/memslot.py --gb 30
   --minutes 240 --label a20n75-gir-selfhost-worklist-part1 -- python3
   tools/selfhost_probe.py build <abs>/build/selfhost-a20n75`, then confirm
   `<abs>/build/selfhost-a20n75/mojo_selfhost` exists and `build.log` shows
   the built line.
2. Named test: `SELFHOST_OUT=<abs>/build/selfhost-a20n75 python3
   tools/memslot.py --gb 8 -- python3 test_gir_selfhost_worklist_part1.py`.
   Bar: verdict `identical`, rc=0, no `mojo_set_sorted(` in `.ref`/`.ci`.
   - Still unknown-declaration: lldb-break at `unknown_decl_check.py:422`
     (`known_sets`), inspect the component sets; disassemble
     `_unknown_decl_check__known_name_sets` for the `STDLIB_PATH` read
     lowering; apply the name-import fix above and rebuild.
   - `KeyError: 'full'` recurs on `.py`: retest fix 5 (`itcursor.py:97`).
3. Reference halves on current master:
   `test_gir_selfhost_worklist_part1_part1.py`,
   `test_gir_selfhost_worklist_part1_part2.py`, `test_unknown_decl_check.py`
   (each under `tools/memslot.py --gb 8`).
4. Stdlib gate for the touched closure: `python3 tools/suite.py stdlib` exit
   0 (`MEMLIMIT_GB=8` rerun acceptable); `skip <module>:` count and
   `FAILED: N (E expected, U unexpected)` U-count must not increase vs master.
   No gate/bootstrap/native.
5. Disposition on (2) identical + (4) clean: FULL FIX — delete this doc in
   the fix commit, remove the containers/34 references in
   `bugs/focus/GIR_selfhost_worklist.md` (the open bullet and the
   "parked in bugs/xhard" line), and run `python3
   tools/dangling_doc_refs.py --ratchet` to zero-NEW citations (baseline
   `9da855206`; walker prunes xhard per `40f5fc509`; no `OPEN_WORK` regen).

## Status 2026-12-14 (a20n371 slice, base master `42fbcd6c5`) — reference half fresh-green; fleet verdict still pending, doc stays (partial)

No code change this slice; no gb30 build run (see below). Measurements
this slice, all on this tree at `42fbcd6c5`:

- Checkpoint `677172e68` and scan fix `b4c7e0669` (landed via
  `237042a19`) are both ancestors of HEAD (`git merge-base
  --is-ancestor` verified). Fixes 1–5 spot-checked in tree: sorted-at-end
  loop (`mojo/middle/types.py:3835`), membership test
  (`mojo/middle/itcursor.py:97`), `MojoSet *` rows
  (`mojo/middle/global_ctypes.py`). Fix 6 remains superseded by the
  `776a762fc` rewrite (`_known_name_sets()` tuple form).
- Reference halves FRESH PASS (each under `tools/memslot.py --gb 8`):
  `test_gir_selfhost_worklist_part1_part1.py` 4/4 OK;
  `test_gir_selfhost_worklist_part1_part2.py` PASS (no `mojo_set_sorted(`
  in reference containers/34 compile);
  `test_unknown_decl_check.py` ok. CPython `_known_name_sets()`: 10 sets,
  3704 names total, stdlib component 2077, contains print/list/len.
- Named test guard verified: `test_gir_selfhost_worklist_part1.py`
  without `SELFHOST_OUT` FAILs loudly naming the env var (by design);
  with a from-tree binary it is the acceptance test (below).
- Fleet verdict NOT available and NOT duplicated: the regression lane's
  confirmation build (branch tip `237042a19` plus an uncommitted
  `module_gen.py` change in its worktree) was still RUNNING when checked
  this slice (gb30 memcap wrapper + cc1 active, observed by `ps`). The
  regression doc's latest Status still reads fleet-confirmation-pending;
  sibling/CAS binaries are never proof, so no probe verdict is claimed.
- Residual suspect refined: `_known_name_sets` still does function-local
  `import module_loader` + `module_loader.STDLIB_PATH`
  (`unknown_decl_check.py:246,250`), the pattern `_compiler_runtime_names`
  warns against (`:227-229`). The previously suggested name-import fix is
  NOT safe to land blind: `module_loader.py:821-833` records that a
  function-scoped `from module_loader import STDLIB_PATH` inlined the
  whole compiler (123 MB C, 6.5 GB peak) into a `cas` compile; the leaf
  finder lives in `stdlib_path.py`. If the binary probe shows
  unknown-declaration for stdlib names, the candidate fix is
  `from stdlib_path import _find_stdlib_path` called in place — pending
  binary evidence that the read is actually broken on current master
  (built pre-rewrite binaries do not prove it).

### Exact remaining steps (unchanged bar)

1. When the regression lane reports fleet green on master (or its
   confirming commit lands): fleet-form gb30 build from THIS tree,
   absolute out-dir, no nested memcap; confirm `mojo_selfhost` exists.
2. Named test with `SELFHOST_OUT=<that dir>` under memslot gb8: bar is
   probe verdict `identical`, rc=0, no `mojo_set_sorted(` in `.ref`/`.ci`.
   Unknown-declaration for stdlib names → lldb at
   `unknown_decl_check.py:470` (`known_sets` components), then the
   `stdlib_path` leaf-import fix above + rebuild. `KeyError: 'full'`
   recurs → retest `itcursor.py:97`.
3. Stdlib gate for any closure touch (`python3 tools/suite.py stdlib`
   exit 0; skip-count and U-count must not increase vs master).
4. On (2) identical + (3) clean: FULL FIX — delete this doc in the fix
   commit, remove containers/34 references in the worklist umbrella doc,
   `--ratchet` to zero-NEW.
