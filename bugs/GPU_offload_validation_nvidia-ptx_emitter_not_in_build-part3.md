# GPU offload validation NVIDIA PTX part 3: one kernel-argument contract, and the host wrapper discards the kernel's writable claim

## Goal

Compute the kernel-argument contract once -- from the kernel's declared
parameters -- and have BOTH sides read it:

* the PTX `.entry` renderer (`NvidiaEmitter._signature`), which must render a
  pointer parameter as exactly `.param .u64 <name>` and never put a state
  space in a `.param` declaration (PTX `.param` has no state space; ptxas
  rejects `.param .global .u64` with "Multiple state spaces"); and
* the host launch wrapper (`device_glue_nvidia.emit_launch_wrappers`), whose
  `_mg_writable` mask must come from the annotation's origin
  (`buffer_is_writable` -> `LaunchArg.writable`), not from a C type string
  that cannot carry it.

## Measured (2026-12-10, this worktree)

`launch_arg_types` gets the writable claim right: for
`(a: UnsafePointer[Float32, ImmutAnyOrigin], c: UnsafePointer[...,
MutAnyOrigin], n: Int)` it returns `LaunchArg.writable == [False, True, True]`.
But `emit_launch_wrappers` ignores the field and recomputes the mask as
`[0 if 'const' in str(ctype) else 1 ...]`, and `LaunchArg.ctype` is built in
`launch_arg_types` from `_ELEM_CTYPE` as `'float *'` -- it never contains
`const`. So the emitted wrapper for that kernel is

    static const uint8_t _mg_writable[] = {1, 1};

when it should be `{0, 1}`. Consequence at runtime: `runtime/fire_cuda.c`
copies a buffer back only when `writable[i]` is nonzero
(`mojo_cuda_dispatch`, the "Copy back only the buffers the kernel could have
WRITTEN" loop), so an immutable buffer is always copied back, contrary to the
kernel's own promise.

On the pointer spelling: `_param_type` returns a state-space-qualified type
(`'.global .f32 *'`) and `_signature` decides pointer-ness with
`ptx_t.endswith('*')` before emitting `.param .u64`. That happens to be right
today, and `test_nvidia_ptx_emitter.py` asserts it -- but under the name
`test_pointer_params_are_global_u64`, which claims the opposite of what its
body checks and is what made the parent doc describe master as emitting
`.param .global .u64`. The declaration decision is also string-suffix
parsing, and `nvidia_ops.ARG_ALLOWED_ADDRESS_SPACES` is defined and never
read.

## Approach

1. Make the pointer decision explicit rather than a rendered-string suffix:
   have `_param_type` return the PTX type together with an `is_pointer` flag
   (a small NamedTuple or a `(ptx_type, address_space_or_None)` pair, the way
   `LaunchArg` already carries `is_buffer`), and render the declaration from
   that flag: `.param .u64 <name>` for a pointer, `.param <type> <name>`
   otherwise. A guard that refuses (raises `NvidiaUnsupported`) if a state
   space keyword would reach the declaration is worth keeping.
2. In `emit_launch_wrappers`, build `_mg_writable` from `a.writable` for each
   buffer (keeping the existing conservative default for an annotation with no
   origin). Delete the `'const' in ctype` inference and the comment that
   justifies it -- it describes a value the code never had.
3. Rename `test_pointer_params_are_global_u64` to a name that matches its
   assertion (e.g. `test_pointer_params_are_param_u64`) and keep its
   assertions; they are correct.

## Acceptance

* For the Immut/Mut/Int kernel above, the emitted wrapper has
  `static const uint8_t _mg_writable[] = {0, 1};`. A kernel whose buffers are
  all `ImmutAnyOrigin` gets `{0}`; all mutable (or origin-less) gets `{1, ...}`.
* `LaunchArg.writable` and the emitted mask agree for every buffer of every
  kernel shape tested (generic, `.func`, and the five pattern shapes) -- i.e.
  the mask is not recomputed from a different source.
* No `.param` line in any emitted kernel contains `.global`, `.const`,
  `.shared` or `.local`; pointer parameters are exactly `.param .u64 <name>`;
  `ld.param.u64` loads and scalar widths are unchanged.
* The generated C for a `--gpu-target nvidia` build still contains the
  sidecar and the launch wrapper (the writable change is one array initialiser,
  not a structure change).
* `python3 test_nvidia_ptx_emitter.py` passes with the renamed test.

## Done when

A new file `test_nvidia_ptx_kernel_arg_contract.py`, run with:

    python3 test_nvidia_ptx_kernel_arg_contract.py

It calls `device_glue_nvidia.launch_arg_types` + `emit_launch_wrappers`
directly on the Immut/Mut/origin-less parameter lists and asserts each
`_mg_writable` initialiser against `LaunchArg.writable`; it emits the same
kernels with `emit_nvidia.emit_kernel` and asserts that no `.param`
declaration carries a state space and that pointer params are `.param .u64`.
No build and no GPU: pure in-process calls, well under a second.

Add the file to `tools/suite.py`'s `UNREGISTERED` with
`_STANDALONE_TEST_REASON` (a per-part pin, run directly); do not register a
job.
