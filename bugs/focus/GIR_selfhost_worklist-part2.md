SPLIT: GIR_selfhost_worklist-part2-part1, GIR_selfhost_worklist-part2-part2, GIR_selfhost_worklist-part2-part3, GIR_selfhost_worklist-part2-part4

# GIR self-host worklist part 2: funcs/28 "object is not subscriptable" in lower_call_args

Split from `GIR_selfhost_worklist` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`. The `arg_pairs: list` annotation already landed and did not clear it.

## Goal

Make `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` compile and run under the
self-hosted compiler with CPython's stdout and exit code, by fixing the one-pair path of
`lower_call_args` that the worklist names as the next suspect.

## Acceptance

- The self-hosted binary, run on `funcs/28_star_double_star_unpack.py`, exits 0 with CPython's output.
- The message `object is not subscriptable` no longer appears in the run.
- The doc records which value was being subscripted and why it was not a list (measured, not guessed).

## Done when

New test `test_gir_selfhost_worklist_part2.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`
against the binary built into `SELFHOST_OUT` and asserts verdict OK. It fails, and does not skip,
when `SELFHOST_OUT` is unset. Run under `tools/memcap.py --limit-gb 8`.

## Notes

- Start at `lower_call_args`, the one-pair path (a single `*args` or `**kwargs` argument pair).
  Print the type of the pair element when the subscript fails.
- Part 1 of this worklist does not cover this; part 7 covers the bare-statement keyword-packing
  case in `funcs/26`, which is a different site. Keep the fix scoped to `lower_call_args`.

## Status (2026-12-13): PARKED — cold-resume state

Parked by owner directive 2026-12-13; work resumes later from this section. Claim
`a20cf-gir-selfhost-worklist` (registered by the parent via `tools/control.py`, 24h; not
released by this worker). Worktree
`work/a20cf-gir-selfhost-worklist`, branch
`work/a20cf-gir-selfhost-worklist`, based on master `768a778d6` at spawn.

### Commits on this branch

- `8a6ae0370` — PARKED checkpoint (only code/test commit): fire.py async-runtime hoist;
  cpp_core `api` temp/flag fixes (3 sites, see below); new Done-when test
  `test_gir_selfhost_worklist_part2.py`; `test_suite.py` census entry for it (+1 GIR pin,
  comment count 37→38). The doc move to `bugs/xhard/` is the following commit (park commit,
  hash in that commit's message / `git log`).

### What landed in 8a6ae0370

- `fire.py` `build_executable`: the `fire_async_runtime.cpp` compile/link block hoisted out
  of `if cpp_code:` to after the sibling-object loop, condition
  `'fire_async_runtime.h' in c_code or 'fire_async_runtime.h' in cpp_code or sibling_cpp_objs`
  (union of the two sibling lanes' forms; sets `cxx_link=True`). Ports the sibling GIR
  lanes' measured fix for sibling CAS companions referencing `mojo_dyn_async_*` with no
  async header in the root C (undefined at link). Pre-existing blocker (1),
  `_SELFHOST_SIGS['jit_compile_and_execute']` arity 7, was already on master via
  `fd911352f` — verified present, not duplicated.
- `mojo/backend_gimple/cpp_core.py`: three `api` binding-shape fixes (below).
- `test_gir_selfhost_worklist_part2.py`: the doc's Done-when test, corrected to probe's
  real verdict (`identical`, not `OK`): reference half (`fire.py run` == CPython on
  funcs/28) + self-hosted half (`tools/selfhost_probe.py probe <SELFHOST_OUT> funcs/28`,
  asserts rc 0, `identical`, no `object is not subscriptable`); FAILS (not skips) when
  `SELFHOST_OUT` unset/no binary. Not registered in `tools/suite.py` (needs a built
  binary); census entry added in `test_suite.py`'s `UNREGISTERED` GIR block.

### Measured evidence (this round)

- Reference: `python3 fire.py run tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`
  == CPython (stdout+exit; test's reference half PASS, run under memslot gb4).
- Reference compiled: `fire.py build` (memslot gb8, peak 0.9 GB) + run == CPython exactly
  (`6 6 6 6 6 x: n:t a- <blank> 0 [1, 2, 3]`, diff MATCH).
- Self-host build from this tree (memslot gb30, absolute out
  `a20cf-selfhost`):
  FAILED at link (peak 12.7 GB). Root cause measured, not guessed:
  `mojo/backend_gimple/cpp_core.py` refuses to compile as an imported sibling —
  `'api': a name bound to a container or pointer value (MojoDict *) elsewhere in this
  function and also to a tagged generator word here ... refused` — so every
  `cpp_core` symbol is undefined at link. Direct light compiles
  (`gimple_codegen.compile_to_gimple(cpp_core.py, do_imports=False)`, 0.5 GB peak)
  with traceback frame inspection named the exact stores, in order:
  1. `_cpp_for_generator_delegate`: `api = _module_qualified_api` (~line 13891
     pre-edit numbering). Fixed by removing `_module_qualified_api = None` init
     (its only read is the `is not None` test after its sole assignment) so it is a
     tagged-next name and `api` becomes box-holding. VERIFIED: refusal moved past it.
  2. `_cpp_yield_from`: `api = _yf_module_api` (line 17455 pre-fix). Restructured with
     `_yf_has_module_api` bool flag + temp assigned only in-branch; three reads
     switched to the flag. NOT YET RECOMPILED (parked first) — unverified caveat.
  3. Also in the commit, unverified-as-culprit but pattern-consistent:
     `_cpp_tagged_next_api` binds `_cpp_resolve_generator_call_api` through
     `_resolved_api` temp; `_cpp_for_generator_delegate` binds
     `_cpp_nested_generator_api` through `_nested_api` temp (the `_ng_api`
     precedent in `_cpp_yield_from`). The direct compile got past
     `_cpp_tagged_next_api` (refusal was later), so that shape at least does not
     refuse first.
- Regression range for the cpp_core refusal: sibling lane a20cd's tree (`91ef64e26` +
  its fire.py async fix) built a binary successfully today; diff `91ef64e26..HEAD`
  over the classifier files is commit `35fa29817` "None beside an unproven binding is
  a box-holding word" (emit_infra/resolve_shared/infra_infer/gimple_codegen) plus an
  emit_stmts tuple-unpack mark. Suspected introducer, NOT proven by bisect.
- A sibling-built binary exists (`a20-a20-gir-selfhost-worklist-part2-part4-/build/selfhost-a20/mojo_selfhost`,
  2026-12-13 04:50) but its tree is 249 commits behind ours with `emit_calls.py`
  +532 lines different — NOT used as evidence for this tree.
- Sibling context: part2-part1's consumer fix is committed on
  `work/a20cc-gir-selfhost-worklist-` (`903067cce`, NOT on master); part9-part2
  recorded a separate HEAD binary crash (`use of unknown declaration`) on its branch.

### Remaining items, in order (exact next steps)

1. Re-run the light direct compile of cpp_core (0.5 GB; the last two runs were done
   bare and measured 0.5 GB peak — wrap in memslot gb8 if the machine allows):
   compile `mojo/backend_gimple/cpp_core.py` with `do_imports=False`; on refusal,
   print frame `emit_stmts.py:2412` locals (`node` vars give target/value/line) to
   name the next store and apply the temp/presence-flag pattern there. Candidate
   remaining `api` sites if it moves: `_cpp_async_for_stmt` subscript stores
   (`api = _cand`, `api = _src_map[...]`), `_cpp_receiver_ctype` /
   `_cpp_materialize_generator_handle_arg` single `.get` bindings.
2. Rebuild the self-host binary from this tree (memslot gb30, generous `--minutes`
   240 — the queue was ~3h FIFO this round; absolute output path, relative paths
   resolve inside the probe temp dir and lose the binary), then run the Done-when
   test: `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2.py` under
   memcap gb8.
3. If probe is DIFFERENT or the binary dies with `object is not subscriptable`:
   lldb breakpoint on `mojo_word_subscript`/`mojo_raise_type_error` running
   `<binary> --dump-full <funcs/28 copy>`; record the word, its runtime kind, and the
   element index (acceptance requires which value was subscripted and why it was
   not a list, measured). Fix scoped to `lower_call_args` / its consumer
   (`_expand_sole_spread_into_fixed_slots` pair reads `_kwp[0]/[1]`,
   `arg_pairs[_ai][0]/[1]` in `mojo/backend_gimple/emit_calls.py`).
4. Verification still owed (cpp_core/fire.py touched): `python3 tools/suite.py stdlib`
   in the worktree (exit 0; check skip/U counts do not increase), targeted tests
   (the new test with SELFHOST_OUT; sibling part2 tests
   `test_gir_selfhost_worklist_part2_part{1,2,3,4}*.py` reference halves), and —
   since cpp_core changed with no behaviour intent — byte-identical `.ci` for
   funcs/28 before/after the cpp_core edits on the reference compiler.
5. On full pass: delete this doc (from `bugs/hard/`), run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean (pre-existing
   violations naming the prelude-sort-resolved bug in emit_calls.py /
   test_linked_list_check_bounds.py were already present at park time — not this
   doc's), and drop/keep the `test_suite.py` census entry per landing convention.

### Blockers / caveats at park time

- The `_cpp_yield_from` flag restructure (commit 8a6ae0370) is NOT verified by any
  compile after the edit; cpp_core may refuse at a further store (step 1 above).
- No self-hosted binary from this tree exists (build failed at link, above);
  funcs/28 under the self-hosted binary is therefore still UNMEASURED, and the
  doc's core acceptance is unmet. The doc was moved to xhard, not deleted.
- Memslot queue contention this round was severe (~3h to admission for gb30;
  gb8 reproduction ~1.5h). Budget that on resume.
- Nothing was left uncommitted by the checkpoint except this doc move/commit.

## Status (2026-12-13, xhard-resume a20n72): step 1 cleared, root cause in tree, self-host probe build-wall-blocked

Branch `work/a20n72-gir-selfhost-worklist-part2`. Move commit `cbf56e94b`
(this doc `bugs/xhard/` -> `bugs/hard/`, alone). The parked checkpoint
`8a6ae0370` is an ancestor of master HEAD at spawn, so its fire.py async
hoist (fire.py:1530) and cpp_core temp fixes are already landed; nothing
from it was re-applied.

### Step 1 (unverified `_cpp_yield_from` / cpp_core refusal) — MEASURED CLEAR

- Light direct compile of `mojo/backend_gimple/cpp_core.py`
  (`compile_to_gimple(src, do_imports=False)`, under memcap gb8): **OK**,
  output len 14878633, sha256 `fa47965a0bab81ee...`, peak 0.6 GB. No
  refusal at `_cpp_yield_from`, `_cpp_async_for_stmt`,
  `_cpp_receiver_ctype`, or `_cpp_materialize_generator_handle_arg` — a
  whole-file compile exercises the classifier for every function, so the
  parked candidate list is covered, not just the first two sites.
- Same light compile of the consumer `mojo/backend_gimple/emit_calls.py`:
  **OK**, len 22727745, sha256 `3af515333afc5358...`, peak 0.6 GB.
- Same light compile of the root `fire.py` (the parked async-hoist file):
  **OK**, len 929628, sha256 `b5d657e95d54453a...`, peak 0.2 GB.
- Same light compile of `gimple_codegen.py`: **OK**, len 2733291,
  sha256 `4454783dd45e194c...`, peak 0.6 GB.
- Same light compile of `mojo/backend_gimple/emit_stmts.py` (the parked
  refusal-frame file): **OK**, len 10855422, sha256
  `d3a6dda36bf095f7...`, peak 0.5 GB. (Light compiles are a
  compile-stage proxy only; they do not prove the linked binary's
  runtime behaviour — that is the probe in step 2 below.)
- Upstream fix that supersedes the parked flag restructure:
  `972057a90` "cpp_core api locals typed" — `api` locals are always dicts
  (`{} = not found`, `_yf_module_api: dict = {}`, `_or_empty` resolve
  helpers). No code change was needed or made for step 1 in this slice.

### Acceptance item 3 — which value was subscripted, and why (measured in tree)

The absent `**` pair. In `_expand_sole_spread_into_fixed_slots`
(emit_calls.py:15479-15504) `_kwp` starts as untyped `None` (the word 0);
the compiled compiler's `_kwp is not None` read **true** for a call with
no `**` spread, and the guarded `_kwp[0]` subscripted that word — funcs/28
`add3(*args)` -> "object is not subscriptable" (`fca35dff23` "spread kwp
flag": `_has_kwp` presence flag). The twin site
`_bind_spread_vararg_call` (emit_calls.py:16831-16849) held the `**`
mapping the same way (`_kw_pair[0]` in `mojo_word_subscript`) and now
uses typed strings + `_has_kw` flag (`70e005550`). Both fixes predate the
park; the self-hosted verdict on them is the only unmeasured piece.

### Reference halves measured this slice

- Done-when test reference half: `test_gir_selfhost_worklist_part2.py`
  under memcap gb8 prints `PASS: reference path matches CPython` then the
  designed `FAIL: SELFHOST_OUT is unset ...` (child exit 1). Reference
  `fire.py run` == CPython on funcs/28, stdout + exit.
- Reference `--dump-full` on funcs/28 (memcap gb8, child exit 0): `.ci`
  is 57982 bytes, sha256 `b991807e391c7204c38785e50ce3497772d4e272ed43113b2d310f970b414cb0`,
  byte-identical across two runs (`cmp` clean). This is the baseline a
  future code fix must preserve byte-for-byte where it claims no
  behaviour change.
- Reference compiled-and-run (`fire.py build`, memcap gb8): build exit 0,
  peak 1.0 GB (1 stdlib module skipped: argparse), **but the built
  binary crashes before `main`** in the stdlib dylib initializer —
  `AttributeError: __dataclass_fields__` via `_colorize_Theme_no_colors`
  / `_colorize_Argparse_no_colors`, exit 1, no funcs/28 output. That is
  the a20n58 `_colorize` area landed after the parked round (which
  measured this same build+run == CPython on its older base), not a
  funcs/28 spread defect; it is recorded here only because it blocks
  compiled-run halves on this HEAD. The interpreter reference above and
  the `--dump-full` probe path are unaffected.
- `tools/dangling_doc_refs.py --ratchet` after the move + this Status:
  clean, zero-new (the parked step-5 sentence that named a deleted doc
  now names the prelude-sort-resolved bug instead).

### Self-host build — enqueued, NOT admitted (build wall)

- Enqueued under memslot gb30 (`--minutes 240`, label
  `a20n72-gir-part2-selfhost`, ticket #2870 at enqueue, 25 ahead) running
  `selfhost_probe.py build <absolute build/selfhost-a20n72>` (log:
  `build/selfhost-a20n72-build.log`, relative to the worktree).
  Admission is gated by the machine-wide system cap: system used read
  107-121 GB of the 120 GB cap while the head gb30 ticket (another lane,
  waiting ~3h) had not been admitted either. After 489s waited with no
  admission movement, the lane killed its own ticket's exact pid tree
  (SIGTERM, verified gone from `memslot.py status`) rather than leaving
  an orphan to spend a future gb30 slot in a dead worktree; re-enqueue
  with the step-1 command below. No sibling binary was used as evidence
  (different tree; the cas fingerprint also bakes in the
  build-source-dir, so a sibling binary is a different artifact).
- Funcs/28 under a binary built from THIS tree therefore remains
  UNMEASURED. This is a queue/system-cap stall, recorded honestly; it is
  not a probe failure.

### One named candidate for the probe round (NOT measured, NOT changed)

`_fwd_kw_pair` (emit_calls.py:17740, read at :17790) still uses the
`None` + `is not None` shape for the forwarded `**` dict in
`_lower_named_call`'s padding loop — the same pattern the two measured
sites above abandoned. funcs/28's callees (`add3`, `label`) have no
`**kwargs` slot, so this branch cannot be funcs/28's trigger; do not
change it on speculation. The probe round below must include a
`**kwargs`-callee-without-`**`-forward shape (e.g. `def g(a, **k)` called
as `g(*[1])` and `g(1)`) before touching it.

### Exact next steps (probe round, in order)

1. Re-enqueue the gb30 self-host build (the a20n72 ticket was killed at
   slice end, above; check `tools/memslot.py status` first anyway):
   `python3 tools/memslot.py --gb 30 --minutes 240 --label a20n72-gir-part2-selfhost -- python3 tools/memcap.py --limit-gb 30 --time-limit-min 240 -- python3 tools/selfhost_probe.py build <absolute>/build/selfhost-a20n72`
   (absolute out dir: relative paths resolve inside the probe temp dir).
2. Run the Done-when test: `SELFHOST_OUT=<absolute>/build/selfhost-a20n72 python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part2.py`
   PASS = reference half + probe `identical`, no `object is not
   subscriptable`. Also probe the `_fwd_kw_pair` shape above.
3. If DIFFERENT or the crash sentence appears: lldb breakpoint on
   `mojo_word_subscript` under `<binary> --dump-full <funcs/28 copy>`;
   record the word, runtime kind, and index; fix scoped to
   `lower_call_args` / `_expand_sole_spread_into_fixed_slots` /
   `_bind_spread_vararg_call` (flag pattern, as at :15484/:16836).
4. If a code fix lands: byte-identical reference `.ci` for funcs/28
   before/after (behaviour-preserving parts), `python3 tools/suite.py
   stdlib` exit 0 with skip/U counts not increased, sibling part2 tests'
   reference halves. No compiled-path code was touched in the a20n72
   slice, so stdlib was not owed by it.
5. On full PASS: delete this doc from `bugs/hard/` in the fix commit and
   run `python3 tools/dangling_doc_refs.py --ratchet` to zero-new.

## Status (2026-12-14, a20n402 reconciliation + umbrella probe): Done-when met on funcs/28; umbrella stays — owned leaves still open

Branch `work/a20n402-gir-selfhost-worklist-part2`, at master `b051cb759`
(`git rev-list --left-right --count HEAD...master` = 0/0 at spawn). This
doc now lives at `bugs/focus/GIR_selfhost_worklist-part2.md` (reorg
`1863d6031`, ancestor verified). Also verified ancestors of HEAD:
`3169f082c` (a20n320 self-host fleet build green confirmed, full close),
`8a6ae0370` (parked checkpoint), `972057a90`, `fca35dff23`, `70e005550`,
`b4c7e0669`, `fcd1628a9`, `f78847ec6`.

### Reconciliation against master (SPLIT children)

Deleted upstream and absent at HEAD: the part1-part1 child (deletion
commit `04df00d3a`), the part2-part1 child (`51a2237de`), the
part3-part1 child (`c3be49d21`), and the part1-part3, remaining
part3-part2..4, part4-part1-part3, part4-part2-part1 children (no file
at HEAD; parent SPLIT notes record the a20n223/a20n236/a20n222/a20n231
and `f78847ec6` closures). Still present at HEAD, binary half
unmeasured in their own lanes: part1-part2-part4, part2-part2-part2,
part4-part2-part2, part4-part3-part2, plus their SPLIT parents. Because
not all owned leaves are closed, this umbrella doc is NOT deleted this
round, even though its own Done-when is met (below).

### Measured this round (no production code touched)

- Reference half, fresh: `test_gir_selfhost_worklist_part2.py` under
  memcap gb8 prints `PASS: reference path matches CPython` (then the
  designed SELFHOST_OUT-unset FAIL, exit 1; peak 0.1 GB).
- Self-host build from THIS tree, fleet form (memslot gb30, 240 min,
  ticket #7949, no nested memcap) into `build/selfhost-a20n402` in this
  worktree: exit 0, peak 17.4 GB, `mojo_selfhost` produced.
- Done-when probe: same test with SELFHOST_OUT at that build: PASS —
  `28_star_double_star_unpack   rc=0    utf8-ok identical (0 diff
  lines)`, crash sentence absent, child exit 0. Acceptance item 3
  (which value, why) stands as recorded in the a20n72 Status above:
  the absent `**` pair (`fca35dff23`, `70e005550`).
- New neighbour measurement (candidate named in the a20n72 Status,
  NOT funcs/28): `def g(a, **k)` called as `g(*[1])` and `g(1)` probes
  `DIFFERENT` (51 diff lines by the probe's count, rc=0). First
  divergence is at the `g(*[1])` call: the reference binds a fresh
  dict for the `**k` slot, the binary binds a list-shaped temp there
  (the `_fwd_kw_pair` padding shape). Measured, not fixed here —
  the fix belongs to the part4 decline/padding lane; no production
  code was touched this round, so no stdlib/test_gimple gate is owed.

### Exact next steps

1. Leaf lanes run their binary halves on a fleet-green build (now
   confirmed on master by `3169f082c` and re-confirmed here); each
   closes by its own Done-when.
2. The `_fwd_kw_pair` neighbour above gets its fix in the part4 lane,
   with stdlib-syntax + test_gimple baseline owed by that change.
3. When every owned leaf is closed and deleted, delete this doc from
   `bugs/focus/` in that commit and run the dangling-refs ratchet to
   zero-new.
