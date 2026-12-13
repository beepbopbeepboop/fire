# FORMAL ELF arm64: the startup stub returns to the kernel, and the exit path is Darwin's trap

Found 2026-12-11 while fixing the x86-64 half (`test_formal_elf_exit_status.py`, the x86-64
startup stub now calls `exit` on ELF).

## What is wrong

- `formal/arm64_codegen.py` startup stub (`compile`, `emit_startup` branch, lines 1137-1194) ends
  `ldp x29, x30, [sp], #16 ; ret`. On a Linux arm64 ELF the entry is entered like `_start` with no
  caller to return to, so the `ret` jumps to whatever the kernel left in x30 and the process faults
  instead of exiting with `main`'s value. The x86-64 stub had the same defect and is fixed
  (`formal/x86_64_codegen.py`, ELF branch calls `_emit_call_exit`).
- `ARM64Codegen._emit_exit` (line 3628) traps with `movz x16, #1 ; svc #0x80`. `x16 = 1` is Darwin's
  `SYS_exit`; Linux aarch64 exits with `x8 = 93` and `svc #0`. So even a raw exit on ELF is the wrong
  syscall.
- Root cause of both: `ARM64Codegen.__init__` does not receive the target container. `_make_codegen`
  (formal/build.py, arm64 branch ~line 1145) passes `x86_64` `target_fmt=fmt` but not arm64.

## Decision needed

None: the fix is determined. The arm64 backend needs the same `target_fmt` the x86-64 one has.

## Exact next step

1. Add `target_fmt: str = "macho"` to `ARM64Codegen.__init__` and pass `target_fmt=fmt` from
   `formal/build.py::_make_codegen` (arm64 branch), mirroring the x86-64 branch.
2. In the startup stub, when `self._target_fmt == "elf"`: after the `ldp`, emit the extern call
   `self._emit_extern_call("exit")` with x0 still holding the result (the extern call does not touch
   x0), instead of `encode_ret()`. Keep `ret` for Mach-O so its bytes do not change.
3. In `_emit_exit`, when `target_fmt == "elf"`, route through the extern `exit` (flushes stdio too)
   instead of the raw `svc`. Mirror `X86_64Codegen._emit_call_exit`.
4. Test: a copy of `test_formal_elf_exit_status.py` for `arm64`: the stub contains a `bl` to the
   `exit` GOT slot after the frame restore, and `main`'s epilogue leaves the value in x0. Pin the
   decode the same way the x86 test does (`ldp`/`ret` bytes for the Mach-O image unchanged).
5. Quick check: `python3 test_formal_elf_exit_status.py` still passes; add the arm64 cases there.

Stdlib compile (`compile_stdlib.py`, `build_stdlib_dylib.py`) must be gated after the change: the
arm64 stub is in every compiled program's entry.
