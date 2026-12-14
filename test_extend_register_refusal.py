#!/usr/bin/env python3
"""Regression test: extended-register refusal names the option the word carries.

This pins the part-2 fix for the extended-register refusal naming bug:
`_unmodelled_instruction`'s extended-register arm decodes sf, option and imm3
from the refused word and appends them, by architectural name, to the refusal
reason.

**Which words are refused is stated here as a fact about A64, not as a list of
the forms this tree has not modelled yet.** Every (sf, option) pair is allocated
for imm3 0..4, so those words must decode; the model additionally carries UXTX
(option=011) at any imm3 (rows 86-88 / 95-97, the SP encoding's own rows), so
the words left for the refusal here are the other seven options at imm3 5..7 —
the unallocated encoding clang will not assemble. Two earlier versions of this
pin instead listed the forms still unmodelled ("the 64-bit forms are modelled,
the 32-bit ones are refused"), and each went stale the moment the model grew:
the rows for the 64-bit options retired the first, rows 95-103 retired the
second. The refusal's own contract — a refused word is named by its own sf,
option and imm3, and by the operation it encodes — did not change either time,
and is what this file pins.

The exhaustive (sf, option, op, imm3) census lives in
`test_formal_call_proof_gen.py` (`test_extend_census_names_every_refused_option`);
this file is the named, cheap pin for the message itself, plus the
assembler-measured spellings the class is entered from.
"""

import unittest

from test_formal_call_proof_gen import _assembler_word

OPTION_NAMES = ("UXTB", "UXTH", "UXTW", "UXTX",
                "SXTB", "SXTH", "SXTW", "SXTX")

# The three operation encodings of the extended-register class the step table
# models; each base carries op (bit 30) and S (bit 29) for its name. The ADDS
# extended / CMN encoding is not a modelled row and is not pinned here.
OPS = (("ADD extended", 0x0b200000),
       ("SUB extended", 0x4b200000),
       ("SUBS/CMP extended", 0x6b200000))


def _extended_word(base, sf, option, imm3, rn=1):
    """The extended-register word for `base`'s operation and the given fields."""
    return base | (sf << 31) | (option << 13) | (imm3 << 10) | (rn << 5)


def _extended_decode(sf, option, imm3):
    """The word's own fields, by architectural name, as the refusal spells them."""
    width = "64-bit" if sf else "32-bit"
    return f"{width}, option={option:03b} ({OPTION_NAMES[option]}), imm3={imm3}"


class TestExtendRefusalNamesTheOptionPin(unittest.TestCase):
    """The extended-register refusal names the option the word carries.

    Every word the class allocates at imm3 0..4 is modelled (and so never
    reaches the refusal); the unallocated imm3 5..7 words of a non-UXTX option
    are refused with their own sf, option and imm3 decoded into the reason.
    """

    def test_allocated_forms_decode_at_both_widths(self):
        """imm3 0..4 is allocated for every (sf, option) pair."""
        import formal.arm64_proof_gen as G
        for sf in (0, 1):
            for option in range(8):
                for imm3 in range(5):
                    for op_name, base in OPS:
                        with self.subTest(sf=sf, option=option, imm3=imm3,
                                          op=op_name):
                            word = _extended_word(base, sf, option, imm3)
                            self.assertIsNotNone(
                                G._step_branch_index(word),
                                f"0x{word:08x} is an allocated "
                                f"{_extended_decode(sf, option, imm3)} "
                                f"{op_name} word and no step-table row "
                                f"claims it")
                            self.assertEqual(
                                G._unmodelled_instruction(word), (None, ""),
                                f"0x{word:08x} is modelled but the refusal "
                                f"still fires for it")

    def test_unallocated_imm3_is_refused_by_name(self):
        import formal.arm64_proof_gen as G
        for sf in (0, 1):
            for option in range(8):
                if option == 0x3:      # UXTX: the model carries its imm3 unguarded
                    continue
                for imm3 in (5, 6, 7):
                    for op_name, base in OPS:
                        with self.subTest(sf=sf, option=option, imm3=imm3,
                                          op=op_name):
                            word = _extended_word(base, sf, option, imm3)
                            self.assertIsNone(
                                G._step_branch_index(word),
                                f"0x{word:08x} carries an unallocated "
                                f"{_extended_decode(sf, option, imm3)} and "
                                f"must reach the refusal")
                            name, why = G._unmodelled_instruction(word)
                            self.assertEqual(name, op_name)
                            self.assertIn(
                                _extended_decode(sf, option, imm3), why,
                                f"0x{word:08x} is refused as {name!r}, but "
                                f"the message does not name the word's own "
                                f"width, option and imm3: {why[-120:]!r}")

    def test_measured_spellings_and_their_imm3_5_twins(self):
        """Words clang emits decode; raising their imm3 to 5 refuses by name.

        The refusal position is a hex word from an image the emitter grew a
        new encoder for, so the pin starts from real assembler words rather
        than hand-built ones; imm3 > 4 cannot be assembled (clang refuses
        `#5`), so the twin is the measured word with only imm3 rewritten.
        """
        import formal.arm64_proof_gen as G
        cases = (
            ("add x0, x1, x2, sxtx #4", 92, "ADD extended"),
            ("add w0, w1, w2, sxtw", 101, "ADD extended"),
            ("sub w0, w1, w2, sxtw #2", 102, "SUB extended"),
            ("cmp w1, w2, sxtx", 103, "SUBS/CMP extended"),
        )
        for form, want_row, want_name in cases:
            with self.subTest(form=form):
                word = _assembler_word(form)
                self.assertIsNotNone(word, f"clang refuses `{form}`")
                self.assertEqual(
                    G._step_branch_index(word), want_row,
                    f"`{form}` assembles to 0x{word:08x}; the extended-"
                    f"register step table must claim it as row {want_row}")
                sf = (word >> 31) & 0x1
                option = (word >> 13) & 0x7
                unallocated = (word & ~(0x7 << 10)) | (5 << 10)
                with self.subTest(form=form, imm3=5):
                    self.assertIsNone(G._step_branch_index(unallocated))
                    name, why = G._unmodelled_instruction(unallocated)
                    self.assertEqual(name, want_name)
                    self.assertIn(_extended_decode(sf, option, 5), why)


if __name__ == "__main__":
    unittest.main()
