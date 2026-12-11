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

    def _current_text_sha(self, stem):
        """The fingerprint of the text the CURRENT emitter produces for `stem`.

        Regenerated through the harness's own `_generate`, so this test
        compares against the same code path that produced the record's
        fingerprint. It runs clang (the image build `_plan` needs) but NO
        Lean.
        """
        import measure_proof_peaks as M
        _, _, text = M._generate(stem)
        return M.text_sha256(text)

    def _check_record_fresh(self, stem, rec):
        """One freshness verdict: the record's fingerprint IS the current text's.

        Shared by each stem's real-record test and its synthetic-record test
        (`wide_expr`, `bigbody_proof`) so all of them exercise the one
        comparison.
        """
        self.assertIn(
            "text_sha256", rec,
            "the %s record carries no text_sha256: it was measured "
            "before the harness fingerprinted the text it measured, so its "
            "peak says nothing about the current emission. Re-measure with "
            "`python3 tools/measure_proof_peaks.py %s` (alone, under "
            "memslot)." % (stem, stem))
        current = self._current_text_sha(stem)
        self.assertEqual(
            rec["text_sha256"], current,
            "the %s record measured DIFFERENT proof text than the "
            "current emitter produces (record %s, current %s): its peak is "
            "stale however recent its ran_at. Re-measure with `python3 "
            "tools/measure_proof_peaks.py %s` (alone, under memslot)."
            % (stem, rec["text_sha256"], current, stem))

    def test_wide_expr_record_is_fresh(self):
        """Bug FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.

        The record's peak must describe the text the CURRENT emitter produces,
        or it says nothing about the current emission. It used to be checked
        by `ran_at` alone -- and `ran_at` is stamped when the record is
        WRITTEN, while the proof text is generated when the run STARTS: a run
        that began before a text change and finished after it records a stale
        peak that passes any `ran_at` check. That is not hypothetical: the
        record this test first passed on (ran_at 2026-12-10T11:57:13Z, wall
        5641.98 s, so started 10:23:11Z) was measured before either Decision
        B split commit (253aeeff2 10:42:13Z, 554be63ef 11:45:33Z), on a tree
        with no `CHAIN_BLOCK` at all. Freshness is now the record's
        `text_sha256` equaling the sha256 of the text regenerated here. A red
        result means the record is stale and the re-measurement has not been
        committed yet -- the doc's "Done when" names exactly that moment.
        """
        record = self._record()
        self.assertIn("wide_expr", record,
                      "formal/proof_memory_peaks.json has no wide_expr record")
        self._check_record_fresh("wide_expr", record["wide_expr"])

    def test_freshness_accepts_a_record_of_the_current_text(self):
        """The check's other direction: a record carrying the current text's
        fingerprint passes. The real record is stale until the re-measurement
        is committed (test_wide_expr_record_is_fresh says so); this proves the
        check accepts what it should, not merely that it rejects staleness."""
        record = self._record()
        rec = dict(record["wide_expr"])
        rec["text_sha256"] = self._current_text_sha("wide_expr")
        self._check_record_fresh("wide_expr", rec)

    def test_bigbody_record_is_fresh(self):
        """Bug FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.

        The `bigbody_proof` record must exist and its peak must describe the
        text the CURRENT emitter produces, mirroring
        `test_wide_expr_record_is_fresh`. RED until the record is measured
        and committed: the measurement is one heavy Lean run
        (`python3 tools/measure_proof_peaks.py bigbody_proof`, alone, under
        memslot) for the integrator, and it must happen AFTER the
        frame-carry sibling part lands, because that change alters the
        generated text -- a peak measured before it would carry a stale
        fingerprint and this test would (correctly) reject it. The record
        must come from the harness, never hand-written: its peak is read
        from the wrapper's printed peak line, and a wall-killed or
        peak-less run records nothing.
        """
        record = self._record()
        self.assertIn(
            "bigbody_proof", record,
            "formal/proof_memory_peaks.json has no bigbody_proof record; "
            "measure it with `python3 tools/measure_proof_peaks.py "
            "bigbody_proof` (alone, under memslot) once the frame-carry "
            "sibling has landed, so the fingerprint is the text measured.")
        self._check_record_fresh("bigbody_proof", record["bigbody_proof"])

    def test_bigbody_freshness_accepts_a_record_of_the_current_text(self):
        """The bigbody check's other direction, mirroring the wide_expr one:
        a synthetic record carrying the current text's fingerprint passes
        `_check_record_fresh`. The real record is absent until the heavy
        measurement is committed (test_bigbody_record_is_fresh says so);
        this proves the red above is the missing record, not a broken
        comparison."""
        rec = {"text_sha256": self._current_text_sha("bigbody_proof")}
        self._check_record_fresh("bigbody_proof", rec)

    def test_bigbody_ceiling_matches_policy(self):
        """Bug FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.

        `bigbody_proof` is the generated `bigbody` proof whose measured peak
        decides its `-M`. Until its record is committed (part 2-part2) this is
        RED on purpose: `proof_memory_mb("bigbody_proof.lean")` silently
        resolves to the corpus default 6144, and a ceiling that fires there is
        misread as "the checker ran out". When the record exists, the table
        entry must equal `proof_ceiling_mb(peak)`, or the stem must be absent
        when that ceiling exceeds `CEILING_MAX_MB`, and the resolver must agree
        with the table either way.
        """
        record = self._record()
        self.assertIn(
            "bigbody_proof", record,
            "formal/proof_memory_peaks.json has no bigbody_proof record; part "
            "2-part2 must measure it (tools/measure_proof_peaks.py "
            "bigbody_proof, alone, under memslot) before this can pass.")
        peak = record["bigbody_proof"]["peak_rss_mb"]
        ceiling = L.proof_ceiling_mb(peak)
        if ceiling is None:
            self.assertNotIn(
                "bigbody_proof", L.PROOF_MEMORY_MB,
                "bigbody_proof needs more than %d MB (peak %d MB); it must "
                "stay out of the table" % (L.CEILING_MAX_MB, peak))
            self.assertEqual(L.proof_memory_mb("bigbody_proof.lean"),
                             L.LEAN_MEMORY_MB)
        else:
            self.assertEqual(
                L.PROOF_MEMORY_MB.get("bigbody_proof"), ceiling,
                "PROOF_MEMORY_MB['bigbody_proof'] is %r, expected %d (peak "
                "%d MB * %.2f, ceil_to_512, floor %d)"
                % (L.PROOF_MEMORY_MB.get("bigbody_proof"), ceiling, peak,
                   L.CEILING_MARGIN, L.LEAN_MEMORY_MB))
            self.assertEqual(L.proof_memory_mb("bigbody_proof.lean"), ceiling)

    def test_bigbody_registration_boundary(self):
        """The exact peak at which `bigbody_proof`'s registration flips.

        This part's whole decision is `proof_ceiling_mb(peak)`: at 6554 MB the
        policy yields 8192, so the table must carry the entry; at 6555 MB the
        1.25 margin pushes the needed ceiling past `CEILING_MAX_MB` and the stem
        must stay out. Pinned here because the eventual measurement's line is
        read off this threshold, and a change to `CEILING_MARGIN` or the
        rounding moves it without touching the measurement. Pure Python.
        """
        self.assertEqual(L.proof_ceiling_mb(6554), 8192)
        self.assertIsNone(L.proof_ceiling_mb(6555))
        # An 8 GB memcap breach (the wrapper's own ceiling) records 8192 MB,
        # which is already past the fit line: that outcome stays out too.
        self.assertIsNone(L.proof_ceiling_mb(8192))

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


class TestMeasureHarnessStems(unittest.TestCase):
    """`tools/measure_proof_peaks.py` measures the bridge-lane `bigbody_proof`.

    Bug: the peak harness cannot measure the bridge-lane `bigbody_proof`.

    The harness knew only the three x86-64 endtoend stems, so the arm64 bridge
    proof `bigbody_proof` (generated by the bridge lane's
    `formal.bridge_proof.generate_proof`) could not be measured at all. The
    fix adds it as a stem that routes through that ONE shared generator, and
    this test pins the routing without starting Lean.
    """

    def test_bigbody_stem_is_measurable_through_bridge_lane(self):
        import contextlib
        import io
        from unittest import mock

        import measure_proof_peaks as M
        import formal.bridge_proof as BP

        self.assertIn("bigbody_proof", M.STEMS)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(M.main(["--dry-run", "bigbody_proof"]), 0)
        lines = [l for l in buf.getvalue().splitlines()
                 if l.startswith("bigbody_proof:")]
        self.assertEqual(len(lines), 1, buf.getvalue())
        self.assertIn("--gb 8", lines[0])
        self.assertIn("-M 8192", lines[0])

        real = BP.generate_proof
        with mock.patch.object(BP, "generate_proof", wraps=real) as spy:
            _ready, _lean_path, text = M._generate("bigbody_proof")
        self.assertTrue(spy.called,
                        "the harness must generate bigbody_proof through "
                        "formal.bridge_proof.generate_proof, not a copy of it")
        self.assertTrue(text.strip(), "the bridge-lane text is empty")
        # The file is `bigbody_proof.lean`; the proof inside it carries the
        # bridge's own theorem and the bigbody model, not a theorem named after
        # the file, so those are what identify the program.
        self.assertIn("theorem eval_eq_mojo", text)
        self.assertIn("def bigbody_go", text)


if __name__ == "__main__":
    unittest.main()