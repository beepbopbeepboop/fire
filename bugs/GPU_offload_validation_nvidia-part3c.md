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
## Status (2026-12-08): BLOCKED on part 3b landing — planning round

**Nothing of 3c is on master yet, and the check cannot be written on master.**
Both validations read `DeviceTypeEncoder.size_of[T]()` and
`host_layout_size[T]()`, which exist only on `work/bug-gpu-offload-validation-nvidia-part3b`
(commit `460189bb1`, status `exited-ok`, not integrated). Master has no
`DevicePassable`, no `DeviceTypeEncoder`, and no `constraint failed` text for
`enqueue_function`. This worker's claim does not cover 3b's area
(`myinterpreter.py` ~L5263-5590), so it did not cherry-pick or merge 3b.

**Measurement (3b branch, via `git archive 460189bb1` into a scratch dir):**
`fire.py run` on a `struct BadCapture(DevicePassable): var x: Int; var y: Int`
prints `size_of = 16` and `host_layout_size = 16`, exit 0. So the interpreter
answers the two size queries; the 3c check has real numbers to compare.

**Done-when reproducer is not valid Mojo as written.** It uses `@kernel`,
`my_kernel[BadCapture(...)]` and `...` placeholders, and
`test_enqueue_type_mismatch.mojo` does not exist. Replace it with a real
reproducer (below) before the Done-when can be run. The Modular sources are the
reference for the two cases:
`enqueue_function_device_passable_closure_arg_error.mojo` and
`enqueue_function_device_passable_closure_arg_layout_error.mojo`.

**Decisions needed (none blocks the plan; defaults given):**
1. Where the check runs. Default: at enqueue time in
   `_MojoEnqueueFunctionCall.__call__` (myinterpreter.py ~L4840), before the
   serial launch loop, since the real check is elaboration-side and a launch
   must not start on a bad argument. Alternative: a separate elaboration pass.
   Default chosen.
2. Interpreter-only first. Default: land the interpreter path first and make
   the compiled path (`fire.py <file>`) a follow-up, since the compiled path has
   no enqueue lowering today.

**Implementation plan (once 3b is on master):**
- File: `myinterpreter.py`. Function: `_MojoEnqueueFunctionCall.__call__`.
  Before the launch loop, for each positional arg `a` and declared parameter
  type `P` of `self.kernel` (`MojoFunction.param_types`, L2797):
  a. Type check: compare `_mojo_device_type_name(a)` with `P`; if the device
     encoding of `a` (`DeviceTypeEncoder.size_of`) is not the declared type's
     encoding, raise
     `constraint failed: argument #<i> … is not encodable as the declared function argument type …`.
  b. Layout check: for a `DevicePassable` `a`, compare
     `size_of[type(a)]()` with `host_layout_size[type(a)]()`; on mismatch raise
     `constraint failed: … encodes to N bytes but … is M bytes` with a
     `host_args=` hint.
  Both raised as the interpreter's existing compile-time-style error (see
  `test_comptime_float_condition_diagnostic.py` for the `constraint failed`
  shape).
- Reuse 3b's `DeviceTypeEncoder` instance; do not add a second size model.

**Tests to add** (`test_gpu_offload_validation_part3c.py`, next to
`test_gpu_offload_validation_part3b.py`):
- Layout mismatch: a struct whose device type is smaller than its host layout
  raises the `encodes to … bytes but … is … bytes` diagnostic. This must FAIL
  before the fix (no check on master) and PASS after.
- Type mismatch: a capture whose device type is not the declared parameter type
  raises `is not encodable as the declared function argument type`.
- Matching args launch normally (no false positive).
- Done-when: the real reproducer via `python3 fire.py run` exits non-zero with
  the diagnostic, under `python3 tools/memslot.py --gb 8 --label gpu-part3c-interp -- …`.

**Next step for whoever picks this up:** integrate `work/bug-gpu-offload-validation-nvidia-part3b`,
then rebase/recreate this branch on master and implement the plan above.
