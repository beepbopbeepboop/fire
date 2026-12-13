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
`/Users/mrs/net/chatgpt/claude/a20-a20cf-gir-selfhost-worklist`, branch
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
  `/private/var/folders/bt/pjzl0n_w8xn64y008k907xch0000gs/T/opencode/a20cf-selfhost`):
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
5. On full pass: delete this doc (from `bugs/xhard/`), run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean (pre-existing
   violations citing `CODEGEN_prelude_sort_is_not_resolved.md` in emit_calls.py /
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
