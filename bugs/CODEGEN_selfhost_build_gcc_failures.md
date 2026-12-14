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
