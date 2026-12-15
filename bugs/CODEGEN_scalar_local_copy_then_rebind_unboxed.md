# CODEGEN: a scalar copied from a local then rebound to str is misdeclared (0 -> None, negative -> SIGSEGV, rebound bool -> `1`)

## Symptom

Found while fixing `CODEGEN_bool_copy_then_str_rebind_prints_int` (the
`b = True; v = b` copy is fixed there). Two neighbouring copies from a local
still fail because the copied name contributes no scalar kind to
`mixed_scalar_locals`:

```python
def f():
    n = 0
    v = n
    print("cap", v)   # compiled: `None`, interpreter: `0`
    v = "hi"
    print("v", v)
f()
```

```python
def f():
    n = -3
    v = n
    print("cap", v)   # compiled: SIGSEGV in mojo_print/strlen, interpreter: `-3`
    v = "hi"
    print("v", v)
f()
```

```python
def f():
    b = 5
    b = True
    v = b
    print("cap", v)   # compiled: `1`, interpreter: `True`
    v = "hi"
    print("v", v)
f()
```

Measured 2026-12-15 through `compile_mojo_to_gimple_exe` on this worktree:
`n = 0` -> `cap None\nv hi\n`; `n = -3` -> exit 139; rebound bool ->
`cap 1\nv hi\n`. `n = 7`/`n = 2` happened to print correctly only because
the bare integer word was read by the boxed-print path.

## Mechanism

At the pre-scan, `gen.var_types` is still empty and the local's
`_inferred_var_types` entries are `int64_t` (for `n = 0`/`n = -3`, and for
the int+bool join of `b = 5; b = True`), not `_Bool`. `_mixed_scalar_binding_kind`
therefore returns None for the copy (`_mixed_scalar_int_binding` only accepts
numeric/bool literals, deliberately not the ambiguous `int64_t` fallback), so
the destination is seen as str-only, declared `char *`, and the first print
reads its integer 0 / -3 / 1 as a pointer word.

## Exact next step

Extend the pre-scan with a per-local provable-kind pass: a local whose every
binding is a provably-scalar expression of one kind (literal, signed literal,
a copy of another local already proven that kind, or an arithmetic expression
whose operands are) has that kind, and a copy from such a local contributes
that kind to `_mixed_scalar_binding_kind` (do not trust the ambiguous
`int64_t` fallback for an unknown call result). The `_Bool` copy is already
handled in `_mixed_scalar_binding_kind`; that pass should also cover the
plain int and rebound int/bool local spellings above. Add the three programs
to `test_match_comptime_fastpath.py` (or the mixed-scalar test) and expect
`cap 0\nv hi\n`, `cap -3\nv hi\n`, and `cap True\nv hi\n`.
