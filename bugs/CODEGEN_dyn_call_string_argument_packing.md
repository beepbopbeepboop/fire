# CODEGEN: a string argument through a dynamic (callable-value) call is delivered as a number

Filed 2026-12-08 from `CODEGEN_contextlib_exit_wrapper_captured_callback-part3`.

## Symptom

A string passed as an argument to a call through a callable VALUE, inside a
coroutine body, reaches the callee as an integer. The program prints the
address as a decimal number instead of the text, exit 0, no diagnostic:

```python
import asyncio

async def on_exit(tag, n):
    print(tag, n)

async def run_cb(callback, a, b):
    await callback(a, b)        # callback is a parameter holding on_exit

async def run_one():
    await run_cb(on_exit, "exited", 7)

def main():
    asyncio.run(run_one())
```

CPython prints `exited 7`. The compiled program prints `4335942120 7` (the
number varies per run). The same call with an integer first argument (`5`)
prints `5 7` correctly.

## Where

`mojo/backend_gimple/cpp_core.py`, `_cpp_dyn_call_expr`: every argument is
packed as `mojo_list_append_int(_a, (int64_t)(intptr_t)(<arg>))`, including a
`char *`, so the type of a string argument is lost on the way into
`mojo_dyn_call`. The awaited callee (`on_exit`'s `_start`) takes `char *`, so
the value is read back as the wrong thing.

Why the synchronous path is not known to be correct either: this was reached
only through an awaited call. Whether a SYNCHRONOUS callable-parameter call
with a string argument is also wrong is not measured yet. Measure it first
(`def run(cb, a): cb(a)` with `cb = def show(s): print(s)`).

## Current state (2026-12-08)

Inside a coroutine body `_cpp_dyn_call_expr` now REFUSES a string argument
(`_UnsupportedGeneratorShape`), so the wrong output is not produced. A refusal
is the honest state, not the fix. Test: `test_await_captured_callable.py`
(`captured callable awaited with str arg is refused, not miscompiled`).

## Expected

`await callback("exited", 7)` through a callable value prints `exited 7`,
matching CPython.

## Next step

1. Measure the synchronous case (above). If it is also wrong, the fix belongs
   in the shared packing, not in the coroutine branch.
2. Give the dynamic-call packing string-kinded slots (like the existing
   `double`-kinded slots, `mojo_list_append_double_kinded`), or pass the string
   as a pointer that the runtime's signature table (`mojo_gen_sig_register`)
   types as `char *`. Check how the awaited `_start` entry is dispatched by
   `mojo_dyn_call` before choosing; the runtime owns the convention.
3. When the packing carries strings, delete the coroutine refusal in
   `_cpp_dyn_call_expr` (the `if gen._cpp_emit_kind == 'async':` block) and
   change the test's last case to a passing `exited 7` comparison.
