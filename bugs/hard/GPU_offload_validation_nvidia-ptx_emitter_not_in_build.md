SPLIT: GPU_offload_validation_nvidia-ptx_emitter_not_in_build-part1, GPU_offload_validation_nvidia-ptx_emitter_not_in_build-part4 (the index y/z component part, formerly -part2, is fixed: per-dimension index lowering landed 2026-12-10 via the merge of work/bug-gpu-offload-validation-nvidia-ptx-em-3)

# GPU offload validation NVIDIA: the PTX device kernel's launch ABI did not match the host launcher

## Status (2026-12-09)

**Routing: fixed on master.** `module_gen.py`'s device-kernel loop (~line 24970)
lowers `--gpu-target nvidia` kernels with `emit_nvidia.emit_kernel` and catches
`NvidiaUnsupported` next to `MetalUnsupported`. Landed by 037fbe277 (wiring) and
5ac2f8bbb (valid PTX: `.reg` declarations, `ld.param`, computed addresses). The
branch `work/bug-gpu-offload-validation-nvidia-ptx-em` (576ac0996) carried an
earlier routing change and a shared `DeviceUnsupported` base; both were dropped
as obsolete because master already catches each emitter's refusal explicitly.

**Launch ABI: fixed in the commit that carries this Status.** Pinned by
`TestLaunchAbi` in `test_nvidia_ptx_emitter.py` (3 fail on the pre-fix emitter,
all pass after; `test_gpu_offload_validation_nvidia_part4.py` still passes).
- The `.entry` parameter list is the argument list `device_glue_nvidia._mg_run`
  marshals: buffers first, then scalars, each in declaration order. Before, the
  scalars and buffers were interleaved in source order.
- The five index variables (`__gid __bid __lid __grid __block`) are no longer
  `.param .b32` kernel parameters: the driver never supplies them. They are
  `.reg .b32` registers initialised in the prologue from `%tid.x`, `%ctaid.x`,
  `%nctaid.x`, `%ntid.x` (`nvidia_ops.INDEX_SPECIAL_REGISTERS`, replacing
  `INDEX_PARAMS`).

**Still open:**
- `global_idx.y` / `global_idx.z` all lower to the one flat `__gid`. That is
  correct only for 1-D kernels.
- Acceptance has not run. `fire.py build --gpu-target nvidia` on this Mac stops
  at the C compile (no `cuda.h`).

**Part 3 (2026-12-10): pointer declaration and the host writable mask.**
The `.param` spelling is settled in the emitter, not by the CUDA toolchain:
`NvidiaEmitter._param_type` now returns a `ParamType` whose `address_space`
is set exactly for a pointer, and `_signature` renders that as exactly
`.param .u64 <name>`; a guard refuses any `.param` declaration that would
carry `.global`/`.const`/`.shared`/`.local`. The old test's name claimed
master emitted `.param .global .u64` while its body asserted the opposite;
it is renamed `test_pointer_params_are_param_u64`. The host wrapper's
`_mg_writable` mask now comes from `LaunchArg.writable` (the annotation's
origin) instead of a `'const' in ctype` test that could never be true, so an
`ImmutAnyOrigin` buffer is `{0, ...}` and is no longer copied back. Pinned by
`test_nvidia_ptx_kernel_arg_contract.py`. ptxas acceptance of the module is
still unverified here (no CUDA toolchain); the structural pin is what we have.

## Done when

A `--gpu-target nvidia` build of a Float32 device kernel with a buffer and a
scalar parameter launches on a CUDA machine and writes the expected output.
Until then the `TestLaunchAbi` tests keep the signature from regressing.
