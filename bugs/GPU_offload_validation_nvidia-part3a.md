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
## Status (2026-12-08, part 3a worker)

**Landed (interpreter path):** `max.gpu.host` is now an alias of the
interpreter's std.gpu.host shim. `myinterpreter.py`'s `_load_mojo_sibling_module`
gpu branch takes `'max.gpu.host'` in the same tuple as `std.gpu.host`, so the
namespace (`DeviceContext`, `DeviceBuffer`, `GPUInfo`, ...) is the one shared
implementation, not a copy. `fire.py run` on
`from max.gpu.host import DeviceContext, DeviceBuffer, GPUInfo` + `DeviceContext()`
and `GPUInfo.from_name['sm_90']()` exits 0 and prints the expected output.
`test_regress_gpu_offload_validation_modular_part1.py` now asserts success
(`test_max_gpu_host_import_resolves_to_device_context`) instead of the old
`No module named 'max'` pin; it failed before the change and passes after.

**Doc's named quick test:** the snippet calls `myinterpreter.run_file`, which
does not exist in this tree. The equivalent check is the `fire.py run` test above.

**Still missing (acceptance bullet 3, compiled path):** `fire.py <file>` on the
same program still fails with `error: unable to locate module 'max'`
(`mojo/backend_gimple/emit_resolve.py`, `_raise_missing_module` from the
FromImportStmt scan). Nothing maps `max.*` to stdlib source: `module_loader.py`
`ModuleLoader.resolve_module_path` and `emit_resolve._module_candidate_paths`
only resolve `std.*`.

**Next step for the compiled path:** add one canonical alias table
(`{'max.gpu.host': 'std.gpu.host'}`) and apply it at ONE chokepoint so the
compiled path and the interpreter agree, rather than patching each resolver.
Candidates: the `ImportStmt`/`FromImportStmt` construction in `fire_compiler.py`
(the shared parser, so it needs the stdlib compile gate) or the top of
`emit_resolve._module_candidate_paths`. Then `python3 tools/memslot.py --gb 8
--label gpu-part3a-compiled -- python3 fire.py .tmp/<probe>.mojo` should exit 0.
The probe's compile pulls the std.gpu.host closure, so run it under the memcap
and leave the stdlib compile to the integrator. Also add a `test_gimple.py` case
that covers the alias. Delete this doc in the commit where that passes.
