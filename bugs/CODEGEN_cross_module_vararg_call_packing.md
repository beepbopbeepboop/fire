# CODEGEN: calls to an imported `*args` function are not packed (gcc: "too many arguments")

Filed 2026-12-03 from a failed `make -j20` of `fire.py`'s own whole-closure build
(`fire.ci` compiled by `gcc-mp-15 -fgimple`). The same `fire.py` build also emitted the
errors listed under "Other symptoms in the same log", which are not yet reproduced.

## Symptom

```
cpp_core.py:5467: error: too many arguments to function 'mojo_ir_instr_ex_cat'; expected 1, have 3
build_stdlib_dylib.py:1939: error: too many arguments to function 'cas__hash'; expected 1, have 7
imports.py:285: error: too many arguments to function 'cas__hash'; expected 1, have 6
driver.py:53: error: too many arguments to function 'cas__hash'; expected 1, have 7
```

Callee: `def ex_cat(*parts) -> Ex` (`mojo/ir/instr.py`) and `def _hash(*parts: bytes) -> str` (`cas.py`).
The callee's C prototype is correct (`Ex * ex_cat (MojoList *)`). The call site is wrong.

## Minimal repro (verified 2026-12-03)

`bugs/` repro, two modules: `lib/instr.py` defines `ex_cat(*parts)`; `main.py` does
`from lib.instr import ex_cat` and calls `ex_cat('a', x, 'b')`.

```
python3 fire.py --dump-full main.py   # -> main.ci
```

Generated `main.ci`, in `use_cat`:

```c
_t1 = _slit_10001;                 /* 'a' */
_t4 = (int64_t)_t1;
_t5 = (MojoList *)_t4;             /* the STRING LITERAL cast to a list */
_t3 = lib_instr_ex_cat (_t5, x, _t2);   /* 3 args to a 1-param function */
```

The same module-local call (`def ex_cat` and its caller in ONE file) is correct:
`_t3 = ex_cat (_t4);` with `_t4` the packed `MojoList`. So the failure is specific to
a callee that is IMPORTED.

`use_hash` shows the same thing: `lib_hashes__hash (_t2, b, a)`, where `_t2` is the
first argument cast to `MojoList *`, and the rest are passed through unpacked.

## Root cause (what the code does)

The packing decision in `emit_calls._emit_call` consults `gen.func_param_types[callee]`
and looks for a `'...'` sentinel. For the imported callee, the caller's table holds the
CONCRETE emitted form `['MojoList *']`, with no sentinel. Then:

- `expected_params[0]` is `MojoList *`, so arg 0 is coerced to it (the cast above),
- there is no sentinel, so no packing happens, and args 1.. pass straight through.

The concrete form comes from writers that build the signature with
`sentinel='MojoList *'`, which is documented as "for emitted declarations":

- `mojo/middle/funcs_shared.py:2712` (export-table signature for an inlined module)
- `mojo/backend_gimple/module_gen.py:7143` (`_params_have_vararg` arm)

Those writers feed the same `func_param_types` table that call sites read, so the caller
of an imported function sees the definer's emitted prototype instead of the `'...'`
packing sentinel. `_pack_vararg_trailing_params` (`emit_calls.py:13327`) only covers a
sentinel that is NOT last, so it does not help here.

The fact "this callee takes `*args`" is re-derived from several tables at different call
sites (`_vararg_trailing_param_types`, `_mangled_signature_ctypes`, `func_param_types`,
`_variadic_func_shape`, `_func_kwargs_slot`), each with its own partial knowledge. Nothing
records one authoritative signature per callable. This is the same shape as the GIR
plan's "one type vocabulary" problem — resolved for types by consolidating the
classification in one authority (`mojo/ir/types.py`; `var_types` holds interned
`Type` objects through the `_var_put` chokepoint, the design record lives in that
writer's docstring, and the migration doc was retired with its fix).

## Other symptoms in the same log (not yet reproduced)

- `cpp_core.py` lines 6664, 7387, 9413-9422, 13065-13153, 13526: the same
  `too many arguments to ex_cat` shape, for both single- and multi-argument calls.
- `emit_calls.py:849`: `_expect = _n - _p - _s`: `invalid operands to binary - (have 'int64_t'
  and 'char *')`. The source is probably a `len(...)` that the lowering dropped. Unverified.
- `ownership_destruct.py:1446`, `:1537`: `names |= n` / `names & _captured`: "cannot convert to
  a pointer type". This is the same error as `bugs/gate-bootstrap-stage2-dumps.md`, which
  records it as FIXED in `9964e2c74`. `9964e2c74` is an ancestor of HEAD, so either the fix
  regressed or a different path reaches it. Re-check that doc.
- `emit_calls.py:287` (`_raw_gimple_operand`) emitted under the symbol
  `mojo_backend_gimple_emit_calls__adopt_emitted_sig_ba2192`, which is the name of
  `_adopt_emitted_sig` (`emit_calls.py:257`). Two definitions in one TU share one mangled name.
  This is the `_adopt_emitted_sig` mangled-name collision; the c-analyzer link rounds fixed it
  (`emit_calls._adopt_emitted_sig`).
- `driver.py:181` and `myinterpreter.py:8410`: `raise _OptionalUnitFailed(...)` and
  `raise ReturnValue(value, node)` emitted as `mojo_exc_obj_set (<<< error >>>)`. The single-
  module raise of an imported class DID lower correctly in a 2-module repro, so the trigger is
  something else (nested function, or a class defined in the same module). Unverified.

## Quick test

`test_link_mode.py::test_cross_module_star_args_call_packs_every_argument`: a `*args` callee
reached through a transitively imported module and through a direct `from` import, built with
`driver.compile_program` and compared to CPython. Added 2026-12-08. It PASSES on this tree and
the two-module repro above does too, so it is coverage of the working path, not yet a
fail-before/pass-after proof of the bug. The bug is open until the whole-closure symptom (the
`fire.ci` errors listed above) is shown gone.

## Done when

1. `test_link_mode.py::test_cross_module_star_args_call_packs_every_argument` passes on the tree
   (it does today; it is coverage, not the proof).
2. A FAILING regression, written before the fix, reproduces the `arg-count` shape without the
   whole closure. Found by the first failing shape in the Status step below, not yet known.
3. `python3 tools/gimple_lint.py fire.ci --code arg-count` reports zero findings on a full closure
   dump. Only the owner's whole-closure run can show this, so the doc is deleted by the round
   that has done it (or by a commit saying it was fixed upstream).

## Status

### 2026-12-08 (worker round): light-scale probes, one more negative, no fix landed

Probes, all run with `python3 fire.py --dump-full` under `tools/memslot.py --gb 8`, and all packed
correctly (`_t3 = lib_a__hash (_t4)` style, one packed `MojoList *` argument):

- a bare-name homonym: `lib/a.py` `_hash(*parts)` and `lib/b.py` `_hash(x)`, both imported into one
  caller (`from lib.a import _hash`, `from lib.b import _hash as _one`);
- the reverse import order, with a second homonym `_hash(x, y)` and a module-qualified
  `import lib.a as ha; ha._hash(...)` call;
- the transitive `emit` chain of the quick test.

Instrumented: a temporary print in `emit_infra.py`'s import block (~1920, `gen.func_param_types[sym]
= ptypes`) never fired for the transitive chain. An inline-compiled callee (in the same unit) is
defined by its own definition path, not by the import block. So the import block is NOT the
writer on the inline path; the doc's "funcs_shared.py:2734 writes MojoList *, the import block
copies it into func_param_types" chain only applies to callees that are imported, not compiled in.
The temporary print was reverted (`git status` clean).

Mechanisms still unmeasured, in the order to check them:

- `emit_calls._callee_expected_params` (emit_calls.py:175) returns the exact-symbol
  `_emitted_sym_sigs` record FIRST. A vararg definition's record is written by module_gen.py
  ~7347 / 13407 from its emitted `param_ctypes`. Whether that record carries `'...'` or the
  concrete `MojoList *` decides whether the expected-params coercion casts arg 0 to `MojoList *`.
  This is the one arm that matches the symptom exactly (first arg cast, rest passed through).
  Check: print `_rec` for a `*args` symbol in `_callee_expected_params` on the transitive repro,
  and on a whole-closure dump.
- `emit_infra._emit_call` (~3530-3575) takes `param_types` from `func_param_types[fname]` and
  falls back to `_mangled_signature_ctypes` only when the list's last entry is not `'...'`. If
  BOTH have lost the sentinel, nothing packs. Which writer overwrites `func_param_types` after the
  sentinel is set is the question for the closure.

Next step (needs a whole-closure budget, so for the owner or a heavy lane): dump `fire.ci` once,
run `python3 tools/gimple_lint.py fire.ci --verbose --code arg-count`, and for the first finding
print `_emitted_sym_sigs[sym]`, `func_param_types[sym]` and `_mangled_signature_ctypes[sym]` at the
call site (temporary print, reverted afterwards). The writer that drops the sentinel is the fix
site; its minimal repro becomes the failing test for item 2 above.

### 2026-12-03: filed, root cause located, no fix landed

- Repro verified; mechanism located in the caller-side signature tables above.
- Next step: make the imported callee's signature carry the `'...'` packing sentinel at every
  call site (one authoritative record per callable, written once from the definition), then
  run the repro and the quick test.

### 2026-12-03: confirmed by the typed-IR checker on the whole closure

`python3 tools/gimple_lint.py fire.ci` (21 s on the 158 MB closure) reports 19 `arg-count`
findings, including the two `mojo_ir_instr_ex_cat` sites in `cpp_core.py` (lines 5467 and 5892).
Every one is a call to an imported or cross-module `*args` function with its arguments unpacked.
`cas__hash` is one of the same kind; the full list is `--verbose --code arg-count`.

### 2026-12-08: does not reproduce at light scale on this tree; coverage landed

Measured on `work/bug-codegen-cross-module-vararg-call-pac` (master at 86daedd94). Every shape below
packs its arguments correctly, both in `fire.py --dump-full` output and in a `driver.compile_program`
link-mode binary (`./main` printed the right value):

- the doc's two-module `lib/instr.py` / `main.py` repro (`--dump-full` and `fire build`; output `amidb`);
- a module-qualified call `import lib.hashes as h; h._hash('x', a, b)` with typed `*parts: String`;
- a dotted package, `from mojo.ir.instr import ex_cat` (the `mojo_ir_instr_ex_cat` symbol);
- a transitive chain: `main.py` imports `cpp_core.py`, which imports `mojo.ir.instr`, and then calls
  `ex_cat` directly (callee already in `_compiled_modules` when the second caller lowers);
- `from lib.cas import _hash` with `*parts: bytes` and seven arguments (the `cas__hash` shape).

So the doc's failing `fire.ci` closure is not reproduced by these shapes. The mechanism in
"Root cause" is not confirmed on the tree: I did not instrument which writer populates
`func_param_types` for the failing call. `emit_infra.py` (~1855-1920) copies an export's
`c_parameters` into `func_param_types[sym]`; `module_loader.py` exports `'...'` for `*args`, but
`funcs_shared.py:2734` (the `_compiled_modules` branch) writes `MojoList *`. Which of the two the
failing closure takes is still unmeasured.

Landed: the regression coverage named under "Quick test" (passes; not a fail-before proof).

Next step, for a round with the whole-closure budget: dump the closure once, run
`python3 tools/gimple_lint.py fire.ci --verbose --code arg-count`, and check whether the 19
`arg-count` findings still exist on this tree. If none remain, the bug is fixed upstream and the
doc is deleted with a commit saying so. If some remain, take the first one, find the callee's
`func_param_types` writer with a temporary `sys.stderr` print in `emit_infra.py` (~1920), and add
the smallest repro that reaches that path to the new test.
