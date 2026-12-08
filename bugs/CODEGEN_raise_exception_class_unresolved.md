# CODEGEN: `raise Cls(...)` emitted as a call on an unresolved name

Filed 2026-12-03 from the `fire.py` whole-closure build. Not reproduced yet.

## Symptom

```
mojo/driver.py:181:21: error: expected expression before '(' token
  181 |             raise _OptionalUnitFailed(
...
mojo/driver.py:184:1: error: invalid argument to gimple call
<<< error >>>
mojo_exc_obj_set (<<< error >>>);
```

The same shape at `mojo/myinterpreter.py:8410`: `raise ReturnValue(value, node)` inside
`execute_ReturnStmt`.

## Observations

- In both, the raised class is a bare name, and the lowering produced an expression with no
  callee, so the class name resolved to nothing.
- `driver.py:181` raises from inside a nested function (`fire_driver__compile_optional_unit__build_fn`).
  `myinterpreter.py:8410` raises from a method of `Interpreter`.
- A two-module repro (exception class defined in an imported module, raised in a plain function)
  lowers correctly (`mojo_exc_obj_set ((void *)_t1)` after `_alloc_ReturnValue`). So the trigger is
  one of: raise inside a nested function, a class defined in the same module, or a method. Not yet
  tested.

## Quick test (to add)

Three cases: (a) raise of a same-module class from a nested function, (b) raise of a same-module
class from a method, (c) raise of an imported class from a method. Each must lower to an
allocation followed by `mojo_raise()`.

## Status

### 2026-12-03: filed, not reproduced. Next step: test the three cases above.

### 2026-12-03: not reproduced in the whole closure

The closure this tree produces lowers `raise _OptionalUnitFailed(...)` correctly
(`mojo_exc_obj_set (_tN)` after the allocation), and `fire.ci` contains no `<<< error >>>` text
(that is gcc's own diagnostic rendering). The reported errors may come from a different tree.
