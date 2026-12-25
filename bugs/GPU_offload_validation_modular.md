# GPU: offload validation for modular test cases (category C)

## Symptom
Modular test files exercise GPU offload features (kernel launch, device passable closures, sanitize address, SIMD lowering). Our compiler does not implement these, so they fail or produce wrong code.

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
- Need to investigate each: some may be implementable, others may be modular-specific (NVIDIA/AMDGPU/Metal targets).
- Our compiler currently has no GPU backend; this is a large feature gap.

## Status

### 2026-11-06 — investigated all 10 files; landed the root-cause fix for the silent-acceptance class

**Investigation.** All ten files were run through the interpreter (`python3 fire.py run <file>`;
the files live in the modular checkout's `mojo/test/mojo-integration/`). Measured behavior
before the fix below:

| file | pre-fix behavior (interpreter) | class |
|---|---|---|
| compile_offload_unbound_param_error.mojo | **silently printed 0, exit 0** | silent acceptance (fixed below) |
| compile_offload_missing_symbol_error.mojo | **silently printed 0, exit 0** | silent acceptance (fixed below) |
| compile_offload_bundle_order.mojo | raw Python `ModuleNotFoundError: No module named 'max'` | max SDK / offload bundling gap |
| enqueue_function_device_passable_closure_arg_error.mojo | same `max` ModuleNotFoundError | max SDK / device-arg encoding gap |
| enqueue_function_device_passable_closure_arg_layout_error.mojo | same | same |
| sanitize_address.mojo | `NameError: name 'alloc' is not defined` | ASAN build + alloc gap |
| sanitize_address_inlined.mojo | `AttributeError: 'str' object has no attribute 'byte_length'` | same (`argv()[0]` is a plain str) |
| op_with_unsupported_type_error.mojo | silent no-op (no `main`; the `kgen` float8 validation is unreachable) | kgen/codegen gap |
| end_to_end_thunk_with_direct_compile.mojo | same `max` ModuleNotFoundError | max SDK / PTX cross-compile gap |
| simd_bad_size_lowering.mojo | `NotImplementedError: cannot resolve the dot-relative value '.float32'` | dot-relative inference gap (below) |

**Root cause of the silent-acceptance class (FIXED).** The interpreter's import
fallback (`myinterpreter.py::_load_mojo_sibling_module`) hands every un-shimmed `std.*`
module an `_AutoStubNamespace` whose names are all `_AutoStubValue(0)`. `std.compile` —
Modular's offload-compilation query API — fell into that catch-all, so
`from std.compile import compile_info` bound a 0-valued proxy: `compile_info[fn]()` ran
to a fabricated `0` and exited 0, silently accepting exactly the invalid code upstream
rejects with a diagnostic. (The compiled path already refuses this API for the same
reason — the formal sweeps record `std.sys.compile` as "a caller of it would have
nothing to bind", see bugs/sweeps/sweep20-std-collections-2-arm64-BEFORE-the-
resolution-fix.txt; the interpreter and the compiler now answer alike.)

**What landed.**
- `myinterpreter.py`: a `std.compile`/`std.sys.compile` branch in
  `_load_mojo_sibling_module` that binds an `_OffloadCompileRefuser` per name (plus the
  `_OffloadCompileNamespace` module facade). The import still succeeds — the module
  exists upstream, where the error is at the point of use — but the first USE (subscript,
  call, or attribute read) raises the honest diagnostic
  `error: offload compilation is not available in this compiler: ...`, so both
  silent-acceptance files above now fail loudly at the line that depends on the missing
  GPU/offload backend (exit 1, diagnostic naming the feature and this doc). The catch-all
  stub for every other un-shimmed std module is untouched.
- `test_gpu_offload_validation_modular.py` (new, root): pins the refusal on every use
  path (subscript, call, dotted-module attribute, both module spellings), pins the
  boundaries (import-only still succeeds; other un-shimmed std modules still stub), and
  FAILS 4/6 on the pre-fix tree (the four cases printed `0`, exit 0) and PASSES 6/6 after.
  Verified: `python3 tools/memslot.py --gb 8 --label gpu-offload-regression -- python3
  test_gpu_offload_validation_modular.py` (6/6), `test_interp_oracle.py` (24/24, the
  interpreter's regression suite), `test_myinterpreter.py` (pass), and a gimple
  compile-only pass over the modified myinterpreter.py (the self-host pre-check).

**What remains (feature gaps, not validation bugs).**
- `max` SDK (4 files: bundle_order, enqueue_* x2, end_to_end_thunk): needs the max
  package importable plus kernel compilation and device-argument encoding — the
  "no GPU backend" gap the Notes name. Next step: a `max.*` import branch in
  `_load_mojo_sibling_module` that refuses with a Mojo diagnostic (replacing the raw
  Python ModuleNotFoundError traceback), THEN the GPU backend proper.
- ASAN/sanitize build (2 files): `fire.py build` has no `--sanitize address`; needs the
  build flag, `alloc` with real bounds (the interpreter has no `alloc` builtin), and
  `byte_length` on `argv()[0]` (a plain str today, MojoString has the method).
- kgen (1 file): `op_with_unsupported_type_error` validates float8 in the kgen lowering;
  unreachable without a codegen layer that emits the "operation with a type ... is not
  implemented" errors, and the file has no `main` so the interpreter runs nothing at all.
- dot-relative inference (1 file + Category A/B fallout): `simd_bad_size_lowering` dies
  in `eval_DottedLiteral` — `.float32` needs the contextual type (`DType`) the enclosing
  bracket supplies; the interpreter has no contextual dot-relative resolution. Even past
  that, SIMD size validation needs generic-struct parameter exposure (`MojoClass
  .__getitem__` drops the `[Float32, 0]` params, `Self.length` is unresolvable, and
  `Int.is_power_of_two()` is unimplemented in the interpreter) — a separate generic
  machinery gap that Category A files hit too. File as its own bug before starting.
- missing-comptime-parameter validation (adjacent): `param_fn[2]` with one of two type
  params binds None and, when the value is actually CALLED, dies with a raw Python
  TypeError instead of a diagnostic naming the parameter (Category A territory —
  "failed to infer parameter ..." is the offload-side spelling upstream uses; the
  general spelling belongs to the generic-parameters validation work).