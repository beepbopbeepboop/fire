# CODEGEN: a decorator reached through a PARAMETER (`@h.deco`, `h` a parameter) is silently dropped

Measured 2026-12-11 on master `1d8b7d091`, while assessing the LAND branch
`work/fix-rescue-codegen-decorator-through-an-object-attribute-is` (dropped:
master's `cc213f755` already fixes the assignment-root shapes, more broadly).

The assignment-root shapes are fixed on master and pinned by
`test_gimple.py::test_decorator_through_an_object_attribute_is_applied_at_runtime`
(module and function-local `h = Holder()`, the hand-applied `step = h.deco(step)`
shape, and a second call through the rebound name; a factory root
`h = make()` was also measured working on this tree). The same bug remains
when the root is a function PARAMETER — nobody assigned it in the body, so
`_gmi_decorator_pass` never puts it in `_gmi_instance_names` and
`_gmi_is_rebindable` (`mojo/backend_gimple/module_gen.py`) declines the dotted
decorator.

## What I ran

Through `gimple_codegen._run_pipeline(..., do_imports=True)` -> `gcc` (via
`build_config.find_gcc`) -> run, with CPython on the same text:

```python
class Holder:
    def deco(self, f):
        def wrap(x):
            return f(x) * 2
        return wrap

def outer(h, n):
    @h.deco
    def step(x):
        return x + 1
    return step(n)

print(outer(Holder(), 7))
```

## What I saw

```text
CPython     : 16
compiled    : 8      exit 0   (the decorator was never applied)
```

The rescued branch (`c04a9ad8b`, `_gmi_struct_instance_roots`) does not cover
this either — it collects only `AssignStmt` targets bound to a struct
constructor — so this is not a reason to land that branch.

## Exact next step

1. In `mojo/backend_gimple/module_gen.py`, make the enclosing function's
   PARAMETER names decorator roots for its body: `_gmi_rebind_stmt` recurses
   into a `FunctionDef` body via
   `_gmi_decorator_pass(self, s.body, scope, False)` (line ~6330); add
   `s`'s param names to `self._gmi_instance_names` across that call and
   restore them afterwards (in a `try`/`finally` — the current save/restore
   in `_gmi_decorator_pass` is not exception-safe either). A nested body must
   see an enclosing function's params (closure capture), and a sibling body
   must not see another function's params.
2. Measure first whether the emitted rebinding `step = h.deco(step__undecorated)`
   lowers for an unannotated parameter root (the call machinery must resolve
   `h.deco` on the parameter's type); if it does not, that resolution — not the
   decorator pass — is the blocker to record here.
3. Pin it in `test_gimple.py::test_decorator_through_an_object_attribute_is_applied_at_runtime`
   as a new case beside the existing five, CPython as the oracle (`16`):
   the parameter-root shape above, plus the `self`-root local-def shape inside
   a method if step 2 shows it differs.
