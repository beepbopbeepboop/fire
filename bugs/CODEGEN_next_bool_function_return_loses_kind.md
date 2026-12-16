# A function returning `next(bool_iterator)` loses the `_Bool` return type

Found 2026-12-16 while verifying the bool iterator-element kind fix
(`list(iter([False, True]))` / `next(it)` now print bools). The direct
`next(it)` result is `_Bool`, but returning it from a function still comes
back as an integer word. Repro via `compile_mojo_to_gimple_exe`:

```python
def g():
    it = iter([False, True])
    return next(it)
def f():
    x = g()
    print(x)
f()
```

Compiled prints `0`, want `False`. The generated C declares `int64_t g(void)`
(and `_Bool _t7 = next(it)` is then widened to `int64_t` at the return), so
the return-type inference pass decides the function's C return type before
the body lowers and does not see that `next()` over a `_Bool`-element cursor
yields a bool. The same happens for `def g(): return next(iter([False, True]))`.
A direct `x = next(it)` assignment is fixed (`_bool_valued` gets the lowered
`_Bool` type), and a `-> Bool`-annotated or comparison-returning function is
fine; only the inferred return type of a function whose return expression is
`next(...)` over a bool iterator is widened.

## Next step

1. Teach the return-type inference (or the pre-pass's handling of `next` on
   a list-iterator cursor whose element type is `_Bool`) that such a call
   returns `_Bool`, so `func_return_types`/the emitted signature is `_Bool`
   (matching what the comparison-return path already does).
2. Quick test: the program above through `compile_mojo_to_gimple_exe`,
   exact stdout `False\n`.
