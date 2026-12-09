# GPU: offload validation part 3c — compile_function / enqueue_function argument validation

## Goal
Implement the elaboration-time validation for `compile_function[kernel]` and `enqueue_function` that:
1. **Type compatibility check** (`enqueue_function_device_passable_closure_arg_error.mojo`): when enqueueing a closure, verify each capture's device type encoding matches the declared function argument type; emit `constraint failed: argument #0 … is not encodable as the declared function argument type …`.
2. **Layout size check** (`enqueue_function_device_passable_closure_arg_layout_error.mojo`): when enqueueing a `DevicePassable`, compare its device encoding size (via `DeviceTypeEncoder`) against its host layout size; emit `constraint failed: … encodes to N bytes but … is M bytes` with a `host_args=` hint.

## Background
Parts 3a and 3b provide the prerequisites: `max.gpu.host` module shims and `DevicePassable`/`DeviceTypeEncoder` with device encoding size. This part implements the actual validation logic that the two Modular test cases exercise.

Both checks are **host/elaboration-side** — they run at compile time during offload lowering, before any device codegen. No GPU backend is needed.

## Acceptance
- `enqueue_function_device_passable_closure_arg_error.mojo` (or a minimal reproducer) produces the expected type-compatibility diagnostic on both interpreter (`fire.py run`) and compiled (`fire.py <file>`) paths.
- `enqueue_function_device_passable_closure_arg_layout_error.mojo` (or a minimal reproducer) produces the expected layout-size diagnostic with `host_args=` hint on both paths.
- The diagnostics match the Modular FileCheck patterns:
  - Type mismatch: `constraint failed: argument #0 … is not encodable as the declared function argument type …`
  - Layout mismatch: `constraint failed: … encodes to 16 bytes but … is 32 bytes` + `host_args=` hint.

## Done when
**Quick test (interpreter path)**:
```
python3 tools/memslot.py --gb 8 --label gpu-part3c-interp -- python3 fire.py run test_enqueue_type_mismatch.mojo
```
exits non-zero with the type-compatibility diagnostic in stderr.

**Quick test (compiled path)**:
```
python3 tools/memslot.py --gb 8 --label gpu-part3c-compiled -- python3 fire.py test_enqueue_type_mismatch.mojo
```
exits non-zero with the same diagnostic in stderr.

**Test file**: `test_enqueue_type_mismatch.mojo` (to be added in `.tmp/` or as a test fixture) containing a minimal reproducer:
```mojo
from max.gpu.host import DeviceContext, DevicePassable

struct BadCapture:  # device encoding smaller than host layout
    var x: Int
    var y: Int
    # ... constructed to trigger layout mismatch

@kernel
def my_kernel(capture: BadCapture):
    pass

fn main():
    var ctx = DeviceContext()
    var closure = my_kernel[BadCapture(...)]  # capture with layout mismatch
    ctx.enqueue_function(closure)  # should emit layout-size diagnostic
```