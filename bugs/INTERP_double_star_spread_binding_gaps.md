# INTERP: the call-site `**` spread binding skips CPython's mapping and duplicate-key rules

Found while measuring the `**dict` spread family for `bugs/hard/GIR_selfhost_worklist-part2-part4.md`
(it is NOT that bug: that doc owns the COMPILED binder, whose side of these shapes is fixed there
as of 2026-12-11 -- non-mapping operands now raise the compiled engine's TypeError too). The
INTERPRETER (`python3 fire.py run`, myinterpreter.py) still answers three of the family's shapes
differently from CPython. All measured 2026-12-11 in this worktree, same program shape unless
noted (`def add3(a, b, c): return a + b + c`):

| call | CPython | `fire.py run` (interpreter) | compiled (after the part2-part4 fix) |
|---|---|---|---|
| `add3(**"ab")`, inside `except TypeError` | prints the caught line, rc=0 | **uncaught**: `_BoundExceptionText` "dictionary update sequence element #0 has length 1; 2 is required" -> rc=1 | `TypeError` caught, rc=0 |
| `add3(**[1, 2])`, inside `except TypeError` | `TypeError: Value after ** must be a mapping, not list` | `TypeError` caught but the message is **"object is not iterable"** | `TypeError` caught; uncaught text matches CPython exactly |
| `add3(**{"a": 1, "b": 2}, **{"a": 9, "c": 3})` | `TypeError: ...got multiple values for keyword argument 'a'` | ~~prints `14`~~ **FIXED 2026-12-11**: `TypeError` (raised by the `**` arm of `eval_CallExpr`) | ~~prints `14`~~ **FIXED 2026-12-11**: `TypeError` (`mojo_dict_union_spread`) |

## What was run

    python3 .tmp/interp_gap1.mojo   # the three programs above, via fire.py run and via python3
    (the battery scripts are scratch; the shapes are the three rows of the table)

`fire.py run` on `add3(**"ab")` wrapped in `except TypeError` exits 1 with the traceback: the
exception the interpreter raises is NOT a TypeError, so a program that catches CPython's error
does not catch this one -- the same class of defect as the unexpected-keyword-silently-dropped
bug (fixed on master 2026-12-10 by the codegen+interp "unexpected keyword argument raises
TypeError" landing, `test_dict_spread_unexpected_key.py`; that doc is deleted there). These
shapes are not covered by it and not by any other doc -- searched `bugs/` for "must be a
mapping", "multiple values", "object is not iterable" before filing.

## Where it comes from (read, not yet fixed)

`myinterpreter.py`'s `eval_CallExpr` call-site unpacking (~line 11239 on this tree):

    elif isinstance(arg, N.UnaryOp) and arg.op == '**':
        kwargs.update(self.eval_expr(arg.operand))

`dict.update` on a non-mapping is where the wrong exception comes from: a STRING operand
iterates characters and `update` rejects each one-element piece (ValueError, not TypeError); a
LIST operand raises "object is not iterable" from its elements; and `update` has no duplicate
rule at all, so two spreads merge last-wins where CPython raises "got multiple values for
keyword argument".

## Exact next step

In that arm (or a small helper beside it), before `update`:

1. Evaluate the operand; if its runtime value is not a dict, raise
   `TypeError(f"Value after ** must be a mapping, not {type_name}")` with CPython's type name
   (`list`, `str`, `int`, ...) -- the compiled path's static message text is the model
   (`emit_calls._try_lower_call_with_dict_spreads`'s non-mapping arm, 2026-12-11).
2. For duplicate keys across spreads: CPython raises
   `TypeError(f"{func}() got multiple values for keyword argument '{k}'")` -- the interpreter
   already phrases this error for the positional/keyword collision in `MojoFunction._invoke`
   (master's binding work); reuse its wording. A per-key `if _k in kwargs` test before each
   update piece answers it; keep plain loops (this file is self-hosted).
3. Pin with the three programs above in a new `test_interp_double_star_spread_binding.py`
   (fire.py run vs CPython, stdout + exit code), next to the other interp-binding tests.

Row 3 is DONE (2026-12-11, both engines in one change, as this section asked): the interpreter
checks each key of a further spread against the accumulated kwargs, and the compiled binder folds
through `mojo_dict_union_spread`. Rows 1 and 2 remain open (operand-type TypeErrors).