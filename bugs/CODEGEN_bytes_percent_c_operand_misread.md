# CODEGEN: bytes `%c` with a bytes operand reads the operand's pointer low byte

Found 2026-12-15 while landing the str `%c` non-ASCII fix (the bstr branch of
`emit_resolve._format_percent_spec` was left on its old single-byte lowering).

## What was run

A compiled program comparing stdout bytes with CPython:

```python
def main():
    print(b"[%5c]" % 65)
    print(b"%c" % b"\xe9")
```

| expression | CPython | compiled |
|---|---|---|
| `b"[%5c]" % 65` | `b'[    A]'` | `b'[    A]'` (ok) |
| `b"%c" % b"\xe9"` | `b'\xe9'` | `b'0'` |

CPython's bytes `%c` accepts an int in range(256) OR a single-byte `bytes`
object; the compiled path for a `MojoBytes *` operand falls into the
`nv = _to_int64(et, ev)` pointer cast and prints the low byte of the heap
address (`0x..30` -> `'0'`). Range validation is also absent on this path:
`b"%c" % 256` / `b"%c" % -1` should raise OverflowError
(`format argument: %c argument not in range(256)`), and a multi-byte operand
TypeError; the compiled path prints a truncated byte with exit 0.

## Root cause

`mojo/backend_gimple/emit_resolve.py`, `_format_percent_spec`, `conv == 'c'`
with `bstr=True`: the `is_cstr(et)` test does not match a bytes operand,
which is `MojoBytes *`, so the int branch pointer-casts it; the int branch
also casts to `char` with no 0..255 check.

## Expected

CPython parity for bytes `%c`:
- int 0..255 -> that raw byte; width pads bytes;
- single-byte bytes operand -> that byte;
- out-of-range int -> OverflowError ("format argument: %c argument not in
  range(256)");
- str or multi-byte bytes -> TypeError ("format argument: %c requires an
  integer in range(256) or a single byte, not ...").

## Next step

Route bytes `%c` through a runtime helper beside the str one (a byte-oriented
renderer in `runtime/fire_runtime.c`, registered in `runtime/fire_runtime.h`
and `mojo/middle/rt_sigs.py`), taking the operand kind (`MojoBytes *` vs int
word) from codegen, validating 0..255 / one byte, and padding to the width.
Quick test: the two rows above plus `b"%c" % 256` and `b"%c" % b"ab"` error
shapes in a compiled-vs-CPython bytes comparison, e.g. an addition to
`test_percent_c_static_width.py`'s `_BYTES_PERCENT_C_SRC`.
