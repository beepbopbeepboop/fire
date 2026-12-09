# GPU: offload validation part 3c — compile_function / enqueue_function argument validation

## Goal
Implement the elaboration-time validation for `compile_function[kernel]` and `enqueue_function` that:
1. **Type compatibility check** (`enqueue_function_device_passable_closure_arg_error.mojo`): when enqueueing a closure, verify each capture's device type encoding matches the declared function argument type; emit `constraint failed: argument #0 … is not encodable as the declared function argument type …`.
2. **Layout size check** (`enqueue_function_device_passable_closure_arg_layout_error.mojo`): when enqueueing a `DevicePassable`, compare its device encoding size (via `DeviceTypeEncoder`) against its host layout size; emit `constraint failed: … encodes to N bytes but … is M bytes` with a `host_args=` hint.

## Background
Parts 3a and 3b provide the prerequisites: `max.gpu.host` module shims and `DevicePassable`/`DeviceTypeEncoder` with device encoding size. This part implements the actual validation logic that the two Modular test cases exercise.

Both checks are **host/elaboration-side** — they run at compile time during offload lowering, before any device codegen. No GPU backend is needed.

## Acceptance
- `enqueue_function_device_passable_closure_arg_error.mojo` (or a minimal reproducer) produces the expected type-compatibility diagnostic on both interpreter (`fire.py run`) and compiled (`fire.py <file>`) paths. **(Interpreter path done; compiled path open — see Status.)**
- `enqueue_function_device_passable_closure_arg_layout_error.mojo` (or a minimal reproducer) produces the expected layout-size diagnostic with `host_args=` hint on both paths. **(Interpreter path done; compiled path open.)**
- The diagnostics match the Modular FileCheck patterns:
  - Type mismatch: `constraint failed: argument #0 … is not encodable as the declared function argument type …`
  - Layout mismatch: `constraint failed: … encodes to 16 bytes but … is 32 bytes` + `host_args=` hint.

## Done when
**Quick test (interpreter path) — PASSES (part 3c landed 2026-12-08):**
```
python3 tools/memslot.py --gb 8 --label gpu-part3c-interp -- python3 test_gpu_offload_validation_part3c.py
```
exits 0. That file holds the minimal reproducers below and asserts that the
type-mismatch and layout-mismatch programs raise the two diagnostics (directly
and through `fire.py run`), that a matching argument still launches, and that a
`DeviceBuffer` is accepted for an `UnsafePointer` parameter.

**Quick test (compiled path) — STILL BLOCKED:**
```
python3 tools/memslot.py --gb 8 --label gpu-part3c-compiled -- python3 fire.py .tmp/part3c_type_mismatch.mojo
```
must exit non-zero with the same diagnostic in stderr. Today it exits 1 with
`unable to locate module 'max'` before any argument check can run (measured
2026-12-08; the `std.gpu.host` spelling exits 1 with `unable to locate module
'gpu'` too): the compiled path has neither the `max.gpu.host` alias (part 3a's
remainder) nor a gpu host module the loader can find, and no enqueue argument
validation is lowered by `gimple_codegen` / `mojo/backend_gimple`.

**Reproducer** (`test_gpu_offload_validation_part3c.py`'s `TYPE_MISMATCH_SRC`):
```mojo
from max.gpu.host import DeviceContext


def int_kernel(capture: Int):
    print(capture)


def main():
    var ctx = DeviceContext()
    ctx.enqueue_function[int_kernel](Float32(1.5), grid_dim=1, block_dim=1)
```
The layout reproducer (`LAYOUT_MISMATCH_SRC`) is the same shape with a
32-byte `DevicePassable` struct declaring `comptime DeviceType =
SIMD[DType.float32, 4]` (16 bytes).

## Status (2026-12-08): interpreter path FIXED; compiled path still blocked

**Prerequisite landed in this branch.** Part 3b's `DevicePassable` /
`DeviceTypeEncoder` machinery was not on master (its own branch could not be
merged because it conflicted with part 3a's landed alias). This branch carries
it — the part 3b doc is deleted with that fix and the machinery is pinned by
`test_gpu_offload_validation_part3b.py` — so the 3c check has the one size
model rather than a second copy.

**What part 3c itself landed (interpreter path).** `_mojo_check_enqueue_arguments`
in `myinterpreter.py`, called at the top of `_MojoEnqueueFunctionCall.__call__`
(the interpreter's elaboration point for `ctx.enqueue_function[kernel](...)`),
before the simulated launch loop, so a bad capture never starts a launch:

- **Type check** — each positional capture's DEVICE ENCODING descriptor
  (scalar kind+size, SIMD dtype+width, pointer, or struct name+size, with a
  declared `comptime DeviceType` replacing the struct's own description) is
  compared with the declared parameter type, resolved from the kernel's
  `param_types` annotation in the function's defining scope. A mismatch
  raises `constraint failed: argument #N of '<kernel>' of type '<arg>' is not
  encodable as the declared function argument type '<declared>'`. A user
  struct that does not conform to `DevicePassable` is refused the same way.
- **Layout check** — a `DevicePassable` struct argument whose
  `DeviceTypeEncoder.size_of` differs from its `host_layout_size` raises
  `constraint failed: argument #N of '<kernel>' ('<T>') encodes to N bytes
  but the host layout is M bytes; host_args=(...)`.
- Both are deliberately conservative: an unannotated parameter, an
  annotation that does not resolve, or a value with no modelled encoding is
  skipped. That is what keeps the stdlib's own GPU kernels working
  (`enqueue_function[_kernel](Int64(...))` — `Int` and `Int64` both encode as
  a signed 64-bit scalar — and a `DeviceBuffer` passed to an `UnsafePointer`
  parameter, since a buffer's device encoding IS a pointer).

**Measurement (this branch, every command under `tools/memslot.py --gb 8`):**
- `test_gpu_offload_validation_part3c.py` — 7 tests OK, and the three bad
  programs exit 0 when the check is disabled (fail-before proven).
- `test_gpu_offload_validation_part3b.py` — 4 tests OK.
- `test_regress_gpu_offload_validation_modular_part1.py` — 3 tests OK.
- `python3 fire.py .tmp/part3c_probe.mojo` — exit 1, `unable to locate module
  'max'` (the compiled-path blocker below, measured, not assumed).

**Still missing (compiled path only).** `fire.py <file>` cannot locate
`max.gpu.host` at all, and the same program spelled `from std.gpu.host import
DeviceContext` exits 1 with `unable to locate module 'gpu'` (both measured
2026-12-08). The interpreter's host shim is a builtin namespace, not a module
source tree the compiled loader can find, so the compiled path needs the
`max.*` alias part 3a's doc describes AND a `std.gpu.host` module visible to
`module_loader`/`emit_resolve`. Past that, the compiled backend lowers no
enqueue argument validation:
`mojo/backend_gimple/device_select.py`'s `KERNEL_REGISTRARS` only classifies
the kernel. The check belongs at the enqueue lowering, sharing the part 3b
size model (`DeviceTypeEncoder`'s `size_of`/`host_layout_size`) rather than
re-deriving sizes in C emission; the `constraint failed` rendering already
exists (`mojo/backend_gimple/emit_calls.py`'s comptime-assert arm).

**Next step for whoever picks this up:** land part 3a's compiled-path
`max.gpu.host` alias, then lower the same two checks at
`enqueue_function[...]` in the compiled backend, answering the size queries
through the shared part 3b model. The interpreter half is done and pinned; do
not duplicate it.
