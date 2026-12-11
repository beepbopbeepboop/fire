# GPU offload validation NVIDIA PTX part 2: every index variable's `y`/`z` component lowers to the `x` register

## Goal

Lower the index variables dimension-correctly, on both spellings that reach
this emitter:

* the attribute spelling (`thread_idx.y`, `block_idx.z`, `grid_dim.y`,
  `block_dim.z`, `global_idx.y`, `global_idx.z`), handled by
  `NvidiaEmitter._member` through `nvidia_ops.index_var`; and
* the intrinsic spelling the stdlib itself compiles to
  (`llvm_intrinsic["llvm.nvvm.read.ptx.sreg.tid.y", UInt32,
  has_side_effect=False]()`), handled by `nvidia_ops.llvm_nvvm` through
  `LLVM_NVVM_INDEX_FAMILIES`.

For dimension `d` in `x`/`y`/`z` the meaning is the stdlib's own
(`std/_gpu/primitives/id.mojo`): `thread_idx.d` = `%tid.d`, `block_idx.d` =
`%ctaid.d`, `grid_dim.d` = `%nctaid.d`, `block_dim.d` = `%ntid.d`, and
`global_idx.d` = `block_idx.d * block_dim.d + thread_idx.d` -- per dimension,
NOT the flat `blockIdx.x * blockDim.x + threadIdx.x` the emitter uses for
every component today.

## Measured (2026-12-10, this worktree)

* `nvidia_ops.INDEX_PARAM_NAMES` maps a base name to ONE register with no
  dimension (`'global_idx': '__gid'`, `'thread_idx': '__lid'`, ...), and
  `INDEX_SPECIAL_REGISTERS` contains only the `.x` registers. So
  `thread_idx.y` emits `mov.b32 a, __lid;` (`__lid` is `%tid.x`),
  `block_idx.z` -> `__bid` (`%ctaid.x`), `grid_dim.y` -> `__grid`
  (`%nctaid.x`), `block_dim.z` -> `__block` (`%ntid.x`), and both
  `global_idx.y` and `global_idx.z` -> `__gid`.
* `llvm_nvvm` has the same hole: it returns the family's register for any
  dimension character, so `llvm.nvvm.read.ptx.sreg.tid.y` also emits `__lid`.
  This is the spelling that matters most, because the stdlib's
  `thread_idx`/`block_idx`/... accessors compile to exactly these intrinsics
  (see `_ThreadIdx.__getattr_param__`).

## Approach

1. Make the index mapping a function of `(base, dim)`:
   `nvidia_ops.index_var(base, dim)` (or a `{base: {dim: register}}` table)
   replacing the base-only dict. `llvm_nvvm`'s dimension-suffixed families
   must return the same per-dimension register.
2. Extend `INDEX_SPECIAL_REGISTERS` with the y/z registers and their
   initialisers: `__lidy <- %tid.y`, `__lidz <- %tid.z`, `__bidy <-
   %ctaid.y`, `__bidz <- %ctaid.z`, `__gridy <- %nctaid.y`, `__gridz <-
   %nctaid.z`, `__blocky <- %ntid.y`, `__blockz <- %ntid.z`, and `__gidy`/
   `__gidz` from the y/z versions of the three `mad.lo.u32` operands (the
   `%tmp_*` temporary declarations the prologue already emits must grow the
   y/z ones). Keep `__gid`/`__lid`/... as the `.x` registers, so a 1-D
   kernel's bodies are untouched.
3. Pass the member through `_member` and `_type_of` (the type stays `.b32`).
   Do not touch `lane_id`/`warp_id`/`warps_per_block`: their call lowering is
   a separate gap, not part of the dimensions.

## Acceptance

* `thread_idx.y` emits a `.reg .b32 __lidy;` declaration and `mov.u32 __lidy,
  %tid.y;`, and the body reads `__lidy` (not `__lid`); `thread_idx.z` likewise
  from `%tid.z`.
* `block_idx.z` reads `%ctaid.z`, `grid_dim.y` reads `%nctaid.y`,
  `block_dim.z` reads `%ntid.z`, each through its own declared register.
* `global_idx.y` is computed from `%ctaid.y`, `%ntid.y`, `%tid.y` and
  `global_idx.z` from `%ctaid.z`, `%ntid.z`, `%tid.z`; neither is `__gid`.
* The intrinsic spelling gives the identical register as the attribute
  spelling for the same dimension (`llvm.nvvm.read.ptx.sreg.tid.y` and
  `thread_idx.y` both `__lidy`; same for `ctaid.z`, `nctaid.y`, `ntid.z`).
* All six y/z registers are distinct from each other and from the `.x`
  registers, every register used is declared, and every branch target is
  defined (the invariants `test_nvidia_ptx_emitter.py`'s
  `PtxStructureMixin` already encodes).
* `global_idx.x` still lowers to `__gid` from `%ctaid.x * %ntid.x + %tid.x`,
  and `python3 test_nvidia_ptx_emitter.py` still passes.

## Done when

A new file `test_nvidia_ptx_emitter_index_dims.py`, run with:

    python3 test_nvidia_ptx_emitter_index_dims.py

It emits one kernel per spelling (the six attribute components and the
matching `llvm.nvvm.*` intrinsics) with `emit_nvidia.emit_kernel`, and asserts
the special register each component reads, that the six y/z registers differ
from one another and from the `.x` register, and that the two spellings agree
per dimension. It also pins `global_idx.x` -> `__gid` and runs the structural
invariants (declared registers, defined branch targets) over each output.

Add the file to `tools/suite.py`'s `UNREGISTERED` with
`_STANDALONE_TEST_REASON` (a per-part pin, run directly); do not register a
job.
