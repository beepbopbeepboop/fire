#!/usr/bin/env python3
"""Every shift step's successor equation carries the LITERAL count.

Bug: FORMAL_x86_endtoend_list_literal_index_free_variables.

`x86_step_shl_imm8` / `_shr_imm8` / `_sar_imm8` conclude with the model's own

    x86_shift_post s (…) digit (…) ((code (m + 3)).toNat &&& 63)

so the equation `emit_terminates` derives from the lemma states the count as a
READ OF THE IMAGE, while `_SUCCS` — and everything else the emitter spells —
states it as the literal byte `masked to six bits`.  `x86_shift_post` branches
on `k = 0`, so a `hval` fact about the state after that step is left as

    (if (rc (m + 3)).toNat &&& 63 = 0 then { … } else { … }).field = <literal>

which `simp` cannot close (it distributes the projection through the record
update, not through the `ite`) and `decide` refuses outright — "Expected type
must not contain free variables", because a branch of the `ite` still mentions
the predecessor state.  On `list_literal_index` that was `hval40`, at step 39.

The fix is the walk's: a shift step emits `hcnt{k} : (rc (m + 3)).toNat &&& 63
= <count>`, proved from the `rc` definition, and rewrites the lemma's
conclusion with it BEFORE deriving `hs{k+1}` — so the equation, and every fact
that cites it, carries the literal.

This test is text-only (no Lean): it checks every shift step of
`list_literal_index`, whose three `shl`s are what the bug was measured on, and
it checks the count against the file's own `all_bytes` fact rather than against
the emitter's own arithmetic — the byte the successor reads is a byte of the
program image, and the generated file states every one of them.

Fails before the fix (no `hcnt` facts at all, and the `hs` proofs derive the
successor from the lemma alone).
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import formal.x86_64_endtoend_test as E


STEM = "list_literal_index"

_STEP = re.compile(
    r"^\s*have hstep(\d+) := x86_step_(shl|shr|sar)_imm8 "
    r"\S+ \S+ (\d+) (\d+) (\d+) (\d+) ")
_HCNT = re.compile(r"^\s*have hcnt(\d+) : \(rc \((\d+) \+ 3\)\)\.toNat &&& 63 "
                   r"= (\d+) := by$")
_BYTE = re.compile(r"rc (\d+) = (\d+)")


def _blocks(lines):
    """`{k: [the proof lines of `have hs{k+1}`]}` for every step equation."""
    out = {}
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)have hs(\d+) := by$", line)
        if not m:
            continue
        indent = len(m.group(1))
        block = []
        for nxt in lines[i + 1:]:
            if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                break
            block.append(nxt.strip())
        out[int(m.group(2))] = block
    return out


class TestShiftCountIsLiteral(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = E.emit_terminates(
            os.path.join(E.HERE, "examples", STEM + ".mojo"))
        cls.lines = cls.text.split("\n")
        # The step's `m`, the immediate byte address the successor reads.
        cls.steps = {int(m.group(1)): (m.group(2), int(m.group(3)))
                     for line in cls.lines
                     for m in [_STEP.match(line)] if m}
        cls.hcnt = {int(m.group(1)): (int(m.group(2)), int(m.group(3)))
                    for line in cls.lines
                    for m in [_HCNT.match(line)] if m}
        # The file's OWN statement of the program image: `all_bytes` is one
        # conjunct per byte of the function, over the same `rc` definition the
        # count fact is proved from.
        cls.bytes = {int(a): int(b) for a, b in _BYTE.findall(cls.text)}

    def test_the_stem_has_shift_steps_to_check(self):
        self.assertEqual(
            sorted(self.steps), [39, 59, 85],
            "the shift steps this test covers moved; if that is deliberate, "
            "update the expected indices (and check the new ones elaborate)")

    def test_every_shift_step_states_its_count(self):
        self.assertEqual(
            sorted(self.hcnt), sorted(self.steps),
            "every shift step must state the byte its successor's `if` reads, "
            "and nothing else may: steps %s, count facts %s"
            % (sorted(self.steps), sorted(self.hcnt)))
        for k, (form, addr) in sorted(self.steps.items()):
            hcnt_addr, value = self.hcnt[k]
            self.assertEqual(
                hcnt_addr, addr,
                "step %d (%s at %d): the count fact names address %d, not the "
                "step's" % (k, form, addr, hcnt_addr))
            self.assertIn(
                addr + 3, self.bytes,
                "step %d: the file's `all_bytes` does not cover the count byte "
                "%d, so the fact is not proved from the image" % (k, addr + 3))
            self.assertEqual(
                value, self.bytes[addr + 3] & 63,
                "step %d: the count fact says %d, the image (all_bytes) says "
                "%d masked to six bits"
                % (k, value, self.bytes[addr + 3] & 63))
            self.assertEqual(value & ~63, 0,
                             "step %d: the count %d is not six bits"
                             % (k, value))

    def test_every_step_equation_rewrites_the_count_in(self):
        blocks = _blocks(self.lines)
        for k in sorted(self.steps):
            self.assertIn(
                k + 1, blocks,
                "step %d has no `have hs%d` equation" % (k, k + 1))
            self.assertIn(
                "rw [hcnt%d] at hstep%d" % (k, k), blocks[k + 1],
                "step %d derives its successor from the lemma alone, so the "
                "equation still carries `(rc (m + 3)).toNat &&& 63` and every "
                "projection out of it is a stuck `ite`; its `hs` proof is:\n  %s"
                % (k, "\n  ".join(blocks[k + 1])))

    def test_the_count_fact_is_proved_not_admitted(self):
        """A `sorry` here would make the fix hollow: the successor would still
        be the literal only by assumption."""
        blocks = {}
        for i, line in enumerate(self.lines):
            m = re.match(r"^(\s*)have hcnt(\d+) :", line)
            if not m:
                continue
            indent = len(m.group(1))
            block = []
            for nxt in self.lines[i + 1:]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                    break
                block.append(nxt.strip())
            blocks[int(m.group(2))] = block
        for k, block in sorted(blocks.items()):
            self.assertEqual(len(block), 1,
                             "hcnt%d: the count fact is more than the one "
                             "`_BYTES` line: %s" % (k, block))
            self.assertNotIn("sorry", " ".join(block),
                             "hcnt%d: the count fact is admitted" % k)
            self.assertIn("native_decide", block[0],
                          "hcnt%d: a closed fact about `rc` is proved by the "
                          "file's `_BYTES` spelling (native_decide first), got "
                          "%r" % (k, block[0]))


if __name__ == "__main__":
    unittest.main()
