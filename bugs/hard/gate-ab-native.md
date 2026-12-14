SPLIT: gate-ab-native-part1

# Gate: `ab-native` is red because the native compiler's output differs from the reference's

**Job:** `ab-native`. Filed 2026-11-25 by the full gate at `ec1c68c09` (165 passed, 5 failed; the other three were fixed the same day).
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green.

The self-hosted `mojoc` now builds, starts and writes valid text (`selfhost` and `mojoc` pass), but its `.ci` is not the
reference's, so this job fails: see `bugs/hard/GIR_selfhost_compiled_output_diverges.md` for the measured divergences, the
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
   corpus, and continue from `bugs/hard/GIR_selfhost_compiled_output_diverges.md`;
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
