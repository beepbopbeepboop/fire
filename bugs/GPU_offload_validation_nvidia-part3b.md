# GPU: offload validation part 3b — DevicePassable / DeviceTypeEncoder device encoding & layout support

## Goal
Implement the `DevicePassable` type and `DeviceTypeEncoder` machinery so that device-passable closure captures have a well-defined **device encoding size** and **host layout size**, enabling the layout-comparison check in `enqueue_function_device_passable_closure_arg_layout_error.mojo`.

## Background
Part 3a unblocks the `max.gpu.host` import. The next blocker for the two `enqueue_function_device_passable_closure_*` cases is that `DevicePassable` and `DeviceTypeEncoder` do not exist in this tree.

- `enqueue_function_device_passable_closure_arg_error.mojo` expects a diagnostic when a closure capture's **device type** is incompatible with the declared function argument type.
- `enqueue_function_device_passable_closure_arg_layout_error.mojo` expects a diagnostic when a `DevicePassable`'s **device encoding size** is smaller than its **host layout size** (e.g., "encodes to 16 bytes but … is 32 bytes"), plus a `host_args=` hint.

Both checks are **elaboration-side** (host/elaboration argument-encoding validation), feasible without a GPU backend.

## Acceptance
- `DevicePassable` type exists in the type system (likely under `std.gpu.host` or `max.gpu.host`).
- `DeviceTypeEncoder` (or equivalent) can compute the **device encoding size** of a `DevicePassable` type.
- Host layout size of the same type is computable (existing layout machinery).
- A test case constructing a `DevicePassable` with a known layout/encoding mismatch can be written and type-checked.

## Done when
```
python3 -c "
import sys
sys.path.insert(0, '.')
from myinterpreter import run_file
import tempfile, pathlib
src = \"\"\"from max.gpu.host import DeviceContext, DevicePassable, DeviceTypeEncoder
def main():
    # Smoke test: DevicePassable type exists and DeviceTypeEncoder can be imported
    print('DevicePassable:', DevicePassable)
    print('DeviceTypeEncoder:', DeviceTypeEncoder)
    print('ok')
\"\"\"
with tempfile.NamedTemporaryFile('w', suffix='.mojo', delete=False) as f:
    f.write(src)
    path = pathlib.Path(f.name)
try:
    run_file(str(path))
    print('SUCCESS')
except Exception as e:
    print(f'FAIL: {e}')
finally:
    path.unlink()
"
```
prints `SUCCESS` (interpreter path, types importable).

**Follow-up**: A dedicated test file `test_gpu_offload_validation_part3b.py` asserting that device encoding size and host layout size can be queried and compared for a sample `DevicePassable` type.