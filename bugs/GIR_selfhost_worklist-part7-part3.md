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

## Status (2026-12-12, third round): the value-side link is MEASURED at the reference level — the dict read-source record did not survive `x = d[k]` binding; fixed and pinned

Round output: a real partial fix — the 2026-12-11 entry's step-2 measurement ("measure
`out = _tbl[_a]`'s getter and the consumer's truthiness test"), done where it can be done
without the integrator's binary, plus the defect it measured, fixed. The closure
precondition is unchanged — no `identical` verdict exists for funcs/26, funcs/41 or
funcs/42 — so the three docs stay and nothing is deleted.

### Measured (reference-compiled vs CPython, this worktree, 2026-12-12)

- The getter half of the value-side hypothesis is confirmed: every recorded-domain dict
  read goes through `mojo_dict_subscript_boxed` (`_ls_dict` has NO bool arm, and
  `_join_dict_store` folds a bool store to `'int64_t'`, so a bool dict is "known" and
  still boxes), and `_dict_slot_boxed` answers a kind-1/3/4 slot (double, bool, None)
  with a BOX — `mojo_box_from_bool` / `mojo_box_none`, a non-zero address — while int and
  str slots answer the raw word (fire_runtime.c).
- The consumer half at the flag table's OWN reader shape (`out: bool = default` /
  `out = _tbl[_a]` / `return out`, `-> bool`) is SAFE in the reference lowering: the
  `_Bool` return slot converts through `mojo_truthy_word(out) != 0`, which recurses into
  the box payload (measured: the annotated function shape prints the CPython answer; the
  caller's `_has_vararg: bool` local is a clean `_Bool`). So the hypothesis is NOT
  confirmed at that exact site in the reference — whether the binary's own compiled
  resolution of `-> bool` differs is still the probe's to decide.
- The consumer half at the BINDING shape is broken, and it is the mechanism the
  value-side note describes: the read-source record (`_record_dict_read_src`, the
  (dict, key) pair the None-identity / `==`-double / `not` / truthiness consumers
  re-read through the tagged twin) was keyed by the subscript's TEMP and did not travel
  with `x = <read>`. Measured wrong: `x = booltbl["kwonly"]; if x:` printed truthy for
  a stored False (the box's address != 0), `not x` printed false, `x == 0` printed
  false, `n = d["n"]; if n is None:` printed falsy for a stored None, and the
  tuple-unpack binding (`a, b = d["f"], d["t"]`, via `_assign_target`) was the same
  gap. The direct shapes (`if d[k]:`, `if d[k] is None:`) were correct — the record sat
  on the temp, which IS the operand there — and the repr of the same read was always
  correct, because the SIBLING record (`_dict_slot_reads`) already propagated to the
  assigned name in `_gen_stmt_AssignStmt`; that is why the gap hid behind a correct
  `print(x)`.

### Landed (this branch, commit 3fd69c13e)

- `mojo/middle/stmts_shared.py`: `_note_dict_read_src(gen, name, val)` — ONE
  implementation of the propagate-or-clear rule for the read-source record, next to
  `_note_rtobj_binding`'s own propagate-or-clear. A binding that is NOT a recorded read
  CLEARS the record, so a stale one can never re-read an entry the name has moved off.
  Called from both statement-level binding sites: `_assign_target` (the unpack binding,
  next to its `_dsr` block) and `_gen_stmt_AssignStmt` (emit_stmts.py, next to its
  `_dsr` block, via the explicit stmts_shared import). The four consumers
  (`_lbt_boxed_none_compare`, the `==` double twin, the `not` arm, `_ensure_bool_cond`'s
  truthiness arm) now see the record on the bound name and the stored value's kind
  decides, not the box's address.
- Pin: `test_dict_read_source_propagation.py` — three programs (bool class with rebind /
  chain / True-read / direct guards, None class with a function-local-dict variant,
  tuple-unpack binding). Measured: fails on the pre-fix source naming the wrong answers
  (`subscript-bool: truthy`, `not-bool: false`, `eq-zero: false`, `chain: truthy`,
  `none-identity: no`, `local-bool: truthy`, `unpack-a: truthy`), passes after (peak
  0.2 GB under `tools/memslot.py --gb 8`). Not registered in `tools/suite.py`, like
  the other area pins.
- Verified: `test_dict_slot_read_regression.py` 7/7 (incl. the compiler's own
  fire_compiler.py lowering); the chain's own pin `test_gir_selfhost_worklist_part7_part3.py`
  all PASS; `tools/pydiff.py` on funcs/26, funcs/41, funcs/42, containers/18 and
  containers/36 → `5 programs: OK 5`; own-source lowering smoke (emit_stmts.py,
  stmts_shared.py, module_gen.py, emit_calls.py all lower to C, peak 1.0 GB);
  `python3 fire.py run test_kwargs_stmt.py` exit 0.

### Not claimed / still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry: build, then both
   probe tests; funcs/26, funcs/41 and funcs/42 each `identical`). This round's fix rides
   along in the same binary. It closes the value-side CLASS at the reference level;
   whether funcs/26's binary divergence had any value-side component beyond the key fix
   (a458335c9, landed) is the probe's to decide.
2. The binary's OWN compiled `_callee_has_vararg` resolution (the bootstrap's `-> bool`
   handling for the compiler's own source) — only the probe's binary answers it; the
   reference lowering is measured safe (the return conversion unboxes).
3. Binding shapes other than statement-level: for-loop targets, function parameters,
   augassign — different mechanisms (iteration values / callee-side words, not entry
   reads); no measurement pins one. `.get()` reads record nothing at all (measured
   correct: `mojo_dict_get_or_tagged` answers the miss and the hit by kind).
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three verdicts are
   `identical`.
## Status (2026-12-12, fourth round): item 3's shapes MEASURED — for-targets and augassign left BOTH records stale; the rebind fix landed

Round output: a real partial fix — item 3's measurement ("Binding shapes other than
statement-level: for-loop targets, function parameters, augassign ... no measurement
pins one"), done at the reference level where it can be done without the integrator's
binary, plus the defect it measured, fixed. The closure precondition is unchanged — no
`identical` verdict exists for funcs/26, funcs/41 or funcs/42 — so the three docs stay
and nothing is deleted.

### Measured (reference-compiled vs CPython, this worktree, 2026-12-12)

- **For-loop targets, every path**: a recorded name rebound by a for-loop target kept
  BOTH per-name records (`_dict_read_src` and its sibling `_dict_slot_reads`), and every
  consumer plus the repr answered off the OLD entry: `x = d["f"]; for x in [1, 2]: pass;
  if x:` printed falsy where CPython says truthy (x is 2); `print(x)` printed the entry
  instead of the element; `n = d["n"]; for n in [7]: ... if n is None:` printed yes
  where CPython says no; the same staleness broke `not`, `==` and the repr after the
  loop, on the generic, range, enumerate, zip and dict/`.values()` iterables alike.
- **Augassign**: `z = d["f"]; z += 1` — the `mojo_add_words` result is correct on the
  word (1), but the un-cleared record made every consumer plus the repr answer off the
  OLD entry: `if z:` printed falsy and `print(z)` printed False where CPython says 1.
  The in-place arms (list `+=`, set `|=`, a struct `__iOP__`) rebind nothing and keep
  the name's value.
- **Function parameters**: safe by construction — `_dict_read_src`, `_dict_slot_reads`,
  WordFacts and `_dyn_word_locals` are all reset per function (emit_infra.py's
  carry_value_info + the save/restore pair), so a caller's record cannot leak into a
  callee's same-named parameter (measured: a same-named parameter answers correctly for
  both a False and a True argument).
- **The empty-loop cases were correct only by coincidence**: `w = d["f"]; for w in [];
  if w:` printed falsy because the stale record re-read the entry the name still holds —
  and that coincidence is itself wrong when the dict is mutated between the read and
  the loop (the re-read answers the entry's CURRENT value, not the value the name took).
  A fix that merely cleared the records regresses these (the stale word is a BOX; the
  raw `!= 0` test reads its address as truthy), so the clear is paired with the marks
  the consumers need (below).

### Landed (this branch)

- **One implementation of the binding rule**: `_note_dict_read_src`
  (`mojo/middle/stmts_shared.py`) now propagates-or-clears BOTH per-name records — the
  read-source pair and the slot-read mapping — each table on its own membership test
  (they are recorded at slightly different subscript sites, so one read can be in one
  and not the other). The two inline `_dsr` propagate-or-clear blocks it subsumes
  (emit_stmts.py's AssignStmt site, `_assign_target`'s unpack site) are removed. The
  folded helper stores under `_as_str(name)` — the key the `_dict_slot_reads` consumers
  actually query (the two-stage `_dsr.get(<word>)` then `_dsr.get(_as_str(enode.name))`
  lookup in emit_infra/emit_resolve/emit_calls), where the inline blocks stored the raw
  name. Behaviour-preserving on the reference: the byte-identical corpus dump below.
- **`_note_dict_rebind(gen, name)`** — the rebind rule: a name whose value is not (yet)
  a lowered expression word (a for-loop target, bound to iteration elements the loop
  machinery reads inside the loop) cannot keep either record; both are CLEARED. A name
  that CARRIED a record also gets the marks its consumers need after the clear:
  `_word_mark_maybe_none` (the is-None/==None gate — the dyn marks are deliberately
  excluded from it, an erased pointer's NULL IS None while a container slot's None is
  the shared box, `_lbt_boxed_none_compare`'s NOTE) and `_dyn_word_locals` (the
  truthiness arm's "word of unknown kind" — the generic for path already gives its
  target this for word-kind element lists; the range/zip paths do not, and their raw
  `!= 0` read the stale box as truthy). `mojo_word_is_none` / `mojo_truthy_word` answer
  a plain element word correctly, so the marks are right for a loop that runs and one
  that does not.
- **Call sites**: `_gen_stmt_ForStmt`'s dispatcher — the one point before any path
  binds, after the single-name normalization, so every for path (range / enumerate /
  zip / zip_longest / generic / unrolled / regex) is covered and any record a path
  itself makes for element reads (made after this) stands; a starred leaf binds its
  name without the star. `_gen_stmt_AugAssignStmt`'s IdentExpr store chokepoint (after
  `_safe_coerce_emit`, with the final boxed value) — the in-place arms return before
  it and rebind nothing, so they keep their record.
- Pin: `test_dict_read_source_propagation.py` tests 4-6 — the for-target rebind
  (executed loop off the element, empty loop off the stale word, every consumer), the
  other for paths (empty range/enumerate/zip) plus the augassign rebind, and the
  augassign consumers (`not`, `==`, repr). Measured: fails on the pre-fix source with
  the measured wrong answers (`for-bool: falsy`, `for-repr: False`, `for-isnone: yes`,
  `aug-truthy: falsy`, `aug-repr: False`, `aug-not: true`, `aug-val: False`), passes
  after (peak 0.2 GB under `tools/memslot.py --gb 8`). Tests 1-3 (the landed
  statement-level fix) pass before and after. Not registered in `tools/suite.py`, like
  the other area pins.
- Reference identity (the behavior-preserving standard, `cmp`): the
  `compile_to_gimple_with_cpp` output is BYTE-IDENTICAL before vs after for 7 corpus
  programs (funcs/26, funcs/41, funcs/42, containers/05, containers/14, params/23,
  params/40) — the blast radius is exactly the record+rebind shape; every other
  program's C is unchanged.
- Verified: `test_dict_slot_read_regression.py` all pass;
  `test_gir_selfhost_worklist_part7_part3.py` all 6 PASS;
  `test_gir_selfhost_worklist_part7_part1.py` PASS; `tools/pydiff.py` on funcs/26,
  funcs/41, funcs/42 → `3 programs: OK 3`; `python3 fire.py run test_kwargs_stmt.py`
  exit 0.

### Filed (not fixed here — outside this doc's measured class)

- `bugs/CODEGEN_generic_iter_for_target_shadow.md` — the generic-iter (untyped-
  iterable) for-target path: the dispatch branches and the post-loop consumer resolve
  the target to DIFFERENT identifiers (`x` vs `_shadowN_x`, minted by
  `_declare_var(force=...)` re-typing; the consumer reads a raw `_shadow2_x != 0`), and
  the empty-iterable case prints a value where CPython raises NameError. Measured
  broken identically BEFORE this round's fix (this path's consumers never consult the
  record — G1 carries no record at all) — a pre-existing bug the item-3 measurement
  found, with the exact next step in the doc.

### Still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry: build, then
   both probe tests; funcs/26, funcs/41 and funcs/42 each `identical`). This round's
   fix rides along in the same binary.
2. The binary's OWN compiled resolution of the rebind shapes — same probe.
3. Binding shapes still unmeasured: ComptimeForStmt targets (bind via
   `_safe_coerce_emit` directly, emit_funcs.py:1168 — a record would go stale there
   too, no measurement pins it), with-statement aliases (`_with_bind_alias`) and
   except-handler targets. Item 3's three named shapes are now measured; the
   for-target and augassign ones are fixed, the parameter one is safe by construction.
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three verdicts are
   `identical`.

## Status (2026-12-13, fifth round): item 3's last three shapes MEASURED — comptime-for and with-alias rebinds fixed; the except bind is safe, its body-rebind truthiness filed

Round output: a real partial fix — the fourth round's item 3 ("Binding
shapes still unmeasured: ComptimeForStmt targets ..., with-statement
aliases ... and except-handler targets") measured at the reference level
and fixed where broken, plus two defects the measurement exposed in the
already-landed sites (the clear path's missing marks; a name-keyed record
unreachable under a renamed presented word). The closure precondition is
unchanged — no `identical` verdict exists for funcs/26, funcs/41 or
funcs/42 — so the three docs stay and nothing is deleted.

### Measured (reference-compiled vs CPython, this worktree, 2026-12-13)

- **Comptime-for targets, every arm**: executed `range` / `reversed(range)`
  / literal-list / tuple-unpack unrolls bound through `_safe_coerce_emit`
  with no record clear, so every consumer plus the repr re-read the OLD
  entry (`x = d["f"]; comptime for x in range(2): pass; if x:` printed
  falsy and `print(x)` False where CPython says truthy / 1; the tuple arm
  printed `False False` for `(3, 4)`). The empty arms were correct only
  by the stale-record coincidence.
- **With-aliases, every spelling**: `_with_bind_leaf` stored with no
  record note and the starred tree slot bypassed the leaf entirely, so
  `x = d["f"]; with C(7) as x:` answered falsy / False inside and after
  the block, the tuple target re-read both entries, the starred slot
  printed False for `[8, 9]`, and `n = d["n"]; with C(0) as n: if n is
  None:` printed yes.
- **Except-handler targets**: the BIND is safe — consuming the caught
  object answers off the exception (truthy, the message, not-None) even
  when the name carried a record before the try. A handler-BODY rebind
  from a dict read is broken only in truthiness (the forced `char *`
  type's cstr arm precedes the dict-src arm) — filed, not fixed here
  (below).
- **Rebind-to-0 `is None` (the round-3 sites)**: clearing a carried
  record at plain assignment, call-result and augassign left the
  `is None` consumer on its plain compare against the `0` None word, so
  `n = d["n"]; n = 0; if n is None:` (and the `zero()` / `c -= 1`
  spellings) printed yes. Round 4's augassign pin passed by luck (word
  1 ≠ 0); word 0 is the unmeasured case.
- **Renamed presented word**: a parameter named `int` is declared
  `_kw_int`, so `int = d["f"]; if int:` stored its record under `'int'`
  while word-keyed consumers presented `_kw_int` — truthy for a stored
  False (the repr, with its name second-stage lookup, was correct).
  Plain `new`/`delete` locals are not renamed and were already correct.

### Landed (this branch, commits f99ea25be and e0f689a76)

- **Comptime-for**: `_gen_stmt_ComptimeForStmt`'s entry clears both
  records per target name (`_note_dict_rebind`, star stripped) — the
  ForStmt dispatcher's twin, before any arm binds, so range / reversed /
  product / literal / resolved arms are covered and a zero-iteration
  arm keeps the marks its empty case needs.
- **With**: `_with_bind_leaf` takes the assignment stores'
  propagate-or-clear (`_note_dict_read_src`) after its store — the one
  leaf every with spelling funnels through — and `_with_bind_tree`'s
  starred branch takes `_note_dict_rebind` for the starred name before
  `_emit_starred_slot_list` binds its fresh remainder list.
- **Marks on clear** (`mojo/middle/stmts_shared.py`): a binding that
  clears a carried record without propagating a fresh read now marks the
  word unknown (MAYBE_NONE + dyn, `_mark_dict_word_unknown`), factored
  with `_dict_record_carried` and shared with `_note_dict_rebind` — one
  implementation of the carried-record test and the marks, used by both
  clearing paths. Fixes the assignment / call / augassign / with
  rebind-to-0 `is None` answers.
- **Presented-word keys** (`_dict_record_keys`): both records store and
  clear under the name AND the word a read presents (`_c_names` redirect),
  in both helpers. Idempotent without a redirect (the corpus dumps
  below are byte-identical); the `_kw_int` parameter case is the
  measured end-to-end win.
- Pin: tests 7-13 in `test_dict_read_source_propagation.py` (comptime
  range, comptime list/tuple/reversed, with name, with tuple+starred,
  rebind-to-0, the except-bind guard, the renamed-word parameter).
  Measured by reverse-applying the source patch: tests 7-11 and 13 FAIL
  pre-fix with the answers above; test 12 passes before and after (the
  guard). All 13 pass after (peak 0.2 GB under `tools/memslot.py --gb 8`).
- Reference identity: `compile_to_gimple_with_cpp` output BYTE-IDENTICAL
  before vs after for 7 corpus programs (funcs/26, funcs/41, funcs/42,
  containers/05, containers/18, params/23, params/40) — the blast radius
  is exactly the record+rebind shapes.
- Verified: `test_dict_slot_read_regression.py` 7/7 (incl. the compiler's
  own fire_compiler.py lowering); `test_gir_selfhost_worklist_part7_part3.py`
  all 6 PASS; own-source lowering smoke (stmts_shared.py, emit_stmts.py,
  emit_funcs.py all lower to C).

### Filed (not fixed here — measured in this round, separate mechanism)

- `bugs/CODEGEN_except_as_handler_body_rebind_truthiness.md` — a
  handler-body rebind of the except-as name from a dict read: truthiness
  answers off the forced exception `char *` type (the cstr arm precedes
  the dict-src arm in `_ensure_bool_cond`), while the repr and
  `is None` answer correctly. The record itself now travels (the
  presented-word key); the consumer ordering / forced-type retype is
  that doc's next step.

### Still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry:
   build, then both probe tests; funcs/26, funcs/41 and funcs/42 each
   `identical`). This round's fixes ride along in the same binary.
2. The binary's OWN compiled resolution of the rebind shapes — same probe.
3. Binding shapes still unmeasured: comprehension targets (bind via
   `_emit_slot_assign` / `_emit_starred_slot_list` in emit_infra's
   comprehension lowering — no dispatcher clear like the for loop's),
   match-statement capture binds, walrus binds, and rebinds UNDER an
   `_c_names` redirect (marks are keyed by name while consumers present
   the redirect temp — records now clear under both keys, marks do not).
   Item 3's three named shapes are now all measured: comptime-for and
   with-alias fixed, the except bind safe by construction (its
   body-rebind truthiness is the filed doc above).
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three
   verdicts are `identical`.
## Status (2026-12-13, sixth round): the walrus rebind MEASURED and fixed — `(y := <expr>)` was the one name binding that never called the propagate-or-clear rule

Round output: a real partial fix — item 3's "still unmeasured" list (walrus
binds named in the fifth round) measured at the reference level, the defect it
exposed fixed at its one site, and pinned. The closure precondition is unchanged —
no `identical` verdict exists for funcs/26, funcs/41 or funcs/42 — so the three
docs stay and nothing is deleted.

### Measured (reference-compiled vs CPython, this worktree, 2026-12-13)

- `y = d["f"]` (stored False) then `if (y := 1):` printed falsy (CPython: truthy);
  `print(y)` after it printed False (CPython: 1).
- `n = d["n"]` (stored None) then `if (n := 0) is None:` printed yes (CPython: no);
  `print(n)` printed None (CPython: 0).
- The walrus-to-0 truthiness spelling happened to be right only because the stale
  box is falsy-by-coincidence for that check — the same coincidence class as the
  empty-loop cases of round 4.

### Landed (this branch)

- `mojo/backend_gimple/emit_exprs.py` `_lower_WalrusExpr`: after the store, calls
  `_note_dict_read_src(gen, node.name, vv)` — the same propagate-or-clear rule the
  assignment, augassign and with-leaf stores already use (one implementation,
  imported from `mojo/middle/stmts_shared.py`, the import `emit_funcs.py` already
  makes). A walrus of a fresh read propagates the record; a walrus of anything else
  clears it and marks the word unknown.
- Pin: `test_dict_read_source_propagation.py` test 14 (`SRC_WALRUS` / `EXPECT_WALRUS`,
  expected answers = CPython). Measured by temporarily removing the call: test 14
  FAILS with `walrus-bool: falsy`, `walrus-repr: False`, `walrus-none: yes`,
  `walrus-none-repr: None`; with the call it PASSES (peak 0.2 GB under
  `tools/memslot.py --gb 8`).
- Verified: `test_dict_read_source_propagation.py` all 14 PASS;
  `test_gir_selfhost_worklist_part7_part3.py` PASS and `test_dict_slot_read_regression.py` 7/7 PASS this round (peak 0.2-0.4 GB under `tools/memslot.py --gb 8`).

### Still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry: build,
   then both probe tests; funcs/26, funcs/41 and funcs/42 each `identical`). The
   fixes of rounds 3-6 ride along in the same binary.
2. The binary's OWN compiled resolution of the rebind and walrus shapes — same probe.
3. Binding shapes still unmeasured: comprehension targets (bound via
   `_emit_slot_assign` / `_emit_starred_slot_list` in emit_infra's comprehension
   lowering — no dispatcher clear like the for loop's), match-statement capture
   binds, and rebinds UNDER an `_c_names` redirect where the marks are keyed by name
   while consumers present the redirect temp (records clear under both keys, marks
   do not). The walrus bind is now measured and fixed.
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three verdicts are
   `identical`.

## Status (2026-12-13, seventh round): the comprehension-target shape MEASURED — no dict-record leak; the divergence is a separate `is None` bug, filed

Round output: a planning/measurement result, no code change landed. The closure precondition
is unchanged (no `identical` verdict for funcs/26, funcs/41 or funcs/42), so the three docs stay.

### Measured (reference-compiled vs CPython, 2026-12-13)

- Probe: `x = d["f"]` (stored False) and `n = d["n"]` (stored None), then comprehensions whose
  targets shadow `x` and `n`: `[1 for x in [0, 5] if x]`, `[x for x in [0, 5]]`,
  `[1 for n in [0, 7] if n is None]`, followed by the outer `x`/`n` reads after the loop.
- Compiled output: `comp-truthy: [1]`, `comp-repr: [0, 5]`, `after-repr: False`,
  `comp-none: [1]` (CPython `[]`), `after-none: None`, `after-none-is: True`.
- The one wrong line is NOT a dict-record problem: the same `[1]` appears with no dict in the
  program at all. In the generated C the comprehension's `is None` is the plain word compare
  `_shadow == mojo_box_word(mojo_box_none())`, and the integer element `0` equals the None word
  `0`. Filed as `bugs/CODEGEN_is_none_integer_zero_word.md` (its own mechanism, its own fix).
- The comprehension shape with the outer name's record present and an element that is not 0
  (`[1 for n in [5, 7] if n is None]`) prints `[]` on the unchanged compiler: no stale record
  reaches the comprehension body in the measured shapes.

### Tried and backed out (not landed)

- A save/restore of the outer name's dict-read records around a comprehension target (clear on
  shadow, restore on exit, through `_save_binding`/`_restore_binding`). It was written against
  the `[1]` line, which the measurement above shows is the integer-zero bug, so the change had no
  measured effect. A regression case built on the `[5, 7]` shape passed BEFORE the change too,
  so it pinned nothing. Both were reverted and the case was removed; the tree carries no
  comprehension-record change.

### Still open

1. Item 3's remaining unmeasured shape: match-statement capture binds, and rebinds UNDER an
   `_c_names` redirect. Comprehension targets are now measured (no leak).
2. The closure: the probe (step 1 of the 2026-12-11 entry) and then the one-commit closure.
3. `bugs/CODEGEN_is_none_integer_zero_word.md` is the next real fix this chain depends on only
   insofar as the `_shadow == box_word(None)` shape appears in self-host code; it is not part of
   part 7's closure.

## Status (2026-12-13, eighth round): item 3's last two shapes MEASURED — match captures and redirect-rebind marks fixed; the keyword-named `with` store fixed; a comptime-subject match bug filed

Round output: a real partial fix — item 3's remaining unmeasured shapes ("match-statement
capture binds, and rebinds UNDER an `_c_names` redirect where the marks are keyed by name
while consumers present the redirect temp") measured at the reference level and fixed where
broken, plus the `with ... as <C keyword>` store the redirect shape exposed (it did not
compile at all). The closure precondition is unchanged — no `identical` verdict exists for
funcs/26, funcs/41 or funcs/42 — so the three docs stay and nothing is deleted.

### Measured (reference-compiled vs CPython, this worktree, 2026-12-13)

- **Match class-pattern positional captures**: `x = d["f"]; match o: case C(x): if x:`
  printed falsy, `print(x)` printed False and `x is None` printed no where CPython says
  truthy / 7 / no for the captured 7; `n = d["n"]; case C(n): if n is None:` printed yes
  for the captured 7. The capture store (`_safe_coerce_emit`) bound without touching either
  record, so every consumer plus the repr re-read the OLD entry.
- **Bare captures**: `match o: case y:` did not compile at all — the store went to a C name
  the function never declared (`'y' undeclared`). With the declaration fix alone,
  `match d["f"]: case y: if y:` printed truthy (the capture held the box whose address is
  non-zero), so the record propagation is load-bearing as well (measured by neutering only
  that site's `_note_dict_read_src` call).
- **Rebind marks under an `_c_names` redirect**: a parameter named `int` is presented as
  `_kw_int`, and the marks a clearing binding writes (`_word_mark_maybe_none`,
  `_dyn_word_locals`) were keyed by the source name only, while the consumers ask by the
  presented word. `def probes(int): int = d["n"]; if (int := 0) is None:` printed yes (the
  plain `0` vs `0` word compare; the walrus operand is not an IdentExpr, so the
  untyped-parameter arm does not cover it) and `int = d["f"]; for int in []: pass; if int:`
  printed truthy (the stale box's address read by the raw `!= 0`). The assignment-to-0 guard
  answered correctly (its operand IS the IdentExpr, covered by the untyped-parameter arm).
- **`with Ctx() as int:`** did not compile (`expected identifier or '(' before '='`): the
  with leaf stored through the source spelling, not the `_kw_int` C name.

### Landed (this branch)

- `mojo/middle/stmts_shared.py`: `_mark_dict_word_unknown` now marks EVERY word a read of
  the name presents (`_dict_record_keys`) — the same pair the records live under — instead
  of the source name alone; both callers pass the name. One implementation of the marks,
  shared by the propagate-or-clear and rebind paths, unchanged in every non-redirected case.
- `mojo/backend_gimple/emit_stmts.py` `_gen_stmt_MatchStmt`: the class pattern's positional
  capture store goes through `gen._cname(cname)` and takes `_note_dict_read_src`; the bare
  capture path declares an unbound capture name (`_declare_var`, the missing declaration),
  stores through `_cname`, and takes the same propagate-or-clear. The subject's own
  recorded read travels into the capture name, which is the propagation half the subject
  shape needs.
- `mojo/backend_gimple/emit_stmts.py` `_with_bind_leaf`: the store's lvalue is
  `gen._cname(name)` (a C-keyword target was declared `_kw_<name>` and written as its source
  spelling, which emitted invalid C).
- Pin: tests 15-18 in `test_dict_read_source_propagation.py` (match class-pattern capture,
  bare capture over a recorded subject, redirect marks with the assignment guard, keyword
  `with` alias). Measured by reverse-applying the source patch: 15 fails with
  `cap-truthy: falsy` / `cap-repr: False` / `cap-none: yes` / `cap-none-repr: None`,
  16 and 18 fail to compile, 17 fails with `redir-walrus: yes` / `redir-for: truthy`;
  tests 1-14 pass before and after. All 18 pass with the fix (peak 0.2 GB under
  `tools/memslot.py --gb 8`).
- Reference identity (the behavior-preserving standard, `cmp`): `compile_to_gimple_with_cpp`
  output is BYTE-IDENTICAL before vs after for 4 corpus programs (funcs/26, funcs/41,
  containers/05, params/23) — the blast radius is exactly the binding sites above.
- Verified: `test_dict_read_source_propagation.py` 18/18; `test_dict_slot_read_regression.py`
  all pass; `test_gir_selfhost_worklist_part7_part3.py` all 6 PASS;
  `test_match_class_pattern_positional.py` 4/4 (interpreter and compiled, the class-pattern
  path this round touched); `python3 fire.py run test_kwargs_stmt.py` exit 0.

### Filed (not fixed here — measured in this round, separate mechanism)

- The comptime-subject match bug (a bare capture DROPPED when the `match` subject is a plain
  local with a foldable literal: the compiled fast path resolved the subject through
  `gen._comptime_vals`, where `_gen_stmt_AssignStmt` caches runtime locals marked
  `_comptime_propagated`, and its fallback emitted the wildcard arm; the interpreter prints
  the capture, the compiled path printed `rest`) — found while probing this round's capture
  shape, and FIXED in the ninth round below (its doc deleted with the fix).

### Still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry: build, then both
   probe tests; funcs/26, funcs/41 and funcs/42 each `identical`). This round's fixes ride
   along in the same binary.
2. The binary's OWN compiled resolution of the rebind, match-capture and redirect shapes —
   same probe.
3. Binding shapes still unmeasured: none of the three named in item 3 remain — for-targets,
   augassign, parameters, comptime-for, with-alias, except-bind, walrus, comprehensions and
   match captures are all measured; the redirect mark gap found here is fixed. The only
   remaining capture-shape defect is the filed comptime-subject bug above (a dispatch bug,
   not a binding one).
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three verdicts are
   `identical`.

## Status (2026-12-13, ninth round): the filed comptime-subject match bug FIXED — the fast path proves its arm or declines; a literal-subject runtime bug unmasked and fixed

Round output: a real fix — the eighth round's only remaining capture-shape defect (the filed
comptime-subject bug, its doc deleted with this fix) fixed at its root, plus the runtime
lowering defect the fix unmasked. The closure precondition is unchanged — no `identical`
verdict exists for funcs/26, funcs/41 or funcs/42 — so the three docs stay and nothing is
deleted.

### Measured (reference-compiled vs the interpreter, this worktree, 2026-12-13)

- **Capture over ANY constant subject**: `case v:` in front of `case _:` printed `rest` for a
  constant-propagated local subject (`n = 7`), a literal subject (`match 7:`) and a true
  comptime subject (`comptime N = 7`) alike — broader than the filed doc's propagated-local
  framing: the fast path skipped whatever it could not classify and its no-match fallback
  emitted the wildcard arm.
- **Capture as a later or-alternative** (`case 1, other:` over 5): printed `rest`.
- **Bound-name value pattern** (`case limit:` over a parameter, subject `n = 7`): printed
  `rest` for both argument values — the pattern does not fold, so the case was skipped.
- **Undecidable guard on a proven pattern** (`match 7: case 7 if x > 0:`): printed `rest` for
  both guard values (the guard break fell into the same wildcard fallback).
- **Dotted patterns over a dtype subject**: `match DType.float32: case .float16:` first
  printed `f16` — dotted/member patterns matched permissively, first case wins.

### Landed (this branch)

- **`_match_stmt_const_arm`** (`mojo/backend_gimple/emit_stmts.py`, replacing the fast path
  inline in `_gen_stmt_MatchStmt`): a proof procedure. It resolves the subject against the
  comptime bindings MINUS `_comptime_propagated` (the BUG-2026-035 record — a propagated
  name's cached value is a runtime local's, and a non-constant rebind never deletes it, so
  neither subject nor pattern/guard folds may read it; the same conservative decline
  `_eval_const_int_fold` makes), walks the cases in order, and returns the matched case only
  when proven (earlier cases proven non-matching, this pattern proven matching with no
  binding to make, guard proven true), None only when every case is proven non-matching, and
  False — decline to the runtime lowering — for captures, class patterns, undecidable
  patterns/guards, refused kinds and dotted patterns over a non-dtype subject (whose refusal
  or struct resolution is the runtime lowering's, not a guess to silence). Value patterns are
  decided by the folder's own `subject == pattern` fold over the subject spelling, the arm
  that compares DType spellings by name, so `.float16` against `DType.float32` folds False
  where the raw markers merely differed and first-wins matched wrongly.
- **`_match_bound_names(gen)`**: the capture-vs-value bound set, one implementation shared by
  the fast path's capture test and the runtime classifier call (was built inline twice over).
- **Literal-subject materialization** (the defect declining unmasked):
  `match 7: case 7 if x > 0:` declined to the runtime lowering still printed `rest` for both
  guard values — `lower_expr` hands back literal TEXT (`7`) for a literal subject and the
  synthetic `IdentExpr` subject reference re-read it as an undeclared variable (`(int64_t)0
  /* ct param or undeclared: 7 */`, comparing 0 == 7). The lowered subject is now
  materialized into a temp when it is not a declared name (`gen._new_val`), once, as any
  multiply-read operand is; a declared temp/local subject keeps its name, so the dict
  read-source record the bare-capture arm propagates stays keyed by that word (test 16
  below).
- Pins: `test_match_comptime_fastpath.py` tests 1-8 (captures over propagated / literal /
  comptime subjects, or-alternative capture, bound-name pattern, undecidable guard, dtype
  identity, controls) — measured: tests 1-7 FAIL pre-fix with the answers above, test 8
  passes before and after; all 8 pass after. New `match_comptime_subject_capture` case in
  `test_runtime_diff.py` (interpreter vs JIT parity; not CPython-comparable — CPython
  rejects a capture before more patterns). `test_gimple_match_regression.py` (the in-tree
  record) now compiles to the interpreter's `cap 7` / `low 5` (was `rest` / `rest`).
- Reference identity (the behavior-preserving standard, `cmp`): generated C is
  BYTE-IDENTICAL before vs after for a fast-path-proven literal match and a runtime
  parameter-subject match; a propagated-local literal match's C differs intentionally (the
  fast path used to prune it to the proven arm off the propagated record; it now declines
  to the runtime chain — same printed answer, and the record it trusted could be stale
  after a non-constant rebind).
- Verified: `test_match_comptime_fastpath.py` 8/8; `test_runtime_diff.py --case
  match_comptime_subject_capture match_stmt` PASS/PASS;
  `test_match_class_pattern_positional.py` 4/4; `test_dict_read_source_propagation.py`
  18/18 (tests 15-16 are the match captures this round's materialization touches);
  `test_gir_selfhost_worklist_part7_part3.py` all 6 PASS. Edge probes measured after the
  fix: string/float/int literal-subject captures, single-evaluation call subject, stale
  propagated subject (`n = 7; n = m` answers off `m`), guard over a propagated name,
  bound comptime and bound runtime patterns, `DType.x` member patterns, empty match, and
  dotted-over-int refusing by name through the runtime lowering.

### Filed (not fixed here — measured in this round, separate mechanism)

- The bool-literal-subject repr bug — a captured bool-LITERAL subject
  prints `1`, not `True` (the capture is declared with the subject's lowered `int` type
  evidence; parameter/local bool subjects print correctly). Pre-existing (the lone-capture
  spelling printed `1` before this round too); the fast path merely masked literal subjects.
  FIXED in the tenth round below (its doc deleted with the fix).

### Still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry: build, then both
   probe tests; funcs/26, funcs/41 and funcs/42 each `identical`). This round's fixes ride
   along in the same binary.
2. The binary's OWN compiled resolution of the rebind, match-capture, redirect and
   comptime-match shapes — same probe.
3. Binding shapes: none remain unmeasured, and the last capture-shape dispatch defect (the
   comptime-subject bug) is fixed above. The bool-literal-subject repr is fixed in the
   tenth round below.
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three verdicts are
   `identical`.

## Status (2026-12-14, tenth round): the bool-literal-subject repr FIXED — captures take the bool-evidence record; the `_Bool` declaration tried first and backed out on the rebind measurement

Round output: a real fix — the ninth round's filed bool-literal-subject bug
(its doc deleted with this fix) fixed at its root, measured across every
subject shape. The closure precondition is unchanged — no `identical`
verdict exists for funcs/26, funcs/41 or funcs/42 — so the three docs stay
and nothing else is deleted.

### Measured (reference-compiled vs the interpreter, this worktree, 2026-12-14)

- **Broken pre-fix**: `match True:` / `match False:` captures printed
  `cap 1` / `cap 0`; `match bool(1):` printed `cap 1`; a rebound-bool
  subject (`b = 5; b = True; match b:`) printed `cap 1` where the direct
  `print(b)` said `True`. Guards on the capture and the list/dict/str
  reprs of it were wrong the same way.
- **Already correct pre-fix** (measured, now pinned as guards): int-literal
  and `int(True)` captures, bool local / annotated-parameter /
  unannotated-parameter subjects (`True` and `False`), compare / `not` /
  `any` / ternary / `and` subjects, bool-field member subjects, a
  `_Bool`-returning call subject, dict-subscript subjects (plain and
  annotated dicts, both values), and class-pattern captures of a bool
  field. An instrumented subject-site probe showed why: the broken shapes
  are exactly the bool-valued subjects whose LOWERED type is a plain int
  word (`int` for the literal and the `bool(x)` call, `int64_t` for the
  rebound local) -- the capture declared that type and no bool evidence
  survived on the name.
- **Tried first, backed out**: re-typing the subject to `_Bool` (the filed
  doc's suggested step) fixed the prints but truncated a later rebind --
  `match True: case v: v = 5; print(v)` printed `True`, where a plain
  `b = True; b = 5` prints `5` because the local-type pre-pass joins all
  of a plain local's bindings and declares it wide. A capture bypasses
  that pre-pass, so a narrow `_Bool` declaration is final. Reverted in
  favour of the record mechanism below, which is the one the assignment
  stores already use for exactly this evidence.

### Landed (this branch)

- **Capture stores record bool evidence** (`mojo/backend_gimple/emit_stmts.py`):
  the bare capture and the class-pattern positional capture both call
  `_record_bool_valued(gen, name, <subject/attribute node>)` after their
  store, next to the dict read-source propagation -- the same record the
  assignment, VarDecl and augassign stores take. The declaration keeps
  the lowered wide type, so a later int rebind of the capture clears the
  mark and keeps its value (test 13 below).
- **`_record_bool_valued` consults the shared predicate**: the helper's
  quick-type test cannot see a bool value in a plain int slot (the
  rebound local above: `_quick_type` answers `int64_t` while the name is
  in `_bool_valued`), so a binding from such a name lost the mark. The
  helper now also records when `is_python_bool_expr` -- the one predicate
  every repr consumer shares -- answers True for the value. One
  implementation, serving the capture stores and every assignment store.
- Pins: tests 9-14 in `test_match_comptime_fastpath.py` (bool-literal
  True/False captures, guards on the capture, `bool(x)` subject, the
  rebound-bool subject with its direct/copy guards, capture-then-rebind-
  to-int, and the already-correct controls). Measured by reverse-applying
  the source patch: tests 9-13 FAIL pre-fix with the answers above
  (test 12 on the capture line only), test 14 passes before and after;
  all 14 pass after.
- Reference identity (the behavior-preserving standard, `cmp`):
  `compile_to_gimple_with_cpp` output is BYTE-IDENTICAL before vs after
  for the fast-path controls, an int capture, a bool-local capture, a
  compare-subject capture, plain bool/int assignment prints, and corpus
  funcs/26, funcs/41, funcs/42; the bool-literal and `bool(x)` capture
  programs differ intentionally (the repr now formats the mark).
- Verified: `test_match_comptime_fastpath.py` 14/14;
  `test_dict_read_source_propagation.py` 18/18;
  `test_dict_slot_read_regression.py` 7/7;
  `test_gir_selfhost_worklist_part7_part3.py` all PASS;
  `test_match_class_pattern_positional.py` 4/4;
  `test_gimple_match_regression.py` compiled through the gimple runner
  still prints `cap 7` / `low 5`.

### Filed (not fixed here — measured in this round, separate mechanisms)

- `bugs/CODEGEN_global_bool_value_prints_int_in_function.md` — an
  own-module global bool prints as int when read inside a function
  (direct print, assignment copy and match capture alike; correct at
  module scope). The match-capture spelling is one more consumer of the
  same missing evidence.
- `bugs/CODEGEN_match_capture_rebind_truncates.md` — a capture variable
  is declared with the subject type only (captures bypass the local-type
  pre-pass join), so a rebind to a wider type truncates: int capture to
  a bigint wraps negative, to a string prints the truncated pointer,
  `_Bool` capture (bool-local subject) to an int prints `True`.

### Still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry:
   build, then both probe tests; funcs/26, funcs/41 and funcs/42 each
   `identical`). This round's fixes ride along in the same binary.
2. The binary's OWN compiled resolution of the rebind, match-capture,
   redirect, comptime-match and bool-capture shapes — same probe.
3. The two filed docs above (global bool evidence; capture declaration
   join). Neither is part of part 7's closure.
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three
   verdicts are `identical`.

## Status (2026-12-14, eleventh round): the funcs/26 ROOT CAUSE reproduced at the reference level and fixed — a dict read ESCAPING re-read the entry (and the box reached `-> bool` unmarked)

Round output: a real fix of the mechanism the 2026-12-11 entry's step 2 named
("measure `out = _tbl[_a]`'s getter and the consumer's truthiness test"),
done where it could be done without the integrator's binary, and it is the
divergence the funcs/26 probe measured. The closure precondition is
unchanged — no `identical` verdict exists for funcs/26, funcs/41 or funcs/42
— so the three docs stay and nothing is deleted.

### Measured (reference-compiled vs CPython, this worktree, 2026-12-14)

- **The reader shape is WRONG in the reference lowering**, contrary to the
  third round's "SAFE" reading of the same shape. A minimal program carrying
  `_callee_has_vararg`'s exact body
  (`out: bool = default` / `if _a in tbl: out = tbl[_a]` / `elif _b in tbl:
  out = tbl[_b]` / `return out`, `-> bool`) printed `True` for a stored
  `False` (CPython `False`). Measured variants, each WRONG: the plain
  assignment (`out: bool = True; out = tbl["k"]; return out`), a bool-typed
  call argument, a mutation between the read and the return (`x = d["k"];
  d["k"] = True; return x` answered True), and the elif with a key the taken
  branch never read (`if "a" in tbl: out = tbl["a"]` over `{"a": True}`
  answered False because the escape re-read `tbl["b"]`, a miss). The repr of
  the same read (`print(x)`) was already correct.
- **Generated C, pre-fix**: `out = _t2` (the box from
  `mojo_dict_subscript_boxed`), then at the return a SECOND read
  `_t3 = mojo_dict_slot_boxed(tbl, k)` and `_t4 = (_Bool)_t3; return _t4` —
  a box POINTER cast to `_Bool`, i.e. always 1. The re-read is
  `_box_escaping_dict_slot_read` (emit_calls.py), the escape consumer of the
  `_dict_slot_reads` sibling record, and it is left from the layout where the
  subscript handed back the raw slot; every producer of that record is a
  `..._boxed` accessor that already returns the kind-carrying word.
- **Why it is the funcs/26 divergence**: the self-hosted binary's
  `_callee_has_vararg` is generated by the reference from that source, so
  the binary's flag probe answered the box's address (True) where the
  reference (running as Python) answered the recorded `False` — exactly the
  two-argument `.ci` shape the 2026-12-11 entry recorded. The first round's
  key-view fix was necessary but not sufficient: the value never reached the
  `_Bool` return slot as a value.

### Landed (this branch)

- `mojo/backend_gimple/emit_calls.py` `_box_escaping_dict_slot_read`: the
  escape uses the word the read already produced instead of re-reading the
  entry, and records it a runtime-kind word (`_word_mark_dyn`). The re-read
  was unsound (branch/mutation/missing-key answers above), and the unmarked
  box made every `-> bool` conversion read the pointer. `mark_dyn`, not
  `mark_boxed`: measured, a BOX-kind word is what `_emit_call`'s
  plain-parameter pass unwraps, which turned a stored False into the integer
  0 for an untyped parameter. The existing guards in `_safe_coerce_emit`
  (word -> `_Bool`) and the return path (word -> float) already ask
  `_word_is_dyn`, so `_callee_has_vararg`'s return is now
  `mojo_truthy_word(out)` (verified in the generated C, byte-for-byte the
  fix's shape).
- Pin: test 19 in `test_dict_read_source_propagation.py`
  (`SRC_ESCAPE`/`EXPECT_ESCAPE`) — the conditional return over two keys, a
  missing key, a post-read mutation, a `-> float` return, a bool-typed call
  argument, and the already-correct repr/`is None` guards. Measured by
  reverse-applying the source patch: FAILS with the measured answers
  (`True`, then `False` for the missing key, `True` for the mutation and the
  bool argument); passes after (peak 0.2 GB under `tools/memslot.py --gb 8`).
- Verified: `test_dict_read_source_propagation.py` 19/19;
  `test_dict_slot_read_regression.py` 7/7; `test_gir_selfhost_worklist_part7_part3.py`
  all 6 PASS; `tools/pydiff.py tools/pydiff_corpus` 296 programs with the
  SAME verdict set before vs after the fix (293 OK; the one CRASH
  classes/13 and the two WRONG classes/25, min/str_split_max are
  pre-existing) — the blast radius changes the buggy shapes only;
  `tools/pydiff.py tools/pydiff_corpus/containers` 42/42 OK.

### Filed (not fixed here — measured in this round, separate mechanism)

- `bugs/CODEGEN_dict_read_none_arg_untyped_param_identity.md` — a dict read
  of `None` passed to an UNTYPED parameter answers `x is None` False inside
  the callee (`take_none(d["n"])`); a `None` literal and a local `None`
  reach the same parameter as the box and answer True. Pre-existing (the
  same program answers False before and after this round's fix), and the
  box is flattened by `mojo_box_int` on the way in (the None box's `bits`
  is 0 and the callee's plain-word `is None` path then says False). Not part
  of part 7's closure; its doc has the measured outputs and the next site.

### Still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry:
   build, then both probe tests; funcs/26, funcs/41 and funcs/42 each
   `identical`). This round is the first that removes the measured
   divergence mechanism itself rather than a site beside it; the probe is
   still the only proof, and it is the integrator's build.
2. The binary's OWN compiled resolution of the rebind, match-capture,
   redirect, comptime-match and bool-capture shapes — same probe.
3. The one filed doc above plus the tenth round's two
   (global bool evidence; capture declaration join). None is part of part
   7's closure.
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three
   verdicts are `identical`.

## Status (2026-12-14, twelfth round): the record's four remaining CONSUMER sites no longer re-read the entry — the mutation half of the eleventh round's principle, fixed and pinned

Round output: a real partial fix — the mutation re-read class at the four
consumer sites the eleventh round's escape fix did not cover, measured at the
reference level and fixed with the SAME principle ("use the word the read
already produced instead of re-reading the entry"). The closure precondition is
unchanged — no `identical` verdict exists for funcs/26, funcs/41 or funcs/42 —
so the three docs stay and nothing is deleted.

### Measured (reference-compiled vs CPython, this worktree, 2026-12-14)

- The consumers of `_dict_read_src` / `_dict_slot_reads` all RE-READ the dict
  entry through the recorded (dict, key) pair instead of using the word the
  read produced, so a mutation between the read and the consumption answered the
  entry's CURRENT value. Each measured WRONG:
  - truthiness (`_ensure_bool_cond`, and the `not` arm that delegates to it):
    `x = d["f"]; d["f"] = True; if x:` printed truthy for the stored False;
    `not x` printed false.
  - None-identity (`_lbt_boxed_none_compare`): `n = d["n"]; d["n"] = 5;
    if n is None:` printed no for the stored None; `repr(n)` printed 5.
  - `==`-double: `xb = d4["x"]; d4["x"] = 9.0; xb == 1.5` printed false for
    the stored 1.5 (and `xb == 9.0` printed true).
  - repr / stringify: `i = d5["i"]; d5["i"] = 99; repr(i)` / `str(i)` printed
    99 for the stored 3 (an int-domain read is not dyn-marked, so the repr kind
    arm did not fire and the slot re-read fallback did); `s = d["s"];
    d["s"] = "zz"; str(s)` / `f"{s}"` printed zz for the stored "ab".
- The no-mutation and direct-shape guards were correct before and after (the
  re-read agrees with the word when the entry is unchanged); the repr of a
  dyn-marked bound name was already correct (the kind arm fires before the
  re-read fallback), which is why the gap hid behind a correct `print(x)`.

### Landed (this branch)

- Every consumer now answers off the read's OWN word, which carries the value's
  kind (the boxed subscript accessor answers a kind-1/3/4 slot with its box and
  an int/str slot with its bare word): `_ensure_bool_cond`'s truthiness arm ->
  `mojo_truthy_word(val)`; `_lbt_boxed_none_compare`'s None-identity arm ->
  `mojo_word_is_none(_other)`; the `==`-double arm -> `mojo_box_eq(<word>,
  double box)`; `_stringify_value`'s slot arm -> `mojo_repr_boxed(ev)`; the
  repr fallback -> `mojo_repr_word(rav)`. The record is still the GATE that says
  the word is a `d[k]` read; only the re-read is gone. The now-dead
  `_tagged_dict_reread` helper (emit_calls.py) is deleted, and the
  `_record_dict_read_src` / `_note_dict_read_src` docstrings updated to the
  gate-and-word mechanism.
- Pin: test 20 in `test_dict_read_source_propagation.py` (`SRC_MUTATION` /
  `EXPECT_MUTATION`) — bool/None/str/mixed-double/int-domain reads each mutated
  after the read, every consumer, plus the no-mutation and direct-shape guards.
  Measured by reverse-applying the source patch: FAILS with the answers above;
  passes after (peak 0.2 GB under `tools/memslot.py --gb 8`). Not registered in
  `tools/suite.py`, like the other area pins.
- Verified: `test_dict_read_source_propagation.py` 20/20;
  `test_dict_slot_read_regression.py` all pass; `test_gir_selfhost_worklist_part7_part3.py`
  all 6 PASS; `test_match_comptime_fastpath.py` all pass;
  `test_match_class_pattern_positional.py` 4/4; `tools/pydiff.py` over the FULL
  corpus (containers 42, funcs 42, classes 41, flow 43, min 47, params 41,
  strings 40 = 296 programs) -> 293 OK, the one CRASH (classes/13) and the two
  WRONG (classes/25, min/str_split_max) confirmed PRE-EXISTING by reverse-
  applying the patch and re-running those three (identical failures) — the same
  verdict set the eleventh round recorded, so the blast radius changes the
  buggy shapes only.

### Filed (not fixed here — measured in this round, separate read-side mechanism)

- the module-level global dict-read truthiness gap (filed this round as
  CODEGEN_global_dict_read_truthiness_box_address; FIXED in the fourteenth
  round below and its doc deleted with the fix) — a MODULE-LEVEL
  global bound from a dict read (`xA = d["f"]` at toplevel) answers truthiness
  / `is None` off the box's address: the store propagates the record to the
  NAME, but a global read presents a fresh temp (`_root_globals.xA` -> `_t30`)
  and the word-keyed consumers query the temp only (no name second stage), so
  they miss and fall to a plain `!= 0`. The repr/stringify path's name
  second-stage finds the record, so `print(xA)` is correct and hides the gap.
  Distinct from the consumer re-read fixed above (there the record reached the
  consumer; here it never reaches the word-keyed consumer). Not part of part
  7's closure (the chain's funcs/26 shape is a function, not a module global).

### Still open

1. The compiled-path proof — the probe (step 1 of the 2026-12-11 entry: build,
   then both probe tests; funcs/26, funcs/41 and funcs/42 each `identical`).
   This round's fix rides along in the same binary.
2. The binary's OWN compiled resolution of the rebind, match-capture,
   redirect, comptime-match, bool-capture and mutation-consumer shapes — same
   probe.
3. The filed docs: the global dict-read truthiness gap above, the eleventh
   round's dict-read-None-arg identity, and the tenth round's two (global bool
   evidence; capture declaration join). None is part of part 7's closure.
4. The one-commit closure (step 3 of the 2026-12-11 entry) once all three
   verdicts are `identical`.

## Status (2026-12-14, thirteenth round): a planning round — the closure is blocked on the fleet-blocked self-host build; the deferred name-key lookup sites are fully censused and the reason they cannot be converted without the binary is recorded

Round output: a planning round. No code change landed and no regression test is
pinned, for a concrete reason: the only reference-level work left is the
deferred name-key `_as_str` sites, which this doc's second round explicitly
deferred to the probe ("no measurement pins one, and the probe decides if one
is needed"), and which cannot be measured without the integrator's binary. The
closure precondition is unchanged — no `identical` verdict exists for funcs/26,
funcs/41 or funcs/42 — so the three docs stay and nothing is deleted.

### State established this round

- **The tree is healthy.** `test_dict_read_source_propagation.py` 20/20 and
  `test_gir_selfhost_worklist_part7_part3.py` all PASS (peak 0.3 GB each under
  `tools/memslot.py --gb 8`). The 27 commits of rounds 1-12 are intact.
- **The closure is blocked upstream of this doc.** The probe needs a
  self-hosted binary built from the merged tree, and the current master's own
  copy of this doc records the from-tree gb30 build as fleet-broken (124
  distinct gcc error sites, dominated by the cross-module-helper
  implicit-declaration / int-conversion family). That is the fleet-blocker's
  lane, not this doc's. Until that build is green no verdict can be recorded,
  and this doc's own blocking rule ("if either is still open, stop and report
  instead of deleting a doc whose work is not finished") keeps the three docs
  in place.

### Census — the deferred name-key sites (all still on the imported `_as_str`
### or a raw key; none measured)

The one-view str invariant (rounds 1-2; 254d330b8; c7f6f7b64) requires
name-keyed dict builds/probes in `emit_calls.py` to go through the same-module
`_ggc_as_str`: its `-> str` resolves, so the key is stored and probed in the
str domain (`mojo_dict_contains`). The imported `fire_compiler._as_str`'s
`-> str` does NOT resolve at these call sites, so its key quick-types as
int64_t and the probe falls to the runtime-discriminating
`mojo_dict_contains_kw` twin. The unconverted sites:

- `_pdefs_for` (emit_calls.py:14112-14113): probes `gen._func_param_defaults`
  by `_as_str(k1)`/`_as_str(k2)` — the EXACT sibling of round 1's
  measured-fixed `_callee_has_vararg` (same name-key probe shape, only the key
  conversion differs), and the source of `_dflt_by_name` for all three
  default-binding callers. The first candidate once a verdict can decide — but
  see the hazard below: its table is keyed by the MANGLED C symbol, which the
  current `_as_str`/`mojo_dict_contains_kw` path resolves and a str-view probe
  keyed by the plain fname might not, so converting it blind could BREAK a
  working lookup.
- `_callee_slot_layout` (14772): builds the C-slot-aligned names by
  `_as_str(_p[0])`; feeds `_names` to the two fillers below.
- `_fill_named_slots_before_kwargs` (14803-14806 the `_pn_tbl` fallback probe;
  14813 the `_dflt_by_name` build; 14818 the `_pn` lookup; 14836 the `_taken`
  probe) — the site the second round named and deferred.
- `_bind_spread_vararg_call` (14988 build; 14998, 15070 the `slot_names`
  lookups; reads at 15013-15014, 15034, 15042, 15047-15048, 15074).
- `_bind_closure_kwargs` (11592, raw `_dpn` build) with `_closure_param_names`.
- Broader call-binding `_pn = _as_str(...)`, same key-conversion shape but
  outside the default-binding machinery: `_bind_call_with_dict_splat` (1103),
  `_lower_out_param_call` (5947), `_direct_call_binding_message` (16444).

### Why these cannot be converted without the binary (the domain hazard)

A parameter name reaching these sites can be a bare `char *`, a registry
string, or a **boxed int64_t** — the self-hosted backend erases a bare
list-of-tuples element to a boxed int64_t (`_closure_param_names`'s own
docstring: "a boxed name would miss every dict lookup"). `_ggc_as_str`'s
`-> str` treats the word as a `char *`; if the word is actually a box, that
reads the box's ADDRESS, not the name. Which representation each site carries
is a runtime fact only the compiled binary exhibits — the reference
(CPython-identity `_as_str`/`_ggc_as_str` over real `str`) is blind to it.
Round 1's fix transferred to `_callee_has_vararg` because a callee's name is a
direct AST attribute; whether the same transfer holds for these PARAMETER-name
sites, where the box erasure applies, is exactly the unmeasured part.
Converting on a guess risks reading a box address as a name — a NEW divergence,
not a fix — and no reference test can catch it, because the reference is blind
to the domain. That is why round 2 deferred these to the probe, and why this
round does not convert them either.

One hypothesis to carry into the probe: if `_fill_named_slots_before_kwargs`'s
`_names[_i]` is boxed while `kwarg_dict`'s keys are real names (built by
`_lower_named_call`'s `_ggc_as_str`, line 17048), then `_pn in kwarg_dict`
(14819) misses TODAY and the named-slot fill silently falls back to defaults —
a divergence independent of the `_dflt_by_name` build. funcs/41's shape (fixed
params with an omitted argument) is where to look.

### The chain's own corpus may not exercise these sites

funcs/26's `describe(**kwargs)` callee is kwargs-only — there is no named slot
before `**kwargs` for `_fill_named_slots_before_kwargs` to bind — and funcs/26's
measured divergence was the `_has_vararg` flag (fixed round 1) plus the escape
re-read (fixed round 11); funcs/41's was the padding loop (fixed round 2). So
the deferred sites may not be needed for the closure at all. The probe decides;
this census is the starting point if a verdict still DIFFERs.

### The closure path (unchanged; the integrator's)

1. The fleet blocker first (master's doc: the 124-site implicit-declaration
   build failure) — that lane, not this doc's.
2. Once a from-tree gb30 build is green: build once (no nested memcap), then
   require `identical` from
   `SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7.py`
   (funcs/26 AND funcs/41) and
   `SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7_part2.py`
   (funcs/42).
3. If all three read `identical`, close in ONE commit: `git rm` the three docs,
   remove `bugs/hard/README.md`'s two rows, rewrite every remaining citation
   (`grep -rn "GIR_selfhost_worklist-part7" --include=*.py --include=*.md .`)
   to name the bug (keyword-name erasure on the self-hosted compiled path) or
   delete it, run `python3 tools/dangling_doc_refs.py --ratchet`, keep the four
   test files and the two corpus programs, and name the three verdicts in the
   commit message.
4. If a verdict still DIFFERs, the census above is the next measurement (start
   at `_pdefs_for` and the kwarg_dict hypothesis), and/or the value-side read.

### Still open

1. The compiled-path proof — the probe (integrator, after the fleet blocker).
2. The deferred name-key sites — the probe decides; the census and hazard
   analysis above are the starting point. Do not convert them on a guess.
3. The filed docs (rounds 10-12: global dict-read truthiness, dict-read-None-arg
   identity, global bool evidence, capture declaration join) — none is part of
   part 7's closure.
4. The one-commit closure once all three verdicts are `identical`.

## Status (2026-12-14, fourteenth round): the module-level global dict-read gap is fixed — the read temp carries the record, and a later const rebind no longer seeds the name module-wide

Round output: a full fix of the twelfth round's filed module-level global
dict-read truthiness bug (its doc is deleted in this commit), plus the
second mechanism its rebind guards exposed. The part7-part3 closure itself
is unchanged: still blocked on the integrator's self-hosted probe (no
`identical` verdict exists), so the three chain docs stay.

### What landed

1. **The record reaches the read temp** (`mojo/backend_gimple/emit_exprs.py`,
   `_lie_global_window`): a bare global read mints a fresh temp
   (`_root_globals.xA` -> `_tN`), and the word-keyed consumers
   (`_ensure_bool_cond`'s truthiness arm, `_lbt_boxed_none_compare`, the
   `==`-double arm) query the record by that temp only. The arm now copies
   the name's `_dict_read_src` / `_dict_slot_reads` records — looked up
   under every key `_dict_record_keys` presents — and its maybe-none / dyn
   marks onto the temp, the same hop `_dict_val_types` / `_tuple_slot_types`
   / `_elem_types` already make there. The arm only runs when
   `bare_global_read_plan` says the global wins, so a same-named LOCAL is
   untouched. The clear-path marks matter separately: a global rebound to
   0 carries MAYBE_NONE + dyn on its NAME (`_mark_dict_word_unknown`), and
   without the hop the read temp's `is None` fell to a plain word compare
   against 0 (`nA = 0` after a None read answered yes).
2. **The toplevel comptime seeding no longer seeds a rebound name**
   (`mojo/backend_gimple/module_gen.py`, the `_comptime_vals` seeding loop
   in `gen_module`): the loop `setdefault`ed the first constant assign to a
   name and ignored every other bind, while
   `_flatten_resolved_conditionals` folds a toplevel `if NAME:` by name
   alone, position-insensitively. So `xA = d["f"]` ... `xA = 7` seeded
   xA=7 module-wide and folded the EARLIER `if xA:` to its true arm —
   measured 2026-12-14: the falsy branch's string was not even emitted,
   and the same fold fired for any non-constant RHS (`xA = getf()` ...
   `xA = 7`). The loop now tracks what it seeded and drops any name a
   later toplevel bind rebinds (a second constant assign, a non-constant
   assign, an augmented / multi / unpack assign). Seeding stays inline and
   in source order, so alias chains (`B = A` after `A = <const>`) still
   fold; a name whose entry predates the loop (an imported comptime) keeps
   the old setdefault behaviour. This second mechanism is independent of
   dict reads — it folded any non-constant-bound global later rebound to a
   constant — but the dict-read rebind guards are what measured it.

### Evidence

- New pin test 21 in `test_dict_read_source_propagation.py` (module-level
  `xA = d["f"]` / `nA = d["n"]` shapes: truthiness, `not`, `== 0`, `is None`
  as a branch and as a printed value, the chain `yA = xA`, a post-binding
  mutation, the double read, an f-string str slot, a same-named local
  shadow, plain-int and 0 rebinds, direct-shape guards). Pre-fix measured
  wrong answers: `xA: truthy`, `not-xA: false`, `xA-eq0: false`,
  `nA-is: no`, `nA-is-print: False`, `rebound0-nA-is: yes` (CPython:
  falsy / true / true / yes / True / no). Post-fix: 21/21 PASS.
- Reference identity: generated C byte-identical before/after on the
  unaffected shapes (a plain global read in a function, a singly-bound
  flag folded by the flatten, an alias chain) — `cmp` clean on all three.
- Neighbours: `test_dict_slot_read_regression.py` all pass;
  `test_gir_selfhost_worklist_part7_part3.py` all PASS;
  `test_match_comptime_fastpath.py` all pass;
  `test_codegen_plugin_hook_comptime_if_not_folded.py` PASS (all under
  `tools/memslot.py --gb 8`, peaks <= 0.4 GB).

### Filed (not fixed here — measured this round, distinct ordering mechanism)

- The function-read global dict-read truthiness bug — a
  FUNCTION reading the toplevel global still answers off the box's address
  (`fn-xA: truthy` for the stored False, `fn-nA: no` for the stored None;
  the in-function repr is correct). Functions are lowered before
  `_toplevel`, so no store-time record exists in their scope; the fix
  shape is a `_box_global_names`-style pre-scan seed. (FIXED in the
  fifteenth round below; its doc deleted with the fix.)

### Still open

1. The compiled-path proof — the probe (integrator, after the fleet blocker).
2. The deferred name-key sites (round 13's census) — the probe decides.
3. The filed docs: the new function-read global dict-read doc above, the
   eleventh round's dict-read-None-arg identity, and the tenth round's two
   (global bool evidence; capture declaration join). None is part of
   part 7's closure.
4. The one-commit closure once all three verdicts are `identical`.

## Status (2026-12-14, fifteenth round): the FUNCTION-read module-level global dict-read gap is fixed — a pre-scan seed carries the records to the read temp, and the doc's clear-on-function-store rule was MEASURED and dropped

Round output: a real partial fix — the fourteenth round's filed
function-read global dict-read truthiness bug
(`CODEGEN_global_dict_read_in_function_truthiness_none`, deleted with this
fix) fixed at its root, plus the measurement the doc's "measure before
landing" instruction required for the clear-on-function-store rule. The
part7-part3 closure itself is unchanged: still blocked on the integrator's
self-hosted probe (no `identical` verdict exists), so the three chain docs
stay.

### What landed

1. **Pre-scan seeding** (`mojo/backend_gimple/module_gen.py`,
   `_gmp_seed_global_dict_read_records`, called from `gen_module_impl`
   next to `_gmp_seed_box_global_names`). Functions are lowered before
   `_toplevel`, so at function-lowering time the toplevel store
   `xA = d["f"]` (which propagates `_dict_read_src` / `_dict_slot_reads` to
   the NAME via `_note_dict_read_src`) has not run in emission order, and
   `FuncState` swaps the records to an empty per-function table -- so a
   FUNCTION reading the global got nothing and answered truthiness / `not` /
   `== 0` / `is None` / the `-> bool` return off the box's ADDRESS (the
   in-function repr was correct, hiding the gap behind the print path's own
   `mojo_cstr_or_int_str` kind dispatch). The scan walks the module's own
   toplevel statements (generic descent -- the exhaustiveness lesson of
   `_fwg_walk`), LAST-BIND-WINS in source order: a name whose last toplevel
   bind is a dict-shaped subscript read (`name = d[k]`) seeds a persistent
   gate record keyed by `(module, name)`. `_lie_global_window`
   (emit_exprs.py) consults that seed ONLY when the per-scope lookup misses,
   copying the gate onto the read temp -- exactly the facts the module-level
   read temp carries (test 21's fix). Keyed by module so a cross-module
   homonym cannot consult another module's seed; the marks are NOT seeded
   (the module-level temp for this shape carries none either --
   `_note_dict_read_src` propagates the records but not the value word's
   marks on a PROPAGATING bind, and the clear-path marks belong to rebind
   shapes the seed excludes -- and every mark-only consumer arm fires the
   record gate first with the identical runtime call, so the gate is the
   whole seed).

2. **The clear-on-function-store rule was MEASURED and DROPPED.** The filed
   doc's design also cleared the seed on an assignment-store to the name
   inside any function body ("the value at call time is then not the
   toplevel read's word"). The doc's own instruction -- "Measure before
   landing: whether the seed needs the clear-on-function-store rule in
   practice ... the scan must not guess on that shape" -- decided it: the
   rule is NOT needed, and is harmful. Every consumer the gate routes
   answers off the WORD through a TOTAL runtime kind function
   (`mojo_truthy_word` / `mojo_word_is_none` / `mojo_box_eq` /
   `mojo_word_eq` / `mojo_repr_word` / `mojo_repr_boxed` -- the last handles
   registered list/set/dict, boxes, heap strings, bytes, struct pointers via
   `_mojo_try_struct_repr`, and plain words), so the gate is correct for
   whatever word the field holds at call time: the toplevel read's box, a
   toplevel rebind, or a function rebind. Measured across 16 shapes
   (reader-before-writer, int-rebind-then-is-None, container/string/bool/
   None/function-value/struct/bigint/dict/float rebinds, the `==`-double and
   `==`-int arms over a rebound word): WITH the clear, the
   getter-before-setter shape (`r()` before `w()` where `w` rebinds the
   global) and the rebind-to-0-is-None shape answered the PRE-FIX wrong word
   -- the clear is call-order-blind, so a reader running before any setter
   still lost the seed; WITHOUT it all 16 match CPython. The print path
   routes through `mojo_cstr_or_int_str` and never consults the record, so a
   seed cannot affect `print` either way. The toplevel last-bind-wins clear
   STAYS (the doc's mandated seeding rule): it decides which names are
   seeded, and a toplevel rebind to a non-read is the name's settled value,
   not a read's word. (A bare in-function assignment to a toplevel global
   name was measured to WRITE the field -- `def w(): xA = 99` printed 99
   where CPython's local stayed 5, the BUG-2026-018 routing -- while
   for/with/comprehension TARGETS bind a function-local; neither drives a
   clear any more, because the gate is total.)

### Evidence

- New pin test 22 in `test_dict_read_source_propagation.py` (the
  function-read shapes: truthiness, `not`, `== 0`, `is None`, the `-> bool`
  return, the untyped-arg escape; guards: the toplevel-rebind, the
  function-assign getter-before-setter and setter-after, the direct shapes).
  Pre-fix measured wrong answers (seed scan disabled, reference-compiled vs
  CPython): `fn-xA: truthy`, `fn-not-xA: false`, `fn-xA-eq0: false`,
  `fn-nA-is: no`, `ret: True`, `setter-before: no` (CPython: falsy / true /
  true / yes / False / yes). Post-fix: 22/22 PASS (peak 0.3 GB under
  `tools/memslot.py --gb 8`).
- The filed function-read global dict-read doc is deleted with this commit
  (fully fixed, its named pin passing); its citation in the fourteenth
  round's entry above is rewritten to name the bug.
- Reference identity (`cmp`): generated C BYTE-IDENTICAL before vs after for
  funcs/26 and containers/18 (no toplevel dict-read global read in a
  function -- the seed table is empty, the fallback is a no-op); the shaped
  pin program DIFFERS (the fix adds the gate). The blast radius is exactly
  the shaped program.
- `tools/pydiff.py`: funcs/26, funcs/41, funcs/42 -> `3 programs: OK 3`;
  `tools/pydiff_corpus/containers` -> `42 programs: OK 42`.
- Neighbours: `test_dict_slot_read_regression.py` all pass (incl. the
  compiler's own fire_compiler.py lowering);
  `test_gir_selfhost_worklist_part7_part3.py` all 6 PASS.

### Still open

1. The compiled-path proof -- the probe (integrator, after the fleet
   blocker). This round's fix rides along in the same binary.
2. The deferred name-key sites (round 13's census) -- the probe decides.
3. The filed docs still open: the eleventh round's dict-read-None-arg
   identity, and the tenth round's two (global bool evidence; capture
   declaration join). None is part of part 7's closure. (The fourteenth
   round's function-read global dict-read doc is FIXED and DELETED here.)
4. The one-commit closure once all three verdicts are `identical`.
