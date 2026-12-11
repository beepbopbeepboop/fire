# GPU offload: device_glue.py and device_glue_nvidia.py duplicate the host marshalling

## Measured (2026-12-10)

`mojo/backend_gimple/device_glue.py` (Metal) and
`mojo/backend_gimple/device_glue_nvidia.py` (NVIDIA PTX) carry near-identical
copies of the same host-side contract:

- `_SCALAR_WIDTH`, `_IMMUTABLE_ORIGINS`, `buffer_is_writable`,
  `LaunchArg` (NamedTuple with `writable` and `length`),
  `launch_arg_types`, `element_count_index`, `_GRID`,
  `emit_launch_wrappers` (the `_mg_bufs` / `_mg_sizes` / `_mg_scalars` /
  `_mg_widths` / `_mg_writable` table generation).

The same bug has already landed twice because of this. The writable-mask
inference (`'const' in ctype`) was wrong in the Metal copy and correct in the
NVIDIA copy only after a separate fix; fixed in device_glue.py on 2026-12-10
by deriving `_mg_writable` from `LaunchArg.writable`. The two copies now differ
in their comments and grid wording, not in logic, which is the drift that let
the bug in.

## Next step

Move the shared marshalling (the contract above, plus the `_mg_*` table
emission) into one module, e.g. `mojo/backend_gimple/device_glue_common.py`,
parameterised by the runtime entry point (`_mg_run` for Metal,
`_mg_run` / its PTX twin for NVIDIA) and the per-backend grid wording. Both
`device_glue.py` and `device_glue_nvidia.py` then import it and keep only what
is backend-specific (MSL emission vs PTX emission and the runtime call shape).
Callers (`emit_calls.py`, `test_metal_codegen.py`,
`test_nvidia_ptx_kernel_arg_contract.py`) keep their current names via
re-export so the change is a move, not an API break.

Quick test: `python3 test_metal_codegen.py` and
`python3 test_nvidia_ptx_kernel_arg_contract.py` both pass unchanged, and the
`_mg_writable` regression test
(`TestLaunchArgTypes.test_writable_mask_is_the_origin_not_the_c_type`) still
passes. The emitted C for an existing kernel is byte-identical before and after
(`cmp` the generated wrapper text).
