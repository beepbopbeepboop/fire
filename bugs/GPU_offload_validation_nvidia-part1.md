# GPU offload validation NVIDIA part 1: A100 target descriptor and `max.gpu.host.info` alias

## Goal

Make the Modular spelling `from max.gpu.host.info import A100` resolve on
both paths (interpreter and compiled), binding a real A100 target descriptor
whose `.target` identifies an NVIDIA accelerator target — instead of failing
to import (`max` spelling) or silently binding the auto-stub integer `0`
(`std` spelling). This is the descriptor `compile_offload_bundle_order.mojo`
passes to `compile_info[..., target=A100.target]`; the bundle-order
diagnostics that consume it are part 2.

Parent: `bugs/hard/GPU_offload_validation_nvidia.md` (remaining work:
"Bundle-order + thunk metadata routing for A100 target").

## Measured today (2026-12-09, this tree)

- `from max.gpu.host.info import A100` under `python3 fire.py run`:
  `ModuleNotFoundError: No module named 'max'` (raw traceback, exit 1).
  `module_aliases.py` aliases only the exact spelling `max.gpu.host` ->
  `std.gpu.host` (line 32), so the `.info` submodule is never canonicalised.
- `from std.gpu.host.info import A100; print(A100)` under `fire.py run`
  prints `0`: the interpreter's auto-stub namespace
  (`myinterpreter.py:7404` handles `'std.gpu.host.info'` but its namespace
  carries no `A100`), so the name binds the stub integer.
- The compiled path has no `A100`/`GPUInfo` at all:
  `runtime/host_shims/std_gpu_host.mojo` defines only `DeviceContext` and
  `DeviceBuffer`, and `module_loader.py`'s `_HOST_SHIM_SOURCES` (line 833)
  maps only `'std.gpu.host'`.
- `from max.gpu.host import DeviceContext` works on both paths (part 3a);
  `GPUInfo.from_name['sm_90']()` works in the interpreter
  (`_MojoGPUInfoType`, `myinterpreter.py:5015`) and must not regress.

## Scope

- `module_aliases.py`: add the exact-spelling alias
  `'max.gpu.host.info': 'std.gpu.host.info'` (no prefix rewriting — the
  table's documented rule is exact spellings only).
- Interpreter: expose `A100` (with a `.target` that identifies the NVIDIA
  target, e.g. an sm_80-class descriptor) in the `std.gpu.host.info`
  namespace at `myinterpreter.py:7404`, reusing the existing
  `_MojoGPUInfo` model rather than inventing a parallel one.
- Compiled path: give the host shim the same surface — extend
  `runtime/host_shims/std_gpu_host.mojo` or add a sibling
  `std_gpu_host_info` shim, and map `'std.gpu.host.info'` in
  `module_loader.host_shim_source`/`_HOST_SHIM_SOURCES` the same way
  `'std.gpu.host'` is mapped (line 833), so both from-import and
  plain-import spellings inline a real definition.

## Out of scope

- `compile_info[..., target=A100.target]` diagnostics and bundle ordering
  (part 2), `--target-accelerator` flag spellings (part 3), any actual
  device compilation for A100.

## Acceptance

- `python3 fire.py run` on a probe importing `A100` from
  `max.gpu.host.info` prints a rendering of `A100.target` that names an
  NVIDIA target — never `0`, no traceback.
- The `std.gpu.host.info` spelling binds the same descriptor on the
  interpreter.
- `python3 fire.py build` of the same probe (through
  `tools/memslot.py --gb 8`) builds and the binary prints the same
  NVIDIA-target rendering — the compiled definition, not a stub.
- `GPUInfo.from_name['sm_90']()` still resolves on the interpreter.

## Done when

`python3 test_gpu_offload_validation_nvidia_part1.py` exits 0. The test
(new, next to `test_gpu_offload_validation_part3c.py`) pins the four
acceptance bullets above, interpreter and compiled.
