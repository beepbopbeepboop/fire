# GPU offload validation NVIDIA PTX part 1: the hand-optimised kernel emitters hard-code the `.entry` signature and the index variables as `.param`s

## Goal

Make every path through `emit_nvidia.emit_kernel` produce the same launch ABI
that `NvidiaEmitter._signature` produces for an ordinary kernel:

* the `.entry` parameter list is the kernel's OWN declared parameters --
  buffers first, then scalars, each in declaration order, with the PTX type
  each annotation resolves to (`.param .u64 <name>` for a pointer,
  `.param .b32`/`.b64`/`.f32`/... for a scalar);
* `__gid`, `__bid`, `__lid`, `__grid`, `__block` are NOT kernel parameters.
  They are `.reg .b32` registers initialised in the prologue from `%tid.x`,
  `%ctaid.x`, `%nctaid.x`, `%ntid.x` exactly as
  `nvidia_ops.INDEX_SPECIAL_REGISTERS` says (see `emit_function`).

## Measured (2026-12-10, this worktree)

`emit_kernel` tries `_try_emit_optimized_pattern` before `emit_function`
(`mojo/backend_gimple/emit_nvidia.py`, the `emit_kernel` at the end of the
file). The five `_emit_*_kernel` methods it dispatches to were added later
(ac903e2d9) and still emit the pre-fix ABI. Two independent defects, both
reproducible with a plain parse + emit, no build:

1. All five hard-code an index-parameter tail. A matvec-shaped kernel emits

       .entry matvec(.param .u64 W, .param .u64 x, .param .u64 y, .param .b32 rows, .param .b32 cols, .param .b32 __gid, .param .b32 __bid, .param .b32 __lid, .param .b32 __grid, .param .b32 __block)

   followed by `ld.param.b32 %gid, [__gid];` (and the other four). The host
   side (`device_glue_nvidia.emit_launch_wrappers` -> `_mg_run` ->
   `mojo_cuda_dispatch`) marshals only buffers and scalars, so on a device the
   driver never supplies those five arguments and the kernel reads them from
   nowhere.

2. All five hard-code the parameter NAMES and types (`W, x, y, rows, cols`;
   `S, k, v, alpha, d`; ...). The detectors for four of them never check the
   names, so a grad-row-shaped kernel whose parameters are `a, c, s, n`
   currently emits

       .entry kern(.param .u64 row, .param .u64 col, .param .f32 s, .param .b32 n, ...)

   -- `row`/`col` are not parameters of this function at all.

## Approach

1. Extract the standard frame out of `emit_function`: preamble, `.entry` line
   from `_signature()`, the `.reg` declarations, the `ld.param` loads and the
   `INDEX_SPECIAL_REGISTERS` declarations/initialisers (including the
   `%tmp_ctaid`/`%tmp_ntid`/`%tmp_tid` temporaries), taking the body lines as
   an argument. One implementation -- the five pattern bodies and the generic
   body must not each spell the ABI again.
2. Rewrite the five `_emit_*_kernel` methods to build only their tuned BODY
   (shared-memory tiling, four-elements-per-thread, ...) and hand it to that
   frame. Replace their `%gid`/`%bid`/`%lid`/`%grid`/`%block` uses with the
   `__gid`/`__bid`/... registers the frame initialises (or keep the local
   names and bind them with `mov.u32` in the body).
3. A pattern whose declared parameter names or types the tuned body cannot
   honour must be REFUSED and fall back to the generic emitter -- returning
   `None` from `_try_emit_optimized_pattern` is the correct answer there, and
   the generic path already lowers all five shapes (nested range loops,
   subscript with a computed index, `+=` on a subscript). Do not invent
   plausible PTX for a type the body does not use correctly; that is this
   emitter's one design rule.

## Acceptance

* For a matvec-shaped kernel, the `.entry` parameters are exactly `W, x, y,
  rows, cols`; for attn_state_update `S, k, v, alpha, d`; for attn_read
  `S, q, o, d`; for swiglu_axpy `out, x, y, k, n`; for grad_row_update
  `row, col, s, n` when the source uses those names.
* No `.param .b32 __gid` (or `__bid`/`__lid`/`__grid`/`__block`) and no
  `[__gid]`-style load survives in any pattern kernel; the five index
  registers appear as `.reg .b32` with their `mov.u32 ..., %...` initialisers.
* A grad-row-shaped kernel whose parameters are `a, c, s, n` emits
  `.entry kern(.param .u64 a, .param .u64 c, .param .f32 s, .param .b32 n)`
  -- or is routed to the generic emitter; either way the names are the
  function's own.
* `python3 test_nvidia_ptx_emitter.py` still passes, and the generic path's
  PTX is otherwise unchanged.
* The test proves the PATTERN path was taken, not a generic fallback: the
  matvec fixture must show `.shared .b8 x_s[4096]`, attn_read `.shared .b8
  q_s[4096]`, attn_state_update `%S_new`, swiglu_axpy `%out3`,
  grad_row_update `%r3_new` (or whatever the implementation uses, asserted
  positively). A test that cannot tell the two paths apart proves nothing.

## Done when

A new file `test_nvidia_ptx_emitter_pattern_abi.py`, run with:

    python3 test_nvidia_ptx_emitter_pattern_abi.py

It parses the five pattern-shaped fixtures above with
`gimple_codegen.Parser`/`py_tokenize`, calls
`emit_nvidia.emit_kernel`, and asserts the `.entry` parameter list (reuse the
`_entry_params` helper shape from `test_nvidia_ptx_emitter.py`), the absence of
index `.param`s and of `ld.param ... [__gid]`, the presence of the
special-register initialisers, and each pattern's own body marker. It also
covers the `a, c, s, n` grad fixture: either its own names in the `.entry`, or
a generic-shaped output with no shared-memory/unrolled body.

Add the file to `tools/suite.py`'s `UNREGISTERED` with
`_STANDALONE_TEST_REASON` (a per-part pin, run directly); do not register a
job.
