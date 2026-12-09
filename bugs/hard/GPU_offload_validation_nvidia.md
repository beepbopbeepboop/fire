SPLIT: GPU_offload_validation_nvidia-part3b, GPU_offload_validation_nvidia-part3c. Part 3a (the `max.gpu.host` module shims, both interpreter and compiled paths) landed 2026-12-08 and its doc was deleted. Part 3b (`DevicePassable`/`DeviceTypeEncoder`) landed 2026-12-08, pinned by `test_gpu_offload_validation_part3b.py`, and its doc was deleted too.
# GPU: offload validation for NVIDIA-target modular test cases (category C)

## Symptom
Modular test files exercise GPU offload features (kernel launch, device passable closures, sanitize address, SIMD lowering). Our compiler does not implement these for **NVIDIA** hardware, so they fail or produce wrong code.

## Affected files
- compile_offload_bundle_order.mojo
- enqueue_function_device_passable_closure_arg_error.mojo
- enqueue_function_device_passable_closure_arg_layout_error.mojo
- sanitize_address.mojo
- sanitize_address_inlined.mojo
- op_with_unsupported_type_error.mojo
- end_to_end_thunk_with_direct_compile.mojo
- simd_bad_size_lowering.mojo

## Notes
- We DO target GPU offloading and GPU computations, so these are relevant.
- There is no real device backend in this tree. The interpreter auto-stubs unshimmed `std.*` modules (`myinterpreter.py:4373`, used at `:4815`), so `std.compile.compile_info` binds `0`; and it has a CPU-simulated `std.gpu.host.DeviceContext` (`myinterpreter.py:3224`) with `enqueue_function`, `DeviceBuffer` and `GPUInfo.from_name`. What is missing:
  - (a) ~~`max.gpu.*` spellings the Modular tests import (`unable to locate module 'max'`); only `std.*` is stubbed~~ — resolved by part 3a (`max.gpu.host` is canonicalised to `std.gpu.host` at the parser; see `module_aliases.py`),
  - (b) an elaboration/offload model turning `compile_function`/`enqueue_function` into compile-time checks,
  - (c) a device compilation/emission path for NVIDIA targets.
- The compiled path is separate from the interpreter: a guard added to `myinterpreter.py` does not validate a `fire.py <file>` build. Measure both.
- The NVIDIA-specific cases require a real GPU device toolchain (`A100.target`, NVPTX/PTX emission, offload bundling) and MAX host runtime support for device-passable closure arguments — none exist in this worktree.

## Remaining open work (blocked — infrastructure outside this tree)
- Parts 3-4: `enqueue_function_device_passable_closure_arg_error.mojo`, `..._layout_error.mojo`, `sanitize_address.mojo`, `sanitize_address_inlined.mojo`, `end_to_end_thunk_with_direct_compile.mojo` — blocked on MAX host runtime / sanitizer & GPU backend respectively.
- NVPTX parity for `op_with_unsupported_type_error.mojo` (cross-compile to `--target-accelerator nvidia:sm_90a`).
- Bundle-order + thunk metadata routing for A100 target (`compile_offload_bundle_order.mojo`).

## Dispositions (2026-11-13, kept)
- part1 (triage) landed 2026-11-13; doc deleted, matrix in `## Triage (part 1)` below.
- part3 dispositioned 2026-11-13 (BLOCKED: needs MAX `DeviceContext` / `compile_function` + compiled-kernel metadata and `DevicePassable` device encoding/layout support not present here) — pinning test `test_gpu_offload_validation_part3.py`, doc deleted.
- part4 dispositioned 2026-11-13: `test_regress_gpu_offload_validation_modular_part4.py` pins SIMD-width guards and records ASAN/FP8/NVPTX blockers.
- part8 fixed 2026-11-15 interpreter + 2026-11-16 compiled host: float8 conversion/operation refusals on both host paths — pinned by `test_regress_gpu_offload_validation_modular_part8.py`. Only the NVPTX half remains, target-specific.

## Replan (2026-11-16): parts 5-8 fixed; remaining work is parts 3-4
Parts 5-8 fixed and their docs deleted. Remaining open work: parts 3-4 (blocked on MAX host runtime / sanitizer+GPU backend).

| part | doc | covers | pinned by |
|---|---|---|---|
| 5 | fixed 2026-11-15, doc deleted | under-supplied specialization is a diagnostic, not `None` | `test_regress_gpu_offload_validation_modular_part5.py` |
| 6 | (no doc filed) | compiled half: build refuses instead of answering `0` | `test_regress_gpu_offload_validation_modular_part6.py` |
| 7 | fixed 2026-11-16, doc deleted | `compile_info` refuses unsliceable runtime-pointer kernel | `test_regress_gpu_offload_validation_modular_part7.py` |
| 8 | fixed 2026-11-15 interp + 2026-11-16 compiled host | float8 conversion/operation refusals on both host paths | `test_regress_gpu_offload_validation_modular_part8.py` |

## What is NOT a part, and why
- `compile_offload_bundle_order.mojo` and `end_to_end_thunk_with_direct_compile.mojo` are `modular-target-specific`: need a device toolchain and target model (`A100.target`, NVPTX/PTX emission, offload bundling). No test in this tree can prove them fixed.
- `sanitize_address.mojo` / `sanitize_address_inlined.mojo`: sanitizer toolchain integration; Modular marks `UNSUPPORTED: asan`.
- NVPTX half of `op_with_unsupported_type_error.mojo`: target-specific; host half is fixed (part 8).

## Triage (part 1, measured 2026-11-13 in this worktree)

`fire run FILE` = interpreter (`python3 fire.py run FILE`); `fire FILE` = compile-then-run. Each wrapped with `python3 tools/memslot.py --gb 8 --label <id> -- <command>`.

**Key:** ✅ fixed on both paths · 🔒 blocked on missing infra · 🎯 modular-target-specific (needs device toolchain).

| Case | Current behavior | Classification | Follow-up |
|---|---|---|---|
| `compile_offload_unbound_param_error.mojo` | ✅ Fixed (parts 5-6): under-supplied specialization emits `failed to infer parameter 'y'` on both paths. | `feasible-without-gpu-backend` | ✅ done |
| `compile_offload_missing_symbol_error.mojo` | ✅ Fixed (part 7): `compile_info` refuses unsliceable runtime-pointer kernel with `cannot slice out exported symbol`. | `feasible-without-gpu-backend` | ✅ done |
| `compile_offload_bundle_order.mojo` | 🎯 `max.gpu.host` resolves (part 3a); needs A100 target + NVPTX/bundling. | `modular-target-specific` | 🎯 see this doc |
| `enqueue_function_device_passable_closure_arg_error.mojo` | 🔒 Blocked (part 3c): the `max` import resolves (part 3a) and `DevicePassable`/`DeviceTypeEncoder` give device encoding/layout sizes (part 3b); needs the MAX runtime and enqueue-time argument validation. | `feasible-without-gpu-backend` (validation itself is elaboration-side) | 🔒 blocked |
| `enqueue_function_device_passable_closure_arg_layout_error.mojo` | 🔒 Blocked (part 3c): `max` import resolves (part 3a); device encoding size vs host layout size are computable via `DeviceTypeEncoder` (part 3b); no enqueue-time layout check yet. | `feasible-without-gpu-backend` | 🔒 blocked |
| `sanitize_address.mojo` | 🎯 `fire`: exit 245, no ASAN report. Modular marks `UNSUPPORTED: asan`. | `modular-target-specific` | 🎯 see this doc |
| `sanitize_address_inlined.mojo` | 🎯 `fire`: exit 245, `argv: unavailable in compiled mode`. | `modular-target-specific` | 🎯 see this doc |
| `op_with_unsupported_type_error.mojo` | ✅ Fixed host paths (part 8): refuses conversion/operation, exit 1, no traceback. 🎯 NVPTX half untested. | host: `feasible-without-gpu-backend`; NVPTX: target-specific | ✅ host done · 🎯 NVPTX |
| `end_to_end_thunk_with_direct_compile.mojo` | 🎯 `max` import resolves (part 3a); no PTX/offload metadata path. | `modular-target-specific` | 🎯 see this doc |
| `simd_bad_size_lowering.mojo` | ✅ Fixed (part 4): rejects 0/-1/3 with `!kgen.simd<N, f32>` diagnostic on both paths. | `feasible-without-gpu-backend` | ✅ done |

### Done when (part 1)

`python3 test_regress_gpu_offload_validation_modular_part1.py` exits 0. It checks the section carries one row per case with a follow-up, that importing `max.gpu.host` now resolves on both paths (part 3a), and that part 4's interpreter SIMD guard is intact.
