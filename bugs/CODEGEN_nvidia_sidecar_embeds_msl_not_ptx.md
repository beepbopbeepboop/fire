# `--gpu-target nvidia` builds embed Metal (MSL), not PTX, in the device sidecar

## Symptom

`fire.py build --gpu-target nvidia` (and now `--target-accelerator nvidia:sm_<n>`)
selects the NVIDIA sidecar, but the device kernels in that sidecar are Metal
Shading Language text. The PTX emitter is never called by the module pipeline.

## Established (2026-12-09, by reading the code; generated text not inspected)

- `mojo/backend_gimple/module_gen.py` (`gen_module_impl`, the device-kernel loop
  around line 24887) calls `_gmi_emit_metal.emit_kernel(stmt, kernel=True)` for
  every `DEVICE` function, with no `gpu_target` check.
- `_gmp_emit_device_sidecar` (`module_gen.py:16599`) does select
  `device_glue_nvidia.nvidia_emit_device_sidecar` for `gpu_target == 'nvidia'`,
  so the sidecar wraps whatever the device loop produced, which is the Metal
  text from the line above. Confirm by dumping the `.ci` for a kernel program
  before fixing (the first step below).
- `mojo/backend_gimple/emit_nvidia.py` (`emit_kernel`, `NvidiaEmitter`) is
  imported by nothing in the pipeline. Only tests and `device_glue_nvidia.py`'s
  docstring reference it.
- The PTX emitter works in isolation: `emit_nvidia.emit_kernel` over the parsed
  `@gpu` kernel emits `.target sm_*` and `.entry <name>`. The
  `fire.py build --target-accelerator nvidia:sm_90a --emit asm` path uses it
  directly, which is why `--emit asm` produces real PTX while the build
  sidecar does not.

## Expected

With `gpu_target == 'nvidia'`, the module pipeline should lower each device
kernel through `emit_nvidia.emit_kernel` (catching `NvidiaUnsupported` the way
the Metal branch catches `MetalUnsupported`, with the same explicit-`@gpu`
error versus inferred-fallback split), so the sidecar carries PTX that the CUDA
driver loads (`mojo_cuda_init`).

## Status (2026-12-09, partial)

**Landed (step 1 and step 3 of Next step):** `module_gen.py`'s device loop now
selects `emit_nvidia.emit_kernel` when `_gpu_target == 'nvidia'` and
`emit_metal.emit_kernel` otherwise. It catches both `NvidiaUnsupported` and
`MetalUnsupported` with the same explicit-`@gpu` error versus inferred-host
fallback split, and `_device_parts` stays the single accumulator. The
explicit-kernel error names the target's language (PTX or MSL).
Regression test: `test_metal_codegen.py::TestNvidiaDeviceSidecarEmission`. It
fails without the change (the NVIDIA sidecar carried `metal_stdlib` text) and
passes with it. Its `.entry vec_add(` and `.target sm_` assertions are the
doc's named check.

**Still open, so this doc stays:** the sidecar now carries PTX from
`emit_nvidia`, but that PTX is not loadable by the CUDA driver yet. Shown by
`compile_to_gimple(src, False, 'x.py', True, 'nvidia')` on the vec_add kernel:

- pointer parameters are declared `.param .global .f32 * in0`, which is not
  valid `.param` syntax;
- indexing is emitted raw (`add.f32 %r1, in0[tid], in1[tid]`,
  `st.f32 [output], %r1`), with no `ld.global` / `st.global` and no address
  computation;
- registers `%r0`/`%r1` are used without `.reg` declarations, and `tid` is a
  `.local .b32` inside the kernel body;
- the `if` lowers to `@!%r0 bra Lelse0` with labels and no real predicate
  register;
- the scalar `len: Int` is declared `.param .b64 len`, but the host sidecar
  narrows the argument with `_SCALAR_WIDTH`, so the widths disagree (step 2).

This host has no `ptxas`, so PTX validity can only be checked by reading it or
by a CUDA machine. The emitter's own tests (`test_gpu_offload_validation_nvidia_part3/4`)
assert only `.entry kern` and `st.f32`, which is why they did not catch this.

**Next step:** (a) make `emit_nvidia` produce valid PTX for the subset it
claims (typed `.param` pointers, `ld.global`/`st.global` with computed
addresses, declared `.reg`s, predicate branches), and add a structural PTX test
per construct. (b) Make the scalar `Int` width agree between the emitter's
`.param` and `device_glue_nvidia._SCALAR_WIDTH`. (c) Then delete this doc.
Note that `bugs/GPU_offload_validation_nvidia-ptx_emitter_not_in_build.md` is
claimed by another lane and overlaps the "not in build" premise that this
change addresses.

## Next step (original, steps 1 and 3 done above)

1. In `module_gen.py`'s device loop, select `emit_nvidia.emit_kernel` when
   `self._gpu_target == 'nvidia'` (mirror the Metal branch, including the
   explicit/inferred split). Keep `_device_parts` as the single accumulator.
2. Check `_gmp_device_kernel_meta` / `element_count_index` and the launch
   wrappers against PTX parameter shapes (the `len: Int` convention is already
   enforced there).
3. Test: a `--gpu-target nvidia` compile of a kernel program
   (`gimple_codegen.compile_to_gimple(src, gpu_target='nvidia')`) produces a
   `_mg_ptx_source` literal that contains `.entry <kernel>` and does not contain
   the Metal kernel text. Start by dumping that `.ci` to see what is there now.
4. Stdlib compile gate: `compile_stdlib.py` and `build_stdlib_dylib.py` (module_gen
   is compiled-path code).

Related: the PTX refusal parity fix, commit `f2d4bd00b` (GPU offload part 4) and
`bugs/GPU_offload_validation_nvidia-part5.md` both assume the PTX sidecar exists.
