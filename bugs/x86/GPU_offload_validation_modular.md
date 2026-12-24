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
fixed and their docs deleted. The remaining work at that date was parts 3-4; see
the Status (2026-12-13) section below for the reconciled state (parts 3c/4
halves landed; exact-file remainders tracked in the NVIDIA sibling doc).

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

## Status (2026-12-14, branch `work/a20n357-gpu-offload-validation-modular`): device-emitter `VarDecl` locals landed

Partial fix landed (this doc stays open for the items under the
2026-12-13 Status below):

- **Ancestor check first:** the prior modular pins (`bf69d78d0`), the
  NVIDIA round-11 `--emit asm` routing fix (`00ce21406`) and the round-10
  exported-function fix (`a22bd4be0`) are all ancestors of master at this
  HEAD (verified 2026-12-14), so nothing from those rounds needed
  re-landing; the modular triage rows below still describe the
  2026-12-13 reconciliation and predate rounds 10-11.
- **Fix (commit `752dca0d4`):** both device emitters now lower a declared
  local (`VarDecl`) instead of refusing it. Measured before, in-process:
  a kernel body with `var x = a[0]` / `var acc: Float32 = x + b[0]`
  refused with "statement VarDecl has no PTX lowering yet" (PTX) / "no
  MSL lowering yet" (MSL), while the identical body spelled with plain
  first assignments lowered -- this is the "a `VarDecl` there" item in
  `GPU_offload_validation_nvidia.md`'s round-10/11 Remains, and that item
  is closed by this commit. A declared local now lowers as a first
  assignment (`mojo/backend_gimple/emit_nvidia.py`,
  `mojo/backend_gimple/emit_metal.py`): inferred type from the
  initializer, or the annotation resolved through the parameter scalar
  rules (PTX `Int` narrows to `.b32`, `Bool` to `.b8`; the initializer is
  widened to the annotated type, MSL converts the assignment), and an
  annotated-but-uninitialized local binds and takes its later assignment.
  Refused with their own messages on both emitters: tuple unpacking, a
  local shadowing a kernel parameter, a pointer-annotated local, and an
  annotation-less uninitialized local. Float8 goes through the shared
  mixin (`mojo/backend_gimple/device_float8.py` `_f8_check_local`): an
  annotated `Float32` local from a float8 parameter refuses with
  Modular's conversion message, a float8-annotated local refuses as a
  local with no storage type, and an unannotated float8 local refuses as
  a conversion exactly as a plain first assignment to a fresh local does.
- **Pins:** `TestDeviceEmitterVarDecl` (bind/move and bind/assign text,
  declaration-once counts, the guarded shapes, the three float8 shapes,
  both emitters) and `TestNvidiaEmitAsmVarDecl` (a `@gpu` VarDecl kernel
  under `--emit asm --target-accelerator nvidia:sm_90a` emits its
  `.visible .entry shared_kernel_<hash>` with the local registers) in
  `test_gpu_offload_validation_nvidia_part4.py` (27 tests) -- the
  emitter-direct pins live with the round-10/11 classes there.
- **Measured green under memslot gb8:** modular part 1 (7 OK, pre- and
  post-change), parts 4/5/6/7/8 (4/3/3/3/12 OK), part 3 (1 OK), 3b (4 OK),
  3c (15 OK); NVIDIA parts 1-7 (5 OK, 6 OK, 6 OK, 27 OK, 12 OK, 13 passed,
  inlined-frame report OK) and `ptx_endtoend` (4 tests, CUDA-run half
  skipped by design); neighbours `test_nvidia_ptx_emitter` (16 OK),
  `test_metal_codegen` (119 OK), `test_nvidia_ptx_kernel_arg_contract`
  (15 OK). `MEMLIMIT_GB=8 python3 tools/suite.py stdlib-syntax` exit 0
  (1 passed, peak 4.4 GB).

Remains (unchanged in kind from the 2026-12-13 entry, with rounds 10-11
now ancestors): items 1-3's exact-file halves are tracked in
`GPU_offload_validation_nvidia.md`; its live remainders are now
`compile_info`-named kernels and `@export`ed functions on the
`--gpu-target nvidia` BUILD path, a return-valued exported function
refusing in the device emitter, and CUDA-device execution (no
toolkit/device here; not attempted). The bundle-order and thunk triage
rows' NVPTX-half wording predates rounds 10-11 (`--emit asm` routing and
the one-preamble join landed there) and should be re-reconciled next
round; this doc and the NVIDIA doc still close together with
`test_gpu_offload_validation_part3.py` when those remainders finish.

## Status (2026-12-13, branch `work/a20n40-gpu-offload-validation-modular`): triage reconciled; exact-file remainders scoped as a programme

Planning-grade reconciliation (this doc stays open; the two doc-pinning
tests named under "Done when" below stay with it). What landed in this
round is coverage plus this reconciliation, not new compiler behaviour:

- **Coverage:** two in-process pins added to
  `test_regress_gpu_offload_validation_modular_part1.py` (no build, no
  reservation): the typed-alloc parser half (`{length = N}` preserved on
  `DictExpr.struct_fields`, `pairs` empty; a plain dict still lands in
  `pairs`) and the bundle-order compiled pre-pass
  (`device_select.validate_nvidia_compile_info` refuses
  `alpha_kern, yy, zebra_kern` in mangled-name order, the AMD-only kernel
  unrefused). Both measured green in-process on this tree (2026-12-13).
- **Reconciliation:** the triage rows for `compile_offload_bundle_order`,
  `sanitize_address`, `sanitize_address_inlined` and
  `end_to_end_thunk_with_direct_compile` above were stale 🎯 rows. The
  diagnostic half (nvidia part 2), the typed-alloc/ASan compiled CPU side
  (2026-12-13 landing, nvidia part 6 tests) and the direct+thunk dedup
  half (nvidia part 5) have since landed; the rows now say so. The
  sibling doc `GPU_offload_validation_nvidia.md` carries the same
  reconciliations in its own triage table — this doc does not duplicate
  its programme, it points at it.

Remains (unchanged in kind, now exactly located; each item is tracked in
`GPU_offload_validation_nvidia.md`'s "Remains" list):

1. `sanitize_address_inlined.mojo` exact file at `-O3`: argv-driven
   offset (`argv()[0].byte_length()`) plus the inlined `step_b` frame.
   Loci: compiled `sys.argv` lowering to `mojo_get_argv`
   (`mojo/backend_gimple/emit_exprs.py` sys.argv case,
   `mojo/middle/resolve_shared.py` sys.argv case,
   `runtime/fire_runtime.c` `mojo_get_argv`); typed-alloc half already
   landed (`fire_compiler.py` `DictExpr.struct_fields`,
   `mojo/backend_gimple/emit_calls.py` `_alloc_typed_leak_parts`).
   Proving test: an exact-file-shaped probe (argv-driven index,
   `step_b` helper) built `--sanitize address -O3`, asserting
   `heap-buffer-overflow` and the `step_b` frame, in
   `test_gpu_offload_validation_nvidia_part7.py`'s style. Modular's file
   itself is not in this tree.
2. `end_to_end_thunk_with_direct_compile.mojo` exact file: the MAX
   surface beyond the nvidia part-5 probe — `with DeviceContext()`,
   `enqueue_fill`, `Pointer[...]` kernel parameter, `@__name__` linkage
   name, `.visible .entry shared_kernel_<hash>` spelling. Loci:
   `runtime/host_shims/std_gpu_host.mojo` (host shim surface),
   `mojo/backend_gimple/module_gen.py` device loop /
   `finish_translation_unit`, `mojo/backend_gimple/device_select.py`.
   Proving test: extend `test_gpu_offload_validation_nvidia_part5.py`'s
   probe to those spellings and assert one `.entry` with the mangled
   linkage name in the generated PTX text.
3. `compile_offload_bundle_order.mojo` NVPTX half: A100-target NVPTX
   emission and offload bundling in mangled-symbol order. Loci:
   `mojo/backend_gimple/device_select.py` (target validation, landed),
   `mojo/middle/compile_info_target.py` (target model, landed), and the
   NVPTX emitter selected by `module_gen`'s device loop for the
   `nvidia` target. Proving test: `--gpu-target nvidia` / `--emit asm`
   text-order assertion in nvidia part 3/4 style. No device toolchain
   in this tree can prove more than the emitted text.
4. Real CUDA-device execution (PTX end-to-end half): no toolkit or
   device in this environment; the host `DeviceContext` remains the
   CPU-simulated shim. Skips by design where pinned.

Decision needed from the owner: none for items 1-2 (they are ordinary
exact-file probes against landed machinery, sized as follow-up parts on
the NVIDIA doc). Item 3's bundling order and item 4 are real
device-toolchain work; when the NVIDIA doc's remainders close,
`GPU_offload_validation_nvidia.md` and this doc should be deleted
together with the doc-pinning tests (`test_gpu_offload_validation_part3.py`
already pins only a superseded BLOCKED disposition — part 3c landed the
behaviour it described — so that file and its two suite registrations
should go with the doc, in that commit).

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
| `compile_offload_bundle_order.mojo` | `not %mojo`: `compile_info[kern, emission_kind="llvm", target=A100.target]` must compile each kernel for NVIDIA, so the `comptime assert not is_nvidia_gpu()` inside each kernel fails and `constraint failed: <kern> is not supported on NVIDIA GPU` appears in mangled-name order (`alpha_kern, bb, middle_kern, yy, zebra_kern`). | ✅ **Diagnostic half fixed (nvidia part 2, 2026-12-09):** the A100-target refusals in mangled-name order (`alpha_kern, yy, zebra_kern` on the probe) on both paths, pinned by `test_gpu_offload_validation_nvidia_part2.py`, plus the compiled pre-pass in-process pin added to modular part 1 on 2026-12-13 (`test_bundle_order_prepass_refuses_in_mangled_order_in_process`). 🎯 **NVPTX half:** A100-target NVPTX emission and offload bundling sorted by mangled kernel symbol still have no device toolchain in this tree. | `feasible-without-gpu-backend` for the diagnostic half (landed); `modular-target-specific` for NVPTX emission/bundling. | GPU backend + target model. Diagnostic half landed (`mojo/backend_gimple/device_select.validate_nvidia_compile_info`, `mojo/middle/compile_info_target.py`, interpreter A100 descriptor in `myinterpreter.py`); remaining NVPTX emission/bundling is tracked in `GPU_offload_validation_nvidia.md`. | 🎯 out-of-scope (NVPTX half; see `GPU_offload_validation_nvidia.md`) |
| `enqueue_function_device_passable_closure_arg_error.mojo` | At build time (`%mojo-build --target-accelerator=nvidia:sm_90a`) enqueueing a closure whose capture has an incompatible device type must report `constraint failed: argument #0 … is not encodable as the declared function argument type …`. | ✅ **Fixed on both paths (part 3c, interpreter 2026-12-08, compiled 2026-12-09):** the enqueue refuses the capture with that diagnostic -- before the launch on the interpreter, in the compiled backend's pre-pass on the compiled path -- pinned by `test_gpu_offload_validation_part3c.py`. | `feasible-without-gpu-backend` for the validation itself: it is a host/elaboration argument-encoding check. | Landed on both paths: compare the capture's device-encoding descriptor with the declared parameter type (one shared size model, `mojo/middle/device_encoding.py`). | `part3c` — done on both paths (doc deleted with the fix). |
| `enqueue_function_device_passable_closure_arg_layout_error.mojo` | Build-time enqueue check for a `DevicePassable` whose device encoding is smaller than its host layout: `constraint failed: … encodes to 16 bytes but … is 32 bytes`, plus the `host_args=` hint. | ✅ **Fixed on both paths (part 3c, interpreter 2026-12-08, compiled 2026-12-09):** the enqueue compares `DeviceTypeEncoder.size_of` with `host_layout_size[T]()` and emits the diagnostic with the `host_args=` hint, pinned by `test_gpu_offload_validation_part3c.py`. | `feasible-without-gpu-backend` for the check (encoding-size comparison is elaboration-side). | Landed on both paths, sharing the part 3b size model (`mojo/middle/device_encoding.py`). | `part3c` — done on both paths (doc deleted with the fix). |
| `sanitize_address.mojo` | `%mojo-build -O0 --sanitize address`, then the binary must be stopped by ASAN with a heap-buffer-overflow report (`WRITE of size 8`, frame at `sanitize_address.mojo`). | ✅ **Fixed on the compiled path (2026-12-13, landed from the NVIDIA lane):** typed `alloc[Int]({length = 1})` lowers to a heap buffer (parser preserves the fields on `DictExpr.struct_fields` in `fire_compiler.py`; compiled lowering in `mojo/backend_gimple/emit_calls.py` `_alloc_typed_leak_parts`) and `--sanitize address -O0` stops the one-past-the-end write with the ASan report (`WRITE of size 8`, frame at `sanitize_address.mojo:28`; C name `_gimple_main`, not Modular's `sanitize_address::main()` spelling). Pinned by `test_gpu_offload_validation_nvidia_part6.py` (typed-spelling tests) and modular part 1's parser pin. Modular itself marks the case `UNSUPPORTED: asan`. | `feasible-without-gpu-backend` for the compiled CPU side (landed); sanitizer toolchain integration otherwise. | Landed as above. The only exact-file difference measured is the ASan frame-name spelling. | ✅ done (compiled CPU side); part2 |
| `sanitize_address_inlined.mojo` | Same ASAN case at O3, requiring the inlined `step_b` frame in the report (`atos -i`). | 🎯 **Typed-alloc half fixed (2026-12-13, same landing as `sanitize_address`); exact file still open:** Modular drives the offset from `argv()[0].byte_length()` and requires the inlined `step_b` frame at `-O3`. NVIDIA part 7 pins the inlined frame with the `UnsafePointer.alloc` spelling (`test_gpu_offload_validation_nvidia_part7.py`); the exact-file `argv` path at `-O3` is unmeasured. | `modular-target-specific` (ASAN + debug-info/inlining/symbolizer specifics, plus the argv-driven exact file). | Runtime/toolchain + debug info. Depends on `sanitize_address` (landed); then the argv-driven exact file at `-O3` — loci in the Status section below. | 🎯 out-of-scope (see `GPU_offload_validation_nvidia.md`) |
| `op_with_unsupported_type_error.mojo` | `kgen -emit=llvm` (host and `nvptx64 … sm_89`) must reject `float8_e3m4` conversions/ops: "conversion from 'f8e3m4' to 'f32' is not implemented" / "operation with a type 'f8e3m4' is not implemented". | ✅ **Fixed (part 8, host paths):** `fire run` and `fire`/`fire.py build` refuse conversion and operation with the two messages, exit 1, no traceback. Pinned by `test_regress_gpu_offload_validation_modular_part8.py`. 🎯 **NVPTX half:** the float8 refusal wording is pinned on both device emitters (PTX and MSL, one mixin, `mojo/backend_gimple/device_float8.py`) by `test_gpu_offload_validation_nvidia_part4.py`; the `--gpu-target nvidia` build lowers kernels through the PTX emitter (`module_gen`'s device loop selects `emit_nvidia.emit_kernel` for the `nvidia` target, landed 2026-12-09), and the float8 refusal is pinned on that build path by the same test. | `feasible-without-gpu-backend` for the semantic/legality guard; landed on both host paths. | Codegen/type lowering + diagnostics. Landed: `mojo/middle/float8_dtype.py` is the one family/spelling table; refusals at `emit_resolve._safe_coerce_emit` and `emit_exprs._lower_binary_tail`. Remaining: gate NVPTX parity separately. | out-of-scope as `modular-target-specific` (NVPTX half); host half fixed via part 8. |
| `end_to_end_thunk_with_direct_compile.mojo` | Cross-compile to NVPTX (`--emit asm --target-accelerator nvidia:sm_90a`): a kernel offloaded directly and through an `enqueue_function` thunk must not duplicate `kgen.offload.kernelid`, and must surface once in PTX with its mangled linkage name. | ✅ **Dedup half fixed (nvidia part 5, 2026-12-09):** a kernel offloaded directly and through an `enqueue_function` thunk carries exactly one `.entry` in the NVIDIA sidecar — one definition of the introspection entry points per translation unit (`module_gen.finish_translation_unit`) — pinned by `test_gpu_offload_validation_nvidia_part5.py`; the thunk-only control also carries one. 🎯 **Exact-file half:** Modular's `with DeviceContext()`, `enqueue_fill`, `Pointer[...]` kernel parameter, `@__name__` linkage name and `.visible .entry shared_kernel_<hash>` FileCheck spelling are beyond the part-5 probe; real CUDA execution has no toolkit/device in this environment. | `feasible-without-gpu-backend` for the dedup half (landed); `modular-target-specific` for the exact-file MAX surface and device execution. | GPU backend/codegen. Dedup landed; remaining exact-file MAX surface is tracked in `GPU_offload_validation_nvidia.md` (loci in the Status section below). | 🎯 out-of-scope (exact-file half; see `GPU_offload_validation_nvidia.md`) |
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

## Status (2026-12-24): CUDA-device execution now passes (NVIDIA doc round 12 remainder closed)

- `runtime/fire_cuda.c` buffer-parameter aliasing fixed (`kernel_params[bi] = &devbufs[bi]`); `NvidiaRunOnCudaMachineTest` prints the reference `[2.0, 3.0, 4.0]` with dispatch count 1 on this CUDA machine.
- Return-valued and VarDecl device-emitter items are closed (see `GPU_offload_validation_nvidia.md`).
- Linux link-mode builds work via `driver.py`'s `--allow-shlib-undefined`.
- Remains: exact-file items 1-3 (argv-driven `-O3` ASan frame, `end_to_end_thunk_with_direct_compile` MAX surface, bundle-order NVPTX half) are unchanged and still tracked.

## Status (2026-12-24, follow-up): exact-file remainders 1-2 now pass

- Item 1 (`sanitize_address_inlined.mojo` at `-O3`): `test_gpu_offload_validation_nvidia_part7.py` prints `OK: part 7 inlined-frame report` — the argv-driven `byte_length()` offset lowers to `mojo_get_argv`/`mojo_strlen` and the `-O3` ASan run reports `heap-buffer-overflow` with the `step_b` frame.
- Item 2 (`end_to_end_thunk_with_direct_compile.mojo` exact surface): `test_gpu_offload_validation_nvidia_part5` passes its exact-shape sidecar (one `.entry`) and interpreter pins (`0.0 / 1.0 / 2.0`); only the host build is blocked on this Linux machine by the optional Metal runtime (ARC unsupported by clang here), which is an environment limit, not a compiler failure.
- Item 3 (bundle-order NVPTX half) is implemented for emitted PTX text (mangled order); only A100 offload-bundle metadata beyond PTX remains target-specific.

## Status (2026-12-24, follow-up 2): bundle-order NVPTX half no longer out-of-scope

- `compile_info[..., target=<NVIDIA>]` kernels now emit as PTX `.entry` jobs in mangled-name order (`fire.py::_emit_nvidia_asm`), not just the diagnostic refusals. The remaining bundle-order item is therefore closed for emitted text; real A100 offload-bundle metadata beyond the emitted PTX text remains target-specific (this tree has no offload bundler); PTX emission/order itself is implemented.
