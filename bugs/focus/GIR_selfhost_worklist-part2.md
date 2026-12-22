SPLIT: GIR_selfhost_worklist-part2-part4 (part1 closed a20n433 8bf0e85cf; part2 closed 2026-12-22, acceptance test PASS on the flipped tree; part3 closed a20n443 0fc68eebc)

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

## Status (2026-12-14, a20n429 reconciliation + probe round): two part1 compiler shapes fixed; sole remaining leaf is swarm-held (binary verdict measured identical)

Branch `work/a20n429-gir-selfhost-worklist-part2`, at master `f5a8d88e8`
(`git rev-list --left-right --count HEAD...master` = 0/0 at spawn).
Fix commit `2f08bbda1` on this branch. Ancestors verified
(`git merge-base --is-ancestor`): fleet green `3169f082c`, a20n410
closing commit `b98cd90e6` (land `6dd78406a`), a20n413 closing commit
`a1de23823` (land `a2ffca513`), a20n420 closing commit `db05136e3`
(land `22c438aab`, parent repair `f180d43b4`), a20n402 `8f72f9bd5`'s
base ancestors `8a6ae0370`, `972057a90`, `fca35dff23`, `70e005550`,
`b4c7e0669`, `fcd1628a9`, `f78847ec6`, `1863d6031`.

### Descendant census vs master (every leaf and SPLIT parent)

Closed leaves (doc absent at HEAD; deletion commit in parentheses):
part1-part1 (`04df00d3a`), part1-part3 (`32b3b9833`),
part1-part2-part1 (`c4a4be87b`), part1-part2-part2 (`88e94a165`),
part1-part2-part3 (`f3a3958c3`), part1-part2-part4 (`b98cd90e6`,
a20n410), part2-part2-part1 (`51a2237de`), part3-part1 (`c3be49d21`),
part3-part2 (`066b97719`), part3-part3 (`ba43dc910`), part3-part4
(`f8e074a43`), part4-part1-part1 (`91520fc68`),
part4-part1-part2 (`61818e598`), part4-part1-part3 (`58c41fc0e`),
part4-part1-part4 (`a1a86efc2`), part4-part1-part5 (`ab517ad58`),
part4-part2-part1 (`c9b2f2ded`), part4-part2-part2 (`db05136e3`,
a20n420), part4-part3-part1 (`f78847ec6`), part4-part3-part2
(`a1de23823`, a20n413). All twenty verified ancestors of HEAD.

SPLIT parents still present: this umbrella; part1; part1-part2;
part2-part2; part3; part4; part4-part1; part4-part2 (its SPLIT line
already records no open children); part4-part3 (same).

Sole remaining leaf: part2-part2-part2, still present and live-claimed
by branch `work/a20n194-gir-selfhost-worklist-part2-pa` (claim
`a20n194-gir-selfhost-worklist-part2-pa`). Not edited by this lane.

### Fix landed this round (`2f08bbda1`, part1 compiler half)

Fresh reference halves exposed two compiler-half failures in the
part1 Done-when test's family shapes (written-kwargs method spreads,
landed unexe-verified in an earlier round while the stdlib dylib was
red): `method_written_kwarg_duplicate_raises` compiled to `321`
where CPython raises TypeError, and `method_written_kwarg_tagged`
compiled its second line to `1|None|0` for CPython's `1|None|False`.
Both fixed at their measured loci, pins already in tree:

- Duplicate: the fixed-slot spread consumer now raises CPython's
  multiple-values TypeError when an in-range slot is also named in
  the `**` dict (mirrors the vararg binder's in-range arm; guarded
  off for binder-bound pairs and the callee's own `**kwargs` slot).
  Also fixes the free-function and method `**dict` duplicate forms
  (measured TypeError on all four variants after the fix).
- Tagged: the written-kwargs method shim now passes the kwarg
  expression map to the kwargs-dict packer, so a `False` written
  keyword stores through the node-decided dict store instead of
  `mojo_dict_set_int(0)`.

Verification: part1 test reference 6/6 and compiler 59/59 PASS (was
FAIL on exactly those two shapes); `test_gimple.py` 506 passed /
0 failed (baseline); `compile_stdlib.py` exit 0, 610 passed,
0 unexpected, peak 4.4 GB; part4 family compiler halves unchanged
(49/4/3/28 PASS).

### Reference halves and sole-build probes (all fresh, this round)

- Reference halves: umbrella PASS; part1-part2 static test PASS
  (3 tests); part2-part2 PASS on 3 shapes; held leaf's dump test
  PASS (2 shapes, 321/654); part3 reference PASS; part4 PASS
  (ref 6, compiler 49); part4-part1 PASS (4/4); part4-part2 PASS
  (3/3, plus its reference pin PASS 6 shapes); part4-part3 PASS
  (ref 6, compiler 28, plus its classification pin PASS:
  BINDER=9, DECLINE=17, NEITHER=2).
- Sole build, fleet form (memslot gb30, 240 min, no nested memcap)
  from this tree into `build/selfhost-a20n429`: exit 0, peak
  19.8 GB, binary produced. No sibling/CAS binary used.
- Probes `identical` (rc=0, 0 diff lines): umbrella funcs/28;
  part2-part2 (3 shapes); part3 (2 tests OK); part4 (6 shapes);
  part4-part1 (4 shapes); part4-part2 (3 shapes, plus the closed
  a20n420 leaf's self-host pin, 4 shapes); part4-part3 (28 shapes,
  plus the closed a20n413 leaf's pin half PASS); held leaf
  part2-part2-part2 (both shapes identical — its binary verdict is
  met; only the holder's doc deletion remains).
- Probes `DIFFERENT` at still-open SPLIT-parent loci (pins exist in
  the part1 test's self-hosted half; NOT fixed here — measured
  compiled-read divergences for their owning lanes):
  `method_var_spread` (11 diff lines: the three fixed-slot temp
  declarations carry the one-byte box sentinel type instead of
  `int64_t`, body otherwise identical — the method `_exp` list
  construction feeding the consumer's `_ptype`); and
  `method_vararg_spread` (57 diff lines: the binary takes the
  generic pack path instead of the vararg-binder slice path —
  candidate star-slot detection in the method spread dispatch
  reads differently compiled). Neighbour from the a20n402 Status
  (`g(a, **k)` called as `g(*[1])` and `g(1)`) still probes
  DIFFERENT (30 diff lines); the reference compiler itself binds
  the literal 0 for the `**k` slot on the literal-spread call
  (compiled run prints `k` as None), so that locus needs both its
  reference padding fix (spread calls skip the kwargs-slot pack)
  and its compiled-read fix in the part4 lane. A further unpinned
  neighbour measured this round: the free-function written-kwargs
  spread (`show3(*args, b=None, c=False)`) compiles to the
  container bound as parameter 0 — the method shim is the template
  for the part1 lane.

### Disposition

This umbrella doc is NOT deleted: the sole remaining leaf is the
swarm-held part2-part2-part2 above, whose binary verdict this round
measured `identical` on both shapes — an external block (its doc
deletion belongs to the claiming branch), not a code block. The
part1 parent's two probe DIFFERENTs and the part4 neighbour above
remain for their owning lanes' rounds.

### Exact next steps

1. Holder of part2-part2-part2: its Done-when dump test passes and
   both shapes probe `identical` on a from-tree binary (this round);
   delete its doc in the closing commit per its own lane.
2. Part1 lane: chain-probe the method `_exp` element reads (the
   sentinel-typed slot temps) and the candidate star-slot dispatch
   (`_expand_method_unknown_spread` in the method module), then the
   free-function written-kwargs shim; re-run the part1 test full
   (all halves) on a from-tree binary.
3. Part4 lane: the neighbour `_fwd`/padding locus above (reference
   literal-0 binding on spread calls to a `**kwargs` callee, plus
   the compiled path divergence), with stdlib-syntax +
   test_gimple baseline owed by that change.
4. When the held leaf and both parents above are closed, delete
   this doc in that commit and run the dangling-refs ratchet to
   zero-new.

## Status (2026-12-14, a20n437: held leaf closed on a from-tree binary)

The sole remaining leaf named above (the two `add3` list-literal spread
shapes) is deleted in closing commit `5415aa2cf` (lane
a20n437-gir-selfhost-worklist-part2-pa). Evidence on this tree (base
`bf0eb0c04`; fleet green `3169f082c` verified ancestor): sole from-tree
fleet-form build (`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`, no nested memcap, no
sibling/CAS binary) exit 0, peak 16.8 GB; direct probe of a trivial
control plus both shapes all rc=0, `identical` (0 diff lines). Fresh
reference half: `test_gir_selfhost_worklist_part2_part2_part2.py` PASS
(3-argument dump calls, `fire.py run` == CPython 321/654), rerun PASS
after the doc edits in the closing commit. No production code was
touched this round (the list-literal arm is not the crash site for
these shapes), so no stdlib/test_gimple run is owed; the pin test
stays. The immediate parent's SPLIT line is repaired to none-open and
the root worklist citation rewritten to name the shapes, all in the
closing commit; `dangling_doc_refs.py --ratchet` exit 0 zero-NEW.
This umbrella stays open: the part1 probe DIFFERENTs and the part4
neighbour recorded above remain for their owning lanes.

## Status (2026-12-14, a20n443: tuple-slot spread part closed on a from-tree binary)

The tuple-slot spread shapes — `add3(*(1, 2), 3)`, the in-function tuple
variable spread `t = (1, 2, 3); print(add3(*t))`, and the call-returned
tuple spread `add3(*pair(), 3)` with `pair() -> tuple[Int, Int]` — are
probe-identical on a binary built from this tree, so that part's doc is
deleted in closing commit `0fc68eebc` (lane
`a20n443-gir-selfhost-worklist-part2-pa`). Evidence on this tree (base
`908efc772`; fleet green `3169f082c` verified ancestor with
`git merge-base --is-ancestor`): sole from-tree fleet-form build
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`, no nested memcap, no
sibling/CAS binary) exit 0, peak 19.9 GB. Direct probe: a trivial
control, all three shapes, and `funcs/28_star_double_star_unpack` all
rc=0, `identical` (0 diff lines). Fresh reference half:
`test_reference_matches_cpython_on_each_shape` PASS, then the full
named test with `SELFHOST_OUT` at that build PASS (2 tests).
Call-shape reading measured on the binary's `.ci` (byte-identical to
the reference `.ref`): `MojoList * pair(void)`, the result read with
`mojo_list_get_int(_t1, ...)` — a plain list-pointer read, NOT the
boxed `int64_t` handle; the literal shape likewise reads
`mojo_list_get_int` off the `mojo_mark_as_tuple` list and the variable
shape reads `mojo_list_get_int(t, ...)`. No production code was touched
this round (the tuple-slot arm is not the crash site for these
shapes), so no stdlib/test_gimple run is owed; the pin test
`test_gir_selfhost_worklist_part2_part3.py` stays. The SPLIT line above
is repaired (part3 removed), the hard-index row is removed, the sibling
part1/part2/part4 citations and the `test_suite.py` tuple-spread
comment are rewritten to name the shapes, all in the closing commit;
`tools/dangling_doc_refs.py --ratchet` exit 0 zero-NEW. This umbrella
stays open: the part1 and part4 lanes recorded above remain.

## Status (2026-12-15, a20n453 census + reference round): descendant census vs HEAD `36559e0f4`; umbrella binary re-probe queued on a from-tree build

Branch `work/a20n453-gir-selfhost-worklist-part2`, at master `36559e0f4`
(a20n444 part9 DONE). No production code touched this round.

### Census (verified `git merge-base --is-ancestor` vs HEAD + `ls bugs/focus`)

| stem | at HEAD | closing/evidence commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | present | sub-closures `1704e2ec3`, `b98cd90e6` (yes/yes); its SPLIT-named part1-part1/part1-part3 absent at HEAD | a20n433-owned per spawn; not edited here |
| part2-part2 | present | interim `31e24792d` (yes); children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open | a20n449-owned; its own 3-shape binary half still owed there |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4 | present | SPLIT records part1/part2 closures below | parent; stays until part4-part3 closes |
| part2-part4-part1 | absent | `ccde47e27`, land `1bb257593` (yes) | FULL-closed a20n439 (four `**dict` shapes) |
| part2-part4-part2 | absent | `51467edc4`, land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open; 28/28 identical measured in a20n413 round (above) | a20n448-owned; its own deletion still owed there |

Fleet-green `3169f082c` verified ancestor. All seven spawn-named
stems accounted for; `ls bugs/focus` shows exactly part1, part2,
part4, part4-part3 and this umbrella among part2* docs.

### Reference half (fresh, this tree)

`test_gir_selfhost_worklist_part2.py` under memcap gb8: `PASS:
reference path matches CPython (stdout and exit code)`, then the
designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). This
python-interpreter reference half needs no binary.

### Umbrella Done-when disposition

The doc's own Done-when (funcs/28 probe `identical`, crash sentence
absent) was met with from-tree binaries in the a20n402, a20n429 and
a20n443 rounds above; acceptance item 3 (absent `**` pair, word 0,
`_has_kwp` flag `fca35dff23` / typed `_has_kw` `70e005550`) stands as
recorded there. A fresh identical verdict on THIS tree (HEAD
`36559e0f4`) is still owed before any deletion claim here and is
queued as the single fleet-form build next (gb30 queue was saturated
at census: 90/96 GB reserved, a20n452-build ahead; hence reference
half landed first, this commit).

Full close of THIS umbrella additionally requires every SPLIT child
closed and deleted — part1, part2 and part4/part4-part3 above are
still present and sibling-owned (a20n433/a20n449/a20n448), precisely
the external block recorded in the a20n402/a20n429/a20n443 rounds.
Descendant closures above count only for their own leaves, not as
this umbrella's binary evidence.

### Exact next steps

1. Single from-tree fleet build (no nested memcap, no sibling/CAS
   binary): `tools/memslot.py --gb 30 --minutes 240 --label
   a20n453-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n453`, then
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS (reference +
   probe `identical`, rc=0, no `object is not subscriptable`).
2. On that binary, re-probe the a20n429 DIFFERENT neighbours for the
   owning lanes' census (part1 `method_var_spread` /
   `method_vararg_spread`; part4 `g(a, **k)` via `g(*[1])`): record
   verdicts here; fixes belong to a20n433/a20n448, not this lane.
3. When part1, part2 and part4 (incl. part4-part3) are each closed
   and deleted by their lanes, delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n453): sole from-tree build attempted — link-blocked by the external ec65 registration regression (a20n446-owned); no binary verdict claimed

Sole build, fleet form (`tools/memslot.py --gb 30 --minutes 240
--label a20n453-p2-build -- python3 tools/selfhost_probe.py build
<abs>/build/selfhost-a20n453`, no nested memcap, no sibling/CAS
binary as proof, no `--no-cache`): admitted after the FIFO wait
(system used 82.8/120 GB at go), **exit 1 at link, peak 19.2 GB, no
`mojo_selfhost` produced** (out dir empty; log
`build/selfhost-a20n453-build.log` in this worktree). Undefined
symbols are the dispatch/prelude registration family verbatim:
`__mojo_dispatch_asdict/fields/getattr/is_dataclass/repr_owned/
setattr/shallow_copy`, `__mojo_generic_elem_repr`,
`__mojo_repr_dict/list/set`, and ~55 `__mojo_elem_repr_<Node>`
symbols (AssignStmt, CallExpr, FunctionDef, GimpleGen, ...).
No cas.py bug is proven or claimed here (the build reached the real
link stage; a cas fix requires proof + pin per lane rules, neither
attempted — sibling a20n449's investigation, recorded in its own
doc, likewise found no cas bug proven).

Discriminated as the same external block, not this locus:

- `ec65f01d9c` (merge introducing the regression) and `788a8e2d0`
  (which already names this symptom as a20n446-scope fallout) are
  both verified ancestors of this base `36559e0f4`. The ec65 diff
  against `b051cb759` is dominated by `module_gen.py` (1647 lines
  changed — the prelude/registration emission that defines those
  dispatch symbols).
- Corroborated on clean same-era trees by sibling lanes: a20n448
  (part4-part3 final, peak 16.4 GB) and a20n449 (part2-part2, peak
  16.9 GB) failed at link with the identical family, and a20n452
  (part4 umbrella, 2026-12-15) was still link-red on it.
- a20n446's fix commits (`b563ef100`, `b1931a1a9`) are NOT ancestors
  of this base (verified) — they sit on that lane's branch.
- `test_gimple.py` baseline on this era is 499 passed / 19 failed
  (the ec65 regression, a20n446-owned, per spawn context); not
  re-run here — this round changed no production code (doc-only
  commits), so no delta is owed or claimed.

Therefore funcs/28 under a binary built from THIS tree remains
unmeasured this round (the a20n402/a20n429/a20n443 identical
verdicts stand for their bases only), the step-2 neighbour probes
above were not run (no binary exists to probe with), and this doc
is NOT deleted: both the ec65 external block and the still-present
sibling SPLIT children (part1/part2/part4-part3, above) remain.

Exact closing sequence once a20n446's ec65 fix lands on master
(re-check its ancestry against the then-base first):

1. Sole gb30 fleet-form build as above; binary must appear as
   `<abs-dir>/mojo_selfhost`. Same link family ⇒ fix not landed —
   stop there.
2. `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
3. Re-probe the step-2 neighbours (part1 method spreads, part4
   `g(a, **k)` shape) on that binary for their owning lanes.
4. When part1/part2/part4 docs are also closed and deleted by their
   lanes, delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n433): part1 parent closed — both probe DIFFERENTs fixed on a from-tree binary; three unpinned neighbours recorded here

Fix commits `cc5128556` and `80affbe4d` (branch
`work/a20n433-gir-selfhost-worklist-part2-pa`). The part1 parent doc is
deleted in the closing commit for this round (its SPLIT entry above is
removed); step 2's chain-probe items are done, its shim item is recorded
below as a remainder.

- `method_var_spread` (`identical`, was 11 diff lines): `_exp` in
  `_expand_method_unknown_spread` appended the boxed `mojo_word_subscript`
  result, storing box pointers as type strings; the consumer unboxed once
  and declared the three slot temps with the box-sentinel type. A
  `str`-typed local for the element read (and `full_param_list: list`)
  makes the compiled read unbox to the string value (`cc5128556`).
- `method_vararg_spread` (`identical`, was 57 diff lines): traced on an
  instrumented from-tree binary — dispatch found the star slot and aligned
  names, but `ptypes_override=_exp` arrived as `None` inside
  `_bind_spread_vararg_call` (keyword binding at the sibling-module call
  site did not carry it compiled), so the binder fell back to the
  free-function layout lookup, missed for the method, and declined to the
  generic pack. Passed positionally (`80affbe4d`); `cc5128556` also splices
  `'*'` at the fallback star index when candidate names arrive unspliced.
- Verification: part1 Done-when test full PASS on the from-tree binary
  (reference 6/6, compiler 59/59, self-hosted 6/6 `identical` rc=0);
  reference `.ci` byte-identical before/after for both probe programs;
  `test_gimple.py` 506/0; `tools/suite.py stdlib` PASS (`stdlib-syntax`
  peak 4.4 GB, `stdlib-dylib` DISABLED by its doc switch). Discriminating
  shapes measured on the pre-fix binary: free-function vararg spreads
  `identical`, instance/static vararg spreads DIFFERENT — the method
  candidate chain was the locus, as diagnosed.

Remainders recorded here (measured BAD on the reference compiler this
round; unpinned, no probe shape in the part1 test):

1. Free-function written-kwargs spread: `show3(*args, b=None, c=False)`
   compiles to `[1]|None|0` for CPython's `1|None|False` (container bound
   as parameter 0). Locus: `_expand_sole_spread_into_fixed_slots` declines
   on `node.kwargs`; `_lower_named_call` has already lowered the written
   kwargs into `kwarg_dict` by the consumer call, so a shim must pack from
   that dict (or run before it), mirroring the method shim in emit_methods
   including its leftover-keyword arm for fixed callees.
2. `print(*args)` with an unknown-arity list variable prints the list
   (`[1, 2, 3]` for `1 2 3`). Locus: `_gen_print`'s compile-time parts list
   (emit_infra) needs a runtime-loop arm for unknown containers.
3. `len(*"ab")` answers `2` where CPython raises TypeError. Locus:
   `_lower_builtin_len`'s unknown-container arm declines non-list types.

Generator-method spreads measured MATCH this round (no longer a
remainder). The `_fwd` neighbour above remains the part4 lane's.

## Status (2026-12-15, a20n473 census vs HEAD `63123f506`): descendant census fresh; umbrella deletion still blocked on three present SPLIT children

Branch `work/a20n473-gir-selfhost-worklist-part2`, at master
`63123f506` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + `git merge-base --is-ancestor`)

| stem | at HEAD | closing commit (ancestor of HEAD?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes); subs `c4a4be87b`, `88e94a165`, `f3a3958c3`, `b98cd90e6`, `1704e2ec3` (all yes); fix `cc5128556`/`80affbe4d` (yes/yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 (four `**dict` shapes) |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes); sub `db05136e3` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open; sub part2-part2 absent | sibling lane a20n469 retrying (branch `work/a20n469-gir-selfhost-worklist-part2-pa` exists, 0 commits ahead of HEAD); its own deletion/binary half owed there |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open; sub part3-part2 absent | sibling lane a20n472 retrying (branch `work/a20n472-gir-selfhost-worklist-part2-pa` exists, 0 commits ahead); its own deletion owed there |
| part2-part4 | present | SPLIT line records part1 `ccde47e27` + part2 `51467edc4` closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
Fleet-green `3169f082c` verified ancestor. All spawn-named stems
accounted for; the a20n453 census table is superseded by this one
(part1, absent at a20n453 only as a future closure, is now
FULL-closed a20n433 per the Status above).

### Reference half (fresh, this tree)

`test_gir_selfhost_worklist_part2.py` under memcap gb8: `PASS:
reference path matches CPython (stdout and exit code)`, then the
designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB).

### Known wall check (a20n470 registration-ctor lane)

Branch `work/a20n470-gir-selfhost-compiled-output-d` exists with 0
commits ahead of HEAD, so no a20n470 ctor fix is on this base. The
a20n460 locus-C commit `5d2dab269` and the a20n446 commits
`b563ef100`/`b1931a1a9`/`dab15d191` ARE ancestors, and the landed
a20n460/a20n464 statuses (`c26b48cdf`, `4c96934fb`, lands
`63123f506`/`6064a12dc`) record gb30 builds linking green while
probes still DIFFER on the registration-ctor (`_ctor_no_mangle`)
family. A DIFFERENT on that family in the probe below is therefore
an expected external locus (a20n470-owned), recorded verbatim, not
a funcs/28 verdict against this doc.

### Exact next steps

1. Sole from-tree fleet build (next commit's measurement):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n473-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n473` (no nested memcap, no
   sibling/CAS binary, no `--no-cache`).
2. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` — PASS =
   reference + probe `identical` rc=0, crash sentence absent.
3. When part2 (a20n469) and part4/part4-part3 (a20n472) are each
   closed and deleted by their lanes, delete this doc in that
   commit and run `python3 tools/dangling_doc_refs.py --ratchet`
   to zero-NEW.

### Addendum (2026-12-15, a20n473): sole gb30 build red at C-compile (myinterpreter sibling); no binary, probe not run

Sole build, fleet form (`tools/memslot.py --gb 30 --minutes 240
--label a20n473-p2-build -- python3 tools/selfhost_probe.py build
<abs>/build/selfhost-a20n473`, no nested memcap, no sibling/CAS
binary as proof, no `--no-cache`): admitted after 1 ahead in line
(log head: 80.0 of 96.0 GB in use), **exit 1 at C-compile, peak
17.6 GB, no `mojo_selfhost` produced** (out dir empty; log
`build/selfhost-a20n473-build.log`, 608721 lines, in this
worktree). The only real gcc `error:` lines in the log (7,
excluding source-text quotations) are verbatim of one family:

    myinterpreter.py:4706:58: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
    myinterpreter.py:4752:65: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
    myinterpreter.py:4775:61: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
    myinterpreter.py:6061:61: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]

(4706 and 4775 each appear at two columns.) The source call sites
are `self.interpreter._is_instance(f, 'VarDecl')`-shaped reads in
`myinterpreter.py`. The root `fire.ci` TU shows warnings only, and
no link-stage output appears: link and probe were never reached,
so the expected a20n470 registration-ctor wall was neither
confirmed nor cleared this round (its branch is still 0 commits
ahead of HEAD, above). No cas.py bug is proven or claimed (the
build reached the real gcc compile of the sibling TU; no
`--no-cache` used). Attribution was not bisected this round; a
sibling lane (a20n463) had already recorded a HEAD-era gb30
C-compile red of a different family (415 conflicting-types
errors, identical on its parent), so base build health was
already known-red — this int-conversion family is recorded
verbatim for its owning lane, not claimed as the same defect.

Umbrella Done-when test with `SELFHOST_OUT` at the empty out dir:
reference `PASS`, then the designed no-binary FAIL (child exit 1,
peak 0.0 GB). funcs/28 under a binary built from THIS tree
therefore remains UNMEASURED this round (the a20n402/a20n429/
a20n443 `identical` verdicts stand for their bases only). This
doc is NOT deleted: no binary verdict on this tree, and
part2/part4/part4-part3 remain present and sibling-owned (census
above). No production code was touched, so no stdlib/test_gimple
delta is owed or claimed.

Exact closing sequence once the myinterpreter-sibling C-compile
red lands (re-check ancestry against the then-base first):

1. Sole gb30 fleet-form build as above; binary must appear as
   `<abs-dir>/mojo_selfhost`. Same int-conversion family ⇒ fix
   not landed — stop there.
2. If it links but the probe is `DIFFERENT` on the
   registration-ctor family, that is the a20n470 locus — record
   verbatim; do not re-attribute to funcs/28.
3. `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. When part2/part4 (incl. part4-part3) docs are also closed and
   deleted by their lanes, delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n499 census vs HEAD `b44d5772e`): fresh census; `_fwg_children` wall ancestor-verified; umbrella binary re-probe next (sole gb30)

Branch `work/a20n499-gir-selfhost-worklist-part2`, at master
`b44d5772e` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, per spawn)

- `_fwg_children` fix: lane a20n493 code commit `1bc63a1c6`
  ("register from-import submodule aliases in the import pre-scan")
  IS an ancestor of HEAD (verified `git merge-base --is-ancestor`),
  landed via `2e0a3be96` ("land: a20n493 `_fwg_children`
  pre-bind+prescan fix interim (lane continues, rebuild pending)"),
  also verified ancestor. So the `_fwg_children` wall is expected
  cleared on this base — by source ancestry, not yet by a
  fixed-rebuild binary verdict here.
- `gen_module` int-len shape (`TypeError: object of type 'int' has
  no len()` in `GimpleGen_gen_module`, measured in a20n488 on
  part2-part2 and in a20n489's corpus 12x): disposition PENDING
  n493's fixed rebuild. Branch tip check: `work/a20n493-gir-selfhost-compiled-output-d`
  tip is `1bc63a1c6` itself; `git rev-list --left-right --count
  HEAD...work/a20n493-gir-selfhost-compiled-output-d` = 73/0, i.e.
  ZERO follow-on commits on that branch beyond the landed fix
  (no int-len locus commit exists there yet). At census,
  `tools/memslot.py status` shows that lane's own fixed rebuild
  in flight (`HOLD 30.0 GB pid 14262 job a20n493-build-fixed`,
  ~2600s elapsed; not this lane's process, not touched). Whether
  int-len is a separate locus or downstream of `_fwg_children`
  remains unattributed per a20n493's census — the sole build
  below is the discriminator for this tree.
- Prior walls `126e6bd29`/`ac0b60267` (a20n470 `_is_instance`/ctor)
  and fleet-green `3169f082c` all verified ancestors of HEAD.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes); subs `c4a4be87b`, `88e94a165`, `f3a3958c3`, `b98cd90e6`, `1704e2ec3` (all yes at a20n473); parent fixes `cc5128556`/`80affbe4d` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open | present-blocked-n493-family: its a20n488 Status records the `gen_module` int-len crash blocking its binary half; deletion owed by its own lane once that locus dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open | present-blocked; deletion owed by its own lane |
| part2-part4 | present | SPLIT line records part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for; the a20n473 census is
superseded by this one (same present/absent picture, refreshed
against `b44d5772e`).

### Reference half (fresh, this tree)

`test_gir_selfhost_worklist_part2.py` under memslot gb8 + memcap
gb8: `PASS: reference path matches CPython (stdout and exit code)`,
then the designed SELFHOST_OUT-unset FAIL (child exit 1, peak
0.1 GB). No production code touched, so no stdlib/test_gimple
delta is owed.

### Exact next steps

1. Sole from-tree fleet build (next commit's measurement):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n499-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n499` (no nested memcap, no
   sibling/CAS binary, no `--no-cache`).
2. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` — PASS =
   reference + probe `identical` rc=0, crash sentence absent.
   If the binary dies with the `gen_module` int-len signature,
   record verbatim as the pending-n493 locus above (not a
   funcs/28 verdict); if `_fwg_children` recurs, the ancestry
   claim above is refuted by measurement — record that too.
3. Umbrella deletion ONLY when part2-part2 and part2-part4
   (incl. part4-part3) are also closed and deleted by their
   lanes AND step 2 passes on this tree; then delete this doc
   in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
   Otherwise this doc stays with a dated partial Status.

### Addendum (2026-12-15, a20n499): sole gb30 build red at C-compile (emit_loops int-conversion, 13 sites); no binary, probe not run

Sole build, fleet form (`tools/memslot.py --gb 30 --minutes 240
--label a20n499-p2-build -- python3 tools/selfhost_probe.py build
<abs>/build/selfhost-a20n499`, no nested memcap, no sibling/CAS
binary as proof, no `--no-cache`): admitted after a short FIFO
wait (70.0 of 96.0 GB in use at enqueue), **exit 1 at C-compile,
peak 18.1 GB, no `mojo_selfhost` produced** (out dir empty; log
`build/selfhost-a20n499-build.log`, 624691 lines, in this
worktree). The only real gcc `error:` lines in the log (13,
excluding source-text quotations) are one family, all in
`mojo/backend_gimple/emit_loops.py`:

    emit_loops.py:891:9: error: assignment to 'char *' from 'int64_t' {aka 'long long int'} makes pointer from integer without a cast [-Wint-conversion]
    emit_loops.py:1385:9: ... same ...
    emit_loops.py:1420:9, 1639:10, 1643:10, 1647:10, 1718:10,
    1841:10, 1890:10, 1918:10, 1926:10, 1973:10, 5348:9

No `_is_instance` real errors appear (the a20n473
myinterpreter-sibling family is absent at this HEAD), and no
link stage was reached: link and probe were never reached, so
the binary walls above (`_fwg_children` cleared-by-ancestry;
`gen_module` int-len pending n493's fixed rebuild) remain
UNMEASURED by this build either way — a C-compile red upstream
of both. No cas.py bug is proven or claimed (the build reached
the real gcc compile of the sibling TU; no `--no-cache` used).
Attribution/bisect of the emit_loops family was not attempted
this round (outside this stem); recorded verbatim for its
owning lane.

Umbrella Done-when test with `SELFHOST_OUT` at the empty out
dir: reference `PASS`, then the designed no-binary FAIL (child
exit 1, peak 0.0 GB). funcs/28 under a binary built from THIS
tree therefore remains UNMEASURED this round (the
a20n402/a20n429/a20n443 `identical` verdicts stand for their
bases only). This doc is NOT deleted: no binary verdict on
this tree, and part2-part2/part4-part3 remain present and
blocked (census above). No production code was touched, so no
stdlib/test_gimple delta is owed or claimed.

Exact closing sequence once the emit_loops C-compile red has
landed (re-check ancestry against the then-base first):

1. Sole gb30 fleet-form build as above; binary must appear as
   `<abs-dir>/mojo_selfhost`. Same int-conversion family ⇒
   fix not landed — stop there.
2. Ladder sanity on the binary (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ the ancestry claim above
   is refuted by measurement; `gen_module` int-len `TypeError`
   ⇒ the pending-n493 locus, record verbatim, not a funcs/28
   verdict.
3. `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when part2-part2 and part4
   (incl. part4-part3) are also closed and deleted by their
   lanes; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n513 census vs HEAD `8aba0c696`): walls re-checked on master — emit_loops x13 STANDS, int-len fixed4 verdict still LIVE in sibling cc1; _mojo_dup CLEARED, _fwg_children landed; no gb30 burned

Branch `work/a20n513-gir-selfhost-worklist-part2`, at master
`8aba0c696` (`git rev-list --left-right --count HEAD...master` =
0/0 at census and again at the pre-build re-check; `HEAD` ==
`master` sha both times). No production code touched this round.

### Binary-wall ancestry (checked FIRST, and re-checked before build)

- emit_loops x13 C-compile wall — **STANDS**. The a20n499 build
  was red on 13 int-conversion sites in
  `mojo/backend_gimple/emit_loops.py` (:891, :1385, :1420, :1639,
  :1643, :1647, :1718, :1841, :1890, :1918, :1926, :1973, :5348).
  `git log b44d5772e..HEAD -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits), at census and at re-check. Branch
  `work/a20n493-gir-selfhost-compiled-output-d` tip is exactly
  `85bff83a3` (`git rev-list --count
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 140/0), so no follow-on emit_loops fix
  exists on that branch either. `85bff83a3` itself IS an ancestor
  of HEAD (landed), but it does not touch the emit_loops family.
- `gen_module` int-len shape — **fixed4 verdict PENDING, sibling
  build LIVE (read-only identification only)**. At census and
  re-check, `ps` shows that lane's own fixed4 build alive:
  bash pid 35565 -> memslot pid 35578 (`HOLD 30.0 GB ... job
  48282 a20n493-build-fixed4`, 2268s then 2348s) -> memcap pid
  48282 -> probe pid 48284 -> gcc pid 69376 -> `cc1` pid 69377
  compiling `fire.ci` (elapsed 12:51 then 14:13, ~10 GB RSS).
  Its build log (read-only) holds only the memslot/memcap
  admission lines and its out dir is empty: no binary, no
  verdict. This lane did not touch, wait on, or signal any of
  those pids, and claims no fixed4 verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD; locus4 `85bff83a3` also verified ancestor.
  Fleet-green `3169f082c` also verified ancestor. These ancestry
  facts do NOT clear the emit_loops C-compile wall above, which
  is upstream of any binary these fixes would run in.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT line records part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for; the a20n499 census is
superseded by this one (same present/absent picture, refreshed
against `8aba0c696`).

### Reference half (fresh, this tree)

`test_gir_selfhost_worklist_part2.py` under memslot gb8 + memcap
gb8 (label `a20n513-p2-ref`): `PASS: reference path matches
CPython (stdout and exit code)`, then the designed
SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB). No binary
was claimed or probed. No production code touched, so no
stdlib/test_gimple delta is owed.

### Disposition — NO gb30 burned this round

Walls re-checked immediately before the build decision (HEAD ==
master `8aba0c696` unchanged, emit_loops commit count since
`b44d5772e` still 0, n493 tip still exactly `85bff83a3`, sibling
fixed4 cc1 still live with unchanged log): the emit_loops wall
STANDS and the int-len fixed4 verdict is still owed by the live
sibling build, so per spawn this lane burned NO gb30 build. A
gb30 build on this base would re-measure the a20n499
C-compile red, not a funcs/28 verdict. This doc is NOT deleted:
no binary verdict on this tree, and part2-part2 / part4-part3 /
part4 remain present and sibling-owned (census above).

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   the n493 lane has recorded its fixed4 verdict (its build no
   longer live on cc1). Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n513-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n513`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Ladder sanity on the binary (`print(1)` `--dump-full`
   rc=0): `_fwg_children` AttributeError ⇒ the ancestry claim
   above is refuted by measurement; `gen_module` int-len
   `TypeError` ⇒ the pending-n493 locus, record verbatim, not
   a funcs/28 verdict.
4. `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
5. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 4 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n518 census vs HEAD `29736992a`): walls ancestry-checked FIRST and stand; census refreshed, committed first

Branch `work/a20n518-gir-selfhost-worklist-part2`, at master
`29736992a` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master)

- emit_loops x13 C-compile wall — **STANDS**. `git log
  b44d5772e..HEAD -- mojo/backend_gimple/emit_loops.py` is EMPTY
  (0 commits; `git rev-list --count b44d5772e..HEAD --
  mojo/backend_gimple/emit_loops.py` = 0). Branch
  `work/a20n493-gir-selfhost-compiled-output-d` tip is exactly
  `85bff83a3` (`git rev-list --count
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 151/0), so no follow-on emit_loops fix
  exists on that branch either. `85bff83a3` itself IS an ancestor
  of HEAD (landed), but it does not touch the emit_loops family.
- `gen_module` int-len shape — **fixed4 verdict PENDING, sibling
  build LIVE (read-only identification only)**. At census, `ps`
  shows that lane's own fixed4 build alive: bash pid 35565 ->
  memslot pid 35578 (`HOLD 30.0 GB pid 35578 job 48282
  a20n493-build-fixed4`, 2987s in `memslot.py status`) ->
  memcap pid 48282 -> probe pid 48284 -> gcc pid 69376 ->
  `cc1` pid 69377 compiling `fire.ci` (elapsed 24:56, 99.4% CPU,
  ~10 GB RSS). Its build log (read-only, 218 bytes) holds only
  the memslot/memcap admission lines and its out dir
  `build/selfhost-a20n493-fixed4/` is empty: no binary, no
  verdict. This lane did not touch, wait on, or signal any of
  those pids, and claims no fixed4 verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD; locus4 `85bff83a3` also verified ancestor
  (land `2e0a3be96` also ancestor). Fleet-green `3169f082c`
  also verified ancestor. These ancestry facts do NOT clear
  the emit_loops C-compile wall above, which is upstream of
  any binary these fixes would run in.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT line records part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for; the a20n513 census is
superseded by this one (same present/absent picture, refreshed
against `29736992a`).

### Addendum (2026-12-15, a20n518): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n518-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `9fa052fcb`, 1 ahead of master `29736992a` by this
  doc's census commit; emit_loops commit count since
  `b44d5772e` still 0; n493 tip still exactly `85bff83a3`, 0
  beyond; `_mojo_dup` `f08fd5e7d` and `_fwg_children`
  `1bc63a1c6`/`85bff83a3` still ancestors): the sibling fixed4
  cc1 is still live read-only (`cc1` pid 69377 elapsed 26:40,
  was 24:56 at census, 99.9% CPU, RSS 10420304 KB; chain
  35565 -> 35578 memslot `HOLD 30.0 GB ... job 48282
  a20n493-build-fixed4` (3095s) -> 48282 -> 48284 -> 69376 ->
  69377 compiling `fire.ci`; out dir still empty, build log
  still only the 2 admission lines). This lane did not touch,
  wait on, or signal any of those pids. The emit_loops wall
  STANDS and the int-len fixed4 verdict is still owed by the
  live sibling build, so per spawn this lane burned NO gb30
  build and used no `--no-cache`. A gb30 build on this base
  would re-measure the a20n499/a20n513 C-compile red, not a
  funcs/28 verdict. This doc is NOT deleted: no binary verdict
  on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   the n493 lane has recorded its fixed4 verdict (its build no
   longer live on cc1). Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n518-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n518`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n524 census vs HEAD `e61280151`): walls ancestry-checked FIRST and stand; census refreshed, committed first

Branch `work/a20n524-gir-selfhost-worklist-part2`, at master
`e61280151` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 99 commits total in
  that range). Branch
  `work/a20n493-gir-selfhost-compiled-output-d` tip is exactly
  `85bff83a3` (`git rev-list --count
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 169/0; `master..` that branch = 0), so
  no follow-on emit_loops fix exists on that branch either.
  `85bff83a3` itself IS an ancestor of HEAD (landed), but it does
  not touch the emit_loops family.
- `gen_module` int-len shape — **fixed4 build rc0-linked
  sibling-measured, corpus verdict still owed; no recount/verdict
  commits on the n493 branch (read-only git only)**. The
  sibling-measured rc0 is recorded in git history at
  `f4ada0dac` ("land: a20n519 stage2 Status (partial; pin 20/20,
  fixed4 rc0 sibling-measured)") and its lane commit `0f8a4e960`
  ("fixed4 sibling build rc0 read-only probe still live/owed").
  Beyond `85bff83a3` that branch has 0 commits, and
  `git log --grep=fixed4/recount/verdict/int-len` on it names no
  recount or corpus-verdict Status beyond the locus commits
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`):
  the corpus probe verdict remains owed by the owner lane.
  This lane used read-only git reads only for this wall — it did
  not touch, wait on, or signal any sibling tree or process, and
  claims no fixed4 corpus verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD; locus4 `85bff83a3` also verified ancestor.
  Fleet-green `3169f082c` also verified ancestor. These ancestry
  facts do NOT clear the emit_loops C-compile wall above, which
  is upstream of any binary these fixes would run in.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n518 census is superseded by this one (same
present/absent picture, refreshed against `e61280151`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e`; int-len fixed4 corpus
verdict still owed with no recount/verdict commits on the n493
branch), so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh reference
half and that re-check follow in the addendum to this Status.

### Addendum (2026-12-15, a20n524): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n524-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB; outer
  memcap peak 0.2 GB). No binary was claimed or probed. No
  production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `c017fd2db`, 1 ahead of master `e61280151` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master; n493 tip still
  exactly `85bff83a3`, 0 beyond it and 0 branch-only vs master;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children`
  `1bc63a1c6`/`85bff83a3` still ancestors of master): the
  emit_loops wall STANDS and the int-len fixed4 corpus verdict is
  still owed (build rc0-linked sibling-measured in a20n519, but
  no recount/verdict commits on the n493 branch — read-only git
  checks only; this lane did not touch any sibling tree or
  process). Per spawn this lane burned NO gb30 build and used no
  `--no-cache`. A gb30 build on this base would re-measure the
  a20n499/a20n513 C-compile red, not a funcs/28 verdict. This doc
  is NOT deleted: no binary verdict on this tree, and
  part2-part2 / part4-part3 / part4 remain present and
  sibling-owned (census above).

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   the n493 lane has recorded its fixed4 corpus verdict (a
   recount/verdict commit on its branch beyond `85bff83a3`).
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n524-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n524`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n529 census vs HEAD `7882d4ecc`): walls ancestry-checked FIRST and stand; census refreshed, committed first

Branch `work/a20n529-gir-selfhost-worklist-part2`, at master
`7882d4ecc` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 113 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d` for
  that file. Branch
  `work/a20n493-gir-selfhost-compiled-output-d` tip is exactly
  `f33b2f55b` (`git rev-list --count
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 182/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `f33b2f55b` and no
  follow-on emit_loops fix exists on that branch either.
  `f33b2f55b` itself IS an ancestor of HEAD (landed via
  `2f5f7fa28`), but it does not touch the emit_loops family.
- `gen_module` int-len shape — **fixed5 corpus verdict still
  owed; no verdict commits (read-only git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all verified ancestors of HEAD. Beyond
  `f33b2f55b` the n493 branch has 0 commits, so no
  fixed5/recount/corpus-verdict commit exists on that branch;
  `git log --grep=fixed5/corpus-verdict` on master names only
  sibling lanes recording the verdict still owed and the
  `2f5f7fa28` interim ("lane continues, fixed5 building").
  The corpus probe verdict remains owed by the owner lane.
  This lane used read-only git reads only for this wall — it
  did not touch, wait on, or signal any sibling tree or
  process, and claims no fixed5 verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD; locus4 `85bff83a3` also verified ancestor.
  Fleet-green `3169f082c` also verified ancestor. These ancestry
  facts do NOT clear the emit_loops C-compile wall above, which
  is upstream of any binary these fixes would run in.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n524 census is superseded by this one (same
present/absent picture, refreshed against `7882d4ecc`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e`; int-len fixed5 corpus
verdict still owed with no verdict commits on the n493 branch
beyond `f33b2f55b`), so no gb30 build is warranted on this base
unless the pre-build re-check below finds them cleared. The
fresh reference half and that re-check follow in the addendum
to this Status.

### Addendum (2026-12-15, a20n529): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n529-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB; outer
  memcap peak 0.2 GB). No binary was claimed or probed. No
  production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `4ee848ada`, 1 ahead of master `7882d4ecc` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master; n493 tip still
  exactly `f33b2f55b`, 0 beyond it and 0 branch-only vs master;
  `_mojo_dup` `f08fd5e7d`, `_fwg_children` `1bc63a1c6`, and
  locus5 `f33b2f55b` still ancestors of master — read-only git
  checks only; this lane did not touch any sibling tree or
  process): the emit_loops wall STANDS and the int-len fixed5
  corpus verdict is still owed (no verdict commit on the n493
  branch beyond `f33b2f55b`). Per spawn this lane burned NO gb30
  build and used no `--no-cache`. A gb30 build on this base
  would re-measure the a20n499/a20n513/a20n518/a20n524 C-compile
  red, not a funcs/28 verdict. This doc is NOT deleted: no binary
  verdict on this tree, and part2-part2 / part4-part3 / part4
  remain present and sibling-owned (census above).

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   the n493 lane has recorded its fixed5 corpus verdict (a
   recount/verdict commit on its branch beyond `f33b2f55b`).
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n529-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n529`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n534 census vs HEAD `f05d30c8e`): walls ancestry-checked FIRST and stand; census refreshed, committed first

Branch `work/a20n534-gir-selfhost-worklist-part2`, at master
`f05d30c8e` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 125 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d` for
  that file. Branch
  `work/a20n493-gir-selfhost-compiled-output-d` tip is exactly
  `f33b2f55b` (`git rev-list --count
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 194/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `f33b2f55b` and no
  follow-on emit_loops fix exists on that branch either.
  `f33b2f55b` itself IS an ancestor of HEAD (landed via
  `2f5f7fa28`), but it does not touch the emit_loops family.
- `gen_module` int-len shape — **fixed5 corpus verdict still
  owed; no verdict commits (read-only git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all verified ancestors of HEAD. Beyond
  `f33b2f55b` the n493 branch has 0 commits, so no
  fixed5/recount/corpus-verdict commit exists on that branch;
  `git log --grep=fixed5` on master names only sibling lanes
  recording the verdict still owed and the `2f5f7fa28` interim
  ("lane continues, fixed5 building" — the in-flight state at
  last measure, with stdlib UΔ0 recorded by that lane per spawn;
  no corpus-verdict commit follows it in read-only git).
  The corpus probe verdict remains owed by the owner lane.
  This lane used read-only git reads only for this wall — it
  did not touch, wait on, or signal any sibling tree or
  process, and claims no fixed5 verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD; locus4 `85bff83a3` also verified ancestor.
  Fleet-green `3169f082c` also verified ancestor. These ancestry
  facts do NOT clear the emit_loops C-compile wall above, which
  is upstream of any binary these fixes would run in.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n529 census is superseded by this one (same
present/absent picture, refreshed against `f05d30c8e`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e`; int-len fixed5 corpus
verdict still owed with no verdict commits on the n493 branch
beyond `f33b2f55b`), so no gb30 build is warranted on this base
unless the pre-build re-check below finds them cleared. The
fresh reference half and that re-check follow in the addendum
to this Status.

### Addendum (2026-12-15, a20n534): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n534-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `6bc062ded`, 1 ahead of census base `f05d30c8e` by
  this doc's census commit; master moved during the round to
  `cd3fa8c43`, a doc-only landing touching no compiler file, so
  HEAD...master = 1/1; emit_loops commit count since
  `b44d5772e` still 0 on the new master; n493 tip still exactly
  `f33b2f55b`, 0 beyond it and 0 branch-only vs master;
  `_mojo_dup` `f08fd5e7d`, `_fwg_children` `1bc63a1c6`, and
  locus5 `f33b2f55b` still ancestors of master — read-only git
  checks only; this lane did not touch any sibling tree or
  process): the emit_loops wall STANDS and the int-len fixed5
  corpus verdict is still owed (no verdict commit on the n493
  branch beyond `f33b2f55b`). Per spawn this lane burned NO gb30
  build and used no `--no-cache`. A gb30 build on this base
  would re-measure the a20n499/a20n513/a20n518/a20n524 C-compile
  red, not a funcs/28 verdict. This doc is NOT deleted: no binary
  verdict on this tree, and part2-part2 / part4-part3 / part4
  remain present and sibling-owned (census above).

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   the n493 lane has recorded its fixed5 corpus verdict (a
   recount/verdict commit on its branch beyond `f33b2f55b`).
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n534-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n534`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n539 census vs HEAD `c90110ad2`): walls ancestry-checked FIRST and stand; census refreshed, committed first

Branch `work/a20n539-gir-selfhost-worklist-part2`, at master
`c90110ad2` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 138 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n493-gir-selfhost-compiled-output-d` for
  that file. Branch
  `work/a20n493-gir-selfhost-compiled-output-d` tip is exactly
  `f33b2f55b` (`git rev-list --count
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 207/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `f33b2f55b` and no
  follow-on emit_loops fix exists on that branch either.
  `f33b2f55b` itself IS an ancestor of HEAD (landed via
  `2f5f7fa28`), but it does not touch the emit_loops family.
- `gen_module` int-len shape — **fixed5 corpus verdict still
  owed; no verdict commits (read-only git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all verified ancestors of HEAD. Beyond
  `f33b2f55b` the n493 branch has 0 commits, so no
  fixed5/recount/corpus-verdict commit exists on that branch;
  `git log --grep=fixed5` on master names only sibling lanes
  recording the verdict still owed and the `2f5f7fa28` interim
  ("lane continues, fixed5 building" — the in-flight state at
  last measure, with stdlib UΔ0 recorded by that lane per spawn;
  no corpus-verdict commit follows it in read-only git).
  The corpus probe verdict remains owed by the owner lane.
  This lane used read-only git reads only for this wall — it
  did not touch, wait on, or signal any sibling tree or
  process, and claims no fixed5 verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD; locus4 `85bff83a3` also verified ancestor.
  Fleet-green `3169f082c` also verified ancestor. These ancestry
  facts do NOT clear the emit_loops C-compile wall above, which
  is upstream of any binary these fixes would run in.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n534 census is superseded by this one (same
present/absent picture, refreshed against `c90110ad2`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e`; int-len fixed5 corpus
verdict still owed with no verdict commits on the n493 branch
beyond `f33b2f55b`), so no gb30 build is warranted on this base
unless the pre-build re-check below finds them cleared. The
fresh reference half and that re-check follow in the addendum
to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   the n493 lane has recorded its fixed5 corpus verdict (a
   recount/verdict commit on its branch beyond `f33b2f55b`).
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n539-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n539`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n539): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n539-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `25abb345d`, 1 ahead of master `c90110ad2` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master; n493 tip still
  exactly `f33b2f55b`, 0 beyond it and 0 branch-only vs master;
  `_mojo_dup` `f08fd5e7d`, `_fwg_children` `1bc63a1c6`, and
  locus5 `f33b2f55b` still ancestors of master — read-only git
  checks only; this lane did not touch any sibling tree or
  process): the emit_loops wall STANDS and the int-len fixed5
  corpus verdict is still owed (no verdict commit on the n493
  branch beyond `f33b2f55b`). Per spawn this lane burned NO gb30
  build and used no `--no-cache`. A gb30 build on this base
  would re-measure the a20n499/a20n513/a20n518/a20n524/a20n529/
  a20n534 C-compile red, not a funcs/28 verdict. This doc is
  NOT deleted: no binary verdict on this tree, and
  part2-part2 / part4-part3 / part4 remain present and
  sibling-owned (census above).

## Status (2026-12-15, a20n551 census vs HEAD `f87336711`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n551-gir-selfhost-worklist-part2`, at master
`f87336711` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 190 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `ca1272479` (`git rev-list --count
  ca1272479..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 16/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `ca1272479` and no
  follow-on emit_loops fix exists on that branch either.
  `ca1272479` itself IS an ancestor of HEAD (doc-only land of
  `b691a7ea9`), but it does not touch the emit_loops family.
  The compiled-output doc has 0 commits `ca1272479..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD (locus1 verified
  below). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/314 in `b691a7ea9` / 86/296 in the
  `ca1272479` land record, at its pre-wall base — BinOp
  left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch has 0 commits,
  so no fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD; locus4 `85bff83a3` also verified ancestor
  in prior censuses. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n539 census is superseded by this one (same
present/absent picture, refreshed against `f87336711`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`), so no gb30 build is
warranted on this base unless the pre-build re-check below
finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   a successor (a20n542) fixed5+ corpus verdict recorded
   beyond `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n551-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n551`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n551): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n551-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `be0e67314`, 1 ahead of census base `f87336711` by
  this doc's census commit; master moved during the round to
  `817fee6c2`, doc-only a20n550 lands touching no compiler file,
  so HEAD...master = 1/3; emit_loops commit count since
  `b44d5772e` still 0 on the new master and on the a20n542
  branch; n542 tip still exactly `ca1272479`, 0 beyond it;
  compiled-output doc still 0 commits `ca1272479..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n556 census vs HEAD `5489afccc`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n556-gir-selfhost-worklist-part2`, at master
`5489afccc` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 199 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `ca1272479` (`git rev-list --count
  ca1272479..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 25/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `ca1272479` and no
  follow-on emit_loops fix exists on that branch either.
  `ca1272479` itself IS an ancestor of HEAD (doc-only land of
  `b691a7ea9`), but it does not touch the emit_loops family.
  The compiled-output doc has 0 commits `ca1272479..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD (all verified this
  round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch has 0 commits,
  so no fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These ancestry facts do NOT clear the emit_loops C-compile
  wall above, which is upstream of any binary these fixes
  would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n551 census is superseded by this one (same
present/absent picture, refreshed against `5489afccc`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`), so no gb30 build is
warranted on this base unless the pre-build re-check below
finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   a successor (a20n542) fixed5+ corpus verdict recorded
   beyond `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n556-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n556`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n556): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n556-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `e7828abd2`, 1 ahead of master `5489afccc` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master and on the a20n542
  branch; n542 tip still exactly `ca1272479`, 0 beyond it;
  compiled-output doc still 0 commits `ca1272479..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551 C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n561 census vs HEAD `db65e1b92`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n561-gir-selfhost-worklist-part2`, at master
`db65e1b92` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 211 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `ca1272479` (`git rev-list --count
  ca1272479..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 37/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `ca1272479` and no
  follow-on emit_loops fix exists on that branch either.
  `ca1272479` itself IS an ancestor of HEAD (doc-only land of
  `b691a7ea9`), but it does not touch the emit_loops family.
  The compiled-output doc has 0 commits `ca1272479..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD (all verified this
  round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch has 0 commits,
  so no fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These ancestry facts do NOT clear the emit_loops C-compile
  wall above, which is upstream of any binary these fixes
  would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| part2-part1 | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| part2-part3 | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| part2-part4-part1 | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| part2-part4-part2 | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| part2-part2 | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| part2-part4-part3 | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| part2-part4 | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| part2 (this umbrella) | present | — | stays until part2 + part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n556 census is superseded by this one (same
present/absent picture, refreshed against `db65e1b92`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`), so no gb30 build is
warranted on this base unless the pre-build re-check below
finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   a successor (a20n542) fixed5+ corpus verdict recorded
   beyond `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n561-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n561`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n561): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n561-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `5a9edb585`, 1 ahead of master `db65e1b92` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master and on the a20n542
  branch; n542 tip still exactly `ca1272479`, 0 beyond it;
  compiled-output doc still 0 commits `ca1272479..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556 C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n566 census vs HEAD `e576c6512`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n566-gir-selfhost-worklist-part2`, at worktree
HEAD `e576c6512` (`git rev-list --left-right --count HEAD...master`
= 0/2 at census: master moved 2 gate-ledger commits to
`5bf342617` during the round, touching no compiler file and no
part2 descendant). No production code touched this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 231 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master...` that branch = 55/0, `master..` that branch = 0
  commits), so the tip is NOT beyond `0eb929bdb` and no
  follow-on emit_loops fix exists on that branch either.
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent identical at HEAD `e576c6512` and at
master `5bf342617`, verified by `git cat-file -e` on both refs):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n561 census is superseded by this one (same
present/absent picture, refreshed against `e576c6512` /
master `5bf342617`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   a successor (a20n542) fixed5+ corpus verdict recorded
   beyond `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n566-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n566`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n566): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n566-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `3efd3536b`, 1 ahead of master `5bf342617` by this
  doc's census commit and 2 behind it — the 2 gate-ledger commits
  `849225986`/`5bf342617` noted above, touching no compiler file
  and no part2 descendant; emit_loops commit count since
  `b44d5772e` still 0 on master (231 total in range) and on the
  a20n542 branch (tip still exactly `0eb929bdb`, 0 beyond it,
  0 unique vs master, `d61a6751a`+`0eb929bdb` both landed
  ancestors); compiled-output doc still 0 commits
  `ca1272479..master` and `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561 C-compile red, not a funcs/28 verdict.
  This doc is NOT deleted: no binary verdict on this tree, and
  part2-part2 / part4-part3 / part4 remain present and
  sibling-owned (census above).

## Status (2026-12-15, a20n571 census vs HEAD `06b87da26`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n571-gir-selfhost-worklist-part2`, at master
`06b87da26` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 243 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master...` that branch = 67/0, `master..` that branch = 0
  commits), so the tip is NOT beyond `0eb929bdb` and no
  follow-on emit_loops fix exists on that branch either.
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `06b87da26` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n566 census is superseded by this one (same
present/absent picture, refreshed against `06b87da26`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   a successor (a20n542) fixed5+ corpus verdict recorded
   beyond `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n571-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n571`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n571): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n571-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `8ccdda5d7`, 1 ahead of master `06b87da26` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (243 total in range)
  and on the a20n542 branch (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors); compiled-output doc still 0 commits
  `ca1272479..master` and `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566 C-compile red, not a funcs/28
  verdict. This doc is NOT deleted: no binary verdict on this
  tree, and part2-part2 / part4-part3 / part4 remain present
  and sibling-owned (census above).

## Status (2026-12-15, a20n576 census vs HEAD `f17526a48`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n576-gir-selfhost-worklist-part2`, at master
`f17526a48` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 255 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master...` that branch = 79/0, `master..` that branch = 0
  commits), so the tip is NOT beyond `0eb929bdb` and no
  follow-on emit_loops fix exists on that branch either.
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `f17526a48` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n571 census is superseded by this one (same
present/absent picture, refreshed against `f17526a48`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit landed (a commit touching
   `mojo/backend_gimple/emit_loops.py` after `b44d5772e`) AND
   a successor (a20n542) fixed5+ corpus verdict recorded
   beyond `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n576-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n576`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n576): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n576-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `a5182efd0`, 1 ahead of master `f17526a48` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (255 total in range)
  and on the a20n542 branch (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors); compiled-output doc still 0 commits
  `ca1272479..master` and `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571 C-compile red, not a funcs/28
  verdict. This doc is NOT deleted: no binary verdict on this
  tree, and part2-part2 / part4-part3 / part4 remain present
  and sibling-owned (census above).

## Status (2026-12-15, a20n580 census vs HEAD `d57636ba6`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n580-gir-selfhost-worklist-part2`, at master
`d57636ba6` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 277 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master..` that branch = 0 commits), so the tip is NOT beyond
  `0eb929bdb` and no NEW commit touching `emit_loops.py` exists
  on that branch: the "`-> int` annotation fix in-tree
  uncommitted, build2 testing" noted at spawn has NOT landed as
  a branch commit. `0eb929bdb` and its parent `d61a6751a` are
  both ancestors of master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `d57636ba6` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n576 census is superseded by this one (same
present/absent picture, refreshed against `d57636ba6`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch — no new emit_loops commit beyond the
landed `0eb929bdb` tip; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 landed (a commit
   touching `mojo/backend_gimple/emit_loops.py` after
   `b44d5772e`, incl. the `-> int` annotation fix committed on
   the n542 branch beyond `0eb929bdb` or on master) AND a
   successor (a20n542) fixed5+ corpus verdict recorded beyond
   `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n580-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n580`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n580): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n580-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `2558b57c1`, 1 ahead of master `d57636ba6` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (277 total in range)
  and on the a20n542 branch (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors — no new emit_loops `-> int` commit);
  compiled-output doc still 0 commits
  `ca1272479..master` and `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576 C-compile red, not a funcs/28
  verdict. This doc is NOT deleted: no binary verdict on this
  tree, and part2-part2 / part4-part3 / part4 remain present
  and sibling-owned (census above).

## Status (2026-12-15, a20n584 census vs HEAD `bd285f70b`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n584-gir-selfhost-worklist-part2`, at master
`bd285f70b` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 287 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 111/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `0eb929bdb` and no NEW
  commit touching `emit_loops.py` exists on that branch: the
  "`-> int` annotation fix in-tree uncommitted, build2 testing"
  noted at spawn has NOT landed as a branch commit (read-only
  git only; sibling tree/processes untouched).
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `bd285f70b` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n580 census is superseded by this one (same
present/absent picture, refreshed against `bd285f70b`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch — no new emit_loops commit beyond the
landed `0eb929bdb` tip; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 landed (a commit
   touching `mojo/backend_gimple/emit_loops.py` after
   `b44d5772e`, incl. the `-> int` annotation fix committed on
   the n542 branch beyond `0eb929bdb` or on master) AND a
   successor (a20n542) fixed5+ corpus verdict recorded beyond
   `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n584-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n584`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n584): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n584-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB; outer
  memcap peak 0.2 GB). No binary was claimed or probed. No
  production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `6951e4d19`, 1 ahead of master `bd285f70b` by this
  doc's census commit and 2 behind it — master moved to
  `4c605e079` during the round, doc-only a20n582 part4 lands
  touching no compiler file and no part2 descendant, so
  HEAD...master = 1/2; emit_loops commit count since
  `b44d5772e` still 0 on master (289 total in range) and on the
  a20n542 branch (tip still exactly `0eb929bdb`, 0 beyond it, 0
  unique vs master, `d61a6751a`+`0eb929bdb` both landed
  ancestors — no new emit_loops `-> int` commit);
  compiled-output doc still 0 commits `ca1272479..master` and
  `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576/a20n580
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n588 census vs HEAD `6a4d51a04`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n588-gir-selfhost-worklist-part2`, at master
`6a4d51a04` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 297 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master...` that branch = 121/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `0eb929bdb` and no NEW
  commit touching `emit_loops.py` exists on that branch: the
  "`-> int` annotation fix in-tree uncommitted, build2 testing"
  noted at earlier spawns has NOT landed as a branch commit
  (read-only git only; sibling tree/processes untouched).
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `6a4d51a04` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n584 census is superseded by this one (same
present/absent picture, refreshed against `6a4d51a04`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch — no new emit_loops commit beyond the
landed `0eb929bdb` tip; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 landed (a commit
   touching `mojo/backend_gimple/emit_loops.py` after
   `b44d5772e`, incl. the `-> int` annotation fix committed on
   the n542 branch beyond `0eb929bdb` or on master) AND a
   successor (a20n542) fixed5+ corpus verdict recorded beyond
   `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n588-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n588`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n588): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n588-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.0 GB as
  printed by both memcap layers). No binary was claimed or probed.
  No production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `d12dd4d16`, 1 ahead of master `6a4d51a04` by this
  doc's census commit; master sha unchanged at that re-check,
  297 total in range; emit_loops commit count since
  `b44d5772e` still 0 on master and on the a20n542 branch
  (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors — no new emit_loops `-> int` commit);
  compiled-output doc still 0 commits `ca1272479..master` and
  `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576/a20n580/a20n584
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).
- Late re-check (2026-12-15, a20n588): master moved 3 doc-only
  a20n587 grandparent commits to `a8cf9671c` (only
  `GIR_selfhost_worklist.md`; no compiler file and no part2
  descendant) after the pre-decision re-check above, so
  HEAD...master = 1/3; emit_loops still 0 since `b44d5772e`
  (300 total), compiled-output doc still 0 commits
  `ca1272479..master`, n542 tip still `0eb929bdb` with 0 unique
  vs master. Walls still stand; no gb30 burned.

## Status (2026-12-15, a20n593 census vs HEAD `07b732839`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n593-gir-selfhost-worklist-part2`, at master
`07b732839` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 311 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master...` that branch = 135/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `0eb929bdb` and no NEW
  commit touching `emit_loops.py` exists on that branch: the
  "`-> int` annotation fix in-tree uncommitted, build2 testing"
  noted at earlier spawns has NOT landed as a branch commit
  (read-only git only; sibling tree/processes untouched).
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `07b732839` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n588 census is superseded by this one (same
present/absent picture, refreshed against `07b732839`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch — no new emit_loops commit beyond the
landed `0eb929bdb` tip; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 landed (a commit
   touching `mojo/backend_gimple/emit_loops.py` after
   `b44d5772e`, incl. the `-> int` annotation fix committed on
   the n542 branch beyond `0eb929bdb` or on master) AND a
   successor (a20n542) fixed5+ corpus verdict recorded beyond
   `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n593-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n593`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n593): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n593-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB). No
  binary was claimed or probed. No production code touched, so no
  stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `14673863d`, 1 ahead of master `07b732839` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (311 total in range)
  and on the a20n542 branch (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors — no new emit_loops `-> int` commit);
  compiled-output doc still 0 commits `ca1272479..master` and
  `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576/a20n580/a20n584/a20n588
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n597 census vs HEAD `a4de48f4d`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n597-gir-selfhost-worklist-part2`, at master
`a4de48f4d` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 322 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master...` that branch = 146/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `0eb929bdb` and no NEW
  commit touching `emit_loops.py` exists on that branch: the
  "`-> int` annotation fix in-tree uncommitted, build2 testing"
  noted at earlier spawns has NOT landed as a branch commit
  (read-only git only; sibling tree/processes untouched).
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `a4de48f4d` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n593 census is superseded by this one (same
present/absent picture, refreshed against `a4de48f4d`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch — no new emit_loops commit beyond the
landed `0eb929bdb` tip; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 landed (a commit
   touching `mojo/backend_gimple/emit_loops.py` after
   `b44d5772e`, incl. the `-> int` annotation fix committed on
   the n542 branch beyond `0eb929bdb` or on master) AND a
   successor (a20n542) fixed5+ corpus verdict recorded beyond
   `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n597-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n597`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n597): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n597-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB as
  printed by both memcap layers). No binary was claimed or probed. No
  production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `00f0ac4ec`, 1 ahead of master `a4de48f4d` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (322 total in range)
  and on the a20n542 branch (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors — no new emit_loops `-> int` commit);
  compiled-output doc still 0 commits `ca1272479..master` and
  `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576/a20n580/a20n584/a20n588/a20n593
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n601 census vs HEAD `2a394702b`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n601-gir-selfhost-worklist-part2`, at master
`2a394702b` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 331 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master...` that branch = 155/0; `master..` that branch = 0
  commits), so the tip is NOT beyond `0eb929bdb` and no NEW
  commit touching `emit_loops.py` exists on that branch: the
  "`-> int` annotation fix in-tree uncommitted, build2 testing"
  noted at earlier spawns has NOT landed as a branch commit
  (read-only git only; sibling tree/processes untouched).
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `2a394702b` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n597 census is superseded by this one (same
present/absent picture, refreshed against `2a394702b`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch — no new emit_loops commit beyond the
landed `0eb929bdb` tip; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 landed (a commit
   touching `mojo/backend_gimple/emit_loops.py` after
   `b44d5772e`, incl. the `-> int` annotation fix committed on
   the n542 branch beyond `0eb929bdb` or on master) AND a
   successor (a20n542) fixed5+ corpus verdict recorded beyond
   `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n601-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n601`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n601): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n601-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB as
  printed by both memcap layers). No binary was claimed or probed. No
  production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `897a1aa87`, 1 ahead of master `2a394702b` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (331 total in range)
  and on the a20n542 branch (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors — no new emit_loops `-> int` commit);
  compiled-output doc still 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576/a20n580/a20n584/a20n588/a20n593/a20n597
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).
- Late re-check (2026-12-15, a20n601): master moved 3 doc-only
  a20n600 grandparent commits to `7ed36462d` (only
  `GIR_selfhost_worklist.md`; no compiler file and no part2
  descendant) after the pre-decision re-check above, so
  HEAD...master = 1/3; emit_loops still 0 since `b44d5772e`
  (334 total), compiled-output doc still 0 commits
  `ca1272479..master`, n542 tip still `0eb929bdb` with 0 unique
  vs master. Walls still stand; no gb30 burned.

## Status (2026-12-15, a20n608 census vs HEAD `e93866be2`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n608-gir-selfhost-worklist-part2`, at worktree
HEAD `e93866be2` (`git rev-list --left-right --count
HEAD...master` = 0/2 at census: master moved 2 doc-only
a20n605 part4 commits to `d4153f7c2`, touching only
`the container-repr worklist doc (deleted, closed 2026-12-22)` — no compiler file and no
part2 descendant). No production code touched this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 348 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master..` that branch = 0 commits; `HEAD...` that branch =
  170/0), so the tip is NOT beyond `0eb929bdb` and no NEW commit
  touching `emit_loops.py` exists on that branch: the "`-> int`
  annotation fix in-tree uncommitted, build2 testing" noted at
  earlier spawns has NOT landed as a branch commit, and a
  non-master hit would not clear this wall in any case.
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent identical at HEAD `e93866be2` and at
master `d4153f7c2`, verified by `git cat-file -e` on both refs):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n601 census is superseded by this one (same
present/absent picture, refreshed against `e93866be2` /
master `d4153f7c2`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch — no new emit_loops commit beyond the
landed `0eb929bdb` tip; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 landed (a commit
   touching `mojo/backend_gimple/emit_loops.py` after
   `b44d5772e`, incl. the `-> int` annotation fix committed on
   the n542 branch beyond `0eb929bdb` or on master — a
   non-master hit alone does not clear it) AND a successor
   (a20n542) fixed5+ corpus verdict recorded beyond
   `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n608-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n608`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n608): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n608-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB as
  printed by both memcap layers). No binary was claimed or probed. No
  production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `3868d77e5`, 1 ahead of master `d4153f7c2` by this
  doc's census commit and 2 behind it — the 2 doc-only a20n605
  part4 commits noted above, touching no compiler file and no
  part2 descendant; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (348 total in range)
  and on the a20n542 branch (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors — no new emit_loops `-> int` commit);
  compiled-output doc still 0 commits `ca1272479..master` and
  `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576/a20n580/a20n584/a20n588/a20n593/a20n597/a20n601
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n613 census vs HEAD `8f97f34b2`): walls ancestry-checked FIRST (successor a20n542) and stand; census refreshed, committed first

Branch `work/a20n613-gir-selfhost-worklist-part2`, at master
`8f97f34b2` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 358 commits total in
  that range), and likewise 0 commits on
  `b44d5772e..work/a20n542-gir-selfhost-compiled-output-d` for
  that file. Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `0eb929bdb` (`git rev-list --count
  0eb929bdb..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master..` that branch = 0 commits; `HEAD...` that branch =
  182/0), so the tip is NOT beyond
  `0eb929bdb` and no NEW commit touching `emit_loops.py` exists
  on that branch: the "`-> int` annotation fix in-tree
  uncommitted, build2 testing" noted at earlier spawns has NOT
  landed as a branch commit, and a non-master hit would not
  clear this wall in any case (read-only git only; sibling
  tree/processes untouched).
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master` and
  0 commits `0eb929bdb..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above, which is upstream of any binary these
  fixes would run in, nor the RED fixed5 remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `8f97f34b2` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n588/a20n608 censuses are superseded by this
one (same present/absent picture, refreshed against `8f97f34b2`).

Disposition at census: both walls stand (emit_loops x13 with
zero touching commits since `b44d5772e` on master and on the
a20n542 successor branch — no new emit_loops commit beyond the
landed `0eb929bdb` tip; int-len fixed5 verdict recorded RED
with BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`),
so no gb30 build is warranted on this base unless the
pre-build re-check below finds them cleared. The fresh
reference half and that re-check follow in the addendum to
this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 landed (a commit
   touching `mojo/backend_gimple/emit_loops.py` after
   `b44d5772e`, incl. the `-> int` annotation fix committed on
   the n542 branch beyond `0eb929bdb` or on master — a
   non-master hit alone does not clear it) AND a successor
   (a20n542) fixed5+ corpus verdict recorded beyond
   `ca1272479` disposing BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n613-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n613`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n613): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n613-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB as
  printed by both memcap layers). No binary was claimed or probed. No
  production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `c1b69efd1`, 1 ahead of master `8f97f34b2` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (358 total in range)
  and on the a20n542 branch (tip still exactly `0eb929bdb`, 0
  beyond it, 0 unique vs master, `d61a6751a`+`0eb929bdb` both
  landed ancestors — no new emit_loops `-> int` commit);
  compiled-output doc still 0 commits `ca1272479..master` and
  `0eb929bdb..master`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576/a20n580/a20n584/a20n588/a20n593/a20n597/a20n601/a20n608
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n617 census vs HEAD `8873e99cc`): walls ancestry-checked FIRST (successor a20n542 tip moved to `dc2381982`, unlanded) and stand on master; census refreshed, committed first

Branch `work/a20n617-gir-selfhost-worklist-part2`, at master
`8873e99cc` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, on master; successor lane read-only git only)

- emit_loops x13 C-compile wall — **STANDS on master; NEW
  branch commit exists but is unlanded**.
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (0 commits; `git rev-list --count b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` = 0, of 368 commits total in
  that range). Successor branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is now exactly
  `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `0eb929bdb..` that branch = 1; `master...` that branch =
  192/1; `master..` that branch = 1 commit), so the tip IS beyond
  the previously landed `0eb929bdb` by exactly one NEW commit:
  `dc2381982` "codegen: pin _gen_for_list return -> int (emit_loops
  x13 self-host build wall)" — the "`-> int` annotation fix" that
  was in-tree uncommitted/build2-testing at earlier spawns, now
  committed on the n542 branch (read-only `git log
  b44d5772e..work/a20n542-gir-selfhost-compiled-output-d --
  mojo/backend_gimple/emit_loops.py` names `dc2381982` alone; its
  `--stat` touches `emit_loops.py` + `gimple_codegen.py`, and its
  message claims a sole gb30 rebuild exit 0/linked on its own
  tree — branch-tree evidence only, not claimed here). `dc2381982`
  is NOT an ancestor of master (verified
  `git merge-base --is-ancestor` = NO), so a non-master hit alone
  does not clear this wall on this base.
  `0eb929bdb` and its parent `d61a6751a` are both ancestors of
  master (landed): `d61a6751a` is code-only
  (emit_calls/emit_infra/emit_stmts factory-result pin, no
  emit_loops, no corpus verdict) and `0eb929bdb` deletes two
  other bug docs (int-dispatch, chained-str-factory). The
  compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `0eb929bdb..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
- `gen_module` int-len shape / fixed5 corpus verdict —
  **recorded but RED; no successor verdict commits (read-only
  git only)**. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master (all verified
  this round). The recorded final verdict is a20n493's, landed as
  `ca1272479` (doc-only land of `b691a7ea9`): corpus 10/18
  identical, recount 86/296 in the `ca1272479` land record
  (86/314 in `b691a7ea9` itself), at its pre-wall base —
  BinOp left-drop and tsolve-q4 (plus subscriptable/unpack
  remainders) remain in a20n542 successor scope per that
  record. Beyond `ca1272479` the n542 branch holds only
  `d61a6751a` + `0eb929bdb` + `dc2381982` (above), so no
  fixed5+/successor corpus-verdict commit exists there;
  read-only `git log` on master names only sibling lanes
  recording those remainders still owed to a20n542. This lane
  used read-only git only for this wall — it did not touch
  any sibling tree or process, and claims no successor
  verdict here.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master (`git merge-base --is-ancestor`).
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6`
  verified ancestor of HEAD/master; locus4 `85bff83a3` also
  verified ancestor. Fleet-green `3169f082c` also verified
  ancestor. These ancestry facts do NOT clear the emit_loops
  C-compile wall above on this base, which is upstream of any
  binary these fixes would run in, nor the RED fixed5
  remainders above.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `8873e99cc` ==
master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n613 census is superseded by this one (same
present/absent picture, refreshed against `8873e99cc`).

Disposition at census: both walls stand on master (emit_loops
x13 with zero touching commits since `b44d5772e` on master —
the new `dc2381982` pin exists only on the unlanded a20n542
branch; int-len fixed5 verdict recorded RED with
BinOp-left-drop + q4 remainders in a20n542 scope and no
successor verdict beyond `ca1272479`+`d61a6751a`/`0eb929bdb`/
`dc2381982`), so no gb30 build is warranted on this base
unless the pre-build re-check below finds them cleared on
master. The fresh reference half and that re-check follow in
the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: an
   emit_loops-family fix commit from a20n542 LANDED on master
   (a commit touching `mojo/backend_gimple/emit_loops.py`
   after `b44d5772e` and an ancestor of the then-base — e.g.
   `dc2381982` or a successor, landed; a non-master branch hit
   alone does not clear it) AND a successor (a20n542) fixed5+
   corpus verdict recorded beyond `ca1272479` disposing
   BinOp-left-drop + q4.
   Either still missing ⇒ stop, no gb30.
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n617-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n617`. Binary must appear as
   `<abs-dir>/mojo_selfhost`; same emit_loops int-conversion
   family ⇒ fix not landed, record verbatim and stop.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
   Ladder sanity first (`print(1)` `--dump-full` rc=0):
   `_fwg_children` AttributeError ⇒ ancestry claim refuted;
   `gen_module` int-len `TypeError` ⇒ pending-n493 locus,
   record verbatim, not a funcs/28 verdict.
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n617): reference half fresh PASS; walls re-checked pre-decision and stand on master; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n617-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB as
  printed by both memcap layers). No binary was claimed or probed. No
  production code touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `b6d9c1d80`, 1 ahead of master `8873e99cc` by this
  doc's census commit; master sha unchanged; emit_loops commit
  count since `b44d5772e` still 0 on master (368 total in range);
  n542 tip now `dc2381982`, 0 beyond it, 1 unique vs master —
  the NEW `-> int` pin commit touching `emit_loops.py` exists on
  that branch but is NOT an ancestor of master, so it does not
  clear the wall on this base; `d61a6751a`+`0eb929bdb` both
  landed ancestors; compiled-output doc still 0 commits
  `ca1272479..master`, `0eb929bdb..master`, and
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`;
  `_mojo_dup` `f08fd5e7d` and `_fwg_children` `1bc63a1c6` still
  ancestors of master — read-only git checks only; this lane
  did not touch any sibling tree or process): the emit_loops
  wall STANDS on master and the int-len fixed5 verdict remains recorded
  RED (corpus 10/18, recount 86/296 in the `ca1272479` land
  record) with BinOp-left-drop + q4 remainders in a20n542
  scope and no successor verdict beyond `ca1272479`. Per spawn
  this lane burned NO gb30 build and used no `--no-cache`. A
  gb30 build on this base would re-measure the
  a20n499/a20n513/a20n518/a20n524/a20n529/a20n534/a20n539/
  a20n551/a20n556/a20n561/a20n566/a20n571/a20n576/a20n580/a20n584/a20n588/a20n593/a20n597/a20n601/a20n608/a20n613
  C-compile red, not a funcs/28 verdict. This doc is NOT
  deleted: no binary verdict on this tree, and part2-part2 /
  part4-part3 / part4 remain present and sibling-owned
  (census above).

## Status (2026-12-15, a20n625 census vs HEAD `14e33e076`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n625-gir-selfhost-worklist-part2`, at worktree
HEAD `14e33e076` (`git rev-list --left-right --count HEAD...master`
= 0/2 at census: master moved 2 doc-only a20n623 part4 commits
to `efe31c446`, touching only
`the container-repr worklist doc (deleted, closed 2026-12-22)`, no compiler file
and no part2 descendant; present/absent verified identical on
HEAD and master by `git cat-file -e`). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 418 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `master..` that branch = 0 commits), so no NEW commit beyond
  `dc2381982` exists there. The compiled-output doc has 0 commits
  `ca1272479..master` and 0 commits `dc2381982..master`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT; its `_eci` presence fix at
  `mojo/middle/comptime.py:2234`-area was uncommitted in-tree at
  last measure and is still NOT landed here — this tree's
  `_eci` at `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)`, and no branch commit beyond
  `dc2381982` carries it); refuse-multi-slot coro misfire
  (funcs/26 + g shapes rc1, a20n620 `26 rc1 coro_refuse_multi_slot`;
  DBG53 instrumentation uncommitted in its tree — this tree has
  0 `DBG53` hits); print-separator/`_slit` rc0 family (a20n620
  funcs/41 rc0 32 diff lines, funcs/43 87, all probes DIFFERENT);
  q4 tsolve segv (a20n619 q4 rc139); subscriptable/unpack
  remainders (fixed5 record). Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `14e33e076` and at
master `efe31c446`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n617 census is superseded by this one (same
present/absent picture, refreshed against `14e33e076`, with the
emit_loops disposition updated to CLEARED per `dc2381982`).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack remain), so no gb30
build is warranted on this base unless the pre-build re-check
below finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n625-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n625`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n625): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n625-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB inner /
  0.2 GB outer). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `10753ed98`, 1 ahead of census base `14e33e076` by
  this doc's census commit; master moved to `a75047586`, 7 behind
  HEAD...master = 1/7 — the interim commits are doc-only a20n623
  part4 + a20n626 stage2 lands and a gate-modcache re-enable,
  touching no compiler file and no part2 descendant, present/absent
  stems re-verified identical on the new master; emit_loops commit
  count since `b44d5772e` still exactly 1 (`dc2381982`, 423 total
  in range) and on the a20n542 branch tip still exactly
  `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits; `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders — master-tree gb30 probes
  a20n619 corpus 10/18 RED and a20n620 all probes DIFFERENT, and
  a20n626's just-landed re-check on the new master reaches the
  same ancestry verdict). Per spawn this lane burned NO gb30
  build and used no `--no-cache`: a gb30 build on this base
  would re-measure those RED probes on an rc0-linked binary, not
  a funcs/28 verdict. This doc is NOT deleted: no binary verdict
  on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

## Status (2026-12-15, a20n631 census vs HEAD `6d90ae1df`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n631-gir-selfhost-worklist-part2`, at master
`6d90ae1df` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 434 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 257/0; `master..` that branch = 0
  commits), so no NEW commit beyond `dc2381982` exists there.
  The compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `dc2381982..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT; its `_eci` presence fix was
  uncommitted in-tree at last measure and is still NOT landed
  here — this tree's `_eci` at `mojo/middle/comptime.py:2237` is
  still `v = bindings.get(node.name)`, and no branch commit
  beyond `dc2381982` carries it); refuse-multi-slot coro misfire
  (funcs/26 + g shapes rc1, a20n620 `26 rc1 coro_refuse_multi_slot`;
  DBG53 instrumentation uncommitted in its tree — this tree and
  the n542 tip both have 0 `DBG53` hits by `git grep`); print-separator/`_slit` rc0 family (a20n620
  funcs/41 rc0 32 diff lines, funcs/43 87, all probes DIFFERENT);
  q4 tsolve segv (a20n619 q4 rc139); subscriptable/unpack
  remainders (fixed5 record). Loci diffs are empty since those
  RED builds: `git diff dc2381982..master`, `c0b473824..master`
  (59 commits), and `ff9cc4057..master` (21 commits) over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, and
  `mojo/backend_gimple/emit_loops.py` are all 0 lines. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `6d90ae1df` == master
by `git cat-file -e`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n625 census is superseded by this one (same
present/absent picture, refreshed against `6d90ae1df`, with the
a20n629 re-check on `553775589` since superseded by lands
`6d90ae1df`/`0c16b6cfd`).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack remain), so no gb30
build is warranted on this base unless the pre-build re-check
below finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n631-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n631`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n631): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n631-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `d630bd16e`, 1 ahead of master `6d90ae1df` by this
  doc's census commit; master sha unchanged; n542 tip still
  exactly `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits on HEAD and on the n542 tip; loci diffs
  `dc2381982..master` and `ff9cc4057..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, and
  `mojo/backend_gimple/emit_loops.py` still 0 lines;
  `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders — master-tree gb30 probes
  a20n619 corpus 10/18 RED and a20n620 all probes DIFFERENT, and
  the a20n629 re-check on `553775589` reaches the same ancestry
  verdict on the intervening master). Per spawn this lane burned NO gb30
  build and used no `--no-cache`: a gb30 build on this base
  would re-measure those RED probes on an rc0-linked binary, not
  a funcs/28 verdict. This doc is NOT deleted: no binary verdict
  on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

## Status (2026-12-15, a20n635 census vs HEAD `3cc3c1fd9`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n635-gir-selfhost-worklist-part2`, at master
`3cc3c1fd9` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 443 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 266/0; `master..` that branch = 0
  commits), so no NEW commit beyond `dc2381982` exists there.
  The compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `dc2381982..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT + q4 rc139; its `_eci`
  presence fix was uncommitted in-tree at last measure and is
  still NOT landed here — this tree's `_eci` at
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)`, and no branch commit beyond
  `dc2381982` carries it); refuse-multi-slot coro misfire
  (funcs/26 + g shapes rc1, a20n620 `26 rc1 coro_refuse_multi_slot`
  2679; DBG53 instrumentation uncommitted in its tree — this tree
  and the n542 tip both have 0 `DBG53` hits by `git grep` over
  `*.py`); print-separator/`_slit` rc0 family (a20n620 funcs/41
  rc0 32 diff lines, funcs/43 87, all probes DIFFERENT); q4
  tsolve segv (a20n619 q4 rc139); subscriptable/unpack remainders
  (fixed5 record). Loci diffs are empty since those RED builds:
  `git diff dc2381982..master` and `c0b473824..master`
  (68 commits) over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/`, and
  `mojo/backend_gimple/emit_loops.py` are both 0 lines. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `3cc3c1fd9` == master
by `git cat-file -e`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n631 census is superseded by this one (same
present/absent picture, refreshed against `3cc3c1fd9`, with the
a20n632/a20n633 lands since then re-checked by ancestry above).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack remain), so no gb30
build is warranted on this base unless the pre-build re-check
below finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n635-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n635`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n635): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n635-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `dddd3ce28`, 1 ahead of census base `3cc3c1fd9` by this
  doc's census commit; master moved to `343af6468`, so
  HEAD...master = 1/3 — the 3 interim commits are doc-only a20n634
  grandparent lands touching only `GIR_selfhost_worklist.md`, no
  compiler file and no part2 descendant, present/absent stems
  re-verified identical on the new master by `git cat-file -e`;
  n542 tip still exactly `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits on HEAD and on the n542 tip; loci diffs
  `dc2381982..master` and `c0b473824..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, `mojo/tsolve/`,
  and `mojo/backend_gimple/emit_loops.py` still 0 lines;
  emit_loops count since `b44d5772e` still exactly 1
  (`dc2381982`, 446 total in range on the new master);
  `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders — master-tree gb30 probes
  a20n619 corpus 10/18 RED and a20n620 all probes DIFFERENT, and
  the a20n632/a20n633/a20n634 re-checks on the intervening masters
  reach the same ancestry verdict). Per spawn this lane burned NO gb30
  build and used no `--no-cache`: a gb30 build on this base
  would re-measure those RED probes on an rc0-linked binary, not
  a funcs/28 verdict. This doc is NOT deleted: no binary verdict
  on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

## Status (2026-12-15, a20n640 census vs HEAD `aff9ea6b9`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n640-gir-selfhost-worklist-part2`, at master
`aff9ea6b9` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 455 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 278/0; `master..` that branch = 0
  commits), so no NEW commit beyond `dc2381982` exists there.
  The compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `dc2381982..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT + q4 rc139; its `_eci`
  presence fix was uncommitted in-tree at last measure and is
  still NOT landed here — this tree's `_eci` at
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)`, and no branch commit beyond
  `dc2381982` carries it); refuse-multi-slot coro misfire
  (funcs/26 + g shapes rc1, a20n620 `26 rc1 coro_refuse_multi_slot`
  2679; DBG53 instrumentation uncommitted in its tree — this tree,
  the n542 tip, and master all have 0 `DBG53` hits by `git grep`
  over `*.py`); print-separator/`_slit` rc0 family (a20n620
  funcs/41 rc0 32 diff lines, funcs/43 87, all probes DIFFERENT);
  q4 tsolve segv (a20n619 q4 rc139); subscriptable/unpack
  remainders (fixed5 record). Loci diffs are empty since those
  RED builds: `git diff dc2381982..master` and
  `c0b473824..master` over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/`, and
  `mojo/backend_gimple/emit_loops.py` are both 0 lines. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `aff9ea6b9` == master
by `git cat-file -e`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n635 census is superseded by this one (same
present/absent picture, refreshed against `aff9ea6b9`, with the
a20n636/a20n637/a20n638 lands since then re-checked by ancestry
above).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack remain), so no gb30
build is warranted on this base unless the pre-build re-check
below finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n640-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n640`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n640): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n640-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `6e0221437`, 1 ahead of master `aff9ea6b9` by this
  doc's census commit; master sha unchanged, HEAD...master = 1/0;
  n542 tip still exactly `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits on HEAD, master, and the n542 tip; loci diffs
  `dc2381982..master` and `c0b473824..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, `mojo/tsolve/`,
  and `mojo/backend_gimple/emit_loops.py` still 0 lines;
  emit_loops count since `b44d5772e` still exactly 1
  (`dc2381982`, 455 total in range);
  `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders — master-tree gb30 probes
  a20n619 corpus 10/18 RED and a20n620 all probes DIFFERENT, and
  the a20n636/a20n637/a20n638 re-checks on the intervening masters
  reach the same ancestry verdict). Per spawn this lane burned NO gb30
  build and used no `--no-cache`: explicitly, a gb30 build on this base
  would only re-measure the a20n620 RED probes (funcs/26 rc1,
  funcs/41/43 rc0 DIFFERENT) and the a20n619 corpus RED on an
  rc0-linked binary, not a funcs/28 verdict. This doc is NOT deleted:
  no binary verdict on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

## Status (2026-12-15, a20n645 census vs HEAD `721889175`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n645-gir-selfhost-worklist-part2`, at master
`721889175` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 468 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 291/0; `master..` that branch = 0
  commits), so no NEW commit beyond `dc2381982` exists there
  (the `_eci` presence fix at `mojo/middle/comptime.py:2237` and
  the coro DBG53 instrumentation were both uncommitted in its
  tree at last measure and remain uncommitted-only, below).
  The compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `dc2381982..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT + q4 rc139; its `_eci`
  presence fix was uncommitted in-tree at last measure and is
  still NOT landed here — this tree's `_eci` at
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)`, and no branch commit beyond
  `dc2381982` carries it); refuse-multi-slot coro misfire
  (funcs/26 + g shapes rc1, a20n620 `26 rc1 coro_refuse_multi_slot`
  2679; DBG53 instrumentation uncommitted in its tree — this tree,
  the n542 tip, and master all have 0 `DBG53` hits by `git grep`
  over `*.py`); print-separator/`_slit` rc0 family (a20n620
  funcs/41 rc0 32 diff lines, funcs/43 87, all probes DIFFERENT);
  q4 tsolve segv (a20n619 q4 rc139); subscriptable/unpack
  remainders (fixed5 record). Loci diffs are empty since those
  RED builds: `git diff dc2381982..master` and
  `c0b473824..master` over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/`, and
  `mojo/backend_gimple/emit_loops.py` are both 0 lines. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `721889175` == master
by `git cat-file -e`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n640 census is superseded by this one (same
present/absent picture, refreshed against `721889175`, with the
a20n641/a20n642/a20n644 lands since then re-checked by ancestry
above).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack remain), so no gb30
build is warranted on this base unless the pre-build re-check
below finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n645-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n645`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n645): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n645-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `efe3e1b87`, 1 ahead of census base `721889175` by this
  doc's census commit; master moved to `4babe220d`, so
  HEAD...master = 1/2 — the 2 interim commits are doc-only a20n643
  lands touching only `GIR_selfhost_worklist-part7-part1-part1.md`, no
  compiler file and no part2 descendant, present/absent stems
  re-verified identical on the new master by `git cat-file -e`;
  n542 tip still exactly `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits on HEAD, master, and the n542 tip; loci diffs
  `dc2381982..master` and `c0b473824..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, `mojo/tsolve/`,
  and `mojo/backend_gimple/emit_loops.py` still 0 lines;
  emit_loops count since `b44d5772e` still exactly 1
  (`dc2381982`, 470 total in range on the new master);
  `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders — master-tree gb30 probes
  a20n619 corpus 10/18 RED and a20n620 all probes DIFFERENT, and
  the a20n641/a20n642/a20n643/a20n644 re-checks on the intervening
  masters reach the same ancestry verdict). Per spawn this lane burned NO gb30
  build and used no `--no-cache`: explicitly, a gb30 build on this base
  would only re-measure the a20n620 RED probes (funcs/26 rc1,
  funcs/41/43 rc0 DIFFERENT) and the a20n619 corpus RED on an
  rc0-linked binary, not a funcs/28 verdict. This doc is NOT deleted:
  no binary verdict on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

## Status (2026-12-15, a20n649 census vs HEAD `e48e01ae9`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n649-gir-selfhost-worklist-part2`, at master
`e48e01ae9` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 477 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 300/0; `master..` that branch = 0
  commits), so no NEW commit beyond `dc2381982` exists there
  (the `_eci` presence fix at `mojo/middle/comptime.py:2237` and
  the coro DBG53 instrumentation were both uncommitted in its
  tree at last measure and remain uncommitted-only, below).
  The compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `dc2381982..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT + q4 rc139; its `_eci`
  presence fix was uncommitted in-tree at last measure and is
  still NOT landed here — this tree's `_eci` at
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)`, and no branch commit beyond
  `dc2381982` carries it); refuse-multi-slot coro misfire
  (funcs/26 + g shapes rc1, a20n620 `26 rc1 coro_refuse_multi_slot`
  2679; DBG53 instrumentation uncommitted in its tree — this tree,
  the n542 tip, and master all have 0 `DBG53` hits by `git grep`
  over `*.py`); print-separator/`_slit` rc0 family (a20n620
  funcs/41 rc0 32 diff lines, funcs/43 87, all probes DIFFERENT);
  q4 tsolve segv (a20n619 q4 rc139); subscriptable/unpack
  remainders (fixed5 record). Loci diffs are empty since those
  RED builds: `git diff dc2381982..master` and
  `c0b473824..master` over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/`, and
  `mojo/backend_gimple/emit_loops.py` are both 0 lines. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `e48e01ae9` == master
by `git cat-file -e`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n645 census is superseded by this one (same
present/absent picture, refreshed against `e48e01ae9`, with the
a20n646/a20n647 lands since then re-checked by ancestry above).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack remain), so no gb30
build is warranted on this base unless the pre-build re-check
below finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n649-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n649`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n649): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n649-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `0cc0ee8b0`, 1 ahead of master `e48e01ae9` by this
  doc's census commit; master sha unchanged, HEAD...master = 1/0;
  n542 tip still exactly `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits on HEAD, master, and the n542 tip; loci diffs
  `dc2381982..master` and `c0b473824..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, `mojo/tsolve/`,
  and `mojo/backend_gimple/emit_loops.py` still 0 lines;
  emit_loops count since `b44d5772e` still exactly 1
  (`dc2381982`, 477 total in range);
  `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders — master-tree gb30 probes
  a20n619 corpus 10/18 RED and a20n620 all probes DIFFERENT, and
  the a20n645/a20n646/a20n647 re-checks on the intervening masters
  reach the same ancestry verdict). Per spawn this lane burned NO gb30
  build and used no `--no-cache`: explicitly, a gb30 build on this base
  would only re-measure the a20n620 RED probes (funcs/26 rc1,
  funcs/41/43 rc0 DIFFERENT) and the a20n619 corpus RED on an
  rc0-linked binary, not a funcs/28 verdict. This doc is NOT deleted:
  no binary verdict on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

## Status (2026-12-15, a20n653 census vs HEAD `f58453b09`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n653-gir-selfhost-worklist-part2`, at master
`f58453b09` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 488 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 311/0; `master..` that branch = 0
  commits), so no NEW commit beyond `dc2381982` exists there
  (the `_eci` presence fix at `mojo/middle/comptime.py:2237` and
  the coro DBG53 instrumentation were both uncommitted in its
  tree at last measure and remain uncommitted-only, below).
  The compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `dc2381982..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT + q4 rc139; its `_eci`
  presence fix was uncommitted in-tree at last measure and is
  still NOT landed here — this tree's `_eci` at
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)`, and no branch commit beyond
  `dc2381982` carries it); refuse-multi-slot coro misfire
  (funcs/26 + g shapes rc1, a20n620 `26 rc1 coro_refuse_multi_slot`
  2679; DBG53 instrumentation uncommitted in its tree — this tree,
  the n542 tip, and master all have 0 `DBG53` hits by `git grep`
  over `*.py`); print-separator/`_slit` rc0 family (a20n620
  funcs/41 rc0 32 diff lines, funcs/43 87, all probes DIFFERENT);
  q4 tsolve segv (a20n619 q4 rc139); subscriptable/unpack
  remainders (fixed5 record). Loci diffs are empty since those
  RED builds: `git diff dc2381982..master` and
  `c0b473824..master` over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/`, and
  `mojo/backend_gimple/emit_loops.py` are both 0 lines. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `f58453b09` == master
by `git cat-file -e`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n649 census is superseded by this one (same
present/absent picture, refreshed against `f58453b09`, with the
intervening lands since then re-checked by ancestry above).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack remain), so no gb30
build is warranted on this base unless the pre-build re-check
below finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n653-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n653`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n653): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n653-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `6670777eb`, 1 ahead of master `f58453b09` by this
  doc's census commit; master sha unchanged, HEAD...master = 1/0;
  n542 tip still exactly `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits on HEAD, master, and the n542 tip; loci diffs
  `dc2381982..master` and `c0b473824..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, `mojo/tsolve/`,
  and `mojo/backend_gimple/emit_loops.py` still 0 lines;
  emit_loops count since `b44d5772e` still exactly 1
  (`dc2381982`, 488 total in range);
  `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders — master-tree gb30 probes
  a20n619 corpus 10/18 RED and a20n620 all probes DIFFERENT, and
  the intervening-master re-checks through a20n652 reach the same
  ancestry verdict). Per spawn this lane burned NO gb30
  build and used no `--no-cache`: explicitly, a gb30 build on this base
  would only re-measure the a20n620 RED probes (funcs/26 rc1,
  funcs/41/43 rc0 DIFFERENT) and the a20n619 corpus RED on an
  rc0-linked binary, not a funcs/28 verdict. This doc is NOT deleted:
  no binary verdict on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

## Status (2026-12-15, a20n658 census vs HEAD `0aefae7f6`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n658-gir-selfhost-worklist-part2`, at master
`0aefae7f6` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 500 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 323/0; `master..` that branch = 0
  commits), so no NEW commit beyond `dc2381982` exists there
  (the `_eci` presence fix at `mojo/middle/comptime.py:2237` and
  the coro DBG53 instrumentation were both uncommitted in its
  tree at last measure and remain uncommitted-only, below).
  The compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `dc2381982..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT + q4 rc139; its `_eci`
  presence fix was uncommitted in-tree at last measure and is
  still NOT landed here — this tree's `_eci` at
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)`, and no branch commit beyond
  `dc2381982` carries it); refuse-multi-slot coro misfire
  (funcs/26 + g shapes rc1, a20n620 `26 rc1 coro_refuse_multi_slot`
  2679; DBG53 instrumentation uncommitted in its tree — this tree,
  the n542 tip, and master all have 0 `DBG53` hits by `git grep`
  over `*.py`); print-separator/`_slit` rc0 family (a20n620
  funcs/41 rc0 32 diff lines, funcs/43 87, all probes DIFFERENT);
  q4 tsolve segv (a20n619 q4 rc139); subscriptable/unpack
  remainders (fixed5 record). Loci diffs are empty since those
  RED builds: `git diff dc2381982..master` and
  `c0b473824..master` over `mojo/middle/comptime.py`,
  `mojo/middle/coro.py`, `mojo/tsolve/`, and
  `mojo/backend_gimple/emit_loops.py` are both 0 lines. Loci 1-5
  (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `0aefae7f6` == master
by `git cat-file -e`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n653 census is superseded by this one (same
present/absent picture, refreshed against `0aefae7f6`, with the
intervening lands since then re-checked by ancestry above).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack remain), so no gb30
build is warranted on this base unless the pre-build re-check
below finds them cleared. The fresh reference half and that
re-check follow in the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n658-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n658`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n658): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n658-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `fad5ec250`, 1 ahead of master `0aefae7f6` by this
  doc's census commit; master sha unchanged, HEAD...master = 1/0;
  n542 tip still exactly `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits on HEAD, master, and the n542 tip; loci diffs
  `dc2381982..master` and `c0b473824..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, `mojo/tsolve/`,
  and `mojo/backend_gimple/emit_loops.py` still 0 lines;
  emit_loops count since `b44d5772e` still exactly 1
  (`dc2381982`, 500 total in range);
  `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders — master-tree gb30 probes
  a20n619 corpus 10/18 RED and a20n620 all probes DIFFERENT, and
  the intervening-master re-checks through a20n653/a20n657 reach
  the same ancestry verdict). Per spawn this lane burned NO gb30
  build and used no `--no-cache`: explicitly, a gb30 build on this base
  would only re-measure the a20n620 RED probes (funcs/26 rc1,
  funcs/41/43 rc0 DIFFERENT) and the a20n619 corpus RED on an
  rc0-linked binary, not a funcs/28 verdict. This doc is NOT deleted:
  no binary verdict on this tree, and part2-part2 / part4-part3 / part4 remain
  present and sibling-owned (census above).

## Status (2026-12-15, a20n664 census vs HEAD `a8306a0b4`): walls ancestry-checked FIRST (successor a20n542 beyond `dc2381982` = none); emit_loops CLEARED, remaining binary walls stand; census refreshed, committed first

Branch `work/a20n664-gir-selfhost-worklist-part2`, at master
`a8306a0b4` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**. Fix `dc2381982`
  ("pin _gen_for_list return -> int") IS an ancestor of HEAD/master
  (verified `git merge-base --is-ancestor`), landed via
  `abf8ed030`; it is now the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, of 523 total in that range). gb30 rc0-linked measured
  on master-tree builds by a20n619 (peak 19.0 GB) and a20n620
  (peak 20.8 GB) — not re-measured here.
- Successor lane a20n542 follow-ons beyond `dc2381982` — **NONE**.
  Branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982` (`git rev-list --count
  dc2381982..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 346/0; `master..` that branch = 0
  commits), so no NEW commit beyond `dc2381982` exists there
  (the `_eci` presence fix at `mojo/middle/comptime.py:2237` and
  the coro DBG53 instrumentation were both uncommitted in its
  tree at last measure and remain uncommitted-only, below).
  The compiled-output doc has 0 commits `ca1272479..master`,
  0 commits `dc2381982..master`, and 0 commits
  `ca1272479..work/a20n542-gir-selfhost-compiled-output-d`
  (the fresh-operand free census (commit history, 2026-12-08)).
  This lane used read-only git only — it did not touch any
  sibling tree or process.
- Remaining binary walls — **STAND in a20n542 scope** (master-tree
  gb30 probes a20n619/a20n620, builds rc0-linked but probes RED):
  BinOp-left-drop rc0 diffs (a20n619 corpus 10/18 RED, verbatim
  m1/m2/m4/m5/q1/t5/tc rc0 DIFFERENT + q4 rc139; its `_eci`
  presence fix was uncommitted in-tree at last measure and is
  still NOT landed here — this tree's `_eci` at
  `mojo/middle/comptime.py:2237` is still
  `v = bindings.get(node.name)` on HEAD, master, and the n542 tip,
  and no branch commit beyond `dc2381982` carries it);
  refuse-multi-slot coro misfire (funcs/26 + g shapes rc1,
  a20n620 `26 rc1 coro_refuse_multi_slot` 2679; DBG53
  instrumentation uncommitted in its tree — this tree, the n542
  tip, and master all have 0 `DBG53` hits by `git grep` over
  `*.py`); print-separator/`_slit` rc0 family (a20n620 funcs/41
  rc0 32 diff lines, funcs/43 87, all probes DIFFERENT); q4
  tsolve segv (a20n619 q4 rc139); subscriptable/unpack remainders
  (fixed5 record, incl. the `_async_value_api` truthiness site at
  `mojo/backend_gimple/module_gen.py:8594-8595` —
  `_aapi = _async_value_api(self, c_name)` / `if _aapi is not None:`
  — unchanged on HEAD, master, and the n542 tip; its fix was
  queued in the n542 tree after build6 and is not landed here).
  Loci diffs are empty since those RED builds: `git diff
  dc2381982..master` and `c0b473824..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, `mojo/tsolve/`,
  and `mojo/backend_gimple/emit_loops.py` are both 0 lines, and
  the same diffs over `emit_calls.py`/`emit_exprs.py`/`module_gen.py`
  have 0 `_slit`/`coro_refuse`/`_eci`/`_async_value_api` hits.
  Loci 1-5 (`1bc63a1c6`, `38352a9bb`, `576045936`, `85bff83a3`,
  `f33b2f55b`) are all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `a8306a0b4` == master
by `git cat-file -e`):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present); the a20n658 census is superseded by this one (same
present/absent picture, refreshed against `a8306a0b4`, with the
intervening lands since then — through a20n662 — re-checked by
ancestry above).

Disposition at census: the emit_loops build wall is CLEARED on
master, but the remaining binary walls stand in a20n542 scope
with no follow-on commits beyond `dc2381982` (BinOp `_eci`
presence fix and coro DBG53 still uncommitted-only; print-sep/
`_slit`, q4 rc139, subscriptable/unpack incl. the module_gen
`_async_value_api` site remain), so no gb30 build is warranted
on this base unless the pre-build re-check below finds them
cleared. The fresh reference half and that re-check follow in
the addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: a successor
   (a20n542) fix/verdict landed on master beyond `dc2381982`
   disposing BinOp-left-drop (the `_eci` presence fix committed,
   not just in-tree), the refuse-multi-slot coro misfire
   (DBG53 instrumentation landed as a real fix or removed with
   the locus fixed), the print-separator/`_slit` rc0 family,
   q4 tsolve segv, and subscriptable/unpack remainders incl.
   the `module_gen.py:8594-8595` `_async_value_api` site.
   Any still missing ⇒ stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed and gb30 rc0-linked
   twice on master.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n664-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n664`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n664): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n664-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.1 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `fa5a96cf2`, 1 ahead of master `a8306a0b4` by this
  doc's census commit; master sha unchanged, HEAD...master = 1/0;
  n542 tip still exactly `dc2381982`, 0 beyond it, 0 unique vs master;
  compiled-output doc still 0 commits `ca1272479..master` and
  `dc2381982..master`; this tree's `_eci` at
  `mojo/middle/comptime.py:2237` still `v = bindings.get(node.name)`
  and 0 `DBG53` hits on HEAD, master, and the n542 tip; loci diffs
  `dc2381982..master` and `c0b473824..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`, `mojo/tsolve/`,
  and `mojo/backend_gimple/emit_loops.py` still 0 lines, with 0
  `_slit`/`coro_refuse`/`_eci`/`_async_value_api` hits over the
  `emit_calls.py`/`emit_exprs.py`/`module_gen.py` diff;
  `module_gen.py:8594-8595` `_async_value_api` site unchanged on
  HEAD/master/tip; emit_loops count since `b44d5772e` still exactly 1
  (`dc2381982`, 523 total in range);
  `dc2381982`/`abf8ed030`, `_mojo_dup`
  `f08fd5e7d`, and `_fwg_children` `1bc63a1c6` still ancestors of
  master — read-only git checks only; this lane did not touch any
  sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp-left-drop
  rc0 diffs with the `_eci` presence fix still uncommitted-only,
  refuse-multi-slot coro rc1 with DBG53 still uncommitted-only,
  print-separator/`_slit` rc0 family, q4 rc139 tsolve,
  subscriptable/unpack remainders incl. the module_gen site —
  master-tree gb30 probes a20n619 corpus 10/18 RED and a20n620
  all probes DIFFERENT, and the intervening-master re-checks
  through a20n658/a20n662 reach the same ancestry verdict).
  Per spawn this lane burned NO gb30 build and used no
  `--no-cache`: explicitly, a gb30 build on this base would only
  re-measure the a20n620 RED probes (funcs/26 rc1, funcs/41/43
  rc0 DIFFERENT) and the a20n619 corpus RED on an rc0-linked
  binary, not a funcs/28 verdict. This doc is NOT deleted: no
  binary verdict on this tree, and part2-part2 / part4-part3 /
  part4 remain present and sibling-owned (census above).

## Status (2026-12-15, a20n676 census vs HEAD `a5bd45b3b`): walls ancestry-checked FIRST (successor a20n542 `1d3fba2a5` NOT landed, no NEW beyond it); emit_loops CLEARED discriminated, remaining walls stand verbatim; census refreshed, committed first

Branch `work/a20n676-gir-selfhost-worklist-part2`, at master
`a5bd45b3b` (`git rev-list --left-right --count HEAD...master` =
0/0 at census; `HEAD` == `master` sha). No production code touched
this round.

### Binary-wall ancestry (checked FIRST, read-only git only on successor)

- emit_loops x13 C-compile wall — **CLEARED**, discriminated.
  Fix `dc2381982` ("pin _gen_for_list return -> int") IS an
  ancestor of HEAD/master (verified `git merge-base
  --is-ancestor`), landed via `abf8ed030` (also ancestor).
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is now 3 commits of 581 total in that range: `dc2381982`
  (the fix), `b78cb6562` (unrelated proven-int fold — 0
  `_gen_for_list` hits in its emit_loops diff, verified here),
  and `3a4250f47` (globcompiled merge re-adapt). gb30
  rc0-linked measured on master-tree builds by a20n619/a20n620
  (prior rounds, not re-measured here).
- Successor lane a20n542 — **`1d3fba2a5` NOT landed; no NEW
  commits beyond it**. Branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is exactly
  `1d3fba2a5` (`git rev-list --count
  1d3fba2a5..work/a20n542-gir-selfhost-compiled-output-d` = 0;
  `HEAD...` that branch = 404/1; `master..` that branch = 1
  commit). `git merge-base --is-ancestor 1d3fba2a5 master`
  FAILS (rc 1): it is not an ancestor of master, and no
  successor landed in its place. Its parent is `dc2381982`
  (landed, above). The commit touches only
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/solve.py` (+46/-8, verified `git show
  --stat`): the three erased-None loci (BinOp fold q1/t5
  `_eci` presence, refuse pass, tsolve q4 `mul_of`
  truthiness) — per spawn verified identical on its build6;
  git-verified here only as the diffstat/parent above. Per
  spawn the parent lands it only when n542's build7 round
  completes (subscript `_aapi` truthiness fix in-tree
  awaiting build7, then test_gimple + compile_stdlib +
  recount + doc Status); that in-tree fix is in no commit
  this lane can see (tip is exactly `1d3fba2a5`, 0 beyond).
  This lane used read-only git only — it did not touch any
  sibling tree or process, and claims no build6/build7
  verdict here.
- Remaining binary walls — **STAND verbatim on master**
  (verified on this HEAD `a5bd45b3b`, same forms as verified
  on master at a20n672-675): `_eci` bindings.get at
  `mojo/middle/comptime.py:2237` (`v = bindings.get(node.name)`);
  coro `callee is not None` at `mojo/middle/coro.py:1736,1744`;
  tsolve `rep is not None` at `mojo/tsolve/solve.py:352,356`;
  subscriptable/unpack incl. `module_gen.py:8594-8595`
  (`_aapi = _async_value_api(self, c_name)` / `if _aapi is
  not None:` in `mojo/backend_gimple/module_gen.py` ---
  untouched by `1d3fba2a5`); print-separator/`_slit` rc0
  family (funcs/41/43 per a20n672-675). Corroborating diffs
  here: `git diff dc2381982..master` over
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/solve.py` is 0 lines (so `1d3fba2a5`^..master
  over the same files is also 0 lines --- its fixes are not
  on master in any form); `git diff dc2381982..master` over
  `emit_calls.py`/`emit_exprs.py`/`module_gen.py` has 0
  `_slit`/`coro_refuse`/`_eci`/`_async_value_api`/`_aapi`
  hit lines; 0 `DBG53` hits by `git grep` over `*.py` on
  HEAD and on the n542 tip. Loci 1-5 (`1bc63a1c6`,
  `38352a9bb`, `576045936`, `85bff83a3`, `f33b2f55b`) are
  all ancestors of HEAD/master.
- `_mojo_dup` dylib wall — **CLEARED**: `f08fd5e7d` verified
  ancestor of HEAD/master.
- `_fwg_children` wall — **landed**: locus1 `1bc63a1c6` verified
  ancestor of HEAD/master; locus4 `85bff83a3` also verified
  ancestor. Fleet-green `3169f082c` also verified ancestor.
  These do NOT clear the remaining RED families above, which
  are downstream probe divergences on an rc0-linked binary.

### Census (every part2 descendant vs HEAD; `ls bugs/focus` + ancestry)

Full stems (present/absent verified at HEAD `a5bd45b3b` == master):

| stem | at HEAD | closing commit (ancestor?) | disposition |
|---|---|---|---|
| `GIR_selfhost_worklist-part1` | absent | `8bf0e85cf` (yes) | FULL-closed a20n433 |
| `GIR_selfhost_worklist-part3` | absent | `0fc68eebc` (yes) | FULL-closed a20n443 (tuple-slot spreads) |
| `GIR_selfhost_worklist-part2-part4-part1` | absent | `ccde47e27` (yes), land `1bb257593` (yes) | FULL-closed a20n439 |
| `GIR_selfhost_worklist-part2-part4-part2` | absent | `51467edc4` (yes), land `a1ff4570b` (yes) | FULL-closed a20n438 |
| `GIR_selfhost_worklist-part2-part2` | present | children `51a2237de`, `5415aa2cf` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane once its binary half dispositions |
| `GIR_selfhost_worklist-part2-part4-part3` | present | children `f78847ec6`, `a1de23823` (yes/yes), SPLIT none-open (verified head line) | present; deletion owed by its own lane |
| `GIR_selfhost_worklist-part2-part4` | present | SPLIT head line names part4-part3 open; part1/part2 closures above | parent; stays until part4-part3 closes |
| `GIR_selfhost_worklist-part2` (this umbrella) | present | — | stays until part2-part2 + part2-part4 (+part4-part3) close AND its own Done-when re-probed on this tree |

`ls bugs/focus/GIR_selfhost_worklist-part2*` shows exactly
part2-part2, part2-part4-part3, part2-part4 and this umbrella.
All spawn-named stems accounted for (part1/part3/part4-part1/
part4-part2 absent; part2-part2, part4-part3, part2-part4
present --- re-verified here, same picture as a20n664,
refreshed against `a5bd45b3b`).

Disposition at census: emit_loops is CLEARED on master, but
the successor `1d3fba2a5` is NOT landed on master and has no
NEW commits beyond it, and the remaining walls stand
verbatim (above), so no gb30 build is warranted on this base
unless the pre-build re-check below finds them cleared. The
fresh reference half and that re-check follow in the
addendum to this Status.

### Exact next steps (closing sequence once walls clear)

1. Re-check ancestry against the then-base first: `1d3fba2a5`
   or a successor LANDED on master (ancestor check, plus any
   NEW commits beyond `1d3fba2a5` on the n542 branch) AND the
   subscript `_aapi` truthiness locus
   (`module_gen.py:8594-8595`) and the print-separator/`_slit`
   rc0 family (funcs/41/43) are cleared on master. Either
   still missing => stop, no gb30. (emit_loops needs no
   further commit: `dc2381982` is landed via `abf8ed030`.)
2. Sole gb30 fleet-form build (no nested memcap, no sibling/CAS
   binary as proof, no `--no-cache` unless cas.py is PROVEN):
   `tools/memslot.py --gb 30 --minutes 240 --label
   a20n676-p2-build -- python3 tools/selfhost_probe.py build
   <absolute>/build/selfhost-a20n676`. Binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. Umbrella Done-when probe on that binary:
   `SELFHOST_OUT=<abs> python3 tools/memcap.py --limit-gb 8 --
   python3 test_gir_selfhost_worklist_part2.py` must PASS
   (reference + probe `identical` rc=0, crash sentence absent).
4. Umbrella deletion ONLY when every SPLIT child is also
   closed and deleted by its lane (part2-part2, and part4
   incl. part4-part3, all absent) AND step 3 passes on that
   tree; then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

### Addendum (2026-12-15, a20n676): reference half fresh PASS; walls re-checked pre-decision and stand; NO gb30 burned

- Reference half, fresh on this tree: `test_gir_selfhost_worklist_part2.py`
  under memslot gb8 + memcap gb8 (label `a20n676-p2-ref`): `PASS:
  reference path matches CPython (stdout and exit code)`, then the
  designed SELFHOST_OUT-unset FAIL (child exit 1, peak 0.2 GB at
  both memcap layers). No binary was claimed or probed. No production code
  touched, so no stdlib/test_gimple delta is owed.
- Walls re-checked immediately before the build decision (HEAD
  now census `25008cc6d`, 1 ahead of master `a5bd45b3b` by this
  doc's census commit; master sha unchanged, HEAD...master = 1/0;
  n542 tip still exactly `1d3fba2a5`, 0 beyond it, 1 unique vs
  master (HEAD...that branch = 405/1), NOT an ancestor of master,
  parent `dc2381982` an ancestor; `git diff dc2381982..master`
  over `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/solve.py` still 0 lines; loci verbatim on this
  tree --- `comptime.py:2237` still `v = bindings.get(node.name)`,
  `coro.py:1736,1744` still `if callee is not None:`,
  `solve.py:352,356` still `if rep is not None:`,
  `module_gen.py:8594-8595` still `_aapi =
  _async_value_api(self, c_name)` / `if _aapi is not None:`;
  emit_loops count since `b44d5772e` still 3 (`dc2381982` fix,
  `b78cb6562` proven-int fold, `3a4250f47` merge; 581 total in
  range) --- read-only git checks only; this lane did not touch
  any sibling tree or process): emit_loops is CLEARED, but the
  remaining binary walls STAND in a20n542 scope (BinOp `_eci`
  presence q1/t5, coro refuse pass, tsolve q4 --- the
  `1d3fba2a5` fixes committed sibling-only, NOT landed;
  subscript `_aapi` truthiness untouched by `1d3fba2a5` and its
  fix in-tree awaiting build7 uncommitted; print-separator/
  `_slit` rc0 funcs/41/43 per a20n672-675). Per spawn this lane
  burned NO gb30 build and used no `--no-cache`: explicitly,
  the spawn's gb30 condition (successor LANDED on master AND
  subscript/print-sep loci cleared) is false on both counts, and
  a gb30 build on this base would only re-measure the a20n620
  RED probes (funcs/26 rc1, funcs/41/43 rc0 DIFFERENT) and the
  a20n619 corpus RED (10/18, BinOp/q4 rc139) on an rc0-linked
  binary, not a funcs/28 verdict. This doc is NOT deleted: no
  binary verdict on this tree, and part2-part2 / part4-part3 /
  part4 remain present and sibling-owned (census above).
