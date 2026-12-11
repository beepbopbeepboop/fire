# GIR self-host worklist part 9 part 1: `_param_ctype` reads the call-site container evidence itself

Split from `GIR_selfhost_worklist-part9` (hard). An unannotated parameter's C type is resolved by
`funcs_shared._param_ctype` (mojo/middle/funcs_shared.py:738). When `gen._inferred_param_types`
has no entry for it, that function falls straight to `gen._resolve_type(None)`, which is `int64_t`.
The call-site container evidence (`gen._param_container_types`) is only applied later, by the
reconcile pass `module_gen.py` ~12776 (`funcs_shared.param_binding_ctype`). So the answer depends on
that pass having run and written `_inferred_param_types` first. On the reference path it does; the
self-hosted binary does not reach that answer (see the parent doc's Status), so the parameter keeps
the `int64_t` default. This part makes `_param_ctype` consult the same evidence at the point it
picks the default.

## Goal

For an unannotated parameter with no usage-inferred type (`_inferred_param_entry` empty), the
parameter's C type comes from its unanimous call-site container evidence
(`gen._param_container_types[fn][pname]`, a list/set/dict kind) when one exists, and only then from
`gen._resolve_type(None)`. The rule is the one `param_binding_ctype` already applies; this part makes
the signature resolver use it directly, not only in a later pass.

## Acceptance

- A unit-level call to `_param_ctype` for an unannotated `digits(n, acc)`-shaped parameter, with
  `_param_container_types` holding `{'digits': {'acc': 'MojoList *'}}` and no `_inferred_param_types`
  entry, returns `MojoList *`, not `int64_t`.
- Annotated parameters, parameters with a usage-inferred type, and parameters with a scalar or
  conflicting call-site answer keep their current C type (the evidence is only consulted when the
  type is the bare default).
- The same rule is used by `param_binding_ctype`: do not keep two copies of the container test. Move
  the check into one helper that both call.

## Done when

Test: `test_gir_selfhost_worklist_part9_part1.py` (new, at the repo root, added by this part).
Command: `python3 test_gir_selfhost_worklist_part9_part1.py`

The test must fail before the change (the stub returns `int64_t`) and pass after it. It needs no
self-hosted binary and no build; it builds a minimal stand-in `gen` carrying only the attributes
`_param_ctype` reads, plus a `gimple_ctypes.FunctionDef`-shaped node with `name`, `param_defaults`
and `body`. Check the attributes `_param_ctype` touches before the call (run it once with the stub
and read the AttributeError, if any) and stub only those.

## Notes

- This part does not prove the self-hosted binary is fixed. That is the integrator's probe (parent
  doc, Plan step 1), run after this lands, and it is the parent's
  `test_gir_selfhost_worklist_part9.py` that carries the final acceptance.
- `_param_ctype` is called on the hot signature path. Keep the new check a dict-presence test, not
  a `.get(k, {})` chain, per the self-host idiom notes in `_inferred_param_entry`.
- Leave `_gmi_apply_call_site_param_evidence`'s container veto (module_gen.py ~259-460) alone. The
  parent doc records it as deliberate for the `f(2.5)` / `f([1, 2])` case.
