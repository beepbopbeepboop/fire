# FORMAL ELF: the exit-status convention of an ELF image is pinned (host-independent)

Part 1 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2.md (see its SPLIT line).
Prerequisites on master: part2 `704e9d578` and part3 `f240fbe91` of FORMAL_elf_runtime_not_built.

## Goal

The part of the ELF acceptance that a darwin worker CAN prove: when the ELF codegen emits the
entry for a program whose `main` returns a value, the bytes it emits end the process with that
value as the exit status (`exit`/`exit_group` syscall fed from the return register). Today no
test on the pool pins that, so a later change could make the Linux run in part2 exit with the
wrong number while every other check stays green. This part pins the convention with the
codegen driven in-process on any host; it does not execute the image and does not touch the
runtime library, the bind audit or `_runtime_library_for`.

## Acceptance

- For a program `def main(): return <N>` with `N` a small integer literal, the ELF codegen
  (`formal/build.py` ELF branch, reached through the same `_make_codegen(arch, "elf", ...)` seam
  that `compile_formal` uses) produces entry code whose exit path moves the return value into the
  exit-status argument register and issues the Linux exit syscall. The test decodes that sequence
  from the emitted bytes and asserts the immediate equals `N`.
- The same check for a program whose `main` returns the result of a call to an ordinary (non-`mojo_*`)
  formal function, so the convention is pinned for a value that is computed, not only a literal.
- The decode is limited to the exit tail of the entry. The test must not compare whole images
  byte for byte against a golden blob: that would fail on any unrelated codegen change and tells
  nothing about the exit value.
- If the emitted exit path does not carry the return value, the codegen is the defect: fix it in
  `formal/build.py` (or the codegen module it calls) in the same commit, and say in the commit
  message which side was wrong.

## Done when

New test `test_formal_elf_exit_status.py`, run as:

    python3 test_formal_elf_exit_status.py

It exits 0 on darwin and on Linux (no toolchain, no skip, no `memslot` needed: it compiles
two tiny programs in-process and never executes the image). Its last line is `N/N checks passed`.

## Status

- Replanned 2026-12-11 from bugs/hard/FORMAL_elf_runtime_not_built-part4-part2.md. Nothing
  code-changed yet. The exact instruction encoding of the exit tail is for the implementer to read
  from the codegen, not for this doc to guess.
