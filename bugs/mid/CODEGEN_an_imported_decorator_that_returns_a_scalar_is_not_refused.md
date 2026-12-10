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

## Status (2026-12-10): the reported repro is refused; the `.mojoc` case is open

Landed on `work/bug-mid-codegen-an-imported-decorator-th`:

- `_gmi_decorator_pass` records every rebound decorator that names no def in
  scope (`self._gmi_imported_rebinds`).
- `_compile_imported_module` records each parsed module's top-level statements
  in `GimpleGen._imported_module_stmts`, shared into every temp_gen like
  `_module_source_paths`.
- `_gmp_compile_imports` is followed by `_gmi_check_imported_scalar_rebinds`,
  which resolves each recorded decorator through the file's imports
  (`from mod import deco [as x]`, `import mod [as m]` + `@m.deco`,
  `import pkg.mod` + `@pkg.mod.deco`), reads the imported def, and runs the
  SAME verdict the same-module check uses (`_gmi_check_scalar_rebind`).
- Quick tests (`test_gimple.py`): `imported_scalar_decorator_rebind_is_refused`,
  `imported_module_attr_scalar_decorator_is_refused`,
  `imported_aliased_scalar_decorator_factory_is_refused` (all fail before the
  fix: the program compiled), and the negative control
  `imported_pass_through_decorator_still_compiles`.
- Measured: `fire.py build` / link mode also refuses the `import mod` +
  `@mod.scalar` repro, because the sibling is inlined into the link closure and
  is parsed there (`_gmi_check_imported_scalar_rebinds` runs in link mode too).
- The refusal message no longer claims "the compiled path does not apply
  decorators yet"; it now says the rebinding cannot be carried.

Still open: a decorator whose module reaches the compile only as a precompiled
`.mojoc` signature artifact (`_load_mojoc_signatures`, no statements to inline)
has no def in hand, so it stays unrefused and the scalar-return case still
crashes there. The next step is to carry the return type of each exported
function in the `.mojoc` signature, then run the same verdict against that
(the verdict needs the callable/`return f` exemption, so the artifact must
record enough to answer it, not just the return type).

