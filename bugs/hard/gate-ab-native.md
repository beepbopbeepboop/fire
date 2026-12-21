SPLIT: gate-ab-native-part1

# Gate: `ab-native` is red because the native compiler's output differs from the reference's

**Job:** `ab-native`. Filed 2026-11-25 by the full gate at `ec1c68c09` (165 passed, 5 failed; the other three were fixed the same day).
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green.

The self-hosted `mojoc` now builds, starts and writes valid text (`selfhost` and `mojoc` pass), but its `.ci` is not the
reference's, so this job fails: see the fresh-operand free census (commit history, 2026-12-08) for the measured divergences, the
debugging method (`tools/selfhost_probe.py`, `lldb` with ASLR on) and the next step. This job was green on 2026-10-25, when the
bootstrap chain last passed; the changes since that touch what the compiled compiler does are the presence bits (11-01), the IR
(11-13..11-21), stage 5c tagged parameters (11-20..) and the solver (11-24).

Not disabled on purpose: the gate should keep saying it is red. Reproduce: `python3 tools/suite.py ab-native`.

## Done when

`python3 tools/suite.py ab-native` is green on master (the job's own `mojoc`
dependency builds first). Regression pins:
`python3 test_default_literal_param_ctype_erased.py` (2026-12-08) and
`python3 test_erased_param_annotation_gates.py` (2026-12-09).

## Status 2026-12-08 — partial fix: default-literal parameter evidence now fires on the compiled path

`mojo/middle/funcs_shared.py::_default_literal_param_ctype` gated all four
default-literal evidence branches (`''` -> `char *`, `b''` -> `MojoBytes *`,
`0.5` -> `double`, container literal -> the container type) on
`ptype is None`. An absent annotation is the word 0 in the compiled compiler
(`fire_compiler._ann_absent`), so no branch ever fired there and an
unannotated `prefix=''` parameter was declared `int64_t` where the reference
declares `char *` — at both the definition (`_param_ctype`, whose own gates
already use `_ann_absent`) and the prototype. The same `pt is None` gates in
`module_gen`'s forward-declaration loop are converted too. All six sites now
test `_ann_absent(...)`, the conversion `_param_ctype` already carries.

Landed with `test_default_literal_param_ctype_erased.py` (red before:
erased-absent `0` returned `int64_t`; green after) and `test_gimple.py`
483 passed / 0 failed, both under `tools/memslot.py --gb 8`. Reference-path
output is unchanged (`_ann_absent(None)` is true, exactly as `None is None`
was; the pinned reference signature stays `char * greet... (char * prefix)`).

Still open: the job itself. Proving `ab-native` green needs a built `mojoc`
(self-host probe / suite run), which this round did not build; the remaining
divergences are the parent doc's memory-reclamation wall and any further
erased-annotation sites of the same class. Integrator: run
`python3 tools/suite.py ab-native` (and the self-host probe) and keep this
doc until the job is green on master.

## Status 2026-12-09 — the rest of the parameter-annotation class is converted (34 sites)

The 2026-12-08 entry converted the default-literal evidence sites. This round
converts the rest of the documented class: every remaining gate that reads a
PARAMETER annotation slot (`params[i][1]`, or a value assigned from it) with
`is None` / `is not None`, in the compiler's own source. Each is the same
one-line conversion the tree already carries at 24+ sites —
`_ann_absent(slot)` — which answers for the reference's `None` AND for the
compiled compiler's erased word 0 (and for the NULL 'p' box reading of the
same slot), so it is behaviour-preserving under every reading of the
`is None` lowering (emit_exprs' `_lbt_boxed_none_compare` NOTE: kind-read for
marked words, word-compare for dyn words).

- `mojo/middle/funcs_shared.py` (3): `_signature_ctypes`' method-qualified
  inference lookup, `_param_ctype`'s annotated/unannotated conflict split,
  `_selfhost_gen_self_param_ctype`'s annotated-param guard.
- `mojo/middle/infra_infer.py` (6): `_infer_param_types`' usage-inference
  loop, `param_none_test_names`, `param_kind_test_names`, `param_boxed_names`,
  `_returned_param_containers`, `_rebound_param_containers`.
- `mojo/backend_gimple/emit_loops.py` (4): the lambda var_types seeding and
  the lambda definition's param declaration (inferred + call-site arms).
- `mojo/backend_gimple/module_gen.py` (16): the struct-method prototype loop,
  Pass 3b / Pass 23e / method-seed param loops, `_unann_names`, the
  ctor-literal propagation gate, the inner-closure annotated-param collector,
  the two `_gmp_scalar_params_from_observations`-shaped presence tables
  (the WRITER side of the tables commit `49149ef16` made presence-tested —
  it fixed the reader side (`.get(p) is None` -> `in`) and left the fill
  gates reading the raw slot), `_ann_to_str`, the aug-rebinding widening
  gate, the `_rref` method-seed lookup, the unannotated-name collector, the
  `_annotated_params` builder, and `_fl_forwardable`.
- `mojo/backend_gimple/emit_funcs.py` (2): the struct-method param seed and
  the method-definition param loop.
- `mojo/middle/closures.py` (2): the inner-closure param seed and the
  closure-scan param loop.
- `mojo/backend_gimple/emit_exprs.py` (1): the generic/AnyType param probe's
  "unannotated/unresolved -> conservative" gate.

Measured, not assumed: `test_erased_param_annotation_gates.py` calls each of
the 8 directly-testable functions twice — once with `None`, once with the
erased `0` — and every erased case was RED before this commit (`{}` /
`set()` / `['int64_t']` / `None` where the reference answers
`{'s': 'char *'}` / `{'v'}` / `{'x'}` / `{'selected'}` /
`{'x': 'MojoList *'}` / `{'live': 'MojoSet *'}` / `['char *']` /
`'GimpleGen *'`), GREEN after. The remaining sites sit inside the big
lowering passes and carry the identical conversion; their reference-path
no-regression is `test_gimple.py` (483 passed / 0 failed, under
`tools/memslot.py --gb 8`), plus the two existing pins
(`test_foreign_callable_table_step2_regression.py`,
`test_default_literal_param_ctype_erased.py`) which still pass.

Checked and deliberately NOT converted (each verified, none missed):
- already defended by their own arms: `emit_funcs.py:2228` (`or not ptype`),
  `:4608` (`or not isinstance(ptype, str)`), the module_gen
  `isinstance(_ann, str)` scanners, `module_shared.py:1701`
  (`isinstance(_ann_sf, str)`), `coro.py:523` (`_ann_kind`'s isinstance
  chain — the erased word falls to the same `return None`),
  `infra_infer.py:2408` (already `_ann is None or _ann_absent(_ann)`).
- measured no-op: `emit_exprs.py:6538` — `_fwg_walk`'s descent on a 0
  annotation returns nothing (`_fwg_children` answers `()` for a
  non-dataclass), so the walk adds no candidate the reference would not.
- not annotation slots: `emit_infra.py:6265` (dict-cache miss sentinel),
  the `_ipt_fn` / `_mipt` / `_pts` / `_rec_pts` / `_sole_pts` / `_apts` /
  `def_pts` / `_self_ptr_ct` / `_ann_ct` / `_adopted_ret` result tests
  (ctype strings and recorded lists), `emit_calls.py:13592` (the DEFAULTS
  table, not annotations).
- different value class, no measured erasure evidence: the `VarDecl.type_ann`
  guards (emit_stmts' own comments defend them), the struct-field /
  base-constraint annotations (`elaborate.py`, `reflect.py`), and the 18
  `return_type is None` / `is not None` sites — a missing return annotation
  is a dataclass field, not a tuple slot, and several sites already defend
  with `not rt`. Measuring that class needs an instrumented `mojoc` build.
- recorded deliberate fixes kept as-is: the three `coro.py` gates
  (`pann is not None` short-circuit at `:3391`/`:4512` with its measured
  comment, `pann is None or pann == ''` at `:6635`) — their authors measured
  how the compiled path reads those exact words in those exact gates.
- GPU / C++ companion backends (`offload.py`, `emit_metal.py`,
  `emit_nvidia.py`, `cpp_async.py`, `cpp_core.py`): not on the ab-native
  corpus path (the corpus `.ci` is GIMPLE-backend output).

Still open: the job itself. Proving `ab-native` green needs a built `mojoc`
(self-host probe / suite run), which this round did not build. If the job is
still red after this landing, the residual divergence is beyond the
erased-parameter-annotation class — re-measure with `tools/selfhost_probe.py`
against the corpus and continue from the parent doc; the `return_type`
class above is the next candidate to measure. Integrator: run
`python3 tools/suite.py ab-native` (and the self-host probe) and keep this
doc until the job is green on master.

## Status 2026-12-09 (round 3) — the frozen-sig parameter reads are converted (2 sites)

The 2026-12-09 entry above claimed the parameter-annotation class was complete, but a re-grep
for `params[i][1] is not None` after it found two sites in
`mojo/backend_gimple/emit_funcs.py::_sgfs_param_ct` (the frozen-sig pass's per-parameter type)
still gated the raw annotation slot with `is not None`: the caller's `_pt = _mparams[_i][1]`
and the delegate target's `_tgt_fn.params[_pos][1]`. On the compiled path an absent annotation
is the erased word 0, which `is not None` reads as annotated, so `_sgfs_resolve_ann(gen, 0)`
answered `int64_t` where the reference falls through to the parameter's default-value evidence
(`sentinel=''` is `char *`). Both gates now use `_ann_absent(...)`.

Pinned by `test_erased_param_annotation_gates.py::test_sgfs_param_ct_erased_annotation_takes_the_default_evidence`
(red before: `'int64_t'` vs the reference's `'char *'`; green after). `test_gimple.py` 483 passed /
0 failed under `tools/memslot.py --gb 8`; both pins pass.

Still open, unchanged: the job itself. `python3 tools/suite.py ab-native` needs a built `mojoc`
and was not run by this round (light-worker scope). The doc stays until that job is green on master.

## Status 2026-12-13 — planning round (branch work/a20n41-gate-ab-native): all four parts landed; closure is the native gate run this lane must not do

Measurement (ancestry, verified with `git merge-base --is-ancestor` against
HEAD `833796e00`): every fix this doc spawned is on master — part 1
`09b57a09a` (struct-field `_ann_absent`, `reflect._struct_layout_sig`), part 2
`3989ffa5e`/`ed59bb734` (base-constraint `_ann_absent`,
`elaborate._base_type_name`), part 3 `4601c82f5` (blank inferred-param entry
treated as absent, `funcs_shared._inferred_param_entry`), part 4
`b9bbf666a`/`dc43c221e` (return-annotation `_ann_absent`), plus the two
pre-split conversions `90b1769a3` (34 parameter-annotation sites) and
`ee82c486a` (frozen-sig reads). The four `bugs/gate-ab-native-part*.md` docs
are deleted; this parent doc is the only one left, and the SPLIT header above
now says so. This round landed no code.

Spot checks run this round (each under `tools/memslot.py --gb 8`, all exit 0):
`test_default_literal_param_ctype_erased.py` PASS,
`test_erased_param_annotation_gates.py` PASS,
`test_signature_ctypes_blank_evidence.py` OK (part 3's pin). No compiler
source was touched, so no stdlib recompile is owed.

Registry measurement: the `ab-native` registration at `tools/suite.py:3221`
carries neither `disabled=` nor `expect=`; `--list` shows it enabled,
`mem=program` (55 GB, measured peak 20.5 GB), EXCLUSIVE, `deps=['mojoc']`, in
the `gate` and `native` buckets. The DISABLED narrative at
`tools/suite.py:3182`–`3228` and in its `memwhy` ("the job is disabled …
reserves 0") is stale — it predates the marker's removal when the
`CODEGEN_ab_native_fails` doc was deleted (2026-11-13). The closing round
should rewrite that comment/memwhy to match the enabled registration and
refresh the measured peak.

Why this doc is not deleted here: the Done-when criterion is
`python3 tools/suite.py ab-native` green on master. That job builds `./mojoc`
first (its `mojoc` dep) and then runs `test_ab_native.py`'s python-vs-native
byte-for-byte comparison over the A/B corpus. A fresh worktree has no `mojoc`
binary, and building/running it is native gate work — explicitly out of scope
for this lane (no gate runs; disposition on ancestry + spot checks only).
Ancestry and the three pins above prove the erased-annotation fixes are
landed and still firing on the reference path; they cannot prove the compiled
compiler's `.ci` is byte-identical, which is the job's whole claim.

Exact closing plan for the owner/integrator round (branch
work/a20n41-gate-ab-native or its landing successor):

1. Run `python3 tools/suite.py ab-native` on master (builds the `mojoc` dep
   first; `program` class reserving 55 GB, `excl` — budget machine memory).
2. If green: delete this doc in the same commit; fix every citation of it
   (both the `bugs/…/gate-ab-native.md` path and the bare
   `gate-ab-native.md` stem) to name the fix commits above; run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean; rewrite the
   stale DISABLED comment/memwhy at `tools/suite.py:3182`–`3228` and refresh
   `MEASURED_PEAK_GB` from the run (`--apply-peaks`).
3. If red: read the failing corpus cases from `build/suite.log`, re-measure
   the remaining divergences with `tools/selfhost_probe.py` against the
   corpus, and continue from the fresh-operand free census (commit history, 2026-12-08);
   the next candidate class is any remaining raw `is None`/`is not None` gate
   on an annotation slot or inferred-evidence entry in `mojo/middle/` and
   `mojo/backend_gimple/` (grep `params[i][1] is`, `return_type is`,
   `_ipt`/`_inferred_param` reads), converted to the `_ann_absent` /
   `_inferred_param_entry` contract with a red-before pin per site.

Proving tests for closure: `ab-native` itself green, with the three pins
above (`test_default_literal_param_ctype_erased.py`,
`test_erased_param_annotation_gates.py`,
`test_signature_ctypes_blank_evidence.py`) still passing.

## Status 2026-12-13 (replan, branch work/fix-replan-gate-ab-native) — split into gate-ab-native-part1; the closure stays here

What is left after the four landed parts, decomposed:

- **gate-ab-native-part1** (easy, LANDED on `work/bug-gate-ab-native-part1`): the `ab-native` registration narrative in
  `tools/suite.py` now describes the enabled job, and the blank-evidence citation names the fix commit. Pinned by
  `python3 test_ab_native_registration.py`, which was red at `0c2b1cb1b` and is green after the part1 commit.
- **Closure (not a part):** `python3 tools/suite.py ab-native` green on master. Its `test_ab_native.py` runs the
  python-vs-native byte comparison over the corpus, with `mem=program` (55 GB), `excl`, `deps=['mojoc']`. That is a
  heavy run, not a cheap test, so it cannot be a part under the easy-class rule. It stays the integrator's step, with
  the closing plan above.
- **Residual divergence (not yet a part):** if the closure run is red, the next candidate class is an erased-annotation
  gate of a kind not yet converted. A raw-slot scan of `mojo/middle` and `mojo/backend_gimple` for `][1] is None` /
  `is not None` finds one hit, `mojo/backend_gimple/emit_calls.py:16394` (`_trailing_names_defaults[_i2][1] is not None`,
  the `_has_dflt` test for a keyword-only parameter's DEFAULT slot). It is a default slot, not an annotation slot, so it
  is outside this doc's class as written. Whether a no-default row reads as word 0 there is unmeasured. Turning that
  into a part needs an instrumented `mojoc` run to measure, so it is not filed yet.

## Status 2026-12-14 — closure run RED 0/30: measured five divergence classes; planning round (branch work/a20n370-gate-ab-native, base cb46fd48b)

The closure run the 2026-12-13 entries deferred was made this round, as the single
named job only: `python3 tools/suite.py ab-native` — `mojoc` PASS (2264s, peak
15.0 GB), `ab-native` FAIL in 19s, `Results: 0 passed, 30 failed`. With that built
`./mojoc`, `python3 test_ab_native.py` alone reproduces the whole failure in ~19s,
which is the cheap iteration loop for every class below (a source fix still needs
one `mojoc` rebuild, ~38 min, before it can be measured). The three regression
pins and `test_ab_native_registration.py` all PASS under `tools/memslot.py --gb 8`.
Registry fact, correcting the parent prompt's premise: the registration carries
NO `expect=` and NO `disabled=` (`test_ab_native_registration.py` pins exactly
that), so there is no marker to drop or recount; the stale row is CLAUDE.md's
EXPECTED table, which still lists `ab-native` as count-checked `expect=` — update
that row at closure. No compiler source was touched this round.

Class A (17 of 27 inline cases; the only first-diff in 11): every per-module
constructor symbol loses its suffix in the native `.ci` —
`__mojo_register_getattr_<stem>` (reference) vs `__mojo_register_getattr_`
(native), likewise `_str_pool`, `_classes`, `_classattr_reader`. Sole site:
`mojo/backend_gimple/module_gen.py::_ctor_sym` (the `getattr(self,'module_name')`
/ `_extra_no_mangle` / `_current_filename` fallback chain, then
`re.sub(r'[^a-zA-Z0-9_]','_', _mn.lstrip('.'))`). Measured on the built binary:
the disassembly of `_mojo_backend_gimple_module_gen__ctor_sym_74ddf0` shows the
`_mn == ''` test is a real `strcmp` and the native path passes it (trailing `_`
is emitted), yet the sanitized suffix is empty — so `_mn` at that point is a
non-empty all-dots string, or the filename fallback (`os.path.basename` /
`os.path.splitext(...)[0]` on `_fn`) yields one. Candidate inputs, in order:
`gen._current_filename = filename` (`gimple_codegen.py`, a post-construction
assignment outside `__init__`, so the field exists only via the extra-field scan
in `mojo/backend_gimple/emit_funcs.py::_selfhost_scan_gimplegen_extra_fields`),
the dispatch-`getattr` reads of the three fields, and the omitted-kwarg default
binding of `module_name=""` in the compiled `GimpleGen.__init__`. This is the
documented unreliable compiled object-graph area (`emit_funcs.py`'s own comments
record attribute reads off the runtime-reparsed `GimpleGen` graph returning
corrupted values); do not guess a one-line conversion here. Next measurement:
an instrumented `_ctor_sym` (`_debug_note` of the three reads) in ONE rebuild,
or lldb in the forked compile child (the compile runs under
`compile_to_gimple_parallel_frozen`, which is why a breakpoint in the parent
process never hits).

Class B (native `.ci` missing, `_target_names() missing 1 required positional
argument: 'out'`): list_ops, aug_assign, break_continue, comprehension,
list_of_strings, nested_loops, list_append, dict_iterate (8 inline cases).
Three same-named functions exist in the closure: `fire_compiler._target_names(target, out)`,
`mojo/middle/literal_bindings._target_names(target, out)`, and the one-arg
`mojo/backend_gimple/emit_exprs._target_names(target) -> set` (called
unqualified inside emit_exprs and as `gex._target_names(target)` from
`emit_resolve.py::_bare_name_target_names`). In the compiled closure a one-arg
call reaches a two-arg definition. Next experiment (batch into the same rebuild
as class A): rename emit_exprs' function to a unique name and update its four
call sites; a red-before pin is a call to `_names_bound_by` on a `ForStmt` node
with the erased-node shape the compiled path hands it.

Class C (native `.ci` missing, `FileNotFoundError: '<worktree>/\x01/fire_compiler.py'`):
class_methods (the `compile_to_gimple failed` variant, after the `fn` warnings)
and the three `--dump-full` sibling cases (unhandled-exception variant, raised
from `GimpleGen_gen_module`). A path component has become a single 0x01 byte —
the same signature as the GIR doc's join-of-ints corruption. Candidates: the
self-host bootstrap pre-pass's path construction over the scratch dir
(`test_ab_native.py` writes sources under `.tmp/ab-native-<pid>_<hex>-*/`),
`os.path.dirname`/`join` lowering in the compiled compiler, and the
`_selfhost_*` seed passes keyed off `MOJO_HOME`/`__file__ == "<bootstrap>"`.

Class D (native `.ci` missing, `compile_to_gimple failed: match_pattern_kind`):
match_stmt only. No definition with that bare name is reachable from
`emit_exprs`' match lowering in the compiled closure — name-resolution miss of
the same family as B, in the match-statement path.

Class E (extra diffs beyond class A in struct_def, dict_ops, fstring, tuple_ops,
closure, global_var — unequal line counts): e.g. tuple_ops alone (manual diff
this round) also retypes `t` (`MojoList *` reference vs `int64_t` native) and
renumbers every following temp. Measure only after A–D: several of these may be
downstream of A/B, and the test prints only the first diff per case.

Exact closing sequence for the next round (one rebuild per hypothesis batch,
`test_ab_native.py` direct-run as the inner loop — never the gate):
1. Instrument `_ctor_sym`'s three reads (class A) and rename emit_exprs'
   `_target_names` (class B) in one change set; rebuild `mojoc`; re-run
   `python3 test_ab_native.py`. Land whichever classes move, with pins
   (`test_gimple.py` for the rename; a `_ctor_sym` erased-read pin in the style
   of `test_erased_param_annotation_gates.py` for A).
2. Re-measure C and D from the fresh stderr map (per-case order is preserved in
   the direct run's output); each is one name-resolution/path site.
3. Re-measure E on the remainder.
4. Closure: `python3 tools/suite.py ab-native` green on master; delete this doc
   and its `bugs/hard/README.md` index line in the same commit; run
   `python3 tools/dangling_doc_refs.py --ratchet` clean (no baseline writes);
   fix the stale CLAUDE.md EXPECTED-table row for `ab-native`; refresh
   `MEASURED_PEAK_GB` from the run. Proving tests: `ab-native` itself plus
   `test_default_literal_param_ctype_erased.py`,
   `test_erased_param_annotation_gates.py`,
   `test_signature_ctypes_blank_evidence.py` (all green this round).

## Status 2026-12-14 (round 2, branch work/a20n379-gate-ab-native, base 7252a80dd) — classes A and B fixed in ONE rebuild: 0/30 -> 13 passed, 17 failed (direct inner loop); classes C, D, E sequenced below

Step 1 of the closing sequence above was executed as planned: `_ctor_sym`
instrumentation and the emit_exprs `_target_names` rename landed in one
change set, rebuilt once through the suite `mojoc` dep from this tree
(PASS, 1806 s, peak 17.0 GB measured, 0 replayed from cache), and measured
with the direct `python3 test_ab_native.py` loop. Result: **13 passed,
17 failed** (the 2026-12-14 closure run was 0 passed, 30 failed). The
`ab-native` suite job itself was not run: with the direct loop red it
would only re-confirm, and its Done-when run belongs to closure below.

Class A — isolated and fixed at the generating locus. The instrumented
binary (the `_ctor_sym` candidates note is `MOJO_DEBUG`-gated via
`_debug_note`, kept permanently behind the env flag at the
`MOJO_TRACE_PARAM_ELEM` site precedent) logs, on a corpus-shaped case:
`mn=''` and the full `_current_filename` and its stem all read correctly
in the compiled binary — the post-construction `_current_filename`
assignment hypothesis is eliminated. The corruption is the
`_extra_no_mangle` candidate: it arrives as `None` in the compiled
binary, so the candidate list is `[None, <stem>]` where the reference
reads `['', <stem>]`-equivalent (no extra candidate). The fall-through
landed in `b6011b290` already skips a candidate that sanitizes to empty,
so the stem now wins and every `__mojo_register_*` name matches — no
class-A first-diff remains in any of the 30 cases. One limit of that
fall-through was found and fixed in this change set: a candidate that
sanitizes to underscores ONLY (punctuation, or a stray control byte —
the compiled binary's measured garbage shape) previously won as a `__`
suffix; it now falls through like the all-dots case
(`_sfx.strip('_') != ''` test in `_ctor_sym`). Red before, at the
reference level: candidates `'/'`, `'\x01'`, `'_'` produced
`__mojo_register_getattr__`; green after, all fall through to the file
stem. Pin: `test_ctor_sym_suffix_falls_through_past_empty_candidates`
in `test_gimple.py`, extended with the punctuation cases. The `None`
candidate itself is still unexplained (compiled `_extra_no_mangle`
object-graph read) but is no longer divergence-causing here: it
sanitizes to empty and falls through on both paths.

Class B — fixed. `emit_exprs._target_names` (one-arg, returns a set) is
renamed `_exprs_bound_target_names` — definition, its eight internal
call sites, and the cross-module call in
`emit_resolve._bare_name_target_names` (`gex._exprs_bound_target_names`).
No `_target_names() missing 'out'` error remains: all eight former
class-B cases now produce a native `.ci`, and `aug_assign` is
byte-identical. The other seven fail only on class-E first-diffs (below).
Pin: `test_exprs_bound_target_names_unique_and_wired` in `test_gimple.py`
(exercises every `_names_bound_by` arm, the direct helper,
`_bare_name_target_names` including its non-rebinding subscript arm, and
asserts exactly one definition of the new name across
`mojo/backend_gimple` + `mojo/middle`).

Classes C and D — unchanged signatures, still missing `.ci`:
- C (4 cases: `class_methods` + the three `--dump-full` siblings):
  `FileNotFoundError: '<worktree>/\x01/fire_compiler.py'` (class_methods
  via the `compile_to_gimple failed` variant; siblings unhandled from
  `GimpleGen_gen_module`). A path component has become a single 0x01
  byte. Next round: instrument the path construction feeding it
  (the candidates from the entry above stand: scratch-dir
  `dirname`/`join` lowering in the compiled compiler and the `_selfhost_*`
  seed passes) — one rebuild, logging the joined path's components.
- D (1 case: `match_stmt`): `compile_to_gimple failed:
  match_pattern_kind` — the bare name is still not reachable from
  emit_exprs' match lowering in the compiled closure. Next round:
  locate every definition/reference of `match_pattern_kind` in the
  closure and qualify or rename it the same way class B was fixed;
  verify with the direct loop's `match_stmt` case only.

Class E — now the first-diff for every remaining inline case (12 gated:
`list_ops`, `struct_def`, `dict_ops`, `fstring`, `break_continue`,
`tuple_ops`, `comprehension`, `closure`, `list_of_strings`,
`nested_loops`, `list_append`, `dict_iterate`). Measured shape: a
container/string/bound-method local is typed `int64_t` (native) where
the reference types it `MojoList *` / `MojoDict *` / `char *` /
`MojoBoundMethod *`, and every following temp renumbers; `struct_def`
additionally emits classattr globals where the reference has the
element-repr forward declarations; `nested_loops` carries a cast whose
type character is corrupt in the native output; `dict_iterate` emits a
much larger body (2156 vs 1531 lines). Next round (after C and D):
instrument the local-typing evidence for container-literal locals on
the compiled path (where the local's `var_types`/ctype is seeded) and
compare against the reference's, one case (`list_ops`) at a time.

Verification this round: `test_gimple.py` failure-set identical to
baseline (detached temp worktree at the base commit: 500 passed /
0 failed; changed tree: 501 passed / 0 failed, the +1 being the class-B
pin), both under `tools/memslot.py --gb 8`; `python3 tools/suite.py
stdlib-syntax` PASS (exit 0, 89 s, peak 4.4 GB, 0 replayed); the four
regression pins (`test_default_literal_param_ctype_erased.py`,
`test_erased_param_annotation_gates.py`,
`test_signature_ctypes_blank_evidence.py`,
`test_ab_native_registration.py`) all PASS under `--gb 8`. Peak
bookkeeping deliberately deferred to closure: this run's `mojoc` job
PASSED at a measured 17.0 GB against a registered 9.5 GB, and
`--apply-peaks --dry-run` on that log names the `mojoc` peak update plus
a `module` -> `program` re-class; both belong with the closure run's
peaks, not this partial.

Exact sequence for the next round: (1) class C instrumentation/rebuild,
direct loop; (2) class D name fix, batched into the same rebuild if the
site is isolated first; (3) class E temp-typing isolation on `list_ops`;
(4) closure unchanged from step 4 above — `python3 tools/suite.py
ab-native` green on master, delete this doc and its
`bugs/hard/README.md` index line in the same commit, ratchet clean,
fix the stale CLAUDE.md EXPECTED-table row for `ab-native`, and
`--apply-peaks` from the PASSED closure run (including the `mojoc`
17.0 GB measurement above if still current).

## Status 2026-12-14 (round 3, branch work/a20n383-gate-ab-native, base ee89b3397) — classes C and the VarDecl arm of E fixed in ONE rebuild: 13/30 -> 21 passed, 9 failed (direct inner loop); D-diagnosed, F/G/H sequenced below

Step 1 of the round-2 sequence was executed and batched with the class-E
VarDecl conversion (one change set, one rebuild): mojoc rebuilt through
the suite `mojoc` dep from this tree (PASS, 2116 s, peak 15.0 GB measured,
0 replayed from cache) and measured with the direct
`python3 test_ab_native.py` loop. Result: **21 passed, 9 failed** (round 2
was 13 passed, 17 failed; test_simple is informational and uncounted in
both). The `ab-native` suite job itself was not run: the direct loop is
still red on the classes below, so its Done-when run belongs to closure.

Class C — fixed (all 4 cases now produce a native `.ci`). Two sites in
`mojo/middle/funcs_shared.py`: (1) `_selfhost_parsed_source` called
`os.path.getmtime(_f)` OUTSIDE its try, so the corrupted-directory path
(`<tree>/\x01/fire_compiler.py`) raised FileNotFoundError out of the whole
compile instead of the `[]`-on-unreadable its docstring promises; the
probe is now inside the try (parse-failure caching preserved), with a
`MOJO_DEBUG`-gated note naming the unreadable path. (2)
`_parser_node_class_names` trusted the qualified
`gimple_codegen._SELFHOST_DIR` read blindly; it now validates the read
against the compiler-tree marker (`fire_compiler.py` beside it) and, on
rejection, recomputes the directory through
`module_loader.compiler_source_dir('<bootstrap>')` — the one function
both module gates answer from — keeping the original read if that cannot
answer either. The reference path never takes the fallback (its read is
valid by construction, so reference output is unchanged). Pins:
`test_selfhost_parsed_source_missing_file_returns_empty` (red before:
FileNotFoundError; green after). The corrupted-read *origin* is still
unexplained (same unreliable compiled object-graph read as class A's
`_extra_no_mangle`); it is no longer divergence-causing here.

Class E (VarDecl arm) — fixed: 8 of the 12 gated E cases are now
byte-identical (`dict_ops`, `fstring`, `tuple_ops`, `comprehension`,
`closure`, `list_of_strings`, `list_append`, `dict_iterate`). The 2026-12-09
round deliberately left the `VarDecl.type_ann` guards unconverted for
lack of measured erasure evidence; that measurement is this round's E
first-diff (unannotated container/string locals `int64_t` native vs
`MojoList *`/`char *` reference). Every `VarDecl`/`AssignStmt`
`.type_ann is None`/`is not None` gate on the GIMPLE path now uses
`_ann_absent` (the parameter-annotation conversion): `emit_stmts` (the
`_gen_stmt_VarDecl` ctype choice, the mixed-box gate, and the four
elem/slot-kind/format propagations), `emit_funcs` (generator-arg scan,
fixed-array field annotation, two imported-struct field loops),
`module_gen` (two typed-assign field tests), `closures` (two typed-local
seeds), and `infra_infer`'s container-elem scan (two gates). The C++
companion backends (`cpp_core`, `cpp_async`) carry the same-shaped gates
and were deliberately NOT converted — not on the GIMPLE corpus path, same
as prior rounds. A `MOJO_DEBUG`-gated `VarDecl ctype` note at the ctype
decision (kept, `_ctor_sym` precedent) measures the mechanism closed: on
a `list_ops`-shaped probe the compiled binary now answers
`type_ann=None vtype='MojoList *' ctype='MojoList *'`, identical to the
reference. Pin:
`test_vardecl_erased_absent_annotation_takes_the_initializer_type`
(drives the erased empty-string shape through a full reference compile —
red before: `int64_t items`; green after).

Class D — NOT fixed; diagnosed further, next fix sequenced. Binding
`formal.diagnostics` at emit_stmts' top level (from-import of the module
alias, locals removed) did not cure it: `match_stmt` still fails
`compile_to_gimple failed: match_pattern_kind`, native `.ci` missing.
Binary evidence this round: the classifier IS compiled into mojoc
(`_formal_diagnostics_match_pattern_kind_2dbb98` present, diagnostics
toplevel/globals registered), so closure absence is eliminated — the
failure is the module-alias call dispatch
(`formal_model.match_pattern_kind(...)`) at the emit_stmts call site,
the same surface class B took. Next experiment (one rebuild, batched
with F instrumentation below): bind the needed diagnostics names by
DIRECT from-import at emit_stmts top level
(`from formal.diagnostics import match_pattern_kind as _diag_match_pattern_kind`,
likewise the refusal/`spelled`/`MATCH_REFUSED_KINDS`/`CodegenError`
names the match path reads), turning the call into a direct-function
call like every other cross-module call this tier makes, plus a
`MOJO_DEBUG` probe at match entry logging the bound objects, so a
continued failure names the exact binding that is wrong. Pin already
landed: `test_emit_stmts_match_classifier_is_the_diagnostics_one`
(red before: no module-level `formal_model`).

Class F — new first-diff (3 cases: `list_ops`, `break_continue`,
`nested_loops`; equal line counts, single-site): the for-loop variable
binding emits a corrupt cast in the native `.ci` — `i = (\x01)_t10;` vs
reference `i = _t10;`. The cast's type text is a single 0x01 byte, the
same garbage shape as classes A/C (a tagged word read as text), in the
range-iterator element-type/coercion evidence for the loop target. The
round-3 `VarDecl ctype` note does not cover loop targets (not VarDecls).
Next: instrument the loop-variable declare/coerce site (where the
iterator element ctype is read and the cast is formatted) behind
`MOJO_DEBUG`, same rebuild as D.

Class G — decl ordering (2 cases: `struct_def`, `class_methods`): the
native `.ci` emits `int64_t _classattr_<Struct>__<field>;` globals where
the reference has the element-repr forward-declaration block
(`/* Forward decls for generic repr() ... */` + `_mojo_repr_<Struct>`);
`class_methods` additionally runs +188 lines native (1577 vs 1765),
unexplained beyond the first diff. Unchanged from round 2's E note for
`struct_def`; now also the first-diff for `class_methods` once C cleared.

Class H — dump-full ordering (3 sibling cases): reference emits
`#ifndef _MOJO_STUB_<leaf_fn>` forward declarations for imported leaf
functions; native has the generic-reflection block at that position
instead (native +75/+75/+150 lines). The stub-decl pass for
`--dump-full` imported modules either does not fire or fires after the
reflection block on the compiled path.

Verification this round: `test_gimple.py` changed tree 504 passed /
0 failed vs detached-temp-worktree baseline at ee89b3397 501 passed /
0 failed (failure-set identical, +3 the new pins), both under
`tools/memslot.py --gb 8`; the three new pins verified red-before on the
base tree (each FAIL named its locus) and green after;
`python3 tools/suite.py stdlib-syntax` PASS (exit 0, 65 s, peak 4.4 GB,
0 replayed); the four regression pins
(`test_default_literal_param_ctype_erased.py`,
`test_erased_param_annotation_gates.py`,
`test_signature_ctypes_blank_evidence.py`,
`test_ab_native_registration.py`) all PASS under `--gb 8`. Peak
bookkeeping again deferred to closure (`--apply-peaks` from the PASSED
closure run only).

Exact sequence for the next round (one rebuild per hypothesis batch,
direct loop as inner loop — never the gate): (1) class D direct
from-import binding + match-entry probe; (2) class F loop-target
ctype/cast instrumentation, batched into the same rebuild;
(3) re-measure G/H from the fresh first-diffs; (4) closure unchanged —
`python3 tools/suite.py ab-native` green on master, delete this doc and
its `bugs/hard/README.md` index line in the same commit, ratchet clean,
fix the stale CLAUDE.md EXPECTED-table row for `ab-native`, and
`--apply-peaks` from the PASSED closure run.
