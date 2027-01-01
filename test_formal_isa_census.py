#!/usr/bin/env python3
"""No emitted instruction form may lack a model, a fuzz case, or an `as` check.

`tools/formal_isa_census.py` prints the matrix: for every instruction form an
emitter can produce, whether the Lean model gives it semantics, whether the
model-vs-hardware fuzzer runs it against the CPU, and whether a byte-for-byte
differential against the platform assembler exists. This file is the RATCHET on
that matrix, and it is the thing that makes the matrix worth printing: a census
nobody reads drifts, and a census nobody checks is a survey.

**The property, stated so it cannot be satisfied by shrinking the subject:**

    every encoder that `formal/arm64_codegen.py` or `formal/x86_64_codegen.py`
    (or the Mach-O linker's stub) references has all three of LEAN, FUZZ and AS

Three ways a row can be excused, and each is checked rather than trusted:

  * it is not an emitted form at all — the census's own definition, re-derived
    here, so "the census only looked at the forms it liked" fails;
  * it is in `HARNESS_LIMITS`, a permanent answer about the HARNESS (the form
    traps, or jumps to an address the two engines cannot share, or needs a
    register file the harness does not have) — each reason is printed by the
    census, and a stale one (a limit the harness no longer has, or a form
    nothing emits) fails here;
  * it is in `BACKLOG`, a real gap with a bug doc — and the doc must EXIST, and
    the entry must still name a row the census reports as missing. That second
    half is the anti-rot: a gap that gets fixed cannot leave its entry behind,
    because an entry that exempts nothing is an exemption for whatever comes
    next.

So the matrix cannot be made to pass by deleting rows, and it cannot be made to
pass by adding rows to an exemption list without naming a doc that says what the
gap is.

Verified non-vacuous, all three ways, by driving the tables in a scratch
interpreter rather than by editing them in the tree: dropping
`encode_smulh_xd_xn_xm` from `BACKLOG` fails the first test with
`[('encode_smulh_xd_xn_xm', ['lean'])]`; adding an entry for a row that is not
missing anything fails the anti-rot test; pointing an entry at a path under
`bugs/` that is not in the tree fails the doc test. A check that cannot fail is a comment.

Run: python3 test_formal_isa_census.py [-v]
"""
import argparse
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import formal_isa_census as C                              # noqa: E402

ARCHES = ("arm64", "x86_64")

#: Both backends, read once. `C.census` is a static read of the repository (an
#: AST walk of the emitters, the harnesses and the encoder tests, and the
#: generator's own step table cross-checked against `lib/ProofLib.lean`), so
#: this file needs neither `as`, nor a compiler, nor Lean.
_ROWS = {arch: C.census(arch) for arch in ARCHES}


class TestEmittedFormCoverage(unittest.TestCase):
    """The property, one backend at a time."""

    def test_every_emitted_form_has_a_model_a_fuzz_case_and_an_as_check(self):
        for arch in ARCHES:
            gaps = [r for r in _ROWS[arch] if r.missing() and not r.excluded]
            self.assertEqual(
                [], [(r.encoder, r.missing()) for r in gaps],
                "these emitted %s forms have no %s, and no entry in "
                "`formal_isa_census.HARNESS_LIMITS` or `.BACKLOG` explains why. "
                "Each one is either a gap in the model, a form the fuzzer "
                "never runs, or an encoder nothing has ever compared against "
                "`as`:\n  %s"
                % (arch, "/".join(("LEAN", "FUZZ", "AS")), gaps))

    def test_encode_syscall_is_a_harness_limit_not_an_unexplained_gap(self):
        """The x86_64 ELF startup stub emits `syscall` (exit_group) and that
        is the only emitter: the instruction transfers control to the kernel
        and does not return to the user-space stream the harness executes, so
        it cannot be fuzzed as a user-space step and the model has no syscall
        arm. The row must carry an explicit HARNESS_LIMITS reason, not sit as
        an unexplained LEAN gap (the 2026-12-12 red)."""
        rows = {r.encoder: r for r in _ROWS["x86_64"]}
        self.assertIn("encode_syscall", rows,
                      "encode_syscall is no longer emitted: this pin has lost "
                      "its subject")
        row = rows["encode_syscall"]
        reason, kind = row.exclusion
        self.assertEqual(kind, "harness", row)
        self.assertIn("ELF startup stub", reason)
        self.assertNotIn("encode_syscall", C.BACKLOG)

    def test_the_census_is_about_emitted_forms_and_not_the_encoder_table(self):
        """Every row is emitted, and there are enough of them to be a census.

        The first half is the definition (`bugs/FORMAL_arm64_instruction_
        coverage.md`'s 2026-10-03 method change: an encoder no lowering calls
        is not an instruction any image can contain). The second is a
        DIRECTION check rather than a count, for the reason the arm64 survey
        keeps re-learning: a number here goes stale the moment an encoder lands,
        and the ordinary order of work in this tree is encoder first.
        """
        for arch in ARCHES:
            rows = _ROWS[arch]
            self.assertTrue(rows, "no emitted %s forms at all: the emitters "
                                 "reference nothing, or the census's emitter "
                                 "roots are wrong" % arch)
            for row in rows:
                self.assertTrue(row.emitted_in,
                                "%s is a row but nothing emits it" % row.encoder)
            table = set(C.encoder_names(arch))
            unwired = table - {r.encoder for r in rows}
            self.assertTrue(
                unwired,
                "every encoder in formal/%s.py reads as emitted, so the census "
                "has stopped distinguishing the TABLE from the CALLERS — which "
                "is the mistake the arm64 instruction-coverage survey "
                "records as overstating coverage by 120,647 real instructions"
                % arch)

    def test_every_row_has_a_canonical_word(self):
        """The census could ask LEAN only because it can CALL each encoder.

        A row whose canonical sample raises prints `sample?` and its LEAN
        column reads `no`, which is indistinguishable in the tally from a form
        the model has no arm for. That is a false reading of the model's
        coverage, so it fails here instead.
        """
        for arch in ARCHES:
            broken = [(r.encoder, r.sample_error) for r in _ROWS[arch]
                      if r.sample_error]
            self.assertEqual([], broken,
                             "these emitted %s encoders have no canonical "
                             "sample: %s" % (arch, broken))


class TestTheScalarDoubleFpClass(unittest.TestCase):
    """The ten scalar-double forms are in the fuzz pool, not just in a model.

    Its bug doc (deleted with the fix, 2026-11-17) was the census reading
    `no` in the FUZZ column for all ten:
    the class had a Lean arm (aca4f2bbf) and an `as` check, but the fuzz
    harness had no V register file, so no case ever ran one of the forms
    against the CPU. The fix is the harness itself — `tools/formal_model_
    fuzz.py` installs and dumps D0-D7 and its `fp` mix draws the ten forms —
    and this is the pin that keeps the coverage rather than letting a future
    pool change quietly stop drawing the class.
    """

    SCALAR_DOUBLE = (
        "encode_fadd_dd_dn_dm", "encode_fsub_dd_dn_dm", "encode_fmul_dd_dn_dm",
        "encode_fdiv_dd_dn_dm", "encode_fneg_dd_dn", "encode_fcmp_dn_dm",
        "encode_fmov_gpr_to_v", "encode_fmov_v_to_gpr", "encode_scvtf_dn_xn",
        "encode_fcvtzs_xn_dn",
    )

    def test_every_scalar_double_form_has_all_three_columns(self):
        rows = {r.encoder: r for r in _ROWS["arm64"]}
        gaps = [(e, rows[e].missing()) for e in self.SCALAR_DOUBLE
                if e in rows and rows[e].missing()]
        self.assertEqual(
            [], gaps,
            "these scalar-double FP forms are missing a column again: %s — "
            "the FUZZ gap the bug doc filed was that every one of them said "
            "`no` in the pool" % gaps)
        gone = [e for e in self.SCALAR_DOUBLE if e not in rows]
        self.assertEqual(
            [], gone,
            "these scalar-double encoders are no longer emitted by the "
            "backend, so this pin no longer has a subject: %s" % gone)

    def test_the_fp_mix_draws_every_scalar_double_form(self):
        """The pool does not just NAME the ten encoders; it runs them.

        The census's FUZZ column is an AST read of the fuzzer's pool, so a
        name in a comment or a dead generator would still read `yes`. This
        builds cases from the `fp` mix and requires every mnemonic the class
        emits to actually come out of a draw, both directions of `fmov`
        included — the regression shape the bug doc describes is a form that
        is named but never generated.
        """
        import formal_model_fuzz as F
        cases = F.build_cases("fp", 500, "pool-coverage", length=3)
        texts = [t for c in cases for t in c.texts]
        got = {t.split()[0] for t in texts}
        want = {"fadd", "fsub", "fmul", "fdiv", "fneg", "fcmp", "fmov",
                "scvtf", "fcvtzs"}
        self.assertTrue(want <= got,
                        "the `fp` mix never drew %s" % sorted(want - got))
        self.assertTrue(any(re.match(r"^fmov d\d+, x\d+$", t) for t in texts),
                        "the `fp` mix never drew the GPR->V `fmov`")
        self.assertTrue(any(re.match(r"^fmov x\d+, d\d+$", t) for t in texts),
                        "the `fp` mix never drew the V->GPR `fmov`")


class TestTheInstrument(unittest.TestCase):
    """The columns whose input is a fact about the emitter, not a text match.

    Each of these pins a place where the census could read the repository's
    PROSE as a fact about the code, which is worse than a wrong count: it makes
    a form nothing emits look like a row with three missing columns.
    """

    def test_a_docstring_mention_is_not_a_call_site(self):
        """EMITTED is a call site, not a spelling.

        `encode_cmov_r64_r64` is named exactly once, in
        `formal/x86_64_codegen.py`'s prose explaining why this emitter does NOT
        use it (`lib/X86.lean` has no `cmov` arm, so the clamp is two
        branches). A regex over the file's TEXT counted that sentence as
        emission, so the census carried a row for an instruction no image can
        contain, reported `NO NO NO`, and named an unexplained gap that was
        really a mention. The column now reads AST `Name`/`Attribute` nodes, the
        same rule the FUZZ and AS columns already use.
        """
        names = C.encoder_names("x86_64")
        self.assertIn("encode_cmov_r64_r64", names,
                      "encode_cmov_r64_r64 is no longer even in the encoder "
                      "table, so this pin no longer has a subject")
        self.assertEqual(
            [], C.call_sites("x86_64").get("encode_cmov_r64_r64"),
            "encode_cmov_r64_r64 reads as EMITTED, but it is named only in a "
            "docstring in formal/x86_64_codegen.py; a sentence about an "
            "instruction is not a call site")

    def test_no_x86_64_form_is_left_on_the_backlog(self):
        """The x86-64 backlog is empty: every form is covered or a limit.

        The last three rows were the call-through-a-register (now a
        `HARNESS_LIMITS` entry: the target is outside the harness's one
        `MAP_FIXED` region) and the byte-wise `and`/`or` (removed: the
        REX-prefix omission that kept them red was this tree's own encoder bug,
        fixed by `_byte_rex_required`). This is the anti-rot direction of
        `test_every_backlog_entry_still_describes_a_gap`: it stops a NEW x86-64
        row from landing on the backlog as a way to make the coverage test
        pass.
        """
        x86 = {r.encoder for r in _ROWS["x86_64"]}
        still = sorted(x86 & set(C.BACKLOG))
        self.assertEqual([], still,
                         "these x86-64 forms are still on the BACKLOG: %s"
                         % still)


class TestTheExColumnIsKeyedByShape(unittest.TestCase):
    """The EX column's key is (mnemonic, operand shape), not the mnemonic.

    The instrument defect the key existed to close: the two `imul` spellings
    (`6B /r ib`, three operands with an immediate, and `0F AF`, two
    operands) disassemble to the SAME mnemonic, so a mnemonic-only key
    credited an image that contained only the two-operand form to the
    three-operand encoder, and the census claimed a corpus the images did
    not contain. `bugs/FORMAL_isa_census_examples_column_matches_by_
    mnemonic.md` and its two siblings are the filings of this one defect.
    """

    def test_two_spellings_of_one_mnemonic_are_not_interchangeable(self):
        """An image containing only one spelling is credited to one encoder.

        The measured case: eight images held `imulq %rax, %r11` only and
        were credited to `encode_imul_r64_r64_imm`, whose form is the
        immediate spelling. A register is part of the key as its CLASS, not
        its number or name — `%rax` and `%r11` are the same shape, `%eax`
        is not.
        """
        table = {"enc_imm": ("imulq", "$0x7, %r, %r"),
                 "enc_reg": ("imulq", "%r, %r")}
        image = {("imulq", "%r, %r")}
        self.assertEqual(
            [e for _k, e in C._match_forms(image, table)],
            ["enc_reg"],
            "the immediate spelling is credited for an image that contains "
            "only the two-operand imul, so the EX key is back to the "
            "mnemonic alone")

    def test_a_shared_shape_reads_ambiguous_rather_than_one_of_the_two(self):
        """Two encoders whose words disassemble to the same (mnemonic, shape)
        cannot be told apart by any image: the cell says the form is there
        and the attribution is the column's, not the image's."""
        table = {"enc_a": ("addq", "%r, %r"),
                 "enc_b": ("addq", "%r, %r")}
        self.assertEqual(C._shape_collisions(table),
                         {"enc_a", "enc_b"},
                         "a shape shared by two encoders does not read "
                         "ambiguous, so one of the pair is credited on a "
                         "tie the disassembly cannot break")
        self.assertEqual(C._shape_collisions(
            {"enc_a": ("addq", "%r, %r"), "enc_b": ("addq", "$0x1, %r, %r")}),
            set(),
            "different shapes are not a collision: the column separates "
            "them and may credit one or the other")

    def test_the_shape_erases_register_numbers_and_keeps_immediates(self):
        """The half that makes the key a FORM rather than a WORD.

        `addsd %xmm1, %xmm0` and `addsd %xmm2, %xmm1` are one form (same
        shape); a standard register and an extended one are one form too,
        so `imulq %rax, %r11` and `imulq %r12, %r13` share a shape and
        `imull $1, %eax, %eax` does not; an immediate IS the form, so
        `add x0, x1, #0` is not `add x0, x1, #8`, and the `sh` field
        (`lsl #12`) is the form too.
        """
        self.assertEqual(C._operand_shape("addsd %xmm1, %xmm0"),
                         C._operand_shape("addsd %xmm2, %xmm1"))
        self.assertEqual(C._operand_shape("imulq $0x7, %rbx, %rax"),
                         C._operand_shape("imulq $0x7, %r12, %r13"))
        self.assertEqual(C._operand_shape("imulq %rax, %r11"),
                         C._operand_shape("imulq %r12, %r13"))
        self.assertNotEqual(C._operand_shape("imulq $0x7, %rbx, %rax"),
                            C._operand_shape("imulq %rax, %r11"))
        self.assertNotEqual(C._operand_shape("%eax"), C._operand_shape("%rax"),
                            "a 32-bit and a 64-bit register read as one "
                            "class: the shape merges two forms")
        self.assertEqual(C._operand_shape("%fs:0x28"), "%f:0x28",
                         "the arm64 reader reached into an x86 immediate: "
                         "the lookbehind that keeps `0x28` out of the "
                         "register match is gone")
        self.assertEqual(C._operand_shape("add x0, x1, #0"),
                         C._operand_shape("add x30, x5, #0"))
        self.assertNotEqual(C._operand_shape("add x0, x1, #0"),
                            C._operand_shape("add x0, x1, #8"))
        self.assertEqual(C._operand_shape("add x0, x1, #0x20, lsl #12"),
                         C._operand_shape("add x30, x5, #0x20, lsl #12"))
        self.assertNotEqual(C._operand_shape("sub x0, x1, #32, lsl #12"),
                            C._operand_shape("sub x0, x1, #32, lsl #0"))


class TestExemptions(unittest.TestCase):
    """Every exemption is honest, and an exemption cannot outlive its reason."""

    def test_every_harness_limit_is_still_a_limit_of_this_harness(self):
        """A `HARNESS_LIMITS` entry must name a row that is EMITTED.

        Not "must still be missing a column" — a limit is about the harness, so
        it stays correct when the model grows an arm. What it must not do is
        exempt a form nothing emits, which is how an exemption becomes a
        permanent hole for whatever lands next.
        """
        emitted = {r.encoder for arch in ARCHES for r in _ROWS[arch]}
        stale = sorted(n for n in C.HARNESS_LIMITS if n not in emitted)
        self.assertEqual([], stale,
                         "these HARNESS_LIMITS entries name an encoder no "
                         "emitter references any more, so they exempt nothing: "
                         "%s" % stale)

    def test_every_backlog_entry_has_a_doc_that_exists(self):
        missing = []
        for name, (doc, _why) in sorted(C.BACKLOG.items()):
            if not os.path.exists(os.path.join(ROOT, doc)):
                missing.append((name, doc))
        self.assertEqual([], missing,
                         "these BACKLOG entries name a bug doc that is not in "
                         "the tree. A gap with no document is a gap nobody "
                         "works through, and the alternative — dropping the "
                         "entry — puts the row straight back in the failing "
                         "list above: %s" % missing)

    def test_every_backlog_entry_still_describes_a_gap(self):
        """The anti-rot half: an exemption must exempt SOMETHING.

        A `BACKLOG` entry whose row now has all three columns is a fixed gap
        that never gave its entry back, which is exactly the "stale marker"
        failure `tools/suite.py`'s `expect=` anti-rot exists to catch — here it
        would exempt the NEXT gap that lands on the same encoder.
        """
        by_encoder = {r.encoder: r for arch in ARCHES for r in _ROWS[arch]}
        stale = []
        for name, (doc, _why) in sorted(C.BACKLOG.items()):
            row = by_encoder.get(name)
            if row is None or not row.missing():
                stale.append(name)
        self.assertEqual([], stale,
                         "these BACKLOG entries name a row that is no longer "
                         "missing anything (or no longer emitted at all), so "
                         "they are a fixed gap that kept its exemption: %s"
                         % stale)

    def test_the_x86_64_backend_has_no_backlog_entry(self):
        """x86-64 carries the same ratchet, and this is what closed it.

        The x86-64 half of the census used to have a `BACKLOG` entry for every
        form the model could not step. Each one was closed at its own root: the
        nine SSE2 scalar binary64 forms, the three-operand `imul`, the byte-wise
        `and`/`or`, and the runnable rows the pool did not draw. The last one,
        `encode_call_r64`, was never a gap in this backend at all — `FF /2` with
        mod=11 calls a REGISTER's contents, which the fuzz harness can install no
        target for — so it is a `HARNESS_LIMITS` entry and x86-64 has no `BACKLOG`
        row left. Both halves are asserted here, because the reclassification
        and the emptying are the same claim seen from two sides.
        """
        x86_forms = {r.encoder for r in _ROWS["x86_64"]}
        backlog = sorted(name for name in C.BACKLOG if name in x86_forms)
        self.assertEqual(
            [], backlog,
            "these `BACKLOG` entries name an x86-64 form, so the x86-64 half of "
            "the census is carrying a gap again — either it is a real one that "
            "needs a doc, or it is a property of the harness and belongs in "
            "`HARNESS_LIMITS`: %s" % backlog)
        self.assertIn(
            "encode_call_r64", C.HARNESS_LIMITS,
            "`encode_call_r64` is not in `HARNESS_LIMITS`, so the fuzz column "
            "it cannot have is unexplained on x86-64 again")

    def test_the_arm64_backend_has_no_unexplained_gap_at_all(self):
        """arm64 is the backend this census was built for, so it is held to the
        whole property with no slack: every one of its exemptions is a named
        harness limit or a named bug doc, and the list above is empty. x86-64
        carries the same ratchet with its backlog attached; this is what stops
        that backlog from being where new gaps go by default.
        """
        rows = _ROWS["arm64"]
        self.assertGreater(len(rows), 50,
                           "the arm64 census has collapsed to %d rows, so it "
                           "is no longer measuring the emitter" % len(rows))
        self.assertEqual(
            [], [r.encoder for r in rows if r.missing() and not r.excluded])

    def test_the_x86_64_backend_has_no_backlog_row_left(self):
        """The x86-64 backlog is CLOSED, and no row may rejoin it by default.

        `work/formal201-docs` removed the last three x86-64 `BACKLOG` entries on
        2026-10-08, each for a measured reason: `encode_and_r8_r8` and
        `encode_or_r8_r8` read `yes yes yes` once `_byte_rex_required` fixed the
        byte-wise ALU encodings' missing REX prefix, and `encode_call_r64`'s
        remaining FUZZ gap is a property of the HARNESS (it jumps to a register's
        CONTENTS, outside the one `MAP_FIXED` region the fuzzer installs), so it
        is a `HARNESS_LIMITS` entry and not work nobody has done.

        The pin is in both directions: no x86-64 row may be exempted by a
        `BACKLOG` entry (that is where a new gap would go by default, and the doc
        it would have to name is no longer the home for this), and the one entry
        that moved must still be a harness limit — otherwise the row falls
        straight back into the unexplained-gap list above.
        """
        x86_backlog = sorted(n for n in C.BACKLOG
                             if n in {r.encoder for r in _ROWS["x86_64"]})
        self.assertEqual(
            [], x86_backlog,
            "the x86-64 backend has a BACKLOG entry again: %s. The x86-64 "
            "backlog was closed 2026-10-08; a real harness limit belongs in "
            "HARNESS_LIMITS with its own reason, and a real gap needs a doc "
            "that says what the work is" % x86_backlog)
        self.assertIn(
            "encode_call_r64", C.HARNESS_LIMITS,
            "encode_call_r64's FUZZ gap is a property of the harness (it jumps "
            "to a register's contents, which no case value can install), not "
            "work; without its HARNESS_LIMITS entry the row falls back into the "
            "unexplained-gap list")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    result = unittest.main(argv=[__file__, "-v"] if args.verbose else [__file__],
                           exit=False).result
    # `wasSuccessful() and 0 or 1` is 1 either way (`0` is falsy, so the `or`
    # always wins): the script printed OK and exited 1, so a shell — or
    # `tools/memslot.py`, which reports the child's exit — read a passing census
    # as a failure. Every other `test_formal_*.py` uses the conditional below.
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())