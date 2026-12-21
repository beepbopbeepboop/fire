SPLIT: none open — part3-part1 closed by probe-identical `f78847ec6`, part3-part2 closed by probe-identical in the a20n413 round (this commit); both child docs deleted.

# GIR self-host worklist part 2 part 4 part 3: decline path `_kwp` read for `**dict` spreads

Split from `GIR_selfhost_worklist-part2-part4` (hard). The `**dict` spread family in `funcs/28` crashes the self-hosted compiler. When the binder `_try_lower_call_with_dict_spreads` DECLINES (returns `None`), the call falls to `lower_call_args`, whose generic branch (lines 13199-13201) appends the `**` argument's pair, and `_expand_sole_spread_into_fixed_slots` (line 13513) then sets it aside as `_kwp[0]` and reads it by parameter name (lines 13687-13700). This part owns that `_kwp` read path.

The binder declines for:
- Non-literal `*` spread (line 441) — e.g., `add3(*args)` (covered by part2-part1)
- Several `**` spreads (line 451) — not in `funcs/28`
- Unknown parameter names (line 453) — if `_func_param_names` not populated
- More positionals than named slots (line 458) — not in `funcs/28`
- `double` parameter (line 460) — not in `funcs/28`

For `funcs/28`'s six shapes, static analysis says NO shape should decline (all have known params, no `double`, positionals <= slots). However, if the self-hosted compiler does not have `_func_param_names` / `_callee_expected_params` populated for these callees, every shape would decline to this path. The binary measurement must check this first.

The `_kwp` read (lines 13687-13700 in `_expand_sole_spread_into_fixed_slots`):
```python
if _has_kwp and _kwnames and _pos < len(_kwnames):
    _pn2 = _as_str(_kwnames[_pos])
    _has2 = gen._rt_call('int', 'mojo_dict_contains',
                         [_as_str(_kwp[1]), gen._intern_string(_pn2)])
    _bb_read2, _bb_def2, _bb_done2 = (gen._new_bb(), gen._new_bb(),
                                      gen._new_bb())
    gen._cond_goto(_has2, f"{_bb_read2}", f"{_bb_def2}")
    gen._emit_label(_bb_read2)
    # ... pop from dict by name ...
    gen._emit_label(_bb_def2)
    # ... use default ...
    gen._emit_label(_bb_done2)
```
`_kwp` is set at lines 13633-13636 from `arg_pairs[_ai]` where `arg_kinds[_ai] == 'dstar'`. `_has_kwp` is the presence flag (commit fca35dff2 fixed the unreliable `_kwp is not None` check). The crash "object is not subscriptable" at `mojo_word_subscript` (line 13359-13360 in the old path) suggests the word at `_kwp[0]` or `_kwp[1]` is not a live pair.

## Goal

Make any `funcs/28` shape that declines to this path compile and run under the self-hosted compiler with CPython's stdout and exit code, by fixing the `_kwp` read in `_expand_sole_spread_into_fixed_slots`:
- Ensure `_kwp` is correctly captured from `arg_pairs` when `arg_kinds == 'dstar'`
- Ensure `_has_kwp` flag is correctly set
- Ensure the dict value (`_kwp[1]`) is passed to `mojo_dict_contains` and `mojo_dict_pop_int`/`mojo_dict_pop_str` with correct ctypes
- Ensure the parameter name lookup (`_kwnames[_pos]`) matches the callee's fixed params

## Measured (2026-12-10, static analysis)

- The decline path is reached when `_try_lower_call_with_dict_spreads` returns `None`.
- `_expand_sole_spread_into_fixed_slots` is called from `_lower_named_call` at line 16752 (after `lower_call_args` builds `arg_pairs`).
- `arg_kinds` comes from `_source_arg_kinds(node.args, arg_pairs)` which marks `'dstar'` for `**` spreads.
- `_kwp = arg_pairs[_ai]` where `_ai` is the index of the `'dstar'` kind.
- The crash "object is not subscriptable" at `mojo_word_subscript` suggests `_kwp[0]` or `_kwp[1]` is a raw word (int64_t) not a boxed pair.
- `_has_kwp` (commit fca35dff2) is the presence flag; the old `_kwp is not None` was unreliable because `None` erases to word 0 in the compiled compiler.
- The binder's decline guards that could fire for `funcs/28`: only line 453 (unknown param names) if `_func_param_names` is empty for these callees in the self-hosted build.
- Reference path is correct: all six shapes are `SAME` under `python3 fire.py run` vs `python3`.

## Acceptance

- Any `funcs/28` shape that declines to this path runs under the self-hosted binary with `identical` verdict from `tools/selfhost_probe.py probe` and exit 0, matching CPython's output.
- Reference behaviour unchanged: `python3 fire.py run` on each shape still equals `python3`.
- The doc records, per shape, whether it was bound by name or declined, and for a decline which value `_kwp` held when its read failed — the pair, the dict, or an int word — measured on the binary, not inferred.

## Done when

New test `test_gir_selfhost_worklist_part2_part4_part3.py` (added by this part). It writes the six programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT>` on the six programs and asserts every verdict is `identical` with rc=0. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py

The self-hosted half costs seconds per program; the ~15-minute build behind `SELFHOST_OUT` is the integrator's.

## Notes

- This part is a safety net: if parts 1 and 2 fix the binder success path, no shape should reach here. But if the self-hosted compiler lacks callee metadata (param names, expected params), all shapes decline here.
- The fix must stay in `_expand_sole_spread_into_fixed_slots` (lines 13687-13700 area). Do not change the binder (parts 1/2) and the decline path in one commit.
- Measure first: run `tools/selfhost_probe.py probe -v` on each shape, add temporary stderr prints at the decline sites (binder lines 441, 451, 453, 458, 460) and at the `_kwp` read (line 13687) to print `_kwp[0]`, `_kwp[1]`, `_has_kwp`, `_kwnames`.
- If `_kwp[1]` is not a `MojoDict *` (e.g., it's an int word), the bug is in `lower_call_args`/`_source_arg_kinds` building the wrong pair for the `**` spread. Check that `'dstar'` kind is correctly assigned and the pair is `(ctype, value)` not a raw word.

## Status (2026-12-11)

Planned. No code changed. No binary available in this worktree to measure the exact failure mode. The static analysis suggests NO shape should decline, but the binary may lack callee metadata. The next worker with a built `SELFHOST_OUT` must run the probe with `-v` and temporary prints to confirm the decline reason and `_kwp` value for each shape.

## Status (2026-12-12, part3 round): the decline path fixed on the reference compiler

The six `funcs/28` shapes bind by name (parent doc, landed) and never reach
this path. What reaches it is every shape the binder declines with known
parameter names: a non-literal `*` beside the `**`, several `**` spreads
beside a non-literal `*`, and a `double` parameter. Measured on the
reference compiler (`fire.py build` + run vs CPython, 22-shape battery)
BEFORE this round, six shapes were wrong:

- `add3(*args, **kwargs)` (dict VARIABLE): printed `1041694814512` for
  CPython's `6`; the dict-literal twin (`add3(*args, **{"c": 3})`) was SAME.
  Root cause discriminated by that pair: a dict variable lowers to a word,
  so the `is_dict(_kwp[0])` gate at the `_kwp` capture returned `arg_pairs`
  unchanged and the args list / dict went in as positionals. The
  statement-level twin showed the same pointer.
- `add3(*args, **{"b": 2}, **{"c": 3})`: printed a heap pointer -- only the
  LAST `**` pair was set aside (`_dstar_at`); earlier spreads packed as
  positional elements.
- `f(**{"a": 1.5, "b": 2})` on `def f(a: float, b: int)`: printed the dict
  pointer's bits for `3` -- the binder declines `double`, and the pure-`**`
  shape then hit `if not _has_star: return arg_pairs` before ever reaching
  the `_kwp` name fill.
- `add3(*args, **[1, 2])`: printed `[1, 2, 1, 2]` for CPython's TypeError --
  the non-dict operand also fell through the `is_dict` gate untouched.

Landed (`mojo/backend_gimple/emit_calls.py`, wrapper in
`gimple_codegen.py`; the binder itself is untouched):

- `_decline_spread_dict_pair`: builds the keyword-source pair from ALL
  `**` operands in source order. A single dict-typed operand passes
  through unchanged (byte-identical GIMPLE for the shapes that already
  worked); several merge via `mojo_dict_copy` + `mojo_dict_union_spread`
  (the binder's merge: no caller dict mutated, a repeated key raises);
  a statically non-mapping operand raises CPython's "Value after ** must
  be a mapping, not X"; a word-typed operand (the dict variable) gets the
  binder's runtime `mojo_is_registered_dict` test and a cast. Presence is
  a `_have_dvar` boolean flag, never `_dvar is None` (fca35dff2's class).
- Every `dstar` pair is set aside (packing skips by kind, not by one
  index), and the parameter-name lookup now gates BEFORE any runtime dict
  work is emitted, so an unknown-names decline emits nothing new.
- Pure-`**` declines flow to the name fill (`if not _has_star` now returns
  only for binder-bound pairs). A `binder_bound` provenance flag threaded
  from `_lower_named_call` (`_spread_bound is not None`, default False for
  the statement twin's source pairs) keeps binder-produced pairs out of
  the operand cleaning: `_source_arg_kinds` aligns them 1:1 by coincidence
  (`f(**d)` on a one-parameter callee, `add3(0, *[0], **{"c": 0})`), and
  re-reading a parameter's bound pair as the spread operand would
  misbind or spuriously raise "must be a mapping" on a dict-typed
  parameter. Binder-bound pairs keep the old `is_dict` gate and return
  exactly as before.

Measured AFTER (reference compiler, memslot):

- The 22-shape battery: all SAME vs CPython (the 6 above plus controls:
  dict-literal, forwarding `wrap(*args, **kwargs)`, star-only, missing-key
  default, surplus-raise, binder-bound guards `f(**{"a": 41})` /
  `f(**{"d": {...}})` / coincidental-count `add3(0, *[0], **{"c": 0})`,
  duplicate-key-across-declining-spreads TypeError, kwonly-from-decline).
- New test `test_gir_selfhost_worklist_part2_part4_part3.py` (the doc's
  Done-when test, plus a compiler half pinning the decline shapes):
  reference 6/6, compiler 28/28 match CPython; self-hosted half FAILS with
  `SELFHOST_OUT` unset, as specified.
- Parent `test_gir_selfhost_worklist_part2_part4.py`: reference 6/6,
  compiler 28/28 (self-hosted half fails unset, as specified).
- Neighbours: `test_gir_stmt_spread_expansion.py` OK,
  `test_gir_spread_dict_midcall_listliteral.py` OK,
  `test_dict_spread_missing_required.py` 15/15,
  `test_dict_spread_unexpected_key.py` 6/6,
  `test_dict_spread_method_call.py` 12/12,
  `test_call_node_params_annotated.py` PASS.
- Behaviour-preserving where it must be: `fire.py --dump-full` `.ci` for a
  composite of the previously-working shapes (dict-literal decline,
  forwarding wrap, star-only, missing-key default, double+star,
  coincidental-count binder shape) is BYTE-IDENTICAL between the pre-fix
  tree (35ecb374c, temp worktree) and this fix (`cmp` clean) -- the
  single-dict-operand path emits no new runtime ops, as designed.
- Stdlib compile: `python3 tools/suite.py stdlib` exit 0 (`stdlib-syntax`
  PASS, peak 3.9 GB; `stdlib-dylib` is DISABLED by
  `bugs/gate-stdlib-dylib.md` on this tree, so its skip count has nothing
  to compare against). Direct `compile_stdlib.py` runs on BOTH the
  pre-fix baseline worktree and this tree: `FAILED: 0 (0 expected,
  0 unexpected)` -- U unchanged at 0.

Still open (the doc is NOT deleted):

1. **The self-hosted binary verdict** -- no binary exists: the
   sibling part2-part1 lane's `selfhost_probe.py build` failed at the gcc
   stage on 2026-12-12 (peak 16.1 GB), as the parent doc recorded for
   master tip. Next step for the integrator: build `SELFHOST_OUT` from the
   merged tree and run
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
   (its probe half covers the six shapes plus every decline shape), and
   record per shape whether it bound or declined on the binary.
2. The self-host-only variant of the original crash (`_kwp[0]`/`_kwp[1]`
   tuple-pair subscripts inside the compiled `_expand_...`) cannot be
   measured without that binary. The new helper mirrors only patterns
   already shipped in the binder (`_have_dvar` flag, typed `_call_expr`
   pairs, `_new_bb`/`_cond_goto` runtime test), but that is inference,
   not measurement -- item 1 is the measurement.
3. A decline whose callee names are unknown (`_kwnames` None) still
   returns `arg_pairs` unchanged (the dict as a positional), exactly as
   before: with no slot-aligned names there is nothing sound to bind by,
   and the fallthrough is a visible gcc arity error rather than a silent
   wrong value in the common cases. No shape in `funcs/28` hits it.

## PARKED (2026-12-13, owner directive): cold-resume state

Parked by owner directive mid-rebuild. This section is the complete
resume state. Claim `a20as-gir-selfhost-worklist-` (do not release/renew
without the parent), worktree
`work/a20as-gir-selfhost-worklist-`, branch
`work/a20as-gir-selfhost-worklist-`.

Commits on the branch (base `35ecb374c`):

- `d50b295e2` -- the decline-path fix itself: `_decline_spread_dict_pair`
  + all-`dstar` set-aside + `binder_bound` provenance flag in
  `mojo/backend_gimple/emit_calls.py` (wrapper in `gimple_codegen.py`),
  new test `test_gir_selfhost_worklist_part2_part4_part3.py`, and the
  prior round's dated Status (the section above). Binder untouched.
- `648986aea` -- `_SELFHOST_SIGS['jit_compile_and_execute']` row 6 -> 7
  slots in `gimple_codegen.py` (port of the part9 lane's measured
  root-cause fix: fire.py gained `gcc_extra_flags` as 7th parameter in
  `0380f37fa`, verified at `fire.py:1283-1284` -- 7 params, five trailing
  defaulted hence `int64_t`; the stale 6-slot row made single-unit
  self-host builds fail "conflicting types for 'jit_compile_and_execute'").
  Also adds `record_binary_shapes.py` (scratch recorder, see below).

Measured evidence (all from the `d50b295e2` round, detailed in the
Status section above): 22-shape decline battery 6-wrong -> 22/22 SAME vs
CPython on the reference compiler; new test reference 6/6, compiler
28/28; parent part2-part4 compiler 28/28; six neighbour tests green;
`--dump-full` `.ci` byte-identical pre/post fix for previously-working
shapes (baseline temp worktree `cmp`); `tools/suite.py stdlib` exit 0
with `compile_stdlib.py` verdict `FAILED: 0 (0 expected, 0 unexpected)`
on both trees.

UNVERIFIED at park time (do not trust without re-measuring):

- Commit `648986aea` (the sig-row fix) has had NO build or test run
  against it. The self-host rebuild launched with it was still
  queued/running when parked: command
  `python3 tools/memslot.py --gb 30 --minutes 240 --label a20as-gir-selfhost-worklist- -- python3 tools/selfhost_probe.py build a20as_selfhost`,
  log at `a20as_selfhost-build.log` beside that directory (in the shared
  opencode temp root). First launch attempt wedged for 13h: its memslot
  queue entry vanished from `~/.gmojo/memslot/ledger.json` (a daemon-stop
  artifact is suspected), so it could never be admitted; the worker killed
  its own verified tree (memslot pid 37761 SIGTERM; bash parent exited;
  confirmed gone) and relaunched the identical command. At park time the
  relaunched build's outcome is unknown -- check the log/binary first;
  if the memslot process is again absent from the ledger queue with no
  holder entry, it is wedged the same way: kill by exact pid after a
  `ps` tree check and relaunch.
- Machine-wide blocker at park time: memslot budget saturated by
  sibling lanes' self-host builds (two live 30 GB builds holding 60 GB,
  strict-FIFO queue ~14 tickets deep incl. two more queued 30 GB
  builds). Queue waits of hours are expected; that is the queue working
  as designed, not a stall to work around by shrinking the reservation
  (sibling-lane measured build peak was 16.1 GB under a 30 GB ceiling,
  but the gb30 command above is the prescribed one).

Exact remaining steps on resume, in order:

1. Check the relaunched build: tail the build log above; binary must
   appear as `<dir>/mojo_selfhost`. If failed/wedged, relaunch the same
   command (kill only your own verified tree by exact pid first).
2. Run `test_selfhost_sigs.py` and `python3 tools/suite.py stdlib`
   (the sig-row change touches the compiled path; neither ran against
   `648986aea`).
3. `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
   -- all three halves; the probe half covers 28 shapes. Record
   per-shape verdicts (rc + identical/DIFFERENT) in this doc.
4. `python3 record_binary_shapes.py <SELFHOST_OUT>/mojo_selfhost` --
   per-shape bound-by-name vs declined classification measured on the
   binary's own `.ci` (binder pops `mojo_dict_pop_*` vs decline-path
   `mojo_dict_get_*` + `mojo_args_extend_word`). Record the table here.
   This script is scratch: delete it before the closing commit (the
   classification is recorded in the doc; the script is not a product
   test).
5. If any shape diverges on the binary, fix at the first divergence.
   Locus: `mojo/backend_gimple/emit_calls.py` `_decline_spread_dict_pair`
   and the `_kwp` capture/read in
   `_expand_sole_spread_into_fixed_slots` (the `_has_kwp`/`_kwnames`
   gates and the `mojo_dict_get_*` fill below them), including the
   still-unmeasured self-host-only variant (tuple-pair subscripts
   `_kwp[0]`/`_kwp[1]` inside the compiled expander -- the original
   funcs/28 crash shape). Re-run steps 2-4 after any such fix; a binary
   built from a tree without the fix does not verify the fix.
6. Close-out when all 28 shapes probe `identical` rc=0: DELETE this doc
   (at park time under `bugs/xhard/`; since `0c734fd4c` it lives at
   `bugs/focus/GIR_selfhost_worklist-part2-part4-part3.md`) in the same
   commit, run `python3 tools/dangling_doc_refs.py --ratchet` until
   clean, and remove `record_binary_shapes.py` in that commit if still
   present. Otherwise leave this doc with a dated Status naming the
   measured divergence and the next step.

## Status (2026-12-13, resume lane a20n83 — planning round, build admission + colorize blocker)

Branch `work/a20n83-gir-selfhost-worklist-part2-pa`. Doc moved
`bugs/xhard/` -> `bugs/hard/` in `0c734fd4c` (rename only). **No compiler
source changed this round, and no self-hosted verdict was observed**:
no binary built from this tree exists (see gb30 facts below), so no
shape is claimed `identical`/`DIFFERENT` on the binary, and no
bound-vs-declined classification is recorded. What follows is measured
step-2 verification, a discriminated compiler-half blocker, and the
exact integrator steps.

Established this round (measured, not inferred):

- **Both parked fixes are already ancestors of HEAD** (`0a8b2438e`, the
  branch base): `git merge-base --is-ancestor` is true for both
  `d50b295e2` (the decline-path fix) and `648986aea` (the 7-slot
  `_SELFHOST_SIGS['jit_compile_and_execute']` row, present at
  `gimple_codegen.py` with 7 `int64_t` params + `_Bool` return).
- **PARKED step 1 (build log): dead end confirmed.** The relaunched
  build's log (`a20as_selfhost-build.log` beside the parked out-dir)
  ends "memcap: interrupted by signal 15" after waiting in queue; the
  out-dir is empty — no `mojo_selfhost` was ever produced by it.
- **PARKED step 2 is now DONE** (`648986aea` had no run against it at
  park time). Note: `test_selfhost_sigs.py` does not exist under that
  name; the pins are `test_selfhost_sig_types_declared.py` and the
  `test_gimple.py` handwritten-signature cases.
  - `test_selfhost_sig_types_declared.py` under gb8 memslot: PASS
    (3 struct types declared).
  - Direct arity check (`inspect.signature(fire.jit_compile_and_execute)`
    vs the `_SELFHOST_SIGS` row): row 7 params, real 7 params
    (`input_file, src, opt_flag, debug_flag, program_args, auto_gpu,
    gcc_extra_flags`) — match. (Scratch checker under `.tmp/`, not a
    product test.)
  - `python3 tools/suite.py stdlib`: exit 0 — 1 passed, 0 failed,
    1 disabled (`stdlib-dylib`, disabled under
    `bugs/gate-stdlib-dylib.md`), `stdlib-syntax` peak 4.3 GB.
- **Named test re-run this round** (`test_gir_selfhost_worklist_part2_part4_part3.py`
  under gb8 memslot, peak 1.0 GB): reference half PASS (6/6 shapes match
  CPython). Compiler half FAIL: all 28 shapes rc=1 with blank stdout.
  **Discriminated as not this bug:** a hello-world `print(1+2)` built
  the same way on this tree (build rc=0) dies identically at startup —
  `AttributeError: __dataclass_fields__` in the stdlib `colorize`
  toplevel (`_colorize_Theme_no_colors` / `_colorize_Argparse_no_colors`
  via `libmojostdlib` initialisers), before any program code runs.
  That is the compiled-dataclass `__dataclass_fields__` registration
  defect (fixed by `fbd90085e`, landed `1c1b478ff`; full `test_gimple.py`
  at the time 498 passed / 1 failed, the failure being this same startup
  death) and the `_typing_Literal` undefined-funcptr load abort
  (fixed by `9d908eda8`).
  The 2026-12-12 compiler 28/28 evidence above is prior-tree evidence,
  not re-claimed here. Until the colorize dylib defect lands, the
  compiler half (and any probe of a binary linking the same dylib)
  cannot produce a verdict about the decline path.
- **gb30 build attempt (PARKED step 1, fresh ticket): queue-stalled.**
  Launched `memslot --gb 30 --minutes 240 --label a20n83-part3-build`
  wrapping `tools/selfhost_probe.py build <absolute-out-dir>`:
  7 ahead in line, "system used 117.3 GB (cap 120.0): waiting". After
  ~4 min still 7 ahead (30 GB `a20n18-...-part7-pa`, 24 GB
  `reg-formal-ast-bridge-two-arg`, 24 GB `prooflib`, 24 GB
  `bootstrap-stage1-transitive`, 30 GB `a20n82-...-part2-pa`, 30 GB
  `a20n81-gir-part2p1p2`, plus one more), system used 117.7 GB /
  avail 10.3 GB, build dir never created. Killed own memslot pid
  36291 (SIGTERM, after `ps` tree identification) and verified it
  absent from the ledger holders and queue. Strict FIFO + the 120 GB
  system cap give no admission path in a 1-hour slice; shrinking the
  30 GB reservation is not an accepted workaround (PARKED section).
- `record_binary_shapes.py` (scratch recorder from `648986aea`) is
  still present on master, unchanged; it is deleted only in the
  close-out commit (step 6 below), per the PARKED section.
- Citations of this doc outside `bugs/xhard/` (pruned by the ratchet
  walker): none seen in `bugs/hard/`, `tools/`, or `test_*.py` this
  round, so a future deletion should be ratchet-clean zero-NEW.

Exact integrator steps remaining (in order):

1. **Sequence after the colorize dylib defect lands**
   (the compiled-dataclass `__dataclass_fields__` registration defect,
   fixed by `fbd90085e`). First re-run the hello-world control
   (`print(1+2)` via `fire.py build` + run) on the merged tree: if it
   still dies in colorize startup, compiler/probe verdicts are masked
   and are not evidence about this bug either way.
2. Build at current master when the queue admits:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label <lane> -- python3 tools/selfhost_probe.py build <absolute-out-dir>`
   (binary must appear as `<dir>/mojo_selfhost`; a sibling binary is
   not proof). If wedged (memslot pid absent from the ledger queue
   with no holder entry), kill only that verified tree by exact pid
   after a `ps` tree check and relaunch.
3. `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
   — all three halves. Record per-shape rc + `identical`/`DIFFERENT`
   verdicts in this doc (28 shapes: the six `funcs/28` shapes plus
   every decline shape), including per shape whether it bound by name
   or declined (Acceptance).
4. `python3 record_binary_shapes.py <dir>/mojo_selfhost` — the
   bound-by-name (`mojo_dict_pop_*`) vs declined (`mojo_dict_get_*` +
   `mojo_args_extend_word`) classification from the binary's own
   `.ci`. Record the table here.
5. If any shape diverges on the binary (hello-world control passing):
   fix at the first divergence, locus
   `mojo/backend_gimple/emit_calls.py` `_decline_spread_dict_pair` and
   the `_kwp` capture/read in `_expand_sole_spread_into_fixed_slots`
   (including the still-unmeasured tuple-pair subscripts
   `_kwp[0]`/`_kwp[1]` inside the compiled expander). Any compiled-path
   fix re-runs steps 2-4 plus `python3 tools/suite.py stdlib` exit 0 —
   a binary built from a tree without the fix does not verify the fix.
6. Close-out when all 28 shapes probe `identical` rc=0: DELETE this
   doc (now `bugs/focus/GIR_selfhost_worklist-part2-part4-part3.md`) in
   the same commit, run `python3 tools/dangling_doc_refs.py --ratchet`
   until clean (zero-NEW), and remove `record_binary_shapes.py` in
   that commit.

## Status (2026-12-13, lane a20n209 part1: reference classification is now a checked test)

Branch `work/a20n209-gir-selfhost-worklist-part2-pa`, base
`6f57a5122`. **Reference-side classification only; no binary verdict
is recorded and no shape is claimed `identical` on the binary.**

- New test `test_gir_selfhost_worklist_part2_part4_part3_part1.py`
  (the part1 doc's Done-when test) classifies all 28 shapes from the
  reference compiler's `python3 fire.py --dump-full` `.ci` and asserts
  the table below. Run under gb8 memslot: exit 0, peak 0.1 GB.
  `record_binary_shapes.py` deleted in the same commit; the older
  steps above that name it are superseded by the part1/part2 split
  (part2 doc: use part1's classification, not the recorder).
- Fresh pydiff: part3 `reference_half` (six `funcs/28` shapes,
  `fire.py run` vs CPython) PASS 6/6.
- Marker rule, measured: the discriminator is pop-vs-get
  (`mojo_dict_pop_` = binder fill; `mojo_dict_contains` +
  `mojo_dict_get_*` with no pop = decline `_kwp` read).
  `mojo_args_extend_word` is positional packing, present only when a
  `*` packs, and absent on the four pure-`**` declines -- the
  scratch recorder's extend-required rule read those AMBIG. Both
  pop and get together would be AMBIG (none measured).

Per-shape reference classification (28 shapes, base `6f57a5122`):

- BINDER (9): `spread_dict_var`, `empty_star_literal_plus_dict_var`,
  `dict_literal_only`, `positional_plus_dict_literal`,
  `literal_star_plus_dict_literal`,
  `positional_literal_star_dict_literal` (the six `funcs/28` shapes);
  `binder_bound_1param_pure`, `binder_bound_dict_param`,
  `binder_bound_coincide_counts` (the binder guards).
- DECLINE (17): `nonlit_star_dstar_var`, `nonlit_star_dstar_lit`,
  `pos_nonlit_star_dstar`, `nonlit_star_two_dstar`,
  `nonlit_star_dstar_str`, `forward_wrap`, `double_pure_dstar`,
  `double_pos_pure_dstar`, `double_nonlit_star_dstar`,
  `stmt_nonlit_star_dstar`, `stmt_double_pure_dstar`, `dstar_reused`,
  `nonmap_list_operand_declines_raises`, `word_nonmap_double_raises`,
  `dup_key_across_decline_spreads`,
  `nonlit_star_dstar_missing_default`, `str_kwonly_decline`.
- NEITHER (2): `star_only_nonlit` (no `**` operand; extend only);
  `surplus_pure_dstar_raises` (dict built, then "takes 3 positional
  arguments but 4 were given" TypeError raise before any fill --
  verified in its `.ci`). Neither pop nor get is emitted.

Still open, unchanged from the sections above: the self-hosted
binary verdict (steps 1-5 above, now blocked fleet-wide by
`CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`, which on master at
base `6f57a5122` has no landed fix). When that fix lands, classify
the binary `.ci` files with part1's `classify_ci` / EXPECTED table
and record rc + `identical`/`DIFFERENT` per shape here.

Build attempt (same lane, single gb30 attempt): FAILED, exit 1,
peak 18.6 GB, no `mojo_selfhost` produced. First errors verbatim
(temp paths redacted): `g++-mp-15 failed on
[<tmp>/]link_inline_module.cpp (exit 1)` --
`:374:18: error: '__mgco_contextlib__run_word_Awaiter' was not
declared in this scope`; link: undefined arm64 symbols
`__mojoasync_AsyncContextDecorator___call___inner_make_closure`
and `__mojoasync_AsyncExitStack_push_async_callback__run_make_closure`.
Note the shapes differ from the semicolon/`_clscell_*` family in
the blocker doc; recorded as measured, routed to that doc's owner,
not re-bisected here. No per-shape binary verdict exists.

## Status (2026-12-14, lane a20n413: the part3-part2 child is closed — 28/28 probe `identical` on a from-tree binary)

Branch `work/a20n413-gir-selfhost-worklist-part2-pa`, base `459602f07`
(= master at measurement time). No code touched this round
(measurement/docs only), so no compiled-path gate is owed beyond the
named test's own reference/compiler halves, which ran below.

Reconciled ancestors on this base (all `git merge-base --is-ancestor`
true): fleet green `3169f082c`, decline-path fix `d50b295e2`,
`full_arg_pairs` container fix `fda5753e9`, bounded-scan fix
`237042a19`, gcc-failures fix `0df15425b`, and the sibling
probe-identical closures `3a995d725` (part7-part2) and `71383b634`
(part7-part3 build green).

Measured fresh on this tree:

- Named test, `SELFHOST_OUT` unset, gb8: reference 6/6 PASS, compiler
  28/28 PASS (exit 1 by design at the unset probe half).
- Sole from-tree build: `tools/memslot.py --gb 30 --minutes 240`
  wrapping `python3 tools/selfhost_probe.py build <absolute-out-dir>`
  (no nested memcap): exit 0, peak 18.1 GB, `mojo_selfhost` produced.
  (An initial launch in the fleet shorthand without `python3` died
  pre-exec with exit 126 — the tool files are not executable — never
  queued or admitted and produced no binary; it is not a build attempt.)
- `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
  under gb8: exit 0 — `PASS: reference, 6 shapes`, `PASS: compiler, 28
  shapes`, `PASS: self-hosted, 28 shapes identical, rc=0`.
- Part1 classification test fresh: PASS 28 shapes (BINDER=9,
  DECLINE=17, NEITHER=2, none AMBIG), the table above.
- The binary's own `.ci` for all 28 shapes is byte-identical to the
  reference `.ci` (28/28 pairs equal), so the binary classification is
  the same table: BINDER the six funcs/28 shapes plus the three
  binder_bound_* guards; DECLINE the 17 shapes listed above; NEITHER
  `star_only_nonlit` and `surplus_pure_dstar_raises`. Per shape: rc=0,
  `identical`, no `DIFFERENT`.

The part3-part2 child doc is deleted in this commit (the closing
commit; this lane a20n413) and the SPLIT line above is repaired. This
parent doc is not deleted here: it stays for its own lane to close,
now with its binary measurement recorded.

## Status (2026-12-15, lane a20n448: reference/part1/part2 green; compiler half blocked by external ec65 string regression, discriminated)

Branch `work/a20n448-gir-selfhost-worklist-part2-pa`, base `788a8e2d0`
(= master at census, which includes the a20n442 part4-part3-part3-part3
closure `eeb3582ba`/`80470b92a`). No production code changed this round
yet. Ancestry re-verified with `git merge-base --is-ancestor` against
this base — ALL true: decline fix `d50b295e2`, 7-slot sig `648986aea`,
part3-part1 closure `f78847ec6`, fleet green `3169f082c`,
`full_arg_pairs` `fda5753e9`, bounded-scan `237042a19`, gcc-failures
`0df15425b`, sibling closures `3a995d725`/`71383b634`, a20n413 base
`459602f07` and its closing commit `a1de23823`, part3-part2 rounds 8/9
(`86ea2bbbd`, `a794b22d8`, `1e3bbaaa5`), a20n442 closure `eeb3582ba`,
and the post-a20n413 spread touches `190721e73` (method `**kwargs` slot
binds whole), `2f08bbda1`, `dbfd70abd`. Changes to
`emit_calls.py`/`gimple_codegen.py` since the a20n413 measurement base
`459602f07` are exactly those rounds plus the a20n427 interim landings
in the `459602f07..HEAD` log — which is why the binary verdict is
re-measured from this tree rather than inherited.

Measured fresh on this tree (gb8 memslot unless stated):

- Named test, `SELFHOST_OUT` unset: reference PASS 6/6 shapes match
  CPython. Compiler half FAIL with exactly ONE shape (1 of 28):
  `dict_literal_only` compiled gave `4378896192\n` rc=0 for CPython's
  `x\n` — the string printed as a raw address. The other 27 shapes,
  including every DECLINE shape and the other string shapes, match.
- **Discriminated as external, not this locus** (7-shape control
  battery, `fire.py build` + run vs CPython, gb8): `print(1 + 2)`,
  `print("x")` and positional/concat string call `label("x")` are
  SAME; `spread_int` (`add3(**{...})`) SAME; the DECLINE string shape
  `label(*parts, **{"tail": "!"})` SAME (`n-!`). But the WRITTEN-KWARG
  control with no spread at all, `label(name="x")`, prints a raw
  address (`4304807552`) exactly like `dict_literal_only` — so neither
  the binder spread path nor the `_kwp` decline read is the failing
  locus. This is verbatim the ec65f01d9 merge-resolution regression
  class recorded at `788a8e2d0` ("string values printed as raw
  addresses", 19 failures in `test_gimple.py` baseline 499 passed /
  19 failed at this base, locus `module_gen.py` vs parent2
  `b051cb759`), owned by lane a20n446
  (`CODEGEN_python_stdlib_closure_compilation`). Precise external
  block for the compiler-half locus only; the loci below do not
  depend on it.
- Part1 classification test: PASS 28 shapes (BINDER=9, DECLINE=17,
  NEITHER=2, none AMBIG) — same table as the 2026-12-14 entry.
- Part3-part2 pin test: PASS — `_kwp` scalar capture source pin
  (no local tuple-pair subscript in the compiled expander, decline
  helper returns value alone, no arg_pairs destructure) and all
  seven fake-probe selfhost-half cases behave as pinned.

Still open at this interim commit:

1. **Binary verdict on this tree** — sole gb30 fleet-form build
   (`tools/memslot.py --gb 30 --minutes 240 -- python3
   tools/selfhost_probe.py build <abs-dir>`, no nested memcap)
   admitted and running at this writing; no `identical` claim is
   made for this base until it finishes and the probe half runs
   (item: the a20n413 `identical` evidence above is for base
   `459602f07`, before rounds 8/9 and the a20n427 touches).
2. **Compiler half blocked externally** — after a20n446's ec65 fix
   lands, re-run the named test verbatim: the compiler half must go
   28/28 (sole failure today is `dict_literal_only`, exonerated
   above) and the probe half must then be reached in-file.
3. Close-out unchanged: when the Done-when test passes end-to-end
   (`SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part3.py` exit 0, 28 shapes
   `identical` rc=0 with binary classes as expected), DELETE this
   doc in the same commit, rewrite the four citers (parent SPLIT
   line, `bugs/hard/README.md` row,
   `LAND-codegen-stdlib-dylib-typing-literal` lane docs (deleted at
   their close-out, a20n458),
   sibling part1 doc's citation-only line) and run
   `tools/dangling_doc_refs.py --ratchet` to exit 0 zero-NEW.

## Status (2026-12-15, lane a20n448 final: sole gb30 build failed at link — same external ec65 block, doc stays)

The sole from-tree build for item 1 above ran in fleet form
(`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build
/Users/mrs/net/chatgpt/claude/a20-a20n448-gir-selfhost-worklist-part2-pa/build/selfhost-a20n448`,
no nested memcap, no sibling/CAS binary): **exit 1, peak 16.4 GB, no
`mojo_selfhost` produced** — the generated whole-closure object fails
to link:

    ld: symbol(s) not found for architecture arm64
    collect2: error: ld returned 1 exit status

Undefined symbols are the whole dispatch/prelude family, verbatim
from the build log: `__mojo_dispatch_asdict`, `__mojo_dispatch_fields`,
`__mojo_dispatch_getattr`, `__mojo_dispatch_is_dataclass`,
`__mojo_dispatch_repr_owned`, `__mojo_dispatch_setattr`,
`__mojo_dispatch_shallow_copy`, `__mojo_generic_elem_repr`,
`__mojo_repr_dict`/`__mojo_repr_list`/`__mojo_repr_set`, and ~55
`__mojo_elem_repr_<Node>` symbols (AssignStmt, CallExpr, FunctionDef,
GimpleGen, MojoFunction, ...). No cas.py anomaly is claimed: the
build compiled and reached the real link stage; nothing was served
from cache and `--no-cache` was not used.

Discriminated as the same external ec65 block, not this locus:

- `788a8e2d0` (this base's HEAD) already names this exact symptom as
  a20n446-scope fallout of the ec65f01d9c merge resolution: "prelude_sort
  link failure on undefined _mojo_dispatch_getattr" among the 19
  remaining `test_gimple.py` failures (baseline 499 passed / 19
  failed on this base; that count is reported, not re-run here).
  `git diff b051cb759 ec65f01d9` confirms the only compiler/runtime
  file changed by the merge resolution is
  `mojo/backend_gimple/module_gen.py` (729+/918-) — the prelude
  emission that defines/registers those dispatch symbols.
- Corroborated fleet-wide on a clean same-base tree: lane a20n449's
  gb30 build (clean tree, HEAD `bfb4c6dbd`) failed at link with the
  same undefined-symbol family (peak 16.9 GB, its own build log).
  Two independent clean trees on post-ec65 master, same link failure.
- A sibling lane's binary exists from its own modified tree
  (a20n433-instr, carrying uncommitted lane changes); it was NOT
  probed here — a sibling binary is not proof for this tree.

Therefore at this round's end: reference 6/6, part1 classification
28/28, part2 pin PASS, compiler half 27/28 with the sole failure
proven external (written-kwarg control), and the binary-probe locus
blocked before measurement by the same external ec65 regression in
its link form. No shape is claimed `identical` on a binary built
from this base (the a20n413 evidence above stands for base
`459602f07` only). The doc is NOT deleted; no production code was
changed, so no stdlib-compile delta is owed beyond the named test
halves reported above.

Exact closing sequence once a20n446's ec65 fix lands on master
(re-check ancestry of the fix against the then-base first):

1. Re-run the written-kwarg control (`label(name="x")` via
   `fire.py build` + run): it must print `x`. If it still prints an
   address, neither compiler-half nor probe verdicts on that tree
   are evidence for this doc.
2. Sole gb30 fleet-form build as above; binary must appear as
   `<abs-dir>/mojo_selfhost`.
3. `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part3.py` verbatim —
   expect reference 6/6, compiler 28/28, self-hosted 28 shapes
   `identical` rc=0 with binary .ci classes matching part1's
   EXPECTED (the test prints the per-shape record).
4. On exit 0: DELETE this doc in the same commit, fix the four
   citers named in the interim Status above, run
   `python3 tools/dangling_doc_refs.py --ratchet` to exit 0
   zero-NEW. If any shape diverges at step 3, fix at the first
   divergence in `emit_calls.py` (`_decline_spread_dict_pair` /
   `_kwp` capture-read) and re-run steps 2-3.

## Status (2026-12-15, lane a20n461 interim: ancestry + written-kwarg control green; gb30 build next)

Branch `work/a20n461-gir-selfhost-worklist-part2-pa`, base
`dc5c085f8` (= master at spawn). No production code changed.

- **Step 1 (ancestry re-check):** `git merge-base --is-ancestor
  f08ffd1dd HEAD` is TRUE — a20n446's ec65 fix `f08ffd1dd`
  ("ec65 regression family cleared") is on this base, as is
  `ec65f01d9`. Parent verified upstream: `test_gimple` 517/0 +
  header scan 102/0 (spawn brief).
- **Step 2 (written-kwarg control): PASS.** `label(name="x")`
  (`def label(name, sep="", tail=""): return name + sep + tail`),
  `fire.py build` + run under gb8 memslot (`.tmp/a20n461_control/`):
  peak 1.1 GB, build rc=0, compiled exe prints `x` rc=0 — exactly
  CPython's output. a20n448 measured a raw address (`4304807552`)
  for this same control pre-fix; the external ec65 block on the
  compiler half is cleared on this base (no bisect needed).
- **Citers re-checked on this base** (for step 5, after a green
  build): parent `bugs/focus/GIR_selfhost_worklist-part2-part4.md`
  line 1 SPLIT line still names part3 open; `bugs/hard/README.md`
  line 43 still carries the row; LAND doc line 36 still lists this
  path among conflicting files. The sibling part1 doc named in
  a20n448's interim entry no longer exists under `bugs/` (only
  this doc matches `GIR_selfhost_worklist-part2-part4-part3*`), so
  that fourth citer is already repaired. No `tools/suite.py`
  registration references this doc (no `disabled=` switch to flip).
- **Next, in flight at this commit:** sole gb30 fleet-form build
  (`tools/memslot.py --gb 30 --minutes 240 -- python3
  tools/selfhost_probe.py build <abs-out-dir>`, no nested memcap,
  no sibling/CAS binary), then step 4 verbatim. If the build is
  still link-red with the a20n448 signature, this doc records it
  verbatim and stays; no `identical` claim is made from a sibling
  binary.

## Status (2026-12-15, lane a20n461 final: compiler half 28/28; sole gb30 build gcc-red on a NEW external signature — doc stays)

Steps 1-2 of the closing sequence are green (interim entry
above). Steps 3-5 cannot complete: the sole from-tree build
produced no binary, at the gcc compile stage (not the link stage
a20n448 measured). Recorded verbatim; no shape is claimed
`identical` on a binary from this base, and no sibling/CAS binary
was probed.

- **Step 3 build (measured):** fleet form
  (`python3 tools/memslot.py --gb 30 --minutes 240 --label
  a20n461-part3-build -- python3 tools/selfhost_probe.py build
  /Users/mrs/net/chatgpt/claude/a20-a20n461-gir-selfhost-worklist-part2-pa/build/selfhost-a20n461`,
  no nested memcap, no `--no-cache`): **exit 1, peak 17.8 GB**
  (ceiling 30.0), no `mojo_selfhost` produced (out dir empty),
  log `build/selfhost-a20n461-build.log` in this worktree
  (610,630 lines). First gcc errors verbatim:

      mojo/middle/rt_call.py:457:13: error: conflicting types for
      'mojo_backend_gimple_emit_infra__emit_cf_6b5e66'; have
      'void(void *, char *, char *, char *, int64_t)'
      note (emit_resolve.py:84): previous declaration ... with
      type 'void(GimpleGen *, char *, char *, char *, int64_t)'

  Counted from the log: **415 gcc error lines, all 415
  `conflicting types`, 233 distinct symbols** (top files:
  `emit_infra.py` 73, `valueinfo.py` 61, `funcs_shared.py` 42,
  `summarize.py` 33, `ownership_destruct.py` 30). Zero lines
  starting `ld:`, zero `collect2:` — the build died at gcc
  compile, before any link; the a20n448 undefined
  `__mojo_dispatch_*` link family appears only inside source
  comments in the log. Spread helpers are merely among the 233
  (`_expand_sole_spread_into_fixed_slots_62e585`,
  `_try_lower_call_with_dict_spreads_8ab138`,
  `_spread_default_value_a39f3a`, ...). No cas.py anomaly is
  claimed: the real gcc stage ran on generated C and `--no-cache`
  was not used.

- **Discriminated as external to this locus:**
  - Base includes the fix: `git merge-base --is-ancestor
    f08ffd1dd HEAD` re-verified TRUE at final HEAD. Code diff vs
    spawn base `dc5c085f8` is doc-only (this lane's interim
    commit), so the build input is master code.
  - Since `f08ffd1dd`, the compiler diff in
    `mojo/backend_gimple/` + `mojo/middle/` is exactly two small
    hunks (`emit_calls.py` slice-receiver free +11,
    `emit_methods.py` `d.pop` same-domain default +14) — measured
    by `git diff`; neither touches cross-TU signature spelling.
    (Inference beyond that diff is labelled as such.)
  - The pattern is the importer-vs-home spelling class:
    importer declarations spell the first parameter `void *`,
    home declarations spell it `GimpleGen *`, for the same
    mangled name. The upgrade machinery is
    `funcs_shared._upgrade_home_struct_params`
    (`mojo/middle/funcs_shared.py:3184`), which rewrites a
    word/`void *` importer slot only when the parameter
    annotation is a string naming a struct declared in the home
    module. The 2026-12-14 gir-hr entry in
    `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md)` fixed two symbols of
    this class (`push_emit_frame`/`restore_func_state`) through
    that same function; the remaining 233 are that family's
    residue, owned by the self-host-build machinery, not by the
    `_kwp` decline read in `emit_calls.py`.

- **Step 4 halves that can run (gb8 memslot unless stated):**
  - Named test, `SELFHOST_OUT` unset: `PASS: reference, 6 shapes`
    and **`PASS: compiler, 28 shapes match CPython`** (peak
    1.0 GB; exit 1 only at the by-design unset probe half).
    a20n448's sole compiler failure (`dict_literal_only` raw
    address) is cleared, consistent with the step-2 control.
  - Part1 classification: PASS 28 shapes (BINDER=9, DECLINE=17,
    NEITHER=2, none AMBIG), peak 0.1 GB.
  - Part3-part2 pin: PASS (`_kwp` scalar capture source pin and
    all seven fake-probe selfhost-half cases), peak 0.0 GB.

- **Exact remaining steps:** when the self-host whole-program
  `conflicting types` family lands on master (re-check ancestry
  first), re-run step 2's control, the sole gb30 fleet-form
  build, then the Done-when test verbatim with `SELFHOST_OUT`
  (expect reference 6/6, compiler 28/28, self-hosted 28 shapes
  `identical` rc=0, binary .ci classes = part1 EXPECTED). On
  exit 0 only: DELETE this doc in the same commit, fix the three
  live citers (parent part2-part4 SPLIT line, `bugs/hard/README.md`
  row, LAND doc line 36 — re-check existence then), and run
  `tools/dangling_doc_refs.py --ratchet` to zero-NEW. If any
  shape diverges on the binary, fix at the first divergence in
  `emit_calls.py` (`_decline_spread_dict_pair` / `_kwp` read).

## Status (2026-12-15, lane a20n472 final: control/compiler/part1/part2/test_gimple green; sole gb30 build gcc-red on external _is_instance errors, pre-probe — doc stays)

Branch `work/a20n472-gir-selfhost-worklist-part2-pa`, base
`63123f506` (= master at spawn). No production code changed.

- **Step 1 (ancestry):** `git merge-base --is-ancestor` TRUE for
  `f08ffd1dd` (ec65 fix), `ec65f01d9`, `c4450e721`
  (prototype-spelling; gb30 links rc=0 at its tree recorded by
  a20n464 `4c96934fb`, not re-measured here), `5d2dab269`,
  `4c96934fb`, `c26b48cdf`. **a20n470's registration-ctor fix
  checked first, as briefed:** branch tip `ac0b60267`
  ("mojo_set_copy dispatches on runtime kind; GimpleGen
  None-sentinel params unannotated", 2026-12-15 05:48) is NOT an
  ancestor of HEAD (it is 1 commit ahead of HEAD on
  `work/a20n470-gir-selfhost-compiled-output-d`); its own commit
  message records its gb30 repro/probes still owed. The known
  ctor-probe wall was therefore neither reached nor cleared on
  this base.
- **Step 2 (written-kwarg control): PASS.** `label(name="x")`
  (`def label(name, sep="", tail=""): return name + sep + tail`),
  `fire.py build` + run under gb8 memslot: peak 1.1 GB, build
  rc=0, compiled exe prints `x` rc=0 — exactly CPython.
- **Step 3 (sole gb30 build): FAIL at gcc compile, before
  link/probe.** Fleet form (`python3 tools/memslot.py --gb 30
  --minutes 240 --label a20n472-part3-build -- python3
  tools/selfhost_probe.py build
  /Users/mrs/net/chatgpt/claude/a20-a20n472-gir-selfhost-worklist-part2-pa/build/selfhost-a20n472`,
  no nested memcap, no `--no-cache`, no sibling/CAS binary):
  **exit 1, peak 17.8 GB** (ceiling 30.0), no `mojo_selfhost`
  produced (out dir empty), log
  `build/selfhost-a20n472-build.log` in this worktree (608,721
  lines; head is the whole-closure gcc stderr dump,
  `Compilation failed:` per `fire.py:1487`). Counted from the
  log: exactly **7 real `error:` diagnostics, 1 distinct
  message**, first verbatim:
  `myinterpreter.py:4706:58: error: passing argument 3 of
  'myinterpreter_Interpreter__is_instance' makes pointer from
  integer without a cast [-Wint-conversion]` (sites 4706:58,
  4706:60, 4752:65, 4775:61 x2, 4775:65, 6061:61; notes expect
  `char *`, argument is `int64_t`). Zero `ld:`/`collect2:` lines;
  no conflicting-types diagnostic (every such grep hit is a
  source-context line). So neither a20n461's 415-conflicting-types
  family nor the a20n470 ctor-probe family was reached: the
  build died at C compile. No cas.py anomaly is claimed.
- **Discriminated as external to this locus:** the error symbol
  is `myinterpreter_Interpreter__is_instance` (home def
  `myinterpreter.py:8110`); the call sites blame to long-landed
  commits (e.g. `c93c3b041`, 2026-07-16); no error names the
  `emit_calls.py` decline path or any spread helper. Between
  `c4450e721` and HEAD (82 commits) `myinterpreter.py` changed
  only in `4d0b2cd6c`, which contains no `_is_instance` change.
  (Inference, labelled as such: intervening codegen signature
  inference changed erased-receiver string-argument typing at
  these calls.) Not fixed here: this lane is doc-only
  quick-close.
- **Step 4 halves that can run:** Done-when test with
  `SELFHOST_OUT` unset (gb8): `PASS: reference, 6 shapes` and
  `PASS: compiler, 28 shapes match CPython` (exit 1 only at the
  by-design unset probe half; the verbatim `SELFHOST_OUT` run
  was not made — no binary exists to point it at). Part1
  classification PASS 28 shapes (BINDER=9, DECLINE=17,
  NEITHER=2, none AMBIG). Part2 pin PASS (`_kwp` scalar
  capture/read source pin and all seven fake-probe
  selfhost-half cases). `test_gimple.py` fresh (gb8):
  `Results: 528 passed, 0 failed`, peak 1.1 GB — delta zero
  versus the cited 528/0 baseline, re-measured here.

Disposition: **doc STAYS; citers untouched** (re-verified live:
parent `bugs/focus/GIR_selfhost_worklist-part2-part4.md` line 1
SPLIT, `bugs/hard/README.md` line 43, and the LAND typing-literal
step-7 docs' line 36 (those docs deleted at the a20n458 close-out
9971c949d, factory pin green — citation now names the closing
commit); no `tools/suite.py` registration names this doc). No
shape is claimed `identical` on a binary from this base.

Exact closing sequence (re-check ancestry of both fixes first):

1. The `_is_instance` gcc-error family lands on master AND
   a20n470's `ac0b60267` (or its landed successor) is an
   ancestor of the then-base.
2. Re-run the written-kwarg control: it must print `x`.
3. Sole gb30 fleet-form build as step 3 above; binary must
   appear as `<abs-dir>/mojo_selfhost`.
4. `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part3.py` verbatim —
   expect reference 6/6, compiler 28/28, self-hosted 28 shapes
   `identical` rc=0, binary .ci classes = part1 EXPECTED. If
   probes are `DIFFERENT` on missing registration ctors, that
   locus is a20n470's: record verbatim and stop, do not fix here.
5. Only on exit 0: DELETE this doc in the same commit, fix the
   three citers above (re-check existence then), and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, lane a20n500 quick-close: briefed walls ancestry-checked on master; fresh gb8 blocked by a NEW external _mojo_dup dylib-load wall — doc stays, no gb30 burned)

Branch `work/a20n500-gir-selfhost-worklist-part2-pa`, base
`9569ee8ce` (= master at spawn). No production code changed.

**Ancestry re-checked (twice: at spawn and again immediately before
the build decision, after fetching `../mojo-swe` master):**

- `_fwg_children` fix `1bc63a1c6` (+ land `2e0a3be96`): ancestor of
  HEAD and of current master — LANDED, as briefed.
- gen_module int-len: follow-ons beyond `1bc63a1c6` on the a20n493
  branch now EXIST and have landed on master during this session:
  locus2 `38352a9bb` ("_mkrf_round memo reads by presence...
  TypeError int has no len on every defining program") and locus3
  `576045936` (".get()-bound is-None ... len(int) crash in
  _mkrf/rt_call"), landed as `1cf9c3fa6`. The land message records
  "lane continues, fixed3 rebuild in flight": int-len is
  dispositioned at reference level, the a20n493 binary-rebuild
  verdict is still owed — not cleared here.
- emit_loops char* int-conversion ×13 wall (a20n499 measured at
  `b44d5772e`): `emit_loops.py` has ZERO commits in
  `b44d5772e..9569ee8ce` and ZERO in `9569ee8ce..1cf9c3fa6`
  (the range touches `emit_exprs.py`/`module_gen.py` only). The
  wall STANDS unaddressed on current master `1cf9c3fa6`; owner
  lane a20n493 briefed. Per the brief, no gb30 build was burned.

**Fresh gb8 measurements on this tree (base `9569ee8ce`):**

- Named test, `SELFHOST_OUT` unset: `PASS: reference, 6 shapes
  match CPython`. Compiler half: all 28 shapes rc=-6 with blank
  stdout — every compiled exe aborts at startup. The briefed
  expectation (control prints `x`, compiler 28/28) is NOT met.
- Written-kwarg control `label(name="x")`: `fire.py build` rc=0
  (peak 1.1 GB) but the exe dies before any program code:
  `dyld: symbol not found in flat namespace '_mojo_dup'`,
  rc=134 (CPython prints `x`).
- Discriminated as a NEW external wall, whole-dylib load abort,
  upstream of every spread shape: `nm -u` on
  `build/libmojostdlib.arm64.dylib` shows `_mojo_dup` undefined;
  no HEAD source defines it (`git grep mojo_dup` empty over
  py/c/h; the `std.sys._libc` dup-wrapper family is named at
  `emit_infra.py:1954`). CAS was suspected mid-round (deleting
  the artifact, the builder CAS-re-served an identical blob) but
  is CLEARED: one sanctioned `--no-cache` genuine rebuild (254
  modules, peak 3.3 GB, under gb8) reproduced the identical
  undefined `_mojo_dup` and the identical control abort
  (rc=134). Root is in HEAD sources, not the cache. The
  `9569ee8ce..1cf9c3fa6` range contains no libc/dup change, so
  the wall presumably stands on current master too (inference,
  labelled as such; measured at this base).

Disposition: **doc STAYS; citers untouched.** Re-verified live:
parent `bugs/focus/GIR_selfhost_worklist-part2-part4.md` line 1
SPLIT and `bugs/hard/README.md` row (now line 41; brief said 43);
no live LAND citer (LAND typing-literal docs deleted at
`9971c949d`, grep clean); no `tools/suite.py` registration names
this doc. No shape is claimed `identical` on a binary from this
base; no gb30 build was run (emit_loops wall stands on the
re-checked master, and any binary would meet the `_mojo_dup`
load abort on this tree).

Exact closing sequence (re-check ancestry of all three fixes
against the then-master first): (1) a20n493's emit_loops ×13 fix
landed AND its int-len fixed-rebuild binary verdict recorded,
AND the `_mojo_dup` dylib-load wall fixed at its locus;
(2) written-kwarg control prints `x`; (3) sole gb30 fleet-form
build, binary at `<abs-dir>/mojo_selfhost`; (4) Done-when test
verbatim with `SELFHOST_OUT` — reference 6/6, compiler 28/28,
self-hosted 28 shapes `identical` rc=0; (5) only on exit 0:
DELETE this doc, fix the two live citers above (re-check then),
`tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, lane a20n505 quick-close: _mojo_dup cleared fresh — control `x`, compiler 28/28; emit_loops ×13 and int-len fixed4 verdict still stand, no gb30 burned)

Branch `work/a20n505-gir-selfhost-worklist-part2-pa`, base
`a7e7ae49a` (= master at spawn and again at the pre-build
re-check: `git fetch mainrepo master` FETCH_HEAD == HEAD both
times). No production code changed.

**Ancestry re-checked first (and again immediately before the
build decision):**

- `_mojo_dup` fix `f08fd5e7d`, landed `a7e7ae49a`: ancestor of
  HEAD — CLEARED, as briefed (fresh proof below).
- emit_loops char* ×13 wall (a20n499 measured at `b44d5772e`):
  `mojo/backend_gimple/emit_loops.py` has ZERO commits in
  `b44d5772e..HEAD` and in `b44d5772e..FETCH_HEAD` (master) —
  the wall STANDS unaddressed.
- int-len: lane a20n493's branch tip `85bff83a3` (locus4) IS an
  ancestor of HEAD (loci 1-4 `1bc63a1c6`/`38352a9bb`/`576045936`/
  `85bff83a3` and interim land `dee12e47b` all ancestors; HEAD
  is 116 ahead, 0 behind the tip). But the fixed4 binary-rebuild
  verdict is still OWED: the a20n493 worktree is clean at
  `85bff83a3`, `build/selfhost-a20n493-fixed4/` is empty, and
  its build log is 2 lines (memslot wait + memcap header only,
  no binary, no verdict); the git log records nothing past
  `dee12e47b`'s "fixed4 building". (The fixed3 binary in that
  worktree is from the pre-locus4 tree, exit 0/peak 17.1 GB per
  its log, with no probe verdict recorded — not a master-tree
  verdict, and a20n499's sole master gb30 at `b44d5772e` died
  pre-probe at the emit_loops gcc stage.) Not cleared.

**Fresh gb8 measurements on this tree:**

- Written-kwarg control `label(name="x")`: `fire.py build` rc=0
  (peak 1.1 GB), compiled exe prints `x` rc=0 — exactly CPython.
  (a20n500 measured the dyld `_mojo_dup` rc=134 abort and a raw
  address here pre-fix; both gone.)
- Named test, `SELFHOST_OUT` unset: `PASS: reference, 6 shapes
  match CPython`, `PASS: compiler, 28 shapes match CPython`
  (peak 0.1 GB; exit 1 only at the by-design unset probe half).
  The briefed expectation (control `x`, compiler 28/28) is met.

Disposition: **doc STAYS; citers untouched; NO gb30 build was
run** (both remaining walls stand on the twice-re-checked
master). Re-verified live: parent
`bugs/focus/GIR_selfhost_worklist-part2-part4.md` line 1 SPLIT
and `bugs/hard/README.md` line 41; no `tools/suite.py`
registration names this doc. No shape is claimed `identical`
on a binary from this base.

Exact closing sequence (re-check ancestry of both fixes
against the then-master first): (1) an emit_loops ×13 fix
landed AND the int-len fixed-rebuild (fixed4 or successor)
binary verdict recorded on a master tree; (2) written-kwarg
control prints `x` (green on `a7e7ae49a`, re-run then);
(3) sole gb30 fleet-form build
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-dir>`), binary at
`<abs-dir>/mojo_selfhost`; (4) Done-when test verbatim with
`SELFHOST_OUT` — reference 6/6, compiler 28/28, self-hosted
28 shapes `identical` rc=0, binary .ci classes = part1
EXPECTED; (5) only on exit 0: DELETE this doc, fix the two
live citers above (re-check then),
`tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, lane a20n671 census vs HEAD c22d601e8: emit_loops CLEARED; ONE new n542 follow-on committed but unlanded, print-sep + subscriptable walls stand on master — doc stays)

Branch `work/a20n671-gir-selfhost-worklist-part2-pa`, base
`c22d601e8` (= fetched master `FETCH_HEAD` at census;
`HEAD..FETCH` and `FETCH..HEAD` both 0). No production code
changed. Census committed first, before any test run, per
brief. Read-only git only on the sibling tree/branch.

- **SPLIT children vs HEAD:** this doc (part2-part4-part3)
  PRESENT; part3-part1 and part3-part2 child docs ABSENT.
  Closings are ancestors of HEAD: `f78847ec6` (part3-part1,
  probe-identical) and `a1de23823` (a20n413 part3-part2,
  28 shapes probe identical, doc deleted). Live citers of
  this doc: parent `GIR_selfhost_worklist-part2-part4.md`
  line 1 SPLIT (still names part3 open) and
  `bugs/hard/README.md:41` row; `tools/suite.py` grep 0 (no
  `disabled=` switch names this doc). Ratchet pre-check:
  rc0, zero-NEW.
- **n542 ancestry checked FIRST — tip MOVED during this
  session:** first check tip was exactly `dc2381982`
  (0 beyond); the sibling lane then committed
  `29375ac8e` and recreated it tree-identical as
  `1d3fba2a5` ("erased-None decline tests at three loci
  (BinOp fold, refuse pass, tsolve mul_of)", parent
  `dc2381982`, 0-line tree diff between the two hashes).
  At census: exactly 1 commit beyond `dc2381982`, 1 unique
  vs HEAD and vs FETCH, ancestor of NEITHER — committed on
  the sibling branch only, NOT landed on master. Its
  message claims build6-binary verification (q1/t5/q4 and
  the minimal refuse repro IDENTICAL); that is
  sibling-tree evidence, not a master verdict.
- **emit_loops ×13: CLEARED.** `dc2381982` (pin
  `_gen_for_list` return -> int, the sole ×13 fix) is an
  ancestor of HEAD/FETCH via `abf8ed030`. Master's later
  emit_loops touch `b78cb6562` is discriminated unrelated:
  a proven-int `is-None` fold in `_gen_for_range` (86-line
  emit_loops diff, 0 `_gen_for_list` hits), not a
  remaining-family fix. emit_loops commits in
  `b44d5772e..FETCH` are `dc2381982`, `b78cb6562`, and
  merge `3a4250f47` only.
- **Remaining walls on HEAD/master (= FETCH):**
  - BinOp-left-drop rc0 diffs: `_eci` presence site
    `mojo/middle/comptime.py:2237` still reads
    `v = bindings.get(node.name)` at HEAD/FETCH (presence
    form only in unlanded `1d3fba2a5`).
  - refuse-multi-slot coro misfire (funcs/26+g rc1):
    `mojo/middle/coro.py:1736,1744` still
    `if callee is not None:` at HEAD/FETCH (truthiness
    only in unlanded `1d3fba2a5`); DBG53 traces 0 hits in
    committed `.py` at HEAD/FETCH/tip.
  - print-separator/`_slit` rc0 family (funcs/41/43,
    a20n620 DIFFERENT): `dc2381982..FETCH` diff over
    emit_calls/emit_exprs/module_gen has 0 `_slit` hits;
    no locus fix in range.
  - q4 tsolve segv: `mojo/tsolve/solve.py:352,356` still
    `if rep is not None:` at HEAD/FETCH (truthiness only
    in unlanded `1d3fba2a5`).
  - subscriptable/unpack remainders incl.
    `_async_value_api` truthiness site
    `mojo/backend_gimple/module_gen.py:8594-8595`
    (`if _aapi is not None:`) unchanged at
    HEAD/FETCH/tip — the queued fix is still only the
    sibling tree's uncommitted `module_gen.py` edit
    (sole dirty path in its read-only status at census).
  - Corroboration: diff `dc2381982..FETCH` over
    comptime/coro/tsolve is 0 lines; compiled-output doc
    (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md`) has 0
    commits in `dc2381982..FETCH`.

Disposition at census: doc STAYS; walls stand on this
base. Fresh reference-half measurements and the final
build decision follow in the next Status entry (sole gb30
burned only if a pre-decision re-check shows every wall
landed on master).

## Status (2026-12-15, lane a20n671 final: fresh gb8 reference/compiler/pins green; walls re-checked pre-decision and STAND on master — NO gb30 burned, doc stays)

No production code changed (census + this entry only).

**Fresh gb8 measurements on this tree** (`tools/memslot.py
--gb 8` unless stated):

- Main test `test_gir_selfhost_worklist_part2_part4_part3.py`,
  `SELFHOST_OUT` unset: `PASS: reference, 6 shapes match
  CPython`, `PASS: compiler, 28 shapes match CPython`
  (peak 1.1 GB; exit 1 only at the by-design unset
  self-hosted probe half).
- Part1 structural classification pin
  (`..._part3_part1.py`): PASS 28 shapes (BINDER=9,
  DECLINE=17, NEITHER=2, none AMBIG), peak 0.1 GB.
- Part2 structural pin (`..._part3_part2.py`): PASS
  (`_kwp` scalar capture/read source pin, all
  fake-probe cases incl. correct/wrongclass/ambig/
  missing/different/noci/badutf8 behave as pinned),
  peak 0.0 GB.

**Pre-decision re-check (immediately before the build
decision, fetching `mainrepo master` again):** master had
moved `c22d601e8..255c50618`; the n542 tip was still
exactly `1d3fba2a5`, still NOT an ancestor of FETCH
(1 unique: the three-loci commit). Every locus re-read at
the new FETCH was unchanged: `comptime.py:2237`
`bindings.get`, `coro.py:1736,1744` `callee is not None`,
`tsolve/solve.py:352,356` `rep is not None`,
`module_gen.py:8594-8595` `_aapi is not None`; sibling
tree read-only status still showed only the uncommitted
`module_gen.py` edit. emit_loops `dc2381982` remains an
ancestor of FETCH.

**NO gb30 build was burned — justified explicitly:** a
binary built from this tree would contain none of the
three unlanded `1d3fba2a5` fixes, not the queued
`module_gen.py` `_async_value_api` fix, and no print-sep/
`_slit` locus fix; it would only re-measure the a20n620
RED (funcs/41/43 print-sep family, DIFFERENT on the
rc0-linked binary) and the a20n619 corpus RED families
(BinOp-left-drop rc0 diffs, refuse-multi-slot rc1,
q4 rc139) on a binary that links rc0 — it cannot yield
the Done-when 28-shapes `identical` verdict for this doc,
and a sibling-built binary is not proof for this tree
(the sibling's build6 verification in `1d3fba2a5`'s
message is its own tree's evidence). No `--no-cache` was
used anywhere this round.

**Disposition: doc STAYS; citers untouched** (parent
SPLIT line 1, `bugs/hard/README.md:41`, re-verified at
census; suite grep 0). No shape is claimed `identical`
on a binary from this base (the a20n413 evidence above
stands for base `459602f07` only).

Exact closing sequence (re-check ancestry of every fix
against the then-master first):

1. `1d3fba2a5` (or its landed successor) is an ancestor
   of master AND the `module_gen.py` `_async_value_api`
   truthiness fix (8594-8595 site) is committed and
   landed AND the print-sep/`_slit` family disposition
   is landed/recorded by its owner lane.
2. Sole gb30 fleet-form build (`python3
   tools/memslot.py --gb 30 --minutes 240 -- python3
   tools/selfhost_probe.py build <abs-dir>`, no nested
   memcap, no `--no-cache`); binary at
   `<abs-dir>/mojo_selfhost`.
3. `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part3.py`
   verbatim — expect reference 6/6, compiler 28/28,
   self-hosted 28 shapes `identical` rc=0, binary .ci
   classes = part1 EXPECTED.
4. Only on exit 0: DELETE this doc in the same commit,
   fix the two live citers above (re-check then), run
   `python3 tools/dangling_doc_refs.py --ratchet` to
   zero-NEW. If any shape diverges, fix at the first
   divergence (`emit_calls.py` `_decline_spread_dict_pair`
   / `_kwp` capture-read) and re-run steps 2-3.

## Status (2026-12-15, lane a20n681 census vs HEAD 1f27ba764: 1d3fba2a5 still unlanded (tip exact, 0 beyond), emit_loops CLEARED, remaining walls stand on master — doc stays)

Branch `work/a20n681-gir-selfhost-worklist-part2-pa`, base
`1f27ba764` (= fetched master `FETCH_HEAD` at census;
`HEAD..FETCH` and `FETCH..HEAD` both 0 after
`git fetch mainrepo master`). No production code changed.
Census committed first, before any test run, per brief.
Read-only git only on the sibling tree/branch (branch ref
only; sibling tree/processes not inspected or touched).

- **SPLIT children vs HEAD:** this doc (part2-part4-part3)
  PRESENT; part3-part1 and part3-part2 child docs ABSENT.
  Closings are ancestors of HEAD: `f78847ec6` (part3-part1,
  probe-identical) and `a1de23823` (a20n413 part3-part2,
  28 shapes probe identical, doc deleted); parent
  part4-part1/part2 closings `ccde47e27`/`51467edc4` also
  ancestors. Live citers of this doc: parent
  `GIR_selfhost_worklist-part2-part4.md` line 1 SPLIT
  (still names part3 open) and `bugs/hard/README.md:41`
  row; `tools/suite.py` grep 0 (no `disabled=` switch
  names this doc). Ratchet pre-check (gb8): rc0, zero-NEW
  (539 `bugs/`-prefixed / 90 bare, all at/below baseline).
- **n542 ancestry checked FIRST — still unlanded, no
  successor:** `git merge-base --is-ancestor 1d3fba2a5
  HEAD` and vs `FETCH_HEAD` both FALSE. Branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `1d3fba2a5` (0 commits beyond it, 1 unique vs
  HEAD/FETCH, 422 behind FETCH, parent `dc2381982`;
  `comptime.py`/`coro.py`/`tsolve/solve.py` +46/-8,
  three erased-None loci: BinOp fold q1/t5, refuse pass
  ×104, tsolve q4). No NEW commits beyond `1d3fba2a5`
  exist on that branch at census. Its build6-binary
  verification claim (per brief: identical on its build6)
  is sibling-tree evidence, not a master verdict; the
  subscript `_aapi` fix is still only in-tree awaiting
  its build7 round per brief, not in `1d3fba2a5`.
- **emit_loops ×13: CLEARED.** `dc2381982` (pin
  `_gen_for_list` return -> int) is an ancestor of
  HEAD/FETCH via `abf8ed030`; master's later emit_loops
  touch `b78cb6562` discriminated unrelated (proven-int
  `is-None` fold in `_gen_for_range`; 86-line emit_loops
  diff, 0 `_gen_for_list` hits). emit_loops commits in
  `b44d5772e..FETCH` are `dc2381982`, `b78cb6562`, and
  merge `3a4250f47` only.
- **Remaining walls on HEAD/master (= FETCH):**
  - BinOp-left-drop rc0 diffs: `_eci` presence site
    `mojo/middle/comptime.py:2237` still reads
    `v = bindings.get(node.name)` at HEAD/FETCH
    (presence form only in unlanded `1d3fba2a5`).
  - refuse-multi-slot coro misfire (funcs/26+g rc1):
    `mojo/middle/coro.py:1736,1744` still
    `if callee is not None:` at HEAD/FETCH (truthiness
    only in unlanded `1d3fba2a5`); DBG53 traces 0 hits
    in the `dc2381982..FETCH` diff over the wall files.
  - print-separator/`_slit` rc0 family (funcs/41/43):
    `dc2381982..FETCH` diff over
    emit_calls/emit_exprs/module_gen/comptime/coro/
    tsolve has 0 `_slit`/`DBG53`/`_eci`/`_aapi` hits;
    no locus fix in range.
  - q4 tsolve segv: `mojo/tsolve/solve.py:352,356`
    still `if rep is not None:` at HEAD/FETCH
    (truthiness only in unlanded `1d3fba2a5`).
  - subscriptable/unpack remainders incl.
    `_async_value_api` truthiness site
    `mojo/backend_gimple/module_gen.py:8594-8595`
    (`if _aapi is not None:`) unchanged at
    HEAD/FETCH (untouched by `1d3fba2a5`, whose diff is
    comptime/coro/tsolve only).
  - Corroboration: diff `dc2381982..FETCH` over
    comptime/coro/tsolve is 0 lines; compiled-output
    doc has 0 commits in `dc2381982..FETCH`.

Disposition at census: doc STAYS; walls stand on this
base. Fresh reference-half measurements and the final
build decision follow in the next Status entry (sole gb30
burned only if a pre-decision re-check shows every wall
landed on master).

## Status (2026-12-15, lane a20n681 final: fresh gb8 reference/compiler/pins green; walls re-checked pre-decision and STAND on master bcac88e64 — NO gb30 burned, doc stays)

No production code changed (census `3a59122bc` + this
entry only).

**Fresh gb8 measurements on this tree** (`tools/memslot.py
--gb 8` unless stated; census base `1f27ba764`):

- Main test `test_gir_selfhost_worklist_part2_part4_part3.py`,
  `SELFHOST_OUT` unset: `PASS: reference, 6 shapes match
  CPython`, `PASS: compiler, 28 shapes match CPython`
  (peak 1.1 GB; exit 1 only at the by-design unset
  self-hosted probe half).
- Part1 structural classification pin
  (`..._part3_part1.py`): PASS 28 shapes (BINDER=9,
  DECLINE=17, NEITHER=2, none AMBIG), peak 0.1 GB.
- Part2 structural pin (`..._part3_part2.py`): PASS
  (`_kwp` scalar capture/read source pin, all
  fake-probe cases incl. correct/wrongclass/ambig/
  missing/different/noci/badutf8 behave as pinned),
  peak 0.0 GB.

**Pre-decision re-check (immediately before the build
decision, fetching `mainrepo master` again):** master had
moved `1f27ba764..bcac88e64` (two unrelated land commits);
the n542 tip was still exactly `1d3fba2a5`, still NOT an
ancestor of FETCH (1 unique: the three-loci commit,
0 commits beyond `1d3fba2a5` on its branch). Every locus
re-read at the new FETCH was unchanged:
`comptime.py:2237` `bindings.get`, `coro.py:1736,1744`
`callee is not None`, `tsolve/solve.py:352,356`
`rep is not None`, `module_gen.py:8594-8595`
`_aapi is not None`; diff `dc2381982..FETCH` over
comptime/coro/tsolve is 0 lines and carries 0
`_slit`/`DBG53`/`_eci`/`_aapi` hits over the wall files.
emit_loops `dc2381982` remains an ancestor of FETCH.

**NO gb30 build was burned — justified explicitly:** the
spawn condition (successor LANDED on master AND
subscript/print-sep loci cleared) is false on both counts
at the pre-decision FETCH. A binary built from this tree
would contain none of the three unlanded `1d3fba2a5`
fixes, not the queued `module_gen.py` `_async_value_api`
fix (still in-tree awaiting the sibling's build7 round,
per brief; sibling tree not inspected), and no
print-sep/`_slit` locus fix; it would only re-measure
the a20n620 RED (funcs/41/43 print-sep family,
DIFFERENT on the rc0-linked binary) and the a20n619
corpus RED families (BinOp-left-drop rc0 diffs,
refuse-multi-slot rc1, q4 rc139) on the rc0-linked
emit_loops-cleared binary — it cannot yield the
Done-when 28-shapes `identical` verdict for this doc,
and a sibling-built binary is not proof for this tree.
No `--no-cache` was used anywhere this round.

**Disposition: doc STAYS; citers untouched** (parent
SPLIT line 1, `bugs/hard/README.md:41`, re-verified at
census; suite grep 0; ratchet pre rc0, post below). No
shape is claimed `identical` on a binary from this base
(the a20n413 evidence above stands for base `459602f07`
only).

Exact closing sequence (re-check ancestry of every fix
against the then-master first):

1. `1d3fba2a5` (or its landed successor, after the
   sibling's build7 round) is an ancestor of master AND
   the `module_gen.py` `_async_value_api` truthiness fix
   (8594-8595 site) is committed and landed AND the
   print-sep/`_slit` family disposition is
   landed/recorded by its owner lane.
2. Sole gb30 fleet-form build (`python3
   tools/memslot.py --gb 30 --minutes 240 -- python3
   tools/selfhost_probe.py build <abs-dir>`, no nested
   memcap, no `--no-cache`); binary at
   `<abs-dir>/mojo_selfhost`.
3. `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part3.py`
   verbatim — expect reference 6/6, compiler 28/28,
   self-hosted 28 shapes `identical` rc=0, binary .ci
   classes = part1 EXPECTED.
4. Only on exit 0: DELETE this doc in the same commit,
   fix the two live citers above (re-check then), run
   `python3 tools/dangling_doc_refs.py --ratchet` to
   zero-NEW. If any shape diverges, fix at the first
   divergence (`emit_calls.py` `_decline_spread_dict_pair`
   / `_kwp` capture-read) and re-run steps 2-3.

## Status (2026-12-15, lane a20n688 census vs HEAD ebaf598c3: n542 stack LANDED via 7489e4820; n683 11-error fix NOT on master (tip census-only), zip-only loci touches discriminated, wall stands — doc stays)

Branch `work/a20n688-gir-selfhost-worklist-part2-pa`, base
`ebaf598c3` (= fetched master `FETCH_HEAD` at census;
`HEAD..FETCH` and `FETCH..HEAD` both 0 after
`git fetch mainrepo master`). No production code changed.
Census committed first, before the fresh reference-half run,
per brief. Read-only git only on the sibling tree/branch
(branch ref only; sibling tree/processes not inspected or
touched).

- **SPLIT children vs HEAD:** this doc
  (part2-part4-part3) PRESENT, line 1 SPLIT: none open.
  part3-part1 and part3-part2 child docs ABSENT. Closings
  are ancestors of HEAD: `f78847ec6` (part3-part1,
  probe-identical) and `a1de23823` (a20n413 part3-part2,
  28 shapes probe identical, doc deleted). Live citers:
  parent `GIR_selfhost_worklist-part2-part4.md` line 1
  SPLIT (still names part3 open) and
  `bugs/hard/README.md:41` row; `tools/suite.py` grep 0
  (no `disabled=` switch names this doc). Ratchet
  pre-check (gb8): rc0, zero-NEW (539 `bugs/`-prefixed /
  73 bare, all at/below baseline).
- **n542 erased-None stack: LANDED.** `7489e4820`
  (parent merge) is an ancestor of HEAD/FETCH, as are
  `dc2381982` (emit_loops `_gen_for_list` pin),
  `1d3fba2a5` (three erased-None loci: BinOp fold,
  refuse pass, tsolve), and `6a561f16a` (`_funcptr_target`
  async-api guard) — all `git merge-base --is-ancestor`
  TRUE vs HEAD and FETCH (supersedes a20n681's
  then-unlanded census above).
- **n683 ancestry checked FIRST — fix NOT landed:**
  branch `work/a20n683-gir-selfhost-compiled-output-d`
  tip is exactly `c34dd3259` ("a20n683 GIR census:
  n542 stack ancestors via 7489e4820 (124/314 baseline),
  re-measure plan; ratchet rc0 pre/post zero-NEW"),
  1 unique vs FETCH/HEAD, 17 behind FETCH, ancestor of
  NEITHER. Its sole commit diff is census-only
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md`, +38, no
  production file). Commits since `7489e4820` touching
  `mojo/middle/coro.py` / `gimple_codegen.py` /
  `myinterpreter.py` / `mojo/middle/loops_shared.py`:
  exactly the zip merge `d841ae488` + `712d0b7d6`
  ("Fix zip target binds"), touching only
  `gimple_codegen.py` (+4) and `loops_shared.py`
  (+19/-1); `coro.py`/`myinterpreter.py` have ZERO
  commits in range. Discriminated unrelated by loci
  grep: the 59-line `7489e4820..FETCH` diff over the
  four files has 0 hits for `ParamFlow_use_ok`,
  `Interpreter_invoke`, `_bind_bracket_comptime`, or
  `invoke`. No successor fix commit exists on master.
- **Wall verbatim (n685 measured, peak 17.0 GB, exit 1,
  no `mojo_selfhost` produced; 11 gcc errors):**
  `mojo_middle_coro__ParamFlow_use_ok` conflicting types
  x2 — `loops_shared.py:801:7` and `coro.py:1971:16`,
  both `have '_Bool(_ParamFlow *, FunctionDef *, char *,
  MojoSet *)'` with note `gimple_codegen.py:315:14:
  previous declaration ... with type '_Bool(_ParamFlow
  *, int64_t, char *, MojoSet *)'`; plus
  pointer-from-integer without a cast x9 in
  `myinterpreter.py:4443` (x2), `:8788` (x2), `:12073`
  (x2), `:12081` (x2) for `Interpreter_invoke` args 3/4
  (`expected 'MojoList *'/'MojoDict *' but argument is
  of type 'int64_t'`, notes `fire.py:7987`), and
  `:12201` for `_bind_bracket_comptime` arg 3 (note
  `fire.py:8019`). Source forms stand unchanged at
  HEAD/FETCH: `coro.py:1970 def use_ok(self, fd:
  N.FunctionDef, pname: str, visiting: set) -> bool:`;
  `myinterpreter.py:12083 def invoke(self, func,
  *args, **kwargs):` with call sites 4443/8788/12073/
  12081 and `_bind_bracket_comptime` call 12201
  (def 12303).

Disposition at census: doc STAYS; the HEAD build wall
stands. Fresh reference-half measurements and the final
build decision follow in the next Status entry (sole
gb30 burned only if an immediate pre-decision re-check
shows n683's fix landed on master; otherwise no build,
per brief).

## Status (2026-12-15, lane a20n688 final: fresh gb8 reference/compiler/pins green; pre-decision re-check vs master ebaf598c3 confirms n683 fix NOT landed — NO gb30 burned, doc stays)

No production code changed (census `0bbcb48d7` + this
entry only).

**Fresh gb8 measurements on this tree** (`tools/memslot.py
--gb 8` unless stated; census base `ebaf598c3`):

- Main test `test_gir_selfhost_worklist_part2_part4_part3.py`,
  `SELFHOST_OUT` unset: `PASS: reference, 6 shapes match
  CPython`, `PASS: compiler, 28 shapes match CPython`
  (peak 1.1 GB; exit 1 only at the by-design unset
  self-hosted probe half).
- Part1 structural classification pin
  (`..._part3_part1.py`): PASS 28 shapes (BINDER=9,
  DECLINE=17, NEITHER=2, none AMBIG), peak 0.1 GB.
- Part2 structural pin (`..._part3_part2.py`): PASS
  (`_kwp` scalar capture/read source pin, all seven
  fake-probe cases incl. correct/wrongclass/ambig/
  missing/different/noci/badutf8 behave as pinned),
  peak 0.0 GB.

**Pre-decision re-check (immediately before the build
decision, fetching `mainrepo master` again):** FETCH is
unchanged at `ebaf598c3` (= master; HEAD is 1 ahead with
the census commit only, production tree identical to
FETCH). `7489e4820`/`dc2381982`/`1d3fba2a5`/`6a561f16a`
all ancestors of FETCH (YES); n683 tip `c34dd3259` NOT
an ancestor (NO, still exactly 1 unique vs FETCH, 17
behind FETCH, census-only +38-doc diff). Loci log
`7489e4820..FETCH` over `coro.py`/`gimple_codegen.py`/
`myinterpreter.py`/`loops_shared.py` is still exactly
zip `d841ae488`/`712d0b7d6`; the 59-line diff over the
four files still has 0 hits for `ParamFlow_use_ok`/
`Interpreter_invoke`/`_bind_bracket_comptime`/`invoke`.
Source forms re-read at FETCH unchanged: `coro.py:1970
def use_ok(...)`, `myinterpreter.py:12083 def invoke(...)`
with call sites 4443/8788/12073/12081 and
`_bind_bracket_comptime` call 12201.

**NO gb30 build was burned — justified explicitly:**
the brief's condition (n683's 11-error fix IS on master)
is false at the pre-decision FETCH. A build from this
tree would exit 1 on the same 11 gcc errors n685
measured (peak 17.0 GB, no `mojo_selfhost` produced):
`ParamFlow_use_ok` conflicting types x2 vs the
`gimple_codegen.py:315` stub plus `Interpreter_invoke`/
`_bind_bracket_comptime` pointer-from-integer x9. The
wall loci are unchanged by the zip-only range diff
above, so the build cannot yield the Done-when verdict
(reference 6/6, compiler 28/28, self-hosted 28 shapes
`identical` rc=0). No `--no-cache` was used, no
sibling/CAS binary was probed, and no second build was
attempted.

**Disposition: doc STAYS; citers untouched** (parent
SPLIT line 1, `bugs/hard/README.md:41`, re-verified at
census; suite grep 0; ratchet pre rc0 at census, post
rc0 here, both zero-NEW 539 `bugs/`-prefixed / 73 bare,
post peak 0.1 GB). No shape is claimed `identical` on
a binary from this base (the a20n413 evidence above
stands for base `459602f07` only).

Exact closing sequence (re-check ancestry of n683's fix
against the then-master first):

1. n683's fix for the 11-error wall
   (`mojo_middle_coro__ParamFlow_use_ok` stub-vs-definition
   conflict + `Interpreter_invoke`/
   `_bind_bracket_comptime` pointer-from-integer
   registrations) is committed and an ancestor of
   master.
2. Sole gb30 fleet-form build (`python3
   tools/memslot.py --gb 30 --minutes 240 -- python3
   tools/selfhost_probe.py build <abs-dir>`, no nested
   memcap, no `--no-cache`); binary at
   `<abs-dir>/mojo_selfhost`.
3. `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part3.py`
   verbatim — expect reference 6/6, compiler 28/28,
   self-hosted 28 shapes `identical` rc=0, binary .ci
   classes = part1 EXPECTED.
4. Only on exit 0: DELETE this doc in the same commit,
   fix the two live citers above (re-check then), run
   `python3 tools/dangling_doc_refs.py --ratchet` to
   zero-NEW. If any shape diverges, fix at the first
   divergence (`emit_calls.py` `_decline_spread_dict_pair`
   / `_kwp` capture-read) and re-run steps 2-3.