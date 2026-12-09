# GPU: offload validation part 3a — max.gpu.host module shims

## Goal
Provide a `max.gpu.host` module that aliases the existing `std.gpu.host` interpreter shims (`_MojoDeviceContext`, `enqueue_function`, `DeviceBuffer`, `GPUInfo.from_name`), so that Modular test cases importing `from max.gpu.host import DeviceContext` no longer fail with `No module named 'max'`.

## Background
The triage in `bugs/hard/GPU_offload_validation_nvidia.md` classifies the two `enqueue_function_device_passable_closure_*` cases as **feasible-without-gpu-backend** for the validation itself (host/elaboration argument-encoding checks), but **blocked on MAX host runtime**. The only failure today is `unable to locate module 'max'` at import time.

The interpreter already has a CPU-simulated `std.gpu.host.DeviceContext` at `myinterpreter.py:3224` (`_MojoDeviceContext`). This part makes it reachable as `max.gpu.host` without implementing any new device semantics.

## Acceptance
- A Mojo program containing `from max.gpu.host import DeviceContext` runs under `fire.py run` without `ModuleNotFoundError`.
- The imported `DeviceContext` is the existing `_MojoDeviceContext` (or a thin re-export), so `DeviceContext()`, `DeviceBuffer`, `GPUInfo.from_name` are callable.
- The same import works under `fire.py <file>` (compiled path) once the module-loader shim is in place.

## Done when
```
python3 test_regress_gpu_offload_validation_modular_part1.py
```
exits 0 (it asserts `max.gpu.host` import still fails with `No module named 'max'` — this test must be updated to expect success once this part lands).

**New quick test** (to be added in the same commit):
```
python3 -c "
import sys
sys.path.insert(0, '.')
from myinterpreter import run_file
import tempfile, pathlib
src = \"\"\"from max.gpu.host import DeviceContext
def main():
    ctx = DeviceContext()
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
prints `SUCCESS` (interpreter path).

**Follow-up compiled-path test** (after module-loader shim):
```
python3 tools/memslot.py --gb 8 --label gpu-part3a-compiled -- python3 fire.py /tmp/test_max_gpu_host.mojo
```
exits 0 (compiled path, after adding a module-loader shim for `max.gpu.host`).

## Status

- Interpreter half landed with part 3b (2026-12-08): `max.gpu.host` is an
  alias of the `std.gpu.host` namespace in
  `myinterpreter._load_mojo_sibling_module` (one namespace object under
  both names), pinned by `test_gpu_offload_validation_part3b.py` and the
  updated `test_regress_gpu_offload_validation_modular_part1.py`.
- Remaining (this doc stays open for it alone): the compiled-path
  module-loader shim. Measured 2026-12-08: `fire.py <file>` importing
  even `std.gpu.host` fails with `unable to locate module 'gpu'`, exit 1.