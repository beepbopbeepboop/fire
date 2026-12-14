# CODEGEN self-host build regressed after green (879acb224)

## Symptom

The fleet self-host build was green at `879acb224` (lane a20n253:
exit 0, ladder prints 1, GIR probe identical). On a later base
(`828400795`, lane a20n296) the same fleet-form gb30 build is red:
generation refuses compiling the imported module
`mojo/backend_gimple.emit_calls`, then a 136-error
implicit-declaration family follows in the generated closure and no
self-host binary is produced.

First diagnostic, verbatim (lane a20n296, base `828400795`; the
refusal prints twice, then `Compilation failed:`):

    # ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused

Subsequent gcc diagnostics in the generated closure begin:

    mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
    mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
    mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_resolve.py:4893:10: error: implicit declaration of function 'mojo_middle_resolve_shared__is_none_literal_9f63a2'; did you mean 'mojo_middle_module_shared__gmi_as_str_9f63a2'? [-Wimplicit-function-declaration]

No `mojo_selfhost` binary is produced, so no probe verdict
(`identical` or otherwise) can be taken from such a tree. Sibling
and CAS binaries are never proof.

## Locus

Branch `work/a20n304-codegen-selfhost-build-regressed`.

Measured generation locus in `mojo/backend_gimple/emit_calls.py`:
`_lower_outer_closure_call` binds `full_arg_pairs` both to a list
comprehension headed by the env-struct pair
(`[(f'{ci.env_struct} *', ...)] + arg_pairs`, line 13453) and to
bare `arg_pairs` in the `else` arm (line 13455). The refusal is the
container/tagged-word store refusal in
`mojo/backend_gimple/emit_stmts.py` above that second store: the
name is first declared a `MojoList *` by the comprehension store,
and the `arg_pairs` value reaching the else store is bind-tagged,
while the name is not box-holding (`mixed_box_name` false).

Suspect range `879acb224..HEAD` over
`emit_calls`/`emit_funcs`/`emit_infra`/`module_gen`/`module_shared`
(and neighbours):

- `2e6305b70` (lane a20n274 pydiff-ratchet three binder fixes,
  landed `828400795`): `_pop_spread_param` marks the
  `mojo_dict_pop_tagged` result tagged (`emit_calls.py`);
  `method_measured_ret` seeds unannotated params from
  `_inferred_param_types` (`emit_funcs.py`); `_box_param_call_args`
  leaves already-tagged omitted slots alone (`emit_infra.py`);
  `_helper_ret` hoisted (`emit_methods.py`).
- `be0babcb7` (lane a20n300 reflection-dispatch paren fix,
  `module_gen.py`).
- `c871023c0`, `52c18ea01` (integrator commits touching
  `module_gen.py`), and merges in between.

Which of these (or which merge) first makes the else-arm store
bind-tagged / the comprehension store declare `MojoList *` is not
yet bisected; that is the next step below.

## Next step

1. Cheap repro first: per-module dump of
   `mojo/backend_gimple/emit_calls.py` only (`fire.py --dump`
   style per-module `.ci` + `gcc-mp-15 -fgimple`, inside a gb8
   memslot) to reproduce the `full_arg_pairs` refusal fast. If
   per-module is clean, one fleet-form gb30 build
   (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <out-dir>`,
   no nested memcap). Do not duplicate a full gb30 if a sibling
   lane's running build on a near-current tree has already
   answered.
2. Bisect `879acb224..HEAD` over the suspect files using temp
   worktrees at candidate commits (removed after; test at
   commits, fix forward; never cherry-pick).
3. Fix at the generating lowering (the store that wrongly claims
   the name, or the tagging that wrongly reaches it), with a pin,
   and verify from-tree: build green (or refusal gone), ladder,
   one GIR probe `identical`, named neighbours,
   `python3 tools/suite.py stdlib-syntax` exit 0.

## Done-when

Fleet-form gb30 self-host build from this tree exits 0 and
produces `mojo_selfhost`; the ladder binary prints 1; one GIR
probe run through that from-tree binary reports `identical`;
`stdlib-syntax` exits 0. On that evidence this doc is deleted in
the same commit as the fix and the dangling-refs ratchet is kept
at zero NEW citations (no file may cite this doc by path after
deletion).

## Status (2026-12-14, a20n304 round 1) — bounded fix landed; fleet build confirmation pending

Branch `work/a20n304-codegen-selfhost-build-regressed`. Doc filed
first in `799c942d9`; fix in `b4c7e0669`. Verdict this round:
partial (refusal fixed at the generating scan, pin and neighbours
green; the fleet gb30 confirmation was still queued behind sibling
lanes' builds at the time of writing — see Remaining).

### Cheap repro (measured, gb8 memslot, peak 0.8 GB)

`fire.py --dump mojo/backend_gimple/emit_calls.py` on the pre-fix
tree reproduces the refusal verbatim at `_lower_outer_closure_call`
line 13455 (and a twin in `_lower_closure_call`). The same
per-module dump at `879acb224` refuses identically (line 13447):
the scan gap below is latent at the green baseline and the fleet
closure's cross-module tables masked it there. A closure-lite
vehicle (`--dump-full` of a tiny entry importing `gimple_codegen`)
also refuses at `879acb224`, so neither cheap vehicle can isolate
the fleet-context first-bad commit in `879acb224..HEAD`; the fleet
build was green at `879acb224`, red at `828400795` (a20n296) and
red on the divergent `72a82f290` base (a20n280, pre-`2e6305b70`
line numbering), so the masking difference was lost on those
histories without isolation to a single suspect hash
(`2e6305b70`, `52c18ea01`, `c871023c0`, `be0babcb7` remain the
candidate set, now moot for this locus if the fleet build below
goes green).

Instrumenting the refusal site measured the state at the
`full_arg_pairs = arg_pairs` store: `arg_pairs` is declared
`int64_t` (box-holding), its read temp is bind-tagged, and
`tagged_mixed_name(gen, 'arg_pairs')` is True — but
`tagged_mixed_name(gen, 'full_arg_pairs')` was False, and
`mixed_scalar_locals`/`mixed_value_locals`/`boxed_param_names`
all False for the target. The twin refusal in
`_lower_closure_call` (`arg_pairs = _star_pairs`, `_star_pairs`
None-beside-mixed-call) has the same shape one hop shorter.

### Fix (`b4c7e0669`, `mojo/backend_gimple/emit_infra.py`)

`tagged_mixed_name`'s Ident and `iter()` arms now also ask
`tagged_mixed_name` on the copy source (a copy of a tagged-mixed
name is a tagged binding: the source's reads are bind-tagged
because the source keeps the box), with a `_seen` guard against
copy cycles. This is the generating scan both refusal sites ask
through `mixed_box_name`; no source-level workaround in
`emit_calls.py`, and `emit_stmts.py`'s refusal is unchanged.

### Verification (measured this round)

- Per-module dump of `emit_calls.py`: exit 1 (refusal) before,
  exit 0 after, 40 MB `.ci`, peak 0.9 GB (gb8 memslot).
- Pin `test_codegen_mixed_kind_local.py`: 13/13 PASS, incl. new
  in-process probes (copy of a tagged-mixed name, two-hop copy,
  ordinary source unclaimed, copy cycle terminates) and a compiled
  list-or-None copy case. Direct run and suite job
  `codegen-mixed-kind-local` PASS.
- Neighbours via suite: `reg-tagged-container-corpus` PASS,
  `reg-tagged-mixed-readsites` PASS (3/3 with the pin job).
- `python3 tools/suite.py stdlib-syntax`: PASS, exit 0 (peak
  4.5 GB).

### Remaining

Fleet-form gb30 build from this tree (`tools/memslot.py --gb 30
--minutes 60 -- tools/selfhost_probe.py build <out-dir>`, no
nested memcap), then ladder prints 1 and one GIR probe
`identical` through that from-tree binary; only then delete this
doc in the confirming commit and keep the dangling-refs ratchet
at zero NEW. If the fleet build instead stops at a different
locus (the downstream implicit-declaration family was measured
only behind this refusal; a `ClosureLoader` pair was also
reported by a20n280), that locus is the next doc, not a silent
pass.
