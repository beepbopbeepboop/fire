SPLIT: GIR_selfhost_worklist-part9-part2-part2

# GIR self-host worklist part 9 part 2: `digits(n, acc)` in funcs/32 keeps its `MojoList *` type in the self-hosted binary

Split from `bugs/focus/GIR_selfhost_worklist-part9.md` (hard). The reference path already types
`digits`'s `acc` as `MojoList * digits_2f7ad9 (int64_t n, MojoList * acc)`. The self-hosted binary
does not. Parts 1 and 2 of the parent landed earlier; this part is the self-host divergence that
remains, for `funcs/32_recursion_accumulator.py` only. `params/21_early_returns.py` is part 3.

## Goal

Fix the one chain step that differs for `digits:acc` on the self-hosted binary. The step is not yet
known, and this part is not started until it is named. The integrator runs
`python3 tools/selfhost_probe.py chain <dir> digits:acc` (part 1's subcommand) against the built
binary and writes the first differing step into this Goal, with the four values from each side.

Candidates, from the parent's measured chain, in chain order:

1. `container_obs` (`_param_container_obs['digits']['acc']`): the `ListExpr` arm of
   `_static_arg_container` (`mojo/backend_gimple/module_gen.py`, nested near line 21879).
2. `noncontainer_obs` (`_param_noncontainer_obs['digits']`): it must NOT contain `acc`. On the
   reference path it holds only `n`.
3. `container_types` (`_param_container_types['digits']['acc']`): `_gmh_resolve_param_containers`
   (`module_gen.py` ~13084), the `len(_types) == 1` check on the unanimous set.
4. `inferred` (`_inferred_param_types['digits']['acc']`): the `for _fn in _pct` loop in
   `_gmh_reconcile_param_container_kinds` (`module_gen.py` ~12444, the loop near 12502). `_pct` is
   read through `getattr(self, '_param_container_types', None) or {}`.

Fix at the step that differs, and only there. Do not add a second route to `MojoList *`.

Measured 2026-12-13 (see Status below): no step differs. On a compiled binary
built from this tree, `chain digits:acc` shows all four steps identical to the
reference. The remaining `probe` failure is downstream of the chain (the binary
crashes with "use of unknown declaration" before emitting any C), not a
parameter-typing divergence.

## What is already in place (do not redo)

- Default site A, the `int64_t` default that the parent asked to be replaced by call-site
  evidence: `funcs_shared._param_ctype` (`mojo/backend_gimple/funcs_shared.py` ~738). Landed as part 1
  (`42900519d`): it now consults the unanimous call-site container evidence itself before falling to
  `gen._resolve_type(None)`. If the chain shows step 4 empty, look at why reconcile did not write
  the entry; do not add a second consult inside `_param_ctype`.
- Default site B, the veto that declines a container ctype: `_gmi_apply_call_site_param_evidence`
  (`module_gen.py` ~259-460), its `cur is None` arm (`if not (is_bytes or is_cstr or is_double):
  continue`). That veto is deliberate (`f(2.5)` alongside `f([1, 2])`). Do not loosen it without a
  corpus case that needs it.
- The reference oracle (`8d81be0ff`, `test_gir_selfhost_worklist_part9_part2.py`) pins the reference
  answer. It is the comparison target, not the fix.

## Acceptance

- Under the built self-hosted binary, `tools/selfhost_probe.py probe <dir>
  tools/pydiff_corpus/funcs/32_recursion_accumulator.py` reports `identical`.
- `chain` on `digits:acc` shows all four steps equal on both sides.
- The reference output for funcs/32 is unchanged (the fix is in the path both sides share, or is
  gated so the reference never takes the changed arm).
- The `int64_t` default for an untyped parameter with a list call-site is no longer the answer on the
  self-hosted path for `digits`.

## Done when

New test `test_gir_selfhost_worklist_part9_funcs32.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/funcs/32_recursion_accumulator.py`
and asserts the verdict is `identical`. It fails when `SELFHOST_OUT` is unset, and names the variable
in its failure message, the same way `test_gir_selfhost_worklist_part9.py` does.
Run it with `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_funcs32`. The
self-host build is the integrator's; the test itself is seconds once the binary exists.

## Notes

- The parent's notes and the readings it records (fourth and fifth rounds) are the list of what was
  ruled out by reading. Do not repeat them. The `.get(k, ())` membership rewrite was ruled out on
  paper, not measured; drop it unless the chain shows `_confident_scalar_locals` non-empty on the
  binary.
- When this part lands, the parent's `test_gir_selfhost_worklist_part9.py` still covers both
  programs. It stays until part 3 lands too; then delete the parent doc in the same commit.

## Status (2026-12-13, worker a20-gir-selfhost-worklist-part9-part2): chain measured identical; two self-host build blockers fixed; binary probe still blocked by a downstream crash

Verdict: partial. The Goal's question is answered — no chain step differs for
`digits:acc` — and the Done-when test is landed, but the doc is NOT deleted:
`probe` on the built binary still reports DIFFERENT because the binary crashes
downstream of the chain before emitting any C (details below). Deleting this
doc requires that `identical` verdict.

### Measured chain (the Goal's reading)

Built the self-hosted binary with `tools/selfhost_probe.py build` (see the
enabler fixes below; final build peak 15.3 GB under memslot --gb 30), then:

    $ python3 tools/selfhost_probe.py chain build/selfhost-p9p2 digits:acc
    digits:acc
      container_obs      ['MojoList *']   ['MojoList *']
      noncontainer_obs   ['n']            ['n']
      container_types    'MojoList *'     'MojoList *'
      inferred           'MojoList *'     'MojoList *'
      all four steps identical

The same run's `flatten:acc`, `flatten:items` (`container_types=None`,
`inferred='int64_t'` — the demoted iteration-only guess) and `sum_to:acc`
(all empty/None) are also identical on both sides. So landed part 1
(`42900519d`, step 5) plus landed part 3's membership rounds already carry
`digits:acc` to `MojoList *` in the compiled binary; there is no remaining
chain step to fix, and none was changed.

### Why probe still reports DIFFERENT (not a typing divergence)

    $ python3 tools/selfhost_probe.py probe build/selfhost-p9p2 \
        tools/pydiff_corpus/funcs/32_recursion_accumulator.py
    32_recursion_accumulator  rc=1  utf8-ok DIFFERENT (2968 diff lines)
       stderr: Unhandled exception: .../32_recursion_accumulator.mojo:2:8:
               error: use of unknown declaration 'n'

The self-hosted run exits 139 in the chain invocation and 1 in probe, writes
no `.ci`, and fails the same way on a two-line program (`x = 1` / `print(x)`:
"use of unknown declaration 'print'" and `'x'`, stack
`gimple_codegen__run_pipeline -> mojo_raise`). The compiled binary currently
cannot compile any program; the parameter-container tables above are populated
correctly before that crash. This is a separate self-host breakage on master
HEAD, not a `digits:acc` step: it needs its own bug/doc. Until it is fixed,
no binary-level `identical` verdict is reachable for funcs/32 (or for
part 3's params/21, whose chain the parent doc audits the same way).

### Enabler fixes landed in this commit (both measured build failures on HEAD)

1. `gimple_codegen.py`: `_SELFHOST_SIGS['jit_compile_and_execute']` listed 6
   C parameters; `0380f37fa` added `gcc_extra_flags` as a 7th to `fire.py`'s
   definition. Every self-host build failed at gcc with "conflicting types
   for 'jit_compile_and_execute'" (6-param declaration vs 7-param definition).
   Row corrected to 7 `int64_t` slots, and `jit_compile_and_execute` added
   (arity-only, home=None) to the subjects of
   `test_handwritten_selfhost_signature_tables_match_the_source` in
   `test_gimple.py`, which previously never checked this free function.
2. `fire.py` (`build_executable`): the `fire_async_runtime.cpp` compile/link
   was nested inside `if cpp_code:` and tested only the root module's C, so a
   sibling cpp_async CAS object referencing `mojo_dyn_async_*` /
   `mojo_async_schedule_ready` (all defined in
   `runtime/fire_async_runtime.cpp`) linked without its runtime and died with
   undefined symbols. Hoisted after the sibling-object loop, condition
   `'fire_async_runtime.h' in c_code or sibling_cpp_objs`, mirroring
   `driver.py`. After this, `selfhost_probe build` links and produces
   `mojo_selfhost` (build6, peak 15.3 GB).

Build history this round, for the integrator: build1 memcap 20-min timeout
under load (peak 3.5 GB); build2 gcc conflicting-types above; build3 ld could
not open a CAS module `.o` (errno=2, since republished); build4 undefined
dyn-async symbols above; build5 direct `fire.py build` route links but is not
a standalone `--dump-full` compiler (link-mode companions), so it was used
only as a chain cross-check (also all-identical) and then discarded; build6
(the proper route, after both fixes) succeeds.

### Done-when test and verification here

- `test_gir_selfhost_worklist_part9_funcs32.py` landed (this part's Done-when
  test). Verified: with `SELFHOST_OUT` unset it fails naming the variable;
  with `SELFHOST_OUT=<build6 dir>` it fails because probe reports DIFFERENT
  for the downstream crash above — it will pass when that crash is fixed and
  the binary is rebuilt.
- Reference output unchanged: `fire.py --dump-full` on funcs/32 is
  byte-identical (`cmp`) before/after all edits in this commit, and
  `GMH_PARAM_CHAIN=digits:acc` still prints the reference line above.
- `python3 tools/suite.py stdlib` (with `MEMLIMIT_GB=8` after a transient
  RESOURCE cap at the default 4 GB ceiling, 550+/610 files, 0 failed, peak
  4.0 GB): `stdlib-syntax` PASS, exit 0, peak 1.9 GB; `stdlib-dylib` is
  registry-DISABLED (bugs/gate-stdlib-dylib.md is the switch) and was not run.
- Targeted tests under memslot --gb 8: `test_gir_selfhost_worklist_part9_part1`
  + `_part2` + `_part3_regression` + `_chain` = 27/27 OK;
  `test_selfhost_sig_types_declared.py` PASS; arity check for the corrected
  row verified against `inspect.signature(fire.jit_compile_and_execute)`
  (7 == 7).

### Exact next step (integrator / next round)

1. Fix the compiled binary's unknown-declaration crash (trivial program
   repro above; frames `compile_to_gimple -> gimple_codegen__run_pipeline ->
   mojo_raise`, `unknown_decl_check` family). File it as its own bug doc if
   it is not already covered by the part2-part1/part4 lanes.
2. Rebuild: `python3 tools/memslot.py --gb 30 --minutes 120 --label <label> --
   python3 tools/selfhost_probe.py build <dir>`, then
   `SELFHOST_OUT=<dir> python3 -m unittest
   test_gir_selfhost_worklist_part9_funcs32` must report `identical`, and
   `chain <dir> digits:acc` must stay all-identical.
3. Then delete this doc in that commit and run
   `python3 tools/dangling_doc_refs.py --ratchet`. The parent
   `test_gir_selfhost_worklist_part9.py` and parent doc stay until part 3's
   binary probe passes too (same downstream crash blocks it).

## PARKED (2026-12-13, owner directive): cold-resume state — read this first

Parked by owner directive 2026-12-13; accumulated work lands to master as-is
and this task resumes later from this writeup. Claim
`a20-gir-selfhost-worklist-part9-part2` (parent-registered, do not release or
renew from the resumed session without the parent). Worktree
`work/a20-gir-selfhost-worklist-part9-part2`,
branch `work/a20-gir-selfhost-worklist-part9-part2`.

### Commits on this branch (in order)

- `9cca6c7ca` — round 1: chain measured identical; `_SELFHOST_SIGS` 7-param
  fix (`gimple_codegen.py`, dup of master's `fd911352f` — dedupes at landing,
  leave it) + `test_gimple.py` arity subject; `fire.py` async-runtime link
  hoist in `build_executable`; Done-when test
  `test_gir_selfhost_worklist_part9_funcs32.py` landed; this doc's first
  Status (the section above). Verified there: stdlib-syntax PASS
  (MEMLIMIT_GB=8), part1/part2/part3-regression/chain 27/27, reference
  funcs/32 `.ci` byte-identical, ratchet clean.
- `776a762fc` — checkpoint: `unknown_decl_check.py` v2 fix (build8-verified,
  below) + `emit_exprs.py` `_fwg_children` scalar filter (**unverified** —
  no rebuild has run with it yet).
- (park commit) — this doc move to `bugs/xhard/` + this section, alone.

### What is proven (do not redo)

- **Chain identical.** `tools/selfhost_probe.py chain <dir> digits:acc` on a
  compiled binary built from this tree: all four steps equal reference
  (`['MojoList *']` / `['n']` / `'MojoList *'` / `'MojoList *'`);
  `flatten:acc`, `flatten:items`, `sum_to:acc` also identical. No chain
  step differs; landed part1+part3 already carry the typing.
- **Self-host build links** after the two round-1 enabler fixes
  (`selfhost_probe build`, absolute output path required — relative paths
  resolve inside the probe temp dir; peak ~15 GB, memslot --gb 30,
  --minutes 120 under load).
- **Unknown-declaration crash fixed (build8).** Ladder on build8 binary,
  2 runs each, deterministic: empty/literal/assign/`print(1)`/`print(x)`/
  `return a`/`return a + 1`/def+call/`y=x` after `x=1`/import/global/local/
  `return len`/for-loop all rc=0; truly missing name still rc=1 rejected.
  Loci were all in `unknown_decl_check.py` compiled lowering: set `|`
  unions → `mojo_or_word` on pointers; `f.name` on a tagged-box loop var →
  `mojo_box_int` garbage; list iteration → `mojo_list_get_str` on tuple
  elements; final-filter membership on an int64-word node. Fix v2 is
  committed in `776a762fc`; regenerated C has zero
  `mojo_or_word`/`mojo_in_dispatch_int` on this path; reference
  `test_unknown_decl_check.py` passes. (v1 `_as_str(f.name)` hoist alone
  was wrong and caused segfaults on import shapes — superseded by v2's
  per-type field-name cache mirroring `exprtypes._walk_ast_into`.)

### Next crash (the resume starting point)

`probe` on funcs/32 still reports DIFFERENT: build8 binary segfaults in
`mojo_is_tuple` (BACKTRACE signal=11, addr=0x2a) before emitting C. Full
backtrace captured: `_fwl_collect` (recursive, frames 1–6) ←
`_fw_annotated_locals` ← `_fw_census_local` ← `_fw_evidenced_operand` ←
`_fw_lit_divmod` ← `lower_binary_tail` ← `lower_binary` ←
`_lower_list_method` ← `_lower_method_call` ← `gen_stmt_ExprStmt` ←
`gen_func`. Minimal repros (all rc139, addr 0x2a, on build8):
`return n % 10`, `return n // 10`, `acc.append(n % 10)` — i.e. the fw
census walk recursing into raw int field values (line/col) where compiled
`isinstance(node,(list,tuple))` on an int64 word calls `mojo_is_tuple`
directly and dereferences the integer as a list pointer.
`776a762fc`'s `_fwg_children` scalar filter (`type() is int/str/float/bool`
skip, in `mojo/backend_gimple/emit_exprs.py`) is the candidate fix at that
locus; reference-side filter behaviour verified by snippet (BinOp children
= [IdentExpr, IntLiteral] only), **binary-side unverified — no rebuild has
run since**.

Candidate constructs if the segfault survives the filter (bisect funcs/32
by deletion on the binary): `flatten` + `isinstance(x, list)`, list
equality `digits(10, []) == digits(10, [])` in `main`, recursion
`digits(n // 10, acc)`, `shared = []` local forwarding.

### Exact resume steps

1. Rebuild: `python3 tools/memslot.py --gb 30 --minutes 120 --label
   a20-gir-selfhost-worklist-part9-part2 -- python3 tools/selfhost_probe.py
   build work/a20-gir-selfhost-worklist-part9-part2/build/selfhost-p9p2`
   (absolute path; ~35–90 min under load).
2. Ladder the divmod shapes (`n % 10`, `n // 10`, `acc.append(n % 10)`,
   funcs/32) — all must rc=0 deterministically (run key shapes twice).
   If still rc139 in `mojo_is_tuple`, bisect funcs/32 by construct above
   and fix at the new locus the same way (generated-C evidence first).
3. Acceptance: `chain digits:acc flatten:acc flatten:items sum_to:acc` all
   identical; `probe` on funcs/32 reports `identical`;
   `SELFHOST_OUT=<dir> python3 -m unittest
   test_gir_selfhost_worklist_part9_funcs32` passes; targeted
   part1/part2/part3-regression + `test_unknown_decl_check.py` +
   sig-types-declared pass; `python3 tools/suite.py stdlib` exit 0
   (MEMLIMIT_GB=8 if RESOURCE-capped, and say so).
4. On `identical`: delete this doc (from `bugs/xhard/`) in the same commit
   and run `python3 tools/dangling_doc_refs.py --ratchet` clean. Parent
   doc/test stay until part 3 also lands. If the segfault proves to need
   a programme beyond the round, land only the proven locus fix with
   ladder pins and append a dated Status here instead of forcing it.

## Status (2026-12-13, xhard-resume a20n84): scalar-filter hole closed at walker entries; binary proof still admission-blocked

Verdict: partial. Branch `work/a20n84-gir-selfhost-worklist-part9-pa`;
move commit `526e766ae`, fix commit `133ac4b3b`. The PARKED resume steps
1-2 were executed as far as admission allows: step 1's premise (the
`_fwg_children` filter) is verified present and correct for direct
fields, and the one hole it leaves is now closed in code; step 2's
rebuild did not run (admission facts below), so the segfault locus fix
remains binary-unverified and this doc is NOT deleted.

### Verified on current master before the fix

- `_fwg_children` scalar filter present (`emit_exprs.py`, `type() is
  int/str/float/bool` skip) and, with the later guarded-isinstance
  emission (`a935a3282`) and the now-total runtime `mojo_is_tuple`
  (registry/address guards in `fire_runtime.c`), three layers cover the
  direct-field path. Reference instrumentation of `_fwl_collect` over
  `n % 10`, `n // 10`, `acc.append(n % 10)` and funcs/32: no scalar
  entries, `BinaryOp` children are `[IdentExpr, IntLiteral]` only.
- Reference ladder: all three divmod shapes dump rc=0 (interpreter
  values 3 / 12 / `[3]`); funcs/32 dumps rc=0 and the reference
  `PARAM-CHAIN` lines match the PARKED record for `digits:acc`,
  `flatten:acc`, `flatten:items`, `sum_to:acc`.
- Hole found and measured: the filter stops scalar FIELDS, but the
  walkers also recurse over list/tuple ELEMENTS. A body containing
  `global g` reaches `_fwl_collect('g')` through `GlobalStmt.names`
  (list of str) at reference level; `FunctionDef` params are likewise
  `(name, type)` tuples. Those entries are no-ops at reference but land
  on the walkers' `isinstance(node, (list, tuple))` prologue compiled --
  the PARKED crash locus.

### Fix landed (`133ac4b3b`)

`_fwg_is_scalar` (`type(...) is int/str/float/bool/bytes`, deref-safe on
a raw word) in `mojo/backend_gimple/emit_exprs.py`, entry guards in
`_fwg_walk`, `_fwg_pattern_names`, `_fwl_collect`, `_fwl_cand_escape`
and `_fwl_list_qualified`'s `walk`; `_fwg_children` now uses the helper
(bytes added). Generated-C evidence for the mechanism: `type(x) is int`
on an untyped word lowers to the runtime `_mojo_type_name_word` arm,
which reads a struct tag before any box kind, so a real AST node never
answers a scalar name. New pin `test_fw_walker_scalar_entries.py`.

### Verification (this slice)

- `test_fw_walker_scalar_entries.py`: ok. part1 + part2 + part3 +
  part3_regression + chain: 29/29 OK. `test_unknown_decl_check.py`: ok.
  `test_selfhost_sig_types_declared.py`: PASS. Done-when funcs32 test
  with `SELFHOST_OUT` unset fails naming the variable (designed).
- Reference funcs/32 `.ci` byte-identical pre/post fix (`cmp`, same
  absolute-path spelling; a relative-spelling diff is `#line` only).
- `test_regress_int64_native_arith.py` dump-shape half replicated over
  all 92 cases: 0 failures. Its build+run half fails on a pre-existing
  broken stdlib-dylib initializer (`_colorize` / `__dataclass_fields__`;
  the argparse module is skipped in the dylib build) -- reproduced with
  a trivial compiled `print(1)`, unrelated to this change; the compiled
  `type()` probe run died the same way, so compiled-run evidence for
  the guard mechanism is the generated C above, not a run.
- `test_gimple_arms_extracted.py`: 6/8 both at the move commit
  (temp-worktree baseline) and post-fix -- pre-existing, untouched here.
- Doc ratchet: identical pre/post (one pre-existing `OPEN_WORK.md`
  citation from an earlier doc move, measured at the move-commit
  baseline) -- zero new citations from this slice.
- NOT RUN, admission: `suite.py stdlib` (one 8 GB job; dylib disabled)
  waited the full bounded 240 s attempt unadmitted ("6 ahead in line;
  system used 106.0 GB (cap 120.0)"). A gb30 self-host build was not
  attempted for the same reason: system used 113-117 GB during the
  slice (30 GB does not fit under the 120 GB cap), and the FIFO queue
  ahead held a 30 GB ticket waiting >4 h plus 24 GB x3 and 30 GB x2
  build/gate tickets. No sibling binary was used as proof.

### Exact next step (integrator)

1. `MEMLIMIT_GB=8 python3 tools/suite.py stdlib` exit 0 when admitted
   (the owed compiled-path check for `133ac4b3b`).
2. gb30 build (absolute out_dir): `python3 tools/memslot.py --gb 30
   --minutes 120 --label <label> -- python3 tools/selfhost_probe.py
   build <abs-dir>`; ladder the divmod shapes twice (must rc=0; a truly
   missing name still rc=1); `chain` on the four pairs identical;
   `probe` funcs/32 `identical`; Done-when `..._funcs32` passes.
3. On `identical`: delete this doc in that commit, ratchet clean;
   parent doc/test stay until part 3's binary probe passes too. If a
   segfault survives the guards, bisect funcs/32 by construct (PARKED
   list) at the new locus -- do not reopen chain steps 1-4.

## Status (2026-12-14, a20n409 ladder-part closure): divmod ladder identical on from-tree binary

- The part 9 part 2 part 1 ladder doc (divmod shapes plus unknown-declaration
  rejection on the self-hosted binary; walker-scalar guard `133ac4b3b`) is
  deleted in closing commit `17c44e500` (a20n409 lane). Evidence on this tree (base
  `3fe1221cb`; fleet green `3169f082c` an ancestor): reference ladder PASS;
  neighbours part1+part2 10/10 PASS; `tools/pydiff.py` on funcs/32 prints
  `1 programs: OK 1`. Sole from-tree build (`tools/memslot.py --gb 30
  --minutes 240 -- tools/selfhost_probe.py build <abs dir>`, no nested
  memcap, no sibling/CAS binary): exit 0, peak 18.0 GB.
  `SELFHOST_OUT=<dir> python3 -m unittest
  test_gir_selfhost_worklist_part9_part2_ladder` both halves PASS (exit 0);
  `chain <dir> digits:acc flatten:acc flatten:items sum_to:acc` shows every
  pair identical on all four steps (exit 0); `probe` on funcs/32 reports
  `identical (0 diff lines)`; `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`
  exits 0 (`stdlib-syntax` PASS, peak 4.5 GB; `stdlib-dylib` DISABLED by its
  own doc switch). No compiled-path code changed this round.
- The SPLIT line above is repaired (the ladder part removed: the divmod /
  unknown-declaration ladder crash class is the closed defect), and the
  part 2 doc's Depends citation is rewritten to name that defect in the
  same commit. This parent doc and the part 2 doc stay open until part 2's
  own Done-when is run by its lane; the ladder pin test stays.
