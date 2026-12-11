# GIR self-host worklist part 9: an untyped `acc` parameter is given `int64_t`

Split from `GIR_selfhost_worklist` (hard). An unannotated accumulator parameter (`acc`) is typed
`int64_t` by the compiled path even when the caller passes a list. The call that receives a list
then reads it as integer bits.

Affected corpus programs: `funcs/32_recursion_accumulator.py` (`digits(n, acc)` appends to a list)
and `params/21_early_returns.py` (`first_negative`, the untyped `items` argument).

## Goal

Make the compiled path type an unannotated parameter from its call-site evidence (a list at one
call site means the parameter is not `int64_t`), not from a default to `int64_t`.

## Acceptance

- `funcs/32_recursion_accumulator.py` and `params/21_early_returns.py` are OK under the self-hosted
  binary.
- A function whose untyped parameter receives a list keeps its list type in the generated C.
- The doc records the default-to-`int64_t` site and the call-site evidence function it should consult.

## Done when

New test `test_gir_selfhost_worklist_part9.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/funcs/32_recursion_accumulator.py
tools/pydiff_corpus/params/21_early_returns.py` and asserts both verdicts are OK. It fails when
`SELFHOST_OUT` is unset.

## Notes

- `GIR_type_solver.md` (in `bugs/`) describes the per-module inference passes that own this.
  This part is the narrow case of unannotated parameters; do not build the solver here.
- `_gmi_apply_call_site_param_evidence` is the existing call-site evidence pass; check it first.

## Status (2026-12-10): planning round, nothing in the compiler changed yet

Landed: the Done-when test, `test_gir_selfhost_worklist_part9.py` (fails when `SELFHOST_OUT` is
unset; with it set it runs `tools/selfhost_probe.py probe` on both programs and requires the
`identical` verdict). Verified here: with `SELFHOST_OUT` unset it fails with the expected message.
Not run here: the probe itself, because it needs `tools/selfhost_probe.py build` (about 15 min,
10 GB), which is the integrator's heavy run.

### Measured on the reference path (`gimple_codegen._run_pipeline`, do_imports=True)

`fire.py --dump-full` on `funcs/32_recursion_accumulator.py` types `digits`'s `acc` as
`MojoList *` (`MojoList * digits_2f7ad9 (int64_t n, MojoList * acc)`). `first_negative` in
`params/21_early_returns.py` is also a list. So the reference is correct and the defect is only in
the self-hosted binary. The chain that gives the reference its answer:

1. `_static_arg_container` (module_gen.py, nested in the contract-rounds setup near line 21879)
   records `_param_container_obs['digits']['acc'] = {'MojoList *'}` from the literal `[]` call sites.
   Measured: `OBS {'digits': {'acc': ['MojoList *']}, ...}`.
2. `_param_noncontainer_obs['digits'] = {'n'}` only (the `n` argument is an int), so `acc` is not in
   the contradiction set. Measured: `NC {'digits': ['n']}`.
3. `_gmh_resolve_param_containers` (module_gen.py ~13084) turns the unanimous set into
   `_param_container_types['digits']['acc'] = 'MojoList *'`.
4. `_gmh_reconcile_param_container_kinds` (module_gen.py ~12444, the `for _fn in _pct` loop near
   12502) writes it into `_inferred_param_types['digits']['acc']`. Measured: this is the FIRST
   point where `_inferred_param_types['digits']['acc']` becomes a container (traced with
   sys.settrace on the reference run).
5. `funcs_shared._param_ctype` reads it through `_inferred_param_entry` and the definition and the
   prototype both get `MojoList *`.

### The two int64_t defaults this chain has to beat

- **Default site A, the one the doc asks for:** `funcs_shared._param_ctype` (funcs_shared.py ~738).
  When `_inferred_param_entry` is empty it falls to `gen._resolve_type(None)`, which is `int64_t`.
  Before step 4 runs, `acc` is exactly this case. Measured for `acc`: `_param_ctype` returns
  `int64_t` for `sum_to` (which has a literal `0` default and no container call sites) and
  `MojoList *` for `digits`.
- **Default site B, a veto that declines the container:** `_gmi_apply_call_site_param_evidence`
  (module_gen.py ~259-460). In the `cur is None` arm it skips container ctypes
  (`if not (is_bytes or is_cstr or is_double): continue`). That veto is deliberate, for `f(2.5)`
  alongside `f([1, 2])` (its own comment). The reference reaches MojoList through the observation
  path (steps 1-4), not through this arm, so this site is probably not the self-host defect. The
  fix should not loosen it without a case that needs it.

### What is still unknown (the next round must establish this first, on the self-hosted binary)

Steps 1-4 are the only places where the self-hosted binary can differ, because the reference
produces the right answer through them. Which one is missing is NOT known. The self-host notes
in the code list the known shapes that break here: a nested-closure capture of a dict that is
assigned after the closure is defined (`_fn_by_name`, `_static_arg_int`), a `for k, v in d.items()`
tuple unpack, and a `.get()` miss that returns the shared box.

### Plan for the next round

1. Integrator or next worker: `SELFHOST_PROBE_DEBUG=1 python3 tools/memcap.py --limit-gb 30 -- python3
   tools/selfhost_probe.py build <dir>`, then `python3 tools/memcap.py --limit-gb 24 -- python3
   tools/selfhost_probe.py probe <dir> -v tools/pydiff_corpus/funcs/32_recursion_accumulator.py`.
   The `-v` diff shows the `digits` signature line that is wrong.
2. Locate the first step above that disagrees. Use a small probe program in the self-hosted binary,
   not an instrumented reference: the observation for `digits.acc` is the one to read. If step 1
   (`_static_arg_container` for `ListExpr`) returns nothing in the binary, the bug is the
   `isinstance` on `ListExpr`/`TupleExpr` inside the nested function. If step 3 is empty, read the
   `len(_types) == 1` check on the set. If step 4 is missing, read the `for _fn in _pct` loop
   (`_pct` read through `getattr(self, '_param_container_types', None) or {}`).
3. Fix at that step. Add a regression to `test_gir_selfhost_worklist_part9.py`'s neighbour
   coverage only if a reference-path pin exists; the Done-when test is the proof.
4. Then delete this doc in the same commit (`git rm`, then `python3 tools/dangling_doc_refs.py --ratchet`).

Quick-test evidence to keep: the reference output for `digits` is `MojoList *` (the probe above).

### Narrowing from source reading (2026-12-10, worker part9, no build)

- `_static_arg_container` (module_gen.py ~21879) is a nested closure defined BEFORE
  `_fn_by_name: dict = {}` is assigned (module_gen.py ~21960), and it reads `_fn_by_name` in the
  `IdentExpr` arm. That is the closure-capture-before-assignment shape the notes warn about. It is
  a candidate for step 2, but it does NOT explain the literal `[]` call sites: the `SetExpr`,
  `ListExpr`/`TupleExpr` and `DictExpr` arms return before any `_fn_by_name` use. The `digits`
  literal observations therefore come from the arms that do not touch the capture.
- The defect is more likely in the forwarding call `digits(n // 10, acc)`. There `acc` is the
  CALLER's own parameter, so `_static_arg_container` defers to `_param_container_types['digits']`
  (still empty on the first pass). `_gmh_arg_scalar_type` may then give `acc` a scalar type, and if
  `_gmh_is_noncontainer_arg` counts it, `acc` lands in `_param_noncontainer_obs` and the
  contradiction check blocks the container. The reference avoids that only if its scalar answer
  for `acc` is None. Check this first on the self-hosted binary: does `_param_noncontainer_obs
  ['digits']` contain `acc` there?
- Still unverified: none of the above has been run. Establishing it needs the self-host build
  (`tools/selfhost_probe.py build`, about 15 min and 10 GB), which the integrator runs.

### Second source reading (2026-12-10, worker part9-2, no build): the forwarding hypothesis is narrowed

Checked the call-site recorder for `digits(n // 10, acc)` in `mojo/backend_gimple/module_gen.py`
(the loop near line 22380-22430; `_static_arg_container` ~21879; `_gmh_is_noncontainer_arg`
~13028; `_gmh_arg_scalar_type` ~12609):

- `acc` (an `IdentExpr`, the caller's own untyped parameter) reaches `_gmh_is_noncontainer_arg`
  as a word (`int64_t`) scalar type. That counts as a non-container ONLY when the name is in
  `self._confident_scalar_locals[caller]`, and a parameter is never a confident scalar local. So on
  the reference path `acc` is not recorded in `_param_noncontainer_obs['digits']`. The doc's
  candidate therefore holds only if the self-hosted binary puts `acc` into
  `_confident_scalar_locals['digits']`. That is the first thing to read in the binary's
  `_param_noncontainer_obs` / `_confident_scalar_locals`.
- `n // 10` (a `BinOp`) has no arm in `_gmh_arg_scalar_type`, so its scalar type is None and
  `_gmh_is_noncontainer_arg` returns False at its `if not st` guard. It does not record `n` as
  non-container through this path. The arm that would call `a.name` on a non-identifier is
  therefore not reached for it.
- The `_static_arg_container` `IdentExpr` arm for `acc` returns None on the first pass (the
  caller's `_inferred_var_types` entry for `acc` is a word, not a container, and
  `_param_container_types['digits']` is still empty), so the forwarding call contributes nothing to
  `_param_container_obs`. This is the intended silence, not the defect.

Still not established: whether any of this differs in the self-hosted binary. The next round must
run the probe in the Plan above and read `_confident_scalar_locals['digits']` and
`_param_noncontainer_obs['digits']` first.
