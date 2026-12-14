# FORMAL ELF: pin the computed `scale` body's call ABI and arithmetic on darwin (x86_64 ELF image)

Part 1 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3.md (see its SPLIT line).
Replans the wrong-exit localization step (2)/(3) of that doc into a host-independent pin, so a defect in the
`scale` call site or arithmetic is caught on darwin before anyone needs a Linux x86_64 runner.

## Goal

The computed case `def scale(s): return mojo_strlen(s) * 2 + 1` must lower, on x86_64 ELF, to: the string
argument in RDI at the call, one call to `mojo_strlen` through its GOT slot (not a direct or literal call),
then the `* 2 + 1` arithmetic applied to RAX, then `ret` with the result in RAX. Pin that decode so a wrong
argument register, a call that bypasses the GOT, or a dropped or reordered arithmetic step fails on darwin.

## Acceptance

- A new test in `test_formal_elf_exit_status.py` (for example `test_x86_scale_call_abi`) builds the x86_64 ELF
  image of the `scale` program through the existing `_make_codegen` seam (`formal/build.py::_make_codegen`),
  with `mojo_strlen` declared as an external symbol, and decodes `scale`'s body with `formal/x86_64_decode.py`.
- The test asserts, in this order inside `scale`'s body:
  (a) RDI is loaded with the address of the argument (`lea`/`mov`) before the call;
  (b) the call is `call_rm64` through a RIP-relative memory operand, and that operand resolves to the GOT slot
      `formal/elf.py::compute_got_addrs` assigns to `mojo_strlen`;
  (c) after the call, RAX is multiplied by 2 and then 1 is added, in that order (`imul`/`shl`/`lea` then `add`,
      whichever the codegen emits, with the constants 2 and 1 present);
  (d) the body ends in `ret` and no `ret` precedes the arithmetic.
- If the seam refuses an unresolved extern on darwin, the first step is to let it accept a declared extern (in
  `formal/build.py`), not to link a runtime library. Any decoder form the body needs and lacks is added to
  `formal/x86_64_decode.py`, with its own decode pin.
- The expected values are not touched. No oracle, no `CASES` shape change, no special-case of the string.
- If the pin is green on arrival, the locus is ruled out for the wrong-exit defect: the landing deletes this
  doc with the test and invents no fix. If a check fails, that failing check names the wrong-exit locus and the
  fix goes in the implicated codegen in the same commit, with the pin covering it.

## Done when

`test_formal_elf_exit_status.py` exits 0 on darwin, and its output includes the new `scale` call-ABI check
as a passing check (not a SKIP):

    python3 tools/memslot.py --gb 8 --label formal-elf-scale -- python3 test_formal_elf_exit_status.py

This is a host-independent pin. It does not replace the Linux x86_64 Done-when of the original doc: the
execution half still needs a Linux x86_64 runner, which is the controller's routing, not this part's.
