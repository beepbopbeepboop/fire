#!/usr/bin/env python3
"""Regression: per-proof `-M` ceiling via PROOF_MEMORY_MB.

Bug: FORMAL_x86_endtoend_memory_ceiling-part1

Every generated proof was checked under the single corpus ceiling
`formal.lean.LEAN_MEMORY_MB = 6144`; there was no way to give one memory-ceiling
proof (`wide_expr`, `wide_recv`, `list_literal_index`) its own `-M` without
raising the default for everyone.

The fix: one table `PROOF_MEMORY_MB` (example stem -> MB) plus the ONE resolver
`proof_memory_mb(proof_path)`, which every `mem_mb is None` path consults.

The test monkeypatches `formal.lean.run_lean` so NO Lean process is started; it
records the argv `run_lean` is called with (reconstructed from `lean_flags`).  It
fails on the pre-fix code (`proof_memory_mb` and `PROOF_MEMORY_MB` absent) and
passes after.
"""
import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

from formal import lean as L

#: Author date of the last commit that landed the parent doc's part-2/part-3
#: cost reductions in `formal/x86_64_endtoend_test.py` (`c8dc72f59`, the LAND
#: of part 2; part 3 is `0208a889b`, earlier the same day).  A fresh peak for
#: `list_literal_index` must be measured AFTER this, or it describes the proof
#: text that existed before the reductions and says nothing about the one that
#: has to fit.  Author date rather than committer date, so a rebase or a
#: cherry-pick keeps the date the work was done.
COST_REDUCTION_LANDED = "2026-12-09T03:09:56+00:00"


class TestPerProofMemoryCeiling(unittest.TestCase):
    """The per-proof `-M` ceiling mechanism."""

    def setUp(self):
        self.lib_dir = tempfile.mkdtemp(prefix="ppm-lib-")
        self.proof_dir = tempfile.mkdtemp(prefix="ppm-p-")
        # proof_memory_mb keys on the basename's stem, so name the file wide_expr.
        self.proof_path = os.path.join(self.proof_dir, "wide_expr.lean")
        with open(self.proof_path, "w") as f:
            f.write("theorem t : 1 = 1 := by trivial\n")
        # Start every test from an empty table, restored afterwards.
        self.addCleanup(self._restore_table, dict(L.PROOF_MEMORY_MB))
        L.PROOF_MEMORY_MB.clear()
        # Intercept run_lean so Lean is never started; record what it receives.
        self.calls = []
        self.addCleanup(setattr, L, "run_lean", L.run_lean)
        L.run_lean = self._fake_run_lean

    def tearDown(self):
        shutil.rmtree(self.proof_dir, ignore_errors=True)
        shutil.rmtree(self.lib_dir, ignore_errors=True)

    def _restore_table(self, saved):
        L.PROOF_MEMORY_MB.clear()
        L.PROOF_MEMORY_MB.update(saved)

    def _fake_run_lean(self, lean, args, cwd=None, env=None, wall_s=None,
                       cpu_s=None, mem_mb=None, heartbeats=None, threads=None):
        argv = ([lean]
                + L.lean_flags(mem_mb, heartbeats, threads)
                + [str(a) for a in args])
        self.calls.append({"args": [str(a) for a in args], "mem_mb": mem_mb,
                           "argv": argv})
        return L.LeanRun(0, "", "", None, 0.0, 0.0, 0, 0)

    def _proof_call(self):
        """The single run_lean call for the proof file (not any --version probe)."""
        proof_calls = [c for c in self.calls if c["args"] != ["--version"]]
        self.assertEqual(len(proof_calls), 1,
                         "expected exactly one proof run_lean call, got %r"
                         % (self.calls,))
        return proof_calls[0]

    # ------------------------------------------------------------------
    # (a)/(b) a stem present in the table is passed as -M to lean
    # ------------------------------------------------------------------

    def test_present_stem_records_raised_mem_in_argv(self):
        L.PROOF_MEMORY_MB["wide_expr"] = 8192
        L._run_lean(self.proof_path, self.lib_dir, "lean", 10.0, 10.0)
        call = self._proof_call()
        self.assertEqual(call["mem_mb"], 8192)
        self.assertIn("-M", call["argv"])
        self.assertEqual(call["argv"][call["argv"].index("-M") + 1], "8192",
                         "argv must carry `-M 8192`: %r" % (call["argv"],))

    # ------------------------------------------------------------------
    # (c) an absent stem falls back to LEAN_MEMORY_MB (6144)
    # ------------------------------------------------------------------

    def test_absent_stem_records_corpus_default(self):
        L.PROOF_MEMORY_MB.pop("wide_expr", None)
        L._run_lean(self.proof_path, self.lib_dir, "lean", 10.0, 10.0)
        call = self._proof_call()
        self.assertEqual(call["mem_mb"], L.LEAN_MEMORY_MB)
        self.assertEqual(call["argv"][call["argv"].index("-M") + 1], "6144",
                         "argv must carry `-M 6144`: %r" % (call["argv"],))

    # ------------------------------------------------------------------
    # (d) an explicit mem_mb still wins over the table
    # ------------------------------------------------------------------

    def test_explicit_mem_mb_overrides_table(self):
        L.PROOF_MEMORY_MB["wide_expr"] = 8192
        L._run_lean(self.proof_path, self.lib_dir, "lean", 10.0, 10.0,
                    mem_mb=4096)
        call = self._proof_call()
        self.assertEqual(call["mem_mb"], 4096)
        self.assertEqual(call["argv"][call["argv"].index("-M") + 1], "4096",
                         "an explicit mem_mb must override the table: %r"
                         % (call["argv"],))

    # ------------------------------------------------------------------
    # (e) the verdict key changes with the ceiling for the same proof bytes
    # ------------------------------------------------------------------

    def test_proof_verdict_key_changes_with_ceiling(self):
        # Explicit 6144 vs 8192 on identical proof bytes.
        k_6144 = L.proof_verdict_key(self.proof_path, self.lib_dir, "lean",
                                     mem_mb=6144)
        k_8192 = L.proof_verdict_key(self.proof_path, self.lib_dir, "lean",
                                     mem_mb=8192)
        self.assertNotEqual(k_6144, k_8192,
                            "proof_verdict_key must differ between 6144 and 8192")
        # And the table drives the default: 8192 under the entry, 6144 unpatched.
        L.PROOF_MEMORY_MB["wide_expr"] = 8192
        k_table = L.proof_verdict_key(self.proof_path, self.lib_dir, "lean")
        self.assertEqual(k_table, k_8192,
                         "the table entry must key exactly like an explicit 8192")
        L.PROOF_MEMORY_MB.clear()
        k_default = L.proof_verdict_key(self.proof_path, self.lib_dir, "lean")
        self.assertEqual(k_default, k_6144,
                         "an absent stem must key exactly like an explicit 6144")


class TestMemoryCeilingTableMatchesRecord(unittest.TestCase):
    """Part 3's test: PROOF_MEMORY_MB matches the measured peaks record.

    Loads `formal/proof_memory_peaks.json`; if the file is absent the test
    FAILS with a message naming part 2 (it must not skip, since a skip would
    hide the missing measurement). For each stem in the record, asserts
    `PROOF_MEMORY_MB[stem] == ceil_to_512(peak_rss_mb * CEILING_MARGIN)` when
    the peak fits under `CEILING_MAX_MB`, and that the stem is absent from the
    table otherwise. Asserts `proof_memory_mb` returns the table value for each
    stem in the table and `LEAN_MEMORY_MB` for a stem that is not.

    Touches no Lean: the table and resolver are pure Python.
    """

    def _record(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "formal", "proof_memory_peaks.json")
        if not os.path.exists(path):
            self.fail(
                "formal/proof_memory_peaks.json is absent; part 2 never "
                "recorded the peaks (part 3's test cannot run)."
            )
        with open(path) as f:
            return json.load(f)

    def test_ceil_to_512_rounds_up(self):
        """The ceil_to_512 rule: round up to the next whole 512 MB step."""
        self.assertEqual(L.ceil_to_512(5000), 5120)
        self.assertEqual(L.ceil_to_512(5120), 5120)
        self.assertEqual(L.ceil_to_512(5121), 5632)
        # margin and floor: 1.25 and LEAN_MEMORY_MB (6144)
        self.assertEqual(L.CEILING_MARGIN, 1.25)
        self.assertEqual(L.proof_ceiling_mb(1), L.LEAN_MEMORY_MB)
        self.assertIsNone(L.proof_ceiling_mb(10**9))

    def test_table_matches_the_measured_peaks(self):
        record = self._record()
        self.assertTrue(record, "the peaks record is empty")
        for stem, rec in sorted(record.items()):
            peak = rec["peak_rss_mb"]
            ceiling = L.proof_ceiling_mb(peak)
            if ceiling is None:
                # Peak needs > 8192 MB: stem must be absent from the table
                self.assertNotIn(stem, L.PROOF_MEMORY_MB,
                                 "%s needs > %d MB (peak %d MB); it must stay "
                                 "out of the table"
                                 % (stem, L.CEILING_MAX_MB, peak))
            else:
                self.assertEqual(L.PROOF_MEMORY_MB[stem], ceiling,
                                 "%s: PROOF_MEMORY_MB[%s] is %r, expected %d "
                                 "(peak %d MB * %.2f, ceil_to_512, floor %d)"
                                 % (stem, stem,
                                    L.PROOF_MEMORY_MB.get(stem), ceiling,
                                    peak, L.CEILING_MARGIN, L.LEAN_MEMORY_MB))

    def test_wide_expr_record_is_fresh(self):
        """Bug FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.

        The `wide_expr` record predates the part 2/part 3 cost reductions
        (one named memory-invariance fact per register-only form, and named
        peel facts) that change the generated proof text, so its peak says
        nothing about the current emission. The threshold is the author
        date of the top commit of
        `git log --oneline -- formal/x86_64_endtoend_test.py` at the time
        this test was written: c8dc72f59 ("LAND part 2: name each distinct
        peel fact once"), 2026-12-08T19:09:56-08:00, which carries part 3
        (0208a889b, 2026-12-08T16:45:43-08:00) on its master parent. The
        record passes only once `wide_expr` has been re-measured after
        that commit (`python3 tools/measure_proof_peaks.py wide_expr`).
        """
        record = self._record()
        self.assertIn("wide_expr", record,
                      "formal/proof_memory_peaks.json has no wide_expr record")
        ran_at_raw = record["wide_expr"]["ran_at"]
        ran_at = datetime.datetime.fromisoformat(
            ran_at_raw.replace("Z", "+00:00"))
        if ran_at.tzinfo is None:
            ran_at = ran_at.replace(tzinfo=datetime.timezone.utc)
        stale_before = datetime.datetime(
            2026, 12, 9, 3, 9, 56, tzinfo=datetime.timezone.utc)
        self.assertGreater(
            ran_at, stale_before,
            "wide_expr record ran_at %s predates the part 2/3 cost "
            "reduction (c8dc72f59, 2026-12-09T03:09:56+00:00); re-measure "
            "with `python3 tools/measure_proof_peaks.py wide_expr`"
            % ran_at_raw)

    def test_list_literal_index_record_is_fresh(self):
        """The `list_literal_index` peak must post-date the cost reductions.

        A stale record still passes `test_table_matches_the_measured_peaks`,
        because that test only checks the table against whatever numbers the
        record holds; it cannot tell whether the measurement describes the
        post-reduction proof text. The 2026-11-24 record (peak 6963 MB) predates
        the part-2/part-3 cost reductions, so it must be replaced by
        `python3 tools/measure_proof_peaks.py list_literal_index` before the
        stem can be judged for `PROOF_MEMORY_MB`.
        """
        record = self._record()
        self.assertIn("list_literal_index", record,
                      "formal/proof_memory_peaks.json has no "
                      "list_literal_index record")
        ran_at = datetime.datetime.fromisoformat(
            record["list_literal_index"]["ran_at"].replace("Z", "+00:00"))
        if ran_at.tzinfo is None:
            ran_at = ran_at.replace(tzinfo=datetime.timezone.utc)
        landed = datetime.datetime.fromisoformat(COST_REDUCTION_LANDED)
        self.assertGreater(
            ran_at, landed,
            "list_literal_index: the recorded peak was measured %s, which is "
            "not after the part-2/part-3 cost reductions landed (%s); re-run "
            "`python3 tools/measure_proof_peaks.py list_literal_index`"
            % (ran_at.isoformat(), landed.isoformat()))

    def test_resolver_reads_the_table(self):
        record = self._record()
        for stem, rec in sorted(record.items()):
            peak = rec["peak_rss_mb"]
            ceiling = L.proof_ceiling_mb(peak)
            if ceiling is None:
                # Over the 8192 MB ceiling: the stem stays out of the table and
                # the resolver falls back to the corpus default.
                self.assertNotIn(stem, L.PROOF_MEMORY_MB,
                                 "%s stayed out of the table by design" % stem)
                self.assertEqual(L.proof_memory_mb(stem + ".lean"),
                                 L.LEAN_MEMORY_MB)
            else:
                self.assertEqual(L.proof_memory_mb(stem + ".lean"),
                                 L.PROOF_MEMORY_MB[stem])
        # Stem not in the record: resolves to default 6144
        self.assertEqual(L.proof_memory_mb("some_other_proof.lean"),
                         L.LEAN_MEMORY_MB)


if __name__ == "__main__":
    unittest.main()