# GPU offload validation NVIDIA part 4: NVPTX float8 refusal parity (`op_with_unsupported_type_error.mojo`)

## Goal

On the NVIDIA/PTX path, a `float8_e3m4` value used in a conversion or a
binary operation is refused with the two Modular messages —

- `conversion from 'f8e3m4' to 'f32' is not implemented`
- `operation with a type 'f8e3m4' is not implemented`

— the same wording the host paths already emit (part 8), instead of the
PTX emitter's internal C-type spelling. No PTX is emitted for the
refused kernel.

Parent: `bugs/hard/GPU_offload_validation_nvidia.md` ("NVPTX parity for
`op_with_unsupported_type_error.mojo`"). Test through the existing
`--gpu-target nvidia` spelling / emitter API; the Modular
`--target-accelerator` spelling is part 3 and is not a prerequisite.

## Measured today (2026-12-09, this tree)

Direct emitter probes (`mojo.backend_gimple.emit_nvidia.emit_kernel` over
parsed AST — no compile, no memslot needed):

- Plain kernel (`out[0] = 1.0` with an `UnsafePointer[Float32, …]`
  parameter) emits PTX: `.target sm_70`, `.entry kern(...)`, `st.f32`.
- Kernel with a `Float8_e3m4` parameter raises
  `NvidiaUnsupported: kernel kern: parameter 'x' is 'Float8_e3m4', which
  resolves to the C type '__mojo_f8e3m4' and has no PTX equivalent.` —
  refused, but with our internal C typedef name, not either Modular
  message, and the same text for conversion and operation shapes.
- Host half is fixed and pinned by
  `test_regress_gpu_offload_validation_modular_part8.py` (one shared
  table in `mojo/middle/float8_dtype.py`, refusals at
  `emit_resolve._safe_coerce_emit` and `emit_exprs._lower_binary_tail`).
  Whether a `--gpu-target nvidia` *build* reaches those host chokepoints
  or the PTX emitter first is the worker's first measurement.

Note: the PTX emitter's documented subset does not lower `VarDecl`
statements at all (`statement VarDecl has no PTX lowering yet`, probed
2026-12-09). That is a separate, pre-existing subset limit — out of
scope here; use parameter shapes in the test.

## Scope

- `mojo/backend_gimple/emit_nvidia.py`: `_param_type` (line 258),
  `_type_of` (line 98) and the conversion/binary-op sites in `_call`/
  `_binary` — when a float8 dtype from `mojo/middle/float8_dtype.py` is
  involved, raise `NvidiaUnsupported` carrying the Modular message for
  that shape (conversion vs operation), reusing the one shared table
  rather than a second spelling table in the emitter.
- If the end-to-end `--gpu-target nvidia` build reaches the host
  chokepoints instead, fix there so both targets share the one refusal
  (measure first; do not maintain two wordings).

## Out of scope

- Emitting real `f8e3m4` PTX operations, `VarDecl` lowering in the PTX
  emitter, and any change to the host-path messages pinned by part 8.

## Acceptance

- Emitter-API probe: a kernel taking `Float8_e3m4` and converting it to
  `Float32` raises with `conversion from 'f8e3m4' to 'f32' is not
  implemented`; the binary-operation shape raises with `operation with
  a type 'f8e3m4' is not implemented`. Neither message contains
  `__mojo_f8e3m4` or `resolves to the C type`.
- `fire.py build --gpu-target nvidia` (through `tools/memslot.py --gb 8`)
  of the conversion kernel exits non-zero with the same message, no
  Python traceback.
- Control: the plain `Float32` kernel from the measurement still emits
  PTX containing `.entry kern`.

## Done when

`python3 test_gpu_offload_validation_nvidia_part4.py` exits 0. The test
(new, next to `test_regress_gpu_offload_validation_modular_part8.py`)
pins the three acceptance bullets; the emitter half needs no memslot,
the build half uses `--gb 8`.
