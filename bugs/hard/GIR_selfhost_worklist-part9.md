SPLIT: GIR_selfhost_worklist-part9-part1, GIR_selfhost_worklist-part9-part2, GIR_selfhost_worklist-part9-part3

Earlier split history (landed, not open): the parameter-container chain trace (part 3) landed as `GMH_PARAM_CHAIN` in `_gmh_trace_param_chain` (module_gen.py), commit `12cae84a2`; its bug doc was deleted with that commit. Parts 1 and 2 landed earlier: `_param_ctype` call-site container kind, `42900519d`; reference-path oracle, `8d81be0ff`. The open work is now in the three parts above, filed in `bugs/` (commit `bbec4c33c`).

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

### Third source reading (2026-12-10, worker part9-3, no build): the lookup idiom is the leading candidate

Still no build, so nothing below is measured. This round looked for the self-hosted-only shape the
doc's chain depends on, rather than re-reading the forwarding call. Two findings:

1. `_gmh_resolve_param_containers` (module_gen.py ~13098-13105) documents, in its own comment, that
   "a miss on the self-hosted path is the shared box, which is truthy, so `or` never supplied the
   empty set", and fixes its own read with membership (`if _callee in ...`). The noncontainer
   recorder does not follow that rule. `_gmh_is_noncontainer_arg` (module_gen.py ~13078) reads
   `(getattr(self, '_confident_scalar_locals', None) or {}).get(_as_str(caller_name), ())` and then
   tests `_as_str(a.name) in _conf`. On the self-hosted path a `.get` miss returns the shared box,
   not the `()` default, so the `in` test runs against the box. Whether that box answers `in` with
   True for an identifier name is the one thing the probe must read. If it does, `acc` is counted
   as a proven scalar, lands in `_param_noncontainer_obs['digits']`, and step 3 refuses the
   container. That matches the observed symptom, and it would also explain why the reference path
   (where `.get` misses return `()`) is correct.
2. The same `.get(name, ())` + `in` idiom appears at three more sites, so one fix at a single site
   would not cover the class:
   - module_gen.py ~22819: `_as_str(a.name) in self._param_elem_mixed.get(caller_name, ())`
   - module_gen.py ~23188: `_as_str(expr.name) in _int_maybe.get(fname, ())` (inside `_expr_may`)
   - module_gen.py ~23249: `pname in _int_maybe.get(callee, ())` (inside `_fl_forwardable`)

Next step, made concrete for the probe run in the Plan above: on the self-hosted binary, print
`type(_conf)` and `'acc' in _conf` at the `_gmh_is_noncontainer_arg` site (or set
`SELFHOST_PROBE_DEBUG=1` and break there in lldb). If the answer is True for `acc`, the fix is to
replace the `.get(key, ())` reads in these four sites with the membership form the resolver already
uses (`if key in table: conf = table[key] else: conf = ()`), and the Done-when test is the proof.
If it is False, the defect is at step 1, 3 or 4 and this idiom is not it; drop this candidate and
keep the plan's order. No compiler change was made in this round, because a change to these four
sites without the probe result would be a guess that the gate cannot tell apart from a real fix.

### Fourth source reading (2026-12-10, worker part9-4, no build): the miss-returns-box claim is narrowed to the `()` default

Checked the runtime-semantics half of the third round's candidate in the GIMPLE lowering. Not a
measurement: the self-hosted binary was not built or probed.

- The GIMPLE path honours a `dict.get` default on a miss. `_ldm_get`
  (`mojo/backend_gimple/emit_methods.py` ~7570-7610) lowers `d.get(k, dflt)` with `default_val`
  as the miss result, and on a MIXED dict it uses one tagged lookup
  (`mojo_dict_get_or_tagged`) with the default boxed by its own kind. So a `.get(k, ())` miss is
  not, by itself, a read of a shared box: the miss value is whatever the `()` literal lowers to.
- The C++ coroutine path (`mojo/backend_gimple/cpp_core.py` ~5579-5599) drops the default
  entirely: it accepts `len(e.args) in (1, 2)` and emits `mojo_dict_get_int(obj, key)` with no
  default. That is a different backend, not the self-hosted GIMPLE binary, so it is not this
  defect, but it is a second, real divergence from the reference semantics and is noted here so it
  is not rediscovered.
- The open question is therefore exactly this: what `lower_expr` produces for an EMPTY TUPLE
  literal `()` used as a default (`_conf`'s fallback in `_gmh_is_noncontainer_arg`), and what
  `'acc' in <that value>` answers in the compiled binary. Empty-tuple lowering is the `TupleExpr`
  arm of `mojo/backend_gimple/emit_exprs.py` (~line 280 and the `TupleExpr` uses near 5105 and
  7059); none of it has been read yet. The next round reads that arm first, then runs the probe to
  confirm, and only then decides between the four-site membership rewrite and dropping the
  candidate.
- Still no compiler change. Verified by reading only; the Done-when test remains the only proof.

### Fifth source reading (2026-12-10, worker part9-5, no build): the `()` default and `in` are sound on paper; the four-site rewrite is weakened

Reading only. The fourth round's open question is answered as far as source reading can answer it.

- `()` lowers to an EMPTY MojoList: `_lower_tuple_literal` (`mojo/backend_gimple/emit_exprs.py`
  ~12911) with no elements calls `mojo_list_new`, so `_conf`'s fallback in
  `_gmh_is_noncontainer_arg` (module_gen.py ~13211) is a registered empty list, typed `MojoList *`.
- `_confident_scalar_locals` is READ in exactly one place (module_gen.py ~13211) and is WRITTEN
  nowhere in `mojo/` (`grep -rn _confident_scalar_locals mojo/` shows only that read and two
  comments). So `getattr(self, '_confident_scalar_locals', None) or {}` is `{}` on both paths, and
  `.get(caller, ())` always takes the `()` default. The recorder therefore never counts ANY name as
  a non-container through this arm. That is a fact about the code, and it would make the
  `acc`-in-`_param_noncontainer_obs` candidate from the third round impossible, unless the
  self-hosted `getattr` or `.get` misbehaves on a miss (the third round's claim, which the fourth
  round narrowed but did not close).
- `'acc' in <MojoList *>` lowers through `_lower_in_impl_values` (emit_exprs.py ~10886) to the
  `ends_in_star` arm, which calls `mojo_in_dispatch_str(container, needle)`
  (`runtime/fire_runtime.c` ~13247). That dispatch checks `mojo_boxed_is_str` first, and that
  predicate excludes every registered container (`mojo_is_registered_list`, ~4796), then the
  registered-list branch answers `mojo_list_contains_str` over zero elements: 0. So an empty
  registered list answers "not in" on the reference reasoning.
- Consequence: the third round's four-site rewrite (`.get(k, ())` to membership) is NOT
  supported by this reading. A `()` default that is a registered empty list cannot answer `in`
  True. Drop that rewrite as the first move. The probe must now be read for steps 1, 3 and 4, and
  for whether `_confident_scalar_locals` is absent or EMPTY-but-typed in the binary (a dict
  assigned nowhere should be unreachable through `getattr`; if the binary sees a non-None box there,
  that IS the defect and the `or {}` guard is the place to look).
- Next concrete step, unchanged in kind: build with `tools/selfhost_probe.py build` (integrator),
  then in the binary print `type(getattr(self, '_confident_scalar_locals', None))` and the
  `digits` entry of `_param_noncontainer_obs` at the `_gmh_is_noncontainer_arg` call site. Those two
  readings decide between step 1 (`_static_arg_container`), step 3 (`len(_types) == 1`), and step 4
  (the `for _fn in _pct` loop).
- Still no compiler change. The Done-when test remains the only proof, and it needs the built binary.
