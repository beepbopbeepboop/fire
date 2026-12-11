# GIR self-host worklist part 7: keyword-argument packing for bare-statement calls

Split from `GIR_selfhost_worklist` (hard). A call used as a bare statement (value discarded) with
keyword arguments is packed wrongly in the compiled path. The minimal repro already exists in the
repo: `test_kwargs_stmt.py` (`my_func(x, b=20)` as an ExprStmt).

Affected corpus program: `funcs/26_kwargs_sorted_items.py`.

## Goal

Make the compiled path pack keyword arguments for a statement-level call the same way it does for
an expression-level call, so `my_func(x, b=20)` as a statement passes `b=20` as the second argument.

## Acceptance

- `funcs/26_kwargs_sorted_items.py` is OK under the self-hosted binary.
- `test_kwargs_stmt.py` still passes on the interpreter.
- The doc records the function in the statement-lowering path that drops the keyword packing,
  and whether the expression-level path already has the correct packing to reuse.

## Done when

New test `test_gir_selfhost_worklist_part7.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/funcs/26_kwargs_sorted_items.py`
and asserts verdict OK. It fails when `SELFHOST_OUT` is unset.

## Notes

- Part 2 of this worklist is a different site (`lower_call_args`, the one-pair path). Do not merge
  the two fixes; if both touch `lower_call_args`, keep this one on the statement path.
- The measured defect class is "keyword arguments on an ExprStmt call"; check the expression-level
  path first so the fix reuses its packing.
