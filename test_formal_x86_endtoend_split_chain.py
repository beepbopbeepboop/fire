#!/usr/bin/env python3
"""The x86 end-to-end closing rewrite can be cut into `have` blocks, and Lean
accepts the cut form.

Bug: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1 (Decision B: split
the `wide_expr` chain so each run's simp proofs are built inside their own
`have`, not held by one closing term; Decision A, same parent: hoist the
shared simp set out of the chain into one `have hsimp<p>` bundle per path).

`emit_terminates(path, chain_block=B)` cuts every path's closing `rw` into runs
of B steps.  `emit_terminates(path, simp_hoist=True)` emits, before each
path's closing rewrite, one `have hsimp<p> := And.intro <case facts>
<def>.eq_def …` holding the union of that path's step simp sets, and shortens
every step to `(by simp [hsK, hsimp<p>])` -- only the `hsK` state equation
still varies per step.  Checks:

1. Text (fast): `chain_block=None` is the default and is the same text as no
   argument; with a block size the output contains the `hblk` runs, and every
   step rewrite of the unsplit form is still cited exactly once.  With the
   hoist forced on, there is one bundle per path (`ifonly` has two), every
   non-initial step cites its path's bundle, and no step still spells a def.
   The hoist's default is stem-gated (`SIMP_HOIST`): on for `wide_expr`, off
   for `ifonly` -- which is why this file passes `simp_hoist=True` explicitly.
2. Lean (real elaboration of a small program, `ifonly`, with B = 2): the split
   text elaborates with no error.  The unsplit text is the baseline and must
   elaborate too, so a failure here is the split's fault.  Run at B = 2 (many
   small runs) and at B = 16, the block size `CHAIN_BLOCK` gives `wide_expr`,
   which `ifonly` (25 steps at its leaf) also cuts into two runs.  Both runs
   carry the hoist, so the bundled `simp [hsK, hsimp<p>]` form -- `simp`
   splitting the conjunction, `<def>.eq_def` unfolding in place of `<def>` --
   is what Lean actually accepts here, not only in the parent doc's plan.

Before `chain_block` existed the keyword is a TypeError, so check 1 fails.
"""
import os
import re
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
        # Hoist forced ON in both texts, so the step lines plain and split
        # cite are the same shortened steps and check 1 compares like with
        # like.  `ifonly` is not in `SIMP_HOIST`, so its DEFAULT text is the
        # unhoisted one -- asserted in test_sequential_default_and_hoist_is_gated.
        cls.plain = E.emit_terminates(EXAMPLE, chain_block=None,
                                      simp_hoist=True)
        cls.split = E.emit_terminates(EXAMPLE, chain_block=BLOCK,
                                      simp_hoist=True)

    def test_default_is_unchanged(self):
        self.assertEqual(E.emit_terminates(EXAMPLE, chain_block=None,
                                           simp_hoist=True),
                         self.plain)

    def test_sequential_default_and_hoist_is_gated(self):
        # The sequential emission is the default; `simp_hoist=False` asks for
        # it explicitly.  The legacy hoisted emission is still reachable with
        # `simp_hoist=True` (used by this file's Decision A checks) and stays
        # stem-gated when a split leaves the sequential path.
        self.assertEqual(E.emit_terminates(EXAMPLE),
                         E.emit_terminates(EXAMPLE, simp_hoist=False))
        self.assertNotEqual(E.emit_terminates(EXAMPLE), self.plain)
        wide_path = os.path.join(HERE, "formal", "examples", "wide_expr.mojo")
        wide = E.emit_terminates(wide_path)
        self.assertIn("simp +decide only", wide)
        self.assertNotIn("have hsimp", wide)
        wide_hoist = E.emit_terminates(wide_path, simp_hoist=True)
        self.assertNotEqual(wide, wide_hoist)
        # One bundle per path: `wide_expr` has 11 leaves.
        self.assertEqual(len(re.findall(r"have hsimp\d+ :=", wide_hoist)), 11)
        # With an explicit non-sequential split, `wide_expr` still defaults to
        # the hoisted bundle and `ifonly` does not (`SIMP_HOIST`).
        self.assertEqual(
            E.emit_terminates(wide_path, chain_block=16),
            E.emit_terminates(wide_path, chain_block=16, simp_hoist=True))
        self.assertNotEqual(
            E.emit_terminates(EXAMPLE, chain_block=2),
            E.emit_terminates(EXAMPLE, chain_block=2, simp_hoist=True))
        self.assertEqual(
            E.emit_terminates(EXAMPLE, chain_block=2),
            E.emit_terminates(EXAMPLE, chain_block=2, simp_hoist=False))

    def test_hoist_emits_one_bundle_per_path_and_shortens_every_step(self):
        bundles = re.findall(r"have (hsimp\d+) := And\.intro ([^\n]*)",
                             self.plain)
        # `ifonly` has two paths, hence two bundles, numbered in walk order.
        self.assertEqual([b[0] for b in bundles], ["hsimp0", "hsimp1"])
        for name, body in bundles:
            # Case facts and def equations, bundled -- no bare def names.
            self.assertIn("hdec4", body)
            self.assertIn(".eq_def", body)
            self.assertRegex(body, r"And\.intro [^\n]*x86_eff_addr\.eq_def")
            self.assertGreater(
                len(re.findall(r"\(by simp \[hs\d+, %s\]\)" % name,
                               self.plain)), 0)
        # Every non-initial step cites a bundle; none spells defs any more.
        steps = re.findall(r"x86_exec_go_exit_step \(by decide\) "
                           r"\(by simp \[([^\]]+)\]\) h\d+", self.plain)
        self.assertTrue(steps)
        for simp_set in steps:
            self.assertRegex(simp_set, r"^hs\d+, hsimp\d+$")
        # The bundle is emitted at the leaf, before the closing rewrite it
        # serves, and composes with the hblk split in `self.split`.
        self.assertLess(self.split.index("have hsimp0"),
                        self.split.index("have hblk0"))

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

    def test_steps_cite_the_hoist_bundle_not_a_literal_simp_list(self):
        # Regression: there is no per-path simp macro any more.  The dead
        # `_step_simp` machinery was removed; the live hoist
        # (`_emit_leaf_rw`) shortens every closing step to cite its path's
        # shared-simp bundle, `(by simp [hsK, hsimp<p>])`.  The bundle
        # contract itself is pinned by
        # test_hoist_emits_one_bundle_per_path_and_shortens_every_step;
        # this test's own job is the macro's absence.
        self.assertNotIn("x86_simp", self.split)
        self.assertNotRegex(self.split, r'macro "x86_simp\d+"')
        self.assertRegex(self.split, r"\(by simp \[hs\d+, hsimp\d+\]\)")

    def test_split_chain_elaborates_in_lean(self):
        for block in BLOCKS:
            with self.subTest(block=block):
                text = E.emit_terminates(EXAMPLE, chain_block=block,
                                         simp_hoist=True)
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
