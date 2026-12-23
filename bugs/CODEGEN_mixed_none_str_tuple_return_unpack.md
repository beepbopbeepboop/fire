# Unpacking a tuple that is `(None, False)` on one path and `(str, True)` on another

Found 2026-12-23. No closure capture of the unpacked names is involved.

```python
def outer(flag):
    def resolve():
        if not flag:
            return None, False
        return "-", True

    sep, owned = resolve()
    if sep is not None:
        print(sep, owned)
    else:
        print("nosep", owned)

def main():
    outer(True)
    outer(False)

main()
```

CPython prints `- True` then `nosep False`. A `fire.py build` binary prints `- 1` twice.
The same shape with `resolve` as a module-level function answers `s is None` correctly
but prints the bool as `0`. So two things are open: the bool element loses its type, and
in the nested form `outer(False)` takes the `"-"` path.
Next step: print `flag` inside `resolve` to see whether the capture or the unpack is wrong.
