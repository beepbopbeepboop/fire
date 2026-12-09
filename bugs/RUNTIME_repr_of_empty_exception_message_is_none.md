# `repr(str(e))` for an empty-message exception prints `None`

**Status:** open (noticed 2026-12-09 while fixing the runtime-raised
exception prefix in `str(e)`; that prefix bug is fixed, this one is not).

## What

For an exception whose message is empty, the compiled program's
`print(repr(str(e)))` prints `None` where CPython prints `''`. The
exception's `str(e)` itself is correct — concatenating it into a string
shows the empty text — so the empty message is being read as the None
word on the `repr(str(...))` lowering of a handler-bound exception.
Both producers show it, so it is not specific to the runtime raisers:

```
def main():
    try:
        raise StopIteration
    except StopIteration as e:
        print(repr(str(e)))          # compiled: None   CPython: ''
        print("[" + str(e) + "]")    # compiled: []     CPython: []
    try:
        raise StopIteration("boom")
    except StopIteration as e:
        print(repr(str(e)))          # compiled: 'boom' CPython: 'boom'
main()
```

Measured with `python3 fire.py build` (2026-12-09): the empty case
prints `None`, the `"boom"` case prints `'boom'`. The same shape with a
runtime-raised `StopIteration` (an exhausted `next(it)`) prints `None`
too. `print(repr(""))` on a literal is correct (`''`), so the defect is
in how a handler-bound exception's empty text reaches `repr(str(...))`,
not in `repr` of strings generally.

## Expected

`repr(str(e))` is `''` whenever `str(e)` is empty, for compiled and
runtime-raised exceptions alike, as in CPython.

## Next step

Compare the emitted C for `print("[" + str(e) + "]")` (correct) against
`print(repr(str(e)))` (prints `None`) in the empty-message handler: find
where the bound exception word is tested for emptiness and answered with
the None word, and answer the empty string instead. Pin both shapes
(compiled `raise StopIteration` and runtime-raised via `next()` on an
exhausted iterator) in the test that covers handler binding.
