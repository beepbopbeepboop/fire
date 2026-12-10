# CODEGEN: an IMPORTED decorator that returns a scalar is not refused — the compiled binary jumps to it (exit 138)

Measured 2026-12-10 on master `df089d460`.

`_gmi_refuse_scalar_decorator_rebind` refuses a decorator whose inferred return
is not callable (`int64_t`/`double`/`_Bool`/`char *`) — but only when the
decorator names a def in the SAME module. An imported decorator is explicitly
left "unrefused, not proven correct", and now that both imported spellings
rebind (`from mod import scalar` before this round; `import mod` +
`@mod.scalar` with it), the refusal gap is what the call site hits.

## What I ran

`mod.py`:

```python
def scalar(f):
    return 99
```

`main.py`, compiled with `gimple_codegen._run_pipeline(..., do_imports=True)`,
then `gcc -fgimple`, then run, with CPython on the same text:

```python
import mod          # `from mod import scalar` behaves identically

@mod.scalar
def step(x):
    return x + 1

print(step(7))
```

## What I saw

```text
CPython                     : TypeError: 'int' object is not callable   (exit 1)
compiled                    : no output, exit 138 (SIGBUS)
```

The rebinding `step = mod.scalar(step__undecorated)` stores the integer `99`
in the module global and `_global_func_value_names` marks the name a function
value, so the call site calls through `99` and the process dies on the load.
With no call site at all (`print(step)`), the same program prints
`<function step at 0x63>` where CPython prints `99` — the same missing refusal,
without the crash.

The identical program with the decorator defined in the SAME module is
correctly refused at compile time:

```text
decorator 'deco' on 'step' returns int64_t (not callable), so 'step' is
rebound to a scalar; ...
```

## Exact next step

Extend the refusal to the imported spelling, driven by a type rather than by
the name:

- `module_loader.get_symbol_type(module, name)` is NOT usable as-is for this:
  it raises `Only stdlib and test imports supported` for an ordinary sibling
  module, and its export value is the symbol's type, not its RETURN type.
  Measure first what the export carries for a function symbol (and whether the
  inline `do_imports=True` compile already has the defining `FunctionDef`
  available, in which case the same inference the same-module check uses can
  answer for it).
- The link-mode path compiles the defining module as a separate translation
  unit and has no `FunctionDef` in hand, so decide explicitly whether the
  refusal is inline-path-only (refuse there, leave link mode unrefused and say
  so) or whether the export table must start carrying return types.
- Test: `test_gimple.py` case that compiles both spellings and expects the
  compile to raise `returns int64_t (not callable)`; the same-module cases
  (`scalar_decorator_rebind_is_refused`,
  `scalar_decorator_factory_rebind_is_refused`) are the pattern.
