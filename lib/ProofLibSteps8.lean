import ProofLib
import IEEE754
set_option maxRecDepth 10000

open IEEE754

/-!
# ProofLibSteps8: `work_step_*` routing lemmas (work_step_ldr_uoff32 .. work_step_cbnz,
# then the extended-register class work_step_*_ext_* rows 86-103)

Shard 8 of 8. The `work_step_*` theorems (one per `arm64_step` arm) depend
only on `ProofLib`'s definitions and never on each other, and they are where
almost all of the library's elaboration time goes (about 2,500 `bv_decide`
calls, ~85 minutes in one file against ~100 seconds for everything else). Split
into shards that import only `ProofLib` they build in parallel
(`formal/lean.py::ensure_library`). `ProofLibSteps` re-exports all of them, so a
proof that wants the lemmas writes `import ProofLibSteps`.
-/

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_ldr_uoff32`.

    One of the twelve narrower/unscaled access forms APPENDED to `arm64_step`;
    the comment above them there says why they sit at the END of the chain rather
    than in the architectural position.  This lemma is the half of that decision
    which is visible: it states the `¬` fact for **every** branch before this
    one — 61 of them, the 61 earlier arms plus the equality test — and each is
    a `bv_decide` over the hypothesis `h` and all 2^32 words of `w`.  So these
    lemmas ARE the measurement that no earlier branch claims these words:
    they would not typecheck if one did. -/
theorem work_step_ldr_uoff32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffd00000) = 0xb9400000) :
    arm64_step s code = some (arm64_set_reg ((w &&& 0x1f).toNat) s (mem_read_u32 s.mem ((if (((w >>> 5) &&& 0x1f).toNat) = 31 then s.sp else arm64_reg (((w >>> 5) &&& 0x1f).toNat) s) + UInt64.ofNat ((((w >>> 10) &&& 0xfff).toNat) * 4)).toNat)) := by
  unfold arm64_step
  rw [hpc, hread]
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = 0x2A00FA00) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = 0x8b000000) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = 0xcb000000) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = 0x9b007c00) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = 0xcb0003e0) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = 0xeb000000) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = 0x8a000000) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = 0xca000000) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = 0x11000000) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = 0x91000000) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = 0x51000000) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = 0xd1000000) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = 0xf1000000) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = 0x14000000) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = 0x94000000) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = 0xb4000000) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = 0xb5000000) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = 0x54000000) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = 0x36000000) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = 0x37000000) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = 0xF9400000) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = 0xB9000000) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = 0x90000000) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = 0xA9800000) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = 0xA8C00000) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = 0x52800000) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = 0xd2800000) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = 0xaa000000) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = 0xf2800000) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = 0x72800000) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = 0x12800000) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = 0x92800000) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = 0x9a9f07e0) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = 0xF9000000) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = 0xA9400000) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = 0xAA200000) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = 0xD61F0000) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = 0xD4000001) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = 0x13001c00) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = 0x13003c00) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = 0x93407c00) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = 0x92401c00) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = 0x92403c00) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = 0x92407c00) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = 0x9ac00800) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = 0x9ac00c00) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02000) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02400) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02800) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = 0x9b008000) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = 0xd340fc00) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = 0x9340fc00) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = 0xd3400000) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = 0x39400000) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = 0x39000000) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = 0x79400000) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = 0x79000000) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = 0x39800000) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = 0x79800000) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = 0xb9800000) := by intro t; bv_decide
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_pos h]; try dsimp; try rfl; try simp

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_ldr_regoff`.

    One of the twelve narrower/unscaled access forms APPENDED to `arm64_step`;
    the comment above them there says why they sit at the END of the chain rather
    than in the architectural position.  This lemma is the half of that decision
    which is visible: it states the `¬` fact for **every** branch before this
    one — 62 of them, the 62 earlier arms plus the equality test — and each is
    a `bv_decide` over the hypothesis `h` and all 2^32 words of `w`.  So these
    lemmas ARE the measurement that no earlier branch claims these words:
    they would not typecheck if one did. -/
theorem work_step_ldr_regoff (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe0fc00) = 0xf8606800) :
    arm64_step s code = some (arm64_set_reg ((w &&& 0x1f).toNat) s (mem_read_u64 s.mem ((if (((w >>> 5) &&& 0x1f).toNat) = 31 then s.sp else arm64_reg (((w >>> 5) &&& 0x1f).toNat) s) + arm64_reg (((w >>> 16) &&& 0x1f).toNat) s).toNat)) := by
  unfold arm64_step
  rw [hpc, hread]
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = 0x2A00FA00) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = 0x8b000000) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = 0xcb000000) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = 0x9b007c00) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = 0xcb0003e0) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = 0xeb000000) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = 0x8a000000) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = 0xca000000) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = 0x11000000) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = 0x91000000) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = 0x51000000) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = 0xd1000000) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = 0xf1000000) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = 0x14000000) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = 0x94000000) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = 0xb4000000) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = 0xb5000000) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = 0x54000000) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = 0x36000000) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = 0x37000000) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = 0xF9400000) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = 0xB9000000) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = 0x90000000) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = 0xA9800000) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = 0xA8C00000) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = 0x52800000) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = 0xd2800000) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = 0xaa000000) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = 0xf2800000) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = 0x72800000) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = 0x12800000) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = 0x92800000) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = 0x9a9f07e0) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = 0xF9000000) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = 0xA9400000) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = 0xAA200000) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = 0xD61F0000) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = 0xD4000001) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = 0x13001c00) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = 0x13003c00) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = 0x93407c00) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = 0x92401c00) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = 0x92403c00) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = 0x92407c00) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = 0x9ac00800) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = 0x9ac00c00) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02000) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02400) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02800) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = 0x9b008000) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = 0xd340fc00) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = 0x9340fc00) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = 0xd3400000) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = 0x39400000) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = 0x39000000) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = 0x79400000) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = 0x79000000) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = 0x39800000) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = 0x79800000) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = 0xb9800000) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = 0xb9400000) := by intro t; bv_decide
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_pos h]; try dsimp; try rfl; try simp

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_str_regoff`.

    One of the twelve narrower/unscaled access forms APPENDED to `arm64_step`;
    the comment above them there says why they sit at the END of the chain rather
    than in the architectural position.  This lemma is the half of that decision
    which is visible: it states the `¬` fact for **every** branch before this
    one — 63 of them, the 63 earlier arms plus the equality test — and each is
    a `bv_decide` over the hypothesis `h` and all 2^32 words of `w`.  So these
    lemmas ARE the measurement that no earlier branch claims these words:
    they would not typecheck if one did. -/
theorem work_step_str_regoff (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe0fc00) = 0xf8206800) :
    arm64_step s code = some { s with mem := mem_write_u64 s.mem ((if (((w >>> 5) &&& 0x1f).toNat) = 31 then s.sp else arm64_reg (((w >>> 5) &&& 0x1f).toNat) s) + arm64_reg (((w >>> 16) &&& 0x1f).toNat) s).toNat (arm64_reg ((w &&& 0x1f).toNat) s) } := by
  unfold arm64_step
  rw [hpc, hread]
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = 0x2A00FA00) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = 0x8b000000) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = 0xcb000000) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = 0x9b007c00) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = 0xcb0003e0) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = 0xeb000000) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = 0x8a000000) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = 0xca000000) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = 0x11000000) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = 0x91000000) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = 0x51000000) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = 0xd1000000) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = 0xf1000000) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = 0x14000000) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = 0x94000000) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = 0xb4000000) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = 0xb5000000) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = 0x54000000) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = 0x36000000) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = 0x37000000) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = 0xF9400000) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = 0xB9000000) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = 0x90000000) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = 0xA9800000) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = 0xA8C00000) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = 0x52800000) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = 0xd2800000) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = 0xaa000000) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = 0xf2800000) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = 0x72800000) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = 0x12800000) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = 0x92800000) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = 0x9a9f07e0) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = 0xF9000000) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = 0xA9400000) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = 0xAA200000) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = 0xD61F0000) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = 0xD4000001) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = 0x13001c00) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = 0x13003c00) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = 0x93407c00) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = 0x92401c00) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = 0x92403c00) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = 0x92407c00) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = 0x9ac00800) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = 0x9ac00c00) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02000) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02400) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = 0x9ac02800) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = 0x9b008000) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = 0xd340fc00) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = 0x9340fc00) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = 0xd3400000) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = 0x39400000) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = 0x39000000) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = 0x79400000) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = 0x79000000) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = 0x39800000) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = 0x79800000) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = 0xb9800000) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = 0xb9400000) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = 0xf8606800) := by intro t; bv_decide
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_pos h]; try dsimp; try rfl; try simp
set_option maxHeartbeats 4000000 in
/-! ### CBZ / CBNZ step lemmas

  The `work_step_*` family above covers every fixed-shape instruction, but the
  conditional branches additionally split on a *runtime* register test, so the
  residual goal after the decode chain is an `if` on `arm64_reg rn s`.  That
  split is stated here once, in the exact guard shape each opcode uses in
  `arm64_step` (CBZ guards on `= 0`, CBNZ on `≠ 0`), so callers never have to
  re-derive it: the negative case of a `= 0` split is `¬ (x ≠ 0)`, which `simp`
  cannot turn back into `x = 0`, so splitting on the opposite guard silently
  leaves a goal open. -/

/-- CBZ's sign-extended 19-bit byte offset, as `arm64_step` computes it. -/
def cbz_off64 (w : UInt32) : UInt64 :=
  let imm19 := (w >>> 5) &&& 0x7ffff
  if (imm19 &&& 0x40000) ≠ 0
    then (UInt64.ofNat imm19.toNat) - (UInt64.ofNat (2^19))
    else UInt64.ofNat imm19.toNat

/-- CBNZ's sign-extended 19-bit byte offset, as `arm64_step` computes it. -/
def cbnz_off64 (w : UInt32) : UInt64 :=
  let imm19 := (w >>> 5) &&& 0x7ffff
  if (imm19 &&& 0x40000) ≠ 0
    then (UInt64.ofNat imm19.toNat) - (UInt64.ofNat (2^19))
    else UInt64.ofNat imm19.toNat

/-- Per-instruction step: `work_step_cbz` (branch if zero, guard `= 0`). -/
theorem work_step_cbz (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xff000000) = 0xb4000000) :
    arm64_step s code
      = (if arm64_reg ((w &&& 0x1f).toNat) s = 0
           then (some { s with pc := (UInt64.ofNat s.pc + cbz_off64 w * 4).toNat } : Option Arm64State)
           else (some { s with pc := s.pc + 4 } : Option Arm64State)) := by
  unfold arm64_step
  rw [hpc, hread]
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_2 : ¬ ((w &&& 0xffe00000) = 0x2a00fa00) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = 0x8b000000) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe00000) = 0xcb000000) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xffe07c00) = 0x9b007c00) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xfffffc1f) = 0xcb0003e0) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = 0xeb000000) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = 0x8a000000) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xffe00000) = 0xca000000) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = 0x11000000) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = 0x91000000) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = 0x51000000) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = 0xd1000000) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xff800000) = 0xf1000000) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = 0x14000000) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xfc000000) = 0x94000000) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = 0xb5000000) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xffe00000) = 0xf9400000) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xffe00000) = 0xb9000000) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0x9f000000) = 0x90000000) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffc00000) = 0xa9800000) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0xffc00000) = 0xa8c00000) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffe00000) = 0x52800000) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffe00000) = 0xd2800000) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = 0xaa000000) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xff800000) = 0xf2800000) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xff800000) = 0x72800000) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xffe00000) = 0x12800000) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xffe00000) = 0x92800000) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffff0fe0) = 0x9a9f07e0) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = 0xf9000000) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffc00000) = 0xa9400000) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe0fc00) = 0xaa200000) := by intro t; bv_decide
  rw [if_neg hne_ret, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5,
      if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10,
      if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15,
      if_neg hne_16, if_neg hne_19]
  simp [h, cbz_off64, cbnz_off64]

/-- Per-instruction step: `work_step_cbnz` (branch if non-zero, guard `≠ 0`). -/
theorem work_step_cbnz (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xff000000) = 0xb5000000) :
    arm64_step s code
      = (if arm64_reg ((w &&& 0x1f).toNat) s ≠ 0
           then (some { s with pc := (UInt64.ofNat s.pc + cbnz_off64 w * 4).toNat } : Option Arm64State)
           else (some { s with pc := s.pc + 4 } : Option Arm64State)) := by
  unfold arm64_step
  rw [hpc, hread]
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_2 : ¬ ((w &&& 0xffe00000) = 0x2a00fa00) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = 0x8b000000) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe00000) = 0xcb000000) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xffe07c00) = 0x9b007c00) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xfffffc1f) = 0xcb0003e0) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = 0xeb000000) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = 0x8a000000) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xffe00000) = 0xca000000) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = 0x11000000) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = 0x91000000) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = 0x51000000) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = 0xd1000000) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xff800000) = 0xf1000000) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = 0x14000000) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xfc000000) = 0x94000000) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = 0xb4000000) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xffe00000) = 0xf9400000) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xffe00000) = 0xb9000000) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0x9f000000) = 0x90000000) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffc00000) = 0xa9800000) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0xffc00000) = 0xa8c00000) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffe00000) = 0x52800000) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffe00000) = 0xd2800000) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = 0xaa000000) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xff800000) = 0xf2800000) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xff800000) = 0x72800000) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xffe00000) = 0x12800000) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xffe00000) = 0x92800000) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffff0fe0) = 0x9a9f07e0) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = 0xf9000000) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffc00000) = 0xa9400000) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe0fc00) = 0xaa200000) := by intro t; bv_decide
  rw [if_neg hne_ret, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5,
      if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10,
      if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15,
      if_neg hne_16, if_neg hne_17]
  simp [h, cbz_off64, cbnz_off64]

/-- The NOT-TAKEN case of a CBNZ: when the tested register is zero, `arm64_step`
    falls through to the next instruction and changes nothing else.  This is the
    fact an overflow guard needs on the normal path: a `cbnz x2, <trap>` whose
    `x2` is `0` on the non-overflowing inputs is the fall-through, so the composed
    effect of the guarded body is one function of the entry state under the guard
    (`lib/Refine.lean`, `GuardedBlockCert`). -/
theorem cbnz_not_taken (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xff000000) = 0xb5000000)
    (hz : arm64_reg ((w &&& 0x1f).toNat) s = 0) :
    arm64_step s code = some { s with pc := s.pc + 4 } := by
  rw [work_step_cbnz s code pc w hpc hread h, if_neg (fun hne => hne hz)]
set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_add_ext_uxtx` (ADD Xd|SP, Xn|SP, Xm, UXTX #imm3, 64-bit (extended register)). -/
theorem work_step_add_ext_uxtx (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe0e000) = 0x8b206000) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_pos h]; try dsimp; try rfl; try simp

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_sub_ext_uxtx` (SUB Xd|SP, Xn|SP, Xm, UXTX #imm3, 64-bit (extended register)). -/
theorem work_step_sub_ext_uxtx (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe0e000) = 0xcb206000) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_pos h]; try dsimp; try rfl; try simp

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_subs_ext_uxtx` (SUBS Xd, Xn|SP, Xm, UXTX #imm3, 64-bit (extended register)). -/
theorem work_step_subs_ext_uxtx (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe0e000) = 0xeb206000) :
    arm64_step s code = some { (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)))) with nzcv := arm64_subs_flags (arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)) } := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_pos h]; try dsimp; try rfl; try simp

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_add_ext_uxt` (ADD Xd|SP, Xn|SP, Wm, UXTB|UXTH|UXTW #imm3, 64-bit (extended register)). -/
theorem work_step_add_ext_uxt (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0x8b200000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_sub_ext_uxt` (SUB Xd|SP, Xn|SP, Wm, UXTB|UXTH|UXTW #imm3, 64-bit (extended register)). -/
theorem work_step_sub_ext_uxt (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0xcb200000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_subs_ext_uxt` (SUBS Xd, Xn|SP, Wm, UXTB|UXTH|UXTW #imm3, 64-bit (extended register)). -/
theorem work_step_subs_ext_uxt (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0xeb200000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = some { (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)))) with nzcv := arm64_subs_flags (arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)) } := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_add_ext_sxt` (ADD Xd|SP, Xn|SP, Wm/Xm, SXTB|SXTH|SXTW|SXTX #imm3, 64-bit (extended register)). -/
theorem work_step_add_ext_sxt (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0x8b208000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_sub_ext_sxt` (SUB Xd|SP, Xn|SP, Wm/Xm, SXTB|SXTH|SXTW|SXTX #imm3, 64-bit (extended register)). -/
theorem work_step_sub_ext_sxt (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0xcb208000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_subs_ext_sxt` (SUBS Xd, Xn|SP, Wm/Xm, SXTB|SXTH|SXTW|SXTX #imm3, 64-bit (extended register)). -/
theorem work_step_subs_ext_sxt (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0xeb208000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = some { (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)))) with nzcv := arm64_subs_flags (arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)) } := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_add_ext_uxtx32` (ADD Wd|SP, Wn|SP, Wm, UXTX #imm3, 32-bit (extended register)). -/
theorem work_step_add_ext_uxtx32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe0e000) = 0xb206000) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_pos h]; try dsimp; try rfl; try simp

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_sub_ext_uxtx32` (SUB Wd|SP, Wn|SP, Wm, UXTX #imm3, 32-bit (extended register)). -/
theorem work_step_sub_ext_uxtx32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe0e000) = 0x4b206000) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  have hne_95 : ¬ ((w &&& 0xffe0e000) = (0xb206000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_neg hne_95, if_pos h]; try dsimp; try rfl; try simp

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_subs_ext_uxtx32` (SUBS Wd, Wn|SP, Wm, UXTX #imm3, 32-bit (extended register)). -/
theorem work_step_subs_ext_uxtx32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe0e000) = 0x6b206000) :
    arm64_step s code = some { (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) with nzcv := arm64_subs_flags32 (arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) (arm64_reg (((w >>> 16) &&& 0x1f).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)) } := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  have hne_95 : ¬ ((w &&& 0xffe0e000) = (0xb206000 : UInt32)) := by intro t; bv_decide
  have hne_96 : ¬ ((w &&& 0xffe0e000) = (0x4b206000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_neg hne_95, if_neg hne_96, if_pos h]; try dsimp; try rfl; try simp

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_add_ext_uxt32` (ADD Wd|SP, Wn|SP, Wm, UXTB|UXTH|UXTW #imm3, 32-bit (extended register)). -/
theorem work_step_add_ext_uxt32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0xb200000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  have hne_95 : ¬ ((w &&& 0xffe0e000) = (0xb206000 : UInt32)) := by intro t; bv_decide
  have hne_96 : ¬ ((w &&& 0xffe0e000) = (0x4b206000 : UInt32)) := by intro t; bv_decide
  have hne_97 : ¬ ((w &&& 0xffe0e000) = (0x6b206000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_neg hne_95, if_neg hne_96, if_neg hne_97, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_sub_ext_uxt32` (SUB Wd|SP, Wn|SP, Wm, UXTB|UXTH|UXTW #imm3, 32-bit (extended register)). -/
theorem work_step_sub_ext_uxt32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0x4b200000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  have hne_95 : ¬ ((w &&& 0xffe0e000) = (0xb206000 : UInt32)) := by intro t; bv_decide
  have hne_96 : ¬ ((w &&& 0xffe0e000) = (0x4b206000 : UInt32)) := by intro t; bv_decide
  have hne_97 : ¬ ((w &&& 0xffe0e000) = (0x6b206000 : UInt32)) := by intro t; bv_decide
  have hne_98 : ¬ ((w &&& 0xffe08000) = (0xb200000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_neg hne_95, if_neg hne_96, if_neg hne_97, if_neg hne_98, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_subs_ext_uxt32` (SUBS Wd, Wn|SP, Wm, UXTB|UXTH|UXTW #imm3, 32-bit (extended register)). -/
theorem work_step_subs_ext_uxt32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0x6b200000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = some { (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) with nzcv := arm64_subs_flags32 (arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) (arm64_ext_unsigned (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)) } := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  have hne_95 : ¬ ((w &&& 0xffe0e000) = (0xb206000 : UInt32)) := by intro t; bv_decide
  have hne_96 : ¬ ((w &&& 0xffe0e000) = (0x4b206000 : UInt32)) := by intro t; bv_decide
  have hne_97 : ¬ ((w &&& 0xffe0e000) = (0x6b206000 : UInt32)) := by intro t; bv_decide
  have hne_98 : ¬ ((w &&& 0xffe08000) = (0xb200000 : UInt32)) := by intro t; bv_decide
  have hne_99 : ¬ ((w &&& 0xffe08000) = (0x4b200000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_neg hne_95, if_neg hne_96, if_neg hne_97, if_neg hne_98, if_neg hne_99, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_add_ext_sxt32` (ADD Wd|SP, Wn|SP, Wm/Xm, SXTB|SXTH|SXTW|SXTX #imm3, 32-bit (extended register)). -/
theorem work_step_add_ext_sxt32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0xb208000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) + (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  have hne_95 : ¬ ((w &&& 0xffe0e000) = (0xb206000 : UInt32)) := by intro t; bv_decide
  have hne_96 : ¬ ((w &&& 0xffe0e000) = (0x4b206000 : UInt32)) := by intro t; bv_decide
  have hne_97 : ¬ ((w &&& 0xffe0e000) = (0x6b206000 : UInt32)) := by intro t; bv_decide
  have hne_98 : ¬ ((w &&& 0xffe08000) = (0xb200000 : UInt32)) := by intro t; bv_decide
  have hne_99 : ¬ ((w &&& 0xffe08000) = (0x4b200000 : UInt32)) := by intro t; bv_decide
  have hne_100 : ¬ ((w &&& 0xffe08000) = (0x6b200000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_neg hne_95, if_neg hne_96, if_neg hne_97, if_neg hne_98, if_neg hne_99, if_neg hne_100, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_sub_ext_sxt32` (SUB Wd|SP, Wn|SP, Wm/Xm, SXTB|SXTH|SXTW|SXTX #imm3, 32-bit (extended register)). -/
theorem work_step_sub_ext_sxt32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0x4b208000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = (if ((w &&& 0x1f).toNat) = 31 then some { s with sp := (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) } else some (arm64_set_reg ((w &&& 0x1f).toNat) s (((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff))) := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  have hne_95 : ¬ ((w &&& 0xffe0e000) = (0xb206000 : UInt32)) := by intro t; bv_decide
  have hne_96 : ¬ ((w &&& 0xffe0e000) = (0x4b206000 : UInt32)) := by intro t; bv_decide
  have hne_97 : ¬ ((w &&& 0xffe0e000) = (0x6b206000 : UInt32)) := by intro t; bv_decide
  have hne_98 : ¬ ((w &&& 0xffe08000) = (0xb200000 : UInt32)) := by intro t; bv_decide
  have hne_99 : ¬ ((w &&& 0xffe08000) = (0x4b200000 : UInt32)) := by intro t; bv_decide
  have hne_100 : ¬ ((w &&& 0xffe08000) = (0x6b200000 : UInt32)) := by intro t; bv_decide
  have hne_101 : ¬ ((w &&& 0xffe08000) = (0xb208000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_neg hne_95, if_neg hne_96, if_neg hne_97, if_neg hne_98, if_neg hne_99, if_neg hne_100, if_neg hne_101, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl

set_option maxHeartbeats 4000000 in
/-- Per-instruction step: `work_step_subs_ext_sxt32` (SUBS Wd, Wn|SP, Wm/Xm, SXTB|SXTH|SXTW|SXTX #imm3, 32-bit (extended register)). -/
theorem work_step_subs_ext_sxt32 (s : Arm64State) (code : Nat → UInt8) (pc : Nat) (w : UInt32)
    (hpc : s.pc = pc) (hread : arm64_read_insn code pc = w)
    (h : (w &&& 0xffe08000) = 0x6b208000) (himm : (((w >>> 10) &&& 0x7).toNat) ≤ 4) :
    arm64_step s code = some { (arm64_set_reg ((w &&& 0x1f).toNat) s ((arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) - (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat))) &&& 0xffffffff) with nzcv := arm64_subs_flags32 (arm64_reg_or_sp (((w >>> 5) &&& 0x1f).toNat) s) (arm64_ext_signed (((w >>> 16) &&& 0x1f).toNat) (((w >>> 13) &&& 0x7).toNat) s <<< UInt64.ofNat (((w >>> 10) &&& 0x7).toNat)) } := by
  have hne_ret : w ≠ (0xd65f03c0 : UInt32) := by
    intro t; rw [t] at h; exact absurd h (by decide)
  have hne_1 : ¬ ((w &&& 0xffe00000) = (0x2a00fa00 : UInt32)) := by intro t; bv_decide
  have hne_2 : ¬ ((w &&& 0xffe00000) = (0x8b000000 : UInt32)) := by intro t; bv_decide
  have hne_3 : ¬ ((w &&& 0xffe00000) = (0xcb000000 : UInt32)) := by intro t; bv_decide
  have hne_4 : ¬ ((w &&& 0xffe07c00) = (0x9b007c00 : UInt32)) := by intro t; bv_decide
  have hne_5 : ¬ ((w &&& 0xfffffc1f) = (0xcb0003e0 : UInt32)) := by intro t; bv_decide
  have hne_6 : ¬ ((w &&& 0xffe00000) = (0xeb000000 : UInt32)) := by intro t; bv_decide
  have hne_7 : ¬ ((w &&& 0xffe00000) = (0x8a000000 : UInt32)) := by intro t; bv_decide
  have hne_8 : ¬ ((w &&& 0xffe00000) = (0xca000000 : UInt32)) := by intro t; bv_decide
  have hne_9 : ¬ ((w &&& 0xff800000) = (0x11000000 : UInt32)) := by intro t; bv_decide
  have hne_10 : ¬ ((w &&& 0xff800000) = (0x91000000 : UInt32)) := by intro t; bv_decide
  have hne_11 : ¬ ((w &&& 0xff800000) = (0x51000000 : UInt32)) := by intro t; bv_decide
  have hne_12 : ¬ ((w &&& 0xff800000) = (0xd1000000 : UInt32)) := by intro t; bv_decide
  have hne_13 : ¬ ((w &&& 0xff800000) = (0xf1000000 : UInt32)) := by intro t; bv_decide
  have hne_14 : ¬ ((w &&& 0xfc000000) = (0x14000000 : UInt32)) := by intro t; bv_decide
  have hne_15 : ¬ ((w &&& 0xfc000000) = (0x94000000 : UInt32)) := by intro t; bv_decide
  have hne_16 : ¬ ((w &&& 0xff000000) = (0xb4000000 : UInt32)) := by intro t; bv_decide
  have hne_17 : ¬ ((w &&& 0xff000000) = (0xb5000000 : UInt32)) := by intro t; bv_decide
  have hne_18 : ¬ ((w &&& 0xff000000) = (0x54000000 : UInt32)) := by intro t; bv_decide
  have hne_19 : ¬ ((w &&& 0xff000000) = (0x36000000 : UInt32)) := by intro t; bv_decide
  have hne_20 : ¬ ((w &&& 0xff000000) = (0x37000000 : UInt32)) := by intro t; bv_decide
  have hne_21 : ¬ ((w &&& 0xffe00000) = (0xf9400000 : UInt32)) := by intro t; bv_decide
  have hne_22 : ¬ ((w &&& 0xffe00000) = (0xb9000000 : UInt32)) := by intro t; bv_decide
  have hne_23 : ¬ ((w &&& 0x9f000000) = (0x90000000 : UInt32)) := by intro t; bv_decide
  have hne_24 : ¬ ((w &&& 0xffc00000) = (0xa9800000 : UInt32)) := by intro t; bv_decide
  have hne_25 : ¬ ((w &&& 0xffc00000) = (0xa8c00000 : UInt32)) := by intro t; bv_decide
  have hne_26 : ¬ ((w &&& 0xffe00000) = (0x52800000 : UInt32)) := by intro t; bv_decide
  have hne_27 : ¬ ((w &&& 0xffe00000) = (0xd2800000 : UInt32)) := by intro t; bv_decide
  have hne_28 : ¬ ((w &&& 0xffe00000) = (0xaa000000 : UInt32)) := by intro t; bv_decide
  have hne_29 : ¬ ((w &&& 0xff800000) = (0xf2800000 : UInt32)) := by intro t; bv_decide
  have hne_30 : ¬ ((w &&& 0xff800000) = (0x72800000 : UInt32)) := by intro t; bv_decide
  have hne_31 : ¬ ((w &&& 0xffe00000) = (0x12800000 : UInt32)) := by intro t; bv_decide
  have hne_32 : ¬ ((w &&& 0xffe00000) = (0x92800000 : UInt32)) := by intro t; bv_decide
  have hne_33 : ¬ ((w &&& 0xffff0fe0) = (0x9a9f07e0 : UInt32)) := by intro t; bv_decide
  have hne_34 : ¬ ((w &&& 0xffe00000) = (0xf9000000 : UInt32)) := by intro t; bv_decide
  have hne_35 : ¬ ((w &&& 0xffc00000) = (0xa9400000 : UInt32)) := by intro t; bv_decide
  have hne_36 : ¬ ((w &&& 0xffe0fc00) = (0xaa200000 : UInt32)) := by intro t; bv_decide
  have hne_37 : ¬ ((w &&& 0xfffffc1f) = (0xd61f0000 : UInt32)) := by intro t; bv_decide
  have hne_38 : ¬ ((w &&& 0xffe0001f) = (0xd4000001 : UInt32)) := by intro t; bv_decide
  have hne_39 : ¬ ((w &&& 0xffe0fc00) = (0x13001c00 : UInt32)) := by intro t; bv_decide
  have hne_40 : ¬ ((w &&& 0xffe0fc00) = (0x13003c00 : UInt32)) := by intro t; bv_decide
  have hne_41 : ¬ ((w &&& 0xffe0fc00) = (0x93407c00 : UInt32)) := by intro t; bv_decide
  have hne_42 : ¬ ((w &&& 0xffc0fc00) = (0x92401c00 : UInt32)) := by intro t; bv_decide
  have hne_43 : ¬ ((w &&& 0xffc0fc00) = (0x92403c00 : UInt32)) := by intro t; bv_decide
  have hne_44 : ¬ ((w &&& 0xffc0fc00) = (0x92407c00 : UInt32)) := by intro t; bv_decide
  have hne_45 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00800 : UInt32)) := by intro t; bv_decide
  have hne_46 : ¬ ((w &&& 0xffe0fc00) = (0x9ac00c00 : UInt32)) := by intro t; bv_decide
  have hne_47 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02000 : UInt32)) := by intro t; bv_decide
  have hne_48 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02400 : UInt32)) := by intro t; bv_decide
  have hne_49 : ¬ ((w &&& 0xffe0fc00) = (0x9ac02800 : UInt32)) := by intro t; bv_decide
  have hne_50 : ¬ ((w &&& 0xffe08000) = (0x9b008000 : UInt32)) := by intro t; bv_decide
  have hne_51 : ¬ ((w &&& 0xffc0fc00) = (0xd340fc00 : UInt32)) := by intro t; bv_decide
  have hne_52 : ¬ ((w &&& 0xffc0fc00) = (0x9340fc00 : UInt32)) := by intro t; bv_decide
  have hne_53 : ¬ ((w &&& 0xffc00000) = (0xd3400000 : UInt32)) := by intro t; bv_decide
  have hne_54 : ¬ ((w &&& 0xffd00000) = (0x39400000 : UInt32)) := by intro t; bv_decide
  have hne_55 : ¬ ((w &&& 0xffd00000) = (0x39000000 : UInt32)) := by intro t; bv_decide
  have hne_56 : ¬ ((w &&& 0xffd00000) = (0x79400000 : UInt32)) := by intro t; bv_decide
  have hne_57 : ¬ ((w &&& 0xffd00000) = (0x79000000 : UInt32)) := by intro t; bv_decide
  have hne_58 : ¬ ((w &&& 0xffd00000) = (0x39800000 : UInt32)) := by intro t; bv_decide
  have hne_59 : ¬ ((w &&& 0xffd00000) = (0x79800000 : UInt32)) := by intro t; bv_decide
  have hne_60 : ¬ ((w &&& 0xffd00000) = (0xb9800000 : UInt32)) := by intro t; bv_decide
  have hne_61 : ¬ ((w &&& 0xffd00000) = (0xb9400000 : UInt32)) := by intro t; bv_decide
  have hne_62 : ¬ ((w &&& 0xffe0fc00) = (0xf8606800 : UInt32)) := by intro t; bv_decide
  have hne_63 : ¬ ((w &&& 0xffe0fc00) = (0xf8206800 : UInt32)) := by intro t; bv_decide
  have hne_64 : ¬ ((w &&& 0xffe0fc00) = (0x38206800 : UInt32)) := by intro t; bv_decide
  have hne_65 : ¬ ((w &&& 0xffe00c00) = (0xf8400000 : UInt32)) := by intro t; bv_decide
  have hne_66 : ¬ ((w &&& 0xffe00000) = (0xab000000 : UInt32)) := by intro t; bv_decide
  have hne_67 : ¬ ((w &&& 0xffe00000) = (0xea000000 : UInt32)) := by intro t; bv_decide
  have hne_68 : ¬ ((w &&& 0xffe00c00) = (0xf8000000 : UInt32)) := by intro t; bv_decide
  have hne_69 : ¬ ((w &&& 0xffe07c00) = (0x9b407c00 : UInt32)) := by intro t; bv_decide
  have hne_70 : ¬ ((w &&& 0xffe00c00) = (0x9a800000 : UInt32)) := by intro t; bv_decide
  have hne_71 : ¬ ((w &&& 0xffe0fc00) = (0x1e602000 : UInt32)) := by intro t; bv_decide
  have hne_72 : ¬ ((w &&& 0xffe0fc00) = (0x1e602800 : UInt32)) := by intro t; bv_decide
  have hne_73 : ¬ ((w &&& 0xffe0fc00) = (0x1e603800 : UInt32)) := by intro t; bv_decide
  have hne_74 : ¬ ((w &&& 0xffe0fc00) = (0x1e600800 : UInt32)) := by intro t; bv_decide
  have hne_75 : ¬ ((w &&& 0xffe0fc00) = (0x1e601800 : UInt32)) := by intro t; bv_decide
  have hne_76 : ¬ ((w &&& 0xfffffc00) = (0x1e614000 : UInt32)) := by intro t; bv_decide
  have hne_77 : ¬ ((w &&& 0xfffffc00) = (0x9e670000 : UInt32)) := by intro t; bv_decide
  have hne_78 : ¬ ((w &&& 0xfffffc00) = (0x9e660000 : UInt32)) := by intro t; bv_decide
  have hne_79 : ¬ ((w &&& 0xfffffc00) = (0x9e620000 : UInt32)) := by intro t; bv_decide
  have hne_80 : ¬ ((w &&& 0xfffffc00) = (0x9e780000 : UInt32)) := by intro t; bv_decide
  have hne_81 : ¬ ((w &&& 0xffe00c10) = (0xfa400000 : UInt32)) := by intro t; bv_decide
  have hne_82 : ¬ ((w &&& 0xffe00c10) = (0xfa400800 : UInt32)) := by intro t; bv_decide
  have hne_83 : ¬ ((w &&& 0xffe00c00) = (0x9a800400 : UInt32)) := by intro t; bv_decide
  have hne_84 : ¬ ((w &&& 0xffe00c00) = (0xda800000 : UInt32)) := by intro t; bv_decide
  have hne_85 : ¬ ((w &&& 0xffe00c00) = (0xda800400 : UInt32)) := by intro t; bv_decide
  have hne_86 : ¬ ((w &&& 0xffe0e000) = (0x8b206000 : UInt32)) := by intro t; bv_decide
  have hne_87 : ¬ ((w &&& 0xffe0e000) = (0xcb206000 : UInt32)) := by intro t; bv_decide
  have hne_88 : ¬ ((w &&& 0xffe0e000) = (0xeb206000 : UInt32)) := by intro t; bv_decide
  have hne_89 : ¬ ((w &&& 0xffe08000) = (0x8b200000 : UInt32)) := by intro t; bv_decide
  have hne_90 : ¬ ((w &&& 0xffe08000) = (0xcb200000 : UInt32)) := by intro t; bv_decide
  have hne_91 : ¬ ((w &&& 0xffe08000) = (0xeb200000 : UInt32)) := by intro t; bv_decide
  have hne_92 : ¬ ((w &&& 0xffe08000) = (0x8b208000 : UInt32)) := by intro t; bv_decide
  have hne_93 : ¬ ((w &&& 0xffe08000) = (0xcb208000 : UInt32)) := by intro t; bv_decide
  have hne_94 : ¬ ((w &&& 0xffe08000) = (0xeb208000 : UInt32)) := by intro t; bv_decide
  have hne_95 : ¬ ((w &&& 0xffe0e000) = (0xb206000 : UInt32)) := by intro t; bv_decide
  have hne_96 : ¬ ((w &&& 0xffe0e000) = (0x4b206000 : UInt32)) := by intro t; bv_decide
  have hne_97 : ¬ ((w &&& 0xffe0e000) = (0x6b206000 : UInt32)) := by intro t; bv_decide
  have hne_98 : ¬ ((w &&& 0xffe08000) = (0xb200000 : UInt32)) := by intro t; bv_decide
  have hne_99 : ¬ ((w &&& 0xffe08000) = (0x4b200000 : UInt32)) := by intro t; bv_decide
  have hne_100 : ¬ ((w &&& 0xffe08000) = (0x6b200000 : UInt32)) := by intro t; bv_decide
  have hne_101 : ¬ ((w &&& 0xffe08000) = (0xb208000 : UInt32)) := by intro t; bv_decide
  have hne_102 : ¬ ((w &&& 0xffe08000) = (0x4b208000 : UInt32)) := by intro t; bv_decide
  unfold arm64_step
  rw [hpc, hread]
  rw [if_neg hne_ret, if_neg hne_1, if_neg hne_2, if_neg hne_3, if_neg hne_4, if_neg hne_5, if_neg hne_6, if_neg hne_7, if_neg hne_8, if_neg hne_9, if_neg hne_10, if_neg hne_11, if_neg hne_12, if_neg hne_13, if_neg hne_14, if_neg hne_15, if_neg hne_16, if_neg hne_17, if_neg hne_18, if_neg hne_19, if_neg hne_20, if_neg hne_21, if_neg hne_22, if_neg hne_23, if_neg hne_24, if_neg hne_25, if_neg hne_26, if_neg hne_27, if_neg hne_28, if_neg hne_29, if_neg hne_30, if_neg hne_31, if_neg hne_32, if_neg hne_33, if_neg hne_34, if_neg hne_35, if_neg hne_36, if_neg hne_37, if_neg hne_38, if_neg hne_39, if_neg hne_40, if_neg hne_41, if_neg hne_42, if_neg hne_43, if_neg hne_44, if_neg hne_45, if_neg hne_46, if_neg hne_47, if_neg hne_48, if_neg hne_49, if_neg hne_50, if_neg hne_51, if_neg hne_52, if_neg hne_53, if_neg hne_54, if_neg hne_55, if_neg hne_56, if_neg hne_57, if_neg hne_58, if_neg hne_59, if_neg hne_60, if_neg hne_61, if_neg hne_62, if_neg hne_63, if_neg hne_64, if_neg hne_65, if_neg hne_66, if_neg hne_67, if_neg hne_68, if_neg hne_69, if_neg hne_70, if_neg hne_71, if_neg hne_72, if_neg hne_73, if_neg hne_74, if_neg hne_75, if_neg hne_76, if_neg hne_77, if_neg hne_78, if_neg hne_79, if_neg hne_80, if_neg hne_81, if_neg hne_82, if_neg hne_83, if_neg hne_84, if_neg hne_85, if_neg hne_86, if_neg hne_87, if_neg hne_88, if_neg hne_89, if_neg hne_90, if_neg hne_91, if_neg hne_92, if_neg hne_93, if_neg hne_94, if_neg hne_95, if_neg hne_96, if_neg hne_97, if_neg hne_98, if_neg hne_99, if_neg hne_100, if_neg hne_101, if_neg hne_102, if_pos h]
  dsimp only
  rw [if_neg (by omega : ¬ ((((w >>> 10) &&& 0x7).toNat) > 4))]
  try dsimp; try rfl
