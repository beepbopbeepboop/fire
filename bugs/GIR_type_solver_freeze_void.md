# GIR/tsolve: a resolved `none` answer freezes `void` at an import-cycle back-edge — a `conflict` ledger row against the measured word, and a report row that promises an adoption the backend refuses

Found 2026-12-09 while fixing the absorbed-unknown `void` freeze
(`bugs/GIR_type_solver.md`, Status 2026-12-09, `test_import_cycle_sigs.py` case
`voidfreeze`). That fix made the solver DECLINE (`bot`) when an unknown operand
dominates a join; this is the other half of the `void` problem: a function whose
`none` answer is DECIDED still freezes `void`, and the freeze conflicts with the
backend's own contract. Not fixed in that round for the two reasons at the end.

## What was run

A three-module import cycle (`a` imports `b`, `b` imports `a`, `main` imports
`a`), with the definer returning a None-valued EXPRESSION:

```python
# a.py
import b
def sorter(items):
    return items.sort()
def run():
    return str(b.use([1, 2]))
# b.py
import a
def use(items):
    return a.sorter(items)
```

`fire.py build` with `FIRE_TSOLVE_LEDGER`:

```
early a.sorter void
shadow b.use solver=void measured=int64_t
conflict a.sorter early=void measured=int64_t
summary early=1 conflict=1 undecided=0 shadow=1 adopted=0
```

The solver's `none` answer is CORRECT at the source level (`list.sort()` returns
None); it lowers to `void` (`mojo/tsolve/lower.py`, §2.4 of the roadmap), and
`_early_return_decision` (`mojo/backend_gimple/emit_funcs.py`) freezes that
ctype with NO disagreement check — so the definition is emitted `void` where the
backend's own measurement says `int64_t`, and the S1 acceptance ("no conflicts",
`bugs/GIR_type_solver.md` Done-when) and the precision fix's `conflict=0`
invariant are violated by a program the solver answered correctly.

## The backend's actual contract (measured, no cycle, solver making no decision)

```python
def nothing():          # no return statement at all
    pass
def alsNothing():       # an explicit return whose value is None
    return None
```

- `nothing` is emitted `void nothing (void)` — the backend measures VOID.
- `alsNothing` is emitted `int64_t`, body `_t1 = 0LL; return _t1;` — the backend
  measures the BOXED WORD for a function with a return statement.
- A call site that uses a void function's result as a value boxes none
  (`x = nothing()` → `mojo_box_none()`), but a void call in a RETURN position
  fabricates `0` (`return a.sorter(items)` → `_t4 = 0`).

So `void` is the backend's answer only for a function with NO return statement;
an explicit `return` (even `return None`) yields the word. The solver's single
`NONE` kind cannot tell the two shapes: both the explicit `return None` flow and
the fall-off-the-end flow (`summarize.py`: `_terminates(node.body)` false →
`const_term(sty.NONE)`) land as `none`, and §2.4 lowers `none` → `void` — which
matches the fall-off shape and conflicts with the explicit-return shape.

## Second symptom: the report mislabels these rows

`tools/tsolve_report.py::classify_mismatch` classifies solver-`void` vs backend
`int64_t` as REFINED ("S3 adopts the solver's") — but the backend never adopts
`void`: `_return_disagreement('void', 'int64_t')` is `conflict`
(`_is_boxable_ctype('void')` is False). After the absorbed-unknown fix the one
remaining REFINED-`void` corpus row is exactly this shape:
`params/39_sorted_copy_vs_inplace.py:sort_and_return` (`return items.sort()`).
A row the report promises S3 will adopt is a row the adoption code refuses —
the label is a trap for the S3 landing.

## Why it was not fixed in the absorbed-unknown round

1. Its end-to-end output wrongness is dominated by
   `bugs/CODEGEN_none_literal_unboxed_positions.md`: the SAME program without
   the cycle prints the same wrong output (`0`/`None` mismatch) with the solver
   making no decision (`early=0 conflict=0`). Fixing this doc alone changes no
   program's output; fixing the None-word doc alone does not remove this doc's
   `conflict` row or the void emission.
2. The fix changes what the solver answers for EVERY None-returning function
   closure-wide (void → word for explicit returns), which moves every back-edge
   decision and every S3 adoption row. Verifying that needs the self-host
   closure ledger (`stage1/fire.ci`, `tsolve-report`), a bootstrap artifact this
   lane may not build — the risk is trading a latent conflict for new
   closure-wide ones, unmeasured.

## Exact next step

1. Measure the backend's rule on the four shapes first (`def f(): pass` → void;
   `def f(): return None` → word; bare `def f(): return` → ?;
   `def f(x): if x: return 1` → word — the last already agrees via `dyn`).
2. Record the distinction in the summary: a `FnSummary` flag (the summarizer
   knows it — the `ReturnStmt` branch vs the `_terminates` fall-off branch in
   `mojo/tsolve/summarize.py`), and make the `none` lowering depend on it:
   explicit return → the boxed word (`int64_t`), pure fall-off → `void`.
   `Solution.ret_ctype` is the one place to decide it (it has the `FnSummary`);
   `tools/tsolve_report.py::build_solver_returns` calls `lower.ret_ctype`
   directly and must agree, and `classify_mismatch` must stop labeling
   solver-void-vs-int64_t REFINED.
3. Re-measure: the cycle probe's ledger must lose the `conflict` row and the
   `early a.sorter void` freeze (it becomes `same`, or an honest word decision);
   `python3 tools/tsolve_report.py --corpus tools/pydiff_corpus` must keep
   CONFLICT 0 and shed the REFINED-`void` row; the self-host closure ledger
   (when the artifact exists) must keep `conflict=0`.
4. Pin: a `test_tsolve.py` row per shape (explicit `return None` → word answer,
   fall-off → `void`, and the wait/decline behavior of the absorbed-unknown fix
   unchanged), plus a `test_import_cycle_sigs.py` case for the cycle probe above
   asserting no `conflict` line and no `early a.sorter void`.

## Done when

The cycle probe above builds with no `conflict` ledger row and no `void` frozen
for a function with an explicit return, the corpus report has no REFINED-`void`
row, and both pins are committed tests.