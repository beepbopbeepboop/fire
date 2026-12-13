SPLIT: GPU_offload_validation_modular-part5 (fixed 2026-11-15, doc deleted), part 6 (test only -- `test_regress_gpu_offload_validation_modular_part6.py`; no doc was ever filed), GPU_offload_validation_modular-part7, GPU_offload_validation_nvidia (NVIDIA-specific cases, docs deleted), GPU_offload_validation_modular-part8 (fixed 2026-11-15 interpreter half / 2026-11-16 compiled host half, docs deleted)
# GPU: offload validation for modular test cases (category C)

## Symptom

Modular test files exercise GPU offload features (kernel launch, device passable
closures, sanitize address, SIMD lowering). Our compiler does not implement
these, so they fail or produce wrong code.

## Affected files
- compile_offload_unbound_param_error.mojo
- compile_offload_missing_symbol_error.mojo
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
- There is no real device backend, but the interpreter is not empty: it
  auto-stubs unshimmed `std.*` modules through `_AutoStubNamespace`
  (`myinterpreter.py:4373`, used at `:4815`), so `std.compile.compile_info`
  binds the integer `0`; and it has a CPU-simulated
  `std.gpu.host.DeviceContext` (`_MojoDeviceContext`, `myinterpreter.py:3224`)
  with `enqueue_function`, `DeviceBuffer` and `GPUInfo.from_name`. What is
  missing is (a) ~~the `max.gpu.*` spellings the Modular tests import~~ —
  resolved by part 3a: the parser canonicalises `max.gpu.host` to
  `std.gpu.host` (`module_aliases.py`), the interpreter shims it and the
  compiled path inlines `runtime/host_shims/std_gpu_host.mojo`; (b) an
  elaboration/offload model that turns `compile_function`/`enqueue_function`
  into compile-time checks, and (c) the device compilation/emission path.
- The compiled path is a separate world from the interpreter: a guard added to
  `myinterpreter.py` does not validate a `fire.py <file>` build. Measure both.

## Replan (2026-11-16): parts 5-8 are fixed; remaining work is parts 3-4

Parts 1-4 were the 2026-11-13 dispositions and are kept below, because their
measurements are what the remaining work is sized from. Parts 5-8 have been
fixed and their docs deleted. The remaining open work is parts 3-4 (blocked on
MAX host runtime and sanitizer/GPU backend respectively).

| part | doc | covers | pinned by |
|---|---|---|---|
| 5 | fixed 2026-11-15, doc deleted | `compile_offload_unbound_param_error.mojo`, interpreted half: an under-supplied specialization is a diagnostic, not `None` | `test_regress_gpu_offload_validation_modular_part5.py` |
| 6 | (no doc filed; pinned by `test_regress_gpu_offload_validation_modular_part6.py`) | the same case, compiled half: the build must refuse it instead of answering `0` | `test_regress_gpu_offload_validation_modular_part6.py` |
| 7 | fixed 2026-11-16, doc deleted | `compile_offload_missing_symbol_error.mojo`: `std.compile.compile_info` refuses an unsliceable runtime-pointer kernel with `cannot slice out exported symbol` | `test_regress_gpu_offload_validation_modular_part7.py` |
| 8 | fixed 2026-11-15 interpreter half, 2026-11-16 compiled host half | `op_with_unsupported_type_error.mojo`: float8 conversion/operation refusals on both host paths | `test_regress_gpu_offload_validation_modular_part8.py` |

The old mid-class part 2 is superseded by parts 5-8 and is deleted in the
commit that adds them: it bundled three cases, one of which
(`compile_offload_bundle_order.mojo`) is target-specific and not easy work, and
it had no runnable test.

What is NOT a part, and why:

- `compile_offload_bundle_order.mojo` and
  `end_to_end_thunk_with_direct_compile.mojo` are `modular-target-specific`:
  they need a device toolchain and target model (`A100.target`, NVPTX/PTX
  emission, offload bundling). No test in this tree can prove them fixed.
- the two `enqueue_function_device_passable_closure_*` cases are fixed on
  both paths (part 3c, interpreter 2026-12-08, compiled 2026-12-09; the
  enqueue-time type and layout checks are pinned by
  `test_gpu_offload_validation_part3c.py`).
- `sanitize_address.mojo` and `sanitize_address_inlined.mojo` are sanitizer
  toolchain integration; Modular itself marks them `UNSUPPORTED: asan`.
- the NVPTX half of `op_with_unsupported_type_error.mojo` is target-specific
  too; the host half (interpreter and compiled codegen) is fixed and pinned
  by `test_regress_gpu_offload_validation_modular_part8.py`.

## Dispositions (2026-11-13, kept)

- part1 (the triage) landed 2026-11-13; its doc was deleted and the per-case
  matrix is the `## Triage (part 1)` section below.
- part3 dispositioned 2026-11-13 (BLOCKED: the enqueue-time device-passable
  closure arg type/layout validation requires MAX `DeviceContext` /
  `compile_function` + compiled-kernel metadata and `DevicePassable` device encoding/layout support not present in this tree) with pinning test
  `test_gpu_offload_validation_part3.py`, doc deleted.
- parts 3a (interpreter half) and 3b landed 2026-12-08: `max.gpu.host`
  aliases the `std.gpu.host` shims on the interpreter path, and
  `DevicePassable`/`DeviceTypeEncoder` compute a passable type's device
  encoding size and host layout size for comparison, pinned by
  `test_gpu_offload_validation_part3b.py` (the part 3b doc deleted with
  the fix; the part 3a doc keeps the compiled-path remainder). Still
  open at that point: part 3c's enqueue-time validation, the
  compiled-path `max.gpu.host` module-loader shim, and the NVPTX backend.
- part 3c fixed on both paths (interpreter half 2026-12-08, compiled half
  2026-12-09; its bug doc deleted with the fix): `enqueue_function[kernel](...)`
  refuses a capture whose device encoding is not the declared parameter type
  and a `DevicePassable` whose device encoding size differs from its host
  layout -- before the launch on the interpreter, and in the compiled
  backend's `device_select` pre-pass (before import resolution) on the
  compiled path; pinned by `test_gpu_offload_validation_part3c.py`.
- part4 dispositioned 2026-11-13:
  `test_regress_gpu_offload_validation_modular_part4.py` pins the SIMD-width
  guards and records the ASAN/FP8/NVPTX blockers.
- part8 fixed 2026-11-15 (interpreter half) and 2026-11-16 (compiled host
  half): the float8 dtype family is in the type table
  (`size_of[DType.float8_e3m4]()` answers 1 under `fire run`) and a value of
  one refuses a
  conversion to another declared type and a binary operation with the two
  Modular messages, exit 1, no traceback. The compiled path resolves the
  same family through `mojo/middle/float8_dtype.py` (one table, also read by
  the interpreter), holds a value of one in its `double` representation
  behind a private C typedef, and refuses the two uses at the coercion
  (`emit_resolve._safe_coerce_emit`) and binary-operation
  (`emit_exprs._lower_binary_tail`) chokepoints. The interpreter refuses the
  conversion at every declared-type site (var initialiser, argument
  binding, return slot, assignment, field store), not only the `var`
  initialiser: before 2026-11-17 the other four silently accepted a float8
  value (exit 0, `1.0`) while the compiled path refused it. Both docs were
  deleted with their fixes; both paths are pinned by
  `test_regress_gpu_offload_validation_modular_part8.py`. Only the NVPTX
  half of the row remains, target-specific.

## Triage (part 1, measured 2026-11-13 in this worktree)

Every observation below was taken from this worktree. `fire run FILE` is the
interpreter path (`python3 fire.py run FILE`); `fire FILE` is compile-then-run
with interpreter fallback. Each was wrapped:
`python3 tools/memslot.py --gb 8 --label <id> -- <command>`.

**Status key:** ✅ = fixed on both paths (pinned by part test) · 🔒 = blocked on infrastructure not in this tree · 🎯 = modular-target-specific (needs device toolchain).

| Case | What it tests | Current behavior (this tree) | Classification | Owner + smallest next step | Follow-up |
|---|---|---|---|---|---|
| `compile_offload_unbound_param_error.mojo` | `not %mojo`: instantiating `param_fn[x, y]` as `param_fn[2]` must diagnose "failed to infer parameter 'y' …" (FileCheck). | ✅ **Fixed (parts 5-6):** under-supplied specialization now emits `failed to infer parameter 'y'` diagnostic on both interpreter and compiled paths. Pinned by `test_regress_gpu_offload_validation_modular_part5.py` and `part6.py`. | `feasible-without-gpu-backend` (parameter-arity validation is elaboration-side; no device involved). | Elaboration/comptime + diagnostics. Validate parameter arity at bracket application (2 declared, 1 given) and emit the MissingParameter diagnostic. | `part2` — closed by the parts 5-6 fixes (under-supplied is a diagnostic, not `None`). |
| `compile_offload_missing_symbol_error.mojo` | `not %mojo`: slicing a kernel instantiated with a runtime function pointer (`get_fn[False]()`) must report "cannot slice out exported symbol … scale…n=3", not assert. | ✅ **Fixed (part 7):** `std.compile.compile_info` refuses unsliceable runtime-pointer kernel with `cannot slice out exported symbol`. Pinned by `test_regress_gpu_offload_validation_modular_part7.py`. | `feasible-without-gpu-backend` (export/symbol validation is front-end elaboration). | Elaboration/offload diagnostics. Implement `compile_info` and the exported-symbol check for a non-symbol callee value. | `part2` — closed by the part 7 fix (`compile_info` refuses an unsliceable kernel). |
| `compile_offload_bundle_order.mojo` | `not %mojo`: `compile_info[kern, emission_kind="llvm", target=A100.target]` must compile each kernel for NVIDIA, so the `comptime assert not is_nvidia_gpu()` inside each kernel fails and `constraint failed: <kern> is not supported on NVIDIA GPU` appears in mangled-name order (`alpha_kern, bb, middle_kern, yy, zebra_kern`). | 🎯 **Modular-target-specific:** the `max.gpu.host` import now resolves (part 3a); nothing provides `max.gpu.host.info.A100`, the NVIDIA target model, or offload bundling. No test in this tree can prove it fixed. | `modular-target-specific` (A100 target metadata + device compilation/bundling). | GPU backend + target model. Provide the A100 target descriptor (`max.gpu.host.info.A100.target`), make `is_nvidia_gpu()`/`CompilationTarget` reflect the requested device target, and bundle offload ops sorted by mangled kernel symbol. | 🎯 out-of-scope (see `GPU_offload_validation_nvidia.md`) |
| `enqueue_function_device_passable_closure_arg_error.mojo` | At build time (`%mojo-build --target-accelerator=nvidia:sm_90a`) enqueueing a closure whose capture has an incompatible device type must report `constraint failed: argument #0 … is not encodable as the declared function argument type …`. | ✅ **Fixed on both paths (part 3c, interpreter 2026-12-08, compiled 2026-12-09):** the enqueue refuses the capture with that diagnostic -- before the launch on the interpreter, in the compiled backend's pre-pass on the compiled path -- pinned by `test_gpu_offload_validation_part3c.py`. | `feasible-without-gpu-backend` for the validation itself: it is a host/elaboration argument-encoding check. | Landed on both paths: compare the capture's device-encoding descriptor with the declared parameter type (one shared size model, `mojo/middle/device_encoding.py`). | `part3c` — done on both paths (doc deleted with the fix). |
| `enqueue_function_device_passable_closure_arg_layout_error.mojo` | Build-time enqueue check for a `DevicePassable` whose device encoding is smaller than its host layout: `constraint failed: … encodes to 16 bytes but … is 32 bytes`, plus the `host_args=` hint. | ✅ **Fixed on both paths (part 3c, interpreter 2026-12-08, compiled 2026-12-09):** the enqueue compares `DeviceTypeEncoder.size_of` with `host_layout_size[T]()` and emits the diagnostic with the `host_args=` hint, pinned by `test_gpu_offload_validation_part3c.py`. | `feasible-without-gpu-backend` for the check (encoding-size comparison is elaboration-side). | Landed on both paths, sharing the part 3b size model (`mojo/middle/device_encoding.py`). | `part3c` — done on both paths (doc deleted with the fix). |
| `sanitize_address.mojo` | `%mojo-build -O0 --sanitize address`, then the binary must be stopped by ASAN with a heap-buffer-overflow report (`WRITE of size 8`, frame at `sanitize_address.mojo`). | 🎯 **Modular-target-specific (part 4):** `fire`: exit 245 with no output and no ASAN report. Modular source itself is marked `UNSUPPORTED: asan`. | `modular-target-specific` (sanitizer toolchain integration). | Runtime/toolchain. Plumb `--sanitize address` through build/link/runtime, provide `alloc`, and produce/format the ASAN report — or record it as unsupported exactly as Modular does. | 🎯 out-of-scope (see `GPU_offload_validation_nvidia.md`) |
| `sanitize_address_inlined.mojo` | Same ASAN case at O3, requiring the inlined `step_b` frame in the report (`atos -i`). | 🎯 **Modular-target-specific (part 4):** `fire`: exit 245, prints `argv: unavailable in compiled mode`, no ASAN report. Modular marks it `UNSUPPORTED: asan, system-linux`. | `modular-target-specific` (ASAN + debug-info/inlining/symbolizer specifics). | Runtime/toolchain + debug info. Depends on `sanitize_address`; then preserve and symbolize inlined frames. | 🎯 out-of-scope (see `GPU_offload_validation_nvidia.md`) |
| `op_with_unsupported_type_error.mojo` | `kgen -emit=llvm` (host and `nvptx64 … sm_89`) must reject `float8_e3m4` conversions/ops: "conversion from 'f8e3m4' to 'f32' is not implemented" / "operation with a type 'f8e3m4' is not implemented". | ✅ **Fixed (part 8, host paths):** `fire run` and `fire`/`fire.py build` refuse conversion and operation with the two messages, exit 1, no traceback. Pinned by `test_regress_gpu_offload_validation_modular_part8.py`. 🎯 **NVPTX half:** the float8 refusal wording is pinned on both device emitters (PTX and MSL, one mixin, `mojo/backend_gimple/device_float8.py`) by `test_gpu_offload_validation_nvidia_part4.py`; the `--gpu-target nvidia` build lowers kernels through the PTX emitter (`module_gen`'s device loop selects `emit_nvidia.emit_kernel` for the `nvidia` target, landed 2026-12-09), and the float8 refusal is pinned on that build path by the same test. | `feasible-without-gpu-backend` for the semantic/legality guard; landed on both host paths. | Codegen/type lowering + diagnostics. Landed: `mojo/middle/float8_dtype.py` is the one family/spelling table; refusals at `emit_resolve._safe_coerce_emit` and `emit_exprs._lower_binary_tail`. Remaining: gate NVPTX parity separately. | out-of-scope as `modular-target-specific` (NVPTX half); host half fixed via part 8. |
| `end_to_end_thunk_with_direct_compile.mojo` | Cross-compile to NVPTX (`--emit asm --target-accelerator nvidia:sm_90a`): a kernel offloaded directly and through an `enqueue_function` thunk must not duplicate `kgen.offload.kernelid`, and must surface once in PTX with its mangled linkage name. | 🎯 **Modular-target-specific (part 4):** the `max` import now resolves (part 3a); no PTX/offload metadata path exists. | `modular-target-specific` (NVPTX emission + MAX GPU APIs + offload thunk/metadata machinery). | GPU backend/codegen. Implement the NVPTX emission path and kernel-id dedup/routing for thunked vs direct offloads. | 🎯 out-of-scope (see `GPU_offload_validation_nvidia.md`) |
| `simd_bad_size_lowering.mojo` | `not %mojo`: reject `SIMD[.float32, N]` for N = 0, -1, 3 with `error: SIMD vector length must be a power of two between 1 and 2^15, found '!kgen.simd<N, f32>'`. | ✅ **Fixed (part 4):** compiled path rejects 0/-1/3 with `!kgen.simd<N, f32>` diagnostic; interpreter path rejects via `_mojo_simd_width_is_valid`. Both modes pinned by `test_regress_gpu_offload_validation_modular_part4.py`. | `feasible-without-gpu-backend`; width guards landed on both paths. | Codegen/type lowering. Landed: reject illegal concrete width before lowering and word diagnostic with lowered `!kgen.simd<N, dtype>` type. | ✅ done (part 4) |

### Done when (part 1)

`python3 test_regress_gpu_offload_validation_modular_part1.py` exits 0. It
checks that this section still carries one row per affected case with a
follow-up, that the `max.gpu` block is real in the other direction — a program
importing `max.gpu.host` now RESOLVES on both paths (part 3a, pinned by that
file's `test_max_gpu_host_import_resolves_to_device_context` and
`test_compiled_path_resolves_max_gpu_host`), that the part-3b
`DevicePassable`/`DeviceTypeEncoder` sizes are queryable (pinned by
`test_gpu_offload_validation_part3b.py`) — and that part 4's interpreter
SIMD guard is intact. The part-3c enqueue validation is pinned separately by
`test_gpu_offload_validation_part3c.py`.
