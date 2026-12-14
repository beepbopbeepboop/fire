# GIR self-host worklist part 2 part 2 part 2: the `add3(*[...])` list-literal spread shapes, binary verdict

Split from `GIR_selfhost_worklist-part2-part2` (hard). This part covers the two call shapes where a
list literal is spread into a user function with three parameters:

    add3(*[1], *[2, 3])          two literal spreads in one call (3 pairs, 2 source arguments)
    add3(*[n, n + 1, n + 2])     elements taken from variables (3 pairs, 1 source argument)

## Goal

Pin the reference lowering of both shapes, and get the self-hosted binary's verdict on them, so the
next round knows whether the list-literal arm (`emit_calls.py:13184-13200`) is a crash site at all.

## Acceptance

- Both shapes dump (`fire.py --dump-full`) to a call of `add3` with three arguments, and the reference
  run matches CPython (`321`, `654`).
- The doc's Status records the binary's `selfhost_probe` verdict for each shape, measured on a built
  `mojo_selfhost`. If both are `identical`, this part closes as "not the crash site" for these shapes.

## Done when

Test `test_gir_selfhost_worklist_part2_part2_part2.py` (added by this part, in the tree). It dumps
both shapes with `fire.py --dump-full` (about a second, no binary) and asserts each dump has an
`add3_<hash>(...)` CALL (after `=`, not the prototype) with three arguments.

    python3 test_gir_selfhost_worklist_part2_part2_part2.py

It passes now.

## Status (2026-12-12): reference pin landed; binary verdict still the integrator's

Landed: the test above. Measured on the reference dump:

- `add3(*[1], *[2, 3])` dump: `_t8 = add3_37bd8e (_t9, _t10, _t11);`, a three-argument call on the
  three element temporaries. Correct.
- `add3(*[n, n + 1, n + 2])` dump: `_t11 = add3_37bd8e (n, _t12, _t13);`, a three-argument call, with
  the non-literal elements unboxed through `mojo_unbox_plain` first. Correct.

Not measured: the self-hosted binary's dumps for these shapes. This worktree has no `mojo_selfhost`,
and a build is an integrator job (`python3 tools/selfhost_probe.py build <dir>`, about 15 minutes,
about 10 GB). The integrator runs:

    python3 tools/selfhost_probe.py probe <dir> <shape1.mojo> <shape2.mojo>

and records here, per shape, `identical` or `DIFFERENT`. The shape files are the two `SHAPES` entries
in `test_gir_selfhost_worklist_part2_part2_part2.py`. Note `probe` compares the binary's `--dump-full`
with `fire.py --dump-full`; it does not run the program.

Decision rule for the next round, from that verdict:

- Both `identical`: this arm is not the crash site for these shapes. Close this part, and look at the
  other parts of `GIR_selfhost_worklist-part2-part2`'s split.
- `add3(*[1], *[2, 3])` DIFFERENT only: the multi-spread count (3 pairs, 2 arguments). Look at the
  `len(arg_pairs) == _nargs` guard in `_expand_sole_spread_into_fixed_slots` (`emit_calls.py:13292`)
  and the ordinary positional binding in `_lower_named_call`.
- `add3(*[n, n + 1, n + 2])` DIFFERENT only: the per-element expansion (`emit_calls.py:13193-13200`)
  for a non-literal element.

Related: `print(*[1, 2, 3])` used to be wrong on the REFERENCE dump (it lowered
to a list repr, printing `[1, 2, 3]`); fixed by splicing literal spreads in
`_gen_print` (`_splice_known_arity_spreads`, `mojo/backend_gimple/emit_infra.py`,
commit 51a2237de), and that part's bug doc was deleted with the fix. That shape
is not in this part.

## Status (2026-12-13, planning round on branch `work/a20n15-gir-selfhost-worklist-part2-pa`): binary verdict still unmeasured — current tree does not self-host build at all

No production code changed this round. What landed, and what was measured:

- **Test strengthened (coverage landed):** `test_gir_selfhost_worklist_part2_part2_part2.py`
  now pins both acceptance halves — the three-argument dump call (as before) and
  `fire.py run` stdout equal to CPython on the same text (mirroring `reference_check` in
  the parent part's test; the CPython copy gets a trailing `main()` call). Verified PASS
  this round, exit 0: dump calls `add3` with 3 arguments and run prints `321` / `654`,
  identical to CPython for both shapes.
- **Current-tree binary build measured FAILING (new this round):**
  `tools/memslot.py --gb 24 -- python3 tools/selfhost_probe.py build <abs-out-dir>` on HEAD
  (`269636925`) dies at the gcc stage with "Compilation failed" — 34 gcc error lines in the
  generated GIMPLE (myinterpreter.py 24, fire_compiler.py 8, gimple_codegen.py 2), peak
  15.5 GB under the 24 GB ceiling, and no `mojo_selfhost` is produced, so there is nothing
  to probe. Distinct error sites, grouped:
  - `fire_compiler.py`: `expected expression before '(' token` at 10769, 10771, 10895,
    11032 (the `self._advance(); return self._parse_funcdef([])` semicolon shape), plus
    `invalid argument to gimple call` at 11169.
  - `gimple_codegen.py`: 5696 `expected expression before '-' token` (the
    `ggc._expand_sole_spread_into_fixed_slots(...)` call itself) and 5697
    `non-trivial conversion in 'integer_cst'`.
  - `myinterpreter.py`: `expected expression before '(' token` at 9017, 9026, 9405, 9415,
    9416, 9418, 11873 (the `self._assign_target(...)` shape); `invalid argument to gimple
    call` at 9019, 9028, 9342, 11874, 5264; and missing `_clscell_*` members
    (`_MojoFloatLiteralType` at 1504-1507, `frozendict` at 2608, `sentinel` at 2634).
  The shared shape (semicolon one-liners and underscore-method calls failing to lower in
  self-compilation, plus `_clscell_*` members) suggests one recent codegen change, but that
  is a hypothesis: bisect it, do not assume it. Bisect range: `9e5670197` (ancestor source
  whose 2026-12-13 binary linked and is still on disk in a sibling worktree) to HEAD
  `269636925`.
- **Ancestor-binary probe measured, unusable for the verdict:** probing the `9e5670197`
  binary with trivial + both shapes gives all `DIFFERENT`, rc=1, `use of unknown
  declaration 'print'` (trivial) / `'a'` (both shapes) — the same universal upstream crash
  the parked parent doc (`bugs/xhard/GIR_selfhost_worklist-part2-part2.md`) measured on its
  own binary, failing a two-line program before any call lowering. Caveat on top: that
  binary's `emit_calls.py` differs from HEAD's by ~1.7k lines, so even a working ancestor
  binary would not verdict HEAD's arm. No usable binary exists today; the arm question is
  still open, not answered either way.

### Current loci (the line numbers above in this doc are stale)

- List-literal spread arm: `lower_call_arg_pairs`, `mojo/backend_gimple/emit_calls.py:14888`,
  literal arm at 14948-14966 (each element lowered once, `_note_literal_arg_node` +
  `_box_escaping_dict_slot_read`, kind `'elem'`).
- Expander: `_expand_sole_spread_into_fixed_slots` at `emit_calls.py:15155`; the alignment
  guard is now 15213-15214 (`len(arg_kinds) != len(arg_pairs)` → unchanged), and an
  all-`'elem'` call (both shapes here) returns pairs unchanged at 15244-15250 — the
  ordinary positional binding in `_lower_named_call` is what consumes them.

### Exact next steps (next round executes without re-investigating)

1. Fix the HEAD self-host build break (sites above; integrator/other-lane programme, not
   this doc's arm). Bisect `9e5670197..269636925` with `selfhost_probe.py build` per step
   if the single-change hypothesis does not pan out immediately.
2. Rebuild with an ABSOLUTE out_dir (a relative one resolves inside the probe's temp build
   dir and is deleted with it): `python3 tools/memslot.py --gb 24 --minutes 240 --label
   <label> -- python3 tools/selfhost_probe.py build <abs-dir>` (measured peak 15.5 GB).
3. Probe a trivial control program first, then both shapes (texts are the `SHAPES` entries
   in the test above): `python3 tools/selfhost_probe.py probe <abs-dir> trivial.mojo
   s1.mojo s2.mojo`. If the trivial control is not `identical`, the universal crash is
   still present — stop and fix that, not this arm.
4. Decision rule, remapped to current loci: both `identical` → this arm is not the crash
   site for these shapes: delete this doc in that commit, fix the citations in
   `bugs/hard/GIR_selfhost_worklist.md` and the SPLIT line of
   `bugs/xhard/GIR_selfhost_worklist-part2-part2.md`, and run
   `python3 tools/dangling_doc_refs.py --ratchet` clean. `s1` DIFFERENT only → the
   multi-spread `'elem'` handling / ordinary positional binding (expander bypass at
   15244-15250). `s2` DIFFERENT only → per-element lowering in the literal arm
   (14960-14965) for non-literal elements.
5. If code changes in `emit_calls.py`: `python3 tools/suite.py stdlib` per CLAUDE.md, plus
   the named test above must still pass both halves.

### Proving tests

- `python3 test_gir_selfhost_worklist_part2_part2_part2.py` — PASS this round (both halves).
- Step 3's probe verdicts (trivial control + both shapes) — the missing measurement.

## Status (2026-12-13, round 2 on branch `work/a20n194-gir-selfhost-worklist-part2-pa`, HEAD `d8f203b66`): gb30 build admitted and ran — still dies at gcc, same break family; no binary, no probe verdict claimed

No production code changed this round. Measured on this HEAD:

- **Reference half PASS again:** `python3 test_gir_selfhost_worklist_part2_part2_part2.py`
  exit 0 — both dumps call `add3` with 3 arguments and `fire.py run` prints
  `321` / `654`, identical to CPython.
- **The a20n91 load fix is present but does not unblock this build:** land
  commit `1c1b478ff` (`__dataclass_fields__` registration) is an ancestor of
  HEAD (`git merge-base --is-ancestor`, measured), so compiled binaries load
  now — but the self-host build still never produces a binary (below).
- **Build admitted after a queue wait, then gcc-failed (fresh measurement):**
  `tools/memslot.py --gb 30 --minutes 120` ticket #3333 enqueued at
  90.0/96.0 GB reserved, 3 ahead, system used 72.6 GB (the 120 GB system cap
  was not the binding gate; the 96 GB budget was). It was admitted when an
  earlier gb30 holder finished, ran the whole reference dump, and died at
  the gcc stage: `build failed`, child exit 1, peak 18.7 GB under the 30 GB
  ceiling, no `mojo_selfhost` produced — so still nothing to probe, and no
  sibling lane's binary/build verdict is claimed here (CAS fingerprint
  includes the worktree path). 36 `: error:` diagnostics in the build log;
  27 distinct real gcc sites (+1 echoed example line from generated source
  text). First error in log order, and the full distinct site list:
  - `fire_compiler.py`: 10841, 10843, 10967, 11104 `expected expression before
    '(' token` (the `self._advance(); return self._parse_funcdef([])`
    semicolon / one-line-suite return shapes at 10841-10843 today); 11241
    `invalid argument to gimple call`.
  - `gimple_codegen.py`: 5696 `expected expression before '-' token` (the
    `ggc._expand_sole_spread_into_fixed_slots(...)` delegation call);
    5697 `non-trivial conversion in 'integer_cst'`.
  - `myinterpreter.py`: 9019, 9028, 9407, 9417, 9418, 9420, 11984
    `expected expression before '(' token`; 9021, 9030, 9344, 11985, 5266
    `invalid argument to gimple call` (5266 also `non-trivial conversion in
    'integer_cst'`); missing `_clscell_*` members at 1504-1507
    (`_MojoFloatLiteralType` `_clscell_infinity`/_nan/_negative_infinity/
    _negative_zero), 2608 (`frozendict` `_clscell___slots__`), 2634
    (`sentinel` `_clscell___slots__`).
  This is the same family round 1 measured (34 error lines at `269636925`)
  and that a20n87 measured via the `mojoc` suite step (`087ea9afe`, ancestor
  of HEAD: `expected expression before '('` at `fire_compiler.py:10841`,
  `gimple_codegen.py:5696`, missing `_clscell_*` at `myinterpreter.py:1504`)
  — sites shifted slightly (11241, 11984), family unchanged. Not bisected
  this round, deliberately: the first site is not a bounded single-site bug
  but a shared lowering shape across three files plus the distinct
  `_clscell_*` member mechanism, and that break is owned by the xhard
  stage1 / `mojoc`-build programme docs, not by this doc's spread arm.

### Current loci (supersede the round-1 loci)

- List-literal spread arm: `lower_call_arg_pairs`,
  `mojo/backend_gimple/emit_calls.py:15207`; literal arm at 15267-15285
  (each element lowered once at 15279-15284, `_note_literal_arg_node` +
  `_box_escaping_dict_slot_read`, kind `'elem'`).
- Expander: `_expand_sole_spread_into_fixed_slots` at `emit_calls.py:15474`;
  alignment guard 15532 (`len(arg_kinds) != len(arg_pairs)` → unchanged);
  an all-`'elem'` call (both shapes here) returns pairs unchanged at
  15566-15569 — ordinary positional binding in `_lower_named_call` consumes
  them. (`gimple_codegen.py:5695-5696` is the delegation wrapper — itself
  one of the gcc error sites above.)

### Exact next steps (next round executes without re-investigating)

1. Fix the HEAD self-host/`mojoc` gcc break (sites above; xhard stage1
   programme, not this doc's arm). Only then can any binary verdict exist.
2. Rebuild gb30 with an ABSOLUTE out_dir (round-2 measured peak 18.7 GB):
   `python3 tools/memslot.py --gb 30 --minutes 120 --label <label> --
   python3 tools/selfhost_probe.py build <abs-dir>`. Expect a queue wait
   while other gb30 holders run (budget 96 GB binds before the 120 GB
   system cap); the ticket is admitted FIFO when a holder finishes.
3. Probe a trivial control program first, then both shapes (texts are the
   `SHAPES` entries in the test above): `python3 tools/selfhost_probe.py
   probe <abs-dir> trivial.mojo s1.mojo s2.mojo`. Trivial control not
   `identical` → universal crash still present; stop, fix that, not this arm.
4. Decision rule, remapped to current loci: both `identical` → not the crash
   site for these shapes: delete this doc in that commit, fix the citations
   in `bugs/hard/GIR_selfhost_worklist.md` (line 95) and the SPLIT line of
   `bugs/hard/GIR_selfhost_worklist-part2-part2.md` (line 1), and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero NEW citations.
   `s1` DIFFERENT only → multi-spread `'elem'` handling / ordinary positional
   binding (expander bypass at 15566-15569). `s2` DIFFERENT only → per-element
   lowering in the literal arm (15279-15284) for non-literal elements.
5. If code changes in `emit_calls.py`: `python3 tools/suite.py stdlib` per
   CLAUDE.md, plus the named test above must still pass both halves.

### Proving tests

- `python3 test_gir_selfhost_worklist_part2_part2_part2.py` — PASS this
  round, exit 0 (both halves, HEAD `d8f203b66`).
- Step 3's probe verdicts (trivial control + both shapes) — still the
  missing measurement; the gcc break above is the blocker, measured fresh
  this round on this HEAD.
