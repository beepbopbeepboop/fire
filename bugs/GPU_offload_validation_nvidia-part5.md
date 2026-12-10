# GPU offload validation NVIDIA part 5: direct-compile + thunk kernel appears once in the NVIDIA sidecar

## Goal

When the same kernel is offloaded directly (`@kernel`/`compile_function`
direct compile) and through an `enqueue_function` thunk
(`end_to_end_thunk_with_direct_compile.mojo`), the NVIDIA device sidecar
contains exactly one entry for it: one `.entry <mangled-name>` in the
PTX, one launch wrapper — Modular's "must not duplicate
`kgen.offload.kernelid`" requirement, in this tree's sidecar terms.

Parent: `bugs/hard/GPU_offload_validation_nvidia.md` ("Bundle-order +
thunk metadata routing for A100 target"; the end-to-end case is listed
under remaining part 4 work there). Test through the existing
`--gpu-target nvidia` spelling; the Modular `--emit asm` /
`--target-accelerator` spellings are part 3.

## Measured today (2026-12-09, this tree)

- `grep -rn kernelid --include='*.py' .` returns nothing: there is no
  kernel-id registry to dedupe against, so "no duplication" has to be
  expressed as one kernel entry in the generated sidecar.
- The sidecar is built once per module in
  `module_gen.py:16564` `_gmp_emit_device_sidecar`, which already orders
  kernels (`sorted(self._device_kernels)`, line 16578) and calls
  `device_glue_nvidia.nvidia_emit_device_sidecar`
  (`mojo/backend_gimple/device_glue_nvidia.py:430`, with `ptx_module` at
  line 374 assembling the per-kernel PTX parts).
- Kernel classification lives in
  `mojo/backend_gimple/device_select.py` (`classify_functions` line 152,
  `_registered_kernels` line 134): a kernel reached both directly and via
  a registrar/thunk is the duplication risk. Whether today's build
  actually duplicates the `.entry` is unmeasured — measuring that (dump
  the generated C for a direct+thunk probe under `--gpu-target nvidia`)
  is the worker's first step; if it already emits once, the deliverable
  is the pinning test plus any missing dedup in the metadata path the
  measurement exposes.

## Scope

- `mojo/backend_gimple/module_gen.py` `_gmp_emit_device_sidecar` and the
  `_device_kernels`/`_device_parts` collection feeding it: dedupe by
  mangled kernel name at collection time (one definition), not by
  string-filtering generated PTX afterwards.
- `mojo/backend_gimple/device_glue_nvidia.py`
  (`nvidia_emit_device_sidecar`, `ptx_module`, launch wrappers): if the
  duplication is in the parts list rather than the kernel set, dedupe
  per-kernel parts by kernel name there.
- Keep the Metal sidecar (`device_glue.emit_device_sidecar`) behaviour
  unchanged unless the shared collection point is the fix — then pin
  both in the test.

## Out of scope

- A `kgen.offload.kernelid` spelling in generated PTX, real PTX
  assembly/linking, and the `--emit asm` cross-compile form (part 3).

## Acceptance

- A probe program that offloads one kernel both directly and via
  `enqueue_function` thunk, built with `--gpu-target nvidia` through
  `tools/memslot.py --gb 8`, has generated output (the `--dump` path or
  the built sidecar string) containing exactly one
  `.entry <mangled-kernel-name>`.
- The same kernel reached only via the thunk also appears exactly once
  (control), and a kernel-free `--gpu-target nvidia` build still works.
- The host (no gpu-target flag) build of the probe still builds and runs
  as today on the CPU-simulated path.

## Done when

`python3 test_gpu_offload_validation_nvidia_part5.py` exits 0. The test
(new, next to `test_gpu_offload_validation_part3c.py`) pins the three
acceptance bullets and cleans up its binaries.
