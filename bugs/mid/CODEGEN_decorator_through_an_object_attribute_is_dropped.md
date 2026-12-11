# CODEGEN: a decorator reached through an object attribute (`@h.deco`) is silently dropped

Measured 2026-12-10 on master `df089d460`.

Applying a decorator imported from another module was fixed on master
(`from mod import twice`, `import mod` + `@mod.twice`, and the dotted
`import pkg.mod` + `@pkg.mod.twice` spelling, pinned by `test_gimple.py`'s
`decorator_from_an_imported_module_is_applied_at_runtime`). The same
module-attribute spelling works when the ROOT is an imported module, and only
then: `_gmi_is_rebindable` asks whether the dotted name's first component is in
`_gmi_imported_names`. A decorator reached through any other attribute is left
on the `def`, so the compiled binary calls the UNDECORATED function.

## What I ran

`.tmp`-scratch copy of this program, through `gimple_codegen._run_pipeline(...,
do_imports=True)` -> `gcc -fgimple` -> run, with CPython on the same text:

```python
class Holder:
    def deco(self, f):
        def wrap(x):
            return f(x) * 2
        return wrap

h = Holder()

@h.deco
def step(x):
    return x + 1

print(step(7))
```

## What I saw

```text
CPython     : 16
compiled    : 8      exit 0   (the decorator was never applied)
fire.py run : 16     (the interpreter resolves a dotted decorator as an
                      attribute since 2026-12-10, so the two engines now
                      DISAGREE here and the compiled side is the wrong one)
```

`_gmi_is_rebindable` answers False for `_gmi_decorator_path = ['h', 'deco']`
because `h` is not an imported name, so `_gmi_rebind_stmt` keeps the decorator
on the def and emits no rebinding.

## Why this was NOT fixed with the imported-decorator change

The rebinding it would have to emit, `step = h.deco(step__undecorated)`, is
itself wrong on the compiled path TODAY, with no decorator involved —
measured on the same tree:

```python
class Holder:
    def deco(self, f):
        def wrap(x):
            return f(x) * 2
        return wrap

h = Holder()

def step(x):
    return x + 1

step = h.deco(step)

print(step(7))
```

CPython prints `16`; the compiled binary prints `8`, and the same is true for
the function-scope variant (`h` local to `outer`) and for a `@staticmethod`
reached through an instance. So the blocker is the method-returning-a-closure
value path, not the decorator pass: teaching the decorator to rebind through
`h.deco` would only route the wrong answer through one more call.

## Exact next step

1. Fix the plain shape first: a global (and a function local) bound to a
   method call that RETURNS a closure should hold a `MojoBoundMethod *` value
   and be callable. The closure-value typing that already works for
   `f = outer(3)` (`_global_func_value_names`, `_lower_IdentExpr`'s
   closure-value branch) and for the decorator rebinding is what this needs to
   reach; measure where `step = h.deco(step)` loses the value type (it prints
   the UNDECORATED answer, so the rebinding is being dropped or typed as the
   function's own symbol, exactly the `_func_csym`-resolves-the-bare-name shape
   `COMPILE_FAIL_decorator_application_dropped` was about).
2. Only then extend `_gmi_is_rebindable`: a dotted decorator whose ROOT is a
   module-scope binding holding a struct/instance (rather than a module) is
   rebindable, and `_gmi_rebind_stmt` emits the same `h.deco(...)` call it
   already builds from `_gmi_name_expr`. The `int64_t` cast that
   `_rb_imported_applied` applies to imported decorators is the imported-module
   answer; a method-returned closure needs whichever type step 1 establishes.
3. Pin it in `test_gimple.py` next to
   `decorator_from_an_imported_module_is_applied_at_runtime`, with CPython as
   the oracle (`16`), plus the plain `step = h.deco(step)` shape as its own
   case so the two cannot diverge again.

## Status (2026-12-10)

Landed on this branch (uncommitted at time of writing, committed with this note):

- `module_gen.py`: `_gmi_split_self_rebound_defs` lowers a def rebound by hand
  in the same statement list (`step = h.deco(step)`) to the decorator shape
  (`def step__undecorated`, `step = step__undecorated`, then the rebinding).
- `module_gen.py`: `_gmi_is_rebindable` accepts a dotted decorator whose root
  is bound by a plain assignment in the current or an enclosing scope
  (`@h.deco` with `h = Holder()`), tracked by `_gmi_decorator_pass`.
- `test_gimple.py`: `decorator_through_an_object_attribute_is_applied_at_runtime`
  covers module-scope attribute, hand-applied, hand-applied called twice, and
  function-local attribute and hand-applied shapes, CPython as the oracle.

Verified: each of the five cases was compiled through `_run_pipeline` +
`gcc -fgimple` standalone and matched CPython (`16`) with this code. Before
the change, the module-scope attribute and hand-applied shapes printed `8`.

Not verified: the full `test_gimple.py` run. A background run was stopped by
its time limit before printing a result, so the new test has not yet run
inside the file. This doc is kept until that run passes; then delete it.

Not covered: a decorator reached through an object that is NOT bound by a
plain assignment at module or enclosing function level (e.g. a parameter or
attribute of another object), and a decorated def that is also hand-rebound.
