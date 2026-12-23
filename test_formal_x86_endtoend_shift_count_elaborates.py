#!/usr/bin/env python3
"""Every shift step's emitted block ELABORATES in Lean (not just textually).

Bug: FORMAL_x86_endtoend_list_literal_index_free_variables — the sibling
text test (`test_formal_x86_endtoend_shift_count_literal.py`) pins that the
walk emits an `hcnt{k}` fact and rewrites it into `hs{k+1}`.  Text is not
elaboration, though: the measured whole-file failure was Lean refusing
`hval40`'s proof with "Expected type must not contain free variables", and
a text pin cannot see whether the rewritten successor actually lets
`simp … <;> decide` close the fact.  This test is that second, stronger pin,
at block scale so it stays a seconds-scale run-by-hand check.

For each shift step the probe is assembled from the generated file itself:

* the file's own header (`import X86`, options, the `rc` definition),
* the generated `x86_mem_fact_*` theorems, verbatim (the block's `hmem`
  proof cites one),
* a theorem whose binders are the predecessor state `s{k}`, the file's own
  `all_bytes` STATEMENT as `hb`, and the predecessor value fact's STATEMENT
  as `hval{k}` — assumed, because the subject is this step, not the walk
  that produced them,
* the real step-lemma application (`x86_step_shl_imm8` …) with a `sorry`
  in each side-condition slot, exactly the holes the generated file's own
  `try (…)` / `all_goals sorry` guards open and the corpus census counts,
* and then VERBATIM, from `obtain` through the `hval{k+1}` proof.

`E._run_lean` then elaborates it.  Removing the `rw [hcnt{k}]` line from a
probe reproduces the original error in seconds —
`Expected type must not contain free variables` on the stuck
`(if (rc (m + 3)).toNat &&& 63 = 0 then …)` goal — which is the negative
control that this probe is sensitive to the bug and not vacuously passing.

This does NOT prove the whole 5538-line file elaborates by itself: that
measurement (`python3 tools/measure_proof_peaks.py list_literal_index`) is a
heavy, tens-of-minutes run.  The sequential-emission rewrite (2026-12-21)
completed it: the record is rc 0, peak 2970 MB, wall 329.4 s, and the related
`formal-x86-endtoend` expect-count and `PROOF_MEMORY_MB` decisions landed
(6144 MB entry; marker removed once the corpus went `PASS=68 FAIL=0`).  Run by
hand (declared by the estate rule for `test_formal_*`):
`python3 test_formal_x86_endtoend_shift_count_elaborates.py`.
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

_STEP = re.compile(r"^\s*have hstep(\d+) := x86_step_(?:shl|shr|sar)_imm8\b")


def _find(lines, pattern, start=0):
    for i in range(start, len(lines)):
        if re.search(pattern, lines[i]):
            return i
    raise AssertionError("generated text has no line matching %r" % pattern)


def _header_stmt(lines, theorem):
    """The statement of a top-level `theorem <name> : … := by`, joined up."""
    start = _find(lines, r"^theorem %s :" % re.escape(theorem))
    parts, i = [], start + 1
    while not lines[i].rstrip().endswith(":= by"):
        parts.append(lines[i].strip())
        i += 1
    tail = lines[i].rstrip()[:-len(":= by")].strip()
    if tail:
        parts.append(tail)
    return " ".join(parts)


def _have_stmt(lines, name):
    """The statement of `have <name> : … := by`, joined up (no proof)."""
    start = _find(lines, r"^\s*have %s : " % re.escape(name))
    parts = [lines[start].split(":", 1)[1].strip()]
    i = start + 1
    while not lines[i].rstrip().endswith(":= by"):
        parts.append(lines[i].strip())
        i += 1
    tail = lines[i].rstrip()[:-len(":= by")].strip()
    if tail:
        parts.append(tail)
    return " ".join(parts)


def _top_level_theorems(lines, prefix):
    """Verbatim `theorem <prefix>…` blocks, each up to the next theorem."""
    starts = [i for i, l in enumerate(lines) if l.startswith("theorem " + prefix)]
    out = []
    for s in starts:
        e = s + 1
        while e < len(lines) and not lines[e].startswith("theorem "):
            e += 1
        out.append(lines[s:e])
    return out


def _step_block(lines, k):
    """Verbatim lines from step k's `obtain` through its `hval` proof.

    The sequential emitter follows the facts with the step's own
    `rw [x86_exec_go_exit_step …]` and `clear` before the next
    `have hstep{k+1}`.  The probe states `True` and supplies `hstep{k}` with
    `sorry` side conditions, so the goal-rewriting tail is outside the fact
    block (and would rewrite the wrong target); stop before whichever comes
    first.
    """
    s = _find(lines, r"^\s*obtain ⟨s%d, h%d⟩" % (k + 1, k))
    end_patterns = (
        r"^\s*have hstep%d " % (k + 1),
        r"^\s*rw \[x86_exec_go_exit_step\b",
        r"^\s*clear ",
    )
    e = min(_find(lines, pat, s + 1) for pat in end_patterns)
    return lines[s:e]


def _step_application(lines, k):
    """`(head, n_side)`: 'x86_step_shl_imm8 s39 rc … 0' and its side-proof count.

    Read off the generated application (up to the following `obtain`): the
    head is everything before the first `(by`, and every `(by` opens one
    side-condition proof — the slots the probe fills with `sorry`.
    """
    s = _find(lines, r"^\s*have hstep%d := " % k)
    o = _find(lines, r"^\s*obtain ⟨s%d, h%d⟩" % (k + 1, k), s + 1)
    text = " ".join(l.strip() for l in lines[s:o])
    m = re.match(r"have hstep%d := (.*?)\(by\b" % k, text)
    if not m:
        raise AssertionError("step %d: generated application has no `(by` "
                             "side proof to read its head from:\n%s" % (k, text))
    return " ".join(m.group(1).split()), text.count("(by")


def _probe(lines, k):
    """One shift step's block as a standalone elaborable theorem. See module doc."""
    head, n_side = _step_application(lines, k)
    block = _step_block(lines, k)
    if "sorry" in "\n".join(block):
        raise AssertionError(
            "step %d: the verbatim block already contains `sorry`, so a "
            "passing probe would prove nothing about the hval fact" % k)
    ab = _find(lines, r"^theorem all_bytes :")
    probe = list(lines[:ab])
    # The header ends with the `rc` definition; drop the blank lines and
    # all_bytes' own doc comment (`/-- … -/`) that follow it.
    while probe and not probe[-1].strip():
        probe.pop()
    while probe and probe[-1].rstrip().endswith("-/"):
        while probe and not probe[-1].startswith("/--"):
            probe.pop()
        if probe:
            probe.pop()
        while probe and not probe[-1].strip():
            probe.pop()
    for thm in _top_level_theorems(lines, "x86_mem_fact_"):
        probe.append("")
        probe += thm
    probe.append("")
    probe.append(
        "theorem probe%d (s%d : X86State) (hb : %s) (hval%d : %s) : True := by"
        % (k, k, _header_stmt(lines, "all_bytes"), k, _have_stmt(lines, "hval%d" % k)))
    probe.append("  have hstep%d := %s %s"
                 % (k, head, " ".join(["(by sorry)"] * n_side)))
    probe += block
    probe.append("  trivial")
    return "\n".join(probe) + "\n"


@unittest.skipUnless(E.LEAN_BIN, "lean not available (see ./lean-toolchain)")
class TestShiftBlocksElaborate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = E.emit_terminates(
            os.path.join(E.HERE, "examples", STEM + ".mojo"))
        cls.lines = cls.text.split("\n")
        cls.steps = sorted({int(m.group(1)) for line in cls.lines
                            for m in [_STEP.match(line)] if m})

    def test_the_stem_has_shift_steps_to_check(self):
        self.assertTrue(self.steps,
                        "no shift steps found in the generated text; the "
                        "extraction above no longer matches the emitter")

    def test_every_shift_block_elaborates(self):
        for k in self.steps:
            with self.subTest(step=k):
                ok, _n_admitted, _fired, first_error, _live = E._run_lean(
                    _probe(self.lines, k))
                self.assertTrue(
                    ok,
                    "step %d's block (obtain … hval%d) does not elaborate: %s"
                    % (k, k + 1, first_error))


if __name__ == "__main__":
    unittest.main()
