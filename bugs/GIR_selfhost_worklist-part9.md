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
