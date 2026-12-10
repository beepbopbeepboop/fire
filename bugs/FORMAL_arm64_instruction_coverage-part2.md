# FORMAL arm64: model the unsigned extend options of extended-register ADD/SUB/SUBS (64-bit)

Part 2 of bugs/hard/FORMAL_arm64_instruction_coverage.md (see its SPLIT line).
Part 3 extends the same mechanism to the signed options; land this one first.

## Goal

The extended-register class (bits 28..24 = 01011, bit 21 set) is modelled only
for option=011 (UXTX/LSL), 64-bit. The step table rows at
`formal/arm64_proof_gen.py` around line 5065 (indices 86-88: ADD, SUB, SUBS/CMP
extended) use the mask `0xffe0e000`, which fixes option=011 and nothing else.
This part adds the three unsigned options, UXTB (000), UXTH (001) and UXTW (010),
64-bit only, so `add x0, sp, x1, uxtw #2` stops being refused by
`_unmodelled_instruction` (around line 10780).

Semantics to model: Rm is zero-extended from its low 8, 16 or 32 bits, then
shifted left by imm3. imm3 values above 4 are unallocated for this class; the
model must refuse them with a named message, not compute a value.

## Acceptance

- `add`, `sub` and `subs`/`cmp` with option UXTB, UXTH or UXTW and imm3 in 0..4,
  64-bit, assemble to a word the step table decodes to a new row, and that row's
  right-hand side is the zero-extension of Rm's low bits followed by the shift.
- With Rd = 31 the ADD/SUB forms write `sp` (the SP class), as idx 86/87 already do.
- The same words with imm3 = 5 are refused, and the refusal names the imm3.
- Option 011 (idx 86-88) is unchanged.

## Done when

New test `test_formal_call_proof_gen.py::TestRegister31::test_extend_unsigned_options_are_modelled`
(added by this part). It assembles each word with the host assembler the
`TestRegister31` pins already use, requires each to decode to its new row, requires
the zero-extension text in the right-hand side, and requires the imm3=5 refusal.
Run with:

    python3 -m pytest -q test_formal_call_proof_gen.py -k extend_unsigned

Mechanics: add the new rows at the END of the step table (after index 88) so the
existing positional indices do not move; the decoder's `if (...)` at ~10780 must
then stop refusing option 000/001/010 for sf=1.
