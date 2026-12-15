SPLIT: none open — part1 closed by the reference marker pin (`test_gir_selfhost_worklist_part2_part4_part2_part1.py`), part2 closed by probe-identical in the a20n420 round, closing commit `db05136e3`; both child docs deleted.

# GIR self-host worklist part 2 part 4 part 2: binder literal-`*` expansion for `**dict` spreads

Split from `GIR_selfhost_worklist-part2-part4` (hard). The `**dict` spread family in `funcs/28` crashes the self-hosted compiler. The binder `_try_lower_call_with_dict_spreads` (`mojo/backend_gimple/emit_calls.py:456`) handles a `*` spread of a LITERAL (list/tuple) beside the `**` spread by expanding its elements into positional argument NODES at compile time (expansion block now at lines 511-525). This part owns that literal-`*` expansion logic.

Three shapes in `funcs/28` have a literal `*` spread:
- `add3(*[], **kwargs)` — empty list literal `*` + dict variable
- `label(*["a", "-"], **{"tail": ""})` — list literal `*` + dict literal
- `add3(0, *[0], **{"c": 0})` — positional + list literal `*` + dict literal

The expansion (lines 436-450) iterates `pos_nodes`, finds `UnaryOp` with `op == '*'`, checks the operand is a `ListExpr` or `TupleExpr` (not a variable), verifies no nested spreads in the elements, and replaces the `UnaryOp` with its elements in `pos_nodes`. If the operand is not a literal list/tuple, or contains a nested spread, the binder DECLINES (returns `None`) and the call falls to part 3's `_kwp` path.

## Goal

Make the three shapes with a literal `*` spread compile and run under the self-hosted compiler with CPython's stdout and exit code, by fixing the literal-`*` expansion in the binder:
- `add3(*[], **kwargs)` (empty literal `*` plus a dict variable)
- `label(*["a", "-"], **{"tail": ""})` (literal `*` plus a dict literal)
- `add3(0, *[0], **{"c": 0})` (positional plus literal `*` plus a dict literal)

After expansion, the call binds by name via part 1's core logic.

## Measured (2026-12-10, static analysis)

- The expansion code at `emit_calls.py:436-450`:
  ```python
  if has_star_spread:
      _expanded = []
      for _a in pos_nodes:
          if isinstance(_a, gimple_ctypes.UnaryOp) and _as_str(_a.op) == '*':
              _op = _a.operand
              if not isinstance(_op, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr)):
                  return None  # DECLINE: non-literal *
              for _el in list(_op.elements):
                  if isinstance(_el, gimple_ctypes.UnaryOp) and _as_str(_el.op) in ('*', '**'):
                      return None  # DECLINE: nested spread
                  _expanded.append(_el)
          else:
              _expanded.append(_a)
      pos_nodes = _expanded
      has_star_spread = False
  ```
- For the three shapes:
  - `add3(*[], **kwargs)`: `_op` is `ListExpr` with empty `elements` → `_expanded` gets 0 elements → `pos_nodes` becomes `[]` → binds by name with 0 positionals.
  - `label(*["a", "-"], **{"tail": ""})`: `_op` is `ListExpr` with 2 string elements → `_expanded` gets 2 elements → `pos_nodes` becomes `[str, str]` → binds by name with 2 positionals.
  - `add3(0, *[0], **{"c": 0})`: `_op` is `ListExpr` with 1 int element → `_expanded` gets 1 element → `pos_nodes` becomes `[int, int]` → binds by name with 2 positionals.
- All three have `len(pos_nodes) <= 3` (_named_slots), so the binder should succeed after expansion.
- The decline at line 441 (non-literal `*`) and line 444 (nested spread) are the only ones in this block.
- Reference path is correct: all six shapes are `SAME` under `python3 fire.py run` vs `python3`.

## Acceptance

- The three shapes run under the self-hosted binary with `identical` verdict from `tools/selfhost_probe.py probe` and exit 0, matching CPython's output.
- Reference behaviour unchanged: `python3 fire.py run` on each shape still equals `python3`.
- The doc records whether the expansion succeeded or declined (measured on binary, not inferred).

## Done when

New test `test_gir_selfhost_worklist_part2_part4_part2.py` (added by this part). It writes the three programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT>` on the three programs and asserts every verdict is `identical` with rc=0. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part2.py

The self-hosted half costs seconds per program; the ~15-minute build behind `SELFHOST_OUT` is the integrator's.

## Notes

- If the expansion declines (returns `None`), the call falls to part 3's `_kwp` read in `_expand_sole_spread_into_fixed_slots`. This part only fixes the expansion success path.
- The core by-name binding (part 1) consumes the expanded `pos_nodes`. Do not change both the expansion and the binding in one commit.
- A non-literal `*` spread (e.g., `add3(*args)`) is NOT handled here — it declines at line 441 and falls to part 3. That shape is covered by `GIR_selfhost_worklist-part2-part1` (unknown-arity `*x`).
- The expansion creates new AST nodes in `_expanded`; these are then lowered by `gen.lower_expr(_a)` at line 514 (part 1). The self-hosted codegen for `ListExpr`/`TupleExpr` elements must be correct.

## Status (2026-12-11)

Planned. No code changed. No binary available in this worktree to measure the exact failure mode. The static analysis suggests all three shapes should expand successfully and then bind by name. The next worker with a built `SELFHOST_OUT` should run the probe with `-v` and a temporary print at line 441 and 444 to confirm the expansion does not decline.

## PARKED 2026-12-13 — cold-resume state (owner directive; resume from here)

Parked by owner directive 2026-12-13 ("stop all fix work now; accumulated
work landed to master as-is; resumes later from this writeup"). The doc was
moved `bugs/mid/` → `bugs/xhard/` in the park commit. Do not release/renew
the claim to resume: claim `a20ar-gir-selfhost-worklist-` (registered by the
parent for 24h on 2026-12-12; may need re-registration by the parent).

- Worktree: `work/a20ar-gir-selfhost-worklist-`
- Branch: `work/a20ar-gir-selfhost-worklist-`, based on master `35ecb374c`
  ("integrate a20x-3-formal-elf-runtime-not-built").
- Commits on this branch:
  - `67ff3f45a` test(gir-selfhost part2-part4-part2): pin literal-`*`
    expansion shapes (ref+compiler pass, selfhost pending) — adds ONLY
    `test_gir_selfhost_worklist_part2_part4_part2.py` (181 lines).
  - the park commit containing this move/amendment (see `git log` on the
    branch; hash not known to this section by construction).
- **No compiler source was changed.** `mojo/backend_gimple/emit_calls.py`
  is byte-identical to master. The expansion patch below is drafted, NOT
  applied (applying it before an unpatched probe would destroy the
  before/after measurement).

### What landed

`test_gir_selfhost_worklist_part2_part4_part2.py` — the doc's named test.
Three halves: (1) reference `fire.py run` == CPython on the same file,
(2) compiler `fire.py build` + exe == CPython (added beyond the doc text;
the parent test `test_gir_selfhost_worklist_part2_part4.py` already pins
these same three shapes in its `PROGRAMS`, this file isolates the
expansion part), (3) self-hosted `tools/selfhost_probe.py probe` asserting
`identical` + rc=0 per shape, FAILING (not skipping) when `SELFHOST_OUT`
is unset or `mojo_selfhost` is missing.

### Measured evidence (2026-12-12)

- Run under `python3 tools/memslot.py --gb 8 --label
  a20ar-gir-selfhost-worklist- --minutes 30 -- python3
  test_gir_selfhost_worklist_part2_part4_part2.py`: **PASS reference**
  (3 shapes match CPython), **PASS compiler** (3 shapes match CPython),
  then FAIL solely with "SELFHOST_OUT is unset" (exit 1, by design).
  Peak 0.9 GB. So on the reference compiler the literal-`*` expansion at
  `emit_calls.py:491-505` already works for all three shapes.
- **Self-hosted verdicts were NEVER measured.** No usable binary was
  obtained in this round (blockers below). Do not cite the expansion as
  working or declining self-hosted until step 2 below is run.

### Blockers encountered (both pre-existing, neither caused by this round)

1. **Fresh single-unit self-host build is broken at HEAD.**
   `python3 tools/selfhost_probe.py build <dir>` (memslot 24 GB) failed in
   gcc with `error: conflicting types for 'jit_compile_and_execute'`
   (definition `_Bool(char *, char *, int64_t ×4)` vs an earlier
   5-parameter declaration; peak 17.1 GB, so not a memory kill). Cause:
   commit `0380f37fa` (2026-12-12, "fire.py: forward -march/-mcpu/-mtune/
   -flto/-fmath-errno to gcc") added a 7th parameter `gcc_extra_flags=None`
   to `jit_compile_and_execute` (`fire.py:1283`) without updating
   `_SELFHOST_SIGS['jit_compile_and_execute']` (`gimple_codegen.py:666`,
   still the pre-existing 6-slot entry) or the call-site-inferred
   declaration. No bug doc for this drift existed at park time
   (`grep -rln jit_compile_and_execute bugs/` empty). Resume: first check
   `git log --oneline -S gcc_extra_flags -- fire.py gimple_codegen.py` —
   it may already be fixed on later master, in which case just rebuild.
2. **Memslot starvation.** `python3 tools/suite.py mojoc` was a CAS miss
   (the artifact key includes the worktree path, `cas.py:363`
   `build-source-dir`, so another checkout's cached `mojoc` cannot be
   borrowed), then waited ~13.6 h for a 24 GB exclusive admission behind
   ~15 queued tickets and was killed by the 2026-12-13 daemon restart.
   A 16 GB ticket fits the machine far sooner than 24 GB; the suite's
   measured link-mode peak is 9.5 GB.

### Pending/unverified at park time

A link-mode build was queued in the background and had NOT been admitted
when parking: `python3 tools/memslot.py --gb 16 --label
a20ar-gir-selfhost-worklist- --minutes 120 -- python3 fire.py build
fire.py -O2 -g0 -o .tmp/selfhost-a20ar/mojo_selfhost`
(shell `sh_270d35e73001WfwjqLFXyePQht`; output showed "16 ahead in line:
waiting", `.tmp/selfhost-a20ar/` empty). It is probably dead after the
park/restart. On resume, first check whether
`.tmp/selfhost-a20ar/mojo_selfhost` exists and is newer than the edits;
otherwise just re-run that command.

### Leading hypothesis (UNVERIFIED — measure before patching)

The expansion block (`emit_calls.py:491-505`) uses two forms this codebase
documents as unreliable in the compiled (self-hosted) compiler:

- `:496` `isinstance(_op, (gimple_ctypes.ListExpr, gimple_ctypes.TupleExpr))`
  — cf. `emit_funcs.py:1693-1695`: "`isinstance(x, (A, B))` with a tuple of
  types is unreliable self-hosted (always evaluates False) — every check
  below is a separate `isinstance(x, A) or isinstance(x, B)` chain
  instead." If true here, the binder DECLINES every literal-`*` shape
  self-hosted and falls to the fallback path → DIFFERENT probe verdict.
- `:499` `_as_str(_el.op) in ('*', '**')` — cf. `_call_has_star_spread`
  (`emit_calls.py:175-198`), rewritten to explicit `== '*' or == '**'`
  because the `any(...)`/`in` generator forms mis-evaluated self-hosted.

Caveat: the `emit_funcs` NOTE is old (2026-09 restructure) and many
tuple-`isinstance` uses survive in the bootstrap closure, so it may be
stale or shape-specific. The probe decides; do not patch on inference.

Drafted patch (expansion block ONLY, per "do not change expansion and
binding in one commit"; semantics-identical under CPython):

```python
if not isinstance(_op, gimple_ctypes.ListExpr) \
        and not isinstance(_op, gimple_ctypes.TupleExpr):
    return None
...
if isinstance(_el, gimple_ctypes.UnaryOp) \
        and (_as_str(_el.op) == '*' or _as_str(_el.op) == '**'):
    return None
```

### Exact remaining steps on resume

1. Obtain a binary at current master (see Blockers): re-check the
   `0380f37fa` drift fix status; then either `python3
   tools/selfhost_probe.py build <dir>` (single-unit) or the link-mode
   `fire.py build fire.py -O2 -g0 -o <dir>/mojo_selfhost` under
   `memslot --gb 16 --minutes 120`. (A link-mode `mojoc` supports
   `--dump-full` — the `native-dumpfull` job uses it that way — so it is
   a valid probe binary; stage it as `<dir>/mojo_selfhost`.)
2. Measure unpatched: `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part2.py`, and/or
   `python3 tools/selfhost_probe.py probe <dir> -v <the three scratch
   files>` to see the diff signature. Record per-shape: identical, or
   declined-to-fallback (list passed as arg 0 / `_kwp` path) — measured
   on the binary, per Acceptance.
3. If DIFFERENT: apply the drafted expansion patch, rebuild, reprobe
   until all three are `identical` rc=0. If still DIFFERENT, instrument
   the two decline returns (now at `:497` and `:500`) with a temporary
   stderr print in a scratch build to name the declining check — do not
   guess further.
4. If identical unpatched: the fix is test-only; delete this doc in the
   fix commit and run `python3 tools/dangling_doc_refs.py --ratchet`
   (note `bugs/focus/GIR_selfhost_worklist-part2-part4.md:1` cites this
   stem in its SPLIT line).
5. If `emit_calls.py` is touched, verification owed (CLAUDE.md):
   `python3 tools/suite.py stdlib` exit 0 in the worktree, the parent
   test's compiler half, and byte-identical `--dump-full` C for the three
   shapes reference-before vs reference-after the patch (the patch is
   semantics-preserving under CPython, so any C diff is a finding).
6. Full-fix commit deletes this doc (from `bugs/xhard/`); a partial-fix
   commit updates this Status instead. Either way, do not touch the
   binder core below the expansion (part 1) in the same commit.

## Status (2026-12-13, resume lane a20n77 — planning round, build admission blocked)

Branch `work/a20n77-gir-selfhost-worklist-part2-pa`. Doc moved
`bugs/xhard/` → `bugs/hard/` in `a921f4563`. **No compiler source changed;
no self-hosted verdict was observed this round** (no binary admitted —
see queue facts below). Nothing below claims `identical` or `DIFFERENT`
for any shape.

Established this round (measured, not inferred):

- **Blocker 1 from the PARKED section is FIXED upstream.**
  `git log -S gcc_extra_flags` shows `648986aea` ("GIR part2-part4-part3:
  _SELFHOST_SIGS jit_compile_and_execute 7th slot"): the
  `gimple_codegen.py` `_SELFHOST_SIGS['jit_compile_and_execute']` row now
  lists 7 slots, matching `fire.py`'s definition. The single-unit
  `selfhost_probe.py build` "conflicting types" failure should no longer
  reproduce; a fresh build is the remaining step.
- **Expansion code is unchanged on current master** and still carries
  both hypothesised shapes, now at `emit_calls.py:516`
  (`isinstance(_op, (ListExpr, TupleExpr))`) and `:519`
  (`_as_str(_el.op) in ('*', '**')`), inside the block at `:511-525`.
  The `emit_funcs.py:1693` NOTE and the `_call_has_star_spread` rewrite
  (`emit_calls.py:175-198`) stand as cited in the PARKED section. The
  hypothesis remains UNVERIFIED — the probe decides.
- **Named test halves were NOT re-run to a verdict this round.** The
  2026-12-12 evidence above (reference PASS, compiler PASS, then FAIL
  only on unset `SELFHOST_OUT`, peak 0.9 GB) is on the older tree and is
  cited as prior evidence, not re-measured here; both fresh attempts
  below died in the memslot queue before the test process started.

Queue facts (both tickets mine, both killed by exact pid after `ps`
identification, both verified removed from the ledger):

- gb8 named-test ticket: enqueued with 22 ahead, memslot line "system
  used 111.8 GB (cap 120.0): waiting". Waited 25m41s; measured avail
  stayed ~11 GB (sneak admission needs avail − 8 ≥ 16 GB, and
  111.8 + 8 ≤ 120 fails the system cap), so it never admitted. Killed
  pids 84311 (bash wrapper) + 84313 (memslot python); ledger verified
  free of my label after.
- gb30 self-host build ticket 2904 (`tools/selfhost_probe.py build
  <abs-out-dir>` under `memslot --gb 30 --minutes 120`): enqueued with
  16 ahead, "system used 115.1 GB (cap 120.0): waiting"; after ~6 min
  still 13 ahead with used 106.3 GB — the queue head (ticket 2506, a
  30 GB lane) itself remained system-cap-blocked (106.3 + 30 > 120), so
  strict FIFO gave no path to admission in this slice. Killed pid
  60707; `.tmp/selfhost-a20n77` was never created.

Exact integrator steps remaining (unchanged in substance from the PARKED
section; step numbers are that section's):

1. Build at current master when the queue admits: `python3
   tools/memslot.py --gb 30 --label <lane> --minutes 120 -- python3
   tools/selfhost_probe.py build <absolute-out-dir>` (blocker 1 fixed
   per `648986aea`; the link-mode 16 GB alternative in the PARKED
   section remains valid if single-unit still fails for a new reason).
2. Measure unpatched: `SELFHOST_OUT=<dir> python3
   test_gir_selfhost_worklist_part2_part4_part2.py`. Per-shape
   discriminator if the probe reports `DIFFERENT`: the binary's
   `--dump-full` `.ci` — binder path fills via `mojo_dict_pop_*`,
   decline-to-fallback via `mojo_dict_get_*` +
   `mojo_args_extend_word` (the classification `record_binary_shapes.py`
   from `648986aea` applies to the part3 shapes; same markers here).
3. If `DIFFERENT`: apply the drafted expansion-only patch (split the
   `:516` tuple-`isinstance` into a two-arm chain; rewrite `:519`
   `in ('*', '**')` as `== '*' or == '**'`), rebuild, reprobe. If still
   `DIFFERENT`, instrument the two decline returns with a temporary
   stderr print in a scratch build — do not guess further.
4. If `identical` unpatched: test-only fix; delete this doc (from
   `bugs/hard/`) in the fix commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` zero-NEW (citers seen
   2026-12-13: `bugs/focus/GIR_selfhost_worklist-part2-part4.md:1`
   SPLIT line, the strings/20 tuple runtime-kinded part (closed 2026-12-14, lane a20n417,
   closing commit `a8f8df18b`)).
5. If `emit_calls.py` is touched: `python3 tools/suite.py stdlib` exit 0
   in the worktree, the named test's compiler half, and byte-identical
   `--dump-full` C for the three shapes reference-before vs
   reference-after (patch is CPython-semantics-preserving; any C diff
   is a finding).

## Status (2026-12-13, replan round: split into two easy parts, reference-side decision measured)

No compiler source changed. This round splits the doc because hard has no pool slot; the two parts
carry the work and are listed in its SPLIT line. Everything below was measured in this worktree at
`a13c39616`, on the reference path only — no `mojo_selfhost` was built, so this round still makes no
claim about the binary.

- **`GIR_selfhost_worklist-part2-part4-part2-part1`** (easy, no binary): pins the arm the binder's
  literal-`*` expansion takes on the reference for the three shapes plus the tuple-literal arm, and the
  two decline arms (non-literal operand; nested spread in the literal). Its markers
  (`mojo_dict_pop_*` = binder; `mojo_dict_get_*` + `mojo_args_extend_word` = fallback) are the
  per-shape discriminator part 2 needs. Measured here, per shape: the three shapes and
  `label(*("a", "-"), **{"tail": ""})` all show `pop>0, get=0, extend=0` (binder taken);
  `add3(*args, **kwargs)` shows `pop=0, get=3, extend=1`; `add3(*[*args], **kwargs)` shows
  `pop=0, get=3, extend=0`. All six are stdout+rc identical to CPython under `python3 fire.py run`.
- **`GIR_selfhost_worklist-part2-part4-part2-part2`** (needs a built binary from the integrator): the
  self-hosted verdict for the three shapes, plus the decision rule and the drafted expansion-only
  patch if the binary's `.ci` shows the decline (`pop` absent, `get` present). It writes a
  selfhost-only test so it is not gated on the existing test's compiler half.
- **This doc's own `## Done when` (the existing `test_gir_selfhost_worklist_part2_part4_part2.py`) is
  split between the two parts** in effect: its reference half is superseded by part 1's marker pin, its
  compiler half is blocked on master by
  `bugs/focus/CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined.md` (the pre-existing
  `_mojo_cb_..._expand_help_colorize undeclared` stdlib-dylib defect, which makes every `fire.py
  build` fail before the three shapes are reached), and its self-hosted half is part 2's test. Do not
  weaken the existing test to get past the dylib defect.
- **The PARKED leading hypothesis on `isinstance(x, (A, B))` has lost its stated premise at HEAD.**
  The compiled path no longer stubs it to 0: `_lower_builtin_isinstance` (`emit_calls.py:9582-9606`)
  ORs a per-alternative check for a `TupleExpr` type argument ("Previously stubbed to always-False"),
  so the `doc/BUGS-AST.md` BUG-028 text describes an older codegen. Whether that OR chain evaluates
  correctly inside a self-hosted binary is unmeasured. The second half (`_as_str(_el.op) in ('*',
  '**')` at `:519`) also remains unmeasured; its cited precedent is the `any(...)` generator form in
  `_call_has_star_spread`, not tuple membership.
- `record_binary_shapes.py`, cited below as landed in `648986aea`, is **not on master** (that commit is
  on the parked `work/a20n83` branch); do not cite it as a tool in this tree. Its marker scheme is the
  one part 1 pins.

## Status (2026-12-14, lane a20n420: the part2 child is closed — 4/4 probe `identical` on a from-tree binary)

Branch `work/a20n420-gir-selfhost-worklist-part2-pa`, base `a2ffca513`
(= master at measurement time). No production code touched this round
(measurement/docs only), so no compiled-path gate is owed beyond the
named tests' own halves, which ran below.

Reconciled ancestors on this base (all `git merge-base --is-ancestor`
true): fleet green `3169f082c`, decline fix `d50b295e2`,
`full_arg_pairs` fix `fda5753e9`, bounded-scan fix `237042a19`
(via `b4c7e0669`), gcc-failures fix `0df15425b`, and the part1/part2
test landing `96ee969fd`.

Measured fresh on this tree:

- Reference pin `test_gir_selfhost_worklist_part2_part4_part2_part1.py`
  under gb8: PASS, exit 0 — binder counts (pop/get/extend) 3/0/0,
  1/0/0, 1/0/0, 1/0/0 for the empty-list, list-literal,
  positional+list-literal and tuple-literal shapes; fallback 0/3/1
  and 0/3/0 for the two decline controls; `fire.py run` == CPython
  on all six.
- Sole from-tree build: `python3 tools/memslot.py --gb 30 --minutes 240`
  wrapping `python3 tools/selfhost_probe.py build <absolute-out-dir>`
  (no nested memcap): exit 0, peak 16.8 GB, `mojo_selfhost` produced.
  No sibling/CAS binary was substituted.
- `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part2_selfhost.py`
  under gb8: exit 0 — `PASS: self-hosted, 4 shapes identical, rc=0`.
  Direct probe lines: each shape `rc=0 utf8-ok identical (0 diff lines)`.
- The binary's own `.ci` (in `<dir>/probe/`) is byte-identical to the
  reference `.ci` for all four shapes (4/4 pairs equal), so the binary
  classification is the reference table read from the binary files,
  not inferred: BINDER on all four — pop/get/extend 3/0/0
  (`add3(*[], **kwargs)`), 1/0/0 (`label(*["a", "-"], **{"tail": ""})`),
  1/0/0 (`add3(0, *[0], **{"c": 0})`), 1/0/0
  (`label(*("a", "-"), **{"tail": ""})`). No decline occurred, so no
  `emit_calls.py` patch was made.

The part2 child doc is deleted in this commit (the closing commit;
this lane a20n420) and the SPLIT line above is repaired. This
parent doc is not deleted here: it stays for its own lane to close,
now with its binary measurement recorded.

## Status (2026-12-14, lane a20n438: descendant census vs master + reference half fresh; build/probe next)

Branch `work/a20n438-gir-selfhost-worklist-part2-pa`, base and HEAD
at census `bf0eb0c04` (= master at measurement time). No production
code touched; this section records the census and the fresh
reference measurement only — no binary verdict is claimed yet.

Descendant/SPLIT-parent census vs master (all hashes below verified
`git merge-base --is-ancestor <hash> master` = true unless noted):

- This doc's part1 child: CLOSED on master by the reference
  marker-pin commit `c9b2f2ded` (child doc deleted there; its test
  `test_gir_selfhost_worklist_part2_part4_part2_part1.py` is in the
  tree).
- This doc's part2 child: CLOSED on master by probe-identical
  commit `db05136e3`, landed as `22c438aab` (child doc deleted
  there; the a20n420 Status above is that round).
- SPLIT parents: `GIR_selfhost_worklist-part2-part4` OPEN on
  master, `GIR_selfhost_worklist-part2` OPEN on master,
  `GIR_selfhost_worklist` OPEN on master. Siblings
  `GIR_selfhost_worklist-part2-part4-part3` is also OPEN on
  master as a doc (its own SPLIT line reads none open); the part1
  sibling closed by probe-identical in the a20n439 round (this
  census line is historical).
- Named external leaf (not a descendant of this doc): the
  `part2-part2-part2` leaf under the `part2-part2` parent is OPEN
  on master and owned end-to-end by sibling lane a20n437. That
  sibling branch was at `bf0eb0c04` with no commits ahead of
  master and a clean worktree at census time; nothing from it was
  cherry-picked or duplicated here.

Fresh reference measurement on this tree: the part1 marker-pin
test under gb8 (`--label a20n438-gir-part2-pa`, peak 0.1 GB,
exit 0) — binder pop/get/extend 3/0/0, 1/0/0, 1/0/0, 1/0/0 for
the empty-list, list-literal, positional+list-literal and
tuple-literal shapes; fallback 0/3/1 and 0/3/0 for the two
decline controls; `fire.py run` == CPython on all six.

Remaining for this lane: the sole gb30/240 from-tree build, then
the Done-when probes for the three shapes this doc owns must
report `identical` rc=0 before this doc can be deleted.
