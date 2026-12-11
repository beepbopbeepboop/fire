# GIR self-host worklist part 9 part 3: print the parameter-container chain

Split from `bugs/hard/GIR_selfhost_worklist-part9.md` (parts 1 and 2 landed earlier: `42900519d`,
`8d81be0ff`).

## Goal

Make the four steps that give an untyped list parameter its container type observable, so the
reference and the self-hosted binary can be compared step by step. The self-host defect for
`digits.acc` and `first_negative.items` is not yet located, and it cannot be located without this
output. This part adds the output. It does not fix the defect.

## The four steps (from the parent doc, measured on the reference path)

1. `_param_container_obs[fn][param]`: the container kinds observed at call sites.
2. `_param_noncontainer_obs[fn]`: the parameter names observed as non-container.
3. `_param_container_types[fn][param]`: the unanimous container kind, from
   `_gmh_resolve_param_containers`.
4. `_inferred_param_types[fn][param]`: the value written by
   `_gmh_reconcile_param_container_kinds`.

All four are attributes on `self` (the compiler instance) set in `mojo/backend_gimple/module_gen.py`
(`self._param_container_obs`, `self._param_noncontainer_obs` near line 23119-23129; the others by
the resolver and reconcile functions near lines 12444 and 13084).

## Acceptance

- With the env var `GMH_PARAM_CHAIN=digits:acc` set, `python3 fire.py --dump-full` on
  `tools/pydiff_corpus/funcs/32_recursion_accumulator.py` writes exactly one stderr line
  `PARAM-CHAIN digits.acc container_obs=... noncontainer_obs=... container_types=... inferred=...`
  for the pair. On the reference path its values are `container_obs=['MojoList *']`,
  `noncontainer_obs=['n']`, `container_types='MojoList *'`, `inferred='MojoList *'`.
- With the env var unset, no `PARAM-CHAIN` line is printed and the generated `.ci` is byte-identical
  to the output before the change (the trace is off by default and changes nothing).
- The same env var works on the self-hosted binary (the integrator runs it after this part lands).
  The integrator diffs the two lines and records in the parent doc the first step that differs.
  That step is the target of the NEXT part, which is not filed here: its fix is not known until this
  output exists.

## Done when

Quick test: `test_gir_selfhost_worklist_part9_part3.py` (reference path only, no self-hosted binary,
about 2 s). Run it with:

    python3 tools/memslot.py --gb 8 --label part9-part3 -- python3 test_gir_selfhost_worklist_part9_part3.py

It FAILS today (the trace does not exist yet: "0 != 1 ... expected one 'PARAM-CHAIN digits.acc' line").
It passes when the trace prints the one line with the four expected values.

## Notes

- Keep the trace env-gated and read-only: it reads the four tables and writes to stderr, and it must
  not change any table or any emitted C. That is what the byte-identical check above pins.
- The self-host compiles its own source, so the trace code must stay inside the forms the self-host
  already compiles (no new try/except in a method whose signature inference another method depends
  on; see the self-host notes in `MEMORY`). The integrator's self-host build is the check for that,
  not this part's quick test.
- Do not change `_gmh_is_noncontainer_arg`, `_static_arg_container` or any `.get(k, ())` site in this
  part. Earlier rounds of the parent doc considered a `.get`-default rewrite; source reading ruled it
  out, and it is a guess the trace is there to replace.
