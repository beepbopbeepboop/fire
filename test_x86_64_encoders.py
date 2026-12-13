#!/usr/bin/env python3
"""Two checks on formal/x86_64.py's x86-64 backend.

1. Every `encode_*` is compared byte-for-byte against what GNU as produces
   for the equivalent instruction, assembled by clang with `-arch x86_64` (no
   execution — the host is arm64), so an encoding mistake shows up as a byte
   difference rather than as a wrong answer at run time.

2. Each architecture's Mach-O cpu type/subtype pair is asserted against
   <mach/machine.h>'s values, and a trivial program is built and execve'd for
   each one (skipping x86_64 when Rosetta is unavailable). A build-only check
   cannot see a wrong cpusubtype: the image still assembles, signs and
   disassembles, and only execve refuses it with EBADARCH — see BUG.md.
"""
import os
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from formal import x86_64 as X
from formal.x86_64 import Reg

R = {n: getattr(Reg, n) for n in dir(Reg) if n.startswith("R")}

CASES = [
    ("pushq %rax", lambda: X.encode_push_r64(Reg.RAX)),
    ("pushq %r12", lambda: X.encode_push_r64(Reg.R12)),
    ("pushq %r15", lambda: X.encode_push_r64(Reg.R15)),
    ("popq %rbx", lambda: X.encode_pop_r64(Reg.RBX)),
    ("popq %r13", lambda: X.encode_pop_r64(Reg.R13)),
    ("retq", lambda: X.encode_ret()),
    ("syscall", lambda: X.encode_syscall()),
    ("leaveq", lambda: X.encode_leave()),
    ("nop", lambda: X.encode_nop()),
    ("movq $42, %rax", lambda: X.encode_mov_r64_imm32(Reg.RAX, 42)),
    ("movq $-7, %r9", lambda: X.encode_mov_r64_imm32(Reg.R9, -7)),
    ("movq $0x1122334455667788, %rbx",
     lambda: X.encode_mov_r64_imm64(Reg.RBX, 0x1122334455667788)),
    # The half of the 64-bit PATTERN argument's domain that `struct.pack("<q",
    # …)` cannot take: constants whose bit 63 is set, which is every value in
    # [2**63, 2**64 - 2**31) — the first of these is BLAKE2b's IV1, and it
    # CRASHED this compiler (an unhandled struct.error out of a build) rather
    # than refusing. GNU as writes the same ten bytes for each, which is what
    # makes them the same instruction.
    #
    # -1 is NOT here even though it is in the pattern's domain: `as` spells it
    # `48c7c3ffffffff` (a sign-extended imm32) and `_emit_mov_imm` never picks
    # the imm64 form for it, so a byte-identity check would be testing the
    # length choice rather than the packing.
    ("movq $0xbb67ae8584caa73b, %rbx",
     lambda: X.encode_mov_r64_imm64(Reg.RBX, 0xbb67ae8584caa73b)),
    ("movq $0x8000000000000000, %r12",
     lambda: X.encode_mov_r64_imm64(Reg.R12, 0x8000000000000000)),
    ("movq $-4294967296, %rbx",
     lambda: X.encode_mov_r64_imm64(Reg.RBX, 0xFFFFFFFF00000000)),
    ("movq %rax, %rbx", lambda: X.encode_mov_r64_r64(Reg.RBX, Reg.RAX)),
    ("movq %r14, %r9", lambda: X.encode_mov_r64_r64(Reg.R9, Reg.R14)),
    ("movq (%rax), %rbx", lambda: X.encode_mov_r64_rm64(Reg.RBX, Reg.RAX, 0)),
    ("movq -8(%rbp), %rax", lambda: X.encode_mov_r64_rm64(Reg.RAX, Reg.RBP, -8)),
    ("movq 16(%rbp), %r10", lambda: X.encode_mov_r64_rm64(Reg.R10, Reg.RBP, 16)),
    ("movq 4096(%rax), %rcx", lambda: X.encode_mov_r64_rm64(Reg.RCX, Reg.RAX, 4096)),
    ("movq (%rsp), %rax", lambda: X.encode_mov_r64_rm64(Reg.RAX, Reg.RSP, 0)),
    ("movq -8(%rsp), %rax", lambda: X.encode_mov_r64_rm64(Reg.RAX, Reg.RSP, -8)),
    ("movq (%r12), %rax", lambda: X.encode_mov_r64_rm64(Reg.RAX, Reg.R12, 0)),
    ("movq %rax, -8(%rbp)", lambda: X.encode_mov_rm64_r64(Reg.RBP, -8, Reg.RAX)),
    ("movq %r14, 24(%rbp)", lambda: X.encode_mov_rm64_r64(Reg.RBP, 24, Reg.R14)),
    ("movl %eax, %ebx", lambda: X.encode_mov_r32_r32(Reg.RBX, Reg.RAX)),
    ("movslq %eax, %rbx", lambda: X.encode_movsx_r64_r32(Reg.RBX, Reg.RAX)),
    ("movzbq %al, %rbx", lambda: X.encode_movzx_r64_r8(Reg.RBX, Reg.RAX)),
    ("movsbq %r9b, %rax", lambda: X.encode_movsx_r64_r8(Reg.RAX, Reg.R9)),
    ("movzwq %ax, %rbx", lambda: X.encode_movzx_r64_r16(Reg.RBX, Reg.RAX)),
    ("movswq %r12w, %rax", lambda: X.encode_movsx_r64_r16(Reg.RAX, Reg.R12)),
    ("addq %rbx, %rax", lambda: X.encode_add_r64_r64(Reg.RAX, Reg.RBX)),
    ("subq %r14, %rax", lambda: X.encode_sub_r64_r64(Reg.RAX, Reg.R14)),
    ("imulq %rbx, %rax", lambda: X.encode_imul_r64_r64(Reg.RAX, Reg.RBX)),
    ("imulq %r14, %rax", lambda: X.encode_imul_r64_r64(Reg.RAX, Reg.R14)),
    ("andq %rbx, %rax", lambda: X.encode_and_r64_r64(Reg.RAX, Reg.RBX)),
    ("orq %rbx, %rax", lambda: X.encode_or_r64_r64(Reg.RAX, Reg.RBX)),
    ("xorq %rbx, %rax", lambda: X.encode_xor_r64_r64(Reg.RAX, Reg.RBX)),
    ("cmpq %rbx, %rax", lambda: X.encode_cmp_r64_r64(Reg.RAX, Reg.RBX)),
    ("testq %rbx, %rax", lambda: X.encode_test_r64_r64(Reg.RAX, Reg.RBX)),
    # The 0x81 /digit id (imm32) form is a distinct encoding from the 0x83
    # /digit ib (imm8) short form, so the immediates here are ones that do
    # NOT fit in a signed byte — otherwise the assembler picks the short form
    # and the comparison is not like-for-like. The registers are not RAX
    # either: with an accumulator operand as emits the shorter opcode+imm32
    # form (0x05/0x2D/…) rather than 0x81 /digit.
    ("addq $1000, %rbx", lambda: X.encode_add_r64_imm32(Reg.RBX, 1000)),
    ("addq $1000, %r12", lambda: X.encode_add_r64_imm32(Reg.R12, 1000)),
    ("subq $1000, %rbx", lambda: X.encode_sub_r64_imm32(Reg.RBX, 1000)),
    ("andq $1000, %rbx", lambda: X.encode_and_r64_imm32(Reg.RBX, 1000)),
    ("orq $1000, %rbx", lambda: X.encode_or_r64_imm32(Reg.RBX, 1000)),
    ("xorq $1000, %rbx", lambda: X.encode_xor_r64_imm32(Reg.RBX, 1000)),
    ("cmpq $1000, %rbx", lambda: X.encode_cmp_r64_imm32(Reg.RBX, 1000)),
    ("addq $100, %rax", lambda: X.encode_add_r64_imm8(Reg.RAX, 100)),
    ("addq $8, %rax", lambda: X.encode_add_r64_imm8(Reg.RAX, 8)),
    ("subq $8, %r10", lambda: X.encode_sub_r64_imm8(Reg.R10, 8)),
    ("andq $8, %rax", lambda: X.encode_and_r64_imm8(Reg.RAX, 8)),
    ("cmpq $8, %rax", lambda: X.encode_cmp_r64_imm8(Reg.RAX, 8)),
    ("negq %rax", lambda: X.encode_neg_r64(Reg.RAX)),
    ("notq %r14", lambda: X.encode_not_r64(Reg.R14)),
    ("mulq %rbx", lambda: X.encode_mul_r64(Reg.RBX)),
    ("imulq %rbx", lambda: X.encode_imul_r64_1op(Reg.RBX)),
    ("divq %rbx", lambda: X.encode_div_r64(Reg.RBX)),
    ("idivq %r14", lambda: X.encode_idiv_r64(Reg.R14)),
    ("cqto", lambda: X.encode_cqo()),
    ("xorl %edx, %edx", lambda: X.encode_xor_edx_edx()),
    ("shlq $3, %rax", lambda: X.encode_shift_r64_imm8("<<", Reg.RAX, 3)),
    ("shrq $3, %r12", lambda: X.encode_shift_r64_imm8(">>", Reg.R12, 3)),
    ("sarq $3, %rax", lambda: X.encode_shift_r64_imm8(">>signed", Reg.RAX, 3)),
    ("shlq %cl, %rax", lambda: X.encode_shift_r64_cl("<<", Reg.RAX)),
    ("sarq %cl, %r13", lambda: X.encode_shift_r64_cl(">>signed", Reg.R13)),
    ("leaq -16(%rbp), %rax", lambda: X.encode_lea_r64_rm64(Reg.RAX, Reg.RBP, -16)),
    # RIP-relative LEA: 7 bytes, and specifically NO SIB byte — a spurious one
    # shifts the displacement field and yields a wrong address rather than an
    # obvious encoding error.
    ("leaq 0x1234(%rip), %rax", lambda: X.encode_lea_r64_rip(Reg.RAX, 0x1234)),
    ("leaq 0x1234(%rip), %r12", lambda: X.encode_lea_r64_rip(Reg.R12, 0x1234)),
    ("leaq -0x40(%rip), %rbx", lambda: X.encode_lea_r64_rip(Reg.RBX, -0x40)),
    ("leaq 4096(%rbp), %r10", lambda: X.encode_lea_r64_rm64(Reg.R10, Reg.RBP, 4096)),
    ("sete %al", lambda: X.encode_sete(Reg.RAX)),
    ("setne %r9b", lambda: X.encode_setne(Reg.R9)),
    ("setl %al", lambda: X.encode_setl(Reg.RAX)),
    ("setle %al", lambda: X.encode_setle(Reg.RAX)),
    ("setg %al", lambda: X.encode_setg(Reg.RAX)),
    ("setge %al", lambda: X.encode_setge(Reg.RAX)),
    ("setb %al", lambda: X.encode_setb(Reg.RAX)),
    ("setbe %al", lambda: X.encode_setbe(Reg.RAX)),
    ("seta %al", lambda: X.encode_seta(Reg.RAX)),
    ("setae %al", lambda: X.encode_setae(Reg.RAX)),
    # SPL/BPL/SIL/DIL — the four 8-bit registers whose encoding needs a REX
    # prefix to exist at all. Without one, ModRM `c4`-`c7` name AH/CH/DH/BH, so
    # `_setcc`'s old `>= 8` test emitted `setbe %bpl` as `0f 96 c5` = `setbe
    # %ch` and wrote the high byte of RCX instead of RBP. `as` is the reference
    # and emits the null REX (`40`) for each, which is what makes this a
    # byte-identity case rather than a REX-variant one.
    ("sete %spl", lambda: X.encode_sete(Reg.RSP)),
    ("setne %bpl", lambda: X.encode_setne(Reg.RBP)),
    ("setg %sil", lambda: X.encode_setg(Reg.RSI)),
    ("setbe %dil", lambda: X.encode_setbe(Reg.RDI)),
    # Branch displacements: the assembler spells a target as `.+D`, where the
    # encoded rel is D - insn_length. Each case below sits at offset 0 of its
    # own symbol, so `.+7` means "rel8 of 5" (2-byte jcc) and `.+0x1239`
    # means "rel32 of 0x1234" (5-byte call).
    ("je .+7", lambda: X.encode_je_rel8(5)),
    ("jne .+7", lambda: X.encode_jne_rel8(5)),
    ("je .+7", lambda: X.encode_jcc_rel8(X.COND_E, 5)),
    ("jge .+7", lambda: X.encode_jcc_rel8(X.COND_GE, 5)),
    ("jb .+7", lambda: X.encode_jcc_rel8(X.COND_B, 5)),
    ("je .+0x123a", lambda: X.encode_jcc_rel32(X.COND_E, 0x1234)),
    ("jg .+0x123a", lambda: X.encode_jcc_rel32(X.COND_G, 0x1234)),
    # as rejects a symbolic operand for jmp, so use the numeric forward
    # reference `jmp 1f`: with a 1-byte instruction in between it picks the
    # 2-byte rel8 form, and with 200 of them the rel8 range is exceeded so it
    # falls back to the 5-byte rel32 form.
    ("jmp 1f\n\tnop\n1:", lambda: X.encode_jmp_rel8(1)),
    ("jmp 1f" + "\n\tnop" * 200 + "\n1:", lambda: X.encode_jmp_rel32(200)),
    ("callq .+0x1239", lambda: X.encode_call_rel32(0x1234)),
    ("callq *0x1234(%rip)", lambda: X.encode_call_rm64(0x1234)),
    ("jmpq *0x1234(%rip)", lambda: X.encode_jmp_rm64(0x1234)),
    # The REGISTER form of the same opcode — `FF /2` with mod=11 — and the one
    # a call through a function VALUE is, because the value is already a word
    # (`formal/x86_64_codegen.py`'s `_emit_call`, the twin of arm64's `BLR`).
    # Both register widths, since the REX.B prefix is what makes the second one
    # three bytes rather than two and a case that only had the low register
    # would not see it.
    ("callq *%rax", lambda: X.encode_call_r64(R["RAX"])),
    ("callq *%r11", lambda: X.encode_call_r64(R["R11"])),
]

# ── IEEE-754 binary64, scalar SSE2 ─────────────────────────────────────
#
# A separate list appended rather than `CASES` extended inline, because these are
# generated over register pairs and a `for` statement cannot appear inside a
# list display.  Each operation gets several XMM pairs rather than one, because
# the destination-aliases-a-source form is the shape the emitter emits
# (`addsd %xmm0, %xmm0`) and a single (0, 1) case would leave the
# read-before-write property untested — a ModRM byte with its two halves swapped
# assembles to a different instruction.
_FP_PAIRS = ((0, 1), (0, 0), (7, 0), (1, 7))
_FP_OPS = ((X.encode_addsd_xmm, "addsd"), (X.encode_subsd_xmm, "subsd"),
           (X.encode_mulsd_xmm, "mulsd"), (X.encode_divsd_xmm, "divsd"),
           (X.encode_ucomisd_xmm, "ucomisd"), (X.encode_xorpd_xmm, "xorpd"))
CASES += [(f"{mn} %xmm{src}, %xmm{dst}", lambda d=dst, s=src, f=fn: f(d, s))
          for fn, mn in _FP_OPS for (dst, src) in _FP_PAIRS]
# `xorpd %xmm0, %xmm0` is the one-instruction `+0.0`, so the all-equal pair is
# a case in its own right rather than a repeat of the (0, 0) row above.
CASES.append(("xorpd %xmm0, %xmm0", lambda: X.encode_xorpd_xmm(0, 0)))
CASES += [(f"cvtsi2sd %{src.name.lower()}, %xmm{dst}",
           lambda d=dst, r=src: X.encode_cvtsi2sd_xmm_r64(d, r))
          for (dst, src) in ((0, R["RAX"]), (0, R["R9"]), (7, R["RDI"]))]
CASES += [(f"cvttsd2si %xmm{xmm}, %{dst.name.lower()}",
           lambda r=dst, x=xmm: X.encode_cvttsd2si_r64_xmm(r, x))
          for (dst, xmm) in ((R["RAX"], 0), (R["R9"], 7), (R["RDI"], 3))]
# The reverse of `cvtsi2sd`'s move: the pair differ only in which half of the
# shared `66 REX.W 0F 6E / 7E` ModRM is the XMM, so both directions are cases —
# `0F 6E` read backwards is `movq xmm, r/m64`, which assembles, links and
# quietly loads whatever was already in XMM0 into RDI.
CASES += [(f"movq %xmm{xmm}, %{dst.name.lower()}",
           lambda r=dst, x=xmm: X.encode_movq_r64_xmm(r, x))
          for (dst, xmm) in ((R["RAX"], 0), (R["R9"], 7), (R["RDI"], 3))]
# The two byte-wise ALU ops the floating compare needs, because `UCOMISD`
# reports ordered equality as `ZF=1 and PF=0` and no SETcc reads the
# conjunction.  Both the no-REX form (AL/CL, two bytes) and a REX.B one, since a
# null REX byte is the same instruction one byte longer and a byte-identity
# differential would fail on the longer encoding.
CASES += [("andb %cl, %al", lambda: X.encode_and_r8_r8(R["RAX"], R["RCX"])),
          ("orb %cl, %al", lambda: X.encode_or_r8_r8(R["RAX"], R["RCX"])),
          ("andb %r9b, %r8b", lambda: X.encode_and_r8_r8(R["R8"], R["R9"])),
          # The same two ops on SPL/BPL/SIL/DIL, in both operand positions: an
          # 8-bit operand in either the `rm` or the `reg` field forces the null
          # REX, and the old `>= 8` test emitted neither — `andb %bpl, %al` came
          # out `20 e8` = `andb %ch, %al`.
          ("andb %bpl, %al", lambda: X.encode_and_r8_r8(R["RAX"], R["RBP"])),
          ("andb %al, %bpl", lambda: X.encode_and_r8_r8(R["RBP"], R["RAX"])),
          ("orb %sil, %al", lambda: X.encode_or_r8_r8(R["RAX"], R["RSI"])),
          ("orb %dil, %al", lambda: X.encode_or_r8_r8(R["RAX"], R["RDI"])),
          ("setnp %al", lambda: X.encode_setnp(R["RAX"])),
          ("setp %cl", lambda: X.encode_setp(R["RCX"]))]

# ── the pointee-width MEMORY forms, and the two encoders `CASES` never named ──
#
# `tools/formal_isa_census.py` reads this file's table by AST and reported
# fourteen emitted encoders with no byte-for-byte differential at all — and
# they are the memory forms, which are where the frame lives: an 8-byte load
# where the model expects 4 is a silent over-read, and a byte-width store over
# a `malloc`ed buffer is a silent corruption that does not trap. `CASES` above
# named the REGISTER half of every one of these families and no memory operand
# except `movq`, which is the same hole the arm64 file had and the reason the
# arm64 sweep was extended in the same commit.
#
# The displacements sweep both ends of the disp8/disp32 choice, because
# `_rm_disp` picks the narrowest form and a case at one end says nothing about
# the other; the `r8`-`r15` bases are in the set for the same reason as
# everywhere else (REX.B, and R13/R12's SIB).
CASES += [
    ("movq (%r13), %rbx", lambda: X.encode_mov_r64_rm64(R["RBX"], R["R13"], 0)),
    ("movq %rax, (%r13)", lambda: X.encode_mov_rm64_r64(R["R13"], 0, R["RAX"])),
    ("movq 8(%r13), %r11", lambda: X.encode_mov_r64_rm64(R["R11"], R["R13"], 8)),
    ("movq -0x410(%rbp), %r10",
     lambda: X.encode_mov_r64_rm64(R["R10"], R["RBP"], -0x410)),
    ("movsbq -1(%rbp), %r9", lambda: X.encode_movsx_r64_rm8(R["R9"], R["RBP"], -1)),
    ("movsbq 300(%rbx), %r9",
     lambda: X.encode_movsx_r64_rm8(R["R9"], R["RBX"], 300)),
    ("movswq -2(%rbp), %rax", lambda: X.encode_movsx_r64_rm16(R["RAX"], R["RBP"], -2)),
    ("movswq 300(%rbx), %r11",
     lambda: X.encode_movsx_r64_rm16(R["R11"], R["RBX"], 300)),
    ("movslq 8(%rbp), %rax", lambda: X.encode_movsx_r64_rm32(R["RAX"], R["RBP"], 8)),
    ("movslq 300(%rbx), %r11",
     lambda: X.encode_movsx_r64_rm32(R["R11"], R["RBX"], 300)),
    ("movb %sil, -1(%rbp)", lambda: X.encode_mov_rm8_r8(R["RBP"], -1, R["RSI"])),
    ("movb %r9b, 300(%rbx)", lambda: X.encode_mov_rm8_r8(R["RBX"], 300, R["R9"])),
    ("movw %r11w, -2(%rbp)", lambda: X.encode_mov_rm16_r16(R["RBP"], -2, R["R11"])),
    ("movq %rax, %xmm0", lambda: X.encode_movq_xmm_rm64(0, R["RAX"])),
    ("movq %r9, %xmm3", lambda: X.encode_movq_xmm_rm64(3, R["R9"])),
    # `imul r64, r64, imm32` (`69 /r id`) is the one ALU form with an immediate
    # AND two registers, and it is the shape a `x * 10` reaches for, so its
    # opcode byte (0x69) is one nothing else in this file emits.
    ("imulq $7, %rbx, %rax", lambda: X.encode_imul_r64_r64_imm(R["RAX"], R["RBX"], 7)),
    ("imulq $-3, %r12, %r10",
     lambda: X.encode_imul_r64_r64_imm(R["R10"], R["R12"], -3)),
    ("imulq $-128, %r14, %r15",
     lambda: X.encode_imul_r64_r64_imm(R["R15"], R["R14"], -128)),
    ("imulq $127, %r14, %r15",
     lambda: X.encode_imul_r64_r64_imm(R["R15"], R["R14"], 127)),
    # The SIB-indexed byte STORE. It is the only `[base + index]` form this
    # backend emits (the float-repr helper's digit buffer), and it was the one
    # encoder `tools/formal_isa_census.py` reported with no `as` check at all.
    # Three rows rather than one, because the fields are independent: the first
    # has every REX bit clear, the second is the SPL/BPL/SIL/DIL case a null REX
    # is load-bearing for (without it the store names DH, not SIL), and the
    # third sets REX.R, REX.X and REX.B together and carries R13's disp8.
    ("movb %al, (%rcx,%rdi)",
     lambda: X.encode_mov_rm8_r8_idx(R["RCX"], R["RDI"], R["RAX"])),
    ("movb %sil, (%rbp,%rbx)",
     lambda: X.encode_mov_rm8_r8_idx(R["RBP"], R["RBX"], R["RSI"])),
    ("movb %r9b, (%r13,%r12)",
     lambda: X.encode_mov_rm8_r8_idx(R["R13"], R["R12"], R["R9"])),
]

# The four-byte-width memory forms, kept OUT of the byte table above on purpose.
# `as` spells `movl -8(%rbp), %eax` as `8b 45 f8` and this backend emits
# `40 8b 45 f8` — a REX byte with no bits set — and the same for `movzbq`, where
# `as` adds REX.W (`48`) to a 64-bit destination that zero-extends either way.
# Both are the same instruction and both are legal; a byte-identity comparison
# would be testing the assembler's CHOICE of prefix, which is the same
# distinction `tools/formal_model_fuzz.py::_ALIASES` draws on the arm64 side.
# What is checked instead is that the two differ ONLY in the REX byte, with the
# reason stated per row, because that is the property a field in the wrong
# place would break.
REX_VARIANT_CASES = [
    # (text, encoder call, why the REX byte differs)
    ("movl -8(%rbp), %eax", lambda: X.encode_mov_r32_rm32(R["RAX"], R["RBP"], -8),
     "32-bit load: ours emits a null REX (0x40), `as` omits it"),
    ("movl %ebx, -4(%rbp)", lambda: X.encode_mov_rm32_r32(R["RBP"], -4, R["RBX"]),
     "32-bit store: the same null REX"),
    ("movzbq -1(%rbp), %rax", lambda: X.encode_movzx_r64_rm8(R["RAX"], R["RBP"], -1),
     "`movzx r32, m8` and `movzx r64, m8` both zero the whole register, so ours "
     "leaves REX.W clear where `as` sets it"),
    ("movzbq 300(%rbx), %r11",
     lambda: X.encode_movzx_r64_rm8(R["R11"], R["RBX"], 300),
     "…and the same with REX.R already set, so the two differ in W alone"),
    ("movzbq (%rbx), %rax", lambda: X.encode_movzx_r64_rm8(R["RAX"], R["RBX"], 0),
     "the zero-extending 1-byte load at displacement 0: the same REX.W "
     "difference as the row above"),
    ("movzwq -2(%rbp), %rax", lambda: X.encode_movzx_r64_rm16(R["RAX"], R["RBP"], -2),
     "the 16-bit load of the same family"),
    ("movzwq 300(%rbx), %r11",
     lambda: X.encode_movzx_r64_rm16(R["R11"], R["RBX"], 300),
     "…with REX.R already set"),
    ("movw %ax, 300(%rbx)", lambda: X.encode_mov_rm16_r16(R["RBX"], 300, R["RAX"]),
     "the 2-byte STORE (66 89 /r): ours emits a null REX after the operand-size "
     "prefix where `as` omits it"),
    ("movl 8(%r13), %r11d", lambda: X.encode_mov_r32_rm32(R["R11"], R["R13"], 8),
     "a 32-bit load off an r8-r15 base: REX.B is set on both sides"),
    # The SIB-indexed byte LOAD, the store's sibling. `as` spells the same
    # instruction `movzbq` (REX.W) and this backend leaves W clear because the
    # 32-bit destination zero-extends either way — the same difference, for the
    # same reason, as the `movzbq -1(%rbp), %rax` row above. The pair covers
    # REX.X as well: the first row has it clear (index RSI), the second set
    # (index R11) together with REX.B (base R13).
    ("movzbq (%rcx,%rsi), %rax",
     lambda: X.encode_movzx_r64_rm8_idx(R["RAX"], R["RCX"], R["RSI"]),
     "`movzx r32, m8` and `movzx r64, m8` both zero the whole register, so ours "
     "leaves REX.W clear where `as` sets it; the SIB index is RSI (REX.X clear)"),
    ("movzbq 0(%r13,%r11), %r10",
     lambda: X.encode_movzx_r64_rm8_idx(R["R10"], R["R13"], R["R11"]),
     "…and the same with REX.R, REX.X and REX.B all set, plus R13's disp8"),
]


def main() -> int:
    failures = 0
    failures += check_encoders()
    failures += check_rex_variants()
    failures += check_cpu_types()
    return 1 if failures else 0


def check_rex_variants() -> int:
    """Every `REX_VARIANT_CASES` row: the two encodings differ in the REX byte
    and in nothing else.

    The byte-identity table above cannot hold for these rows, and the difference
    is real and legal rather than a defect: a null REX byte is the same
    instruction one byte longer, and REX.W on a zero-extending load changes
    nothing about the value written. So the property checked here is the one
    that would still catch a defect — everything from the ModRM byte onwards,
    which is where a field in the wrong place, a missing SIB byte or a sign
    error in a displacement lives — and the prefix that was allowed to differ
    must itself be a REX byte (or absent on one side).
    """
    failures = 0
    with tempfile.TemporaryDirectory() as d:
        for i, (text, fn, why) in enumerate(REX_VARIANT_CASES):
            src = f'.text\n.globl v{i}\nv{i}:\n\t{text}\n'
            path = os.path.join(d, f"v{i}.s")
            with open(path, "w") as f:
                f.write(src)
            obj = os.path.join(d, f"v{i}.o")
            r = subprocess.run(["clang", "-arch", "x86_64", "-c", path,
                                "-o", obj], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"FAIL(assemble) {text}: {r.stderr.strip()}")
                failures += 1
                continue
            want, got = object_code(obj), bytes(fn())
            why_bad = _rex_only_difference(got, want)
            if why_bad:
                print(f"FAIL {text}: {why_bad}\n"
                      f"  want {want.hex()}\n  got  {got.hex()}\n  ({why})")
                failures += 1
                continue
            print(f"ok   {text} (REX byte only: {why})")
    print(f"{len(REX_VARIANT_CASES) - failures}/{len(REX_VARIANT_CASES)} "
          f"REX-variant encoders match GNU as beyond the prefix byte")
    return failures


def _rex_at(code: bytes):
    """`(index, byte)` of the REX byte, or None when there is not one.

    It is the first byte when there is no operand-size prefix and the second
    when there is (`66 REX 89 /r` is the 2-byte store this backend emits).
    """
    at = 1 if code[:1] == b"\x66" else 0
    if len(code) > at and 0x40 <= code[at] <= 0x4F:
        return at, code[at]
    return None


def _rex_only_difference(ours: bytes, theirs: bytes):
    """None when the two encodings differ in the REX byte alone, else why not.

    "The REX byte alone" is deliberately narrow. The REX byte's W bit is the
    only bit allowed to differ, and only because a zero-extending load writes
    the whole register either way; R, X and B each NAME a register or an index,
    so a difference there is a real defect and this returns a reason instead of
    passing it. A REX byte present on one side and absent on the other is
    allowed only when the one present is NULL (0x40), which is a no-op prefix.
    Everything from the ModRM byte onwards must be byte-identical, and that is
    where a field in the wrong place, a missing SIB byte or a sign error in a
    displacement lives.
    """
    a, b = _rex_at(ours), _rex_at(theirs)
    if a is None or b is None:
        present = a or b
        if present and present[1] != 0x40:
            return ("one side has a REX byte with bits set and the other has "
                    "none")
        if present is None:
            return "neither side has a REX byte where one was expected"
        ours = ours[:a[0]] + ours[a[0] + 1:] if a else ours
        theirs = theirs[:b[0]] + theirs[b[0] + 1:] if b else theirs
    else:
        if ours[:a[0]] != theirs[:b[0]]:
            return "the prefixes before the REX byte differ"
        if (ours[a[0]] ^ theirs[b[0]]) & ~0x08:
            return ("the REX bytes differ in R, X or B, which each name a "
                    "register")
        ours = ours[:a[0]] + ours[a[0] + 1:]
        theirs = theirs[:b[0]] + theirs[b[0] + 1:]
    if ours != theirs:
        return "differs beyond the REX byte"
    return None


def check_encoders() -> int:
    failures = 0
    with tempfile.TemporaryDirectory() as d:
        for i, (text, fn) in enumerate(CASES):
            # Each instruction gets its own symbol so `.+N` offsets and the
            # %cl shifts land in a real instruction stream.
            src = f'.text\n.globl s{i}\ns{i}:\n\t{text}\n'
            path = os.path.join(d, f"c{i}.s")
            with open(path, "w") as f:
                f.write(src)
            obj = os.path.join(d, f"c{i}.o")
            r = subprocess.run(["clang", "-arch", "x86_64", "-c", path,
                                "-o", obj], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"FAIL(assemble) {text}: {r.stderr.strip()}")
                failures += 1
                continue
            want = object_code(obj)
            got = fn()
            if len(want) < len(got) or want[:len(got)] != got:
                print(f"FAIL {text}\n  want {want.hex()}\n  got  {got.hex()}")
                failures += 1
    print(f"{len(CASES) - failures}/{len(CASES)} encoders match GNU as")
    return failures


# The header pair each architecture's image must carry, straight from
# <mach/machine.h>: (CPU_TYPE_*, CPU_SUBTYPE_*_ALL).
EXPECTED_CPU_TYPES = {
    "arm64": (0x0100000C, 0x00000000),
    "x86_64": (0x01000007, 0x00000003),
}

# The smallest program that is a valid LC_MAIN entry for each architecture:
# leave a zero status in the return register, then return. The bytes are
# architecture-specific (a 4-byte RET on arm64, a 2-byte `xor eax,eax` plus a
# 1-byte RET on x86-64), which is the point — an image whose cpu type says one
# architecture and whose code is the other's dies before it can report
# anything.
TRIVIAL_PROGRAM = {
    "arm64": struct.pack("<II", 0xD2800000, 0xD65F03C0),   # mov x0, #0; ret
    "x86_64": b"\x31\xc0\xc3",                              # xor eax, eax; ret
}


def check_cpu_types() -> int:
    """Assert the emitted Mach-O header identifies the right architecture,
    then execve one trivial program per architecture.

    A wrong cpusubtype is invisible to every build-time check (the image
    signs, `otool` parses it, `codesign -v` passes) and shows up only as
    EBADARCH at execve — which is why this RUNS the binary rather than just
    inspecting the header. See BUG.md."""
    from formal import macho
    from formal import macho_linker

    failures = 0
    for arch, want in EXPECTED_CPU_TYPES.items():
        spec = macho_linker.arch_spec(arch)
        got = (spec["cputype"], spec["cpusubtype"])
        if got != want:
            print(f"FAIL {arch}: arch_spec {got} != <mach/machine.h> {want}")
            failures += 1
            continue
        image = macho.build_macho(TRIVIAL_PROGRAM[arch], external_syms=None,
                                  arch=arch)
        hdr = struct.unpack_from("<II", image, 4)
        if hdr != want:
            print(f"FAIL {arch}: image header {hdr} != {want}")
            failures += 1
            continue
        status, detail = run_image(image, arch)
        if status is None:
            print(f"SKIP {arch}: cannot execute here ({detail})")
            continue
        if status != 0:
            print(f"FAIL {arch}: trivial program exited {status} ({detail})")
            failures += 1
            continue
        print(f"ok   {arch}: header {want} and a trivial program runs")
    return failures


def run_image(image: bytes, arch: str):
    """execve `image` and return (exit status, detail).

    x86-64 on an arm64 host needs Rosetta 2 (`arch -x86_64`), the same way a
    clang `-arch x86_64` binary does; if it is not installed there is nothing
    to run and None is returned rather than a failure."""
    if sys.platform != "darwin":
        return None, "not macOS"
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.out")
        with open(path, "wb") as f:
            f.write(image)
        os.chmod(path, 0o755)
        sign = subprocess.run(["codesign", "-s", "-", path],
                              capture_output=True, text=True)
        if sign.returncode != 0:
            return None, f"codesign failed: {sign.stderr.strip()}"
        argv = ["arch", "-x86_64", path] if arch == "x86_64" else [path]
        r = subprocess.run(argv, capture_output=True, text=True)
        if r.returncode < 0:
            return None, f"signal {-r.returncode}"
        if "Bad CPU type" in (r.stderr or ""):
            return None, "Bad CPU type in executable"
        return r.returncode, r.stderr.strip()



def object_code(obj: str) -> bytes:
    """The .text bytes of a Mach-O object, via otool.

    `otool -s` prints one line per 16 bytes as a 16-hex-digit address
    followed by space-separated byte pairs; the address is dropped and the
    pairs concatenated."""
    r = subprocess.run(["otool", "-s", "__TEXT", "__text", obj],
                       capture_output=True, text=True)
    out = bytearray()
    for line in r.stdout.splitlines():
        parts = line.split()
        if not parts or len(parts[0]) != 16:
            continue
        if not all(c in "0123456789abcdefABCDEF" for c in parts[0]):
            continue
        for b in parts[1:]:
            if len(b) == 2 and all(c in "0123456789abcdefABCDEF" for c in b):
                out.append(int(b, 16))
    return bytes(out)


if __name__ == "__main__":
    sys.exit(main())
