# GPU offload validation NVIDIA: `--gpu-target nvidia` builds never reach the PTX emitter

## Symptom

`mojo/backend_gimple/emit_nvidia.py` (the PTX emitter, "Seam 2") has no caller
outside the tests. `fire.py build --gpu-target nvidia` of an `@gpu` kernel lowers
it through `mojo/backend_gimple/emit_metal.py` (MSL) and only switches the
device *sidecar* to `device_glue_nvidia`:

- `mojo/backend_gimple/module_gen.py` ~line 24887 calls
  `_gmi_emit_metal.emit_kernel(stmt, kernel=True)` for every device kernel,
  whatever the target.
- `module_gen.py` ~16611 / ~16642 pick `device_glue_nvidia` only for the
  sidecar text.
- `grep -rn emit_nvidia` outside `test_*.py` finds only the module itself.

Measured 2026-12-09 (this tree, `python3 tools/memslot.py --gb 8 -- python3
fire.py build --gpu-target nvidia -o .tmp/conv_bin .tmp/conv_kernel.mojo`, with
`@gpu def kern(x: Float8_e3m4, len: Int, out: UnsafePointer[Float32, MutAnyOrigin])`
and `out[0] = x`): the refusal text is the MSL emitter's, and the build reports
it through a RuntimeError.

## Expected

A `--gpu-target nvidia` build of a device kernel lowers it with the PTX emitter
(`.entry`, `st.f32`), and a kernel it refuses is refused with the PTX emitter's
own message.

## Why this matters

`GPU_offload_validation_nvidia-part3.md` describes the NVIDIA backend as
"already exists behind `--gpu-target nvidia`". Only the sidecar does. Every
NVIDIA-target device kernel today is MSL-emitted and then glued with the PTX
sidecar, which cannot be correct for real kernels. The float8 refusal wording
was made consistent across both emitters in the part 4 fix
(`mojo/backend_gimple/device_float8.py`); the wiring itself is not.

## Next step

Route `module_gen.py`'s device-kernel lowering by `_gpu_target`: `nvidia` calls
`emit_nvidia.emit_kernel`, catching `NvidiaUnsupported` in the same
explicit-vs-inferred split the MSL path uses (~line 24887). Then check the
PTX sidecar's launch-argument layout against `emit_nvidia._signature`
(`nops.INDEX_PARAMS`), which the MSL path does not share. Quick test to add:
a `--gpu-target nvidia` build of the plain Float32 kernel whose emitted C
contains `.entry kern`. This is a feature project, not a one-line route.
