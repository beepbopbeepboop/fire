SPLIT: GIR_selfhost_worklist-part2-part4-part1-part3 (part1 closed a20n223, part2 closed a20n236, part4 closed a20n222, part5 closed a20n231)

# GIR self-host worklist part 2 part 4 part 1: binder core by-name binding for `**dict` spreads

Split from `GIR_selfhost_worklist-part2-part4` (hard). The `**dict` spread family in `funcs/28` crashes the self-hosted compiler. The binder `_try_lower_call_with_dict_spreads` (`mojo/backend_gimple/emit_calls.py:384`) binds calls with `**` spreads by parameter NAME using runtime dict lookups (`mojo_dict_contains` / `mojo_dict_pop_int` / `mojo_dict_pop_str`). This part owns the core by-name binding logic for `**dict` spreads when no `*` spread is present.

The six shapes in `funcs/28`:
- `add3(**kwargs)` — dict variable, no `*`
- `add3(*[], **kwargs)` — empty literal `*` + dict variable (literal-`*` expansion is part 2)
- `label(**{"name": "x"})` — dict literal only
- `label("n", **{"tail": "t"})` — positional + dict literal
- `label(*["a", "-"], **{"tail": ""})` — literal `*` + dict literal (literal-`*` expansion is part 2)
- `add3(0, *[0], **{"c": 0})` — positional + literal `*` + dict literal (literal-`*` expansion is part 2)

This part covers the core by-name binding for shapes 1, 3, 4 (no `*` spread, or `*` already expanded by part 2). The binder must:
1. Lower positional args and explicit kwargs
2. Copy the spread dict (`mojo_dict_copy`)
3. For each fixed parameter (skipping `**kwargs` slot): if unbound, check `mojo_dict_contains`, then `mojo_dict_pop_int`/`mojo_dict_pop_str` with the default as fallback, or emit a binding TypeError for required params
4. If callee has `**kwargs` slot, merge remaining spread keys + explicit extra kwargs into it

## Goal

Make the four shapes without a `*` spread (or with `*` already expanded) compile and run under the self-hosted compiler with CPython's stdout and exit code:
- `add3(**kwargs)` with `kwargs` a dict variable
- `label(**{"name": "x"})` (dict literal only)
- `label("n", **{"tail": "t"})` (positional plus a dict literal)
- `add3(0, *[0], **{"c": 0})` (positional plus literal `*` plus a dict literal) — *after part 2 expands the `*`*

## Measured (2026-12-10, static analysis)

- The binder is called from `_lower_named_call` at `emit_calls.py:16572-16578` when `_call_has_double_star_spread(node)` is true.
- For the four shapes above, static analysis shows: 0 positional (shapes 1, 3), 1 positional (shape 4), 2 positional after `*` expansion (shape 6). All have `len(pos_nodes) <= _named_slots` (3 for `add3`/`label`), no `double` param, param names known.
- So the binder should NOT decline for these shapes — it should return a full `arg_pairs` list.
- The decline guards that could fire: non-literal `*` (line 436-450, handled by part 2), several `**` spreads (line 451), unknown param names (line 453), more positionals than named slots (line 458), `double` param (line 460).
- The runtime dict lookup uses `mojo_dict_contains` + `mojo_dict_pop_int`/`mojo_dict_pop_str`. The self-hosted binary may have a codegen bug in these calls (wrong ctype, missing cast, wrong temp handling).
- Reference path is correct: all six shapes are `SAME` under `python3 fire.py run` vs `python3`.

## Acceptance

- The four shapes (1, 3, 4, and 6 after part 2) run under the self-hosted binary with `identical` verdict from `tools/selfhost_probe.py probe` and exit 0, matching CPython's output.
- Reference behaviour unchanged: `python3 fire.py run` on each shape still equals `python3`.
- The doc records whether each shape was bound by name or declined (measured on binary, not inferred).

## Done when

New test `test_gir_selfhost_worklist_part2_part4_part1.py` (added by this part). It writes the four programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT>` on the four programs and asserts every verdict is `identical` with rc=0. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part1.py

The self-hosted half costs seconds per program; the ~15-minute build behind `SELFHOST_OUT` is the integrator's.

## Notes

- If a shape declines (returns `None` from the binder), that is part 3's domain — the `_kwp` read in `_expand_sole_spread_into_fixed_slots`. This part only fixes the binder's success path.
- The literal-`*` expansion (lines 436-450 of `emit_calls.py`) is part 2. This part assumes `pos_nodes` already has the expanded elements.
- Do not fix `**d` with unknown key in this change: CPython raises `TypeError`, the binder currently drops the key (separate defect, fixed 2026-12-10 in `test_dict_spread_unexpected_key.py`).

## Status (2026-12-11)

Planned. No code changed. No binary available in this worktree to measure the exact failure mode. The static analysis suggests all four shapes should take the binder's success path. The next worker with a built `SELFHOST_OUT` should run the probe with `-v` and temporary prints at the decline sites (lines 436, 451, 453, 458, 460) to confirm which path each shape takes.

## Status (2026-12-12, a20 round): Done-when pin landed; two binder-core defects fixed on the reference compiler

Landed:

- `test_gir_selfhost_worklist_part2_part4_part1.py`, this doc's Done-when pin: the four Goal
  shapes with `funcs/28`'s exact callees, reference half (`fire.py run` == CPython), compiler
  half (`fire.py build` + run == CPython), and self-hosted half (`tools/selfhost_probe.py
  probe`, rc=0 and `identical` per shape, FAILs when `SELFHOST_OUT` is unset). Measured on
  this tree (`memslot --gb 8`, peak 0.9 GB): reference PASS 4/4, compiler PASS 4/4,
  self-hosted FAIL only for unset `SELFHOST_OUT` -- the designed failure mode, not a pass.
- `mojo/backend_gimple/emit_calls.py`, `_pop_spread_param` + the binder fill loop: a
  parameter whose slot is the TAGGED word (a `= True`/`= False`/`= None` default) kept its
  kind through a `**` spread. Before: `def f(a, flag=True); f(**{"a": 5})` printed `5|1`
  and `f(**{"a": 5, "flag": False})` printed `5|0` on the compiled path (CPython `5|True` /
  `5|False`). The fill loop now boxes a declared default by its own kind (the
  `_param_box_defaults` node, `mojo_box_none` under the `_param_none_defaults` flag, exactly
  as `_box_param_call_args`'s omitted arm) and reads a tagged slot with
  `mojo_dict_pop_tagged`. Pinned by `test_dict_spread_tagged_default.py`: 24/24 engine
  outputs (8 programs x CPython / `fire run` / `fire --jit`; before this change the five
  tagged shapes printed `1`/`0` for `True`/`False`/`None`).
- `mojo/backend_gimple/emit_calls.py`, binder admission + `_direct_call_binding_message`:
  a `**` spread into a ZERO-parameter callee compiles and binds. Before: `def f(): ...;
  f(**{})` failed the build ("too many arguments to function 'f'; expected 0, have 1")
  because the binder's `not param_names and not expected_params` guard declined a known
  zero-parameter callee exactly like an unknown one. Admission now requires positive
  evidence -- `_root_function_def` finds the one definition this call reaches and it
  declares no parameters (hence no pack and no `**kwargs` slot; a caller-supplied kwslot
  still declines) -- after which the existing leftover-key check raises CPython's
  unexpected-keyword TypeError for a non-empty mapping. The twin bail in
  `_direct_call_binding_message` (`if not _names: return ''`) is removed: an empty
  `_func_param_names` entry is a known callee with no ordinary named parameters (the
  presence test above already separated unknown), and the arms below already accept any
  surplus for a `*args` pack and any keyword for a `**kwargs` slot, so surplus/unexpected
  judgments now raise CPython's TypeError for zero-parameter, `*args`-only and
  `**kw`-only callees instead of emitting an unbuildable call. Pinned by
  `test_dict_spread_zero_param_callee.py`: 24/24 (empty literal/variable, unexpected key
  with CPython's exact message, surplus beside a spread, plain surplus/unexpected,
  star-only and `**kw`-only controls).
- `myinterpreter.py`: the surplus-positional message now says "was given" for exactly one
  argument given (both raise sites), matching CPython's wording the interpreter aims for;
  pinned by the `fire run` rows of the zero-parameter test above.

Measured on this tree (`memslot --gb 8` unless noted): the pin above 4/4 + 4/4;
`test_gir_selfhost_worklist_part2_part4.py` reference 6/6, compiler 28/28 (self-hosted
half FAILs only for unset `SELFHOST_OUT`, as specified); `test_dict_spread_missing_required.py`
15/15; `test_dict_spread_unexpected_key.py` 6/6; `test_dict_spread_method_call.py` 12/12;
`test_interp_double_star_spread_binding.py` 8/8; `python3 tools/suite.py stdlib` exit 0
(stdlib-syntax PASS, peak 3.8 GB, so its unexpected-failure count did not grow;
stdlib-dylib is DISABLED/not run on this tree, so its skip count could not be compared).

Still open (this doc is NOT deleted):

1. The self-hosted half of the named pin. No `mojo_selfhost` built from this tree was
   available, so whether each of the four shapes was bound by name or declined ON THE
   BINARY is still unmeasured -- the reference-compiler half passing is consistent with
   the binder's success path but is not binary evidence, and no such claim is made here.
   Next step (integrator): build with `python3 tools/selfhost_probe.py build <dir>` from
   this tree, then `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part1.py`
   (plus the family pin), recording per shape bound-by-name vs declined (`probe -v` /
   decline-site prints under `emit_calls.py` if any shape is not `identical`). Delete this
   doc in the same commit where the named test passes in full, then run
   `python3 tools/dangling_doc_refs.py --ratchet`.
2. Measured still reproducing on the compiled path this round, not fixed here (separate
   paths from this part's binder success path): a `**` spread into a NESTED function
   (`_lower_closure_call` never reaches this binder) prints a heap address where CPython
   prints `1|3`; the pack-before-keyword-only shape `def g(first, *extra, need,
   flag=False)` bound by spread prints a garbage first slot and `need` 0; a spread that
   omits several required parameters raises for the first slot only. The last two corners
   are tracked in the parent hard doc's Status.

## PARKED (2026-12-13, owner directive): cold-resume state

Parked by owner directive 2026-12-13; accumulated work lands to master as-is and this
task resumes later from this section. Claim `a20-gir-selfhost-worklist-part2-part4-`
(registered by the parent for 24h; the worker did not release or renew it), branch
`work/a20-gir-selfhost-worklist-part2-part4-`. At park time the tree is CLEAN: every
source/test/doc change is committed (commits below); build artifacts under `build/`
and scratch under `.tmp/` are gitignored and uncommitted.

Commits on this branch, oldest first:

- `ac5b16bc6` — binder round: `_pop_spread_param` tagged= arm (`mojo_dict_pop_tagged`),
  tagged-default boxing in the fill loop, known-zero-parameter admission in
  `_try_lower_call_with_dict_spreads`, `_direct_call_binding_message` empty-names bail
  removed, `myinterpreter.py` surplus `was`/`were` grammar, the Done-when pin test and
  the two new spread tests, plus the 2026-12-12 Status above.
- `5ad126ed8` — self-host build enabling fixes (both pre-existing drifts on base
  `cf4aa5a36`, measured below): `_SELFHOST_SIGS['jit_compile_and_execute']` arity 6 -> 7
  in `gimple_codegen.py` (+ the row added to `test_gimple.py`'s handwritten-signature
  subjects), and `fire.py` `build_executable` links `runtime/fire_async_runtime.cpp`
  when the header is in `c_code` OR `cpp_code` OR sibling companion objects exist.
- `de26875e9` — `unknown_decl_check.py` v1 adaptation of sibling lane
  `a20-gir-selfhost-worklist-part9-part2`'s bisect (relayed by the parent): hoisted
  `_as_str(f.name)`, indexed `_as_list` iteration in `_value`, explicit
  `_as_str(n.name)` filter loop in `unknown_reads`. The sibling's own fix was
  uncommitted in their worktree at park time — integrator dedupe needed.
- The park commit — this doc moved to `bugs/xhard/` with this section (doc-only commit).

Measured this continuation round (all on this branch/tree unless noted):

- Build 1 failed at GCC: `conflicting types for 'jit_compile_and_execute'` — base commit
  `0380f37fa` (in `cf4aa5a36`) added the 7th parameter `gcc_extra_flags` to `fire.py`'s
  definition without updating the 6-parameter `_SELFHOST_SIGS` row, and the anti-drift
  test omitted that row. Fixed in `5ad126ed8`; arity verified 7=7 by `inspect`.
- Build 2 then failed at link: undefined `mojo_dyn_async_lookup/register/unregister`
  and `mojo_async_schedule_ready`, referenced from a hash-named CAS sibling object
  (contextlib `AsyncExitStack` DynAwaiter) while the root `.c` had no async header, so
  `build_executable` never linked `fire_async_runtime.cpp`. Fixed in `5ad126ed8`; a
  small contextlib-import repro then built and ran through `fire.py build`.
- Build 3 compiled and linked ("Built: .../mojo_selfhost") but the copy out failed:
  my relative output dir resolved inside `selfhost_probe`'s temp dir (it copies while
  chdir'd there) and the binary was deleted with that TemporaryDirectory. Lesson,
  now in the remaining-items list: always pass an ABSOLUTE build dir.
- Build 4 (absolute dir) succeeded: `build/selfhost-a20/mojo_selfhost`. Named test with
  `SELFHOST_OUT` set: reference PASS 4/4, compiler PASS 4/4, self-hosted FAIL all four
  shapes rc=1 DIFFERENT. Direct binary smoke: `print(1)`, a plain `add3(1,2,3)` call and
  the spread shape ALL fail with `use of unknown declaration` (`print` / `a`/`b`/`c`) —
  before any binder code runs. Empty and `x = 1` programs exit 0.
- Attribution baseline: a temp worktree at `cf4aa5a36` + only `5ad126ed8` (cherry-pick
  `fd72e098d` there; binary at that worktree's `build/selfhost-base/mojo_selfhost`).
  That binary fails `print(1)`,
  plain and spread programs IDENTICALLY. Conclusion: the unknown-declaration binary
  failure is pre-existing on this base; the `ac5b16bc6` binder changes are exonerated
  for it. (Remove that temp worktree on resume once this is recorded.)
- `de26875e9` verified at reference level: generated C for `unknown_decl_check.py`
  goes from 3x `mojo_in_dispatch_int` (baseline tree) to 0; `test_unknown_decl_check.py`
  passes unchanged. BUT a rebuilt binary with the fix (`build/selfhost-a20-fix/`) STILL
  fails: `print(1)` unknown declaration; plain `add3` segfaults (rc=139) in
  `mojo_set_contains_str` called from `unknown_decl_check_unknown_reads`; spread shape
  unknown `a`/`b`/`c`. The v1 fix is necessary but not sufficient.
- Neighbours re-verified after the enabling fixes: tagged-default test 24/24,
  zero-param test 24/24, missing-required 15/15, `test_selfhost_sig_types_declared.py`
  PASS, `test_gimple.py` direct run 486 passed / 10 failed (all in unrelated areas;
  the suite `gimple` job is DISABLED on this tree (the compiled-dataclass
  `__dataclass_fields__` defect, fixed by `fbd90085e`), and the
  handwritten-signature test PASSes including the new subject), `tools/suite.py stdlib`
  exit 0 on rerun (first attempt RESOURCE-capped at the 4 GB ceiling under load — not
  a verdict; rerun PASS peak 1.8 GB; stdlib-dylib DISABLED/not run).

Exact remaining items, in order:

1. Bound-side iteration (audited, NOT yet applied — no edits were made). Suspect next
   locus in `unknown_decl_check.py`: line 225 `self.bound.update(_IDENT_RE.findall(s))`
   in `_strs`, and line 271 `self.bound.add(node.name)` in `_node`. If boxed names enter
   `bound`, string membership misses and `mojo_set_contains_str` can crash on box-bit
   elements (the rc=139 above). Apply `_as_str(...)` at both (explicit `_as_list` loop
   for the findall result). Also audit `_alias_value_ids`'s dynamic
   `getattr(a.value, 'name', None) == 'alias'` compare and `format_diagnostic`'s
   `node.name` read.
2. Fast iteration vehicle (prepared, result PENDING/UNVERIFIED at park time):
   `.tmp/a20repro/udc_driver.mojo` imports `unknown_decl_check` and `fire_compiler`,
   calls `unknown_reads` on an `add3` program and a `print(1)` program, prints counts
   and names. Its first build under `memslot --gb 8` breached the ceiling (8.4 GB,
   RESOURCE kill, no verdict); the rerun under `--gb 16` was still running in the
   background when parked — DO NOT assume its result; on resume, identify that job by
   exact pid before any kill (CLAUDE.md process-safety rules) or just rerun:
   reference-compile the driver (`fire.py build`, `--gb 16`), iterate item 1 there
   until valid programs give count=0 with no crash AND a genuinely unknown name is
   still reported (add a negative case to the driver first).
3. Rebuild the self-host binary from this branch with an ABSOLUTE output dir:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label a20-gir-selfhost-worklist-part2-part4- -- python3 tools/selfhost_probe.py build <ABS dir>`
   (measured build peak ~16 GB; queue waits dominated wall time this round — up to
   ~2-3 h including FIFO queue). Smoke the binary directly on `print(1)`, plain and
   spread programs before the full test.
4. Named test in full: `SELFHOST_OUT=<ABS dir> python3 test_gir_selfhost_worklist_part2_part4_part1.py`
   (all three halves). Record per shape bound-by-name vs declined ON THE BINARY from
   the probe `.ci` work dir (`<dir>/probe/<shape>.ci`: binder signatures are
   `mojo_dict_copy` + `mojo_dict_pop_int`/`mojo_dict_pop_str` +
   `mojo_raise_unexpected_keyword`; an `identical` verdict against the reference dump
   is the primary evidence). If a shape is DIFFERENT, take the first differing step
   from `probe -v` output and fix at that locus (binder guards/fill loop in
   `emit_calls.py`, or the next `unknown_decl_check` shape), then rebuild.
5. If all four shapes pass in full: delete this doc (now under `bugs/xhard/`) in the
   same commit and run `python3 tools/dangling_doc_refs.py --ratchet` until clean.
   Dedupe on landing: sibling lane `a20-gir-selfhost-worklist-part9-part2` carries the
   same `unknown_decl_check` locus fix uncommitted; old branch
   `work/bug-gir-selfhost-worklist-part2-part4-pa-5` carries a similar pin + tagged fix
   (superseded by `ac5b16bc6` on the newer base here).
6. Verification owed on resume: named test (3 halves), tagged + zero-param tests,
   neighbours (missing-required, unexpected-key, method-call, family pin,
   `test_unknown_decl_check.py`, `test_selfhost_sig_types_declared.py`), and
   `python3 tools/suite.py stdlib` exit 0.

Blockers: memslot FIFO queue (machine saturated by parallel lanes; 30 GB builds queue
for hours) and the still-unproven bound-side hypothesis in item 1. Unverified caveats:
the `--gb 16` driver build result (item 2); whether the bound-side `_as_str` edits
cure the binary (no rebuilt binary with them exists yet); the sibling lane's fix was
also rebuild-pending at park time. Scratch that may need recreating if `.tmp` was
cleaned: `.tmp/a20repro/{main.mojo,udc_driver.mojo}`, `.tmp/a20binprobe/t{0,1,2,3}.mojo`.

## Status (2026-12-13, a20n82 resume round): bound-side `_as_str` landed; binary verdict still queued

Branch `work/a20n82-gir-selfhost-worklist-part2-pa`. Commits: `072081d1b` (unpark move
`bugs/xhard/` -> `bugs/hard/`, doc-only), `54ad2e73f` (the fix below). This Status is
the next commit. Parked items 1-6 above are superseded by this section where they
conflict; item 2's driver was not needed (generated-C evidence below is stronger).

Landed (`54ad2e73f`, `unknown_decl_check.py` only) — parked remainder item 1, the
bound-side twin of master's v2 read-side fix:

- `_Scan._strs`: indexed `_as_list` loop over `_IDENT_RE.findall(_as_str(s))`, each
  element `bound.add(_as_str(...))` — replaces `bound.update(findall(...))`.
- `_Scan._node` binding arm: `bound.add(_as_str(node.name))`.
- `_stdlib_declared_names`: `_as_str` on `m.group(1)`/`m.group(3)` captures; group(2)
  findall results enter `names` by the same indexed loop.
- `_alias_value_ids`: indexed `_as_list` pairs + direct `a.value`/`b.target` field
  reads + `_as_str(a.value.name) == 'alias'` — replaces `zip` iteration + dynamic
  `getattr(a.value, 'name', None)` compare (the audited suspect in item 1).
- `unknown_reads` final filter: indexed loop over `_as_list(scan.reads)` (was
  iteration, same `_as_str(n.name)` unwrap).
- `format_diagnostic`: `name = _as_str(node.name)`.

Measured on this tree:

- `test_unknown_decl_check.py` PASS (rc=0, "ok") — includes alias-value, valid-binding
  and modular-layout cases. `test_selfhost_sig_types_declared.py` PASS.
- Generated C for `unknown_decl_check.py` (`compile_to_gimple(do_imports=False)`),
  baseline `072081d1b` vs fix: `mojo_set_update` 2 -> 0, `mojo_set_add_int` 9 -> 0,
  `mojo_set_add_str` 238 -> 253; `mojo_in_dispatch_int` 0 and `mojo_or_word` 0 on
  both. `_Scan__strs` now lowers to `mojo_list_get_untyped_keep_none` +
  `mojo_set_add_str` on a `char *` — names enter `bound` as plain strings.
- `MEMLIMIT_GB=8 python3 tools/suite.py stdlib` exit 0: 1 passed, 0 failed,
  1 disabled (stdlib-dylib, known-red per `bugs/gate-stdlib-dylib.md`), peak 4.4 GB.
  stdlib-syntax child passed; stdlib-dylib not run, so no skip-count comparison.
- Named test (`memslot --gb 8`, peak 1.0 GB): reference PASS 4/4. Compiler half
  FAIL 4/4 (built exe rc=1, empty stdout) — **pre-existing on master, exonerated by
  baseline**: a trivial `print(1)` built exe crashes identically in the
  libmojostdlib initializer (`AttributeError: __dataclass_fields__` in the
  `_colorize` toplevel ctor, before main), and a temp worktree at `072081d1b`
  (pre-fix) reproduces the identical crash. Not this change, not the binder:
  master's stdlib-dylib is known-red/disabled. The parked round's compiler PASS
  (2026-12-12) predates the master move that reddened the dylib. The test exits at
  the compiler half, so it never reached the self-hosted half this round.
- Neighbours with build/jit halves (tagged-default, zero-param, missing-required,
  unexpected-key, method-call, family pin) were NOT rerun: every built exe hits the
  same baseline-identical dylib-initializer crash on master, so rerunning now can
  only rediscover it. Rerun them at integrator step 6 below.

Still open — the self-hosted binary verdict is UNMEASURED (no probe verdict is
claimed; no sibling binary was used as proof). A gb30 build from this tree was
launched with absolute out_dir `build/selfhost-a20n82` (memslot label
`a20n82-gir-selfhost-worklist-part2-pa`, log `.tmp/selfhost-build.log`); at Status
time it was still QUEUED in the memslot FIFO (4 ahead: 30/24/24/24 GB; system used
~116 of the 120 GB cap). If that wrapper is still alive at integration, check its
log/ledger label before launching a duplicate.

Integrator steps, exact order:

1. Build from the integrated tree, ABSOLUTE out_dir (a relative dir resolves inside
   `selfhost_probe`'s temp dir and is deleted with it — parked Build 3):
   `python3 tools/memslot.py --gb 30 --minutes 240 --label a20n82-gir-selfhost-worklist-part2-pa -- python3 tools/selfhost_probe.py build <ABS dir>`
2. Smoke the binary directly on `print(1)`, a plain `add3(1,2,3)` and the spread
   shape: expect no `use of unknown declaration` and no segfault in
   `mojo_set_contains_str` from `unknown_reads` (the parked rc=139 locus).
3. Binary verdict (this is the Done-when evidence; the named test's compiler half
   cannot pass while master's stdlib-dylib is red, per the baseline above):
   `python3 tools/selfhost_probe.py probe <ABS dir>` on the four Goal shape files —
   each must be rc=0 `identical`. Record per shape bound-by-name vs declined from
   the probe `.ci` (`mojo_dict_copy` + `mojo_dict_pop_int`/`mojo_dict_pop_str` +
   `mojo_raise_unexpected_keyword` signatures). Then, once the dylib is green,
   `SELFHOST_OUT=<ABS dir> python3 test_gir_selfhost_worklist_part2_part4_part1.py`
   in full.
4. If any shape is DIFFERENT: first differing step from `probe -v`, fix at that
   locus (binder guards/fill loop in `emit_calls.py`, or the next
   `unknown_decl_check` shape), rebuild from step 1.
5. If all four shapes are `identical`: delete this doc in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` until zero-NEW (baseline
   `9da855206`; walker prunes xhard citers `40f5fc509`; no OPEN_WORK regen).
6. Verification owed at the verdict: named test (all halves, dylib permitting),
   tagged + zero-param + missing-required + unexpected-key + method-call tests,
   family pin `test_gir_selfhost_worklist_part2_part4.py`,
   `test_unknown_decl_check.py`, `test_selfhost_sig_types_declared.py`, and
   `python3 tools/suite.py stdlib` exit 0.

Blockers: memslot FIFO queue (machine at cap; head gb30 ticket waiting since
13:57) for the binary verdict, and master's known-red stdlib-dylib
(`bugs/gate-stdlib-dylib.md`) for the named test's compiler half. Neither is
caused by `54ad2e73f` (baseline-proven above for the latter; the former is queue
admission, not a code property).
## Replan (2026-12-13): five easy parts, and what is deliberately not one

This doc was replanned by `fix-replan-gir-selfhost-worklist-part2-part4-part1` because the
hard class has no pool slot. The five parts above carry the remaining work; each is a self-contained
defect with a fast-tier test, and each was reproduced on this tree before being filed (CPython vs
`python3 fire.py run` vs `python3 fire.py --jit`). Mapping:

- `...-part1`: explicit keyword beside a `**` spread into a `**kwargs` slot — build fails in
  `_try_lower_call_with_dict_spreads`'s merge loop (`emit_calls.py:1032`).
- `...-part2`: `**` spread into a NESTED function — `_lower_closure_call` passes the dict as
  parameter 0 (this doc's "Still open 2", first item).
- `...-part3`: spread key colliding with a positional/explicit keyword — silently re-binds or reports
  "unexpected keyword" (the parent doc's `GIR_selfhost_worklist-part2-part4.md` item 3 gap).
- `...-part4`: non-string spread key — silently ignored or merged instead of `keywords must be
  strings`.
- `...-part5`: spread omitting several required parameters — only the first is named (this doc's
  "Still open 2", third item).

Disposition of this doc's earlier "Still open" items, measured 2026-12-13 on this base:

- The four Goal shapes bind by name on the reference AND on the compiled path: `fire.py run` and
  `fire.py --jit` both print CPython's output for all four (`6`, `x:`, `n:t`, `0`).
- The pack-before-keyword-only corner (`def g(first, *extra, need, flag=False)` bound by spread) now
  prints CPython's `4` on `--jit`; it is no longer reproducing, so it is not a part.
- "A spread that omits several required parameters raises for the first slot only" became part 5.
- `fire.py build` on this base builds and runs a trivial program (`print(1)` -> `1`, rc 0), so the
  2026-12-13 a20n82 Status's "every built exe crashes in the libmojostdlib initializer on master"
  no longer reproduces on HEAD; it was a property of that base, not of this doc's shapes.

What is NOT a part, and why: the SELF-HOSTED binary verdict (this doc's Goal, binary half). It needs
the ~15-minute / ~16 GB whole-closure self-host build, which `TASK`/`CLAUDE.md` reserve for the
integrator, so it cannot be the cheap Done-when test a part requires. It is also blocked by a
universal self-host failure measured at the parked round: the binary built from this family rejected
EVERY program (`print(1)`, a plain `add3(1, 2, 3)`, and the spread shape) with `use of unknown
declaration` before any binder code ran — a self-host-build defect owned by the part9 worklist docs
(`GIR_selfhost_worklist-part9.md`, `...-part9-part2.md`), not by the binder. When a binary from a
tree with that failure fixed exists, the measurement is the existing pin
`test_gir_selfhost_worklist_part2_part4_part1.py` (`SELFHOST_OUT=<abs dir>`), not a new test; that
pin's self-hosted half is unchanged by the five parts (they are reference/compiled-path fixes).

Related, deliberately not filed here: a `**` spread into a callee that has ONLY `*args`/`**kwargs`
(`f(*xs, **d)` with `def f(*args, **kwargs)`) prints garbage on `--jit` for both packs. That is the
`_kwp` fallback/operand path owned by `GIR_selfhost_worklist-part2-part4-part3.md` (its Status
covers fixed-parameter callees), so it belongs there; the interpreter's `*args` list-vs-tuple packing
difference on the same shape is a separate interpreter conversion issue, visible there.

## Status (2026-12-14, lane a20n439: ancestors verified, reference half fresh PASS, sole gb30 build queued)

Branch `work/a20n439-gir-selfhost-worklist-part2-pa`, HEAD and master both at
`0f4fd130e` at census. Prior round commits verified ancestors of HEAD:
`ac5b16bc6` (binder tagged/zero-param round), `54ad2e73f` (bound-side
`_as_str` in `unknown_decl_check.py`), and fleet-green `3169f082c`. No
production code touched this round yet; no binary verdict claimed yet.

Fresh reference measurement on this tree: the named pin's reference half
(`fire.py run` == CPython on all four Goal shapes) PASS 4/4, no failures.

Remaining (this lane, in order): the sole from-tree build
`python3 tools/memslot.py --gb 30 --minutes 240 --label a20n439-gir-part2-pa -- python3 tools/selfhost_probe.py build <ABS dir>`
(launched 2026-12-14; queued in the memslot FIFO behind sibling builds),
then `SELFHOST_OUT=<ABS dir> python3 test_gir_selfhost_worklist_part2_part4_part1.py`
in full — every shape must probe `identical` rc=0. If all four are identical
and the doc's terms are met, delete this doc in the same commit (repairing
the SPLIT line in `GIR_selfhost_worklist-part2-part4.md`, the census line in
`GIR_selfhost_worklist-part2-part4-part2.md`, and the `bugs/hard/README.md`
row, naming the closing commit) and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW. If a shape is
DIFFERENT at this doc's owned locus (binder success path), fix + pin +
re-probe in this assignment (compiled-path verification: stdlib-syntax
exit 0, `test_gimple` vs baseline 506/0).
