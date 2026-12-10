# FORMAL arm64: model the signed extend options of extended-register ADD/SUB/SUBS (64-bit)

Part 3 of bugs/hard/FORMAL_arm64_instruction_coverage.md (see its SPLIT line).
Depends on part 2: it reuses the rows and decoder change part 2 adds. Do not
start it before part 2 lands.

## Goal

After part 2, the extended-register class is modelled for option 000/001/010/011.
The signed options remain refused: SXTB (100), SXTH (101), SXTW (110) and
SXTX (111), 64-bit. This part models them with the same row mechanism.

Semantics to model: Rm is sign-extended from its low 8, 16 or 32 bits (SXTX is
the full 64-bit value), then shifted left by imm3. imm3 above 4 is unallocated
and must be refused with a named message, as in part 2.

## Acceptance

- `add`, `sub` and `subs`/`cmp` with option SXTB, SXTH, SXTW or SXTX and imm3 in
  0..4, 64-bit, assemble to words that decode to new rows, and each row's
  right-hand side is the sign-extension of Rm's low bits followed by the shift.
- The SP-class behaviour for Rd = 31 matches part 2.
- imm3 = 5 is refused with a named message.
- Options 000-011 are unchanged.

## Done when

New test `test_formal_call_proof_gen.py::TestRegister31::test_extend_signed_options_are_modelled`
(added by this part). It assembles each word with the host assembler, requires each
to decode to its new row, requires the sign-extension text in the right-hand side,
and requires the imm3=5 refusal. Run with:

    python3 -m pytest -q test_formal_call_proof_gen.py -k extend_signed

Add the new rows at the end of the step table, after the rows part 2 added.
