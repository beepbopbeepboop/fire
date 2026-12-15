# CODEGEN: an own-module global bool prints as int inside a function

## Symptom

```python
g = False
def f():
    print("direct", g)
f()
```

- Interpreter (`python3 fire.py run`): `direct False`.
- Compiled path: `direct 0` (and `g = True` prints `direct 1`).

The same loss hits every spelling that reads the global from inside a
function: an assignment copy (`v = g; print(v)` prints `0`) and a match
capture over the global (`match g: case v: print(v)` prints `0`). At
module scope the print is correct (`print(g)` at toplevel prints
`False`).

## Measured (2026-12-14, this worktree)

Reference-compiled (`test_gimple_runner.compile_mojo_to_gimple_exe`)
vs the interpreter:

- `g = False` + `print(g)` inside `f()` -- compiled `direct 0`,
  interpreter `direct False`. Same for `True` -> `1`.
- `v = g` copy inside `f()` -- compiled `copy 0`.
- `match g: case v: print(v)` inside `f()` -- compiled `cap 0`.
- Toplevel `print("mod", g)` -- compiled `mod False` (correct).

Found while fixing the bool-literal-subject match repr bug (fixed
2026-12-14, commit 8440cb229; a match subject's bool evidence); the match capture is only one more
consumer of the same missing evidence -- the plain `print(g)` in a
function is already wrong with no match involved, which is why this is
its own doc and not part of that fix.

## Mechanism

Inside a function, nothing records that the own-module global `g`
holds a bool:

- `is_python_bool_expr` (`mojo/middle/exprtypes.py`) answers False for
  the ident: `g` is not in `_bool_valued` (that record is per-function
  state, set by `_record_bool_valued` at bindings in the current
  scope; the module-level `g = False` binding's record does not
  survive into `f()`), it is not a bool parameter, and the
  imported-global arms (`_imported_global_bool`,
  `_imported_alias_global_bool`) cover only names imported from
  ANOTHER module (`emit_infra.py` marks those from the export's
  `py_bool` flag).
- `_quick_type` on the ident answers `'int'`: the own-global type
  table (`_own_global_var_types`) carries the C spelling `int` for a
  global defined by a bool literal (the `'bool' -> 'int'` mapping),
  so the predicate's final quick-type arm is False too, and
  `_lower_IdentExpr` hands back an `int` accessor temp.

At module scope the print answers correctly through the toplevel
path, which is why the defect hides until the global is read inside a
function.

## Exact next step

1. Record own-module bool globals the way imported ones are recorded:
   where a module-level binding's value is a Python bool (the export
   marking that sets `py_bool` for imports is the model), add the name
   to the same evidence `is_python_bool_expr` consults for an ident
   that is not a local (`_imported_global_bool`'s arm, gated on the
   name not being in `var_types` -- a same-named local must still win,
   exactly as that arm already requires). Measure first which
   module-level binding sites define a global's type
   (`module_gen.py`'s global declaration pass) so a later non-bool
   rebind of the global clears the record, mirroring
   `_record_bool_valued`'s propagate-or-clear rule.
2. Pin next to the bool-print tests: `g = False`/`g = True` read
   inside a function (direct print, assignment copy, match capture),
   a same-named local shadowing the global, and a global rebound to
   an int. Expected answers are the interpreter's.
3. Byte-compare generated C outside the own-global-bool shape.
