# CODEGEN: `type(e).__name__` on a caught exception reports `str`

Found 2026-12-15 while writing the `%c` error-contract test.

## What was run

A compiled program compared with CPython:

```python
def main():
    try:
        "%c" % -1
    except OverflowError as e:
        print(type(e).__name__)
```

CPython prints `OverflowError`; the compiled program prints `str`.

## Root cause (suspected; not investigated)

A handler-bound exception `e` is represented as its message string (a
`char *`) in the compiled runtime, so `type(e)` classifies that word as a
`str`. The exception type tag is available in the runtime
(`mojo_exc_type_get()` / `_mojo_exc_class_name`), but `type()` on the bound
object does not consult it.

## Expected

CPython: `type(e).__name__` is the caught exception's class name
(`OverflowError`, `TypeError`, `ValueError`, ...), not `str`.

## Next step

Inspect how the codegen lowers `type(e)` after an `except E as e` binding and
route an exception-bound name through a runtime tag lookup rather than the
plain string classifier. Quick test: the program above plus one TypeError
and one ValueError handler in a compiled-vs-CPython stdout comparison.
