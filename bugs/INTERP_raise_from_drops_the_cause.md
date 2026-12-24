# INTERP: `raise X from Y` drops the cause, and a program does not find a `.py` module beside it

Two things `python3 fire.py run` does unlike CPython, found while the exceptions
and operators of user classes were compared (2026-12-23).

- `raise E("b") from e` raises the right exception, but `E.__cause__` is
  missing: `RaiseStmt` in `fire_compiler.py` has no field for it, and the parser
  reads the expression after `from` and drops it. Keep it in the node, set
  `__cause__` in `execute_RaiseStmt`, and look at the other readers of
  `RaiseStmt` (`gimple_codegen.py`, `formal/`), which must go on ignoring it.
- `import helper` with a `helper.py` in the directory of the program is a
  ModuleNotFoundError: `fire.py run` looks beside the program for `.mojo` only,
  and CPython puts the directory of the program first in `sys.path`.

Each goes with a case in `test_interp_oracle.py`.
