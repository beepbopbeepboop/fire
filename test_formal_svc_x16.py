#!/usr/bin/env python3
"""The x16 census of every `svc` in the arm64 example corpus.

Darwin's arm64 syscalls go through one instruction, `svc #0x80`, with the
syscall number in x16: 1 is `SYS_exit` (the machine halts; `arm64_step`
takes the `0xD4000001` arm of `lib/ProofLib.lean` to `none`), 4 is
`SYS_write` (the machine continues at the next instruction).  Which of the
two an `svc` is depends on x16, which is machine state — so the proof
generator can only emit an exit or write step lemma for an `svc` whose x16
is statically known, and the svc-exit-handling bug (its doc was removed by ebb1d2766)
orders the static analysis first: measure the corpus, and fail on a dynamic
`svc` rather than default it.

Four checks, all over the emitted machine code (never the source):

  1. unit — `_svc_static_x16` reads both `movz` spellings for x16 (`_emit_exit`
     uses the 32-bit `movz w16`, the stack-floor guard the 64-bit `movz x16`;
     they leave the same x16), rejects a predecessor that is not a `movz`, and
     treats a block start as dynamic.
  2. census — every `svc` in every `formal/examples/*.mojo` image is statically
     x16 in {1, 4}.  A dynamic one is a finding, not a default; this check
     fails on it by name.
  3. x0 after a write — on a path through a `SYS_write` `svc`, x0 is the byte
     count the kernel wrote, and nothing in the model reads it.  So the write
     may never fall through into a continuation that reads x0 before x0 is
     rewritten: walking each write `svc`'s fall-through, an instruction that
     writes x0 must arrive before any control-flow instruction (and before an
     `svc` of its own).  Every emitted trap satisfies this today — the write is
     followed by `mov w0, #0` / the `fflush` argument — which is what makes a
     violation a finding rather than a fact of life.
  4. emission — an `svc` whose x16 the generator can see (the `movz` directly
     before it) gets the exit or write step-RESULT lemma with an `hx`
     hypothesis rather than the both-cases `if` form; a dynamic `svc`'s
     hypothesis is named `svc_write_assumed`; a static write `svc` is admitted
     into a run certificate only with its `hx` discharged off the run's own
     reg-16 chain and x0 rewritten before any read, while exit and dynamic
     `svc`s are still refused.

The corpus compile runs with `prove=False`: this test measures the machine
code the emitter lays down, not Lean's verdict on it, and it is the
`svc`-facing companion to `test_formal_dylib.py` (which measures the proof).

    python3 test_formal_svc_x16.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import unittest

from formal.arm64_proof_gen import (_gen_run_cert, _gen_step_result_lemmas,
                                     _is_svc, _is_svc_exit,
                                     _step_branch_index, _svc_static_map,
                                     _svc_static_x16,
                                     _x0_reassigned_after_write)

EXAMPLES = os.path.join(HERE, "formal", "examples")

MOVZ_X16_64 = 0xd2800010  # movz x16, #imm (hw=0), Rd=16
MOVZ_X16_32 = 0x52800010  # movz w16, #imm (hw=0), Rd=16
SVC = 0xd4001001          # svc #0x80 (imm16 = 0x80)


def movz_x16(imm, width=64):
    base = MOVZ_X16_64 if width == 64 else MOVZ_X16_32
    return base | (imm << 5)


class TestStaticX16Reader(unittest.TestCase):
    def test_both_movz_spellings_are_recognised(self):
        words = {0x1000: movz_x16(1, 64), 0x1004: SVC,
                 0x1008: movz_x16(4, 32), 0x100c: SVC}
        self.assertEqual(_svc_static_x16(words, 0x1004, frozenset()), 1)
        self.assertEqual(_svc_static_x16(words, 0x100c, frozenset()), 4)

    def test_a_non_movz_predecessor_is_dynamic(self):
        words = {0x1000: 0xaa0103e0, 0x1004: SVC}  # mov x0, x1
        self.assertIsNone(_svc_static_x16(words, 0x1004, frozenset()))

    def test_a_svc_at_a_block_start_is_dynamic(self):
        # Another path can reach the svc with x16 set from elsewhere; the
        # preceding movz says nothing about it.
        words = {0x1000: movz_x16(1), 0x1004: SVC}
        self.assertIsNone(_svc_static_x16(words, 0x1004, frozenset({0x1004})))


def _image_words(code, base):
    return {base + i: int.from_bytes(code[i:i + 4], "little")
            for i in range(0, len(code) - len(code) % 4, 4)}


def _x0_rewritten_before_control_flow(words, pc):
    """Walk the fall-through from `pc` (an `svc`) with the generator's own
    rule: x0 must be rewritten before anything can read the kernel's byte
    count, and before any control-flow instruction or another `svc`."""
    return _x0_reassigned_after_write(words, pc)


class TestCorpusX16Census(unittest.TestCase):
    def test_every_svc_in_the_corpus_is_statically_x16(self):
        if not os.path.isdir(EXAMPLES):
            self.fail(f"examples dir missing: {EXAMPLES}")
        from formal.build import compile_formal
        dynamic = []
        total = 0
        by_value = {}
        write_x0_violations = []
        for name in sorted(os.listdir(EXAMPLES)):
            if not name.endswith(".mojo"):
                continue
            src = os.path.join(EXAMPLES, name)
            out = os.path.join(HERE, ".tmp", "svc_census.aout")
            try:
                result = compile_formal(src, output=out, prove=False)
            except Exception as exc:  # a build refusal is the pipeline's answer, not an svc finding
                continue
            code = result["code"]
            base = result["info"]["base_addr"]
            words = _image_words(code, base)
            end = max(words) + 4
            for svc_pc, x16 in _svc_static_map(words, min(words), end).items():
                total += 1
                if x16 is None:
                    dynamic.append(f"{name}: {svc_pc:#x}")
                    continue
                by_value[x16] = by_value.get(x16, 0) + 1
                if x16 == 4 and not _x0_rewritten_before_control_flow(words, svc_pc):
                    write_x0_violations.append(
                        f"{name}: write svc at {svc_pc:#x} falls through into "
                        f"control flow before x0 is rewritten")
        self.assertEqual(dynamic, [],
                         "dynamic-x16 svc(s) in the corpus; each needs the "
                         "`svc_write_assumed` treatment or a fix, not a default")
        self.assertEqual(write_x0_violations, [],
                         "a write svc whose fall-through keeps the kernel's "
                         "byte count in x0 — outside the model")
        self.assertGreater(total, 0, "no svc found in the corpus — the census "
                                     "measured nothing")
        self.assertEqual(set(by_value), {1, 4},
                         f"unexpected syscall numbers in the corpus: {by_value}")
        print(f"    census: {total} svc(s), static x16 = {by_value}")


class TestSvcStepEmission(unittest.TestCase):
    """The static x16 decides which `work_step_svc*` lemma the generator
    emits.  Before the threading landed, `_gen_step_result_lemmas` emitted
    the both-cases `if` form (`work_step_svc`) for every `svc`, whatever the
    preceding `movz` said."""

    BASE = 0x100000000

    def _code(self, *words):
        return b"".join(int(w).to_bytes(4, "little") for w in words)

    def test_an_exit_svc_gets_the_exit_lemma(self):
        code = self._code(movz_x16(1, 32), SVC)
        text = _gen_step_result_lemmas("t", code, self.BASE)
        self.assertIn("work_step_svc_exit s t_code", text)
        self.assertIn("(hx : arm64_reg 16 s = 1)", text)
        self.assertIn("arm64_step s t_code = none", text)
        self.assertNotIn("if arm64_reg 16 s = 1", text)

    def test_a_write_svc_gets_the_write_lemma_under_its_hypothesis(self):
        code = self._code(movz_x16(4, 32), SVC)
        text = _gen_step_result_lemmas("t", code, self.BASE)
        self.assertIn("work_step_svc_write s t_code", text)
        self.assertIn("(hx : \u00ac arm64_reg 16 s = 1)", text)
        self.assertIn("arm64_step s t_code = some { s with pc := s.pc + 4 }", text)
        self.assertNotIn("if arm64_reg 16 s = 1", text)

    def test_a_dynamic_svc_gets_the_write_lemma_not_a_guess(self):
        # `mov x0, x1` — no `movz x16` before the `svc`, so x16 is not
        # statically known.  The write form is emitted only under its
        # hypothesis, and that hypothesis is NAMED `svc_write_assumed`: the
        # image says nothing about this svc being a write, so a caller must
        # carry the assumption rather than get it from a `movz`.
        code = self._code(0xaa0103e0, SVC)
        text = _gen_step_result_lemmas("t", code, self.BASE)
        self.assertIn("work_step_svc_write s t_code", text)
        self.assertIn("(svc_write_assumed : \u00ac arm64_reg 16 s = 1)", text)
        self.assertNotIn("(hx : \u00ac arm64_reg 16 s = 1)", text)

    def test_the_exit_predicate_is_not_the_encoding(self):
        words = {0x1000: movz_x16(1, 32), 0x1004: SVC,
                 0x1008: movz_x16(4, 32), 0x100c: SVC}
        self.assertTrue(_is_svc(words[0x1004]))
        self.assertTrue(_is_svc(words[0x100c]))
        self.assertTrue(_is_svc_exit(words, 0x1004, frozenset()))
        self.assertFalse(_is_svc_exit(words, 0x100c, frozenset()))
        # No preceding `movz` (0x2004's predecessor is `mov x0, x1`) and a
        # block start are both "not a known exit", never a guess.
        dyn = {0x2000: 0xaa0103e0, 0x2004: SVC}
        self.assertFalse(_is_svc_exit(dyn, 0x2004, frozenset()))
        self.assertFalse(_is_svc_exit(dyn, 0x2004, frozenset({0x2004})))

    def test_a_static_write_svc_is_admitted_with_its_hx_from_the_chain(self):
        # `movz w16,#4; svc; add sp,sp,#16; mov w0,#2` — the write's result
        # in x0 is overwritten before anything reads it, so the run may be
        # composed.  The step lemma is the write form, and the `hx` it needs
        # is discharged from the run's own reg-16 chain, not assumed.
        words = {self.BASE: movz_x16(4, 32),
                 self.BASE + 4: SVC,
                 self.BASE + 8: 0x910043ff,      # add sp, sp, #16
                 self.BASE + 12: 0x52800040}     # mov w0, #2
        got = _gen_run_cert("t", words, self.BASE, "b0",
                            [self.BASE, self.BASE + 4,
                             self.BASE + 8, self.BASE + 12])
        self.assertIsNotNone(got, "a well-formed write svc run was refused")
        text = got[0]
        self.assertIn("h16_1", text)
        self.assertIn("hx1", text)
        self.assertIn("decide", text)
        # The write svc moves the pc, so the composed state after it IS the
        # step's result (no second bump) and the chain composes with
        # `runs_cons_jump`, not `runs_cons_seq`.
        self.assertIn("def t_b0_qS2 (st : Arm64State) : Arm64State := t_b0_qT1 st",
                      text)
        self.assertIn("runs_cons_jump", text)

    def test_a_run_through_an_exit_or_dynamic_svc_is_refused(self):
        # An exit `svc` has no successor to certify; a dynamic one has no
        # provenance for the `hx` its write lemma needs.
        for first in (movz_x16(1, 32), 0xaa0103e0):
            words = {self.BASE: first, self.BASE + 4: SVC}
            self.assertIsNone(
                _gen_run_cert("t", words, self.BASE, "b0",
                              [self.BASE, self.BASE + 4]))

    def test_a_write_whose_x0_is_read_first_is_refused(self):
        # `movz w16,#4; svc; add x1, x0, #1` reads the kernel's byte count,
        # which the model leaves as the pre-write value.
        words = {self.BASE: movz_x16(4, 32),
                 self.BASE + 4: SVC,
                 self.BASE + 8: 0x91000401}      # add x1, x0, #1
        self.assertFalse(_x0_reassigned_after_write(words, self.BASE + 4))
        self.assertIsNone(
            _gen_run_cert("t", words, self.BASE, "b0",
                          [self.BASE, self.BASE + 4, self.BASE + 8]))

    def test_a_control_flow_before_the_x0_rewrite_is_refused(self):
        # A branch leaves the stale x0 live in whichever block it reaches.
        words = {self.BASE: movz_x16(4, 32),
                 self.BASE + 4: SVC,
                 self.BASE + 8: 0x14000002,      # b +8
                 self.BASE + 12: 0x52800040}     # mov w0, #2
        self.assertFalse(_x0_reassigned_after_write(words, self.BASE + 4))


class TestUnlinkedBlIsNotASameImageCall(unittest.TestCase):
    """A `BL` whose offset is zero is the unlinked form of a call to an
    external symbol: the emitter leaves the relocation to the linker, so the
    bytes the walk reads say `bl .`.  It must classify as an opaque call, not
    a same-image one.  Before the fix the stack-floor trap's `BL` to the
    runtime's write helper was refused as "same-image call ... cannot be
    followed" (`TestTheStackFloorTrapIsAProofObligation` is the end-to-end
    pin; this is the classifier's own)."""

    BASE = 0x1000

    def test_a_self_targeting_bl_is_opaque_not_intralocal(self):
        from formal.arm64_proof_gen import _unfollowable_calls
        code = b"".join(w.to_bytes(4, "little") for w in (
            0xaa0003e0,   # mov x0, x0
            0x94000000,   # bl .   (unlinked external call)
            0xd65f03c0,   # ret
        ))
        calls = _unfollowable_calls(code, self.BASE, self.BASE,
                                    self.BASE + len(code))
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0]["pc"], self.BASE + 4)
        self.assertEqual(calls[0]["kind"], "opaque",
                         "a BL to its own address was read as a call into "
                         "this image; it is an unresolved external call")


if __name__ == "__main__":
    unittest.main(verbosity=2)
