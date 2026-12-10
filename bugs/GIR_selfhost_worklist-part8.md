# GIR self-host worklist part 8: `*extra` slot padded with 0

Split from `GIR_selfhost_worklist` (hard). In the compiled path, a `*extra` varargs parameter that
receives no arguments (or fewer than the slots reserved for it) is padded with `0`, so the function
sees a spurious `0` element where CPython sees an empty tuple.

Affected corpus program: `params/30_kwargs_dict_collect.py`.

## Goal

Make a `*extra` parameter's slot hold exactly the extra positional arguments, with no padded zero,
so `params/30` prints what CPython prints.

## Acceptance

- `params/30_kwargs_dict_collect.py` is OK under the self-hosted binary.
- A call with no extra positional arguments gives an empty `extra` (length 0), measured in the
  generated code, not inferred.
- The doc names the function that reserves the varargs slots and the line where they are zero-filled.

## Done when

New test `test_gir_selfhost_worklist_part8.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/params/30_kwargs_dict_collect.py`
and asserts verdict OK. It fails when `SELFHOST_OUT` is unset.

## Notes

- Compare with `params/31_varargs_sum.py` (also in the corpus); if it passes, the defect is only in
  the case where `*extra` is combined with keyword collection. Record which.
