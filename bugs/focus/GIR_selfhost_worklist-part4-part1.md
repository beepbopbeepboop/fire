SPLIT: GIR_selfhost_worklist-part4-part1-part1 (landed: emit_infra/emit_methods writers routed through `mark_runtime_kinded_container`, doc deleted), GIR_selfhost_worklist-part4-part1-part3 (landed: `_lower_binary_tail` concat arms routed through the helper, doc deleted)
(part1-part2, the `emit_calls.py` sites, landed 2026-12-11; its doc was deleted with the fix)

# GIR self-host worklist part 4, part 1: list-literal `_RuntimeKinded` tag must survive compilation (strings/17)

Split from `GIR_selfhost_worklist-part4` (hard). That doc's claim: containers holding
`None`/`bool` are repr'd by the self-hosted compiler through the generic `_mojo_repr_list`
instead of `mojo_repr_list_kinds`, because the `_RuntimeKinded` list-subclass tag is lost in
the compiled path. This part owns only the LIST-literal producers and only `strings/17`.

## Goal

Make the self-hosted compiler keep the runtime-kinded tag on a list literal built by
`_lower_list_literal`, so `print(str([True, None, False]))` routes through
`mojo_repr_list_kinds` exactly as the reference does.

## Measured (2026-12-10, reference `compile_to_gimple`, traced `_list_repr_fn`)

For `print(str([True, None, False]))` the reference answers `mojo_repr_list_kinds` through
the SECOND branch of `mojo/backend_gimple/emit_infra.py::_list_repr_fn` (~8954),
`isinstance(gen._struct_slot_kinds.get(rav), _RuntimeKinded)`:

- `_word_has_slot_kinds` is True, but `_elem_stored` is None — `_lower_list_literal`
  deliberately does not store an element type for a word literal containing `None`
  (`emit_exprs.py` ~11589), so the first branch cannot fire;
- `_word_is_runtime_kinded` is False — nobody marked it;
- `_struct_slot_kinds[t]` is the `_RuntimeKinded(['int', 'str'])` placeholder written by
  the append-word arms of `_lower_list_literal` (`emit_exprs.py` ~11681 box-word arm,
  ~11697 not-provably-int arm).

Compiled, `_RuntimeKinded([...])` lowers to a sentinel 0 (the comment at
`emit_infra.py` ~8948 says so), the `isinstance` answers False, and the value falls
through to `_mojo_repr_list`. The WordFacts flag (`FLAG_RUNTIME_KINDED`,
`mojo/middle/valueinfo.py` ~85) is the form that survives; only the two sites in
`emit_resolve.py` (~6422, ~6434) pair the placeholder with
`gen._word_mark_runtime_kinded(...)` today.

## Acceptance

- `strings/17_str_repr_bool_none.py` is `identical` under
  `tools/selfhost_probe.py probe <SELFHOST_OUT>` (self-hosted `.ci` == reference `.ci`).
- The self-hosted `.ci` for `str([True, None, False])` calls `mojo_repr_list_kinds`, not
  `_mojo_repr_list`, for that value.
- Every `_RuntimeKinded` assignment in `_lower_list_literal` and in the shared helper
  `_append_container_word_element` (`emit_exprs.py` ~12250, used by list and tuple
  lowerings) is paired with `gen._word_mark_runtime_kinded(t)` on the same value —
  preferably by routing all three sites through ONE helper (beside `_RuntimeKinded`'s
  definition in `emit_infra.py` ~9066) that sets the `_struct_slot_kinds` row and both
  WordFacts marks, instead of three open-coded pairs. Do not add a second repr dispatch
  path beside `_list_repr_fn`.

## Done when

New test `test_gir_selfhost_worklist_part4_part1.py` (added by this part). It runs
`python3 tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/17_str_repr_bool_none.py`,
asserts the verdict for `17_str_repr_bool_none` is `identical` (exit 0), and asserts the
probe's `.ci` contains a `mojo_repr_list_kinds (` call for the `[True, None, False]`
value. Run: `SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4_part1.py`.
It fails (not skips) when `SELFHOST_OUT` is unset.

## Notes

- The tuple-literal twin sites were part 2 (strings/20 tuple runtime-kinded; closed
  2026-12-14, lane a20n417); the
  shared `_append_container_word_element` helper is owned HERE because `_lower_list_literal`
  reaches it for dict/set elements — part 2 records that it reuses this part's pairing.
- Existing pinned tests to re-read first: `test_gimple_list_repr_precedence.py` (its
  case (c) simulates a compiled-path table miss), `test_ptr_registry.py --group kinds_table`,
  `test_rowless_list_repr.py`. The gap is the tag, not the kinds table.
- Keep the change to the tag writers named above. If the probe shows the compiled `.ci`
  already routes via the first branch for some other shape, do not touch it here.

## Status (2026-12-10, partial)

**Landed:** the tag-writer half of Acceptance.

- `emit_infra.mark_runtime_kinded_container(gen, t)` (beside `_RuntimeKinded`) is the one
  writer of the runtime-kinded tag: it sets the `_struct_slot_kinds` row and both WordFacts
  marks (`FLAG_SLOT_KINDS`, `FLAG_RUNTIME_KINDED`).
- `_lower_list_literal`'s two append-word arms (box word, not-provably-int word) and
  `_append_container_word_element` (shared with tuples) now call it. Before, the two arms set
  the row and `FLAG_SLOT_KINDS` but never `FLAG_RUNTIME_KINDED`, so the compiled compiler's
  `_list_repr_fn` (which only sees the flag) fell through to `_mojo_repr_list`.
- Pinned by `test_gir_selfhost_worklist_part4_part1.py --pins` (no build needed). Both pins
  fail on the pre-fix tree. `test_gimple_list_repr_precedence.py` passes.

**Not landed / not verified:**

- The Done-when probe (`strings/17_str_repr_bool_none` `identical`, and the `.ci` containing
  `mojo_repr_list_kinds (`) has NOT been run. It needs a built self-host dir:
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part1.py`. The integrator should
  run it after building. The doc is deleted only once that passes.
- **2026-12-11, landed:** the two open-coded `_RuntimeKinded` pairs in
  `emit_resolve.py::_gen_compr_append` (list comprehension appending a tagged word) now call
  `mark_runtime_kinded_container`. Same three writes in the same order, so generated C is
  unchanged by construction. Pinned by `test_comprehension_append_uses_the_helper` (failed on
  the prior tree, passes now). `test_gimple_list_repr_precedence.py` and the `--pins` run pass.
- **2026-12-11, landed (part1-part2):** all seven open-coded pairs in
  `mojo/backend_gimple/emit_calls.py` now call `ginf.mark_runtime_kinded_container(gen, X)`; the
  file has no `_RuntimeKinded` writer left. Each site was checked for the helper's extra
  `_word_mark_slot_kinds`: four of them (`_ch` in the `itertools.chain` arm, `_res` in
  `fnmatch.filter`, `res` in the mixed-word element append, `t` on a runtime-kinded return)
  already called it on the same name, and the three runtime-kind leaves of `_slice_slot_kinds`
  reach the mark through their ONLY caller, `_lower_slice`, which marks the slice result
  slot-kinded just before calling it -- so the conversion adds no flag at any site and generated
  C is unchanged by construction. Pinned by `test_gir_selfhost_worklist_part4_part4.py` (it now
  requires zero writers AND exactly seven helper calls in `emit_calls.py`; it failed on the
  prior tree), plus two compiled-vs-CPython slice cases in
  `test_container_subscript_static_kinds.py` (`slice_runtime_kinded`, `slice_runtime_kinded_step`).
- Still left: the tuple sites in `_lower_tuple_literal` (~13054, ~13065, ~13082), which belong
  to part 2. The `emit_calls.py` / `emit_exprs.py` (~8682, ~9485) / `emit_infra.py` (~342, ~8536)
  open-coded pairs are not list-literal producers and are not in this part; the `emit_calls.py`
  seven moved to the helper in part1-part2 (2026-12-11), the `emit_infra.py` / `emit_methods.py`
  ones in part1-part1, and the `emit_exprs.py` `_lower_binary_tail` concat arms in
  part1-part3 -- all three sibling parts have now landed and their docs are deleted.
- **Still open (Done-when):** the probe `strings/17_str_repr_bool_none` `identical` check and the
  `.ci` `mojo_repr_list_kinds (` assertion need a built self-host dir (`SELFHOST_OUT`). Not run
  by the worker (heavy); the integrator runs `test_gir_selfhost_worklist_part4_part1.py` after
  building. The doc is deleted in the commit where that passes.
- `_lower_binary_tail`'s list+list and the `emit_calls.py` writers are not list-literal
  producers and are out of this part's scope.

## PARKED 2026-12-13 (owner directive; cold-resume state)

Parked mid-round by owner directive 2026-12-13. This section is the complete
resume state. Existing content above is unchanged.

- **Where:** worktree `work/a20cg-gir-selfhost-worklist`,
  branch `work/a20cg-gir-selfhost-worklist`, claim name
  `a20cg-gir-selfhost-worklist` (registered via `tools/control.py` by the parent
  for 24h; the resuming worker must NOT release or renew it). This doc was moved
  `bugs/hard/` -> `bugs/xhard/` at park time; resume from the xhard path.
- **Commits on this branch:**
  - `c9b381b26` — `fire.py: port sibling async-runtime link fix (5ad126ed8) for
    self-host build` (the only code commit of this session; fire.py only).
  - The doc-move/park commit that carries this section (hash in the git log
    directly above `c9b381b26`).
  - No other commits. The bug's own fix was already landed on master before
    this session (see Status above: 2026-12-10 tag-writer half, 2026-12-11
    comprehension + part1-part2 `emit_calls.py` sites, sibling parts
    part1-part1/part1-part3 landed with docs deleted). This session landed no
    new tag-writer code; it only ported the build blocker below.
- **Pre-existing master defects checked (per parent note):**
  - (1) `_SELFHOST_SIGS['jit_compile_and_execute']` arity: ALREADY FIXED on
    master via `fd911352f`; verified this session the row declares 7 params.
    Not duplicated.
  - (2) `fire.py build_executable` async-runtime link condition: WAS present
    on this base (tested only root `c_code` inside `if cpp_code:`). Ported
    byte-identically from sibling commit `5ad126ed8`'s fire.py hunk in
    `c9b381b26`: runtime now linked when `fire_async_runtime.h` is in
    `c_code` or `cpp_code` or `sibling_cpp_objs` is non-empty (sibling CAS
    companions referencing `mojo_dyn_async_*`; unused object harmless).
    `fire.py` parses after the port. NOT yet gate-verified (see Remaining).

### Measured evidence (this session, 2026-12-13)

- `python3 test_gir_selfhost_worklist_part4_part1.py --pins` — 3/3 PASS.
- `python3 test_gimple_list_repr_precedence.py` — PASS.
- `python3 test_rowless_list_repr.py` — PASS.
- Reference shape: `fire.py --dump-full` on
  `tools/pydiff_corpus/strings/17_str_repr_bool_none.py` emits exactly
  1x `mojo_repr_list_kinds (` and 0x `_mojo_repr_list` in its `.ci`
  (generated `.ci` removed after the check; tree was otherwise clean).
- Scope re-confirmation: the remaining open-coded `_RuntimeKinded` writers in
  `emit_exprs.py` (lines ~13834/13845/13862) are inside
  `_lower_tuple_literal` — part 2, out of scope here. `_lower_list_literal`
  and `_append_container_word_element` have no open-coded writers left.
- Sibling-binary caveat (NOT evidence): the one finished self-host binary on
  the machine, `a20cd-selfhost/mojo_selfhost` (2026-12-13 08:35, sibling lane
  a20cd whose tree also passes the pins), was copied into this lane's out dir
  and probed once: verdict DIFFERENT, binary rc=1, no `.ci` produced — the
  binary cannot even read its input (`Error reading ...: object does not
  support the context manager protocol`; `sys.exit: module 'sys' is not
  compiled into this binary`). That is the sibling lane's known-broken binary,
  not a repr-routing divergence. The copy was deleted from this lane's out
  dir; do not reuse that binary as evidence either way.

### Build state at park time (UNVERIFIED)

- Launched: `python3 tools/memslot.py --gb 30 --minutes 45 --label
  a20cg-gir-selfhost-worklist -- python3 tools/selfhost_probe.py build
  a20cg-selfhost`
  (absolute out path, per sibling-lane hazard notes).
- Queued ~2h in memslot (80/96 GB in use, 17 ahead), then admitted.
  Generation completed enough to produce `fire.ci`; the `gcc -fgimple`
  compile of that TU (cc1) had run 18+ min under heavy sibling-build load
  when the 45-minute memcap limit approached (45 min is TOO SHORT for this
  build under load; siblings use `--minutes 240`).
- During generation, two non-fatal lines appeared:
  `ERROR: compiling imported module 'mojo.backend_gimple.cpp_core' ... 'api':
  a name bound to a container or pointer value ... refused` (the same lines
  appear in a sibling lane's build log; generation continued past them).
- The harness shell wrapping the build died ("process daemon stopped"),
  orphaning the tree. At park time, pid 5921 (`selfhost_probe.py build`)
  still showed alive at 47:27 elapsed with its memslot/memcap parents gone;
  whether it linked, was killed, or produced a binary is UNVERIFIED. Do not
  trust `a20cg-selfhost/`
  contents without checking timestamps/provenance; safest is a fresh build
  into a fresh absolute out dir. The park directive said not to wait for it.

### Exact remaining items (in order)

1. Build the self-host binary from this branch (fire.py must include
   `c9b381b26` or its landed equivalent):
   `python3 tools/memslot.py --gb 30 --minutes 240 --label a20cg-gir-selfhost-worklist -- python3 tools/selfhost_probe.py build /ABS/OUT`
   (absolute OUT; redirect output to a log file in the tmp opencode dir so a
   harness-shell death cannot lose it; expect ~2h memslot queue under load
   plus a long gcc TU — generation itself measured ~20 min admitted).
2. Run the Done-when test:
   `SELFHOST_OUT=/ABS/OUT python3 test_gir_selfhost_worklist_part4_part1.py`
   Expect pins PASS, probe verdict `identical` for `17_str_repr_bool_none`,
   and `mojo_repr_list_kinds (` in `/ABS/OUT/probe/17_str_repr_bool_none.ci`.
3. If it passes: this bug is fully fixed — DELETE this doc in the same commit
   and run `python3 tools/dangling_doc_refs.py --ratchet` until clean.
   If the probe is DIFFERENT specifically on repr routing for
   `str([True, None, False])`, fix only the tag writers named in Acceptance
   above; do not add a second repr dispatch beside `_list_repr_fn` and do not
   touch the tuple sites (part 2).
4. Because `c9b381b26` touches `fire.py`, the resuming worker also owes the
   stdlib check from CLAUDE.md's verification policy before calling the
   branch done: `python3 tools/suite.py stdlib` in the worktree (exit 0;
   `skip`/unexpected-failure counts must not increase). This was NOT run
   before parking.
5. Blockers/caveats: memslot queue time under sibling load (hours); no other
   blockers known. The known-broken sibling binary noted above must not be
   used to judge this bug.

## Status (2026-12-13, resume lane a20n79 — planning round, build admission blocked)

Branch `work/a20n79-gir-selfhost-worklist-part4-pa`. Doc moved
`bugs/xhard/` -> `bugs/hard/` in `47884ac7e`. **No compiler source changed
this round and no self-hosted verdict was observed** (no binary built from
this tree was admitted — see the queue facts below). Nothing here claims
`identical` or `DIFFERENT` for the self-hosted probe.

Established this round (measured fresh on the resumed tree):

- Pins 3/3 PASS: `test_helper_sets_row_and_both_word_marks`,
  `test_list_side_writers_use_the_helper`,
  `test_comprehension_append_uses_the_helper` (`--pins`).
- Neighbours PASS: `test_gimple_list_repr_precedence.py`,
  `test_rowless_list_repr.py`, and `test_ptr_registry.py --group
  kinds_table` (4 passed, 0 failed).
- Full Done-when form without `SELFHOST_OUT`: pins PASS, then
  `test_selfhost_probe_identical` FAILs with "SELFHOST_OUT is unset"
  (exit 1) — the designed fails-not-skips behaviour, not a probe verdict.
- Reference shape re-confirmed: `fire.py --dump-full` on
  `tools/pydiff_corpus/strings/17_str_repr_bool_none.py` emits exactly
  1x `mojo_repr_list_kinds (` and 0x `_mojo_repr_list` (generated `.ci`
  removed after the check; tree otherwise clean).
- Scope re-confirmed by tree-wide search: the only `_RuntimeKinded`
  writers left are the helper itself (`emit_infra.py:9553`, inside
  `mark_runtime_kinded_container`) and three open-coded sites in
  `emit_exprs.py` (13902/13913/13930) inside `_lower_tuple_literal`
  (13776-14037) — part 2, out of scope here. `_lower_list_literal` and
  `_append_container_word_element` have no open-coded writers left.
- Parked item 2 (`fire.py` async-runtime link) needs no port:
  `c9b381b26` is an ancestor of the resumed HEAD, and the landed form
  (`9cca6c7ca`, measured there as "selfhost_probe build now links") is
  the current `fire.py:1530` condition — link when
  `'fire_async_runtime.h' in c_code or sibling_cpp_objs`, hoisted after
  the sibling-object loop. (The `c9b381b26` variant also tested
  `cpp_code`; the landed form does not. Only revisit if a fresh build
  actually dies on undefined `mojo_dyn_async_*` — do not re-port
  speculatively.)

Queue facts (ticket 2908, mine; killed by exact pid after a `ps` tree
walk, verified removed from the ledger):

- Launched the gb30 build (`memslot --gb 30 --minutes 240`, absolute out
  dir, log redirected outside the tree). Memslot line at enqueue:
  "13 ahead in line; system used 115.4 GB (cap 120.0): waiting".
- At +4 min: 6 ahead, system used 112.8 GB. At +9 min: 3 ahead (a 30 GB
  ticket queued ~223 min, then two 24 GB tickets), system used 105.2 GB.
  At +14 min (kill): still 3 ahead, system used 106.3 GB avail 21.7 GB.
- Why it cannot admit in this slice: admission is strict-FIFO head-only
  plus the 120 GB system cap, so a 30 GB ticket needs system used
  <= 90 GB; measured used never dropped below 105.2 GB, the 30 GB head
  itself remained cap-blocked the whole window, and gb30 cannot sneak
  (sneak max is 8 GB). The build child never spawned; the out dir stayed
  empty. Killed memslot pid 17349 and its bash wrapper pid 17344 (the
  whole identified tree; no build child existed), confirmed both gone
  and the label absent from the ledger.

Exact integrator steps remaining (in order):

1. Build from this branch when the queue admits, with the log outside
   the tree so a harness-shell death cannot lose it:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label <lane> --
   python3 tools/selfhost_probe.py build <absolute-out-dir>`.
   Expect possibly hours of queue under sibling load; generation alone
   measured ~20 min admitted (PARKED section) plus a long gcc TU —
   45 min is too short, 240 is the number.
2. Run the Done-when test against that binary (sibling binaries are not
   proof): `SELFHOST_OUT=<absolute-out-dir> python3
   test_gir_selfhost_worklist_part4_part1.py`. Expect pins PASS, probe
   verdict `identical` for `17_str_repr_bool_none`, and
   `mojo_repr_list_kinds (` in the probe `.ci`.
3. If it passes, this bug is fully fixed: DELETE this doc from
   `bugs/hard/` in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` zero-NEW (citers seen
   2026-12-13: `bugs/focus/GIR_selfhost_worklist-part4.md:1` SPLIT line,
   the strings/20 tuple runtime-kinded part (closed 2026-12-14, lane a20n417,
   closing commit `a8f8df18b`),
   `bugs/focus/GIR_selfhost_worklist-part4-part5.md:8,57`). No
   `OPEN_WORK` regen.
4. If the probe is DIFFERENT specifically on repr routing for
   `str([True, None, False])`, fix only the tag writers named in
   Acceptance above; do not add a second repr dispatch beside
   `_list_repr_fn` and do not touch the tuple sites (part 2).
5. Stdlib: this round touched no compiled-path code, so no stdlib run
   was owed or made. If step 4 (or a build-blocker fix in `fire.py` /
   the compiled path) touches code, run `python3 tools/suite.py stdlib`
   exit 0 in the worktree before calling it done (the PARKED section's
   item 4 applies to such a change, not to the already-landed
   `c9b381b26`/`9cca6c7ca` ancestors).
