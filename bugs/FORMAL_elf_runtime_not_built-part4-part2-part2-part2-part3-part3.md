# FORMAL ELF: pin the return-value flow from `scale` to the exit_group status on darwin (x86_64 ELF image)

Part 3 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3.md (see its SPLIT line).
Replans the exit-tail localization step (1) of that doc, extended from the literal and helper shapes to the
computed case that routes its value through an ordinary function. Depends on
FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3-part1 for the shared image builder.

## Goal

For the computed image, the value `main` returns is `scale`'s result (`mojo_strlen(s) * 2 + 1`), and that value
must reach the `exit_group` status argument unchanged: `scale`'s RAX becomes `main`'s return register, `main`
parks it in RBX across the stdio flush (RBX is callee-saved, so the flush cannot clobber it), and the startup stub
moves it into the status register before the `exit_group` syscall. Pin that dataflow on darwin, so a return
register that is clobbered between the call and the syscall fails before the Linux run.

## Acceptance

- A new test in `test_formal_elf_exit_status.py` (for example `test_x86_computed_scale_return_chain`) uses the
  shared image builder from part1 to build the computed `scale` image through `formal/build.py::_make_codegen`
  (with `mojo_strlen` declared external, as part1 does), and decodes `main`, `scale` and the startup stub tail
  with `formal/x86_64_decode.py`.
- The test asserts the chain, by instruction order, not by immediates alone:
  (a) `main` calls `scale` (a `call_rel32` to `scale`'s label);
  (b) after that call and before the stub's flush call, the value in RAX is moved to RBX (`mov_r64_rm64` or
      equivalent), and no instruction between the move and the flush call writes RBX;
  (c) after the flush call, RBX is moved to the status argument register used by the exit tail (EDI), and no
      instruction between that move and the `exit_group` syscall writes EDI;
  (d) the `exit_group` tail (`mov` of 231 into RAX, then `syscall`, no `ret`) is the tail
      `test_formal_elf_exit_status.py` already pins for the literal case.
- Expected values are not touched. No oracle or `CASES` change. No special-casing of the input string.
- If a link in the chain is broken, that link is the wrong-exit defect: the fix goes in the implicated codegen
  (`formal/x86_64_codegen.py` or the stub emitter in `formal/elf.py`) in the same commit, with this pin
  covering it. If the chain is green on arrival, the locus is ruled out: the landing deletes this doc with the
  test and invents no fix.

## Done when

`test_formal_elf_exit_status.py` exits 0 on darwin with the new computed-scale return-chain check among the
passing checks:

    python3 tools/memslot.py --gb 8 --label formal-elf-scale-ret -- python3 test_formal_elf_exit_status.py

This is a host-independent pin. The Linux x86_64 Done-when of the original doc (the actual exit value of the
linked image) is not replaced by it, and is the controller's routing to a Linux x86_64 runner.
