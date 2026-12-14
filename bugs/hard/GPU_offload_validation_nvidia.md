SPLIT: GPU_offload_validation_nvidia-part1, GPU_offload_validation_nvidia-part2, GPU_offload_validation_nvidia-part3, GPU_offload_validation_nvidia-part4, GPU_offload_validation_nvidia-part5, GPU_offload_validation_nvidia-part6, GPU_offload_validation_nvidia-part7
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
- Part 3c **fixed on both paths** (interpreter half 2026-12-08, compiled half 2026-12-09; its bug doc deleted with the fix): the enqueue-time type-encoding and device/host layout checks run before the launch on the interpreter and in the compiled backend's `device_select` pre-pass, pinned by `test_gpu_offload_validation_part3c.py`. The compiled pass runs before import resolution, so `fire.py <file>` and `fire.py build` on the cases exit non-zero with the `constraint failed` diagnostics themselves.
- Part 4: `sanitize_address.mojo`, `sanitize_address_inlined.mojo`, `end_to_end_thunk_with_direct_compile.mojo` — blocked on MAX host runtime / GPU backend respectively. The compiled CPU side of both sanitizer cases is fixed (part 7: `--sanitize address -O3` keeps the inlined `step_b` frame in the ASan report, pinned by `test_gpu_offload_validation_nvidia_part7.py`; 2026-12-13: the typed `alloc[T]({length = N})` spelling both Modular files use now lowers to a heap buffer, so the exact `sanitize_address.mojo` produces the ASan report; the interpreter typed-`alloc` binding landed in round 4 -- see `## Status (2026-12-13)`); what still blocks running the Modular GPU cases is the device/MAX runtime, not the sanitizer.
- NVPTX parity for `op_with_unsupported_type_error.mojo` (cross-compile to `--target-accelerator nvidia:sm_90a`).
- Bundle-order diagnostics for the A100 target (`compile_offload_bundle_order.mojo`): the `constraint failed` refusals and their mangled-name order are fixed on both paths (part 2, 2026-12-09; pinned by `test_gpu_offload_validation_nvidia_part2.py`). Still open: thunk metadata routing and NVPTX emission for that case (parts 3–5).

## Dispositions (2026-11-13, kept)
- part1 (triage) landed 2026-11-13; doc deleted, matrix in `## Triage (part 1)` below.
- part3 dispositioned 2026-11-13 (BLOCKED: needs MAX `DeviceContext` / `compile_function` + compiled-kernel metadata and `DevicePassable` device encoding/layout support not present here) — pinning test `test_gpu_offload_validation_part3.py`, doc deleted.
- part4 dispositioned 2026-11-13: `test_regress_gpu_offload_validation_modular_part4.py` pins SIMD-width guards and records ASAN/FP8/NVPTX blockers.
- part8 fixed 2026-11-15 interpreter + 2026-11-16 compiled host: float8 conversion/operation refusals on both host paths — pinned by `test_regress_gpu_offload_validation_modular_part8.py`. Only the NVPTX half remains, target-specific.

## Replan (2026-11-16): parts 5-8 fixed; remaining work is parts 4
Parts 5-8 fixed and their docs deleted, and part 3 was finished on both paths
on 2026-12-09. Remaining open work: part 4 (blocked on MAX host runtime /
sanitizer+GPU backend).

| part | doc | covers | pinned by |
|---|---|---|---|
| 5 | fixed 2026-11-15, doc deleted | under-supplied specialization is a diagnostic, not `None` | `test_regress_gpu_offload_validation_modular_part5.py` |
| 6 | (no doc filed) | compiled half: build refuses instead of answering `0` | `test_regress_gpu_offload_validation_modular_part6.py` |
| 7 | fixed 2026-11-16, doc deleted | `compile_info` refuses unsliceable runtime-pointer kernel | `test_regress_gpu_offload_validation_modular_part7.py` |
| 8 | fixed 2026-11-15 interp + 2026-11-16 compiled host | float8 conversion/operation refusals on both host paths | `test_regress_gpu_offload_validation_modular_part8.py` |

## Status (2026-12-14, branch `work/a20n260-gpu-offload-validation-nvidia`, round 6): interpreter `enqueue_fill` + `compile_function` spellings landed

Partial fix landed (this doc stays open for the items under "Remains" below):

- **Interpreter (`myinterpreter.py`):** two missing `_MojoDeviceContext` members the exact-file `end_to_end_thunk_with_direct_compile.mojo` shape needs now run interpreted. `enqueue_fill(dst, value)` shares `enqueue_memset`'s serial buffer loop (the CPU-simulated fill and memset are the same write). `compile_function[kernel](...)` answers a `_MojoCompiledKernel` token wrapping the kernel (call arguments accepted and ignored — launch metadata a CPU simulation has no use for), and `enqueue_function[token](...)` unwraps it in `_MojoEnqueueFunctionAccessor`, so a launch through the compiled value runs and is argument-checked exactly like the direct launch. Before: both refused with `AttributeError: '_MojoDeviceContext' object has no attribute ...` on the exact-shaped probe; the other exact-file spellings measured already-working interpreted (`with DeviceContext() as ctx` via the existing `__enter__`/`__exit__`, and a `Pointer[Float32, MutAnyOrigin]` kernel parameter).
- **Pins:** `test_exact_shape_interpreter_runs_the_max_surface` and `test_exact_shape_nvidia_sidecar_has_exactly_one_entry` in `test_gpu_offload_validation_nvidia_part5.py` — one exact-shaped program (with-block, fill, direct launch, compiled-value launch; kernel increments its slot) prints `0.0 / 1.0 / 2.0` interpreted, and its NVIDIA generation carries exactly one `.entry kern` and one kernel-count definition.
- **Compiled side measured (unchanged this round):** the exact-shaped probe generates one `.entry` for nvidia (the `Pointer[...]` parameter and the `compile_function` registrar already classify correctly), and the host build still stubs the launch methods (`unavailable in compiled mode`) as every GPU probe does. The `.visible` prefix and the hash-suffixed linkage name are still absent (the emitter still writes `.entry kern`), and interpreted `f.__name__` still refuses (`MojoFunction` has no `__name__`) — both remain below.
- **Measured:** part 5 exits 0 under `tools/memslot.py --gb 8` (6 tests, including its two builds); part 7 exits 0 ("OK: part 7 inlined-frame report"). Neighbours green under memslot gb8: part 6 (13 passed), part 3c (15 OK), part 2 (5 OK). `MEMLIMIT_GB=8 python3 tools/suite.py stdlib-syntax` exit 0 (1 passed, peak 4.4 GB).

Remains (unchanged in kind; the interpreter `enqueue_fill`/`compile_function` loci are now closed): the `.visible .entry shared_kernel_<hash>` FileCheck spelling and `@__name__` linkage name on the compiled emitter; NVPTX cross-compile of exported functions; bundle-order thunk metadata routing and NVPTX emission; CUDA-device execution (no toolkit/device here).

## Status (2026-12-14, branch `work/a20n248-gpu-offload-validation-nvidia`, round 5): interpreter `dealloc(ThinAllocation(...))` freeing spelling landed

Partial fix landed (this doc stays open for the items under "Remains" below):

- **Interpreter (`myinterpreter.py`):** the freeing half of round 4's token now runs interpreted. `eval_CallExpr` intercepts the exact compiled shape of `_lower_dealloc_thin_allocation` (`mojo/backend_gimple/emit_calls.py`) -- bare `dealloc`, one positional argument, no call kwargs; the argument a `.unsafe_with_layout(...)` call whose own arguments are never evaluated (the compiled arm ignores them too, and evaluating a `Layout[...]` argument would lose it); its object a bare-name `ThinAllocation` call with no positional args and exactly one `unsafe_owned_ptr` keyword -- gated off for any `dealloc` binding in scope (a user `def dealloc`, a local, a parameter keep the generic dispatch), like the round-4 `alloc` arm. Only the pointer expression is evaluated; freeing is `_MojoPointer.free()`, a no-op here (Python's GC owns the buffer), the same answer the interpreter already gives `p.free()`. A matched shape whose `unsafe_owned_ptr` is not a pointer refuses with `TypeError` (the interpreter analogue of the compiled arm's non-pointer refusal); the positional `ThinAllocation(p)` spelling is not intercepted and falls through to the `dealloc` NameError, no guessed shape.
- **Pins:** `test_interpreter_dealloc_thin_allocation_spelling` in `test_gpu_offload_validation_nvidia_part7.py` -- over a typed-`alloc` leak (sum 42, then continuation after the free), over an `UnsafePointer[Int].alloc` block with no layout argument, the user-`def dealloc` shadow control (generic dispatch refuses on the inner `ThinAllocation` name, never a silent free), the positional-spelling refusal, and the non-pointer `TypeError`.
- **Measured:** before, `fire.py run` on the alloc+dealloc probe refused at the callee (`use of unknown declaration 'dealloc'`, exit 1); after, it prints the block sum and continues past the free (exit 0). The part 7 file exits 0 under `tools/memslot.py --gb 8`, including its compiled half. Neighbours green under memslot gb8: part 6 (13 passed), part 3c (15 OK), part 2 (5 OK), `test_argv_list_pop.py` OK, `test_formal_sys.py` PASS=13, and `test_node_allocation_api_is_lowered` OK. `MEMLIMIT_GB=8 python3 tools/suite.py stdlib-syntax` exit 0 (1 passed, peak 4.3 GB).

Remains (unchanged in kind; the interpreter `dealloc(ThinAllocation(...))` locus is now closed): `end_to_end_thunk_with_direct_compile.mojo` exact-file MAX surface; NVPTX cross-compile of exported functions; bundle-order thunk metadata routing and NVPTX emission; CUDA-device execution (no toolkit/device here).

## Status (2026-12-13, branch `work/a20n244-gpu-offload-validation-nvidia`, round 4): interpreter typed-`alloc` binding landed; exact file now reaches its deliberate OOB write interpreted

Partial fix landed (this doc stays open for the items under "Remains" below):

- **Interpreter (`myinterpreter.py`):** the typed memory `alloc` spellings the compiled backend lowers (`_alloc_typed_leak_parts` / `_layout_single_elem` in `mojo/backend_gimple/emit_calls.py`) now run interpreted. `eval_CallExpr` intercepts the exact compiled shapes -- typed `alloc[T]({length = N})`, `alloc[T](Layout[T](length=N))`, `alloc[T](Layout[T].single())`, and untyped `alloc(Layout[S].single())` -- gated off for any `alloc` binding in scope (a user generic `def alloc`, a local, a parameter keep the generic dispatch), and reads the count from the AST (`DictExpr.struct_fields` / the `Layout` kwargs), never by evaluating the layout (which would lose `length` to `{}`). The result is a `_MojoThinAllocation` token whose `unsafe_leak()` hands out a `_MojoPointer` over the same buffer, so the chained Modular spelling and the stored-then-leaked form both work. Scalar slots start at the calloc zero the compiled `_alloc_n_<T>` helper produces (Int `0`, Float `0.0`, Bool `False`; other element types start as the `None` slot the interpreter's existing alloc buffers use), and a count under 1 backs one slot, mirroring that helper's `calloc(n < 1 ? 1 : n)` guard. A layout with no `length`, a plain-int argument, and a multi-element bracket are NOT intercepted (no guessed size; the same refusal as the compiled helpers), falling through to the `alloc` NameError. `UnsafePointer[T].alloc(n)` also runs interpreted now (it raised `AttributeError` on `_MojoUnsafePointerType`, whose docstring already claimed it), returning a fresh `_MojoPointer` buffer.
- **Pins:** `test_interpreter_typed_alloc_spellings` in `test_gpu_offload_validation_nvidia_part7.py` -- the dictionary spelling with `unsafe_offset` stores (part 6's compiled probe shape, sum 42), a variable count with the unwritten-slot zero, `Layout[T](length=N)`, both `.single()` shapes, the stored token leaked twice over one buffer, the Float64 zero, `UnsafePointer[Int].alloc(2)`, the exact inlined shape (in-bounds with an empty `argv()[0]` prints 42; with a normal `argv()[0]` the deliberate OOB write refuses with `IndexError`), the user-generic-`alloc` shadow control (99), and the no-length / multi-element refusals.
- **Measured:** the part 7 file exits 0 under `tools/memslot.py --gb 8`, including its compiled half (the `-O3`/`-O0` sanitized and plain `-O3` builds). Neighbours green under memslot gb8: part 6 (13 passed, including both compiled typed-alloc pins), part 3c (15 OK), part 2 (5 OK), `test_argv_list_pop.py` OK, `test_formal_sys.py` PASS=13, and `test_node_allocation_api_is_lowered` OK. `MEMLIMIT_GB=8 python3 tools/suite.py stdlib-syntax` exit 0 (1 passed, peak 4.3 GB).
- **Exact Modular file, interpreter (measured):** `fire.py run` on the exact-file shape no longer refuses at the alloc line; it runs `step_b` and its list-backed `_MojoPointer` refuses the deliberate out-of-bounds write (`IndexError: list assignment index out of range`, exit 1) -- the interpreter analogue of the compiled ASan report, and the failure locus has moved from the declaration to the write the case exists to exercise.

Remains (unchanged in kind, typed-`alloc` interpreter locus now closed): `end_to_end_thunk_with_direct_compile.mojo` exact-file MAX surface; NVPTX cross-compile of exported functions; bundle-order thunk metadata routing and NVPTX emission; CUDA-device execution (no toolkit/device here); and the interpreter `dealloc(ThinAllocation(...).unsafe_with_layout(...))` freeing spelling (compiled half landed round 1; the exact Modular files do not use it).

## Status (2026-12-13, branch `work/a20n192-gpu-offload-validation-nvidia`, round 3): interpreter half of the callable `argv()` spellings; `-O3` ASan run asserted green

Partial fix landed (this doc stays open for the items under "Remains" below):

- **Interpreter (`myinterpreter.py`):** the Mojo callable `argv()` spellings round 2 lowered on the compiled path (`a8261f8bc`) now run interpreted too. Bare `argv()` with no `argv` binding in any enclosing scope answers the current process-argument list; the bound spellings (`from sys import argv`, `from std.sys import argv`, `sys.argv()`) answer it by identity against the `_SysProxy`'s current list (rebound-aware via `_current_argv()`), no-argument only. `_SysProxy` dresses plain host `str` argv elements as `MojoString` in place, and `eval_MemberExpr` answers the MojoString-only member names (`byte_length`, `ascii_rjust`, …) on a plain `str` from a host boundary instead of reporting no attribute. The shadow controls keep the generic dispatch: a same-module `def argv` answers its own value, a local/parameter `argv` list and `sys.argv(1)` refuse the call.
- **Pins:** `test_interpreter_argv_spellings` in `test_gpu_offload_validation_nvidia_part7.py` — from-import / `sys.argv()` / bare / `std.sys` callable spellings with `byte_length()` (6 UTF-8 bytes for `héllo`, pinning the method not a char count), list spelling + iteration + `pop`/`append` + `sys.argv` rebind unchanged, user-`def` control, local/parameter/arity refusals, and a plain host `str` appended after construction.
- **Measured:** the part 7 file exits 0 under `tools/memslot.py --gb 8`, including its compiled half: the `-O3` sanitized exact-file-shape build's run now asserts the `heap-buffer-overflow` report with the `step_b` frame (no dyld skip was printed, so round 2's dyld-initializer blocker did not reproduce at this HEAD in this worktree), plus the `-O0` sanitized and plain `-O3` runs. Neighbours green under memslot gb8: part 6 (13 passed), part 3c (15 OK), part 2 (5 OK), `test_argv_list_pop.py` OK, `test_formal_sys.py` PASS=13. `MEMLIMIT_GB=8 python3 tools/suite.py stdlib-syntax` exit 0 (1 passed, peak 4.3 GB); no compiled-backend files touched in this round.
- **Exact Modular file, interpreter (measured):** still refuses, now only at the typed-alloc line — `NameError: name 'alloc' is not defined` at `alloc[Int]({length = 1}).unsafe_leak()`; the `argv()[0].byte_length()` half of that file answers (above). The interpreter typed-`alloc` binding is the remaining interpreter locus.

Remains (unchanged in kind): the interpreter typed-`alloc[Int]({length = N}).unsafe_leak()` binding so `sanitize_address_inlined.mojo` runs interpreted; `end_to_end_thunk_with_direct_compile.mojo` exact-file MAX surface; NVPTX cross-compile of exported functions; bundle-order thunk metadata routing and NVPTX emission; CUDA-device execution (no toolkit/device here).

## Status (2026-12-13, branch `work/a20n144-gpu-offload-validation-nvidia`, round 2): callable `argv()` spelling lowered on the compiled path; `-O3` ASan run dyld-blocked

Partial fix landed (this doc stays open for the items under "Remains" below and in the 2026-12-13 round-1 entry):

- **Compiled backend (`mojo/backend_gimple/emit_calls.py`):** `_is_sys_argv_call` / `_lower_sys_argv_call` in `_lower_call` now lower the Mojo callable spelling of the process arguments — bare `argv()`, `from sys import argv` (which lands in `_unresolved_import_aliases` and measured as the weak `argv: unavailable in compiled mode (imported from an unresolved external/relative module)` stub), and `sys.argv()` — to the existing `sys.argv` read arm's exact shape: the `MojoList *` from `mojo_get_argv()` with element type `char *`. Measured in-process (`compile_to_gimple`) on the exact-file shape (typed alloc + `step_b`/`step_a` + `argv()[0].byte_length()` offset): before, `mojo_get_argv` count 0 / `mojo_strlen` 0 / stub 2; after, 1 / 1 / 0, with the subscript lowering to `mojo_list_get_str_checked` and `byte_length()` to `mojo_strlen`. The arm is gated OFF for a same-module `def argv`, a local `argv` binding, an import from a non-sys module, and a tier-3 sibling `argv` (all keep generic dispatch; the same-module-def control is pinned). The `sys.argv[0]` list spelling was already correct and is byte-unchanged.
- **Build/run measurement:** `--sanitize address -O3` build of the exact-file shape exits 0 (generated C compiles and links). The run cannot be measured in this worktree: the fresh auto-built stdlib dylib dies in its dyld initializer before `main` — `Unhandled exception: AttributeError: __dataclass_fields__` via `_colorize_..._no_colors` / `__colorize_toplevel_ctor` / `_sub_I_65535_0` (exit 1, no ASan report). This is the a20n91 lane's unlanded `__dataclass_fields__` registration fix, measured here on a fresh dylib with no main-tree dylib substituted (round 1's `_typing_Literal` flat-namespace signature is the sibling form of the same fresh-dylib blocker; this worktree's dylib lists undefined `_typing_init`, `_dataclasses_init`, `_py_warnings_init`). So part 7's inlined-frame assertion at `-O3` is pinned in-process (C shape) plus build-success; the run half stays a skip-on-that-signature in the pin until the dylib initializer is fixed upstream.
- **Pins:** `check_inlined_argv_o3` in `test_gpu_offload_validation_nvidia_part7.py` — in-process counts for the exact-file shape and the user-`argv` shadow control, then the `-O3` sanitized build and (when a binary can start) the `heap-buffer-overflow` + `step_b` frame assertions. Run here: in-process + build pass; run sub-check reports the dyld skip above.
- **Interpreter (measured, unchanged):** the exact-file shape still does not run interpreted — `alloc` is an unknown declaration there (round 1's typed-alloc lowering is compiled-only), `from sys import argv` binds the `_SysProxy` list (`'list' object is not callable`), and `sys.argv[0].byte_length()` fails `'str' object has no attribute 'byte_length'` (`myinterpreter.py` `_SysProxy` argv elements are plain `str`, not `MojoString`). Loci if pursued: `myinterpreter.py` `_SysProxy.argv` / from-import resolution for `sys`, and the interpreter's `alloc` binding. Not needed for the ASan `-O3` case, which is compiled-only.

Verification: `MEMLIMIT_GB=8 python3 tools/suite.py stdlib` exit 0 (1 passed, `stdlib-dylib` disabled pre-existing); part 6 no-build unit pins and part 7's wall-budget pin pass. Existing part 6/7 build+run pins are dyld-blocked in a fresh worktree for the reason above (pre-existing, round 1).

Remains (unchanged in kind): the `-O3` ASan **run** of the exact-file shape once the dylib initializer lands; `end_to_end_thunk_with_direct_compile.mojo` exact-file MAX surface; NVPTX cross-compile of exported functions; CUDA-device execution (no toolkit/device here, `nvcc`/`ptxas`/`cuda.h`/`nvidia-smi` all absent, measured).

## Status (2026-12-13, branch `work/a20n16-gpu-offload-validation-nvidia`): typed `alloc` spelling lowered; sanitize case fixed on the compiled path

Partial fix landed (this doc stays open for the items under "Remains"):

- **Parser (`fire_compiler.py`):** `{field = value}` struct-initializer fields are preserved on the new `DictExpr.struct_fields` (`[(name, value_expr), ...]`) instead of parsed-and-discarded. `pairs` stays empty for this spelling, so every existing `pairs` consumer (interpreter dict evaluation, default-initializer detection) sees no behaviour change — measured: interpreter `{1: 2}` / `{}` probes unchanged.
- **Compiled backend (`mojo/backend_gimple/emit_calls.py`):** `_lower_alloc_single_leak` now also lowers `alloc[T]({length = N}).unsafe_leak()` and `alloc[T](Layout[T](length=N)).unsafe_leak()` (via `_alloc_typed_leak_parts`) to the shared `_alloc_n_<T>(N)` heap buffer — the typed spelling Modular's own `sanitize_address.mojo` / `sanitize_address_inlined.mojo` use. The pre-existing `alloc(Layout[S].single())` shape is unchanged (pinned by `test_generic_struct_local_linked_list.py::test_node_allocation_api_is_lowered`, re-run green in-process). A layout with no `length` field does not match (no guessed size).
- **Pins:** two new tests in `test_gpu_offload_validation_nvidia_part6.py` — in-bounds typed alloc writes/reads back (`42`), and a one-past-the-end typed write is stopped by ASan (`WRITE of size 8`).

Measured on the exact Modular file (compiled path, `--sanitize address -O0`):

- Before this fix: build exits 0 but the run segfaults inside `mojo_list_set_int` — the leaked value was a generic-call stub temp, so `p[unsafe_offset=1] = 4` went through the list-subscript path. No ASan report.
- After: `ERROR: AddressSanitizer: heap-buffer-overflow`, `WRITE of size 8`, `0 bytes after 8-byte region`, frame at `sanitize_address.mojo:28` (C name `_gimple_main`; Modular's FileCheck spells the frame `sanitize_address::main()` — file/line and report shape match, the name spelling does not).
- `compile_offload_bundle_order.mojo` (exact file, interpreter): the five `constraint failed:` refusals in mangled-name order (`alpha_kern, bb, middle_kern, yy, zebra_kern`), exit 1, no traceback — re-verified unchanged.

Environment blocker measured (separate from this fix): in a fresh worktree at this HEAD under Python 3.15, the auto-built `build/libmojostdlib.arm64.dylib` carries undefined `_typing_Literal`, `_typing_init`, `_dataclasses_init` and `_py_warnings_*` symbols (it does not link libpython), so every compiled binary dyld-aborts at load with `symbol not found in flat namespace '_typing_Literal'`. This predates the fix above (the same dylib was produced by the unmodified tree) and blocks the run step of every compiled-path pin in a fresh worktree; verification above used the workaround of building first, then swapping in the main tree's 2026-12-12 dylib (`build/` is git-ignored) before running. The two new pins fail at exactly that run step here for that reason alone. Needs its own bug/lane.

Remains (unchanged in kind, now better located):

- `sanitize_address_inlined.mojo` exact file: the typed-`alloc` half is fixed above, but the file drives the offset from `argv()[0].byte_length()` and needs the inlined `step_b` frame at `-O3`; part 7 pins the inlined frame with the `UnsafePointer.alloc` spelling — the exact-file `argv` path at `-O3` is unmeasured.
- `end_to_end_thunk_with_direct_compile.mojo` exact file: MAX surface beyond the part-5 probe (`with DeviceContext()`, `enqueue_fill`, `Pointer[...]` kernel parameter, `@__name` linkage name and Modular's `.visible .entry shared_kernel_<hash>` FileCheck spelling).
- NVPTX cross-compile (`--emit asm --target-accelerator nvidia:sm_90a`) of `op_with_unsupported_type_error.mojo`'s exported non-kernel functions; part 4 pins the kernel-shaped refusals, part 8 the host half.
- Real CUDA-device execution (PTX end-to-end half 2): no toolkit/device in this environment; it skips by design. The host `DeviceContext` remains the CPU-simulated shim — there is still no device backend in this tree.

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
| `enqueue_function_device_passable_closure_arg_error.mojo` | ✅ **Fixed on both paths (part 3c, interpreter 2026-12-08, compiled 2026-12-09):** `enqueue_function[kernel](...)` refuses a capture whose device encoding is not the declared parameter type with `constraint failed: argument #N … is not encodable as the declared function argument type …`; pinned by `test_gpu_offload_validation_part3c.py` on both paths. | `feasible-without-gpu-backend` (validation itself is elaboration-side) | ✅ done (part 3c) |
| `enqueue_function_device_passable_closure_arg_layout_error.mojo` | ✅ **Fixed on both paths (part 3c, interpreter 2026-12-08, compiled 2026-12-09):** a `DevicePassable` capture whose `DeviceTypeEncoder.size_of` differs from `host_layout_size` is refused with `constraint failed: … encodes to N bytes but the host layout is M bytes; host_args=(...)`; pinned by `test_gpu_offload_validation_part3c.py` on both paths. | `feasible-without-gpu-backend` | ✅ done (part 3c) |
| `sanitize_address.mojo` | ✅ Fixed on the compiled path (2026-12-13): typed `alloc[Int]({length = 1})` lowers to a heap buffer and `--sanitize address -O0` stops the OOB write with the ASan report (frame name `_gimple_main`, not Modular's `sanitize_address::main()` spelling); pinned by `test_gpu_offload_validation_nvidia_part6.py` (typed-spelling tests). | `feasible-without-gpu-backend` | ✅ done (compiled CPU side) |
| `sanitize_address_inlined.mojo` | Compiled `argv()` spelling lowered (`mojo_get_argv` + `mojo_strlen`, round 2 above); `-O3` ASan run asserts the `heap-buffer-overflow` + `step_b` frame in part 7 (round 3 measured, no dyld skip). Interpreter `argv()` spellings + `MojoString` elements fixed round 3; interpreter typed-`alloc` binding fixed round 4 (exact file interpreted now reaches the deliberate OOB write and refuses with the list-bounds `IndexError`; the in-bounds form prints 42, pinned in part 7). | `modular-target-specific` | 🎯 see this doc (device/MAX remains only) |
| `op_with_unsupported_type_error.mojo` | ✅ Fixed host paths (part 8): refuses conversion/operation, exit 1, no traceback. 🎯 NVPTX half untested. | host: `feasible-without-gpu-backend`; NVPTX: target-specific | ✅ host done · 🎯 NVPTX |
| `end_to_end_thunk_with_direct_compile.mojo` | 🎯 `max` import resolves (part 3a); no PTX/offload metadata path. | `modular-target-specific` | 🎯 see this doc |
| `simd_bad_size_lowering.mojo` | ✅ Fixed (part 4): rejects 0/-1/3 with `!kgen.simd<N, f32>` diagnostic on both paths. | `feasible-without-gpu-backend` | ✅ done |

### Done when (part 1)

`python3 test_regress_gpu_offload_validation_modular_part1.py` exits 0. It checks the section carries one row per case with a follow-up, that importing `max.gpu.host` now resolves on both paths (part 3a), and that part 4's interpreter SIMD guard is intact.
