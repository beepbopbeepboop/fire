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
