#!/usr/bin/env python3
"""test_formal_elf_exit_status.py -- an ELF image ends the process with `main`'s value.

FORMAL ELF, exit status (the x86-64 half of the ELF runtime work): the startup
stub is the ELF entry point. On Linux the kernel enters it the way it
enters `_start`, with `argc` at `[rsp]` and nothing above it to return to, so a
stub that ends in `ret` after `call main` does not exit with `main`'s value: it
pops `argc` as a return address and faults. The exit status is delivered by the
stub calling the C library's `exit(status)` with the entry function's result in
RDI, which is exactly what `X86_64Codegen._emit_call_exit(computed=True)` emits.

This file pins that convention in-process, on any host, with no toolchain and no
execution of the image. It decodes the bytes the x86-64 backend emits for the
ELF format and checks:

  1. the stub's exit tail is `and rax, 0xff ; mov rdi, rax ; mov rax, 0 ;
     call [exit]` (the status is in RAX when it reaches the tail, and RDI is the
     argument register that carries it), and it sits in the startup stub, before
     the first function body;
  2. for `def main(): return 42` the value RAX holds at that tail is 42: the
     epilogue of `main` is `mov rax, 42 ; leave ; ret`;
  3. for `def main(): return helper()` with `helper` returning 42, `main` calls
     `helper` as its last step before `leave ; ret`, and `helper` loads 42 — so
     the status is a value computed by a call, not only a literal.

The decode is limited to the exit tail and the epilogues. Whole images are never
compared against a golden blob, so an unrelated codegen change does not move it.

    python3 test_formal_elf_exit_status.py

It needs no Linux toolchain and does not skip. Its last line is `N/N checks passed`.
"""

import sys
import traceback

import formal.build as B
import fire_compiler as F
from formal import elf

# `and rax, 0xff` (REX.W 81 /4 id); `mov rdi, rax` (REX.W 89 /r); `mov rax, 0`
# (AL = 0 vector registers for the variadic `exit`). These are the bytes
# `_emit_call_exit(0, computed=True)` gives.
EXIT_TAIL_PREFIX = bytes.fromhex("4881e0ff000000" "4889c7" "48c7c000000000")
MOV_RAX_IMM32 = b"\x48\xc7\xc0"        # mov rax, imm32
LEAVE_RET = b"\xc9\xc3"                # leave ; ret
CALL_REL32 = b"\xe8"                   # call rel32

LITERAL = "def main():\n    return 42\n"
COMPUTED = ("def helper():\n    return 42\n"
            "\n"
            "def main():\n    return helper()\n")

RESULTS = []


def check(ok, what, detail=''):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f': {detail}' if detail else ''), flush=True)
    return bool(ok)


def emit(src):
    """`(code, info)` for `src` as an ELF image, from the real x86-64 backend.

    Driven through `formal/build.py`'s own `_make_codegen`, the same seam
    `compile_formal` uses for an ELF build, so a second private codegen cannot
    disagree with the one that ships.
    """
    stmts = F.Parser(F.py_tokenize(src)).with_filename("t").parse_module()
    gen = B._make_codegen("x86_64", "elf", 10)
    return gen.compile(stmts, base_addr=elf.DEFAULT_BASE)


def offset(info, addr):
    return addr - info["base_addr"]


def stub_exit_call(info):
    """Absolute address of the `exit` call that sits in the startup stub, or None.

    The stub is everything before the first function body, so an `exit` call
    emitted there is one the startup path reaches; a later `exit` is a trap
    inside a function body (the stack-floor guard) and does not count.
    """
    main_addr = info["labels"]["main"]
    sites = [c["addr"] for c in info["extern_calls"]
             if c["sym"] == "exit" and c["addr"] < main_addr]
    return sites[0] if sites else None


def body_end(code, info, name):
    """Offset in `code` of the `leave ; ret` that ends `name`'s body."""
    start = offset(info, info["labels"][name])
    end = code.find(LEAVE_RET, start)
    return end


def test_stub_exits_with_entry_value(code, info, what):
    """The exit tail exists in the startup stub and carries RAX into RDI."""
    site = stub_exit_call(info)
    if not check(site is not None,
                 f"{what}: the startup stub calls the C library's exit "
                 "(an `exit` call before the first function body)",
                 f"extern_calls={info['extern_calls']!r}"):
        return
    call_off = offset(info, site)
    # `call [rip+disp32]` is `ff 15`; the three instructions before it are the tail.
    tail = code[call_off - len(EXIT_TAIL_PREFIX):call_off]
    check(code[call_off:call_off + 2] == b"\xff\x15",
          f"{what}: the exit tail's call is an indirect call through the GOT "
          "(`ff 15`)", code[call_off:call_off + 2].hex())
    check(tail == EXIT_TAIL_PREFIX,
          f"{what}: the exit tail is `and rax,0xff ; mov rdi,rax ; mov rax,0` "
          "so the entry's RAX becomes exit's RDI",
          f"tail bytes {tail.hex()}, want {EXIT_TAIL_PREFIX.hex()}")


def test_literal_return_reaches_the_tail(code, info):
    """`main` loads 42 into RAX as its last value before `leave ; ret`."""
    end = body_end(code, info, "main")
    ok = end >= 7 and code[end - 7:end] == MOV_RAX_IMM32 + (42).to_bytes(4, "little")
    check(ok, "literal: main's epilogue is `mov rax, 42 ; leave ; ret`, so the "
          "tail receives 42",
          f"bytes before leave/ret {code[max(0, end - 7):end].hex()}")


def test_computed_return_reaches_the_tail(code, info):
    """`main` ends with a call to `helper` before `leave ; ret`, and helper is 42."""
    end = body_end(code, info, "main")
    call_at = end - 5                      # e8 rel32 immediately before leave;ret
    ok = end >= 5 and code[call_at:call_at + 1] == CALL_REL32
    check(ok, "computed: main's last step before leave/ret is a call "
          "(`e8 rel32`), so the tail receives the call's RAX",
          f"bytes {code[max(0, end - 5):end].hex()}")
    if not ok:
        return
    rel = int.from_bytes(code[call_at + 1:call_at + 5], "little", signed=True)
    target = info["base_addr"] + call_at + 5 + rel
    check(target == info["labels"]["helper"],
          "computed: that call lands on helper's entry",
          f"target {target:#x}, helper at {info['labels']['helper']:#x}")
    helper_end = body_end(code, info, "helper")
    check(helper_end >= 7 and code[helper_end - 7:helper_end]
          == MOV_RAX_IMM32 + (42).to_bytes(4, "little"),
          "computed: helper's epilogue is `mov rax, 42 ; leave ; ret`")


def main():
    try:
        code, info = emit(LITERAL)
        test_stub_exits_with_entry_value(code, info, "literal")
        test_literal_return_reaches_the_tail(code, info)

        code, info = emit(COMPUTED)
        test_stub_exits_with_entry_value(code, info, "computed")
        test_computed_return_reaches_the_tail(code, info)
    except Exception:
        check(False, "the x86-64 ELF codegen runs to completion",
              traceback.format_exc().strip().splitlines()[-1])
        traceback.print_exc()

    passed = sum(1 for ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"{passed}/{total} checks passed", flush=True)
    return 0 if passed == total and total else 1


if __name__ == "__main__":
    sys.exit(main())
