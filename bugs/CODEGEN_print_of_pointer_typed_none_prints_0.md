# CODEGEN: `print(x)` of a pointer-typed name holding None prints `0`, not `None`

Found 2026-12-10 while adapting the landing of the None-literal boxing fix
(`_lower_NoneLiteral`, pinned by `test_gimple_none_literal_unboxed_positions.py`).
Pre-existing on that branch's base and unchanged by the fix — filed, not fixed,
because it is a different lowering (the repr of a pointer-typed variable)
from the word-position boxing that fix covers.

## What was run

```python
def align_like(dec):
    args = None
    if isinstance(dec, list):
        args = dec
    print(args)
    print(args is None)
    if args is None:
        return -1
    return len(args)

print(align_like(None))
print(align_like([1, 2]))
```

CPython prints `None`, `True`, `-1`, `[1, 2]`, `False`, `2`.
`fire.py build` + run prints `0`, `True`, `-1`, `[1, 2]`, `False`, `2` —
identical on the pre-fix base and on the fixed tree. Only the first line
differs: `print(args)` where the join declared `args` a container pointer
(`MojoList *`) and the slot holds the NULL spelling of None.

## Why it is (probably) unreachable in practice, and what is expected

The instance that forced the question (`Parser._validate_align_decorators`
in `fire_compiler.py`: `args = None` beside `args = dec.args`) never prints
`args` on the None path — the `head != "align"` guard continues first.
Expected nonetheless: every position that yields a value prints `None`,
as CPython does, including a pointer-typed slot holding its NULL None.

## Exact next step

Find where `print` lowers a pointer-typed operand (the container repr
dispatch in `mojo/backend_gimple/emit_calls.py` / `emit_methods.py`):
a NULL pointer operand should render `None` rather than the integer `0`
its word spelling produces through the int64 repr arm. Pin with the
program above (CPython-vs-binary) next to
`test_gimple_none_literal_unboxed_positions.py`'s `align_like` shape,
which currently asserts only `args is None` and the returns for exactly
this reason. Verify the four-line probe from the deleted
`CODEGEN_none_literal_unboxed_positions` doc still prints `None`×5.

## Done when

The program above prints `None` on the first line from the compiled build,
pinned by a committed test that fails at this doc's HEAD.
