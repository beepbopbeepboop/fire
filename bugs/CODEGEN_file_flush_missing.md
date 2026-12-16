# CODEGEN_file_flush_missing: `f.flush()` raises AttributeError in compiled mode

## Symptom

```python
def main():
    f = open("out.txt", "w")
    print(f.flush() is None)
    print(f.flush())
    print(f.close())
main()
```

CPython prints `True`, `None`, `None`. The compiled program raises
`AttributeError: flush` (via `mojo_obj_getattr` / `_mojo_dispatch_getattr`)
and exits 1 before `close()`.

## Evidence

Measured with the single-TU harness (`.tmp/run1.py` style, gcc -fgimple):
CPython rc 0 with `True`/`None`/`None`; compiled rc 1,
`Unhandled exception: AttributeError: flush`.

There is no `flush` arm anywhere in the file-handle lowering
(`_lmc_file_handle` / `_lower_file_method` in
`mojo/backend_gimple/emit_methods.py` handle `write`/`close` only) and no
`mojo_flush` runtime helper (`fflush((FILE*)fh)` in `runtime/fire_runtime.c`
next to `mojo_close` would be it). An `open()` handle is an `int64_t` word,
so the call falls through to the unknown-receiver dispatch stub — the same
path that stubs `close()` on a handle (the `close` VALUE was fixed to answer
`None` by the mutator-None convention change, but the operation itself is
still stubbed there; `_lower_file_method`'s real `mojo_close` arm is only
reached for typed file handles).

## Next step

1. Add `void mojo_flush(MojoFileHandle fh)` (`fflush`) to
   `runtime/fire_runtime.c` + declaration in `runtime/fire_runtime.h`
   beside `mojo_close`.
2. Add a `flush` arm returning `_mutator_none_value(gen)` in both
   `_lmc_file_handle` and `_lower_file_method` in `emit_methods.py`.
3. Pin with a build-and-run test next to
   `test_mutator_none_convention_beyond_list` in `test_gimple.py`
   (write, flush, close sequence vs CPython stdout).
