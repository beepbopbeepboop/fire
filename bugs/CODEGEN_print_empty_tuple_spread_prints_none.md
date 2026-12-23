# `print(*(), "end")` prints `None end` in a compiled program

Found 2026-12-23. CPython prints `end`; a `fire.py build` binary prints `None end`.
The shape that showed it, where the spread operand is a conditional expression:

```python
def main():
    flag = False
    print(*(("x",) if flag else ()), "end")

main()
```

Not yet narrowed to whether the empty tuple display or the conditional is the trigger.
Next step: compile `print(*(), "end")` alone, then read `_gen_print`'s `_emit_runtime_spread`.
