#!/usr/bin/env python3
"""Regression: the per-step `hval` simp sets must carry the `hmem` fact.

Bug: FORMAL_x86_endtoend_memory_ceiling.

For EVERY step whose FORM writes only registers, `emit_terminates` proves
`hmem{k+1} : s{k+1}.mem = s{k}.mem` and emits it, and then proves the step's
`hval{k+1}` — the one the decided-branch side condition feeds — over the
successor's memory reads.  The `hval` simp set, however, named only the
successor's equation (`hs{k+1}`), the previous value fact (`hval{k}`) and the
accessor defs, so a goal like

    mem_read_bytes s{k+1}.mem <cell> 8 = <literal>

had no rewrite that could take it through the unchanged memory to the read the
previous fact already states.  `simp` therefore re-normalised the nested
`mem_write_bytes` `ite` chain at every level — the exact term the
single-`simp` strategy died on — and the proof files for `wide_expr`,
`wide_recv` and `list_literal_index` peaked at 6–7 GB, over the `-M 6144` the
runner gives a generated proof, and never elaborated.

The fix: thread the `hmem{k+1}` fact the step just emitted into the `hval`
simp set, so a memory projection collapses to the previous state's read in one
step instead of re-normalising the chain.

This test does NOT build a proof or run Lean.  It generates the text for one of
the three memory-ceiling files and checks that each `hval{k}` that has an
`hmem{k}` predecessor names it in its `simp` set.  It fails before the fix (no
`hmem` in the simp sets) and passes after.
"""
import inspect
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import formal.x86_64_endtoend_test as E


#: The three files the bug names; each is checked because each has a different
#: path shape (a plain chain, a call that returns, and a list index).
MEMORY_CEILING_EXAMPLES = (
    "early_ret.mojo",
    "wide_expr.mojo",
    "list_literal_index.mojo",
)


def _hmem_indices(lines):
    """Every `k` for which the text proves `have hmem{k} : …`."""
    return {int(m.group(1))
            for m in (re.match(r"\s*have hmem(\d+) :", line) for line in lines)
            if m}


def _hval_simp_sets(lines):
    """`[(k, the simp line proving hval{k})]` for every `have hval{k}`.

    The statement of a `have hval{k}` can span many lines (the conjunction of
    every tracked field), so `:= by` and the proof's `simp [...]` are found by
    scanning forward until the first `simp [` line, which is the fact's own
    simp set (the peel's later `<;> simp [hval{k-1}]` is a second line and is
    not the one this test is about).
    """
    out = []
    for i, line in enumerate(lines):
        m = re.match(r"\s*have hval(\d+) :", line)
        if not m:
            continue
        k = int(m.group(1))
        for j in range(i + 1, len(lines)):
            if "simp [" in lines[j]:
                out.append((k, lines[j]))
                break
            # A malformed fact with no proof: stop rather than pick a later one.
            if re.match(r"\s*(have|obtain|exact|apply) ", lines[j]):
                break
    return out


class TestHvalSimpSetsCarryHmem(unittest.TestCase):
    def _check(self, filename):
        path = os.path.join(E.HERE, "examples", filename)
        text = E.emit_terminates(path)
        lines = text.split("\n")
        hmem = _hmem_indices(lines)
        sets = _hval_simp_sets(lines)
        self.assertTrue(sets, "%s: emit_terminates produced no `hval` facts" % filename)
        checked = 0
        for k, simp_line in sets:
            if k == 0:
                continue                    # `hval0` is the initial state; no `hmem`
            if k not in hmem:
                continue                    # a store step: the peel covers it
            self.assertIn("hmem%d" % k, simp_line,
                          "%s: `hval%d`'s simp set does not carry `hmem%d`; the "
                          "memory read has no route to the previous fact, so "
                          "`simp` re-normalises the `mem_write_bytes` chain — "
                          "the FORMAL_x86_endtoend_memory_ceiling regression.\n"
                          "  simp line: %s" % (filename, k, k, simp_line.strip()))
            checked += 1
        self.assertTrue(
            checked,
            "%s: no `hval{k}` with an `hmem{k}` predecessor was found, so this "
            "test checked nothing.  Pick an example with a register-only step "
            "that emits both facts." % filename)

    def test_early_ret(self):
        self._check("early_ret.mojo")

    def test_wide_expr(self):
        self._check("wide_expr.mojo")

    def test_list_literal_index(self):
        self._check("list_literal_index.mojo")


class TestHmemProofsAreCheap(unittest.TestCase):
    """Register-only `hmem{k}` proofs must use `simp only [_MEM_LEMMAS]`.

    Root cause of FORMAL_x86_endtoend_memory_ceiling: before the fix each
    register-only step proved `hmem{k+1}` with a broad `try simp [` over
    `_MEM_LEMMAS + _WRAPPER_DEFS + _WRAPPER_PROJECTIONS` (~23 lemmas), which
    makes Lean re-normalise the whole `mem_write_bytes` `ite` chain at every
    level and peak at 6-7 GB against the `-M 6144` ceiling, never elaborating.

    The fix collapsed it to `rw [hs{k+1}]; all_goals first | rfl | simp only
    [_MEM_LEMMAS]` (8 `.mem`-projection lemmas), dropping the per-hmem simp set
    and using `simp only`.  The register-only memory-invariance is now one named
    fact per FORM (`x86_mem_fact_<form>`, proved once with the `_MEM_LEMMAS`
    simp), and each `hmem{k}` is a one-line application of its form's fact: the
    per-step proof carries no `simp` at all.  This test reads the emitted proof
    text (it does not build or run Lean) and asserts each `have hmem{k}` block
    rewrites by `hs{k}` and applies a named fact, with no broad simp and no
    wrapper set.  The shape is pinned exactly by
    `test_formal_x86_endtoend_hmem_named_once.py`.

    Fails before the fix (still `try simp [...]`), passes after.
    """

    MEMORY_CEILING_EXAMPLES = (
        "early_ret.mojo",
        "wide_expr.mojo",
        "list_literal_index.mojo",
    )

    def _check(self, filename):
        path = os.path.join(E.HERE, "examples", filename)
        text = E.emit_terminates(path)
        lines = text.splitlines()
        checked = 0
        for i, line in enumerate(lines):
            m = re.match(r"\s*have hmem(\d+) : .*\.mem = .*\.mem := by", line)
            if not m:
                continue
            k = int(m.group(1))
            # The next proof lines should be the cheap form:
            #   rw [hs{k}]
            #   all_goals exact x86_mem_fact_<form> _ _ ...
            # and must NOT pull in the full wrapper-def/projection set.
            body = []
            for j in range(i + 1, min(i + 4, len(lines))):
                # The sequential emitter places this step's
                # `rw [x86_exec_go_exit_step …]` immediately after the hmem
                # block (and its `clear`), so the proof ends there as surely
                # as at the next `have`.  Match the prefix, not a trailing
                # space: the line is `rw [x86_exec_go_exit_step …]`.
                if re.match(r"\s*(?:(?:have|obtain|exact|apply|theorem) "
                            r"|rw \[x86_exec)", lines[j]):
                    break
                body.append(lines[j])
            blob = "\n".join(body)
            self.assertIn("rw [hs%d]" % (k), blob,
                          "%s: hmem%d proof does not rewrite by hs%d\n%s"
                          % (filename, k, k, blob))
            self.assertIn("exact x86_mem_fact_", blob,
                          "%s: hmem%d proof should apply its form's named "
                          "memory fact\n%s" % (filename, k, blob))
            self.assertNotIn("simp", blob,
                             "%s: hmem%d proof should be a fact application, "
                             "not a simp\n%s" % (filename, k, blob))
            self.assertNotIn("x86_get_reg, x86_set_reg, x86_set_xmm, x86_mem_addr",
                             blob,
                             "%s: hmem%d proof carries the full wrapper set; it "
                             "should only need _MEM_LEMMAS for .mem projection\n%s"
                             % (filename, k, blob))
            self.assertNotIn("x86_set_reg_mem", blob,
                             "%s: hmem%d proof re-lists _MEM_LEMMAS; the named "
                             "fact owns that proof\n%s" % (filename, k, blob))
            checked += 1
        self.assertTrue(
            checked,
            "%s: no hmem facts found" % filename)

    def test_early_ret(self):
        self._check("early_ret.mojo")

    def test_wide_expr(self):
        self._check("wide_expr.mojo")

    def test_list_literal_index(self):
        self._check("list_literal_index.mojo")


class TestGeneratedStepTypesAreInferred(unittest.TestCase):
    """The successor `hs{k+1}` and `hstep{k}` of a register-only step are typed
    by the lemma, not re-spelled from the generator's own successor string.

    A record update can elaborate to a different term shape in the lemma's
    `.olean` than in the generated source (`have __src` vs `let __src`), and
    Lean compares elaborated types, so the spelled-out `: nxt = succ` form
    mismatched on `list_literal_index`.  This pins the inferred form, and the
    raised `maxHeartbeats` the same change carries, against regression.

    Fails before the fix (a spelled-out `have hs{k} : nxt = succ := by` /
    `have hstep{k} : … :=` was emitted), passes after.
    """

    def _text(self):
        return E.emit_terminates(os.path.join(E.HERE, "examples",
                                              "list_literal_index.mojo"))

    def test_heartbeats_raised_for_generated_proofs(self):
        """The command budget is priced from the chain it carries.

        `maxHeartbeats` is per command and the `terminates` theorem is one
        command, so the file's own `set_option` is
        `_HEARTBEAT_LIMIT * (units + 2)` where `units` is the emitted step count
        over `_HEARTBEAT_CHUNK` -- a budget that scales with the chain.  A flat
        constant is the bug: `list_literal_index` exhausted 20,000,000 at step
        89 of 98 (see `test_formal_x86_endtoend_heartbeat_chunks.py`, the
        behavioural half).
        """
        text = self._text()
        code, info, insns, shapes = E._plan(
            os.path.join(E.HERE, "examples", "list_literal_index.mojo"))
        root = E._tree(code, info, shapes)
        steps = sum(len(p) for p in E._paths(root))
        units = -(-steps // E._HEARTBEAT_CHUNK)
        budget = E._HEARTBEAT_LIMIT * (units + 2)
        self.assertGreater(units, 1,
                           "list_literal_index is longer than one heartbeat "
                           "unit, so its budget must be priced; got %d" % units)
        self.assertIn("set_option maxHeartbeats %d" % budget, text,
                      "the command's own budget must be the sum of its %d units "
                      "plus two of headroom" % units)
        self.assertGreater(budget, E._HEARTBEAT_LIMIT,
                           "the priced budget must exceed the flat constant the "
                           "pre-fix text carried")
        self.assertNotIn("withCurrHeartbeats", text,
                         "a per-chunk counter reset is NOT a bound: a "
                         "`tacticSeq` argument nests, so the outermost reset "
                         "still pays for the whole chain (measured; see "
                         "`_HEARTBEAT_CHUNK`)")

    def test_hs_is_inferred_not_spelled(self):
        typed = [line for line in self._text().split("\n")
                 if re.match(r"\s*have hs\d+ : .* = .* := by\s*$", line)]
        self.assertEqual(typed, [],
                         "a `have hs{k} : nxt = succ := by` line re-spells the "
                         "successor instead of inferring it from `hstep{k}`:\n  "
                         + "\n  ".join(typed[:3]))
        inferred = [line for line in self._text().split("\n")
                    if re.match(r"\s*have hs\d+ := by\s*$", line)]
        self.assertTrue(inferred, "no inferred `have hs{k} := by` was emitted")


class TestCorpusUsesPerProofCeiling(unittest.TestCase):
    """The corpus' own Lean invocation must carry `PROOF_MEMORY_MB`'s ceiling.

    Bug: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3
    (prerequisite (b) of its fit decision; the same root cause its split
    part3-part3-part2 names: the per-proof ceiling line recorded that
    `formal/x86_64_endtoend_test.py` reaches `lean` through the
    `check_proof_cached` path -- it does not).

    `_run_lean` writes the emitted proof to a TEMP file and called
    `formal.lean.run_lean` directly with no `mem_mb`, so `lean_flags` returned
    `LEAN_MEMORY_MB` for EVERY case and the table cannot move a single corpus
    verdict.  Every `-M` case the `formal-x86-endtoend` marker names is
    therefore unaffected by an entry, which is why the count-reconciliation
    line (`...part4-part1-part3-part3`) waits for a verdict no entry can move.

    The fix: `_run_lean` takes the CASE's example path and resolves the ceiling
    through the one table lookup, `formal.lean.proof_memory_mb_for_stem`.

    Fails before the fix (`_run_lean` accepted the text only and passed no
    `mem_mb`, so the call raises TypeError / records `None`), passes after.
    Adapted to the current tree (the `bigbody_proof` entry and
    `entry_ceiling_mb` are present; neither changes this locus).
    """

    def setUp(self):
        self.calls = []
        self._table = dict(E.L.PROOF_MEMORY_MB)
        self.addCleanup(self._restore_table)
        # No Lean process is started: both seams the run would cross are faked.
        self.addCleanup(setattr, E, "ensure_lean_ready", E.ensure_lean_ready)
        E.ensure_lean_ready = lambda: None
        self.addCleanup(setattr, E.L, "run_lean", E.L.run_lean)
        E.L.run_lean = self._capture

    def _restore_table(self):
        E.L.PROOF_MEMORY_MB.clear()
        E.L.PROOF_MEMORY_MB.update(self._table)

    def _capture(self, lean, args, cwd=None, env=None, wall_s=None,
                 cpu_s=None, mem_mb=None, heartbeats=None, threads=None):
        self.calls.append(mem_mb)
        return E.L.LeanRun(0, "", "", None, 0.0, 0.0, 0, 0)

    def _example(self, filename):
        return os.path.join(E.HERE, "examples", filename)

    def test_table_entry_reaches_the_terminates_run(self):
        E.L.PROOF_MEMORY_MB["early_ret"] = 8192
        E._run_lean("theorem t : True := by trivial\n",
                    self._example("early_ret.mojo"))
        self.assertEqual(
            self.calls, [8192],
            "the corpus' terminates run must carry the example's table "
            "ceiling; got %r" % (self.calls,))

    def test_absent_stem_keeps_the_corpus_default(self):
        E.L.PROOF_MEMORY_MB.pop("early_ret", None)
        E._run_lean("theorem t : True := by trivial\n",
                    self._example("early_ret.mojo"))
        self.assertEqual(
            self.calls, [E.L.LEAN_MEMORY_MB],
            "an example with no entry must stay at LEAN_MEMORY_MB; got %r"
            % (self.calls,))

    def test_a_synthetic_proof_keeps_the_corpus_default(self):
        # A text a test assembles belongs to no corpus case: no stem to look up.
        E._run_lean("theorem t : True := by trivial\n")
        self.assertEqual(self.calls, [None],
                         "a call with no source path passes no mem_mb, so "
                         "lean_flags uses LEAN_MEMORY_MB; got %r"
                         % (self.calls,))

    def test_the_corpus_passes_the_case_at_both_call_sites(self):
        # The regression this pins is SILENT: `_run_lean(text)` still works
        # (the parameter is optional for synthetic callers) and quietly runs
        # the proof at 6144. So name the two corpus call sites here.
        src = inspect.getsource(E.main)
        self.assertIn("_run_lean(text, t)", src,
                      "main's terminates run must pass the example to "
                      "_run_lean, or the ceiling is never looked up")
        check_src = inspect.getsource(E._check)
        self.assertIn("_run_lean(emit(path, expected), path)", check_src,
                      "_check's value run must pass the example to _run_lean")

    def test_value_theorem_run_uses_the_same_ceiling(self):
        E.L.PROOF_MEMORY_MB["early_ret"] = 8192
        self.addCleanup(setattr, E, "emit", E.emit)
        E.emit = lambda path, expected: "theorem t : True := by trivial\n"
        E._check(self._example("early_ret.mojo"), 42)
        self.assertEqual(
            self.calls, [8192],
            "the value theorem is the same example's proof and must get the "
            "same ceiling; got %r" % (self.calls,))

    def _drive_main_terminates(self, stem):
        """`main()` over one example with build, run and Lean all faked.

        The faked binary exits 999, outside the `0..255` range in which `main`
        states a value theorem, so the run goes straight to the terminates
        theorem -- the call site under test -- and the one Lean invocation is
        the one `setUp`'s fake records.
        """
        self.addCleanup(setattr, E, "LEAN_BIN", E.LEAN_BIN)
        self.addCleanup(setattr, E.B, "compile_formal", E.B.compile_formal)
        self.addCleanup(setattr, E, "emit_terminates", E.emit_terminates)
        self.addCleanup(setattr, E, "admitted_facts", E.admitted_facts)
        self.addCleanup(setattr, E, "run_captured", E.run_captured)
        E.LEAN_BIN = "lean"
        E.B.compile_formal = lambda path, prove=False, check=False, arch=None: {
            "path": path}
        E.emit_terminates = lambda path, chain_block=None, **kw: (
            "theorem t : True := by trivial\n")
        E.admitted_facts = lambda text: []
        E.run_captured = lambda *a, **kw: type(
            "_Ran", (), {"returncode": 999})()
        E.main(["x86_64_endtoend_test.py", self._example(stem + ".mojo")])

    def test_main_terminates_theorem_uses_the_example_stem(self):
        """`main`'s terminates call site passes the example's stem.

        The source-text test above names `_run_lean(text, t)`; this one drives
        the branch, so dropping the stem there fails at runtime rather than
        only as a changed string.
        """
        E.L.PROOF_MEMORY_MB["early_ret"] = 8192
        self._drive_main_terminates("early_ret")
        self.assertEqual(
            self.calls, [8192],
            "main's terminates theorem must carry the example's table "
            "ceiling; got %r" % (self.calls,))

    def test_main_terminates_theorem_keeps_default_for_unmeasured(self):
        E.L.PROOF_MEMORY_MB.pop("early_ret", None)
        self._drive_main_terminates("early_ret")
        self.assertEqual(
            self.calls, [E.L.LEAN_MEMORY_MB],
            "an unmeasured example's terminates proof must stay at "
            "LEAN_MEMORY_MB; got %r" % (self.calls,))

    def test_input_independence_probe_keeps_the_corpus_default(self):
        """The probe is a third Lean invocation and asks for no table ceiling.

        `_probe_input_independent` elaborates its own tiny `native_decide` text,
        not the stem's measured proof, so even a measured stem's probe must
        keep the corpus default.
        """
        E.L.PROOF_MEMORY_MB["early_ret"] = 8192
        saved = E.B.compile_formal
        self.addCleanup(setattr, E.B, "compile_formal", saved)
        E.B.compile_formal = lambda path, prove=False, check=False, arch=None: {
            "code": b"\x90\xc3",
            "info": {"func_offset": 0, "base_addr": 0}}
        E._probe_input_independent(self._example("early_ret.mojo"))
        self.assertEqual(
            self.calls, [None],
            "the input-independence probe must not claim a table ceiling; "
            "got %r" % (self.calls,))


if __name__ == "__main__":
    unittest.main()
