# CODEGEN: self-host build is gcc-red at HEAD (semicolon-shape + _clscell_* error family)

Filed by the parent lane, 2026-12-13, from independent measurements by lanes
a20n87, a20n143, a20n191, a20n194 (all gb30 self-host/`mojoc` builds admitted
under memslot, peaks 17.6–18.7 GB, all `build failed`, exit 1, no
`mojo_selfhost` produced). This is the fleet-wide blocker for every GIR
self-host probe lane; it is recorded inside those docs but had no doc of its
own, so no lane could claim the fix itself.

## Symptom

The reference dump succeeds; the `gcc -fgimple` compile of the generated
closure rejects it with three error shapes (37 diagnostics / 27 distinct
sites in the a20n194 measurement):

- `expected expression before '(' token` at `return self.<method>(...)`
  sites: `fire_compiler.py:10841, 10843, 10967, 11104`;
  `myinterpreter.py:9019, 9028, 9407, 9417, 9418, 9420, 11984`;
  paired `invalid argument to gimple call` at `fire_compiler.py:11241` (x4),
  `myinterpreter.py:9021, 9030, 9344` (x4), `11985`, `5266`.
- `gimple_codegen.py:5696` `expected expression before '-' token`;
  `:5697` `non-trivial conversion in 'integer_cst'`.
- Missing `_clscell_*` members at `myinterpreter.py:1504-1507, 2608, 2634`.

Line numbers drift as the tree moves; re-measure before bisecting. The
a20n91 `__dataclass_fields__` dylib load fix is an ancestor and does NOT
unblock this build (verified by a20n194).

## Next step

1. Reproduce once: `tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out_dir>`
   (no nested memcap) and capture the first gcc errors.
2. Bisect the first site: the `return self.<method>(...)` shape suggests a
   shared semicolon/one-liner lowering in the reference codegen of
   `fire_compiler.py`/`gimple_codegen.py`; the `_clscell_*` member errors are
   a distinct mechanism. Fix the generating lowering, not the generated C.
3. Verify: clean-tree build produces `mojo_selfhost`; `print(1)` ladder runs;
   one GIR probe reports `identical`; reference halves of the GIR tests stay
   green; stdlib-syntax/stdylib verdicts unchanged.

## Done when

A from-tree self-host build succeeds (no sibling/CAS binary substituted —
the CAS fingerprint includes the worktree path, so a sibling binary is never
proof), the ladder passes, and at least one previously-blocked GIR probe
(a20n191/a20n194/a20n143 docs) runs `identical` against the fresh binary.
Then delete this doc and fix citations in the GIR docs in the same commit.

Related: `bugs/hard/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
(bootstrap criterion blocked on this), `bugs/gate-bootstrap-stage2-dumps.md`.

## Status — 2026-12-13 (lane a20n196-codegen-selfhost-build-gcc-fai, branch `work/a20n196-codegen-selfhost-build-gcc-fai`, base `416ccecbb`)

Real partial fix landed in this commit: the `expected expression before '('`
family (11 of the filed sites) is fixed at its generating lowering; the build
is still gcc-red on three distinct remaining loci measured below, so this doc
stays open and no binary verdict is claimed.

Mechanism of the fixed family (measured, not inferred): every filed
expected-expression site was an omitted `=False` bool default padded into a
word slot — `Parser._parse_funcdef(decs)` / `_parse_assert()` (is_async /
is_comptime) and `Interpreter._assign_target(t, v)` (augassign) among them.
`_lsmc_pad_defaults` (`mojo/backend_gimple/emit_methods.py`) pads such a slot
through `_spread_default_value` (`mojo/backend_gimple/emit_calls.py`), which
spelled the value as inline cast text, producing the standalone statement
`_tN = mojo_box_from_bool ((int64_t)0);`. A casted literal is not a legal
GIMPLE call argument, so gcc rejected the statement (and cascaded into the
paired `invalid argument to gimple call` / `mojo_box_from_bool(<<<error>>>)`
diagnostics). Explicit `True`/`False` arguments temp their literal first,
which is why only omitted defaults errored. Per-module dumps confirmed the
1:1 mapping before the fix: exactly 4 inline `mojo_box_from_bool ((int64_t)0)`
statements in `fire_compiler.ci` and exactly 7 in `myinterpreter.ci`, at the
filed source lines.

Fix (this commit, `mojo/backend_gimple/emit_calls.py` only):
`_spread_default_value` now routes the bool through `gen._to_int64` — the one
conversion every int64_t consumer goes through — so the box call receives a
temp, in the same shape an explicit argument already had.

Measurements on this tree:

1. Before: `tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py
   build <out>` (peak 18.6 GB) reproduced the filed gcc errors exactly,
   including the paired invalid-gimple-call sites.
2. After: the same build (peak 18.0 GB) still fails, but the
   expected-expression family and its paired invalid-gimple-call sites
   (11241, 9021, 9030, 9344) are entirely gone. The remaining 10 diagnostics
   are three distinct loci, in gcc order:
   - `gimple_codegen.py:5696` expected expression before `-`, `:5697`
     non-trivial conversion in `integer_cst` — the wrapper call omitting
     `hint_names=None` / `hint_star=-2`. A minimal free-function
     negative-default repro on this tree compiles and prints `-2`, so the
     defect is in this module-call padding path specifically; the next step
     is to regenerate the whole-closure `.ci` retaining it (the probe build
     deletes its temp) and read the generated statement at `#line 5696`.
   - `myinterpreter.py:5266` invalid argument to gimple call (x3) +
     non-trivial conversion — `_MojoInvokeWrapper.__call__` forwarding
     `*args, **kwargs`; gcc shows a raw `_slit_` global passed straight to
     `mojo_dict_contains` / `mojo_dict_get_int` (never loaded to a temp).
   - `_clscell_*` missing members (x6): `_MojoFloatLiteralType` lacks
     `_clscell_infinity`/`_nan`/`_negative_infinity`/`_negative_zero` and
     `frozendict`/`sentinel` lack `_clscell___slots__`. In the per-module
     dump the struct DOES declare those fields, so in the single-TU closure
     a stub/other definition shadows it where the allocator seed writes them.
3. Verification of the fix: `fire_compiler.ci` regenerated and
   `gcc-mp-15 -fgimple` now exits 0 (was 8 errors); `myinterpreter.ci`
   inline-cast count 7 → 0 (its remaining per-module gcc errors are
   cross-module artifacts of the single-file dump). Targeted tests pass:
   `test_dict_spread_tagged_default.py` (24/24), `test_dict_spread_method_call.py`
   (12/12), `test_default_literal_param_ctype_erased.py`,
   `test_gir_tuple_spread_none_bool.py`, `test_gir_spread_fixed_default_star_extra.py`,
   `test_gir_stmt_spread_expansion.py`. A behavioural repro (method with
   omitted and explicit bool defaults) builds and prints CPython's
   `False`/`True`. `python3 tools/suite.py stdlib-syntax`: 1 passed, peak
   4.3 GB, exit 0.

Not done: no `mojo_selfhost` was produced (the three loci above still block
gcc), so the `print(1)` ladder and the GIR probe were not run. Next round
order: 5696 generated-text read, then 5266, then `_clscell_*`.

## Status — 2026-12-13 (lane a20n221-codegen-selfhost-build-gcc-fai, branch `work/a20n221-codegen-selfhost-build-gcc-fai`, base `3a5761940`): locus (1) 5696 verified already fixed upstream; retained whole-closure `.ci` measured; next loci named below

No production code changed this round: locus (1) was fixed by an intervening
land, and this round lands the regression coverage for its exact shape plus
this measurement. The doc stays open on the remaining loci.

Locus (1) closed by measurement. `fcd1628a9` ("gir-build: unblock the
self-host build on python 3.15 hosts", landed 2026-12-13 21:56, after
a20n196's base `416ccecbb` 21:29 and an ancestor of this tree) added
`_is_int_literal_for_word` in `mojo/backend_gimple/emit_resolve.py` and routed
negative word literals through `_new_val`'s safe spelling in `_cast`,
`_cast_into` and `_copy`. Retained whole-closure text this round (reference
`fire.py --dump-full fire.py` under `tools/memslot.py --gb 30`, peak
18.6 GB, 312 MB `fire.ci` kept outside the tree): the wrapper at
`#line 5696 "gimple_codegen.py"` now reads `_t5 = (int64_t)2; _t4 = -_t5;
_t3 = _t4; _t6 = (int64_t)0;` before the `ggc._expand_sole_spread...` call —
the magnitude-temp-plus-negate spelling, no cast-of-negative-literal text.
Confirmed with `gcc-mp-15 -fgimple` on that retained `.ci` and with the
mandated from-tree probe build (`tools/memslot.py --gb 30 --minutes 60 --
tools/selfhost_probe.py build <abs-out>`, peak 18.8 GB, still `build
failed`): neither reports `gimple_codegen.py:5696/5697`, the
expected-expression family, `_clscell_*` missing members, or the old
`myinterpreter.py:5266` invalid-gimple-call site. Per-module
`gimple_codegen.ci` (uncached `compile_module_to_c`) also gcc-checks clean
(exit 0), which is why the locus only ever appeared in the single-TU
closure. Minimal free-function and module-call negative-default repros
(with and without `int`/`list` annotations) likewise emit the safe spelling
and pass gcc on this tree.

Coverage landed this commit: `test_gir_build_gimple_operands.py` gains
`test_negative_default_padding_module_call_has_no_cast_text` — the exact
5696 shape (delegating method calling an imported module function omitting
`hint_names=None` / `hint_star=-2`, writing only `binder_bound=...`) asserting
no `(int64_t)-` / `(int)-` cast text in the dump. File passes 5/5. Named
spread/default tests pass: `test_dict_spread_tagged_default.py` (24/24),
`test_dict_spread_method_call.py` (12/12),
`test_default_literal_param_ctype_erased.py`,
`test_gir_tuple_spread_none_bool.py`,
`test_gir_spread_fixed_default_star_extra.py`,
`test_gir_stmt_spread_expansion.py`. `python3 tools/suite.py stdlib-syntax`:
1 passed, peak 4.5 GB, exit 0.

Remaining gcc diagnostics (identical in the retained-`.ci` gcc run and the
probe build; 13 error lines, two families, in gcc order):

1. `mojo/backend_gimple/emit_nvidia.py` implicit declarations of the
   `Float8DeviceRefusals` base-class `_f8_*` methods (defined in
   `mojo/backend_gimple/device_float8.py`, e.g. `_f8_init` at :40; called via
   `self._f8_init()` at `emit_nvidia.py:110`, `_f8_finish` at :452,
   `_f8_note_param` at :1389, `_f8_target_ctype`/`_f8_check_store` at :1456,
   `_f8_check_operation` at :1478, plus `unexpected RHS for assignment` at
   :1389:97): the whole TU emits `..._emit_nvidia_NvidiaEmitter__f8_*` calls
   with no declaration or definition. This family is new since a20n196's
   measurement (not in its remaining-10 list); first-bisect candidate is
   base-class method emission/resolution for `NvidiaEmitter(Float8DeviceRefusals)`
   in the single-TU closure (`emit_nvidia.py:93`).
2. `myinterpreter.py` "invalid types in conversion to integer" (6
   diagnostics): generated `_tN = (void *) value;` with `value: double` in
   `Interpreter._declared_conversion` (source def `myinterpreter.py:9212`,
   reported at :9237, x3), `Interpreter.execute_VarDecl` (def :9257,
   reported at :9288, x1) and `Interpreter._unpack_source` (def :11945,
   reported at :11983, x2). This supersedes a20n196's locus (2) site
   (`:5266` invalid gimple call, no longer reported); the generating lowering
   is the `(void *)` cast of a `double` value on the `_declared_conversion`
   path.

Also observed in both generation logs (non-fatal there, generation
continued): the link-mode inline-module cpp unit fails on
`__mgco_contextlib__run_word_Awaiter` not declared
(`_mojoasync_AsyncExitStack___aexit__`).

Not done: still no `mojo_selfhost` (families 1–2 above, plus the cpp-unit
note, block gcc/link), so the `print(1)` ladder and GIR probe were not run.
Next round order: (1) emit_nvidia `_f8_*` base-class resolution in the
single-TU closure, (2) the `(void *)value` double conversion in
`_declared_conversion`'s callers, (3) re-run the probe build; delete this
doc only when a from-tree build produces `mojo_selfhost`, the ladder passes
and a GIR probe reports `identical`.

## Status — 2026-12-14 (lane a20n237-codegen-selfhost-build-gcc-fai, branch `work/a20n237-codegen-selfhost-build-gcc-fai`, base `d24dc96e6`): locus (1) emit_nvidia `_f8_*` FIXED + measured in whole-closure probe build; one unmasked sibling locus (funcs_shared ClosureLoader typing) named below; loci (2)/(3) unchanged

Real partial fix landed in `c07ef39f6`: the `_f8_*` implicit-declaration
family is gone from the from-tree probe build (below). The build is still
gcc-red on locus (2), the cpp-unit locus (3), and two newly-unmasked
diagnostics this round's fuller import reconciliation exposed, so this doc
stays open and no binary verdict is claimed.

Mechanism (measured on a miniature two-sibling repro — a shared base
module, two subclass modules, an aggregator importing both — with module
contents and import order swapped to prove the trigger is position in
compile order, not identity): `_gmp_compile_imports`
(`mojo/backend_gimple/module_gen.py`) skips already-compiled modules in its
direct loop and relied on the shared `_all_transitive_stmts_ordered`
reconciliation (same loop, tail) to put their stmts into
`imported_stmts`. But that list is **cleared at the end of every module's
own reconciliation** (per-module AST lifetime), and a compiled module's
stmts are re-appended to it only on its own `_compile_imported_module`
success — which a skipped re-import never re-runs. So the SECOND sibling
importing a shared base generated with an `imported_stmts` lacking the
base's StructDefs (instrumented merge trace: first sibling's by-name map
carried `Base`, second's did not, the root's did not either).
`_merge_struct_inheritance` (`gimple_codegen.py`) then found no base,
grafted nothing, and still set `_inheritance_merged=True` — poisoning the
shared StructDef for the rest of the unit. Net effect in the TU: the
first-compiled subclass (`MetalEmitter`) emitted its inherited `_f8_*`
bodies; the second (`NvidiaEmitter`, compiled after it via
`module_gen.py`'s import order) emitted calls to
`..._emit_nvidia_NvidiaEmitter__f8_*` with no prototype and no definition.
Precisely why the family was new since a20n196: `device_float8` landed
after that measurement, adding the second sibling pair.

Fix (`c07ef39f6`, two sites):

1. `module_gen._gmp_compile_imports` (operative): the already-compiled
   branch of the direct loop now joins that module's stmts from the shared
   `_module_stmts` map into `imported_stmts`, id-deduped against what the
   loop already added (`_imported_stmt_ids`, module_gen.py:12979). Direct
   imports only (`_collect_import_modules` collects this module's own
   imports, not transitive-through-others), so this restores the loop's
   own contract rather than widening the analysis universe.
2. `gimple_codegen._merge_struct_inheritance` (guard): a base absent from
   this call's by-name map, or transitively incomplete (a base with bases
   whose own merge did not complete), now aborts the graft unmutated and
   unflagged (`_incomplete`, gimple_codegen.py:879/932) instead of baking
   in a partial view under `_inheritance_merged`. A later, fuller call
   completes it; a base no call carries re-derives the same no-graft
   answer. The intentional dotted / defined-later skips still flag merged
   (unit-checked directly, plus the existing dotted-base pin behaviour).

Measurements:

- Miniature repro: pre-fix the second-compiled subclass had 0 inherited
  definitions/prototypes (first had 4/4); post-fix both have 4/4, and
  `gcc-mp-15 -fgimple -I runtime -c` on the generated `.ci` exits 0.
  Swapping which subclass lands in which module filename moves the
  failure with compile order, confirming the mechanism.
- Pin landed: `test_gir_build_gimple_operands.py` gains
  `test_second_sibling_subclass_emits_inherited_base_methods` (asserts a
  definition and a prototype for BOTH subclasses); file passes 6/6.
- Neighbours pass: `test_dict_spread_tagged_default.py` (24/24),
  `test_dict_spread_method_call.py` (12/12),
  `test_default_literal_param_ctype_erased.py`,
  `test_gir_tuple_spread_none_bool.py`,
  `test_gir_spread_fixed_default_star_extra.py`,
  `test_gir_stmt_spread_expansion.py`,
  `test_gpu_offload_validation_nvidia_part4.py` (9/9),
  `test_nvidia_ptx_emitter.py` (16/16), `test_metal_codegen.py` (119/119).
  Merge unit checks run directly: dotted-skip still flags, imported
  dotted base still grafts, incomplete-then-complete grafts on the later
  call with no duplicates, external base stable across repeated calls,
  transitive incomplete-then-complete correct.
- `python3 tools/suite.py stdlib-syntax`: 1 passed, exit 0, peak 4.5 GB
  (same peak as round 2).
- From-tree probe build post-fix (`tools/memslot.py --gb 30 --minutes 60
  -- tools/selfhost_probe.py build <abs-out>`, peak 16.5 GB): still
  `build failed`, exit 1, NO `mojo_selfhost` — but the emit_nvidia `_f8_*`
  family is entirely absent: zero `_f8_` implicit-declaration lines and
  no `:1389` unexpected-RHS line in the gcc output (round 2 had both).
  Real remaining `.ci` diagnostics (8 lines): locus (2) unchanged —
  `myinterpreter.py:9237` (x3), `:9288`, `:11983` (x2) "invalid types in
  conversion to integer" — plus TWO NEW lines this round exposed (below).
  The cpp-unit locus (3) is unchanged: `link_inline_module.cpp:376`
  `__mgco_contextlib__run_word_Awaiter` not declared (was :374 in round
  2's note; the line drifted, the symbol did not).

Newly unmasked (this round, disclosed, not fixed here): with direct
imports' stmts now reliably in `imported_stmts`, `mojo/middle/funcs_shared.py`
generates `ClosureLoader`'s `gen` field as `struct GimpleGen *` (usage
inference from `self.gen._module_candidate_paths_from(...)` at
funcs_shared.py:4060, with `GimpleGen` now visible in that gen) while the
`__init__` parameter/temps stay `int64_t` (`self.gen: object = gen`,
funcs_shared.py:4041, unannotated param) — gcc: `:4050` non-trivial
conversion in `var_decl` (`self->gen = _t1`) and `:4066` in
`component_ref` (`_t2 = self->gen`). Absent from round 2's 13 lines
because the same missing-imported-stmts defect kept `GimpleGen` out of
that gen and the field consistently `int64_t` (wrong-typed but
gcc-green). Net `.ci` error lines: 13 → 8. The fix for this one is a
field/param typing decision (declared `: object` vs usage-inferred
`GimpleGen *` precedence in the field scan, or typing `ClosureLoader`'s
surface) — solver territory, deliberately not hacked in this slice.

Not done: still no `mojo_selfhost`, so the `print(1)` ladder and GIR
probe were not run. Next round order: (1b) `ClosureLoader.gen`
field/param type agreement at funcs_shared.py:4030-4066 (the two lines
above; entangled with this round's fuller reconciliation, so first),
(2) the `(void *)value` double conversion in `_declared_conversion`'s
callers (myinterpreter.py:9237/9288/11983), (3) the link-inline cpp
`__mgco_contextlib__run_word_Awaiter` declaration, (4) re-run the probe
build; delete this doc only when a from-tree build produces
`mojo_selfhost`, the ladder passes and a GIR probe reports `identical`.
