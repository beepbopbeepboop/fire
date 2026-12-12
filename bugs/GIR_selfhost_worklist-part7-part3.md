# GIR self-host worklist part 7 part 3: close part 7 once both probe verdicts are `identical`

Split from `bugs/hard/GIR_selfhost_worklist-part7.md` (hard). Parts 1 and 2 put part 7's two landed
fixes under the self-hosted probe: part 1 the by-name padding half of `_gen_stmt_ExprStmt`
(`tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py`), part 2 the
`print(..., file=sys.stderr)` arm of `_gen_print`
(`tools/pydiff_corpus/funcs/42_print_file_stderr.py`). This part is the bookkeeping that closes the
chain; no generator code is left to change once their verdicts are in.

## Goal

Delete part 7 and its two parts in one commit once funcs/26, funcs/41 and funcs/42 each probe
`identical` against the built self-hosted binary, and leave no dangling citation behind.

## Acceptance

- The three probe verdicts are `identical` and are named in the closing commit message (the
  commands are parts 1 and 2's Done-when lines; do not re-run them without the integrator's binary).
- `bugs/hard/GIR_selfhost_worklist-part7.md`, `bugs/GIR_selfhost_worklist-part7-part1.md` and
  `bugs/hard/GIR_selfhost_worklist-part7-part2.md` are `git rm`'d in that same commit — a fully fixed
  bug's doc is deleted, per `CLAUDE.md` `## Bug docs`, not left with a Status history.
- `bugs/hard/README.md`'s row `` | `GIR_selfhost_worklist-part7.md` | see doc | workers | `` is
  removed, and every other citation of the three paths (`grep -rn
  "GIR_selfhost_worklist-part7" --include=*.py --include=*.md .`) is rewritten to name the bug
  (keyword-name erasure on the self-hosted compiled path) or deleted.
- `test_gir_selfhost_worklist_part7.py` and `test_gir_selfhost_worklist_part7_part2.py` STAY in the
  tree as the pins, with their docstrings keeping the provenance the deleted docs carried (they are
  not registered in `tools/suite.py`, like the other self-host probe tests); likewise the two corpus
  programs and their `tools/pydiff_ok.txt` lines.

## Done when

`python3 tools/dangling_doc_refs.py --ratchet` exits 0 after the deletions (file
`tools/dangling_doc_refs.py`, command as given; it is the `doc-refs` gate job). This part is blocked
until parts 1 and 2 have each recorded `identical`; if either is still open, stop and report that
instead of deleting a doc whose work is not finished.

## Notes

- Do not delete the two test files or the corpus programs to make the ratchet quiet: they are the
  only observables of the two fixes, and deleting them would put the defects back to unobserved.
- `bugs/hard/GIR_selfhost_worklist.md`'s SPLIT line keeps naming part 7 — do not edit that parent
  worklist here; its own closure is a separate doc.

## Status (2026-12-11): chain cannot close yet — funcs/26 measured DIFFERENT; root-cause fix landed

The closing precondition is not met: neither part 1 nor part 2 has recorded `identical`, and the
most recent available self-hosted measurement says funcs/26 is still DIFFERENT. Per this doc's own
blocking rule the three docs stay, and the Goal's assumption ("no generator code is left to change
once their verdicts are in") is falsified by measurement: one generator site still diverges.

### Measured 2026-12-11 (this worktree, reading the build artifacts under /tmp/gcdev)

- `mojoc75` (built 2026-12-11 22:18 from a tree carrying BOTH landed fixes — 254d330b8 and
  c7f6f7b64 are ancestors of the build's tree, verified with `git merge-base --is-ancestor`)
  still prints `DIFF funcs/26_kwargs_sorted_items.py` (`/tmp/gcdev/prog/resall53.txt`, the
  228 SAME / 64 DIFF / 1 crash run recorded in `bugs/hard/GIR_selfhost_worklist.md`).
  `params/30` and `params/31` are SAME in the same run. The harness (`cmp_one.sh`) compares the
  binary's `--dump-full` `.ci` against the reference's — the same verdict class as
  `tools/selfhost_probe.py probe`.
- The `.ci` diff pins the diverging branch exactly. The binary's `_gimple_main` passes every
  literal-keyword `describe(...)` call TWO arguments to the one-parameter
  `describe_d353a7 (MojoDict *)` — an extra leading `(MojoDict *)mojo_list_new()` ahead of the
  packed dict (invalid C: gcc "too many arguments to function"). The reference passes the packed
  dict alone. The spread-path calls (`describe(**extra)`, `describe(**extra, o=[])` →
  `mojo_dict_copy` + `mojo_dict_update`) match on BOTH sides, and they never consult the flag.
  Two arguments is exactly `_pack_kwargs_slot_call`'s `_has_vararg` arm (emit_calls.py:15199-15200,
  `_fixed_pairs + [('MojoList *', _lst)] + _trailing_pairs + [_packed_dict_pair]`); one argument
  is its else arm (15210-15212). So the binary read `_has_vararg=True` for a
  `def describe(**kwargs)`-only callee where the reference reads the recorded `False`.
  (At expression level the same arm's list pair survives `_emit_call`'s arity coercion and the
  packed dict dies — `keys_of(q=1, p=2)` passes the list alone; same root cause.)
- The flag's only reader in this path is `_callee_has_vararg` (emit_calls.py:268, called from
  the packing site 15103 with `default=True`). A membership miss falls back to `True`, which is
  CORRECT for genuine `*args, **kwargs` callees — so params/30's SAME does not exonerate the read
  — and exactly funcs/26's divergence for kwargs-only callees.
- The flag's table is populated at module_gen.py:16957-16964 (`_func_kwargs_has_vararg[s.name] =
  _seen_star`, `False` for `**kwargs`-only, beside the `_func_kwargs_slot` store one line up —
  the slot store demonstrably hit in the binary, since packing ran).
- Residual value-side hypothesis, NOT exonerated by measurement: a recorded `False` reading back
  truthy. Evidence against: bools are raw 0/1 int64_t words here (`mojo_dict_set_bool` stores
  `v ? 1 : 0`, fire_runtime.c:11052; `_lower_BoolLiteral` per its comment), and `mojo_truthy_word`
  recurses into box payloads (fire_runtime.c), so a faithful read of a stored False is falsy.
  Evidence for: unmeasured — the lowering of `out = _tbl[_a]`'s getter and of the consumer's
  truthiness test in the binary is the one link nobody has measured. If the fix below does not
  clear funcs/26 on the next probe, THIS is the next site to measure, and the discriminator to
  run is the one params/30's history gives: the old nested-`.get()` shape "lost the stored True"
  on this very table.

### Landed (this branch, commit a458335c9)

- Root-cause fix: `_callee_has_vararg`'s two key conversions (`_a`, `_b`) now go through the
  SAME-MODULE `_ggc_as_str` instead of the imported `_as_str` — the one-view invariant 254d330b8
  (the `kwarg_dict` build) and c7f6f7b64 (the padding-loop lookup) landed for their sites, applied
  to the site the funcs/26 measurement pins. `_ggc_as_str`'s own docstring records the hazard for
  exactly this file: the imported `_as_str`'s `-> str` does not resolve at a module-level call
  site, the key quick-types as int64_t, and the `in` probe leaves the str domain for the
  runtime-discriminating `mojo_dict_contains_kw` twin (f5a30290e measured both domains: `-> str`
  key → `mojo_dict_contains`, int64_t key → `mojo_dict_contains_kw`).
- Reference identity (the behavior-preserving standard, `cmp`): `fire.py --dump-full` on funcs/26
  is BYTE-IDENTICAL before vs after the fix, and `tools/pydiff.py` prints `1 programs: OK 1` for
  funcs/26, funcs/41 and funcs/42 (each under `tools/memslot.py --gb 8`, peaks 0.2-0.3 GB).
- Pin: `test_gir_selfhost_worklist_part7_part3.py` — fails on the pre-fix source (keys are
  `_as_str(...)`, it names the line) and passes now; also pins funcs/26 registration and the
  CPython match. Not registered in `tools/suite.py`, like the other chain tests. It STAYS as a pin
  when the chain closes.
- `test_kwargs_stmt.py` still runs (exit 0); part1's test still passes; part7's and part2's probe
  halves still FAIL with SELFHOST_OUT unset, as designed.
- Same-shape observation, NOT changed (different site, no measurement, not this chain's closure):
  `emit_methods.py:10891` still reads the same table through nested `.get(mangled, .get(name,
  True))` — the exact shape `_callee_has_vararg`'s docstring warns about. For a later pass with
  the probe in hand.

### Still open (the closure needs the integrator's binary; the commands are parts 1 and 2's Done-when lines)

1. `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>` (~15
   min, ~10 GB), then
   `SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7.py`
   (funcs/26 AND funcs/41 must both read `identical`) and
   `SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7_part2.py`
   (funcs/42 `identical`).
2. If funcs/26 is STILL DIFFERENT with the same two-argument shape after this fix, the mechanism
   is the value-side read above — measure `out = _tbl[_a]`'s getter and the consumer truthiness
   test in the rebuilt binary, then normalize the read; the key fix stays either way (it is the
   enforced invariant).
3. When all three verdicts are `identical`, close in ONE commit: `git rm` the three docs, remove
   `bugs/hard/README.md`'s two rows (part7 and part7-part2), rewrite every remaining citation
   (`grep -rn "GIR_selfhost_worklist-part7" --include=*.py --include=*.md .`) to name the bug
   (keyword-name erasure on the self-hosted compiled path) or delete it, run
   `python3 tools/dangling_doc_refs.py --ratchet` (green at this writing, 2026-12-11), keep the
   four test files (`..._part7.py`, `..._part7_part1.py`, `..._part7_part2.py`,
   `..._part7_part3.py`) and the two corpus programs, and name the three verdicts in the commit
   message.

## Status (2026-12-12): the same-shape `emit_methods` reader now reuses the helper; chain still needs the probe

Round output: a real partial fix (the "Same-shape observation" above), not a re-verification.
The closure precondition is unchanged — no `identical` verdict exists for funcs/26, funcs/41 or
funcs/42, and the self-host build is the integrator's — so the three docs stay and nothing is
deleted.

### Landed (this branch, commit a83f1f43d)

- `_repack_method_call_spread_args` (`mojo/backend_gimple/emit_methods.py`, was line 10891) no
  longer reads `_func_kwargs_has_vararg` through the nested
  `.get(mangled, .get(f"{struct_name}_{method}", True))` shape — the exact shape
  `_callee_has_vararg`'s docstring documents as losing a stored `True` in the compiled compiler
  (params/30). It now goes through `ggc._callee_has_vararg(gen, mangled,
  f"{struct_name}_{method}", True)`: one implementation of the table lookup, primary/secondary
  order and the `True` default unchanged. `ggc` was already module-level imported in
  `emit_methods.py` and already used for `-> bool` helpers of the same kind
  (`ggc._call_has_double_star_spread`), so no new import edge.
- Pin extended (`test_gir_selfhost_worklist_part7_part3.py`): structural guard on
  `emit_methods.py` (no `.get` on `_func_kwargs_has_vararg` left in the function;
  `has_vararg` assigned from `ggc._callee_has_vararg(gen, mangled, ..., True)`) plus a
  stub-`gen` behaviour check driving the real `_repack_method_call_spread_args` over all six
  table combinations (primary True/False, secondary-only True/False, neither → default,
  primary-wins). Measured: fails before the fix (names `emit_methods.py:10891`), passes after
  (all four checks, peak 0.3 GB under `tools/memslot.py --gb 8`).
- `python3 fire.py run test_kwargs_stmt.py` still exits 0. Reference pydiff for funcs/26 is in
  the pin test and still `1 programs: OK 1`.
- NOT claimed: byte-identical `--dump-full` of `myinterpreter.py` (the one small-program-
  externally unreachable caller of this site — the repack only fires for the hardcoded
  `MojoFunction___call__` slot). A baseline dump attempt under `--gb 8` was RESOURCE-killed at
  8.1 GB after ~11 min, i.e. no verdict; the stub equivalence over every table combination is
  the semantics proof for this change, and the integrator's probe is the compiled-path proof.

### Still open (unchanged from the 2026-12-11 entry)

1. Build the self-hosted binary and run both probe tests (commands in step 1 above); funcs/26,
   funcs/41 and funcs/42 must each read `identical`. This round's `emit_methods` change rides
   along in the same binary — if funcs/26 (or a `BoundMethod.__call__`-shaped case) is STILL
   DIFFERENT with a vararg-list shape, the value-side hypothesis in step 2 above is next.
2. The value-side read measurement, only if the probe still differs.
3. The one-commit closure (step 3 above) once all three verdicts are `identical`.

## Status (2026-12-12, second round): both padding loops' default-by-name lookup now uses the str view

Round output: a real partial fix (part 1's explicitly deferred "same shape" note), not a
re-verification. The closure precondition is unchanged — no `identical` verdict exists for
funcs/26, funcs/41 or funcs/42, and the self-host build is the integrator's — so the three docs
stay and nothing is deleted.

### Landed (this branch)

- The omitted-argument arm of both padding loops now builds AND looks up its
  default-by-parameter-name dict in the same-module `str` view its sibling `_kwn_here`
  lookup already used: `_lnc_pad_args` (`emit_calls.py`) builds `_dflt_by_pos` with
  `_ggc_as_str(pn)` (was the raw tuple-unpacked name) and looks up with
  `_ggc_as_str(_slot_names_p[_pos])` (was the imported `_as_str`);
  `_gen_stmt_ExprStmt` (`emit_stmts.py`) builds `_dflt_by_pos_s` with
  `ggc._ggc_as_str(_dp[0])` and looks up with `ggc._ggc_as_str(_slot_names_s[_pos])`
  (both were `_as_str`). This is the site part 1's Status left "for the next pass": on the
  self-hosted path the lookup could miss in the int-word domain, so an omitted
  `show(1)` (funcs/41's omitted shape) would pad `0` instead of `b=10, c=100`.
- Pin extended (`test_gir_selfhost_worklist_part7_part3.py`): structural guard requiring
  build and lookup of `_dflt_by_pos`/`_dflt_by_pos_s` to use the str view in BOTH loops.
  Measured: fails before the fix (names `emit_calls.py:15723`, the raw build key), passes
  after (both loops PASS).
- Reference identity (the behavior-preserving standard, `cmp`): `fire.py --dump-full` is
  BYTE-IDENTICAL before vs after for `funcs/41_kwargs_statement_fixed_param.py`
  (statement twin) and for a value-level omitted-default program exercising
  `_lnc_pad_args` (before-dump taken with the source patch reverse-applied, then
  re-applied cleanly).
- `test_gir_selfhost_worklist_part7_part1.py` still passes; `python3 fire.py run
  test_kwargs_stmt.py` exits 0; funcs/42 reference pydiff still `1 programs: OK 1`.
  NOT claimed: compiled-path proof — the guard is structural, like its sibling pins; the
  probe is the proof. No other `_as_str` site was touched (e.g.
  `_fill_named_slots_before_kwargs`'s `_dflt_by_name`): no measurement pins one, and the
  probe decides if one is needed.

### Still open (unchanged from the 2026-12-12 entry above)

1. Build the self-hosted binary and run both probe tests (commands in step 1 of the
   2026-12-11 entry); funcs/26, funcs/41 and funcs/42 must each read `identical`. This
   round's default-lookup change rides along in the same binary — if funcs/41 is STILL
   DIFFERENT on an omitted-argument line, the remaining `_as_str` default sites named
   above are next.
2. The value-side read measurement, only if the probe still differs on funcs/26.
3. The one-commit closure (step 3 of the 2026-12-11 entry) once all three verdicts are
   `identical`.
