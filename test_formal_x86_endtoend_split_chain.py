#!/usr/bin/env python3
"""The x86 end-to-end closing rewrite can be cut into `have` blocks, and Lean
accepts the cut form.

Bug: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1 (Decision B: split
the `wide_expr` chain so each run's simp proofs are built inside their own
`have`, not held by one closing term).

`emit_terminates(path, chain_block=B)` cuts every path's closing `rw` into runs
of B steps.  Two checks:

1. Text (fast): `chain_block=None` is the default and is the same text as no
   argument; with a block size the output contains the `hblk` runs, and every
   step rewrite of the unsplit form is still cited exactly once.
2. Lean (real elaboration of a small program, `ifonly`, with B = 2): the split
   text elaborates with no error.  The unsplit text is the baseline and must
   elaborate too, so a failure here is the split's fault.  Run at B = 2 (many
   small runs) and at B = 16, the block size `CHAIN_BLOCK` gives `wide_expr`,
   which `ifonly` (25 steps at its leaf) also cuts into two runs.

Before `chain_block` existed the keyword is a TypeError, so check 1 fails.
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.lean as L
import formal.x86_64_endtoend_test as E

EXAMPLE = os.path.join(HERE, "formal", "examples", "ifonly.mojo")
BLOCK = 2
BLOCKS = (2, 16)


class TestSplitChain(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.plain = E.emit_terminates(EXAMPLE, chain_block=None)
        cls.split = E.emit_terminates(EXAMPLE, chain_block=BLOCK)

    def test_default_is_unchanged(self):
        self.assertEqual(E.emit_terminates(EXAMPLE, chain_block=None),
                         self.plain)

    def test_block_split_emits_have_runs(self):
        self.assertNotEqual(self.split, self.plain)
        self.assertRegex(self.split, r"have hblk0 : x86_exec_go_exit i0 rc \d+ "
                                     r"\(100000\) = x86_exec_go_exit s2 ")
        self.assertIn("rw [hblk0", self.split)
        # Every step rewrite the unsplit chain cites is still cited, once: the
        # split changes how each step's simp proof is spelled, not how many
        # steps there are.
        step = "x86_exec_go_exit_step"
        self.assertEqual(self.split.count(step), self.plain.count(step))

    def test_steps_cite_a_path_macro_not_a_literal_simp_list(self):
        # Regression: the split form moved each step's definition names into a
        # per-path macro (`_step_simp`).  Before that, every step's side
        # condition spelled `simp [hs, defs...]` literally, so this literal
        # form is present in the split text exactly when the macro is not.
        self.assertNotIn(
            "x86_exec_go_exit_step (by decide) (by simp [", self.split)
        self.assertRegex(self.split, r'macro "x86_simp0" hs:Lean\.Parser\.Tactic'
                                     r"\.simpLemma,\+ : tactic =>")
        self.assertRegex(self.split, r"\(by x86_simp0 hs\d+")
        # The macro is defined before the theorem that cites it.
        self.assertLess(self.split.index('macro "x86_simp0"'),
                        self.split.index("theorem terminates"))

    def test_split_chain_elaborates_in_lean(self):
        for block in BLOCKS:
            with self.subTest(block=block):
                text = E.emit_terminates(EXAMPLE, chain_block=block)
                self._assert_elaborates(text, block)

    def _assert_elaborates(self, text, block):
        E.ensure_lean_ready()
        tmp = tempfile.mkdtemp(prefix="split-chain-")
        try:
            path = os.path.join(tmp, "split_chain_%d.lean" % block)
            with open(path, "w") as f:
                f.write(text)
            env = dict(os.environ, LEAN_PATH=E.LEAN_PATH)
            # Through `run_lean`, the one launcher that bounds a Lean run
            # (wall, whole-tree CPU, heartbeats, `-M`, and the process-group
            # kill): a raw `subprocess.run` here was wall-only, and
            # test_formal_sweep_truth.py's launch-estate guard exists to keep
            # every Lean run on the bounded path.  `exceeded` is read because
            # a killed elaboration is not a verdict on the proof either way.
            p = L.run_lean(E.LEAN_BIN, [path], env=env,
                           wall_s=E.PROOF_WALL_S, cpu_s=E.PROOF_CPU_S)
            self.assertIsNone(
                p.exceeded,
                "lean was killed on a bound, which is NOT a verdict on the "
                "split chain: " + str(p.exceeded))
            out = p.stdout + p.stderr
            self.assertEqual(p.returncode, 0, out[-4000:])
            self.assertNotIn(": error", out, out[-4000:])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
