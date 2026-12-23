#!/usr/bin/env python3
"""The `terminates` theorem's heartbeat budget is priced from the chain it carries.

Bug: FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.

`set_option maxHeartbeats` is a PER-COMMAND budget, and the generated
`terminates` theorem is ONE command carrying every step of the walk.  The
counter it has to fit is therefore the SUM over the whole chain, so a flat
constant only moves the chain length at which it dies: measured 2026-12-11,
`list_literal_index` elaborated steps 40, 60 and 86 and then exhausted
20,000,000 at step 89 of 98, inside a cheap `rw [h88] at hstep88`.

**A per-chunk counter reset does NOT fix this, and that is measured.**  The first
version of this fix emitted a `fresh_heartbeats` tactic -- `Lean.withCurrHeartbeats`
around a `tacticSeq` -- every 16 steps, on the theory that each chunk would get
its own counter.  A `tacticSeq` argument is GREEDY: it is the rest of the
current block, so an opener at column C swallows every later tactic at C or
deeper and the regions NEST.  `Core.checkMaxHeartbeatsCore` compares
`IO.getNumHeartbeats` against `ctx.initHeartbeats`, which a nested region
replaces only for its own body, so the OUTERMOST region still pays for
everything inside it.  Measured on the emitted text: five `REGION-START`
messages before the first `REGION-END` on `ifonly`, and `subscript_var` with a
1,500,000-unit region budget and a huge command budget still times out at its
last step.

The fix prices the command's own budget from the emitted chain:

    set_option maxHeartbeats = _HEARTBEAT_LIMIT * (units + 2)

with `units = ceil(emitted steps / _HEARTBEAT_CHUNK)` (the sum over every path,
because every path is emitted into the same command) and two units of headroom
for the work after the tactic block (`synthesize pending MVars`, type
checking).  A chain shorter than one unit keeps the flat constant byte for byte,
so no record that is fresh today goes stale from this alone.

Three checks:

1. Text (fast): every long stem's budget is exactly the priced form, a short
   stem keeps the old text, and no counter-reset tactic is emitted (the nested
   form above is the regression this file exists to prevent).
2. Lean (real elaboration of `ifonly`, `B = 20_000` unit price, far below the
   real 20,000,000): the FLAT text -- the pre-fix emission -- times out, and the
   priced text of the same walk elaborates.  Heartbeats are an allocation
   count, not a clock, so the pair does not move with machine load.
3. The price scales with the emitted step count over every path, not with the
   tree's node count: a fork-rich stem is priced for all of its paths.

    python3 tools/memslot.py --gb 8 --label heartbeat-budget -- \\
        python3 test_formal_x86_endtoend_heartbeat_chunks.py
"""
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.lean as L
import formal.x86_64_endtoend_test as E

EXAMPLES = os.path.join(HERE, "formal", "examples")

#: The example the Lean check elaborates.  Small enough to elaborate in ~15 s
#: per form, and long enough (52 emitted steps -> 4 units) that the flat form's
#: cumulative demand crosses the budget below while the priced form's does not.
EXAMPLE = os.path.join(EXAMPLES, "ifonly.mojo")

#: Both forms are run at the SAME unit price.  Measured with the pinned
#: toolchain after the sequential emission reduced `ifonly`'s whole-command
#: demand to just under 40,000 user units (flat 38,000 still times out,
#: 40,000 passes): the flat text dies at 20,000 and the priced text
#: (20,000 * (4 + 2) = 120,000) elaborates.  Heartbeats are an allocation
#: count, not a clock, so the pair does not move with machine load.
BUDGET = 20000


def _steps(stem):
    """`(nodes, emitted_steps)` of one example, through the emitter's own path tree."""
    code, info, insns, shapes = E._plan(os.path.join(EXAMPLES, stem + ".mojo"))
    root = E._tree(code, info, shapes)
    return E._nodes(root), sum(len(p) for p in E._paths(root))


def _budget(stem):
    """The `set_option maxHeartbeats` the current emitter prices for `stem`."""
    nodes, steps = _steps(stem)
    chunk = E._HEARTBEAT_CHUNK if steps > E._HEARTBEAT_CHUNK else 0
    units = -(-steps // chunk) if chunk else 0
    return E._HEARTBEAT_LIMIT * (units + 2) if units else E._HEARTBEAT_LIMIT


class TestBudgetIsPricedFromTheChain(unittest.TestCase):

    def _text(self, stem, **kw):
        return E.emit_terminates(os.path.join(EXAMPLES, stem + ".mojo"), **kw)

    def test_long_chains_are_priced(self):
        """Every long stem's budget is `limit * (units + 2)`, not the flat constant."""
        for stem in ("list_len", "subscript_var", "list_literal_index",
                     "wide_expr"):
            with self.subTest(stem=stem):
                nodes, steps = _steps(stem)
                units = math.ceil(steps / E._HEARTBEAT_CHUNK)
                budget = _budget(stem)
                self.assertGreater(units, 1, "%s is one unit long" % stem)
                self.assertEqual(budget, E._HEARTBEAT_LIMIT * (units + 2))
                self.assertIn("set_option maxHeartbeats %d\n" % budget,
                              self._text(stem))
                self.assertNotIn("set_option maxHeartbeats %d\n"
                                 % E._HEARTBEAT_LIMIT, self._text(stem))

    def test_the_budget_exceeds_the_flat_point_the_run_died_at(self):
        """`list_literal_index` died with the flat 20,000,000 at step 89 of 98.

        The priced budget must be a multiple of that constant, because the
        command's demand is the sum over the chain and the measured demand was
        already 20,000,000 before the chain ended: 99 steps price 7 units, so
        the budget is 9 x 20,000,000, an 8x margin over a demand that could not
        even reach the last nine steps.
        """
        nodes, steps = _steps("list_literal_index")
        units = math.ceil(steps / E._HEARTBEAT_CHUNK)
        self.assertEqual(units, 7)
        self.assertGreaterEqual(_budget("list_literal_index"),
                                8 * E._HEARTBEAT_LIMIT)

    def test_fork_rich_stem_prices_every_path(self):
        """The price is the EMITTED total (sum over paths), not the node count.

        `wide_expr` has 11 leaves and 914 emitted step equations over 189 nodes;
        the command carries all of them, so pricing from the node count would be
        short by a factor of five.
        """
        nodes, steps = _steps("wide_expr")
        units = math.ceil(steps / E._HEARTBEAT_CHUNK)
        node_units = math.ceil(nodes / E._HEARTBEAT_CHUNK)
        self.assertGreater(units, node_units)
        self.assertIn("set_option maxHeartbeats %d\n"
                      % (E._HEARTBEAT_LIMIT * (units + 2)), self._text("wide_expr"))

    def test_short_chain_keeps_the_old_text(self):
        """A chain under one unit keeps the flat constant and the old text.

        That is what keeps every STRICT freshness pin -- `text_sha256` in
        `formal/proof_memory_peaks.json` -- true for the stems this bug never
        touched.
        """
        small = self._text("ret42")
        self.assertEqual(small, self._text("ret42", heartbeat_chunk=0))
        self.assertIn("set_option maxHeartbeats %d\n" % E._HEARTBEAT_LIMIT,
                      small)

    def test_no_counter_reset_is_emitted(self):
        """The nested `withCurrHeartbeats` form must not come back.

        It does not bound the command (see this file's docstring), so a fix for
        a long chain's budget must be the `set_option` price, not a region
        opener.  This is the text half of the measurement that removed it.
        """
        for stem in ("list_literal_index", "wide_expr"):
            with self.subTest(stem=stem):
                text = self._text(stem)
                self.assertNotIn("withCurrHeartbeats", text)
                self.assertNotIn("fresh_heartbeats", text)


class TestTheFlatBudgetIsTheBug(unittest.TestCase):
    """The same program, the same unit price: flat times out, priced proves.

    This is the bug and the fix in one pair.  The flat text is exactly the
    pre-fix emission at a price small enough to stand in for 20,000,000 on the
    98-step `list_literal_index` chain: one command, every step's facts in its
    cumulative count.  The priced text is the same walk with a budget sized from
    the emitted chain.
    """

    def _run(self, text, label):
        E.ensure_lean_ready()
        with tempfile.NamedTemporaryFile("w", suffix=".lean",
                                         delete=False) as f:
            f.write(text)
            path = f.name
        try:
            env = dict(os.environ, LEAN_PATH=E.LEAN_PATH)
            p = L.run_lean(E.LEAN_BIN, [path], env=env,
                           wall_s=E.PROOF_WALL_S, cpu_s=E.PROOF_CPU_S)
            self.assertIsNone(
                p.exceeded,
                "%s: lean was killed on a bound, which is not a verdict on "
                "the heartbeat form: %s" % (label, p.exceeded))
            return p.returncode, p.stdout + p.stderr
        finally:
            os.unlink(path)

    def test_flat_text_exhausts_the_budget(self):
        """The control: the pre-fix form dies inside the cumulative count."""
        text = E.emit_terminates(EXAMPLE, heartbeat_chunk=0,
                                 heartbeat_limit=BUDGET)
        self.assertIn("set_option maxHeartbeats %d\n" % BUDGET, text)
        rc, out = self._run(text, "flat")
        self.assertNotEqual(rc, 0,
                            "the flat proof elaborated at %d units, so this "
                            "budget cannot stand in for the cumulative failure "
                            "and the pair below proves nothing" % BUDGET)
        self.assertIn("maximum number of heartbeats", out)

    def test_priced_text_elaborates(self):
        """The fix: the same walk, a budget priced from the chain."""
        text = E.emit_terminates(EXAMPLE, heartbeat_limit=BUDGET)
        self.assertIn("set_option maxHeartbeats %d\n"
                      % (BUDGET * (math.ceil(_steps("ifonly")[1]
                                             / E._HEARTBEAT_CHUNK) + 2)), text)
        rc, out = self._run(text, "priced")
        self.assertEqual(rc, 0, out[-4000:])
        self.assertNotIn(": error", out, out[-4000:])


if __name__ == "__main__":
    unittest.main()
