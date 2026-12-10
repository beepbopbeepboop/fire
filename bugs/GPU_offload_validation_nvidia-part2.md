# GPU offload validation NVIDIA part 2: `compile_info` NVIDIA-target bundle-order diagnostics

## Goal

`compile_info[<kern>, emission_kind="llvm", target=A100.target]()` for a
kernel containing `comptime assert not is_nvidia_gpu(), "<kern> is not
supported on NVIDIA GPU"` must be refused with
`constraint failed: <kern> is not supported on NVIDIA GPU`, and when a
module carries several such kernels the diagnostics appear in
mangled-name order (`alpha_kern, bb, middle_kern, yy, zebra_kern` in the
Modular case) — the `compile_offload_bundle_order.mojo` FileCheck shape.

Depends on part 1 (`A100.target` must exist). Parent:
`bugs/hard/GPU_offload_validation_nvidia.md`.

## Measured today (2026-12-09, this tree)

Interpreter probe — kernel with
`comptime assert not is_nvidia_gpu(), "alpha_kern is not supported on NVIDIA GPU"`,
then `compile_info[alpha_kern, emission_kind="llvm"]()` — prints `0` and
exits 0: no diagnostic, the assert is never evaluated against any target.

Cause, `myinterpreter.py:11320` `_eval_compile_info_subscript`: it checks
only that the kernel argument is an identifier naming a `MojoFunction`,
returns a `_MojoCompileInfoRequest()`, and never reads the `target=` /
`emission_kind=` bracket arguments or the kernel body. (The unsliceable
kernel refusal from part 7 lives in the same function and must keep
working.) `is_nvidia_gpu` is bound as a host `lambda: False` at
`myinterpreter.py:7390`, which is correct for host compilation and must
not simply be flipped globally.

## Scope

- Interpreter (`myinterpreter.py`): in `_eval_compile_info_subscript`
  (line 11320), when the bracket carries a `target=` naming the part 1
  NVIDIA descriptor, evaluate the named kernel's comptime asserts with
  `is_nvidia_gpu()` answering for *that* target (target-scoped, restored
  afterwards). A failing assert becomes
  `constraint failed: <kern> is not supported on NVIDIA GPU`, exit
  non-zero, no traceback. Collect the refusals for all kernels the module
  compiles this way and emit them sorted by mangled kernel name (the
  compiled backend's kernel-name mangling; `device_glue_nvidia`/
  `module_gen` already order sidecar kernels with
  `sorted(self._device_kernels)`).
- Compiled path: measure `fire.py build` on the same probe first, then add
  the same diagnostic in a pre-pass of the `device_select` kind
  (`mojo/backend_gimple/device_select.py::validate_enqueue_arguments`,
  part 3c precedent: runs before import resolution so the real diagnostic
  is not masked by `unable to locate module`). Same wording, same order.
- No `target=` (host) compilation keeps today's behaviour, pinned by
  `test_regress_gpu_offload_validation_modular_part7.py`.

## Out of scope

- Real NVPTX compilation of the kernels (parts 3–5), AMD targets, and any
  bundling beyond diagnostic ordering.

## Acceptance

- Interpreter and compiled probes (kernel asserting
  `not is_nvidia_gpu()` under `target=A100.target`) exit non-zero with
  `constraint failed: alpha_kern is not supported on NVIDIA GPU` on
  stderr, no Python traceback.
- A probe declaring kernels in shuffled source order (e.g. `zebra_kern`,
  `alpha_kern`, `yy`) prints the three `constraint failed:` lines in
  mangled-name order (`alpha_kern`, `yy`, `zebra_kern`), one per kernel.
- Host `compile_info[kern, emission_kind="llvm"]()` (no target) still
  returns as today; part 7's unsliceable-kernel refusal is unchanged.

## Done when

`python3 test_gpu_offload_validation_nvidia_part2.py` exits 0. The test
(new, next to `test_gpu_offload_validation_part3c.py`) runs the probes
above on both paths through `tools/memslot.py --gb 8` and pins wording,
order, and exit codes.
