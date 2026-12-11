# The raise path leaves fresh call-argument temporaries unfreed

Part 6 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc, its raise item
"(b)". Named in the hard doc's Status 2026-12-09e and every later entry as still open.

## Goal

The fresh-argument free that `free_fresh_nonescaping_call_args` performs after a call does not run on the raise path:
when a `raise` is lowered, the temporaries that were fresh call arguments on the way to it are left alive, so the
exception unwind leaks them. Find where a raising call's arguments are freed on the normal return path, and make the
raise path free the same temporaries before the unwind (the exception-stack pop that already exists must run on the same
path; see `bugs/CODEGEN_*` raise notes and `execute_RaiseStmt` in `myinterpreter.py` for the interpreter side, which
needs no change). Confirm first with `compile_to_gimple` on `def f(s): raise ValueError(s[1:4])`-shaped code.

Be careful: the raised value itself may be the fresh temporary. Do not free an argument the exception object keeps.
If it is kept, leave it and say so in the doc.

## Acceptance

- A fresh slice argument to a function that raises is freed on the raise path, and the caught exception still carries
  the right message.
- A fresh argument that the exception object stores is not freed.

## Done when

Test (new): `test_raise_frees_fresh_temp.py` in the repo root.
Command: `python3 test_raise_frees_fresh_temp.py`
Red before the change on the non-stored argument; green after. The stored-argument case is green before and after.

Pins that must stay green: `test_call_arg_nonescaping_frees.py`, `test_statement_call_result_free.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
