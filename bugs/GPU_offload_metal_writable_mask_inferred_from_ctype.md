# GPU offload Metal: the host wrapper infers `_mg_writable` from a C type that never carries `const`

## Measured (2026-12-10, worktree work-9478)

`mojo/backend_gimple/device_glue.py` is the Metal twin of
`device_glue_nvidia.py`, and it carries the same host-wrapper bug the NVIDIA
side fixed on 2026-12-10 (that fix is the `_mg_writable` mask in
`device_glue_nvidia.emit_launch_wrappers`, pinned by
`test_nvidia_ptx_kernel_arg_contract.py`; the NVIDIA bug's part-3 doc was
deleted with its fix). `launch_arg_types` records the claim correctly:

    (a: UnsafePointer[Float32, ImmutAnyOrigin],
     c: UnsafePointer[Float32, MutAnyOrigin], n: Int)
    ->
    LaunchArg(a, ctype='float *', is_buffer=True, width=0, writable=False)
    LaunchArg(c, ctype='float *', is_buffer=True, width=0, writable=True)
    LaunchArg(n, ctype='int32_t', is_buffer=False, width=4, writable=True)

but `emit_launch_wrappers` ignores the field and recomputes the mask as
`[0 if 'const' in str(ctype) else 1 ...]` (device_glue.py, the `_wr` line).
`LaunchArg.ctype` is built from `_ELEM_CTYPE` as `'float *'` and can never
contain `const`, so the emitted wrapper is

    static const uint8_t _mg_writable[] = {1, 1};

when it should be `{0, 1}`. The comment above the line claims the MSL-side
type is `device const float *`; it is not -- the C type is the host
marshalling type, not the MSL declaration.

Consequence at runtime: `runtime/fire_metal.m:411` copies a buffer back only
when `writable[i]` is nonzero, so an immutable buffer is always copied back,
contrary to the kernel's own promise. That is wasted work (the same direction
the NVIDIA doc calls out); if Metal ever validates a read-only binding, the
mask is also the signal it would need to be right.

Measured with the same probe as the NVIDIA doc (parse the annotation list,
call `device_glue.launch_arg_types` + `emit_launch_wrappers`, no build, no
GPU).

## Next step

Same one-line fix as the NVIDIA side: build the mask from the contract,

    _wr = [1 if a.writable else 0 for a in params if a.is_buffer]

delete the `'const' in ctype` inference and the comment justifying it, and pin
it with a test beside `test_metal_codegen.py`'s `TestLaunchArgTypes` that
asserts the emitted `_mg_writable` initialiser equals
`[1 if a.writable else 0 for a in args if a.is_buffer]` for an
Immut/Mut/origin-less kernel. `test_metal_codegen.py` is the existing file
that covers this code; no build and no GPU are needed.

Worth doing in the same round: the two `LaunchArg` classes and the two
`emit_launch_wrappers` bodies are near-identical copies, which is why one bug
had two instances. Consolidating the shared marshalling (the NVIDIA one is the
one now carrying the corrected comment) would leave one place to fix.

## Done when

    python3 test_metal_codegen.py

passes with the mask test above, and a Metal kernel whose first buffer is
`ImmutAnyOrigin` emits `static const uint8_t _mg_writable[] = {0, 1};`.
