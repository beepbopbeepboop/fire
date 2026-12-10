# `print(e.args)` on a handler-bound exception prints a list, not a tuple

**Status:** open (found 2026-12-09 while fixing
`RUNTIME_except_as_args_attribute_raises_attribute_error`: `e.args` now
resolves, and its elements and length match CPython, but the whole-list repr
does not).

## What

```mojo
def main():
    try:
        raise ValueError("littext")
    except ValueError as e:
        print(e.args)
main()
```

Compiled: `['littext']`. CPython: `('littext',)`. Exit codes agree.

## Why

`e.args` is lowered to `mojo_exc_args`, which returns a `MojoList *`
(`runtime/fire_runtime.c`, `mojo/backend_gimple/emit_exprs.py` `.args` arm).
The compiled path has no tuple type for that value, so `repr` / `print` of
it take the list spelling. The value itself is correct: `e.args[0]`,
`len(e.args)` and iteration all match CPython.

## Next step

Give the `.args` result a tuple-typed representation that `repr` recognises
(or a tuple-repr flag the list carries), then pin with
`test_gimple_matches_cpython` on `print(e.args)` next to
`test_except_as_args_matches_cpython` in `test_gimple_runner.py`. Check how
other tuple-valued builtins (for example `divmod`) are represented before
choosing, so this does not add a parallel tuple path.
