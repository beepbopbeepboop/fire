# CODEGEN: a captured bool-literal match subject prints as int (`1`, not `True`)

## Symptom

```python
def f():
    match True:
        case v:
            print("cap", v)
        case _:
            print("rest")
f()
```

- Interpreter (`python3 fire.py run`): `cap True`.
- Compiled path: `cap 1`.

The arm selection is right (the capture binds and runs); only the
captured value's type evidence is lost, so its repr is the int word.

## Measured (2026-12-13, this worktree)

Reference-compiled (`test_gimple_runner.compile_mojo_to_gimple_exe`)
vs the interpreter:

- `match True: case v: print(v)` -- compiled `cap 1`, interpreter
  `cap True`.
- `match b: case v: print(v)` with `b` a parameter or a bool local --
  compiled `cap True` (correct): the declared `_Bool` type travels.
- `print(True)` and `b = True; print(b)` -- compiled `True` (correct):
  those paths keep the BoolLiteral node's own type evidence.

Pre-existing, not introduced by the comptime-match fast-path fix
(the capture-over-a-constant-subject bug filed 2026-12-13 and fixed
in the same round): before that fix the lone-capture spelling fell
through the fast path into the same runtime lowering and printed `1`
as well; the fast path merely masked the literal subject by guessing
the wildcard arm whenever a wildcard case followed.

## Mechanism

`_lower_BoolLiteral` (`mojo/backend_gimple/emit_exprs.py:422`) returns
the plain-int evidence `('int', '1')`. The match runtime lowering
(`_gen_stmt_MatchStmt`, `mojo/backend_gimple/emit_stmts.py`) declares
the capture variable with the subject's lowered type (`subj_type`), so
a literal bool subject's capture is an `int` local holding `1`, and
`print` reprs it as an int. A bool parameter/local subject instead
arrives with its declared `_Bool` type, which is why those spellings
print `True`.

Note this is the type-evidence half only: the subject MATERIALIZATION
(`subj_v not in gen.var_types` -> `_new_val`) is what made the literal
subject readable at all (the pre-fast-path-fix lowering re-read the
literal text `7`/`1` as an undeclared variable). Do not "fix" this by
changing `_lower_BoolLiteral`'s evidence globally without measuring
the blast radius -- every bool literal in every expression takes that
type.

## Exact next step

1. In `_gen_stmt_MatchStmt`'s capture arm, when the subject node is a
   `BoolLiteral`, declare the capture with the bool type the bound
   locals carry (`_Bool`), and materialize the subject word into that
   type (the existing `subj_v` materialization copy is the place).
   Measure first that `print` of an `_Bool` local holding the literal
   word answers `True` (the parameter-subject shape above says it
   does).
2. Pin next to `test_match_comptime_fastpath.py`: the program above
   expects `cap True`; guards are the int-literal capture (`cap 7`),
   the bool parameter/local captures (`cap True`, already correct),
   and a bool-literal subject with a guard on the capture.
3. Byte-compare generated C outside the bool-literal-subject shape.
