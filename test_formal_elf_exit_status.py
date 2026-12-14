#!/usr/bin/env python3
"""test_formal_elf_exit_status.py -- the exit-status convention of an ELF
image, pinned host-independently.

FORMAL ELF part 1 of the replan of
`bugs/hard/FORMAL_elf_runtime_not_built-part4-part2.md`: when the ELF
codegen emits the entry for a program whose `main` returns a value, the
emitted bytes must end the process with that value as the exit status.
An ELF process entry is jumped to (by ld.so, ultimately by the kernel) —
there is no caller to `ret` to — so the startup stub must feed the entry
function's return register to the Linux `exit_group` syscall itself. The
Mach-O stub's `ret` works because dyld calls the entry point as a
function and exits with its return value; that contract does not exist
on the ELF side, and before this pin nothing checked the ELF side at
all, so a change could make a Linux run exit with the wrong number (or
jump into the entry stack) with every other check green.

What is asserted, per backend (`x86_64`, `arm64`), per program:

* the literal program (`main` returns 42): the exit tail of the startup
  stub — everything after the stub's call to `main` — flushes stdio,
  moves the return register into the syscall's status argument, loads
  the `exit_group` number, and issues the syscall, with no `ret` left in
  it; and `main`'s own body materialises the immediate 42 into the
  return register. The chain is the point: an immediate in the tail
  would prove nothing by itself, because the tail must carry whatever
  `main` computed, and for the literal program that word is 42.
* the computed program (`main` returns `helper()`, which returns 13):
  the same tail, unchanged, while `main`'s body contains a call to
  `helper` and no materialisation of 13 — the value arrives through the
  return register, so the convention is pinned for a computed value and
  not only for a literal the stub could in principle have baked in.
* the Mach-O stub for the same program still ends in `ret` and contains
  no such syscall: the ELF tail is a property of the ELF build, reached
  through the same `_make_codegen(arch, fmt, ...)` seam `compile_formal`
  uses, and the Mach-O contract is unchanged.
* and the stack the stub issues its `call`s on, per container: RSP mod 16
  is tracked through the emitted instructions, every `call` in the stub
  must be at a 16-byte boundary (SysV), and the frame must be balanced at
  the terminator. The two entries differ by exactly one return address —
  dyld CALLS a Mach-O entry point, ld.so JUMPS to an ELF one — so a single
  frame layout put `call main` at 8 mod 16 on the ELF side and the floor
  read at 8 mod 16 on the Mach-O side before this case existed.

The decode is limited to the exit tail, `main`'s materialisation/call,
and `helper`'s materialisation. Whole images are never compared byte
for byte: that would fail on any unrelated codegen change and would say
nothing about the exit value.

Host-independent: the codegen is driven in-process through
`formal/build.py::_make_codegen` on any host, no toolchain, no executed
image, no skip:

    python3 test_formal_elf_exit_status.py

Its last line is `N/N checks passed`.
"""

import struct
import sys
import traceback

sys.path.insert(0, __file__.rsplit("/", 1)[0] if "/" in __file__ else ".")

import formal.build as B  # noqa: E402
import fire_compiler as F  # noqa: E402
from formal import arm64 as A  # noqa: E402
from formal import elf  # noqa: E402
from formal import x86_64_decode as DEC  # noqa: E402
from formal.macho_linker import TEXT_BASE  # noqa: E402

RESULTS = []

LITERAL_PROGRAM = "def main():\n    return 42\n"
LITERAL_VALUE = 42
COMPUTED_PROGRAM = (
    "def helper():\n"
    "    return 13\n"
    "\n"
    "def main():\n"
    "    return helper()\n"
)
COMPUTED_VALUE = 13

# Linux `__NR_exit_group` per backend (asm/unistd_64.h; asm-generic/unistd.h).
X86_EXIT_GROUP = 231
ARM64_EXIT_GROUP = 94

# x86-64 register numbers (`formal/x86_64.py::Reg`).
RAX, RBX, RDI, RSP = 0, 3, 7, 4

# RSP mod 16 at the startup stub's first instruction, per container. The
# SysV x86-64 ABI fixes this from the other side: at a `call` RSP is
# 16-byte aligned, so a CALLEE's entry residue is 8 (the call pushed its
# return address). A Linux process entry is JUMPED to by ld.so (ultimately
# the kernel) with the stack the kernel built and no return address, so the
# platform ABI's process-entry alignment is 0 and `argc` is at `[rsp]`.
# dyld CALLS a Mach-O entry point as a function, so that stub starts with
# the return address on the stack: residue 8.
ENTRY_RSP_RESIDUE = {"elf": 0, "macho": 8}


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def compile_program(src, arch, fmt="elf"):
    """`(code, info)` for `src` through the `_make_codegen` seam."""
    stmts = F.Parser(F.py_tokenize(src)).with_filename("t").parse_module()
    gen = B._make_codegen(arch, fmt, 0)
    base = elf.DEFAULT_BASE if fmt == "elf" else TEXT_BASE
    code, info = gen.compile(stmts, base_addr=base)
    return code, info


def body_end(info, code, name):
    """Offset where `name`'s body ends: the next function or the string pool.

    The `*_sf*_ok` stack-guard labels sit INSIDE a body, so they are not
    boundaries; the next definition (`helper`) and the first interned
    string (`str_0`) are."""
    base = info["base_addr"]
    start = info["labels"][name] - base
    ends = [addr - base for label, addr in info["labels"].items()
            if addr - base > start
            and (label == "helper" or label.startswith("str_"))]
    return min(ends) if ends else len(code)


def word_at(code, off):
    return struct.unpack_from("<I", code, off)[0]


def enc_word(data):
    return struct.unpack("<I", data)[0]


# ── x86-64 ────────────────────────────────────────────────────────────────

def x86_stub(code, info):
    """Decoded startup stub, or None if the stub does not decode linearly."""
    main_off = info["labels"]["main"] - info["base_addr"]
    try:
        return DEC.decode_all(code, 0, main_off), main_off
    except DEC.DecodeError:
        return None, main_off


def x86_check_tail(code, info, program):
    """The ELF exit tail after the stub's call to `main`. Returns success."""
    got, main_off = x86_stub(code, info)
    if not check(got is not None,
                 f"[{program} x86_64] the ELF startup stub decodes linearly"):
        return False
    insns = got
    call_idx = next(
        (i for i, ins in enumerate(insns)
         if ins.form == "call_rel32"
         and ins.offset + ins.length + ins.imm == main_off),
        None)
    if not check(call_idx is not None,
                 f"[{program} x86_64] the stub calls main"):
        return False
    tail = insns[call_idx + 1:]
    ok = check(tail and tail[-1].form == "syscall",
               f"[{program} x86_64] the exit tail ends in a syscall",
               repr([i.form for i in tail[-3:]]))
    ok &= check(len(tail) >= 2
                and tail[-2].form == "mov_rm64_imm32"
                and tail[-2].rm == RAX and tail[-2].imm == X86_EXIT_GROUP,
                f"[{program} x86_64] the syscall number loaded into RAX is "
                f"exit_group ({X86_EXIT_GROUP})",
                repr([(i.form, i.rm, i.imm) for i in tail[-2:]]))
    # mov rbx, rax (park the result) ... call fflush ... mov rdi, rbx.
    park = next((i for i, ins in enumerate(tail)
                 if ins.form == "mov_rm64_r64" and ins.reg == RAX
                 and ins.rm == RBX), None)
    # The flush is the compiler's own extern call inside the tail; its
    # address is the one `info` published for the `fflush` extern.
    flush_off = next(
        (c["addr"] - info["base_addr"] for c in info.get("extern_calls") or []
         if c.get("sym") == "fflush"
         and c["addr"] - info["base_addr"] < main_off), None)
    flush = next((i for i, ins in enumerate(tail)
                  if ins.offset == flush_off), None) \
        if flush_off is not None else None
    mov_rdi = next((i for i, ins in enumerate(tail)
                    if ins.form == "mov_rm64_r64" and ins.reg == RBX
                    and ins.rm == RDI), None)
    ok &= check(park is not None,
                f"[{program} x86_64] the tail moves the return register "
                f"RAX into RBX before the flush")
    ok &= check(flush is not None,
                f"[{program} x86_64] the tail calls fflush(NULL) so a raw "
                f"syscall exit cannot strand buffered stdout")
    ok &= check(mov_rdi is not None,
                f"[{program} x86_64] the tail moves the parked status into "
                f"RDI, the exit-status argument register")
    ordered = (park is not None and flush is not None
               and mov_rdi is not None and park < flush < mov_rdi)
    ok &= check(ordered,
                f"[{program} x86_64] order: park result, flush, load status")
    ok &= check(all(ins.form != "ret" for ins in tail),
                f"[{program} x86_64] no ret survives in the ELF exit tail")
    return ok


def x86_body(code, info, name):
    base = info["base_addr"]
    start = info["labels"][name] - base
    return DEC.decode_all(code, start, body_end(info, code, name))


def x86_check_literal(code, info):
    main = x86_body(code, info, "main")
    ok = check(any(i.form == "mov_rm64_imm32" and i.rm == RAX
                   and i.imm == LITERAL_VALUE for i in main),
               "[literal x86_64] main materialises the immediate 42 in RAX, "
               "the register the tail then parks and exits with")
    return ok


def x86_check_computed(code, info):
    base = info["base_addr"]
    main = x86_body(code, info, "main")
    helper_off = info["labels"]["helper"] - base
    ok = check(any(i.form == "call_rel32"
                   and i.offset + i.length + i.imm == helper_off
                   for i in main),
               "[computed x86_64] main calls helper instead of materialising "
               "a literal")
    ok &= check(not any(i.form == "mov_rm64_imm32" and i.rm == RAX
                        and i.imm == COMPUTED_VALUE for i in main),
                "[computed x86_64] 13 appears nowhere as a literal in main")
    helper = x86_body(code, info, "helper")
    ok &= check(any(i.form == "mov_rm64_imm32" and i.rm == RAX
                    and i.imm == COMPUTED_VALUE for i in helper),
                "[computed x86_64] helper materialises 13 in RAX, the value "
                "the tail exits with")
    return ok


def x86_check_macho_stub(code, info):
    got, main_off = x86_stub(code, info)
    if not check(got is not None,
                 "[literal x86_64 macho] the Mach-O startup stub decodes"):
        return
    insns = got
    call_idx = next(
        (i for i, ins in enumerate(insns)
         if ins.form == "call_rel32"
         and ins.offset + ins.length + ins.imm == main_off),
        None)
    tail = insns[call_idx + 1:] if call_idx is not None else []
    check(tail and tail[-1].form == "ret",
          "[literal x86_64 macho] the Mach-O stub still returns to dyld")
    check(all(i.form != "syscall" for i in insns),
          "[literal x86_64 macho] no syscall is emitted on the Mach-O path")


def x86_stub_rsp(code, info, entry_residue):
    """`(calls, end_residue, unknown)` for the startup stub, in RSP mod 16.

    Walks the stub's instruction stream — the entry to `main`, the same span
    the exit-tail case reads — applying the stack effect of every shape the
    stub can emit: `push`/`pop` move RSP by one word, an immediate SUB/ADD on
    RSP moves it by that much, and a `call` is an EVENT rather than a move
    (the callee's `ret` restores RSP before the next instruction, so the walk
    continues from the pre-call value). A WRITE to RSP the walker does not
    model is returned in `unknown` instead of being assumed harmless, so a
    new stub shape fails the case rather than passing it by accident.
    """
    main_off = info["labels"]["main"] - info["base_addr"]
    insns = DEC.decode_all(code, 0, main_off)
    rsp = entry_residue
    calls = []
    unknown = []
    for ins in insns:
        form = ins.form
        if form.startswith("push"):
            rsp = (rsp - 8) % 16
        elif form.startswith("pop"):
            rsp = (rsp + 8) % 16
        elif form.startswith("call"):
            calls.append((ins, rsp))
        elif getattr(ins, "rm", None) == RSP:
            if form in ("alu_ri8:add", "alu_ri32:add"):
                rsp = (rsp + ins.imm) % 16
            elif form in ("alu_ri8:sub", "alu_ri32:sub"):
                rsp = (rsp - ins.imm) % 16
            else:
                unknown.append((ins.offset, form))
        # A READ of RSP (`mov rbp, rsp`) moves nothing.
    return calls, rsp, unknown


def x86_check_stub_stack(code, info, fmt, program):
    """The stub's calls are issued with the stack the ABI requires.

    `call` instruction ⇒ RSP 16-byte aligned. That is the whole of the frame
    discipline, and it is per CONTAINER because the entries differ by exactly
    one return address: the ELF process entry arrives at residue 0 and the
    stub must lay down the 8-byte slot dyld's call would have, while the
    Mach-O `ret` must still find the return address dyld pushed on top. Both
    arms therefore run their body (the floor read and `call main`) at 0 and
    leave the terminator (`syscall`/`ret`) on the stack its container started
    it on.
    """
    try:
        calls, end, unknown = x86_stub_rsp(code, info, ENTRY_RSP_RESIDUE[fmt])
    except DEC.DecodeError as e:
        check(False, f"[{program} x86_64 {fmt}] the startup stub decodes",
              str(e))
        return False
    main_off = info["labels"]["main"] - info["base_addr"]
    to_main = [ins for ins, _res in calls
               if ins.form == "call_rel32"
               and ins.offset + ins.length + ins.imm == main_off]
    ok = check(not unknown,
               f"[{program} x86_64 {fmt}] the stack walker models every RSP "
               f"write in the startup stub", repr(unknown))
    ok &= check(len(to_main) == 1,
                f"[{program} x86_64 {fmt}] the stub calls main exactly once",
                repr([i.form for i, _r in calls]))
    ok &= check(all(res == 0 for _ins, res in calls),
                f"[{program} x86_64 {fmt}] every call the stub issues has RSP "
                f"16-byte aligned, per the SysV ABI — the stack the entry "
                f"arrived on must be given back before the entry function is "
                f"called", repr([(hex(i.offset), r) for i, r in calls]))
    ok &= check(end == ENTRY_RSP_RESIDUE[fmt],
                f"[{program} x86_64 {fmt}] the stub leaves RSP exactly at the "
                f"entry's own residue — its frame is balanced, so the exit "
                f"tail runs on the stack the process started with",
                f"end residue {end}, entry {ENTRY_RSP_RESIDUE[fmt]}")
    return ok


# ── arm64 ─────────────────────────────────────────────────────────────────

def arm64_words(code, start, end):
    return [word_at(code, off) for off in range(start, end, 4)]


def arm64_bl_target(word, off):
    """Absolute file offset a BL at `off` targets, or None if not a BL."""
    if word >> 26 != 0b100101:
        return None
    imm = word & 0x03FFFFFF
    if imm >= (1 << 25):
        imm -= 1 << 26
    return off + imm * 4


def arm64_tail(code, info):
    """`(words, bl_main_index, main_off)` for the stub, or (None, ..)."""
    base = info["base_addr"]
    main_off = info["labels"]["main"] - base
    words = arm64_words(code, 0, main_off)
    for i, w in enumerate(words):
        if arm64_bl_target(w, i * 4) == main_off:
            return words, i, main_off
    return words, None, main_off


def arm64_check_tail(code, info, program):
    words, call_idx, main_off = arm64_tail(code, info)
    if not check(call_idx is not None,
                 f"[{program} arm64] the stub branches with link to main"):
        return False
    tail = words[call_idx + 1:]
    base = info["base_addr"]
    ok = check(bool(tail) and tail[-1] == enc_word(A.encode_svc(0)),
               f"[{program} arm64] the exit tail ends in svc #0",
               repr([hex(w) for w in tail[-3:]]))
    ok &= check(len(tail) >= 2
                and tail[-2] == enc_word(A.encode_movz_xd_imm(8, ARM64_EXIT_GROUP)),
                f"[{program} arm64] X8 is loaded with exit_group "
                f"({ARM64_EXIT_GROUP}), the Linux arm64 syscall number")
    park = enc_word(A.encode_stp_sp_pre(0, 31))
    unpark = enc_word(A.encode_ldp_sp_post(0, 31))
    # `encode_and_xd_xn_imm`'s third argument is a width: AND #(2^8 - 1).
    mask = enc_word(A.encode_and_xd_xn_imm(0, 0, 8))
    frame = enc_word(A.encode_ldp_sp_post(29, 30))
    flush_off = next(
        (c["addr"] - base for c in info.get("extern_calls") or []
         if c.get("sym") == "fflush" and c["addr"] - base < main_off), None)
    flush_idx = None
    if flush_off is not None:
        for i, w in enumerate(tail):
            if (call_idx + 1 + i) * 4 == flush_off \
                    and arm64_bl_target(w, flush_off) is not None:
                flush_idx = i
    def find(word, after=-1):
        return next((i for i, w in enumerate(tail)
                     if w == word and i > after), None)
    park_i = find(park)
    unpark_i = find(unpark, park_i if park_i is not None else -1)
    mask_i = find(mask, unpark_i if unpark_i is not None else -1)
    frame_i = find(frame, mask_i if mask_i is not None else -1)
    ok &= check(park_i is not None and flush_idx is not None
                and park_i < flush_idx,
                f"[{program} arm64] the status is parked on the stack before "
                f"the fflush call")
    ok &= check(flush_idx is not None,
                f"[{program} arm64] the tail calls fflush(NULL) so a raw svc "
                f"exit cannot strand buffered stdout")
    ok &= check(unpark_i is not None and mask_i is not None
                and unpark_i < mask_i,
                f"[{program} arm64] the parked status is restored into X0 "
                f"(return register = first syscall argument) and masked to "
                f"a byte")
    ok &= check(frame_i is not None and frame_i < len(tail) - 2,
                f"[{program} arm64] the stub frame is restored before the "
                f"syscall number is loaded")
    ok &= check(enc_word(A.encode_ret()) not in tail,
                f"[{program} arm64] no ret survives in the ELF exit tail")
    return ok


def arm64_movz_x0(value):
    """Both spellings `_emit_mov_imm` may choose for `movz x0, #value`."""
    return {enc_word(A.encode_movz_wd_imm(0, value)),
            enc_word(A.encode_movz_xd_imm(0, value))}


def arm64_body_words(code, info, name):
    base = info["base_addr"]
    start = info["labels"][name] - base
    return arm64_words(code, start, body_end(info, code, name)), start


def arm64_check_literal(code, info):
    words, _ = arm64_body_words(code, info, "main")
    return check(any(w in arm64_movz_x0(LITERAL_VALUE) for w in words),
                 "[literal arm64] main materialises the immediate 42 in X0, "
                 "the register the tail exits with")


def arm64_check_computed(code, info):
    base = info["base_addr"]
    main_words, main_start = arm64_body_words(code, info, "main")
    helper_off = info["labels"]["helper"] - base
    calls = any(arm64_bl_target(w, main_start + i * 4) == helper_off
                for i, w in enumerate(main_words))
    ok = check(calls,
               "[computed arm64] main calls helper instead of materialising "
               "a literal")
    ok &= check(not any(w in arm64_movz_x0(COMPUTED_VALUE) for w in main_words),
                "[computed arm64] 13 appears nowhere as a literal in main")
    helper_words, _ = arm64_body_words(code, info, "helper")
    ok &= check(any(w in arm64_movz_x0(COMPUTED_VALUE) for w in helper_words),
                "[computed arm64] helper materialises 13 in X0, the value "
                "the tail exits with")
    return ok


def arm64_check_macho_stub(code, info):
    words, call_idx, main_off = arm64_tail(code, info)
    check(call_idx is not None and bool(words)
          and words[-1] == enc_word(A.encode_ret()),
          "[literal arm64 macho] the Mach-O stub still returns to dyld")
    check(all(w != enc_word(A.encode_svc(0)) for w in words),
          "[literal arm64 macho] no svc exit is emitted on the Mach-O path")


# ── driver ────────────────────────────────────────────────────────────────

def test_x86_literal():
    code, info = compile_program(LITERAL_PROGRAM, "x86_64")
    x86_check_tail(code, info, "literal")
    x86_check_literal(code, info)


def test_x86_computed():
    code, info = compile_program(COMPUTED_PROGRAM, "x86_64")
    x86_check_tail(code, info, "computed")
    x86_check_computed(code, info)


def test_x86_macho_unchanged():
    code, info = compile_program(LITERAL_PROGRAM, "x86_64", fmt="macho")
    x86_check_macho_stub(code, info)


def test_x86_stub_stack_discipline():
    """The ELF stub calls `main` on the stack the ABI guarantees.

    One case per container, because the two entries differ in exactly the
    fact this asks about: ld.so JUMPS to an ELF process entry (residue 0,
    no return address), dyld CALLS a Mach-O one (residue 8, return address
    pushed). The arm64 twin needs no such case: its save is a 16-byte
    `stp sp, pre`, which keeps SP aligned on both containers by
    construction; x86-64's `push rbp` is 8 and happens to match dyld's call.
    """
    code, info = compile_program(COMPUTED_PROGRAM, "x86_64", fmt="elf")
    x86_check_stub_stack(code, info, "elf", "computed")
    code, info = compile_program(LITERAL_PROGRAM, "x86_64", fmt="macho")
    x86_check_stub_stack(code, info, "macho", "literal")


def test_arm64_literal():
    code, info = compile_program(LITERAL_PROGRAM, "arm64")
    arm64_check_tail(code, info, "literal")
    arm64_check_literal(code, info)


def test_arm64_computed():
    code, info = compile_program(COMPUTED_PROGRAM, "arm64")
    arm64_check_tail(code, info, "computed")
    arm64_check_computed(code, info)


def test_arm64_macho_unchanged():
    code, info = compile_program(LITERAL_PROGRAM, "arm64", fmt="macho")
    arm64_check_macho_stub(code, info)


def main():
    for case in (test_x86_literal, test_x86_computed, test_x86_macho_unchanged,
                 test_x86_stub_stack_discipline,
                 test_arm64_literal, test_arm64_computed,
                 test_arm64_macho_unchanged):
        try:
            case()
        except Exception:
            check(False, f"{case.__name__} raised", traceback.format_exc())
    failed = [w for ok, w in RESULTS if not ok]
    passed = len(RESULTS) - len(failed)
    print(f"{passed}/{len(RESULTS)} checks passed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
