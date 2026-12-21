SPLIT: none open — part1 closed (`51a2237de`); part2 closed by probe-identical in the a20n437 round, closing commit `5415aa2cf`; both child docs deleted.

# GIR self-host worklist part 2 part 2: the list-literal spread arm of `lower_call_args`

Split from `GIR_selfhost_worklist-part2` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`, and the one-pair path of `lower_call_args` is the named suspect.
Its spread arms are tuple-slots (part 3), list/tuple-literal (this part) and unknown-arity (part 1);
the `**` family is part 4. This part takes the list-LITERAL spread arm,
`mojo/backend_gimple/emit_calls.py:13184-13193`, which expands `f(*[1, 2])` into one pair per
element.

The other arms are separate parts and must not be touched here:
the unknown-arity `*x` arm (part1, closed by cc5128556/80affbe4d, a20n433; doc deleted),
the tuple-slot spreads (part 3, closed by probe-identical on a
from-tree binary; its pin test `test_gir_selfhost_worklist_part2_part3.py`
stays), and
`GIR_selfhost_worklist-part2-part4.md` (the `**dict` binder, `emit_calls.py:331`).

## Goal

Make `funcs/28`'s list-literal spread calls compile and run under the self-hosted compiler with
CPython's stdout and exit code: `add3(*[1], *[2, 3])` (two literal spreads in one call),
`add3(*[n, n + 1, n + 2])` (elements from variables), and `print(*[1, 2, 3])`.

## Measured (2026-12-10, this worktree)

- The reference path is correct and is the oracle: all three shapes are `SAME` under
  `python3 fire.py run` against `python3`, and `funcs/28` itself exits 0 with CPython's output.
- The arm lowers each literal element into its own pair (`emit_calls.py:13188-13192`), so
  `arg_pairs` has one entry per ELEMENT, not one per source argument
  (`add3(*[1], *[2, 3])` is 3 pairs for 2 source arguments).
- The value-consuming consumer `_expand_sole_spread_into_fixed_slots` only packs and expands when
  `len(arg_pairs) == len(node.args)` (`emit_calls.py:13283`). That is FALSE for these shapes, so
  the packing is skipped and the expanded pairs go to `_lower_named_call`'s ordinary
  positional binding. The one-pair packing is therefore not what these calls exercise — if one of
  them fails on the binary, the cause is what the ordinary path does with an element pair.
- There is no self-hosted binary in this worktree; building one is ~15 min / ~10 GB
  (`tools/selfhost_probe.py`), an integrator job for a light worker.
- The worklist measured the crash on mojoc43; this worktree cannot re-measure it, so which arm
  fails is still unconfirmed.

## Acceptance

- The three shapes above are OK under the self-hosted binary (probe verdict OK, exit 0, CPython's
  output), and `funcs/28` is OK once parts 1, 3 and 4 also cover their arms.
- The doc records which of the three places the failure is in — the per-element expansion, the
  `len(arg_pairs) == _nargs` guard that skips the packing, or the ordinary positional binding —
  measured on the binary, not inferred.
- Reference behaviour is unchanged: the three shapes still print CPython's output under
  `fire.py run`.

## Done when

Test `test_gir_selfhost_worklist_part2_part2.py` (in the tree since 2026-12-11). It writes the three
shape programs into a scratch directory and asserts `python3 fire.py run` on each equals CPython on
the same file (with a trailing `main()` call). It then runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> <prog1> <prog2> <prog3>` and asserts exit 0 (every
verdict `identical`). It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py

The reference half passes now. The self-hosted half needs the binary, whose ~15-minute build is the
integrator's, exactly as for `test_selfhost.py`. Note the probe compares `--dump-full` output, not the
program's run output (see Status 2026-12-11).

## Status (2026-12-11): test corrected to the real probe interface; binary still unmeasured

Landed: the Done-when test above. It replaces the `OK`-verdict interface from the previous round,
which `selfhost_probe.py` does not have. The reference half is verified: `fire.py run` equals CPython
on all three shapes, exit 0. The binary half was NOT run: no `mojo_selfhost` exists in this worktree,
and the light-worker rules exclude the build.

Still open:

- Which place fails on the binary (per-element expansion `emit_calls.py:13193-13200`, the
  `len(arg_pairs) == _nargs` guard at `:13292`, the ordinary positional binding, or the `print`
  builtin) is unmeasured. The integrator must build the binary and run
  `python3 tools/selfhost_probe.py probe <dir> <the three shape files>` to get the verdicts.
- The probe checks the binary's `.ci` dump only. Whether the self-hosted binary runs programs
  correctly (stdout and exit code equal to CPython) is still unestablished; no in-tree mode does that.
- Acceptance is not met yet: no fix, and no verdict on the binary.

Next step for the next round: once a binary exists, run the probe on the three shapes; the verdict
per shape decides the place above, and that is the round's first fix target.

## Status (2026-12-13): binary built and probed; two HEAD build blockers fixed; arm verdict still blocked by the universal unknown-declaration crash

Verdict: partial. The binary now exists (two measured HEAD build blockers
fixed below), and all three shapes were probed on it — but every shape is
`DIFFERENT` for a reason upstream of this arm, so which place fails (the
per-element expansion, the `len(arg_pairs) == _nargs` guard, the ordinary
positional binding, or the `print` builtin) is still unmeasured. The doc is
NOT deleted: the Done-when test's binary half cannot pass until the crash
below is fixed and the binary rebuilt.

### Measured on the binary (this round)

Built with `tools/selfhost_probe.py build` under memslot --gb 30 (absolute
out_dir — see the hazard note): links, peak 13.5 GB, `mojo_selfhost` produced.
(The first build attempt this round got past the sig fix and died at link
with the dyn-async undefined symbols of blocker 2 below; that is how
blocker 2 was measured here.)

    $ python3 tools/selfhost_probe.py probe <dir> s1.mojo s2.mojo s3.mojo
    s1  rc=1  utf8-ok DIFFERENT (1491 diff lines)
       stderr: ...s1.mojo:2:12: error: use of unknown declaration 'a'
    s2  rc=1  utf8-ok DIFFERENT (1492 diff lines)
       stderr: ...s2.mojo:2:12: error: use of unknown declaration 'a'
    s3  rc=1  utf8-ok DIFFERENT (1442 diff lines)
       stderr: ...s3.mojo:2:5: error: use of unknown declaration 'print'

The crash is universal, not a spread shape: the same binary fails a two-line
program (`x = 1` / `print(x)`) with `use of unknown declaration 'print'` and
`'x'`, stack `compile_to_gimple -> gimple_codegen__run_pipeline -> mojo_raise`
(frames in the run log). It fires in `unknown_decl_check.check_module`
(`gimple_codegen.py:7675`), before codegen reaches any call lowering, so no
shape in this part — indeed no program — gets a `.ci` from this binary yet.
This is the same separate HEAD breakage the part9-part2 lane recorded
(2026-12-13) and is being worked in the unknown-decl lane (uncommitted
`unknown_decl_check.py` work there); it is not this part's arm and was not
touched here beyond measuring it.

Done-when test with `SELFHOST_OUT=<dir>`: reference half PASS (`reference
path matches CPython on 3 shapes`), binary half FAIL (all three DIFFERENT,
above). It will pass when the crash is fixed and the binary rebuilt — same
shape as part9-part2's test.

Reference path re-verified this round: `fire.py run` prints `321` / `654` /
`1 2 3` (exit 0) on the three shapes, identical to CPython with a trailing
`main()` call.

### Enabler fixes landed in this commit (both measured HEAD build failures)

Identical to the fixes sibling lane part9-part2 landed on its branch in
`9cca6c7ca` (that commit is the source of the wording; landing dedupes):

1. `gimple_codegen.py`: `_SELFHOST_SIGS['jit_compile_and_execute']` listed 6
   C parameters; `0380f37fa` added `gcc_extra_flags` as the 7th. Every
   self-host build failed at gcc with "conflicting types". Row corrected to
   7 `int64_t` slots, and `jit_compile_and_execute` added (arity-only,
   home=None) to the subjects of
   `test_handwritten_selfhost_signature_tables_match_the_source` in
   `test_gimple.py`, which previously never checked this free function.
   Verified against `inspect.signature(fire.jit_compile_and_execute)`
   (7 == 7) and by `test_selfhost_sig_types_declared.py` PASS.
2. `fire.py` (`build_executable`): `fire_async_runtime.cpp` was compiled/
   linked only inside `if cpp_code:` against the root module's C, so a
   sibling cpp_async CAS object referencing `mojo_dyn_async_register` /
   `_lookup` / `_unregister` / `mojo_async_schedule_ready` linked without
   its runtime and died with undefined symbols (measured here: first build
   attempt, link failure from a CAS sibling object). Hoisted after the
   sibling-object loop, condition `'fire_async_runtime.h' in c_code or
   sibling_cpp_objs`, mirroring `driver.py`. After this, `selfhost_probe
   build` links (peak 13.5 GB).

Hazard measured by sibling lanes and applied here: `selfhost_probe.py build`
copies the finished binary out while chdir'd into its temporary build dir,
so a RELATIVE out_dir resolves inside the temp dir and is deleted with it
(build reports "Built:" but nothing lands). Always pass an absolute out_dir.

### Verification here

- Reference shapes vs CPython: PASS (above).
- Done-when test `test_gir_selfhost_worklist_part2_part2.py` with
  `SELFHOST_OUT=<built dir>`: reference PASS, binary FAIL for the universal
  crash above (expected until that lane lands).
- Probe: all three shapes DIFFERENT (above) — the arm verdict is the
  remaining item, not a new failure of this arm.
- `python3 tools/suite.py stdlib` (with `MEMLIMIT_GB=8`): exit 0,
  `stdlib-syntax` PASS (peak 4.4 GB); `stdlib-dylib` is registry-DISABLED
  (`bugs/gate-stdlib-dylib.md` is the switch) and was not run.
- `test_selfhost_sig_types_declared.py` PASS; `py_compile` clean on
  `fire.py` / `gimple_codegen.py` / `test_gimple.py`.

### Exact next step (next round, executes without re-investigating)

1. Fix landed for the universal unknown-declaration crash (two-line repro
   above; `unknown_decl_check` family — the sibling lane's work). Confirm
   the built binary compiles the two-line program before anything else.
2. Rebuild with an ABSOLUTE out_dir:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label <label> --
   python3 tools/selfhost_probe.py build <abs-dir>`, then
   `python3 tools/selfhost_probe.py probe <abs-dir> <s1> <s2> <s3>` on the
   three shapes (same texts as the test's `SHAPES`).
3. Read the per-shape verdict and record which place fails, per the
   2026-12-10 plan below (`s2` only → per-element expansion; `s1` only →
   the `len(arg_pairs) == _nargs` guard / positional binding; `s3` only →
   the `print` builtin path; none fails → this arm is not the crash site:
   say so here and delete this doc in that commit — funcs/28 itself also
   needs parts 1, 3 and 4 — then run
   `python3 tools/dangling_doc_refs.py --ratchet`).
4. `SELFHOST_OUT=<abs-dir> python3 test_gir_selfhost_worklist_part2_part2.py`
   must pass both halves in that commit.

## Notes

- Measure before changing anything: run the three shapes on the binary and record which one fails.
  If none fails, this arm is not the crash site — say so here and close the part; do not invent a
  fix for it.
- If only `add3(*[1], *[2, 3])` fails while a single literal spread passes, the cause is the
  multi-spread count (more pairs than source arguments), not the per-element lowering.
- A tuple literal (`*(1, 2)`) is part 3's arm when `_tuple_slot_types` has it (the slots check at
  `emit_calls.py:13168` runs first); do not move that shape here.

## Status (2026-12-10): planning round, no fix landed

Measured this round:

- **Reference path, all three shapes: SAME as CPython.** `python3 fire.py run <f>` prints `321`,
  `654`, `1 2 3` (exit 0), and `python3 <f>` with a trailing `main()` call prints the same.
  (Without the trailing call CPython prints nothing: the Mojo files do not call `main()`
  themselves, and `fire.py run` does.) The shapes are `add3(a, b, c) = a + 10*b + 100*c` with
  `add3(*[1], *[2, 3])`, `add3(*[n, n + 1, n + 2])` with `n = 4`, and `print(*[1, 2, 3])`.
- **Self-hosted binary: NOT measured.** There is no `mojo_selfhost` in this worktree, and building
  one (~15 min, ~10 GB via `tools/selfhost_probe.py build`) is an integrator job. Which arm (if
  any) fails on the binary is therefore still unknown. Nothing in this round changed code.
- **The list-literal arm already has per-element lowering** (`emit_calls.py:13193-13200`), with a
  comment that says it fixed a parameter binding case (params/30) and the `add3(*[1], *[2, 3])`
  packing (funcs/28). So the crash may already be gone, or may sit behind one of the other arms.
  The doc's Notes say to measure first, and this round could not.
- **The Done-when test cannot pass as written.** `tools/selfhost_probe.py probe` does not emit
  `OK` verdicts. It runs `<exe> --dump-full <prog>`, compares the `.ci` dump against
  `fire.py --dump-full` of the same file, and prints `identical` or `DIFFERENT` (plus a UTF-8
  check). It never runs the program and never compares stdout. `test_gir_selfhost_worklist_part10.py`
  is the in-tree pattern that uses the binary directly (`exe --dump-full file`, exit code and
  output). Note: the only binary mode the tree uses is `--dump-full`; this round did not establish
  whether the self-hosted binary has a program-run mode, so "CPython's stdout" from the binary is
  unverified.
- `_expand_sole_spread_into_fixed_slots` returns early unless `len(arg_pairs) == _nargs`
  (`emit_calls.py:13292`). The literal arm makes `arg_pairs` longer than `node.args` for
  `add3(*[1], *[2, 3])` (3 pairs, 2 args) and for `print(*[1, 2, 3])` (3 pairs, 1 arg), so the
  packing is skipped and these calls use the ordinary positional binding in `_lower_named_call`.
  Likewise `add3(*[n, n + 1, n + 2])` is 3 pairs for 1 argument.

Plan for the next round (executes without re-investigating):

1. Build the binary once, under the budget: `python3 tools/memcap.py --limit-gb 30 -- python3
   tools/selfhost_probe.py build <dir>`, then run `probe` under `tools/memslot.py --gb 8` on the
   three shapes (write them into `<dir>/probe` first, or use a corpus directory).
2. Read the verdict per shape. Record in this doc which place fails:
   - `s2` fails only: the per-element expansion (`emit_calls.py:13193-13200`) or the element
     lowering. Look at `_note_literal_arg_node` and `_append_vararg_element`.
   - `s1` fails only (multi-spread, more pairs than arguments): the `len(arg_pairs) == _nargs`
     guard at `:13292` plus positional binding in `_lower_named_call`.
   - `s3` fails only: the `print` builtin path, which is outside this part; file it.
   - None fails: close this part as "not the crash site" and delete the doc only if the
     binary's `funcs/28` run is OK with parts 1, 3 and 4 covered.
3. Replace the Done-when test with one that matches the real interface: `SELFHOST_OUT` must hold
   `mojo_selfhost`, the test runs `exe --dump-full <prog>` on each shape and compares the `.ci`
   with `fire.py --dump-full`, and it FAILS (not skips) when the variable is unset. Add a separate
   assertion that `fire.py run` equals CPython, which runs without the binary and passes now.

Verified this round: `python3 fire.py run` and `python3 <file>` (with `main()`) agree on all three
shapes. The tree is unchanged.

## PARKED (2026-12-13, owner directive): cold-resume state

Parked per owner directive 2026-12-13 (all fix work stopped; accumulated
work lands to master as-is). This section is the complete resume state;
everything above is intact history.

- Claim: `a20cc2-gir-selfhost-worklist` (held by the parent, 24h; do not
  release/renew from the resumed round without parent instruction).
- Worktree: `work/a20cc2-gir-selfhost-worklist`,
  branch `work/a20cc2-gir-selfhost-worklist`. Never edit master checkout.
- Commits on this branch:
  - `b328a4b00` — GIR selfhost worklist part2-part2: binary probed, blocked
    by universal unknown-decl crash; fix two self-host build blockers
    (`_SELFHOST_SIGS` 7th param; fire.py async-runtime link hoist; identical
    to sibling p9p2 `9cca6c7ca`, landing dedupes). Includes the 2026-12-13
    Status above.
  - `a935a3282` — PARK checkpoint: unknown-decl v2 port + guarded
    `mojo_is_tuple` emission. Tree clean after this commit; nothing was
    left uncommitted at park time.
  - (this PARKED doc move commit — hash in `git log` on the branch.)
- Binary: last successful self-host build is in
  `build/selfhost-a20cc2/mojo_selfhost` (absolute out_dir; build log
  `build2.log`, peak 13.4 GB). It contains the v2 unknown-decl fix but NOT
  the `mojo_is_tuple` guard fix below (that fix was verified in generated C
  and on a reference-compiled program, then parked before a rebuild).

### What was measured after the 2026-12-13 Status above

1. Unknown-decl v2 ported (provenance in `a935a3282`): from p9p2's
   uncommitted worktree file on `work/a20-gir-selfhost-worklist-part9-part2`
   (their branch tip at port time was still `9cca6c7ca`; part2b's committed
   v1 is `de26875e9` on `work/a20-gir-selfhost-worklist-part2-part4-`).
   Base file here was byte-identical to p9p2 HEAD, so the port is exact.
   - Reference `test_unknown_decl_check.py`: PASS.
   - Generated C (single-module `compile_to_gimple`, do_imports=False):
     base `mojo_or_word`×2 + `mojo_in_dispatch_int`×3 →
     v2 **0/0**.
   - Ladder on rebuilt binary: `print(1)` and `x = 1; print(x)` both
     `--dump-full` rc=0, "Generated …ci" — the universal crash is gone.
2. Probe on that binary (s1/s2/s3 = the three shapes):
   - s1 `add3(*[1], *[2, 3])`: rc=139 SIGSEGV `mojo_is_tuple` addr=0x2a,
     DIFFERENT.
   - s2 `add3(*[n, n+1, n+2])`: rc=139 SIGSEGV same locus, DIFFERENT.
   - s3 `print(*[1, 2, 3])`: rc=0 but DIFFERENT + BAD-UTF8.
   Bisected: crash reproduces with NO spread call at all — a def-only
   program `return a + 10 * b + 100 * c` crashes; narrowed to `10 * b`
   (literal × variable; `a * b`, `a + b`, `a` all fine). Stack:
   `_fwl_collect` (emit_exprs) via `_fw_annotated_locals` census while
   lowering the return. Root cause measured in generated C:
   `_fwl_collect(node, ...)`'s `node` param is statically `MojoList *`
   (inferred from its body-list caller), it recurses on every field value
   `_fwg_children` yields including IntLiteral scalars (tagged words,
   e.g. 42 for literal 10), and `isinstance(node, (list, tuple))` lowered
   to an unconditional `mojo_is_tuple(node)` beside the
   registered-list guard — dereferencing the tagged word.
3. Fix landed in `a935a3282` (not yet binary-verified): the tuple question
   in `_isinstance_one_type`'s list arm (`emit_calls.py`) and both
   `type().__name__` arms (`emit_exprs.py`) now emit registry-guarded
   `mojo_isinstance_p(_, 8)` instead of raw `mojo_is_tuple`.
   Verified so far: emit_exprs module C has 0 raw `mojo_is_tuple (` calls;
   a reference-compiled program answers `isinstance`/type-name queries
   identically to CPython. NOT verified: rebuilt self-host binary, probe,
   Done-when test, suite stdlib for this change.

### Remaining items on resume (in order)

1. Rebuild self-host with ABSOLUTE out_dir under memslot gb30:
   `OUT=<abs>`; `python3 tools/memslot.py --gb 30 --minutes 240 --label
   a20cc2-gir-selfhost-worklist -- python3 tools/selfhost_probe.py build
   "$OUT"` (relative out_dir loses the binary in temp cleanup — measured).
   Expected peak ~13.5 GB. Ladder sanity first: `print(1)`, `print(x)`,
   and the `10 * b` def-only shape must all dump rc=0.
2. Probe s1/s2/s3 (`tools/selfhost_probe.py probe "$OUT"`, shapes in
   `.tmp/a20cc2-shapes/s{1,2,3}.mojo` or regenerate from the test's
   `SHAPES`). Record per-shape verdicts. If a shape still differs, the
   first divergence is now expected in the spread lowering itself —
   bisect there (per-element expansion vs `len(arg_pairs)==_nargs` guard
   vs positional binding vs print path; see the 2026-12-10 plan above)
   and fix THAT (this part's actual scope). Note s3 was rc=0/BAD-UTF8
   before the guard fix — recheck its diff after rebuild.
3. Done-when: `SELFHOST_OUT="$OUT" python3
   test_gir_selfhost_worklist_part2_part2.py` must pass BOTH halves
   (reference already passes; binary half last failed on the crashes
   above). Also rerun `test_selfhost_sig_types_declared.py` and
   `python3 tools/suite.py stdlib` (MEMLIMIT_GB=8 acceptable, say so in
   the commit) covering the `a935a3282` codegen-emission change.
4. Deletion bar: delete this doc (from `bugs/xhard/`) in the same commit
   as the passing Done-when run, then
   `python3 tools/dangling_doc_refs.py --ratchet` until clean. (funcs/28
   as a whole also needs parts 1, 3, 4 — separate docs.)

### Caveats / unverified at park time

- No probe or Done-when run was queued or in flight at park time (last
  background runs all completed; memslot queue state not checked).
- `a935a3282`'s emission change has no self-host binary evidence yet;
  reference evidence only (generated C + compiled reference program).
- Sibling lanes p9p2/part2b were actively editing the same loci on their
  branches; expect textual overlap at landing (identical-fix dedupe is
  the integrator's mechanism — do not attempt to coordinate mid-round).
- Suite stdlib was PASS (exit 0, MEMLIMIT_GB=8) on `b328a4b00`'s tree in
  round 1; it has NOT been rerun over `a935a3282`.

## Status (2026-12-13, a20n88 resume): planning round — gb30 build admission blocked at the 120 GB cap; no binary verdict claimed

Verdict: planning (outcome 3). No code changed this round. The PARKED
enablers are already on master and this round re-verified the reference
half, but no self-hosted binary built from this tree exists, so the
per-shape verdict (which place fails) is still unmeasured and NO probe
verdict is claimed for any shape. The doc is NOT deleted.

### Landed/state on this HEAD (measured)

- Unpark move: `e51c76435` (`git mv` bugs/xhard → bugs/hard, alone).
- `b328a4b00` and `a935a3282` are both ancestors of HEAD
  (`git merge-base --is-ancestor`): the `_SELFHOST_SIGS` 7th-param fix,
  the `fire.py` async-runtime link hoist, the unknown-decl v2 port, and
  the guarded `mojo_isinstance_p(_, 8)` emission are all in. The
  unknown-decl family gained one more landed round after the park
  (bound-side `_as_str` completion, `54ad2e73f`/`920e2088e`).
- Guard present on HEAD by inspection: `emit_calls.py:9492` and
  `emit_exprs.py:2986,3218` emit `mojo_isinstance_p(_, 8)`; raw
  `mojo_is_tuple (` remains only in comments. Per the part9 chain
  status on master, those fixes landed but were "unrebuilt" — still no
  binary evidence for the guard fix, and none is claimed here.
- Current arm locations (supersede the PARKED `13184` refs):
  list/tuple-literal spread expansion at `emit_calls.py:15138-15156`
  in `lower_call_arg_pairs` (def at `:15078`), per-element
  `_note_literal_arg_node` at `:15152`; the packing consumer
  `_expand_sole_spread_into_fixed_slots` (def `:15345`) now declines on
  `len(arg_kinds) == 0 or len(arg_kinds) != len(arg_pairs)` (~`:15405`)
  rather than the old `len(arg_pairs) == _nargs` — re-derive the
  hypothesis from the kinds, not the parked line.

### Reference re-verified (named quick test, binary half unrun by design)

    $ python3 test_gir_selfhost_worklist_part2_part2.py
    PASS: reference path matches CPython on 3 shapes
    FAIL: SELFHOST_OUT is unset; ...   (exit 1, by the test's design)

A gb8 memslot attempt for this test queued the same way as the build
(system used 105–118 GB, 11 ahead); that wrapper was killed by exact
pid after `ps` identification and the light test run directly.

### Build admission (measured queue; no probe verdict exists)

- A gb30 `--minutes 240` build from THIS tree was enqueued under
  `tools/memslot.py` (label `a20n88-gir-part2p2-build`, ticket 2985,
  absolute out dir under this worktree's `build/`). The ledger showed
  11 tickets / 232 GB ahead in strict FIFO — head ticket 2506 (gb30)
  already waiting ~4 h, three gb24 tickets of a running gate suite,
  and the queued gb30 sibling builds — with system used 105.2 GB
  rising to 117.9 GB against the 120 GB system cap and 0 GB of the
  96 GB budget reserved, so the head gb30 job (needs system used at
  or below ~90 GB) could not admit.
- The queued wrapper was killed by exact pid (memslot pid 50479,
  SIGTERM after `ps` identification); its ticket is gone from the
  ledger and no binary was produced. Sibling queued builds are not
  proof for this tree (the self-host fingerprint folds in the build
  source dir, so a sibling binary is a different key) and were not
  used. No CAS shortcut exists for a fresh worktree path.

### Exact integrator steps (next round, in order)

1. `python3 tools/memslot.py status` until the FIFO head clears
   (system used at or below ~90 GB, gb30 tickets ahead gone). Do not
   jump the queue or raise the cap.
2. Build from this tree with an ABSOLUTE out_dir (relative loses the
   binary in temp cleanup — measured in PARKED):
   `python3 tools/memslot.py --gb 30 --minutes 240 --label <label> -- python3 tools/selfhost_probe.py build <abs-dir>`
   (expected peak ~13.5 GB).
3. Ladder sanity first: `print(1)`, `x = 1; print(x)`, and the
   def-only `10 * b` shape must all `--dump-full` rc=0 (the guard-fix
   repro from PARKED §What was measured, item 2).
4. Probe the three shapes (same texts as the test's `SHAPES`):
   `python3 tools/selfhost_probe.py probe <abs-dir> s1.mojo s2.mojo s3.mojo`.
   Record per-shape verdicts and which place fails — per-element
   expansion (`emit_calls.py:15138-15156`), the kinds-length decline
   (~`:15405`) / ordinary positional binding, or the `print` builtin
   path (s3 was rc=0/BAD-UTF8 before the guard fix; recheck).
5. `SELFHOST_OUT=<abs-dir> python3 test_gir_selfhost_worklist_part2_part2.py`
   must pass BOTH halves in the fixing commit.
6. If a shape is DIFFERENT: fix only this part's arm (step 4's named
   place), rebuild (step 2), re-probe. Verification owed for any code
   change: named test + `test_selfhost_sig_types_declared.py` +
   `python3 tools/suite.py stdlib` exit 0 (`MEMLIMIT_GB=8` acceptable;
   the a935 emission change has still never had a stdlib run recorded
   against it — PARKED caveat stands until someone runs it). No
   gate/bootstrap/native/full check by the lane.
7. Deletion bar: all three shapes identical under a binary built from
   this tree, failing place recorded (or "none fails" — then this arm
   is not the crash site; say so), reference unchanged. Only then
   delete this doc (from `bugs/hard/`) in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero NEW.
   funcs/28 as a whole also needs parts 1, 3 and 4 — separate docs.

## Status (2026-12-14, a20n449 census + reference round): both child prerequisites already landed; reference half PASS on HEAD `1bb257593`; binary half (all three shapes, this tree) still owed

Census (measured, `git merge-base --is-ancestor` against HEAD `1bb257593`):

- `51a2237de` (child part1: `print(*[1, 2, 3])` spliced in `_gen_print` /
  `_splice_known_arity_spreads`, `mojo/backend_gimple/emit_infra.py:13837,13863`)
  — ancestor, YES. Its child doc was deleted with the fix; its pin
  `test_gir_selfhost_worklist_part2_part2_part1.py` stays.
- `5415aa2cf` (child part2-part2, lane a20n437: both `add3` list-literal
  spread shapes probe-`identical` on a from-tree binary built at base
  `bf0eb0c04`, fleet-green `3169f082c` also an ancestor of HEAD) —
  ancestor, YES. Its child doc was deleted; its pin
  `test_gir_selfhost_worklist_part2_part2_part2.py` stays.
- No recorded binary-`identical` verdict exists anywhere for the third
  shape, `print(*[1, 2, 3])` (s3): `51a2237de`'s message states its
  self-host half "was not run". And HEAD has moved well past
  `bf0eb0c04` since the s1/s2 verdict, so this doc's Done-when (all
  three shapes `identical` on a binary built from THIS tree) is not yet
  discharged by the ancestor commits alone. No production code is
  expected to change: if s1/s2/s3 all probe `identical` on the fresh
  build, this arm closes as "not the crash site" exactly as the
  2026-12-10 Notes prescribe.

Reference half re-verified on this HEAD (`memslot --gb 8` each):

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no `SELFHOST_OUT`):
  `PASS: reference path matches CPython on 3 shapes`, then the designed
  `FAIL: SELFHOST_OUT is unset` (exit 1) — reference PASS, binary half
  unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`: PASS
  (`print(*[1, 2, 3])` lowers without a list repr), exit 0.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`: PASS
  (reference dump calls `add3` with 3 arguments and `fire.py run`
  matches CPython for 2 shapes), exit 0.

Current loci (supersede the stale line refs above):
`lower_call_arg_pairs` at `emit_calls.py:15648`;
`_expand_sole_spread_into_fixed_slots` at `emit_calls.py:15966`
(wrapper `gimple_codegen.py:5801`); print splice at
`emit_infra.py:13837` consumed by `_gen_print` at `:13863`.

Exact next step (this lane, in order): queue the single fleet build
`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n449-p2p2-build -- python3 tools/selfhost_probe.py build <abs-dir>`
(memslot was saturated at census: 90/96 GB reserved, gb30 ahead in
FIFO — hence reference first). Then ladder sanity (`print(1)`,
`x = 1; print(x)`, def-only `10 * b`) rc=0, probe s1/s2/s3, and
`SELFHOST_OUT=<abs-dir> python3
test_gir_selfhost_worklist_part2_part2.py` must pass BOTH halves. If
all three `identical`: delete this doc in the same commit, repair the
`bugs/focus/GIR_selfhost_worklist-part2.md` SPLIT line and sibling
citations, and run `python3 tools/dangling_doc_refs.py --ratchet` to
zero NEW. If a shape is DIFFERENT, fix only this part's named place
(per-element expansion vs kinds-length decline vs positional binding
vs print path, per the decision rules above), rebuild, re-probe.

## Status (2026-12-15, a20n449 build round): sole gb30 from-tree build fails at link on the ec65 dispatch-prelude family (a20n446-owned); binary locus blocked external, doc stays

The single fleet-form build for the census Status above ran
(`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n449-p2p2-build -- python3 tools/selfhost_probe.py build
/Users/mrs/net/chatgpt/claude/a20-a20n449-gir-selfhost-worklist-part2-pa/build/selfhost-a20n449-p2p2`,
no nested memcap, no sibling/CAS binary, no `--no-cache`): **link
exit 1, peak 16.9 GB, no `mojo_selfhost` produced**. The generated
whole-closure object (`fire.o`) fails to link with 67 undefined
symbols: the whole reflection-dispatch/prelude family —
`__mojo_dispatch_asdict/fields/getattr/is_dataclass/repr_owned/
setattr/shallow_copy`, `__mojo_generic_elem_repr`,
`__mojo_repr_dict/list/set`, and ~55 `__mojo_elem_repr_<Node>`
symbols (AssignStmt, CallExpr, FunctionDef, GimpleGen,
MojoFunction, ...). Full list in this worktree's
`build/a20n449-build.log` (234 lines).

Discriminated as an external ec65 block, not this arm:

- Mechanism named by the owning lane: a20n446 locus C commit
  `b563ef100` (branch `work/a20n446-codegen-python-stdlib-closure`,
  verified NOT an ancestor of this HEAD by `git merge-base
  --is-ancestor`): eaec095e1 gated `_emit_reflection_dispatch` (and
  every registration site) on `emit_registration_functions and not
  self._extra_no_mangle`; `_extra_no_mangle` is MUTATED during
  lowering (coro.register adds generator body names, elaboration
  adds instance names), so any ordinary module that lowered a
  generator lost every static dispatch definition while prototypes
  remained. Locus E correction `b1931a1a9` (also not an ancestor):
  dispatch gate rides `emit_struct_defs`. The gate site on this
  HEAD is `module_gen.py:31262-31265`
  (`_emit_reg = self.emit_registration_functions and not
  self._extra_no_mangle; if _emit_reg: _emit_reflection_dispatch(...)`).
- Same-base corroboration, independent tree: lane a20n448's sole
  gb30 build on this base failed at link identically (peak
  16.4 GB, commit `72457e290`, also not an ancestor here), naming
  this lane's build as corroboration and `788a8e2d0` (this HEAD's
  parent chain) as already naming the symptom as a20n446 fallout
  of the ec65f01d9c merge resolution (test_gimple baseline
  499 passed / 19 failed on this base — reported by the parent
  lane, not re-run here; this round changed no production code).
- Reference codegen is not uniformly broken: a reference
  `--dump-full` of a dataclasses `asdict`/repr/getattr program on
  this HEAD emits the definitions (measured in the generated
  `.ci`: `_mojo_dispatch_getattr` definition, `_mojo_elem_repr_P`
  definition, `_mojo_generic_elem_repr` and `_mojo_repr_list`
  definitions all present). The whole-closure `fire.py` compile
  lowers generators, mutating `_extra_no_mangle` — the locus-C
  mechanism. No cas.py bug is proven or claimed (no `--no-cache`
  used; `compile_key` folds `compiler_fingerprint()`, which hashes
  every `mojo/**/*.py` — cas.py:84ff,220ff). A queued diagnostic
  dump to separate fresh-vs-cached C was killed by exact pid while
  still WAIT in memslot (ticket confirmed gone) once the locus-C /
  a20n448 evidence made it redundant; no verdict is claimed from it.

Therefore: reference locus complete (previous Status, `bfb4c6dbd`),
binary locus blocked before measurement by the external ec65
link-form regression. NO shape is claimed `identical` on a binary
built from this base; the s1/s2 evidence stands for base
`bf0eb0c04` only (5415aa2cf) and s3 remains reference-only
(51a2237de). The doc is NOT deleted. No production code changed, so
no stdlib-compile delta is owed.

Exact closing sequence once a20n446's ec65 fix (`b563ef100` +
`b1931a1a9` corrections) lands on master — re-check ancestry of
the fix against the then-base first:

1. Sole gb30 fleet-form build as above (ABSOLUTE out_dir); the
   binary must appear as `<abs-dir>/mojo_selfhost`. If link fails
   again on the same family, the fix has not landed — stop here.
2. Ladder sanity: `print(1)`, `x = 1; print(x)`, def-only `10 * b`
   must all `--dump-full` rc=0 on the new binary.
3. Probe trivial + s1/s2/s3 (`tools/selfhost_probe.py probe
   <abs-dir> ...`, shapes in `.tmp/a20n449-shapes/` or regenerate
   from the test's `SHAPES`). Record per-shape verdicts.
4. `SELFHOST_OUT=<abs-dir> python3
   test_gir_selfhost_worklist_part2_part2.py` must pass BOTH
   halves (reference already passes; see decision rules in the
   2026-12-10 Status for which place a DIFFERENT verdict indicts).
5. On all-`identical`: delete this doc in the same commit, repair
   citations — `bugs/focus/GIR_selfhost_worklist-part2.md:1`
   SPLIT line, header citations in sibling docs
   `...-part2-part1.md:15`, `...-part2-part3.md:15`,
   `...-part2-part4.md:15` (each cites this stem's `.md` path),
   and the `bugs/hard/README.md:44` row — then
   `python3 tools/dangling_doc_refs.py --ratchet` to exit 0
   zero-NEW.

## Status (2026-12-15, a20n459 ancestry + reference round on HEAD `f780077b9`): ec65 fix ancestors verified; reference half fresh PASS (3 shapes + both child pins); sole gb30 build queued next

Interim commit landed before queueing the gb30 build because the
memslot ledger was saturated for a 30 GB ticket at this point
(reserved 80/96 GB, free 16 GB, one unrelated `WAIT 30.0 GB`
ticket ahead, system used 82.0/120 GB).

Ancestry re-check (`git merge-base --is-ancestor <h> HEAD`, HEAD
`f780077b9`): `b563ef100` YES, `b1931a1a9` YES, land commit
`f08ffd1dd` (a20n446 ec65 family cleared) YES, child closures
`51a2237de` (part2-part2-part1) YES and `5415aa2cf`
(part2-part2-part2) YES. The a20n449 external block is therefore
gone on this base; the binary verdict for this tree is still owed
(no binary built from this tree yet, no shape claimed
`identical` here).

Reference half re-verified fresh (memslot `--gb 8` each):

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on 3
  shapes`, then the designed `FAIL: SELFHOST_OUT is unset`
  (child exit 1, peak 0.2 GB) — reference PASS, binary half
  unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS (`print(*[1, 2, 3])` lowers without a list repr), exit 0.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS (reference dump calls `add3` with 3 arguments and
  `fire.py run` matches CPython for 2 shapes), exit 0.

Exact next step (unchanged closing sequence above): queue the
sole fleet-form build `python3 tools/memslot.py --gb 30
--minutes 240 --label a20n459-p2p2-build -- python3
tools/selfhost_probe.py build <abs-dir>` (no nested memcap, no
sibling/CAS binary, no `--no-cache`), measure its link verdict
directly, then ladder sanity, probe s1/s2/s3, and the Done-when
test with `SELFHOST_OUT` set. Deletion + citer repair (parent
SPLIT line in `bugs/focus/GIR_selfhost_worklist-part2.md:1`,
sibling `...-part2-part4.md:15`, and the
`bugs/hard/README.md:41` row — part1/part3 sibling docs no
longer exist at HEAD) only on all-`identical`.

## Status (2026-12-15, a20n459 build round): sole gb30 from-tree build fails at gcc compile (415 conflicting-types, GimpleGen*/void* first-param family, NOT the ec65 link family); binary locus blocked external, doc stays

The sole fleet-form build queued in the previous Status ran
(`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n459-p2p2-build -- python3 tools/selfhost_probe.py build
/Users/mrs/net/chatgpt/claude/a20-a20n459-gir-selfhost-worklist-part2-pa/build/selfhost-a20n459-p2p2`,
no nested memcap, no sibling/CAS binary as proof, no
`--no-cache`): **BUILD_RC=1, peak 17.2 GB, no `mojo_selfhost`
produced** (out dir empty; log
`build/a20n459-build.log` in this worktree, 610609 lines).

This is NOT the a20n449 ec65 link signature, measured:

- The linker never ran: gcc failed compiling the generated
  whole-closure TU (`Compilation failed:` at the log head),
  so there is no undefined-symbol block at all (every
  `Undefined symbols` / `symbol(s) not found` hit in the
  log is a source comment). Zero of the errors name the
  ec65 dispatch family (`__mojo_dispatch_*`,
  `__mojo_generic_elem_repr`, `__mojo_repr_*`,
  `__mojo_elem_repr_*`): the `f08ffd1dd` fix cleared that
  family on this base (ancestry YES, previous Status).
- Instead: 415 `error: conflicting types for ...` lines,
  233 unique symbols, EVERY one a first-parameter
  `GimpleGen *` vs `void *` spelling disagreement between
  the previous declaration and the definition (the two
  directions occur; per-shape counts pair up exactly,
  e.g. 78 `void(GimpleGen *, ...)` vs
  `void(void *, ...)`, 28 `char *(GimpleGen *, int64_t)`
  vs `char *(void *, int64_t)`, 18 `_Bool(...)` pairs).
  First instance verbatim:

      rt_call.py:457:13: error: conflicting types for 'mojo_backend_gimple_emit_infra__emit_cf_6b5e66'; have 'void(void *, char *, char *, char *, int64_t)'
      emit_resolve.py:84:13: note: previous declaration of 'mojo_backend_gimple_emit_infra__emit_cf_6b5e66' with type 'void(GimpleGen *, char *, char *, char *, int64_t)'

Base check: this tree is HEAD `f780077b9` + the interim doc
commit; `f08ffd1dd` is an ancestor (previous Status), and
the `f08ffd1dd..f780077b9` diff touches only `formal/`
files, a FORMAL doc and `test_formal_run.py` — no
fire-closure file differs, so this failure is present at
the f08 base itself, not introduced on top of it. No
cas.py bug is proven or claimed (no `--no-cache` used;
the mismatched prototype/definition pair is inside the
one generated TU).

Discriminated as an external block, not this arm: the
mismatch locus is the prototype/definition self-parameter
spelling machinery (`funcs_shared` home-struct adoption /
`module_gen` prototype emission; candidate introducer
a39b3261e locus D's foreign-pointer `void *` spelling is
named as a candidate only, NOT proven). It is not the
list-literal spread arm (`lower_call_arg_pairs`), the
kinds-length decline, or the `print` path: no shape was
probed, because no binary exists to probe with. Sibling
gb30 builds a20n461/a20n462 were in flight on post-f08
bases at record time — corroboration pending, none
claimed here.

Therefore: reference locus complete (previous Status,
`b7d08fe0f`); binary locus blocked before measurement by
this external conflicting-types build failure. NO shape
is claimed `identical` on a binary built from this base;
the s1/s2 evidence stands for base `bf0eb0c04` only
(`5415aa2cf`) and s3 remains reference-only
(`51a2237de`). The doc is NOT deleted. No production code
changed, so no stdlib-compile delta is owed.

Verbatim conflicting-types symbol list (233 unique,
from `build/a20n459-build.log`):

imports_resolve_d719e0
mojo_backend_gimple_emit_calls__adopt_emitted_sig_ba2192
mojo_backend_gimple_emit_calls__bind_spread_vararg_call_76cbcb
mojo_backend_gimple_emit_calls__box_escaping_dict_slot_read_48f492
mojo_backend_gimple_emit_calls__callee_has_vararg_97e6c5
mojo_backend_gimple_emit_calls__callee_is_fnptr_value_74ddf0
mojo_backend_gimple_emit_calls__callee_slot_layout_c307e6
mojo_backend_gimple_emit_calls__class_struct_of_arg_ba2192
mojo_backend_gimple_emit_calls__comptime_conformance_map_c6639c
mojo_backend_gimple_emit_calls__comptime_conforms_to_pred_c6639c
mojo_backend_gimple_emit_calls__direct_call_binding_message_7d5e19
mojo_backend_gimple_emit_calls__emit_binding_type_error_74ddf0
mojo_backend_gimple_emit_calls__ensure_libc_self_extern_74ddf0
mojo_backend_gimple_emit_calls__expand_sole_spread_into_fixed_slots_62e585
mojo_backend_gimple_emit_calls__free_fresh_args_of_local_call_b259d2
mojo_backend_gimple_emit_calls__imported_overload_call_symbol_414f0f
mojo_backend_gimple_emit_calls__lnc_keyword_only_check_c307e6
mojo_backend_gimple_emit_calls__lower_call_d1d4ed
mojo_backend_gimple_emit_calls__lower_check_bounds_call_d1d4ed
mojo_backend_gimple_emit_calls__lower_device_launch_d1d4ed
mojo_backend_gimple_emit_calls__lower_future_done_callback_d1d4ed
mojo_backend_gimple_emit_calls__lower_gettext_call_638988
mojo_backend_gimple_emit_calls__mark_varargs_pack_74ddf0
mojo_backend_gimple_emit_calls__pack_generator_star_args_18a595
mojo_backend_gimple_emit_calls__pdefs_for_638988
mojo_backend_gimple_emit_calls__refuse_namedtuple_tuple_use_4bdd1c
mojo_backend_gimple_emit_calls__root_function_def_74ddf0
mojo_backend_gimple_emit_calls__spread_default_value_a39f3a
mojo_backend_gimple_emit_calls__tagged_dict_reread_ba2192
mojo_backend_gimple_emit_calls__try_lower_call_with_dict_spreads_8ab138
mojo_backend_gimple_emit_calls__try_lower_constrained_d1d4ed
mojo_backend_gimple_emit_calls_lower_call_arg_pairs_7e9a9f
mojo_backend_gimple_emit_calls_self_recursive_uninstantiable_ba2192
mojo_backend_gimple_emit_exprs__const_int_fold_text_ba2192
mojo_backend_gimple_emit_exprs__emit_dict_pair_store_9adbdc
mojo_backend_gimple_emit_exprs__fw_note_field_store_af5774
mojo_backend_gimple_emit_exprs__fw_note_field_store_force_638988
mojo_backend_gimple_emit_exprs__fw_scan_module_globals_638988
mojo_backend_gimple_emit_exprs__fw_single_store_names_c6639c
mojo_backend_gimple_emit_exprs__fw_store_evidence_638988
mojo_backend_gimple_emit_exprs_record_fw_return_fns_66abdc
mojo_backend_gimple_emit_funcs__def_param_ctypes_ba2192
mojo_backend_gimple_emit_funcs__effective_def_name_9adbdc
mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0
mojo_backend_gimple_emit_funcs__ensure_struct_typedef_for_home_4bdd1c
mojo_backend_gimple_emit_funcs__func_home_qualifier_74ddf0
mojo_backend_gimple_emit_funcs__home_def_return_type_4bdd1c
mojo_backend_gimple_emit_funcs__home_def_return_type_by_module_4bdd1c
mojo_backend_gimple_emit_funcs__home_private_struct_pts_d08fb7
mojo_backend_gimple_emit_funcs__imported_def_pts_74ddf0
mojo_backend_gimple_emit_funcs__mark_erased_body_ba2192
mojo_backend_gimple_emit_funcs__pop_dead_handler_imports_c6639c
mojo_backend_gimple_emit_funcs__publish_method_return_1bb470
mojo_backend_gimple_emit_funcs__push_dead_handler_imports_1a8f95
mojo_backend_gimple_emit_funcs__record_home_def_return_type_48f492
mojo_backend_gimple_emit_funcs__solver_erased_word_ee1b12
mojo_backend_gimple_emit_funcs__statically_bound_import_names_ba2192
mojo_backend_gimple_emit_funcs__struct_method_csym_1bb470
mojo_backend_gimple_emit_funcs_imported_main_symbol_74ddf0
mojo_backend_gimple_emit_funcs_method_definer_ret_9adbdc
mojo_backend_gimple_emit_funcs_record_inferred_return_type_48f492
mojo_backend_gimple_emit_infra__bind_local_decl_638988
mojo_backend_gimple_emit_infra__box_float_call_args_2a23cb
mojo_backend_gimple_emit_infra__box_param_call_args_d59f71
mojo_backend_gimple_emit_infra__close_block_scope_7e9a9f
mojo_backend_gimple_emit_infra__compr_bind_target_638988
mojo_backend_gimple_emit_infra__conforms_to_pred_c6639c
mojo_backend_gimple_emit_infra__copy_dict_metadata_4bdd1c
mojo_backend_gimple_emit_infra__dict_key_int_74ddf0
mojo_backend_gimple_emit_infra__dict_key_list_elem_74ddf0
mojo_backend_gimple_emit_infra__dict_key_runtime_kinded_74ddf0
mojo_backend_gimple_emit_infra__dict_slot_none_is_box_74ddf0
mojo_backend_gimple_emit_infra__emit_cf_6b5e66
mojo_backend_gimple_emit_infra__emit_inline_asm_3f86fa
mojo_backend_gimple_emit_infra__erasure_free_context_c6639c
mojo_backend_gimple_emit_infra__eval_const_int_ba2192
mojo_backend_gimple_emit_infra__eval_const_int_flagged_ba2192
mojo_backend_gimple_emit_infra__field_store_classes_789b7e
mojo_backend_gimple_emit_infra__float_param_arith_48155c
mojo_backend_gimple_emit_infra__float_param_arith_applies_4ea330
mojo_backend_gimple_emit_infra__float_param_arith_flags_1c1016
mojo_backend_gimple_emit_infra__fw_note_vardecl_ba2192
mojo_backend_gimple_emit_infra__fw_set_local_9acf4f
mojo_backend_gimple_emit_infra__is_may_hold_str_param_ba2192
mojo_backend_gimple_emit_infra__key_word_text_c307e6
mojo_backend_gimple_emit_infra__len_of_boxed_74ddf0
mojo_backend_gimple_emit_infra__local_bindings_ba2192
mojo_backend_gimple_emit_infra__merge_dict_key_domain_4bdd1c
mojo_backend_gimple_emit_infra__note_global_callable_store_4bdd1c
mojo_backend_gimple_emit_infra__open_block_scope_c6639c
mojo_backend_gimple_emit_infra__repr_fix_args_2a23cb
mojo_backend_gimple_emit_infra__restore_binding_638988
mojo_backend_gimple_emit_infra__scalar_mixed_prescan_ba2192
mojo_backend_gimple_emit_infra__tag_mixed_list_call_args_2a23cb
mojo_backend_gimple_emit_infra__ternary_arms_need_word_789b7e
mojo_backend_gimple_emit_infra__unbox_float_param_operand_48f492
mojo_backend_gimple_emit_infra_ann_container_ctype_ba2192
mojo_backend_gimple_emit_infra_body_text_c6639c
mojo_backend_gimple_emit_infra_box_mixed_store_6f5c88
mojo_backend_gimple_emit_infra_box_word_value_7f624f
mojo_backend_gimple_emit_infra_boxed_capture_none_store_ca3608
mojo_backend_gimple_emit_infra_boxed_param_names_c6639c
mojo_backend_gimple_emit_infra_call_is_void_ba2192
mojo_backend_gimple_emit_infra_carry_callable_ret_from_call_a39f3a
mojo_backend_gimple_emit_infra_carry_callable_ret_types_4bdd1c
mojo_backend_gimple_emit_infra_carry_dict_items_pair_shape_4bdd1c
mojo_backend_gimple_emit_infra_carry_value_info_4bdd1c
mojo_backend_gimple_emit_infra_collect_mixed_field_param_names_ba2192
mojo_backend_gimple_emit_infra_collect_param_value_obs_66abdc
mojo_backend_gimple_emit_infra_cur_func_param_set_c6639c
mojo_backend_gimple_emit_infra_dict_get_call_is_tagged_ba2192
mojo_backend_gimple_emit_infra_dict_items_sort_kind_74ddf0
mojo_backend_gimple_emit_infra_dict_loop_key_domain_ba2192
mojo_backend_gimple_emit_infra_elem_repr_operand_74ddf0
mojo_backend_gimple_emit_infra_emit_dict_none_key_store_6b5e66
mojo_backend_gimple_emit_infra_emit_loop_exit_frees_c6639c
mojo_backend_gimple_emit_infra_emit_return_frees_c6639c
mojo_backend_gimple_emit_infra_emit_set_add_struct_9adbdc
mojo_backend_gimple_emit_infra_emit_set_probe_struct_734d04
mojo_backend_gimple_emit_infra_emit_statement_temp_frees_ba2192
mojo_backend_gimple_emit_infra_field_value_class_789b7e
mojo_backend_gimple_emit_infra_fold_kinds_may_mix_638988
mojo_backend_gimple_emit_infra_free_fresh_container_4bdd1c
mojo_backend_gimple_emit_infra_free_fresh_nonescaping_call_args_70e3cf
mojo_backend_gimple_emit_infra_free_fresh_read_operand_48f492
mojo_backend_gimple_emit_infra_free_fresh_render_temp_74ddf0
mojo_backend_gimple_emit_infra_imported_struct_method_table_74ddf0
mojo_backend_gimple_emit_infra_is_box_word_expr_97e6c5
mojo_backend_gimple_emit_infra_is_fresh_container_operand_a39f3a
mojo_backend_gimple_emit_infra_is_module_globals_call_ba2192
mojo_backend_gimple_emit_infra_is_typing_cast_call_ba2192
mojo_backend_gimple_emit_infra_lower_dict_keys_view_74ddf0
mojo_backend_gimple_emit_infra_lower_module_globals_delitem_ba2192
mojo_backend_gimple_emit_infra_lower_module_globals_read_ba2192
mojo_backend_gimple_emit_infra_lower_module_globals_setitem_ba2192
mojo_backend_gimple_emit_infra_lower_module_overflow_read_74ddf0
mojo_backend_gimple_emit_infra_lower_typing_cast_call_d1d4ed
mojo_backend_gimple_emit_infra_mark_runtime_kinded_container_74ddf0
mojo_backend_gimple_emit_infra_maybe_push_owned_local_c307e6
mojo_backend_gimple_emit_infra_maybe_stack_alloc_owned_ctor_9adbdc
mojo_backend_gimple_emit_infra_mixed_box_name_ba2192
mojo_backend_gimple_emit_infra_mixed_container_locals_c6639c
mojo_backend_gimple_emit_infra_mixed_field_read_638988
mojo_backend_gimple_emit_infra_mixed_value_locals_c6639c
mojo_backend_gimple_emit_infra_module_has_overflow_dict_c6639c
mojo_backend_gimple_emit_infra_note_call_result_4bdd1c
mojo_backend_gimple_emit_infra_note_container_callable_ret_c4b25c
mojo_backend_gimple_emit_infra_note_field_slot_kinds_638988
mojo_backend_gimple_emit_infra_note_fresh_result_74ddf0
mojo_backend_gimple_emit_infra_note_set_elem_kind_4bdd1c
mojo_backend_gimple_emit_infra_note_toplevel_bindings_ba2192
mojo_backend_gimple_emit_infra_param_bigint_names_ba2192
mojo_backend_gimple_emit_infra_param_mixed_field_names_ba2192
mojo_backend_gimple_emit_infra_pop_emit_frame_c6639c
mojo_backend_gimple_emit_infra_pure_none_locals_c6639c
mojo_backend_gimple_emit_infra_push_emit_frame_b418b4
mojo_backend_gimple_emit_infra_restore_func_state_6466c7
mojo_backend_gimple_emit_infra_retype_boxed_container_4bdd1c
mojo_backend_gimple_emit_infra_save_func_state_c6639c
mojo_backend_gimple_emit_infra_seed_global_generator_apis_18a595
mojo_backend_gimple_emit_infra_str_accumulator_store_48f492
mojo_backend_gimple_emit_infra_str_accumulator_value_74ddf0
mojo_backend_gimple_emit_infra_struct_instance_truthiness_1bb470
mojo_backend_gimple_emit_infra_struct_repr_owned_call_6b5e66
mojo_backend_gimple_emit_infra_struct_truth_dunder_74ddf0
mojo_backend_gimple_emit_infra_tagged_for_target_name_ba2192
mojo_backend_gimple_emit_infra_tagged_next_bind_name_638988
mojo_backend_gimple_emit_infra_tagged_recv_name_ba2192
mojo_backend_gimple_emit_infra_truncate_scope_live_ba2192
mojo_backend_gimple_emit_infra_value_class_of_af5774
mojo_backend_gimple_emit_methods__cattr_cell_type_ba2192
mojo_backend_gimple_emit_methods__cattr_leave_c6639c
mojo_backend_gimple_emit_methods__cattr_restore_emit_ba2192
mojo_backend_gimple_emit_methods__cattr_snapshot_c6639c
mojo_backend_gimple_emit_methods__is_frame_expr_ba2192
mojo_backend_gimple_emit_methods__lower_struct_subscript_dunder_d43d4b
mojo_backend_gimple_emit_methods__pointer_element_address_at_bdbd6a
mojo_backend_gimple_emit_methods__resolve_class_attr_write_target_ba2192
mojo_backend_gimple_emit_methods__struct_method_candidates_638988
mojo_middle_calls_shared__build_call_args_for_candidate_33aedc
mojo_middle_calls_shared__callable_value_symbol_9acf4f
mojo_middle_calls_shared__default_expr_to_pair_cd2a45
mojo_middle_calls_shared__pack_kwargs_dict_638988
mojo_middle_calls_shared__py_box_expr_ba2192
mojo_middle_calls_shared__resolve_overload_9cb67f
mojo_middle_calls_shared__struct_operator_receiver_6aa6a3
mojo_middle_calls_shared_user_dunder_repr_call_181d23
mojo_middle_calls_shared_user_dunder_repr_owner_2a23cb
mojo_middle_funcs_shared__ctor_cname_via_module_4bdd1c
mojo_middle_funcs_shared__definer_committed_pts_1bb470
mojo_middle_funcs_shared__find_symbol_home_module_181d23
mojo_middle_funcs_shared__find_symbol_home_pair_181d23
mojo_middle_funcs_shared__inferred_param_entry_638988
mojo_middle_funcs_shared__module_member_home_1bb470
mojo_middle_funcs_shared__parsed_import_74ddf0
mojo_middle_funcs_shared__published_def_pts_4bdd1c
mojo_middle_funcs_shared__resolve_import_module_qualifier_74ddf0
mojo_middle_funcs_shared__resolve_reexported_closure_func_ee1b12
mojo_middle_funcs_shared__resolve_struct_cname_4bdd1c
mojo_middle_funcs_shared__resolved_export_entry_ee1b12
mojo_middle_funcs_shared__selfhost_gen_self_param_ctype_9adbdc
mojo_middle_funcs_shared__sgfs_resolve_ann_74ddf0
mojo_middle_funcs_shared__signature_ctypes_f063ce
mojo_middle_funcs_shared__solver_field_adoption_1bb470
mojo_middle_funcs_shared__solver_param_adoption_c637e6
mojo_middle_funcs_shared__struct_method_overload_ids_b8e3da
mojo_middle_funcs_shared__upgrade_home_struct_params_e03710
mojo_middle_funcs_shared__upgrade_home_struct_return_ee1b12
mojo_middle_funcs_shared_annotated_return_ctype_4b4aec
mojo_middle_funcs_shared_annotated_return_ctype_ba2192
mojo_middle_funcs_shared_body_returns_mixed_word_ba2192
mojo_middle_funcs_shared_callee_return_slot_unknown_74ddf0
mojo_middle_funcs_shared_generator_home_spellings_74ddf0
mojo_middle_funcs_shared_module_member_function_csym_4bdd1c
mojo_middle_funcs_shared_module_member_is_struct_4bdd1c
mojo_middle_funcs_shared_module_receiver_ref_ba2192
mojo_middle_funcs_shared_param_aug_rebinding_ctype_48f492
mojo_middle_funcs_shared_param_binding_ctype_1bb470
mojo_middle_funcs_shared_publish_definer_committed_pts_c6639c
mojo_middle_funcs_shared_record_annotated_tuple_slots_c307e6
mojo_middle_funcs_shared_register_module_member_function_ee1b12
mojo_middle_funcs_shared_register_module_member_value_4bdd1c
mojo_middle_funcs_shared_resolve_module_attr_ref_4bdd1c
mojo_middle_funcs_shared_returns_struct_union_d4e4c9
mojo_middle_funcs_shared_sanitize_module_qualifier_ba2192
mojo_middle_infra_infer_multi_kind_locals_c6639c
mojo_middle_resolve_shared__aug_assign_value_type_638988
mojo_middle_resolve_shared__body_pybox_locals_7e9a9f
mojo_middle_resolve_shared__infer_local_var_types_b497a7
mojo_middle_resolve_shared__local_value_type_ba2192
mojo_middle_resolve_shared__quick_type_ba2192
mojo_middle_resolve_shared__type_expr_to_ann_ba2192
mojo_tsolve_summarize_summarize_closure_6d20d1

Exact closing sequence once the conflicting-types locus
is fixed on master (re-check ancestry against the
then-base first): steps 2-5 of the a20n449 closing
sequence above — sole gb30 build (binary must appear as
`<abs-dir>/mojo_selfhost`), ladder sanity, probe
trivial + s1/s2/s3, Done-when test both halves with
`SELFHOST_OUT` set, then delete this doc + repair the
citers that still exist (parent SPLIT line
`bugs/focus/GIR_selfhost_worklist-part2.md:1`, sibling
`...-part2-part4.md:15`, `bugs/hard/README.md:41` row;
part1/part3 sibling docs no longer exist) and
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n469 build round): both named loci ancestors verified and prototype-spelling measured cleared (0 conflicting-types gcc errors), but sole gb30 build fails at gcc compile on 7 new `_is_instance` int-conversion errors (merged-HEAD compiled-output family); binary locus blocked external before probe, doc stays

Ancestry re-check (`git merge-base --is-ancestor <h> HEAD`, HEAD
`63123f506` — the land merge of a20n460/a20n463/a20n466):
`f08ffd1dd` (ec65 family) YES, `c4450e721` (prototype-spelling,
a20n464) YES, `b563ef100` YES, `b1931a1a9` YES, child closures
`51a2237de` YES and `5415aa2cf` YES; also a20n464's `4c96934fb`
and a20n460's `c26b48cdf` (gb30 LINK rc0 on their pre-land
bases) are ancestors.

Reference half re-verified fresh on this HEAD (direct runs,
each light; gb8 memslot saturated):

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on 3
  shapes`, then the designed `FAIL: SELFHOST_OUT is unset`
  (exit 1) — reference PASS, binary half unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS, exit 0.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS, exit 0.

The sole fleet-form build ran
(`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n469-p2p2-build -- python3 tools/selfhost_probe.py build
/Users/mrs/net/chatgpt/claude/a20-a20n469-gir-selfhost-worklist-part2-pa/build/selfhost-a20n469-p2p2`,
no nested memcap, no sibling/CAS binary as proof, no
`--no-cache`): **BUILD_RC=1, peak 17.9 GB, no `mojo_selfhost`
produced** (out dir empty; log `build/a20n469-build.log`,
608722 lines). No ladder, probe, or Done-when binary half was
run — there is no binary to run them on — and NO shape is
claimed `identical` on a binary built from this base.

Measured failure signature — neither prior wall:

- The linker never ran: gcc failed compiling the generated
  whole-closure TU, so there is no undefined-symbol block at
  all (the sole `ld: symbol(s) not found` grep hit is a source
  comment, log line 193245).
- **0 gcc conflicting-types errors** (vs 415 at `f780077b9`):
  the `c4450e721` prototype-spelling fix is measured effective
  on this HEAD as far as compilation reaches.
- **7 real gcc errors, one message**, every one
  `passing argument 3 of 'myinterpreter_Interpreter__is_instance'
  makes pointer from integer without a cast
  [-Wint-conversion]`, note `expected 'char *' but argument is
  of type 'int64_t'`. First instance verbatim:

      myinterpreter.py:4706:58: error: passing argument 3 of 'myinterpreter_Interpreter__is_instance' makes pointer from integer without a cast [-Wint-conversion]
       4706 |             if self.interpreter._is_instance(f, 'VarDecl'):
      myinterpreter.py:3885:71: note: expected 'char *' but argument is of type 'int64_t' {aka 'long long int'}

  All seven, by generated function: `myinterpreter_MojoClass___call__`
  ×6 (`4706:58`, `4706:60`, `4752:65`, `4775:61` ×2, `4775:65`
  — three source lines) and
  `myinterpreter__mojo_host_layout_size_2dbb98` ×1 (`6061:61`).
  Every erroring call site reaches the method through a
  MojoClass's `.interpreter` field
  (`self.interpreter._is_instance(f, 'VarDecl')`,
  `t.interpreter._is_instance(f, 'VarDecl')`) against the
  definition `Interpreter._is_instance(self, obj, class_name)`
  at `myinterpreter.py:8110`; direct `self._is_instance(...)`
  calls inside Interpreter methods produce no diagnostic.
  (The same-spelling sites at `myinterpreter.py:4741` and
  `:4779-4780` in `MojoClass.__call__` produced none — recorded
  as measured, unexplained here.)

Discriminated as an external block, not this arm and not
a20n470's named locus: HEAD `63123f506` is the land merge that
combined a20n460's green-twice base with the a20n463/a20n465/
a20n466 bases (`c26b48cdf..HEAD` spans 83 files), so the
prototype (`char *`) vs call-site literal (`int64_t`) signature
divergence is a merged-view compiled-output defect — candidate
family only, introducer NOT proven. It precedes any probe, so
it is not the `_ctor_no_mangle` registration-ctor wall
(`__mojo_register_*` absent in self-hosted output, a20n470's
compiled-output locus): no verdict on that family either way
can be claimed from a build that never linked. No cas.py bug
is proven or claimed (no `--no-cache` used; the mismatched
call is inside the one generated TU). No production code
changed, so no stdlib-compile delta is owed. Fresh
`test_gimple` this round (memslot `--gb 8`): **528 passed /
0 failed**, peak 2.0 GB — delta 0 against the post-n458
baseline 528/0, so the reference codegen suite is unchanged
on this HEAD; the `_is_instance` divergence appears only in
the whole-closure self-host TU compile.

Therefore: reference locus complete; binary locus blocked
before measurement by this external gcc-compile failure. The
s1/s2 evidence stands for base `bf0eb0c04` only (`5415aa2cf`)
and s3 remains reference-only (`51a2237de`). The doc is NOT
deleted and no citer is touched.

Exact closing sequence once BOTH this `_is_instance`
gcc-compile locus and a20n470's `_ctor_no_mangle` registration
locus have landed on master (re-check ancestry of each against
the then-base first):

1. Sole gb30 fleet-form build as above (ABSOLUTE out_dir); the
   binary must appear as `<abs-dir>/mojo_selfhost`. If compile
   or link fails again, stop there and record the signature.
2. Ladder sanity: `print(1)`, `x = 1; print(x)`, def-only
   `10 * b` must all `--dump-full` rc=0.
3. Probe trivial + s1/s2/s3 (`tools/selfhost_probe.py probe
   <abs-dir> ...`, shapes in `.tmp/a20n469-shapes/` or
   regenerate from the test's `SHAPES`). If still DIFFERENT
   on the registration family alone, that is a20n470's locus:
   record verbatim diff counts here and stop — do not
   duplicate its fix. If DIFFERENT elsewhere, fix only this
   part's named place (per-element expansion vs kinds-length
   decline vs positional binding vs print path) and rebuild.
4. `SELFHOST_OUT=<abs-dir> python3
   test_gir_selfhost_worklist_part2_part2.py` must pass BOTH
   halves.
5. On all-`identical`: delete this doc in the same commit,
   repair the citers that still exist (parent SPLIT line
   `bugs/focus/GIR_selfhost_worklist-part2.md:1`, sibling
   `...-part2-part4.md:15`, `bugs/hard/README.md:41` row, and
   the two citations in
   `bugs/focus/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
   at its lines 720/748, observed this round), then
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n486 ancestry + reference round on HEAD `7b60d3190`): `_is_instance` fix still NOT on master; reference half fresh PASS (3 shapes + both child pins, gb8); no gb30 build burned on the known wall, doc stays

Ancestry re-checked twice this round (`git merge-base --is-ancestor
<h> master` and `<h> HEAD`, before runs and again before the build
decision): HEAD is `7b60d3190` (= master tip). `126e6bd29`
(a20n470 `_is_instance` fix, branch
`work/a20n470-gir-selfhost-compiled-output-d`) is **NOT** an
ancestor of master or of HEAD; it exists only on that lane's
branch. The other named locus, ctor fix `ac0b60267`, **is** on
master. Wall state on this HEAD confirmed by inspection without
a build: `myinterpreter.py:8110` still reads
`def _is_instance(self, obj, class_name):` (unannotated) — the
`class_name: str` annotation lives only in `126e6bd29`. Per the
a20n469/a20n482 records, a gb30 build on this lineage fails at
gcc on exactly those 7 int-conversion errors before any probe
can run, so no gb30 build was queued this round (known wall;
the re-check above is the build-decision gate, and it said
not landed). No shape is claimed `identical` on a binary built
from this base.

Reference half re-verified fresh (memslot `--gb 8` each):

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on 3
  shapes`, then the designed `FAIL: SELFHOST_OUT is unset`
  (child exit 1, peak 0.2 GB) — reference PASS, binary half
  unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS (`print(*[1, 2, 3])` lowers without a list repr), exit 0.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS (reference dump calls `add3` with 3 arguments and
  `fire.py run` matches CPython for 2 shapes), exit 0.

No production code changed, so no stdlib-compile or
`test_gimple` delta is owed. Citers verified still present
(not touched, doc not closing): parent SPLIT line
`bugs/focus/GIR_selfhost_worklist-part2.md:1`, sibling
`...-part2-part4.md:15` (plus `:949`), `bugs/hard/README.md:40`
row (line moved from 41), and
`bugs/focus/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:720,748`.

Exact next step (unchanged from the a20n469 closing sequence
above): once `126e6bd29` (or its landed equivalent) is an
ancestor of master — re-check ancestry against the then-base
first — run the sole gb30 fleet-form build
(`python3 tools/memslot.py --gb 30 --minutes 240 --label
<label> -- python3 tools/selfhost_probe.py build <abs-dir>`),
ladder sanity (`print(1)`, `x = 1; print(x)`, def-only
`10 * b` rc=0), probe s1/s2/s3, then the Done-when test with
`SELFHOST_OUT` set must pass BOTH halves. Only on
all-`identical`: delete this doc in the same commit, repair
the citers named above, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, a20n488 closing-sequence round on HEAD `f1e74b1f8`): both named loci ancestors verified and sole gb30 build now LINKS rc0 (peak 18.3 GB) — ec65 + `_is_instance` walls measured cleared; but ladder/probe fail universally on a NEW external block (`GimpleGen_gen_module`: `TypeError: object of type 'int' has no len()`), binary locus blocked before the spread arm is reached, doc stays

Ancestry re-check (`git merge-base --is-ancestor <h> HEAD`, HEAD
`f1e74b1f8`): `126e6bd29` (a20n470 `_is_instance` annotation) YES,
`ac0b60267` (a20n470 ctor locus) YES. Wall state on this HEAD by
inspection: `myinterpreter.py:8110` carries `class_name: str` with
the a20n470 load-bearing comment. The a20n486 build-decision gate
now reads landed.

Reference half re-verified fresh on this HEAD (memslot `--gb 8`
each, worktree cwd):

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on 3
  shapes`, then the designed `FAIL: SELFHOST_OUT is unset`
  (child exit 1, peak 0.1 GB) — reference PASS, binary half
  unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS, exit 0.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS, exit 0.

Sole gb30 fleet-form build from THIS tree ran
(`python3 tools/memslot.py --gb 30 --minutes 240 --label
a20n488-p2p2-build-wt -- python3 tools/selfhost_probe.py build
/Users/mrs/net/chatgpt/claude/a20-a20n488-gir-selfhost-worklist-part2-pa/build/selfhost-a20n488-p2p2`,
no nested memcap, no sibling/CAS binary as proof, no
`--no-cache`): **child exit 0, peak 18.3 GB, `mojo_selfhost`
produced** (21 MB; log `build/a20n488-wt-build.log` in this
worktree). Neither prior wall recurred: no gcc `@Wint-conversion`
`_is_instance` errors (a20n469's 7-error signature) and no link
failure (a20n449's ec65 signature) — both named loci are measured
cleared as far as linking on this HEAD. (Disclosure: an earlier
same-label build this round ran with the shell cwd in the master
checkout and compiled that tree instead; its binary was discarded
unmeasured-for-this-doc and the build above is the sole from-tree
build. Master-tree scratch from that attempt was removed.)

Ladder sanity FAILED universally on the new binary — all three
rc=1 with the identical first frames:

    Unhandled exception: TypeError: object of type 'int' has no len()
    1   mojo_selfhost  GimpleGen_gen_module + 140
    2   mojo_selfhost  gimple_codegen__run_pipeline_cedd63 + 1548

for lad1 `print(1)`, lad2 `x = 1; print(x)`, and lad3 def-only
`a + 10 * b + 100 * c`. Canonical probe
(`tools/selfhost_probe.py probe <abs-dir> lad1 s1 s2 s3`, memslot
gb8) agrees: all four `rc=1 utf8-ok DIFFERENT` (1441/1517/1516/
1468 diff lines), same stderr. Done-when test with
`SELFHOST_OUT=<abs-dir>`: reference PASS, binary FAIL — all three
shapes DIFFERENT (1517/1516/1468 diff lines), exit 1.

Discriminated as a NEW external block, not this arm: the crash
fires in `GimpleGen_gen_module` before any call lowering, on a
trivial `print(1)` with no spread at all, so no shape verdict on
the list-literal arm is reachable from this binary. It is neither
prior wall (link rc0 measured above). a20n470 measured trivial +
strings/17/19/20 + five pin-shapes `identical` on base
`63123f506` + `ac0b60267` + `126e6bd29` (land `c9de66bc4`), so this
HEAD (`f1e74b1f8`, via landings since `c9de66bc4` incl. the a20n451
type-solver commits `bf8210f42`/`3af89d2e8` and a20n482) carries a
compiled-path regression in the `gen_module` family that a20n470's
base did not — candidate family only, introducer NOT proven here
(no bisect run; the lane's sole-build budget is spent). The same
signature was also measured this round on an independent
master-checkout build (different tree, identical `+140` frame),
corroborating a HEAD-family defect rather than a this-tree
artifact. No cas.py bug is proven or claimed (no `--no-cache`
used; the builds ran real gcc compiles). No production code
changed, so no stdlib-compile delta is owed.

Therefore: reference locus complete (fresh PASS above); build
locus complete (rc0 link measured); binary locus blocked before
measurement by this external `gen_module` len crash. NO shape is
claimed `identical` on a binary built from this base; the s1/s2
evidence stands for base `bf0eb0c04` only (`5415aa2cf`) and s3
remains reference-only (`51a2237de`). The doc is NOT deleted and
no citer is touched (citers re-verified present this round: parent
SPLIT `bugs/focus/GIR_selfhost_worklist-part2.md:1`, sibling
`...-part2-part4.md:15` and `:949`, `bugs/hard/README.md:40`,
`bugs/focus/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:720,748`).

Exact closing sequence once the `gen_module` len locus has
landed on master (re-check ancestry against the then-base first):

1. Sole gb30 fleet-form build as above (ABSOLUTE out_dir); the
   binary must appear as `<abs-dir>/mojo_selfhost`. If compile
   or link fails again, stop there and record the signature.
2. Ladder sanity: `print(1)`, `x = 1; print(x)`, def-only
   `10 * b` must all `--dump-full` rc=0. If the len crash
   persists, stop — it is not this arm (see above).
3. Probe trivial + s1/s2/s3 (`tools/selfhost_probe.py probe
   <abs-dir> ...`, shapes in `.tmp/a20n488-shapes/` or regenerate
   from the test's `SHAPES`). Record per-shape verdicts. If
   DIFFERENT elsewhere than the spread arm, fix only this part's
   named place (per-element expansion vs kinds-length decline vs
   positional binding vs print path) and rebuild.
4. `SELFHOST_OUT=<abs-dir> python3
   test_gir_selfhost_worklist_part2_part2.py` must pass BOTH
   halves.
5. On all-`identical`: delete this doc in the same commit,
   repair the citers verified above (parent SPLIT line, sibling
   part4 `:15`/`:949`, README `:40` row, stage2 doc `:720`/`:748`
   — re-check existence then), and run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.

## Status (2026-12-15, lane a20n509 quick-close on HEAD `8b76f5f32`): briefed walls ancestry-checked on master and stand (emit_loops x13 zero commits since `b44d5772e`; int-len fixed4 binary verdict still owed — n493 build still live HOLD, untouched); `_mojo_dup` CLEARED and `_fwg_children` landed ancestry + fresh control; reference half fresh PASS (gb8: main 3 shapes + both child pins) and control prints `x`; NO gb30 burned (walls re-checked immediately before the build decision); doc stays

Branch `work/a20n509-gir-selfhost-worklist-part2-pa`, base
`8b76f5f32` (= master tip at spawn and at the pre-decision
re-check; HEAD == master). No production code changed.

**Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at spawn and again
immediately before the build decision):**

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0), and the same range on lane a20n493's branch
  is empty. The wall STANDS unaddressed; a master gb30 build
  on this base would be expected to die at the same gcc stage
  before any probe, exactly as a20n499's did.
- int-len fixed4 binary verdict: lane a20n493's branch tip is
  still `85bff83a3` (locus4) — `git log
  85bff83a3..work/a20n493-gir-selfhost-compiled-output-d` is
  empty (zero follow-on commits beyond `85bff83a3`), the tip
  is an ancestor of master (0 unique commits vs master), and
  loci 1-4 are all ancestors (`1bc63a1c6` `_fwg_children`,
  `38352a9bb`, `576045936`, `85bff83a3`). But the fixed4
  REBUILD verdict is still OWED, measured by reading only
  (its tree untouched): the build is still LIVE in memslot
  (`HOLD 30.0 GB`, label `a20n493-build-fixed4`, 1756 s at the
  re-check; ps tree identified as bash/memslot/memcap/
  `selfhost_probe.py build .../selfhost-a20n493-fixed4` — not
  killed, not waited on), its out dir
  `build/selfhost-a20n493-fixed4/` is empty, and its build
  log is 2 lines (memslot wait + memcap header, no binary, no
  verdict past `dee12e47b`'s "fixed4 building"). The fixed3
  binary there is pre-locus4 with no probe verdict recorded —
  not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of master. Fresh proof below
  (control prints `x`, `nm -u` clean).
- `_fwg_children` fix landed: `1bc63a1c6` (land `2e0a3be96`)
  is an ancestor of master. Also ancestors: `126e6bd29`
  (`_is_instance` annotation), `ac0b60267` (ctor locus), and
  child closures `51a2237de`, `5415aa2cf`. Ancestry alone is
  not a binary verdict for this base (a20n488's build linked
  but its ladder died on the `gen_module` len crash, whose
  loci have since landed) — no shape is claimed `identical`
  here.

Per the brief, no gb30 build was burned: the emit_loops and
int-len walls stand by ancestry measured immediately before
the build decision (memslot free was also <30 GB at the
re-check). No `--no-cache` used anywhere this round.

**Fresh gb8 measurements on this tree (memslot `--gb 8
--minutes 60` each):**

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on 3
  shapes`, then the designed `FAIL: SELFHOST_OUT is unset`
  (exit 1, peak 0.1 GB) — reference PASS, binary half unrun
  by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS (`print(*[1, 2, 3])` lowers without a list repr),
  exit 0.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS (reference dump calls `add3` with 3 arguments and
  `fire.py run` matches CPython for 2 shapes), exit 0,
  peak 0.1 GB.
- Written-kwarg control `label(name="x")`
  (`def label(name, sep="", tail=""): return name + sep +
  tail`, called as `print(label(name="x"))` from `main()`):
  `fire.py build -o .tmp/a20n509-control/control.exe` rc=0
  (peak 1.0 GB); the compiled exe prints `x` rc=0, exactly
  CPython on the same text with a trailing `main()` call
  (`x`, rc=0); `nm -u build/libmojostdlib.arm64.dylib` shows
  no `_mojo_dup` undefined. (Pre-fix this control aborted
  rc134 dyld `_mojo_dup` — a20n503/a20n500.)
- Ratchet before this edit: `python3
  tools/dangling_doc_refs.py --ratchet` rc=0 (539
  `bugs/`-prefixed across 130 files, 90 bare across 46
  files, all at or below baseline); re-run after.

No production code changed, so no stdlib-compile or
`test_gimple` delta is owed.

Disposition: **doc STAYS; citers untouched.** Citers
re-verified live this round (line numbers current):
parent `bugs/focus/GIR_selfhost_worklist-part2.md:1` SPLIT
line, sibling `...-part2-part4.md:15` (this doc also cited
at its `:949` and in its later Statuses), `bugs/hard/README.md:39`
row (moved from `:40` in the a20n488 record), and
`bugs/focus/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:720,748`
(plus a newer citation at its `:1090`). No `tools/suite.py`
registration names this doc (checked this round).

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND the int-len fixed-rebuild
(fixed4 or successor) binary verdict recorded on a master
tree; (2) sole gb30 fleet-form build
(`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-dir>`, ABSOLUTE out_dir),
binary at `<abs-dir>/mojo_selfhost` — if compile/link fails
again, stop and record the signature; (3) ladder sanity
`print(1)`, `x = 1; print(x)`, def-only `10 * b` all
`--dump-full` rc=0; (4) probe trivial + s1/s2/s3, record
per-shape verdicts (if DIFFERENT outside this arm, record
and stop — do not duplicate another lane's locus; if in
this arm, fix only the named place: per-element expansion
vs kinds-length decline vs positional binding vs print
path); (5) `SELFHOST_OUT=<abs-dir> python3
test_gir_selfhost_worklist_part2_part2.py` must pass BOTH
halves. Only on all-`identical`: delete this doc in the
same commit, repair the citers above (re-check then), and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status (2026-12-15, lane a20n546 quick-close on HEAD `ca1272479`, re-checked vs master `36012b3c9`): emit_loops x13 wall stands (0 commits since `b44d5772e` on both bases); fixed5 verdict recorded at its pre-wall base only (corpus 10/18, BinOp-left-drop + q4 tsolve remain, successor lane a20n542 owns the compiled-output doc); `_mojo_dup` CLEARED and `_fwg_children` landed ancestry + fresh control; reference half fresh PASS (main 3 shapes + both child pins) and control prints `x`; NO gb30 burned (re-checked immediately before the build decision); doc stays

Branch `work/a20n546-gir-selfhost-worklist-part2-pa`, base
`ca1272479` (= master tip at spawn; master moved to `36012b3c9`
mid-round via the a20n543/a20n547/a20n522 landings — the
pre-decision re-check below was run against that newer master
too). No production code changed.

**Walls, ancestry-checked (`git merge-base --is-ancestor <h>
master`, checked at spawn and again immediately before the
build decision, against both `ca1272479` and `36012b3c9`):**

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `9569ee8ce`, base commit `b44d5772e`):
  `git log b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is EMPTY (count 0) on both bases — unchanged since the
  a20n509 round. The a20n493 lane's branch no longer exists
  (landed via `ca1272479`); there are no successors beyond
  `b691a7ea9` on any branch except master-line descendants at
  the same tip (`work/a20n542-gir-selfhost-compiled-output-d`
  tip was `ca1272479`, 0-unique vs master at spawn, doc-only
  beyond `b691a7ea9`). Lane a20n542 now owns
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md` incl. the
  merged-master regressions — not duplicated here. The wall
  STANDS unaddressed; a master gb30 build on this base would
  be expected to die at the same gcc stage before any probe.
- int-len / fixed5 corpus verdict: `b691a7ea9` (fixed5 tip) IS
  an ancestor of master (landed `ca1272479`), and its verdict
  is now RECORDED — fixed5 binary compiled rc0 five times,
  strings/17/19/20 identical, corpus 10/18 identical,
  recount 86/314 (296 pydiff denominator: 86 identical / 228
  DIFFERENT / 0 refused). But that verdict is at base
  `6181c3fbf`, which PREDATES the emit_loops wall window
  (`b44d5772e` is an ancestor of master but NOT of
  `b691a7ea9`; the compiled-output doc itself dispositions
  the wall as "later-master … absent at this base" gating
  CURRENT master's binary). Remaining families on fixed5:
  BinOp left-drop rc0 diffs, tsolve q4 SIGSEGV,
  subscriptable/unpack remainders — a20n542's locus, RED for
  this doc's Done-when. Not a merged-master verdict. Not
  cleared for this base.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` (landed
  `a7e7ae49a`) is an ancestor of master on both bases. Fresh
  proof below (control prints `x`, `nm -u` clean).
- `_fwg_children` fix landed: `1bc63a1c6` is an ancestor of
  master (also `126e6bd29`, `ac0b60267`, child closures
  `51a2237de`, `5415aa2cf`). Ancestry alone is not a binary
  verdict for this base — no shape is claimed `identical`
  here.

Per the brief, no gb30 build was burned: the emit_loops wall
stands by ancestry measured immediately before the build
decision (memslot free was also <30 GB at both re-checks:
2 GB reserved-94/96 at first check, 18 GB at the second). No
`--no-cache` used anywhere this round.

**Fresh measurements on this tree (direct runs, light;
memslot `--gb 8` saturated at the first check — free 2 GB —
a20n469 precedent):**

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on 3
  shapes`, then the designed `FAIL: SELFHOST_OUT is unset`
  (exit 1) — reference PASS, binary half unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS (`print(*[1, 2, 3])` lowers without a list repr),
  exit 0.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS (reference dump calls `add3` with 3 arguments and
  `fire.py run` matches CPython for 2 shapes), exit 0.
- Written-kwarg control `label(name="x")`
  (`def label(name, sep="", tail=""): return name + sep +
  tail`, called as `print(label(name="x"))` from `main()`):
  `fire.py build -o .tmp/a20n546-control/control.exe` rc=0;
  the compiled exe prints `x` rc=0, exactly CPython on the
  same text with a trailing `main()` call (`x`, rc=0);
  `nm -u build/libmojostdlib.arm64.dylib | grep -c _mojo_dup`
  = 0 (grep exit 1, no match).
- Ratchet before this edit: `python3
  tools/dangling_doc_refs.py --ratchet` rc=0 (539
  `bugs/`-prefixed across 130 files, 90 bare across 46
  files, all at or below baseline); re-run after.

No production code changed, so no stdlib-compile or
`test_gimple` delta is owed.

Disposition: **doc STAYS; citers untouched.** Citers
re-verified live this round (line numbers current):
parent `bugs/focus/GIR_selfhost_worklist-part2.md:1` SPLIT
line, sibling `...-part2-part4.md:15` (cited again at its
`:949` and in its later Statuses), `bugs/hard/README.md:39`
row, and
`bugs/focus/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:720,748`
(plus later citations at `:1090` ff.). No `tools/suite.py`
registration names this doc (checked this round: no hits).

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND a merged-master binary verdict
recorded by the compiled-output lane (a20n542 successor —
BinOp-left-drop + q4 tsolve dispositioned); (2) sole gb30
fleet-form build (`python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-dir>`, ABSOLUTE out_dir), binary at
`<abs-dir>/mojo_selfhost` — if compile/link fails again,
stop and record the signature; (3) ladder sanity `print(1)`,
`x = 1; print(x)`, def-only `10 * b` all `--dump-full` rc=0;
(4) probe trivial + s1/s2/s3, record per-shape verdicts (if
DIFFERENT outside this arm, record and stop — do not
duplicate another lane's locus; if in this arm, fix only the
named place: per-element expansion vs kinds-length decline
vs positional binding vs print path); (5) `SELFHOST_OUT=<abs-dir>
python3 test_gir_selfhost_worklist_part2_part2.py` must pass
BOTH halves. Only on all-`identical`: delete this doc in the
same commit, repair the citers above (re-check then), and
run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW.

## Status (2026-12-15, lane a20n667 census on HEAD `f3224315a` == master): SPLIT children closed and ancestors; emit_loops x13 CLEARED (unchanged); n542 follow-ons NONE beyond `dc2381982`; remaining binary walls stand by ancestry (see addendum for fresh reference + pre-decision re-check)

Census (`git merge-base --is-ancestor <h> HEAD/master`, HEAD
`f3224315a` == master tip at census):

- SPLIT head line (`:1`): none open — part1 closed `51a2237de`,
  part2-part2 closed by probe-identical `5415aa2cf`; both YES
  ancestors of HEAD and master. Child docs
  `...-part2-part1.md`, `...-part2-part2-part1.md`,
  `...-part2-part2-part2.md` absent from tree (only this doc
  remains under `part2-part2`); pin tests
  `test_gir_selfhost_worklist_part2_part2_part1.py` /
  `..._part2.py` present. This doc itself still present =>
  its own binary half (s3 `print(*[1,2,3])` on a from-tree
  binary at this HEAD) remains owed; no shape claimed
  `identical` here.
- emit_loops x13 CLEARED, as briefed and unchanged:
  `dc2381982` ("pin _gen_for_list return -> int", sole x13
  fix) YES ancestor of HEAD/master via land `abf8ed030`.
  `b44d5772e..master` = 543 commits, 3 touching
  `emit_loops.py`: `dc2381982`, `b78cb6562` (globcompiled
  proven-int is-None fold, via merge `3a4250f47` — unrelated
  proven-int fold, discriminated in a20n666: 149-line diff,
  0 remaining-loci hits), and the merge `3a4250f47` itself.
  `b78cb6562` diff over emit_loops/emit_exprs/emit_infra/
  emit_resolve = 297 lines, 0 `_slit`/`coro_refuse`/`_eci`/
  `_async_value_api`/`DBG53` hits — not a remaining-family fix.
- n542 follow-ons, ancestry-checked FIRST (read-only git
  only; sibling tree/processes untouched): branch
  `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `dc2381982`; `dc2381982..n542` = 0, `master..n542`
  = 0 unique — NO NEW commits beyond `dc2381982`. The `_eci`
  presence fix was uncommitted in its tree at last measure
  and is still not there: `mojo/middle/comptime.py:2237`
  reads `v = bindings.get(node.name)` identically on HEAD,
  master and n542 tip (11 `_eci` hits each, unchanged).
  DBG53: 0 hits in `*.py` on HEAD/master/n542 (docs only).
  `module_gen.py:8594-8595` `_async_value_api` truthiness
  site unchanged on all three refs. Compiled-output doc:
  0 commits in `ca1272479..master` and `dc2381982..master`.
  Loci diffs `dc2381982..master`, `c0b473824..master`,
  `ca1272479..master` over `comptime.py`/`coro.py`/
  `tsolve/{solve,summarize,lower}.py` = 0 lines each;
  backend diff (`emit_calls`/`emit_exprs`/`module_gen`)
  `dc..master` 400 lines / `c0..master` 309 lines, 0 hits
  for `_slit`/`coro_refuse`/`_eci`/`_async_value_api`/`DBG53`.
- Remaining binary walls therefore stand in n542 scope per
  a20n619/a20n620 master-tree gb30 probes (rc0-linked
  binary): BinOp-left-drop rc0 diffs (corpus 10/18) + q4
  tsolve segv rc139; refuse-multi-slot coro misfire rc1
  (funcs/26 + g shapes); print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT); subscriptable/unpack remainders
  incl. the `module_gen.py:8594-8595` site. Cleared/landed
  ancestors re-verified: `_mojo_dup` `f08fd5e7d` YES,
  `_fwg_children` `1bc63a1c6` YES.
- Citers live, untouched: parent SPLIT
  `GIR_selfhost_worklist-part2.md:1` (+ rows), sibling
  `...-part2-part4.md:15`/`:949` ff., `bugs/hard/README.md:39`,
  stage2 doc `:720,748` ff. Ratchet pre-edit rc=0 (539
  `bugs/`-prefixed/130 files, 90 bare/46 files).

Exact closing sequence unchanged (a20n546 above): once the
n542-scope walls land on master (re-check ancestry of each
successor commit + the compiled-output doc against the
then-base first), sole gb30 fleet-form build (`tools/
memslot.py --gb 30 --minutes 240 -- tools/selfhost_probe.py
build <ABS>`), ladder, probe trivial + s1/s2/s3 + umbrella
funcs/39,42 + call_args/10 identical, Done-when both
halves; deletion only when SPLIT children all deleted
(they are — this doc is the last) + citer repair + ratchet
zero-NEW in the same commit.

## Status (2026-12-15, lane a20n667 addendum on HEAD `821e1e134`, re-checked vs master `f3224315a`): reference half fresh PASS (gb8: main 3 shapes peak 0.2 GB + both child pins), walls re-checked pre-decision and stand; NO gb30 burned; doc stays (partial)

Fresh reference runs (memslot `--gb 8 --minutes 60` each):

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on
  3 shapes`, then the designed `FAIL: SELFHOST_OUT is
  unset` (child exit 1, peak 0.2 GB) — reference PASS,
  binary half unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS (`print(*[1, 2, 3])` lowers without a list repr),
  exit 0, peak 0.0 GB.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS (reference dump calls `add3` with 3 arguments and
  `fire.py run` matches CPython for 2 shapes), exit 0,
  peak 0.1 GB.

Pre-decision re-check (immediately before the build
decision; master unchanged at `f3224315a`, HEAD =
`821e1e134` census commit on top): n542 tip still exactly
`dc2381982` (0 beyond, 0 unique vs master); `comptime.py:
2237` still `v = bindings.get(node.name)` on master and
n542 tip; `module_gen.py:8594-8595` `_async_value_api`
site unchanged on both; DBG53 0 `*.py` hits on both;
compiled-output doc 0 commits `dc2381982..master`;
`comptime.py`/`coro.py`/`mojo/tsolve` diff
`dc2381982..master` = 0 lines. Walls stand exactly as
censused above.

NO gb30 build burned, explicitly: emit_loops x13 is
cleared, so a build would now link rc0 — but on the
a20n619/a20n620 master-tree verdicts that binary is still
RED for every remaining family (BinOp-left-drop rc0 corpus
10/18 + q4 rc139, coro refuse-multi-slot rc1 funcs/26,
print-sep/`_slit` rc0 funcs/41/43 DIFFERENT,
subscriptable/unpack incl. the `module_gen` site). A sole
gb30 build from this tree would only re-measure that RED
(a20n620) and could not produce the required umbrella
probes (funcs/39,42 + call_args/10 `identical`) or the
Done-when both-halves pass, so it was not queued. No
`--no-cache` used; no production code changed (no
stdlib-compile/`test_gimple` delta owed). Read-only git
only on the sibling tree; no sibling processes touched.

Disposition: **doc STAYS (partial); citers untouched**
(parent SPLIT `:1`, sibling part4 `:15`/`:949` ff.,
`bugs/hard/README.md:39`, stage2 doc `:720,748` ff. —
re-verified at census). Closing sequence unchanged from
the census Status above: re-check ancestry of the n542
successor fixes against the then-master first, then sole
gb30 fleet-form build, ladder, probe trivial + s1/s2/s3 +
umbrella funcs/39,42 + call_args/10, Done-when both
halves; deletion + citer repair + ratchet zero-NEW only
on all-`identical`.

## Status (2026-12-15, lane a20n686 census on HEAD `aa54a4d20` == master): SPLIT sub-children closed/ancestors, only this doc remains; n542 erased-None stack LANDED (`7489e4820`); NEW 11-error build wall owned by a20n683 still NOT on master (0 commits touching its loci files since `7489e4820`); reference half + pre-decision re-check in addendum below

Census (`git merge-base --is-ancestor <h> HEAD/master`, HEAD
`aa54a4d20` == master tip at census; ancestry checked FIRST,
read-only git only, sibling tree/processes untouched):

- SPLIT: this doc `:1` — none open below it: part1 closed
  `51a2237de`, part2-part2 closed probe-identical `5415aa2cf`;
  both YES ancestors of HEAD and master. Child docs
  `...-part2-part1.md`, `...-part2-part2-part1.md`,
  `...-part2-part2-part2.md` ABSENT; only this doc remains
  under `part2-part2*`. Pin tests
  `test_gir_selfhost_worklist_part2_part2_part1.py` /
  `..._part2.py` present. Parent SPLIT
  `bugs/focus/GIR_selfhost_worklist-part2.md:1` still lists
  part2-part2 + part4 open (part1/part3 closed). This doc's
  own binary half (all three shapes on a from-tree binary at
  this HEAD) remains owed; no shape claimed `identical` here.
- n542 erased-None stack LANDED, superseding the a20n679
  census: `7489e4820` (parent merge, Priority1+2) YES,
  `dc2381982` YES, `1d3fba2a5` YES, `6a561f16a` YES — each an
  ancestor of HEAD and master (parent-isolated `test_gimple`
  537/0 per brief / `966285dc4`).
- Successor lane a20n683's fix is NOT on master, measured:
  `git log 7489e4820..master -- mojo/middle/coro.py
  gimple_codegen.py myinterpreter.py mojo/middle/loops_shared.py`
  is EMPTY (16 commits in `7489e4820..master` total, none
  touching those files). Sibling branch
  `work/a20n683-gir-selfhost-compiled-output-d` tip is
  exactly `c34dd3259` (its census commit, HEAD-at-census
  `658b42fd0`): `master..n683` = 1 unique, `n683..master`
  = 6, `c34dd3259` NOT an ancestor of master, and that sole
  unique commit is the census — no 11-error registrations
  fix commit exists on that branch tip (read-only git only;
  sibling tree/processes not inspected or touched).
- NEW from-tree build wall stands at HEAD since
  `7489e4820`, measured identically by n683 + n685
  (verbatim in `...-part2-part4.md:5093-5103`, a20n685's
  sole gb30 build RED exit 1 peak 17.0 GB): conflicting
  types for `mojo_middle_coro__ParamFlow_use_ok` x2
  (definitions `_Bool(_ParamFlow *, FunctionDef *, char *,
  MojoSet *)` vs stub prototype `gimple_codegen.py:315`
  note `_Bool(_ParamFlow *, int64_t, char *, MojoSet *)`)
  and pointer-from-integer x9 in `Interpreter_invoke` /
  `_bind_bracket_comptime` at
  `myinterpreter.py:4443/8788/12073/12081/12201`. Forms on
  this HEAD by inspection: `coro.py:1970`
  `def use_ok(self, fd: N.FunctionDef, pname: str, ...)`;
  `myinterpreter.py:12083` `def invoke(self, func, *args,
  **kwargs)` called at the briefed sites. Successor lane
  a20n683 OWNS the fix, tracing via reference dump-full
  with arm-level registration fixes in its lane — not
  duplicated here.
- Citers live, untouched: parent SPLIT `:1`, sibling
  `...-part2-part4.md:15` (cited again `:949` ff.),
  `bugs/hard/README.md:39`, stage2 doc `:720,748` ff.
  Ratchet pre-edit rc=0 (539 `bugs/`-prefixed/130 files,
  90 bare/46 files, zero-NEW).

Exact closing sequence unchanged in form, updated in
condition: re-check ancestry of a20n683's 11-error fix
against the then-master first; only if that fix LANDED —
sole gb30 fleet-form build (`tools/memslot.py --gb 30
--minutes 240 -- tools/selfhost_probe.py build <ABS>`),
ladder, probe trivial + s1/s2/s3 + umbrella funcs/39,42 +
call_args/10 identical, Done-when both halves; deletion
only when SPLIT children all deleted (this doc is the
last below its parent line) + citer repair + ratchet
zero-NEW in the same commit.

## Status (2026-12-15, lane a20n686 addendum on HEAD `6188b8905`, re-checked vs master `aa54a4d20`): reference half fresh PASS (gb8: main 3 shapes peak 0.1 GB + both child pins), 11-error wall re-checked pre-decision and stands; NO gb30 burned (explicit justification); doc stays (partial)

Fresh reference runs (memslot `--gb 8 --minutes 60` each):

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on
  3 shapes`, then the designed `FAIL: SELFHOST_OUT is
  unset` (child exit 1, peak 0.1 GB) — reference PASS,
  binary half unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS (`print(*[1, 2, 3])` lowers without a list repr),
  exit 0, peak 0.0 GB.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS (reference dump calls `add3` with 3 arguments and
  `fire.py run` matches CPython for 2 shapes), exit 0,
  peak 0.1 GB.

Pre-decision re-check (immediately before the build
decision; master unchanged at `aa54a4d20`, HEAD =
`6188b8905` census commit on top): `7489e4820` /
`dc2381982` / `1d3fba2a5` / `6a561f16a` still YES ancestors
of master; `c34dd3259` (n683 tip) still NOT an ancestor;
`7489e4820..master` over `coro.py` / `gimple_codegen.py` /
`myinterpreter.py` / `loops_shared.py` still EMPTY
(count 0); n683 tip still exactly `c34dd3259` (1 unique
vs master, census only); `coro.py:1970` still
`def use_ok(self, fd: N.FunctionDef, ...)`,
`myinterpreter.py:12083` still
`def invoke(self, func, *args, **kwargs)`. Ratchet
pre-addendum rc=0 (539 `bugs/`-prefixed/130 files, 90
bare/46 files, zero-NEW).

NO gb30 build burned, explicitly justified: the spawn
condition for the sole gb30 build — a20n683's 11-error
registrations fix (`ParamFlow_use_ok` conflicting types
x2 vs `gimple_codegen.py:315` stub + `Interpreter_invoke` /
`_bind_bracket_comptime` pointer-from-integer x9 at
`myinterpreter.py:4443/8788/12073/12081/12201`) LANDED on
master — is false (0 commits touching its loci files
since `7489e4820`; successor branch tip is census-only).
Such a build would exit 1 on the same 11 gcc errors
a20n685 just measured (`...-part2-part4.md:5093-5103`,
sole gb30 at `658b42fd0` RED exit 1 peak 17.0 GB, no
binary) and a20n683 measured identically from-tree at
HEAD — the loci files are unchanged between that base
and this master by the EMPTY log above — so it could not
produce a binary, the umbrella probes (funcs/39,42 +
call_args/10 `identical`), or the Done-when both-halves
pass. No `--no-cache` used; no production code changed
(no stdlib-compile/`test_gimple` delta owed). Read-only
git only on the sibling tree; no sibling processes
touched.

Disposition: **doc STAYS (partial); citers untouched**
(parent SPLIT `:1`, sibling part4 `:15`/`:949` ff.,
`bugs/hard/README.md:39`, stage2 doc `:720,748` ff. —
re-verified at census; no `tools/suite.py` registration
names this doc, grep count 0). Closing sequence unchanged
from the census Status above: re-check ancestry of
a20n683's 11-error fix against the then-master first,
then sole gb30 fleet-form build, ladder, probe trivial +
s1/s2/s3 + umbrella funcs/39,42 + call_args/10,
Done-when both halves; deletion + citer repair + ratchet
zero-NEW only on all-`identical`.

## Status (2026-12-15, lane a20n679 census on HEAD `d1129a403` == master): SPLIT sub-children closed/ancestors, only this doc remains; n542 successor `1d3fba2a5` still NOT landed (tip exactly it, 0 beyond, 1 unique), no successor landed; emit_loops x13 CLEARED (unchanged); remaining walls stand verbatim on master; reference half + pre-decision re-check in addendum below

Census (`git merge-base --is-ancestor <h> HEAD/master`, HEAD
`d1129a403` == master tip at census; ancestry checked FIRST,
read-only git only, sibling tree/processes untouched):

- SPLIT: this doc `:1` — none open below it: part1 closed
  `51a2237de`, part2-part2 closed probe-identical `5415aa2cf`;
  both YES ancestors of HEAD and master. Child docs
  `...-part2-part1.md`, `...-part2-part2-part1.md`,
  `...-part2-part2-part2.md` ABSENT; only this doc remains
  under `part2-part2*`. Pin tests
  `test_gir_selfhost_worklist_part2_part2_part1.py` /
  `..._part2.py` present. Parent SPLIT
  `bugs/focus/GIR_selfhost_worklist-part2.md:1` still lists
  part2-part2 + part4 open (part1/part3 closed). This doc's
  own binary half (all three shapes on a from-tree binary at
  this HEAD) remains owed; no shape claimed `identical` here.
- n542 successor: `1d3fba2a5` (erased-None decline tests:
  BinOp fold q1/t5, refuse pass x104, tsolve q4; parent
  `dc2381982`; `comptime.py`/`coro.py`/`tsolve/solve.py`
  +46/-8) is **NOT** an ancestor of master or HEAD. Sibling
  branch `work/a20n542-gir-selfhost-compiled-output-d` tip is
  exactly `1d3fba2a5`: `1d3fba2a5..n542` = 0 (no NEW commits
  beyond it, no successor landed), `master..n542` = 1 unique,
  `n542..master` = 414. Per spawn brief the sibling's
  subscript `_aapi` truthiness fix is in-tree uncommitted
  awaiting its build7 — not git-visible here and not touched.
  Parent lands the successor only when that build7 round
  completes (then test_gimple + compile_stdlib + recount +
  doc Status in that lane).
- emit_loops x13 CLEARED, unchanged: `dc2381982` YES ancestor
  via land `abf8ed030`. `b44d5772e..master` touches
  `emit_loops.py` in 3 commits: `dc2381982`, `b78cb6562`
  (proven-int is-None fold, via merge `3a4250f47` —
  discriminated: its emit_loops/emit_exprs/emit_infra/
  emit_resolve diff is 297 lines, 0 hits for `_slit`/`_eci`/
  `_aapi`/`_async_value_api`/`DBG53`), and the merge itself.
- Remaining walls stand verbatim on HEAD/master (old forms;
  the `1d3fba2a5` replacements are sibling-only):
  `comptime.py:2237` `v = bindings.get(node.name)` (`_eci`);
  `coro.py:1736,1744` `if callee is not None:`;
  `solve.py:352,356` `if rep is not None:`;
  `module_gen.py:8594-8595` `_aapi = _async_value_api(...)` /
  `if _aapi is not None:` — untouched by `1d3fba2a5` (its
  stat is only the three files above). Print-separator/
  `_slit` rc0 family (funcs/41/43 per a20n672-678) and
  subscriptable/unpack remainders: `dc2381982..master`
  diff over `emit_calls`/`emit_exprs`/`module_gen`/
  `emit_infra` = 643 lines, 0 hits for `_slit`/`_aapi`/
  `_async_value_api`/`DBG53`; `dc2381982..master` over
  `comptime.py`/`coro.py`/`mojo/tsolve/` = 0 lines;
  compiled-output doc 0 commits `dc2381982..master`.
  Cleared ancestors re-verified: `_mojo_dup` `f08fd5e7d` YES,
  `_fwg_children` `1bc63a1c6` YES.
- Citers live, untouched: parent SPLIT `:1`, sibling
  `...-part2-part4.md:15` (cited again `:949` ff.),
  `bugs/hard/README.md:39`, stage2 doc `:720,748` ff.
  Ratchet pre-edit rc=0 (539 `bugs/`-prefixed/130 files,
  90 bare/46 files, zero-NEW).

Exact closing sequence unchanged in form, updated in
condition: re-check ancestry of `1d3fba2a5`/successor +
subscript/print-sep loci against the then-master first;
only if successor LANDED **and** subscript/print-sep loci
cleared — sole gb30 fleet-form build (`tools/memslot.py
--gb 30 --minutes 240 -- tools/selfhost_probe.py build
<ABS>`), ladder, probe trivial + s1/s2/s3 + umbrella
funcs/39,42 + call_args/10 identical, Done-when both
halves; deletion only when SPLIT children all deleted
(this doc is the last below its parent line) + citer
repair + ratchet zero-NEW in the same commit.

## Status (2026-12-15, lane a20n679 addendum on HEAD `02b6a4941`, re-checked vs master `d1129a403`): reference half fresh PASS (gb8: main 3 shapes peak 0.2 GB + both child pins), walls re-checked pre-decision and stand; NO gb30 burned (explicit justification); doc stays (partial)

Fresh reference runs (memslot `--gb 8 --minutes 60` each):

- `python3 test_gir_selfhost_worklist_part2_part2.py` (no
  `SELFHOST_OUT`): `PASS: reference path matches CPython on
  3 shapes`, then the designed `FAIL: SELFHOST_OUT is
  unset` (child exit 1, peak 0.2 GB) — reference PASS,
  binary half unrun by design.
- `python3 test_gir_selfhost_worklist_part2_part2_part1.py`:
  PASS (`print(*[1, 2, 3])` lowers without a list repr),
  exit 0, peak 0.1 GB.
- `python3 test_gir_selfhost_worklist_part2_part2_part2.py`:
  PASS (reference dump calls `add3` with 3 arguments and
  `fire.py run` matches CPython for 2 shapes), exit 0,
  peak 0.0 GB.

Pre-decision re-check (immediately before the build
decision; master unchanged at `d1129a403`, HEAD =
`02b6a4941` census commit on top): `1d3fba2a5` still NOT
an ancestor of master (`git merge-base --is-ancestor`
NO); n542 tip still exactly `1d3fba2a5` (0 beyond, 1
unique vs master); `comptime.py:2237` still
`v = bindings.get(node.name)`, `coro.py:1736,1744` still
`if callee is not None:`, `solve.py:352,356` still
`if rep is not None:`, `module_gen.py:8594-8595` still
`_aapi = _async_value_api(...)` / `if _aapi is not None:`
on HEAD/master; `dc2381982..master` diff over
`comptime.py`/`coro.py`/`mojo/tsolve/` = 0 lines.
Walls stand exactly as censused above.

NO gb30 build burned, explicitly justified: the spawn
condition for the sole gb30 build — successor LANDED on
master **and** subscript/print-separator loci cleared —
is false on both counts (successor not landed, no NEW
commits beyond `1d3fba2a5`; `_aapi` site and print-sep/
`_slit` loci unchanged, `1d3fba2a5` touches neither).
Emit_loops clearance means such a build would now link
rc0, but on the a20n619/a20n620 master-tree verdicts that
binary is still RED for every remaining family
(BinOp-left-drop rc0 corpus 10/18 + q4 rc139,
coro refuse-multi-slot rc1 funcs/26, print-sep/`_slit`
rc0 funcs/41/43 DIFFERENT, subscriptable/unpack incl.
the `module_gen` site). A sole gb30 build from this tree
would only re-measure that RED and could not produce
the required umbrella probes (funcs/39,42 +
call_args/10 `identical`) or the Done-when both-halves
pass, so it was not queued. No `--no-cache` used; no
production code changed (no stdlib-compile/`test_gimple`
delta owed). Read-only git only on the sibling tree;
no sibling processes touched.

Disposition: **doc STAYS (partial); citers untouched**
(parent SPLIT `:1`, sibling part4 `:15`/`:949` ff.,
`bugs/hard/README.md:39`, stage2 doc `:720,748` ff. —
re-verified at census). Closing sequence unchanged from
the census Status above: re-check ancestry of the n542
successor fixes (landed + subscript/print-sep cleared)
against the then-master first, then sole gb30 fleet-form
build, ladder, probe trivial + s1/s2/s3 + umbrella
funcs/39,42 + call_args/10, Done-when both halves;
deletion + citer repair + ratchet zero-NEW only on
all-`identical`.
