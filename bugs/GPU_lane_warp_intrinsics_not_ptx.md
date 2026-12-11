# GPU offload validation NVIDIA: the lane/warp NVVM intrinsics lower to C-style expressions, not PTX, and instruction-valued intrinsics cannot be statements

## Symptom

`nvidia_ops.LLVM_NVVM_FNS` puts register-valued intrinsics and real PTX
INSTRUCTIONS in one string table, and `emit_nvidia._llvm_intrinsic_call`
returns that string as if it were an expression. The stdlib reaches these
through the exact shapes below (`std/_gpu/primitives/id.mojo`'s `lane_id()` /
`warp_id()` / `warps_per_block()` compile to `llvm.nvvm.read.ptx.sreg.*`), so
a real stdlib kernel gets invalid PTX:

    a = llvm_intrinsic["llvm.nvvm.read.ptx.sreg.laneid", Int32, has_side_effect=False]()
    # emits: mov.b32 a, (__lid % 32);
    a = llvm_intrinsic["llvm.nvvm.read.ptx.sreg.warpid", Int32, has_side_effect=False]()
    # emits: mov.b32 a, (__lid / 32);
    a = llvm_intrinsic["llvm.nvvm.read.ptx.sreg.nwarpid", Int32, has_side_effect=False]()
    # emits: mov.b32 a, (__block / 32);

`(__lid % 32)` is not a PTX operand, so ptxas rejects the module. A barrier
used as a statement does not lower at all:

    llvm_intrinsic["llvm.nvvm.barrier0", NoneType, has_side_effect=True]()
    # NvidiaUnsupported: kernel kern: statement ExprStmt has no PTX lowering yet.

and the same table's `shfl.*` / `vote.*` / `membar.*` entries are instruction
text returned by an expression path (their branch in
`_llvm_intrinsic_call` appends `;` and returns it as a value).

`nvidia_ops.INDEX_PARAM_NAMES['lane_id'] = '(__lid % 32)'` is the same C-style
text: as a bare identifier it is refused (`'lane_id' is not a parameter` from
`_ident`), and as a member expression (`lane_id.x`) it is reachable and
returns the parenthesised text as an operand, so it is a second, silent route
to the same invalid PTX rather than a working one.

## Expected

* `lane_id` is `and.b32 %r, __lid, 31;`, `warp_id` is `shr.u32 %r, __lid, 5;`,
  `warps_per_block` is `shr.u32 %r, __block, 5;` (32 lane bits is
  `WARP_SIZE`; keep it in one named constant rather than three literals).
  Deliverable as a declaration plus a computed register, the way every other
  emitter temporary is.
* `llvm.nvvm.barrier0` in a statement position emits `bar.sync 0;` (and
  `membar.*` their own instruction). Using an instruction-valued intrinsic
  where a VALUE is required must be refused with a message that says so,
  not emitted into `mov`/an operand.
* `test_nvidia_ptx_emitter.py` still passes, and the PTX is structurally
  valid by its own `assert_structurally_valid` invariants.

## Exact next step

1. Split `LLVM_NVVM_FNS` into two tables: register-valued
   (`laneid`/`warpid`/`nwarpid`, and the dimension-suffixed index families
   already handled separately) and instruction-valued (`barrier0`, `barrier`,
   `membar.*`, `shfl.*`, `vote.*`). Update `llvm_nvvm_is_intrinsic`.
2. Give the register-valued entries an emit form: a function on the emitter
   that allocates a register and emits the instruction (`_new_reg('.b32')` +
   `and.b32`/`shr.u32`), returning the register name. Do not return
   parenthesised C text.
3. Teach `_stmt` to lower a statement-position `ExprStmt` whose value is an
   `llvm_intrinsic[...]` call with `llvm_intrinsic[...]()` arg shape by
   emitting the instruction; keep instruction intrinsics out of `_expr` (the
   value position) with a refusal naming the intrinsic.
4. Delete `INDEX_PARAM_NAMES['lane_id']` (or make it a real register) since no
   path can use it as written.
5. Check whether the Metal emitter has the same shape (`mojo/backend_gimple/emit_metal.py`
   plus `mojo/middle/metal_ops.py`); if it does, the two should share the
   values-vs-instructions split rather than drift.

## Done when

A new file `test_nvidia_ptx_lane_warp_intrinsics.py`, run with:

    python3 test_nvidia_ptx_lane_warp_intrinsics.py

It emits one kernel per intrinsic above with `emit_nvidia.emit_kernel` and
asserts the exact instruction text (`and.b32 ..., __lid, 31`,
`shr.u32 ..., __lid, 5`, `shr.u32 ..., __block, 5`, `bar.sync 0;`), that no
emitted operand contains a parenthesised C expression, that the output passes
`test_nvidia_ptx_emitter.py`'s structural invariants, and that an
instruction-valued intrinsic used as a value is refused with a message naming
it. Add the file to `tools/suite.py`'s `UNREGISTERED` with
`_STANDALONE_TEST_REASON` (a per-bug pin, run directly); do not register a job.
