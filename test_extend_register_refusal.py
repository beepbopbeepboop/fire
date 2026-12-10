#!/usr/bin/env python3
"""Regression test: extended-register refusal names the option the word carries.

This pins the part-2 fix for the extended-register refusal naming bug:
`_unmodelled_instruction`'s extended-register arm decodes sf, option and imm3
from the refused word and appends them, by architectural name, to the refusal
reason.
"""

import unittest

from test_formal_call_proof_gen import _assembler_word


class TestExtendRefusalNamesTheOptionPin(unittest.TestCase):
    """The extended-register refusal names the option the word carries.

    The 64-bit extended forms with imm3 0..4 are modelled (rows 86-94, every
    option), so they are no longer refused. What is still refused is the
    32-bit (sf=0) form and imm3 > 4, which is unallocated; the refusal names
    the word's own sf, option and imm3.
    """

    def test_names_the_option_and_imm3(self):
        import formal.arm64_proof_gen as G
        cases = [
            ("add w0, w1, w2, sxtw", "ADD extended",
             "32-bit, option=110 (SXTW), imm3=0"),
            ("sub w0, w1, w2, sxtx", "SUB extended",
             "32-bit, option=111 (SXTX), imm3=0"),
            ("cmp w1, w2, sxtx", "SUBS/CMP extended",
             "32-bit, option=111 (SXTX), imm3=0"),
            ("add w0, w1, w2, uxtx", "ADD extended",
             "32-bit, option=011 (UXTX), imm3=0"),
        ]
        for form, want_name, want_decode in cases:
            with self.subTest(form=form):
                word = _assembler_word(form)
                self.assertIsNotNone(word, f"clang refuses `{form}`")
                self.assertIsNone(G._step_branch_index(word),
                                  f"`{form}` should be unmodelled")
                name, why = G._unmodelled_instruction(word)
                self.assertEqual(name, want_name)
                self.assertIn(want_decode, why)

    def test_imm3_above_4_is_refused_by_name(self):
        """`add x0, x1, x2, sxtx #5`: clang refuses the shift, so the word is
        hand-encoded (the #4 word from clang, 0x8b22f020, plus 1 << 10)."""
        import formal.arm64_proof_gen as G
        word = 0x8b22f420
        self.assertIsNone(G._step_branch_index(word))
        name, why = G._unmodelled_instruction(word)
        self.assertEqual(name, "ADD extended")
        self.assertIn("64-bit, option=111 (SXTX), imm3=5", why)

    def test_signed_extend_rows_claim_the_modelled_forms(self):
        import formal.arm64_proof_gen as G
        cases = [
            ("add x0, x1, x2, sxtx #4", 92),
            ("sub x0, x1, x2, sxtx #4", 93),
            ("cmp x1, x2, sxtx", 94),
        ]
        for form, row in cases:
            with self.subTest(form=form):
                word = _assembler_word(form)
                self.assertIsNotNone(word, f"clang refuses `{form}`")
                self.assertEqual(G._step_branch_index(word), row)

if __name__ == "__main__":
    unittest.main()