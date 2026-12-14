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
