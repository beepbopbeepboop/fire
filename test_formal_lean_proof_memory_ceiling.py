#!/usr/bin/env python3
"""Regression: per-proof `-M` ceiling via PROOF_MEMORY_MB.

Bug: FORMAL_x86_endtoend_memory_ceiling-part1

Every generated proof was checked under the single corpus ceiling
`formal.lean.LEAN_MEMORY_MB = 6144`; there was no way to give one memory-ceiling
proof (`wide_expr`, `wide_recv`, `list_literal_index`) its own `-M` without
raising the default for everyone.

The fix: one table `PROOF_MEMORY_MB` (example stem -> MB) plus the ONE lookup,
`proof_memory_mb_for_stem(stem)`, reached as `proof_memory_mb(proof_path)` for a
proof FILE and directly by stem for a caller holding proof TEXT (the x86
end-to-end corpus, prerequisite (b) of
FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3); every
`mem_mb is None` path consults it.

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

#: The hcnt{k} shift-count fix (commit 28050468c, "a shift step's successor
#: carries its literal count") landed 2026-12-10T13:18:23Z (05:18:23 -0800).
#: A `list_literal_index` record must postdate it: the stale record (ran_at
#: 2026-12-10T13:17:45Z) was written 38 s before the fix commit and measured
#: the pre-fix text, so its peak says nothing about the post-fix emission.
LITERAL_FIX_COMMIT_UTC = datetime.datetime(
    2026, 12, 10, 13, 18, 23, tzinfo=datetime.timezone.utc)

#: The Lean error the pre-fix text produced on `decide` -- the whole reason
#: the `hcnt{k}` fix exists. A post-fix record whose run did not exit 0 must
#: name a DIFFERENT error (the fix landed, and the new error is its own bug);
#: a record naming this one says the fix did not land on the measured text.
FREE_VARIABLES_LEAN_ERROR = "Expected type must not contain free variables"


def _fit_line_mb():
    """The largest measured peak `proof_ceiling_mb` still registers.

    The fit line is where the policy's margin pushes the derived ceiling
    past `CEILING_MAX_MB`: at or below it a clean record backs an entry,
    above it the stem must stay out. DERIVED, not spelled: `proof_ceiling_mb`
    is monotone in the peak (a larger peak never derives a smaller ceiling,
    so the registering peaks are a prefix of the integers), which makes the
    line a binary search. A change to `CEILING_MARGIN` or `CEILING_MAX_MB`
    moves the line without touching any caller -- the hardcode it replaces
    (6554) went stale the moment the max moved, which is the drift this
    avoids (bug FORMAL_bigbody_proof_peak_over_per_proof_ceiling).
    """
    lo, hi = 0, L.CEILING_MAX_MB  # above the max, nothing registers
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if L.proof_ceiling_mb(mid) is None:
            hi = mid - 1
        else:
            lo = mid
    return lo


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
    # a memory refusal is asked again one thread at a time, same ceiling
    # ------------------------------------------------------------------

    def _refusing_run_lean(self, refuse_serial):
        def run(lean, args, **kw):
            self._fake_run_lean(lean, args, **kw)
            if kw.get("threads") == 1 and not refuse_serial:
                return L.LeanRun(0, "", "", None, 0.0, 0.0, 0, 0)
            return L.LeanRun(1, "p.lean:1:8: error: (kernel) excessive memory "
                             "consumption detected", "", None, 0.0, 0.0, 0, 0)
        return run

    def test_memory_refusal_is_retried_serially_under_the_same_ceiling(self):
        L.run_lean = self._refusing_run_lean(refuse_serial=False)
        ok = L._run_lean(self.proof_path, self.lib_dir, "lean", 10.0, 10.0)[0]
        self.assertTrue(ok)
        runs = [c["argv"] for c in self.calls if c["args"] != ["--version"]]
        self.assertEqual([a[a.index("-j") + 1] for a in runs],
                         [str(L.LEAN_THREADS), "1"])
        self.assertEqual({a[a.index("-M") + 1] for a in runs}, {"6144"})

    def test_serial_refusal_is_marked_and_only_that_one_replays(self):
        L.run_lean = self._refusing_run_lean(refuse_serial=True)
        ok, detail, _n, _x = L._run_lean(self.proof_path, self.lib_dir,
                                         "lean", 10.0, 10.0)
        self.assertFalse(ok)
        self.assertFalse(L._stale_memory_refusal(ok, detail))
        self.assertTrue(L._stale_memory_refusal(
            False, detail.replace(L.SERIAL_REFUSAL_MARK, "")))
        self.assertFalse(L._stale_memory_refusal(False, "error: type mismatch"))

    # ------------------------------------------------------------------
    # (e) the verdict key changes with the ceiling for the same proof bytes
    # ------------------------------------------------------------------

    def test_for_stem_resolver_is_the_one_table_lookup(self):
        # Prerequisite (b) pin: the corpus holds proof TEXT, not a file, so it
        # resolves by stem.  Both entry points must be the ONE dict lookup --
        # a second mapping here is how an entry gets read at one ceiling by
        # the file path and another by the corpus.
        L.PROOF_MEMORY_MB["wide_expr"] = 8192
        self.assertEqual(L.proof_memory_mb_for_stem("wide_expr"), 8192)
        self.assertEqual(L.proof_memory_mb_for_stem("wide_expr"),
                         L.proof_memory_mb(self.proof_path))
        self.assertEqual(L.proof_memory_mb_for_stem("wide_expr"),
                         L.proof_memory_mb("some/dir/wide_expr.lean"))
        L.PROOF_MEMORY_MB.pop("wide_expr", None)
        self.assertEqual(L.proof_memory_mb_for_stem("wide_expr"),
                         L.LEAN_MEMORY_MB)
        self.assertEqual(L.proof_memory_mb_for_stem("wide_expr"),
                         L.proof_memory_mb(self.proof_path))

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
    hide the missing measurement). For each stem in the record WHOSE RUN
    ELABORATED (`returncode` 0 -- a refused run's peak is how far Lean got
    before it died, not what the proof costs, so it backs no entry; see
    `_pinning_records`), asserts `PROOF_MEMORY_MB[stem] ==
    ceil_to_512(peak_rss_mb * CEILING_MARGIN)` when the peak fits under
    `CEILING_MAX_MB`, and that the stem is absent from the table otherwise.
    Asserts `proof_memory_mb` returns the table value for each stem in the
    table and `LEAN_MEMORY_MB` for a stem that is not.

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

    def _pinning_records(self, record):
        """[(stem, rec)] -- the records that PIN the table, sorted.

        A record pins `PROOF_MEMORY_MB` only when its run elaborated the
        file (`returncode` 0): a refused run's peak is how far Lean got
        before it died, not what the proof costs, so a refused record
        backs no entry -- the part-2 decision (2026-12-11): a refused
        record cannot back a ceiling. Such records neither require nor
        forbid an entry; the stem's entry is decided when a clean record
        lands (`proof_ceiling_mb` of its peak). Both table-vs-record tests
        read this one filter, so the policy cannot drift between them.
        """
        return sorted((stem, rec) for stem, rec in record.items()
                      if rec.get("returncode") == 0)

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
        for stem, rec in self._pinning_records(record):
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

    def _check_record_fresh(self, stem, rec, min_ran_at=None):
        """One freshness verdict: the record postdates `min_ran_at` when the
        caller names one, and its fingerprint IS the current text's.

        Shared by each stem's real-record test and its synthetic-record test
        (`wide_expr`, `bigbody_proof`, `list_literal_index`) so all of them
        exercise the one comparison. `min_ran_at` is the UTC instant a stem's
        record must postdate -- the commit whose text change the record has to
        reflect; a record written before it measured pre-change text even if
        its fingerprint happens to match. Callers omit it where the fingerprint
        alone is the signal: `wide_expr`'s stale record was written AFTER the
        text change (the run started before it and finished after it) and still
        measured the old text, so only the fingerprint catches that (see
        test_wide_expr_record_is_fresh's docstring).
        """
        if min_ran_at is not None:
            ran_at = rec.get("ran_at")
            if not isinstance(ran_at, str):
                self.fail(
                    "the %s record carries no ran_at (%r): a record this "
                    "freshness check gates must say when it was written"
                    % (stem, ran_at))
            try:
                ran = datetime.datetime.fromisoformat(ran_at)
            except ValueError:
                self.fail("the %s record's ran_at (%r) is not an ISO-8601 "
                          "instant" % (stem, ran_at))
            if ran.tzinfo is None:
                # The harness writes aware UTC; a naive stamp is read as UTC
                # rather than crashing the comparison against an aware bound.
                ran = ran.replace(tzinfo=datetime.timezone.utc)
            self.assertGreater(
                ran, min_ran_at,
                "the %s record was written at %s, which does not postdate "
                "%s: the run that produced it started before that instant, so "
                "its peak measured text from before the change even if its "
                "fingerprint happens to match now. Re-measure with `python3 "
                "tools/measure_proof_peaks.py %s` (alone, under memslot)."
                % (stem, ran_at, min_ran_at.isoformat(), stem))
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

    def _check_verdict_acceptable(self, stem, rec):
        """One verdict rule: the record's outcome is one a post-fix run can
        have. `returncode` 0 means the file elaborates. A non-zero returncode
        must NAME its Lean error (`error`, the harness's rejection summary),
        and that error must not be the free-variables one: a record naming it
        says the fix did not land on the measured text, and a refusal naming
        nothing cannot be told apart from one that does. One copy of the rule,
        shared by the real-record test and its synthetic pin, so the rule a
        heavy measurement's verdict is decided by cannot drift between them.
        """
        rc = rec.get("returncode")
        if rc == 0:
            return
        err = rec.get("error")
        self.assertTrue(
            err,
            "the %s record has returncode %r but names no Lean error: a "
            "refusal this record cannot be told apart from the free-variables "
            "refusal the fix was supposed to remove. The harness records the "
            "refusal in `error`; a record without that field predates it -- "
            "re-measure with `python3 tools/measure_proof_peaks.py %s` "
            "(alone, under memslot)." % (stem, rc, stem))
        self.assertNotIn(
            FREE_VARIABLES_LEAN_ERROR, err,
            "the %s record's run failed with the free-variables error the "
            "hcnt{k} fix was supposed to remove: the fix did not land on the "
            "measured text. Re-measure only on a tree whose emitter produces "
            "the post-fix text; a record naming this error is not a post-fix "
            "verdict." % (stem,))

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

        The fingerprint is not the whole of the Acceptance: the record must
        also be one the harness can have written (`validate_record`, the
        fixed `-M 8192` limit, an aware-UTC `ran_at`) -- the schema check
        `test_bigbody_record_is_fresh` applies to its stem. A hand-written
        record carrying the right fingerprint but an invented peak would
        otherwise turn this test green while saying nothing about what
        Lean cost, and any fit decision reading that peak would be built
        on it. Nothing else checks the COMMITTED file against that
        contract.
        """
        record = self._record()
        self.assertIn("wide_expr", record,
                      "formal/proof_memory_peaks.json has no wide_expr record")
        rec = record["wide_expr"]
        self._check_record_fresh("wide_expr", rec)
        import measure_proof_peaks as M
        try:
            M.validate_record("wide_expr", rec)
        except ValueError as exc:
            self.fail(
                "the committed wide_expr record is not a record the "
                "harness can have written (%s). Its peak must come from a "
                "`python3 tools/measure_proof_peaks.py wide_expr` run, "
                "never hand-written." % exc)
        self.assertEqual(rec["mem_limit_mb"], M.MEM_LIMIT_MB,
                         "wide_expr is measured under a fixed -M %d MB"
                         % M.MEM_LIMIT_MB)
        ran = datetime.datetime.fromisoformat(rec["ran_at"])
        self.assertIsNotNone(
            ran.tzinfo,
            "the wide_expr record's ran_at (%r) carries no UTC offset; "
            "the harness writes an aware UTC stamp" % rec["ran_at"])

    def test_freshness_accepts_a_record_of_the_current_text(self):
        """The check's other direction: a record carrying the current text's
        fingerprint passes. The real record is stale until the re-measurement
        is committed (test_wide_expr_record_is_fresh says so); this proves the
        check accepts what it should, not merely that it rejects staleness."""
        record = self._record()
        rec = dict(record["wide_expr"])
        rec["text_sha256"] = self._current_text_sha("wide_expr")
        self._check_record_fresh("wide_expr", rec)

    def test_wide_expr_ceiling_matches_policy(self):
        """Bug FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.

        `wide_expr`'s `-M` ceiling follows the same rule as
        `test_bigbody_ceiling_matches_policy`, read off the same policy
        (`proof_ceiling_mb`: peak * `CEILING_MARGIN`, ceil_to_512, floored at
        `LEAN_MEMORY_MB`, never above `CEILING_MAX_MB`). The record must
        describe the text the CURRENT emitter produces (`_check_record_fresh`)
        before its peak may decide anything: a peak above the fit line keeps
        the stem out of `PROOF_MEMORY_MB`, where the
        resolver falls back to `LEAN_MEMORY_MB`; a peak that fits requires
        the entry at exactly the derived ceiling. A REFUSED record
        (`returncode` != 0) requires the stem absent whatever its peak --
        the decision is `formal.lean.entry_ceiling_mb(rec)`, the one rule
        the 2026-12-11 part-2 decision states, and the regression
        `test_refused_record_backs_no_entry_whatever_its_peak` pins that
        third outcome.

        Branch-complete on purpose, so a later fit does not leave this
        passing vacuously. RED until the fresh measurement of the split text
        is committed: the committed record predates the `text_sha256` field
        and measured the pre-split text, so the freshness check fails first
        and no fit/gap verdict is ever guessed from a stale peak. It turns
        green in EITHER branch once that record is committed.
        """
        record = self._record()
        self.assertIn(
            "wide_expr", record,
            "formal/proof_memory_peaks.json has no wide_expr record; measure "
            "it with `python3 tools/measure_proof_peaks.py wide_expr` (alone, "
            "under memslot).")
        rec = record["wide_expr"]
        self._check_record_fresh("wide_expr", rec)
        peak = rec["peak_rss_mb"]
        ceiling = L.entry_ceiling_mb(rec)
        if ceiling is None:
            self.assertNotIn(
                "wide_expr", L.PROOF_MEMORY_MB,
                "wide_expr's record backs no entry (returncode %r, peak "
                "%d MB); it must stay out of the table"
                % (rec.get("returncode"), peak))
            self.assertEqual(L.proof_memory_mb("wide_expr.lean"),
                             L.LEAN_MEMORY_MB)
        else:
            self.assertEqual(
                L.PROOF_MEMORY_MB.get("wide_expr"), ceiling,
                "PROOF_MEMORY_MB['wide_expr'] is %r, expected %d (peak %d MB "
                "* %.2f, ceil_to_512, floor %d)"
                % (L.PROOF_MEMORY_MB.get("wide_expr"), ceiling, peak,
                   L.CEILING_MARGIN, L.LEAN_MEMORY_MB))
            self.assertEqual(L.proof_memory_mb("wide_expr.lean"), ceiling)

    def test_refused_record_backs_no_entry_whatever_its_peak(self):
        """Regression: a REFUSED fresh record must not be read as a FIT.

        Before `entry_ceiling_mb` the per-stem policy tests decided the
        entry by `proof_ceiling_mb(peak)` alone, so a run Lean REFUSED
        after dying at a low peak (a heartbeat timeout at 5000 MB, say --
        `proof_ceiling_mb(5000)` is 6656) became a FIT and the strict test
        demanded a `PROOF_MEMORY_MB` entry derived from a peak that is how
        far the proof got, not what it costs. That is the mistake the
        part-2 decision (2026-12-11) removed `list_literal_index`'s 6656
        entry for, and it contradicts the rule this same file already
        applies through `_pinning_records` (only `returncode` 0 records
        pin the table) and the `formal/lean.py` policy comment.

        Fails before the fix: `entry_ceiling_mb` did not exist, so a
        caller had only `proof_ceiling_mb(peak)` to decide the entry by.
        Pure Python; no record or Lean is touched.
        """
        refused = {"returncode": 1, "peak_rss_mb": 5000,
                   "error": "maximum heartbeats exceeded"}
        self.assertIsNone(
            L.entry_ceiling_mb(refused),
            "a refused record backs no entry, even at a peak that derives "
            "one (5000 MB -> %r)" % L.proof_ceiling_mb(5000))
        # The same peak backs that ceiling only when the run ELABORATED
        # the file, so the branch above is the refusal's doing, not a
        # dead rule.
        self.assertEqual(
            L.entry_ceiling_mb({"returncode": 0, "peak_rss_mb": 5000}),
            L.proof_ceiling_mb(5000))
        # An elaborated run past the ceiling maximum still backs none.
        self.assertIsNone(
            L.entry_ceiling_mb({"returncode": 0, "peak_rss_mb": 7987}))

    def test_wide_recv_record_is_fresh(self):
        """Bug FORMAL_x86_endtoend_memory_ceiling.

        `wide_recv` is the third stem of the root memory-ceiling bug. Its old
        committed record (peak 6349 MB, rc 1, ran_at 2026-11-24) predated the
        harness's `text_sha256` and `error` fields, so it could not be
        checked against the emission. The sequential-emission record
        (2026-12-21: rc 0, peak 3277 MB, wall 46.0 s) matches the current
        text's sha256 and is checked here; the record must come from the
        harness, never hand-edited.
        """
        record = self._record()
        self.assertIn("wide_recv", record,
                      "formal/proof_memory_peaks.json has no wide_recv record")
        self._check_record_fresh("wide_recv", record["wide_recv"])

    def test_wide_recv_freshness_accepts_a_record_of_the_current_text(self):
        """The check's other direction, mirroring the wide_expr one: a
        synthetic record carrying the current text's fingerprint passes
        `_check_record_fresh`. The real record is stale until the
        re-measurement is committed (test_wide_recv_record_is_fresh says
        so); this proves the red above is the missing fingerprint, not a
        broken comparison."""
        record = self._record()
        rec = dict(record["wide_recv"])
        rec["text_sha256"] = self._current_text_sha("wide_recv")
        self._check_record_fresh("wide_recv", rec)

    def test_wide_recv_ceiling_matches_policy(self):
        """Bug FORMAL_x86_endtoend_memory_ceiling.

        `wide_recv`'s old 8192 entry predated the 2026-12-11 policy (a
        refused record backs no entry) because its only record was refused
        (rc 1, no `error`, no `text_sha256`). The 2026-12-21 sequential
        measurement landed a clean record (rc 0, peak 3277 MB, wall 46.0 s),
        so the generic policy branch below takes over: the entry is now
        re-derived at `proof_ceiling_mb(3277)` = 6144 and the resolver
        returns that value. The refused branch remains as a regression guard
        for a future refused record.
        """
        record = self._record()
        self.assertIn(
            "wide_recv", record,
            "formal/proof_memory_peaks.json has no wide_recv record; "
            "measure it with `python3 tools/measure_proof_peaks.py "
            "wide_recv` (alone, under memslot).")
        rec = record["wide_recv"]
        if rec.get("returncode") != 0:
            self.assertEqual(
                L.PROOF_MEMORY_MB.get("wide_recv"), 8192,
                "wide_recv's grandfathered 8192 entry changed: it predates "
                "the refused-record policy and re-deriving it is a behavior "
                "change owned by this stem's measurement line (see the "
                "comment on PROOF_MEMORY_MB in formal/lean.py). Update "
                "that comment and this pin together, on purpose.")
            self.assertEqual(
                L.PROOF_MEMORY_MB.get("wide_recv"),
                L.proof_ceiling_mb(rec["peak_rss_mb"]),
                "wide_recv's entry no longer equals proof_ceiling_mb of "
                "its recorded peak (%d MB): the grandfathered value was "
                "exactly the policy derivation from that peak. If the "
                "record or the policy arithmetic changed, re-derive the "
                "entry deliberately and rework this pin."
                % (rec["peak_rss_mb"],))
            self.assertEqual(L.proof_memory_mb("wide_recv.lean"), 8192)
            return
        peak = rec["peak_rss_mb"]
        ceiling = L.proof_ceiling_mb(peak)
        if ceiling is None:
            self.assertNotIn(
                "wide_recv", L.PROOF_MEMORY_MB,
                "wide_recv needs more than %d MB (peak %d MB); it must "
                "stay out of the table" % (L.CEILING_MAX_MB, peak))
            self.assertEqual(L.proof_memory_mb("wide_recv.lean"),
                             L.LEAN_MEMORY_MB)
        else:
            self.assertEqual(
                L.PROOF_MEMORY_MB.get("wide_recv"), ceiling,
                "PROOF_MEMORY_MB['wide_recv'] is %r, expected %d (peak %d "
                "MB * %.2f, ceil_to_512, floor %d). The clean record "
                "means the grandfathered entry must now be re-derived at "
                "exactly this value."
                % (L.PROOF_MEMORY_MB.get("wide_recv"), ceiling, peak,
                   L.CEILING_MARGIN, L.LEAN_MEMORY_MB))
            self.assertEqual(L.proof_memory_mb("wide_recv.lean"), ceiling)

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

        The freshness check is not the whole of the doc's Acceptance: the
        record must also carry EVERY field `validate_record` requires (the
        8192 MB limit it was measured under, `wall_s`, `lean_version`,
        an `error` that is null-or-string, a parseable `ran_at`) -- a
        hand-written record with the right fingerprint would otherwise
        satisfy this test while violating the schema. Nothing else checks
        the COMMITTED file against that contract (`test_measure_proof_peaks`
        validates a fixture and the gate never runs the harness), so the
        schema check lives here, in the test that turns green with the
        measurement.
        """
        record = self._record()
        self.assertIn(
            "bigbody_proof", record,
            "formal/proof_memory_peaks.json has no bigbody_proof record; "
            "measure it with `python3 tools/measure_proof_peaks.py "
            "bigbody_proof` (alone, under memslot) once the frame-carry "
            "sibling has landed, so the fingerprint is the text measured.")
        rec = record["bigbody_proof"]
        self._check_record_fresh("bigbody_proof", rec)
        import measure_proof_peaks as M
        try:
            M.validate_record("bigbody_proof", rec)
        except ValueError as exc:
            self.fail(
                "the committed bigbody_proof record is not a record the "
                "harness can have written (%s). Its peak must come from a "
                "`python3 tools/measure_proof_peaks.py bigbody_proof` run, "
                "never hand-written." % exc)
        self.assertEqual(rec["mem_limit_mb"], M.MEM_LIMIT_MB,
                         "bigbody_proof is measured under a fixed -M %d MB"
                         % M.MEM_LIMIT_MB)
        ran = datetime.datetime.fromisoformat(rec["ran_at"])
        self.assertIsNotNone(
            ran.tzinfo,
            "the bigbody_proof record's ran_at (%r) carries no UTC offset; "
            "the harness writes an aware UTC stamp" % rec["ran_at"])

    def test_bigbody_freshness_accepts_a_record_of_the_current_text(self):
        """The bigbody check's other direction, mirroring the wide_expr one:
        a synthetic record carrying the current text's fingerprint passes
        `_check_record_fresh`. The real record is absent until the heavy
        measurement is committed (test_bigbody_record_is_fresh says so);
        this proves the red above is the missing record, not a broken
        comparison."""
        rec = {"text_sha256": self._current_text_sha("bigbody_proof")}
        self._check_record_fresh("bigbody_proof", rec)

    def test_list_literal_index_record_is_fresh(self):
        """Bug FORMAL_x86_endtoend_list_literal_index_free_variables-part1-part1.

        The `list_literal_index` record must postdate the hcnt{k} shift-count
        fix (28050468c, 2026-12-10T13:18:23Z), carry the fingerprint of the
        text the CURRENT emitter produces, and name a verdict a post-fix run
        can have (`_check_verdict_acceptable`: exit 0, or an error other than
        the free-variables one the fix removes). The 2026-12-21 sequential
        emission record is fresh (rc 0, peak 2970 MB, wall 329.4 s): the
        post-fix text elaborates to completion.
        """
        record = self._record()
        self.assertIn(
            "list_literal_index", record,
            "formal/proof_memory_peaks.json has no list_literal_index record; "
            "measure it with `python3 tools/measure_proof_peaks.py "
            "list_literal_index` (alone, under memslot).")
        rec = record["list_literal_index"]
        self._check_record_fresh("list_literal_index", rec,
                                 min_ran_at=LITERAL_FIX_COMMIT_UTC)
        self._check_verdict_acceptable("list_literal_index", rec)

    def test_list_literal_index_freshness_accepts_a_record_of_the_current_text(self):
        """The check's other direction: a record carrying the current text's
        fingerprint, written after the fix commit, passes the FULL freshness
        verdict -- fingerprint AND the postdate gate. The real record is stale
        until part 2's measurement is committed (test_list_literal_index_record_is_fresh
        says so); this proves the verdict accepts what it should -- including
        the ran_at direction, which only a green test can prove -- not merely
        that it rejects staleness."""
        record = self._record()
        rec = dict(record["list_literal_index"])
        rec["text_sha256"] = self._current_text_sha("list_literal_index")
        rec["ran_at"] = datetime.datetime.now(
            datetime.timezone.utc).isoformat(timespec="seconds")
        self._check_record_fresh("list_literal_index", rec,
                                 min_ran_at=LITERAL_FIX_COMMIT_UTC)

    def test_list_literal_index_verdict_rule(self):
        """The verdict rule's outcomes, pinned with synthetic records so the
        rule is proven before part 2's expensive run depends on it: exit 0
        passes (the file elaborates); a named error other than the
        free-variables one passes (the fix landed, and the new error is its
        own bug doc); the free-variables error fails (the fix did not land on
        the measured text); a refusal naming no error fails (it cannot be told
        apart from the free-variables refusal). The real-record test exercises
        the rule against the committed record; this exercises the rule itself.
        """
        self._check_verdict_acceptable("list_literal_index",
                                       {"returncode": 0, "error": None})
        self._check_verdict_acceptable(
            "list_literal_index",
            {"returncode": 1,
             "error": "/tmp/x.lean:12:3: error: maximum heartbeats exceeded"})
        for label, rec in (
                ("free-variables error",
                 {"returncode": 1,
                  "error": "/tmp/x.lean:2879:5: error: %s"
                           % FREE_VARIABLES_LEAN_ERROR}),
                ("no named error", {"returncode": 1, "error": None}),
                ("empty named error", {"returncode": 1, "error": ""})):
            with self.subTest(label), self.assertRaises(AssertionError):
                self._check_verdict_acceptable("list_literal_index", rec)

    def test_list_literal_index_clean_record_backs_its_entry(self):
        """The 2026-12-11 part-2 rule (a refused record cannot back a
        ceiling) met the 2026-12-21 clean measurement of the sequential
        emission.

        The stem's earlier records were refused (the stale 2026-12-10 one
        on pre-fix text, and the 2026-12-11 heartbeat timeout at step 89 of
        98), so `list_literal_index` stayed out of the table. The fresh
        record is `returncode` 0 (peak 2970 MB under `-M 8192`, wall
        329.4 s), so `proof_ceiling_mb(2970)` = 6144 backs the entry at
        exactly 6144, and the resolver returns it. The refused-record rule
        itself stays pinned by
        `test_refused_record_backs_no_entry_whatever_its_peak` and
        `test_table_matches_the_measured_peaks` (which only reads
        `returncode` 0 records).
        """
        record = self._record()
        rec = record["list_literal_index"]
        self.assertEqual(
            rec.get("returncode"), 0,
            "the list_literal_index record is refused again (returncode "
            "%r): a refused peak backs no entry, so rework this pin back "
            "to the absence branch" % rec.get("returncode"))
        self._check_record_fresh("list_literal_index", rec,
                                 min_ran_at=LITERAL_FIX_COMMIT_UTC)
        ceiling = L.entry_ceiling_mb(rec)
        self.assertIsNotNone(ceiling)
        self.assertEqual(
            L.PROOF_MEMORY_MB.get("list_literal_index"), ceiling,
            "PROOF_MEMORY_MB['list_literal_index'] is %r, expected %d "
            "(clean peak %d MB * %.2f, ceil_to_512, floor %d)"
            % (L.PROOF_MEMORY_MB.get("list_literal_index"), ceiling,
               rec["peak_rss_mb"], L.CEILING_MARGIN, L.LEAN_MEMORY_MB))
        self.assertEqual(L.proof_memory_mb("list_literal_index.lean"),
                         ceiling)

    def test_x86_stem_records_all_carry_current_fingerprints(self):
        """Census: no x86 endtoend stem's committed peak record is stale.

        Bug: FORMAL_x86_endtoend_memory_ceiling_over8GB (the x86 stem
        family; the record-staleness mechanism is tracked per stem in its
        bug docs, and the hard parent doc was deleted with its
        bigbody_proof fix).
        Each per-stem freshness test pins its own stem together with that
        stem's extra rules (the `list_literal_index` ran_at gate, the
        verdict rule, the `wide_expr` schema check). This is the family
        invariant underneath them in ONE assertion: every record the
        committed file carries for `wide_expr`, `wide_recv` and
        `list_literal_index` bears the `text_sha256` the CURRENT emitter
        produces, so a future emitter change that re-stales any one of
        them fails here, naming the stem, even if a per-stem test were
        ever weakened. It fails on the pre-re-measurement records (their
        fingerprints predate the emitter's current text) and passes on the
        re-measured ones. `bigbody_proof` is deliberately NOT in this
        census: it is the arm64 bridge stem rather than an x86 one, and
        its record's staleness is carried by the job's `expect=` marker
        until a measured re-run lands on this tree (the 2026-12-31
        key_text.note() numeric-index guard churn moved its text after
        the committed record was measured).
        """
        record = self._record()
        for stem in ("wide_expr", "wide_recv", "list_literal_index"):
            with self.subTest(stem=stem):
                self.assertIn(
                    stem, record,
                    "formal/proof_memory_peaks.json has no %s record; "
                    "measure it with `python3 tools/measure_proof_peaks.py "
                    "%s` (alone, under memslot)." % (stem, stem))
                self._check_record_fresh(stem, record[stem])

    def _over8gb_root_blocker(self, stem, rec, table):
        """Why `stem` still blocks the over8GB root Done-when, or None.

        The root doc's Done-when is a conjunction over BOTH stems
        (`wide_expr` and `list_literal_index`): each elaborate to
        completion, and no generated proof is rejected by the `-M`
        ceiling. That is stronger than either per-stem ceiling policy
        test: a clean record whose peak needs more than
        `CEILING_MAX_MB` satisfies the policy (absent from the table)
        but still leaves the stem rejected under the corpus default, so
        it blocks the root; a refused record blocks it whatever its
        peak, because a refused run backs no entry at all. Pure Python
        over a record dict and a table dict, so the synthetic test below
        pins every outcome before a heavy measurement depends on it.
        """
        rc = rec.get("returncode")
        if rc != 0:
            return ("%s's record is refused (returncode %r, error %r): "
                    "the over8GB root Done-when requires elaboration to "
                    "completion, and a refused peak is how far Lean got "
                    "before it died, not what the proof costs -- it backs "
                    "no entry whatever its peak"
                    % (stem, rc, rec.get("error")))
        peak = rec["peak_rss_mb"]
        ceiling = L.proof_ceiling_mb(peak)
        if ceiling is None:
            # The fit line is derived, not spelled: the largest peak whose
            # derived ceiling fits CEILING_MAX_MB (pinned by
            # test_bigbody_registration_boundary), and it MOVES when the
            # margin or the max moves -- a hardcode here went stale the
            # moment CEILING_MAX_MB was raised (bug
            # FORMAL_bigbody_proof_peak_over_per_proof_ceiling).
            fit = _fit_line_mb()
            return ("%s elaborated but needs more than %d MB (peak %d MB, "
                    "%d MB over the %d MB fit line): under the corpus "
                    "default it is still rejected by the -M ceiling, so "
                    "the root Done-when is not met until a cost reduction "
                    "fits it" % (stem, L.CEILING_MAX_MB, peak, peak - fit,
                                 fit))
        if table.get(stem) != ceiling:
            return ("PROOF_MEMORY_MB[%r] is %r, expected %d from its clean "
                    "peak %d MB" % (stem, table.get(stem), ceiling, peak))
        return None

    def test_over8gb_root_both_stems_elaborate_and_fit(self):
        """Bug FORMAL_x86_endtoend_memory_ceiling_over8GB (the root doc).

        The per-stem tests pin each half separately; this is the root's
        own conjunction. Both stems now carry fresh sequential-emission
        records of runs that elaborated (returncode 0) at peaks far under
        the fit line: `wide_expr` 3379 MB (49.1 s) and
        `list_literal_index` 2970 MB (329.4 s), both deriving 6144 MB.
        See `_over8gb_root_blocker` for the refused and over-fit outcomes,
        each of which still keeps the conjunction red with its own reason.
        """
        record = self._record()
        for stem in ("wide_expr", "list_literal_index"):
            with self.subTest(stem=stem):
                self.assertIn(
                    stem, record,
                    "formal/proof_memory_peaks.json has no %s record; "
                    "measure it with `python3 tools/measure_proof_peaks.py "
                    "%s` (alone, under memslot)." % (stem, stem))
                rec = record[stem]
                if stem == "list_literal_index":
                    self._check_record_fresh(
                        stem, rec, min_ran_at=LITERAL_FIX_COMMIT_UTC)
                    self._check_verdict_acceptable(stem, rec)
                else:
                    self._check_record_fresh(stem, rec)
                blocker = self._over8gb_root_blocker(
                    stem, rec, L.PROOF_MEMORY_MB)
                self.assertIsNone(blocker, blocker)

    def test_over8gb_root_blocker_distinguishes_outcomes(self):
        """The root Done-when reading, pinned with synthetic records.

        Refused backs no entry whatever its peak or table state; a clean
        fitting peak needs the entry at exactly the derived ceiling; a
        clean over-fit peak blocks with its gap over the fit line named.
        The over-fit peak is the DERIVED fit line plus 614, so the gap the
        blocker must name is 614 whatever the boundary is -- the hardcode
        this replaces (peak 7987, gap "1433" against the old 6554 line)
        went stale the moment CEILING_MAX_MB moved (bug
        FORMAL_bigbody_proof_peak_over_per_proof_ceiling). The figures are
        arithmetic on the boundary, not a verdict on the stale committed
        record (which has no fingerprint and is refused, so it decides
        nothing).
        """
        fit = {"returncode": 0, "peak_rss_mb": 5000}
        cases = (
            ("refused fitting peak, no entry", "wide_expr",
             {"returncode": 1, "peak_rss_mb": 5000,
              "error": "... maximum heartbeats reached"}, {}, "refused"),
            ("refused fitting peak, entry present", "wide_expr",
             {"returncode": 1, "peak_rss_mb": 5000,
              "error": "... maximum heartbeats reached"},
             {"wide_expr": 6656}, "refused"),
            ("clean fitting peak, no entry", "wide_expr", fit, {},
             "expected 6656"),
            ("clean fitting peak, right entry", "wide_expr", fit,
             {"wide_expr": 6656}, None),
            ("clean fitting peak, wrong entry", "wide_expr", fit,
             {"wide_expr": 8192}, "expected 6656"),
            ("clean over-fit peak", "wide_expr",
             {"returncode": 0, "peak_rss_mb": _fit_line_mb() + 614}, {},
             "614"),
        )
        for label, stem, rec, table, needle in cases:
            with self.subTest(label):
                blocker = self._over8gb_root_blocker(stem, rec, table)
                if needle is None:
                    self.assertIsNone(blocker, blocker)
                else:
                    self.assertIsNotNone(
                        blocker, "%s: expected a blocker naming %r"
                        % (label, needle))
                    self.assertIn(needle, blocker)

    def test_bigbody_ceiling_matches_policy(self):
        """`bigbody_proof` ceiling registration, per the measured record.

        `bigbody_proof` is the generated `bigbody` proof whose measured peak
        decides its `-M`. Before its record was committed,
        `proof_memory_mb("bigbody_proof.lean")` silently resolved to the
        corpus default 6144, and a ceiling that fires there is misread as
        "the checker ran out". When the record exists, the table entry must
        equal `proof_ceiling_mb(peak)`, or the stem must be absent when that
        ceiling exceeds `CEILING_MAX_MB`, and the resolver must agree with
        the table either way.

        A REFUSED record (`returncode` != 0) backs no entry at all: its peak
        is how far Lean got before it died, not what the proof costs (the
        `_pinning_records` policy, and the measurement doc's Acceptance: a
        refused record's stem stays out and `formal/lean.py` is untouched).
        The committed record is clean (rc 0, peak 7270 MB, 2026-12-24
        re-measure), so the ceiling branch below is the LIVE one: the entry
        must equal `proof_ceiling_mb(7270)` = 9216 under the raised
        CEILING_MAX_MB (bug
        FORMAL_bigbody_proof_peak_over_per_proof_ceiling). The refused and
        over-fit branches remain as guards: a future refused record, or a
        re-measure landing past the fit line, switches this test to the
        absence verdict automatically.
        """
        record = self._record()
        self.assertIn(
            "bigbody_proof", record,
            "formal/proof_memory_peaks.json has no bigbody_proof record; "
            "measure it (tools/measure_proof_peaks.py bigbody_proof, alone, "
            "under memslot) before this can pass.")
        rec = record["bigbody_proof"]
        if rec.get("returncode") != 0:
            self.assertNotIn(
                "bigbody_proof", L.PROOF_MEMORY_MB,
                "a refused bigbody_proof record (returncode %r, error %r) "
                "cannot back a ceiling: its peak %d MB is how far Lean got "
                "before it died, not what the proof costs"
                % (rec.get("returncode"), rec.get("error"),
                   rec["peak_rss_mb"]))
            self.assertEqual(L.proof_memory_mb("bigbody_proof.lean"),
                             L.LEAN_MEMORY_MB)
            return
        peak = rec["peak_rss_mb"]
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

    def test_bigbody_record_backs_an_entry_under_the_current_policy(self):
        """Bug FORMAL_bigbody_proof_peak_over_per_proof_ceiling -- regression pin.

        The 2026-12-24 re-measure of the current emitter text moved
        bigbody_proof's peak to 7270 MB (rc 0 under -M 8192). The policy's
        1.25 margin derives ceil_to_512(7270 * 1.25) = 9216, which the old
        CEILING_MAX_MB 8192 refused -- `proof_ceiling_mb` returned None while
        the table still carried the 8192 entry derived from the older 6246 MB
        peak. The table and the policy disagreed, and the three policy tests
        went red. Dropping the entry was not the answer: the resolver would
        fall back to LEAN_MEMORY_MB 6144, below the measured peak, and the
        entry's own comment records the proof breaching there.

        The fix raises CEILING_MAX_MB to 9216 so the policy's own arithmetic
        certifies the record, and re-derives the entry at exactly
        `proof_ceiling_mb(7270)` = 9216. This pin FAILS before the fix (max
        8192 derives None, so the committed record backs no entry) and passes
        after. It pins the agreement, not the constant: re-lowering the max,
        moving the margin, or a re-measure landing past the fit line (7373 MB
        under the current numbers) all break it deliberately -- the entry must
        always equal `proof_ceiling_mb` of the committed record's peak, or the
        stem must come out and this pin be reworked with its reason written.
        """
        record = self._record()
        self.assertIn(
            "bigbody_proof", record,
            "formal/proof_memory_peaks.json has no bigbody_proof record; "
            "measure it with `python3 tools/measure_proof_peaks.py "
            "bigbody_proof` (alone, under memslot).")
        rec = record["bigbody_proof"]
        self.assertEqual(
            rec.get("returncode"), 0,
            "the committed bigbody_proof record is refused (returncode %r): "
            "a refused peak backs no entry, so rework this pin back to the "
            "absence branch" % rec.get("returncode"))
        peak = rec["peak_rss_mb"]
        ceiling = L.proof_ceiling_mb(peak)
        self.assertIsNotNone(
            ceiling,
            "the committed bigbody_proof record (peak %d MB, rc 0) must back "
            "an entry: under CEILING_MAX_MB %d the policy derives None, which "
            "is the table/policy disagreement this pin exists to keep fixed"
            % (peak, L.CEILING_MAX_MB))
        self.assertEqual(
            L.PROOF_MEMORY_MB.get("bigbody_proof"), ceiling,
            "PROOF_MEMORY_MB['bigbody_proof'] is %r, expected %d (peak %d MB "
            "* %.2f, ceil_to_512, floor %d)"
            % (L.PROOF_MEMORY_MB.get("bigbody_proof"), ceiling, peak,
               L.CEILING_MARGIN, L.LEAN_MEMORY_MB))
        self.assertEqual(L.proof_memory_mb("bigbody_proof.lean"), ceiling)

    def test_bigbody_registration_boundary(self):
        """The exact peak at which `bigbody_proof`'s registration flips.

        This part's whole decision is `proof_ceiling_mb(peak)`: at 7373 MB the
        policy yields 9216 (CEILING_MAX_MB was raised 8192 -> 9216 on
        2026-12-24 so the fresh 7270 MB record certifies -- bug
        FORMAL_bigbody_proof_peak_over_per_proof_ceiling), so the table must
        carry the entry; at 7374 MB the 1.25 margin pushes the needed ceiling
        past `CEILING_MAX_MB` and the stem must stay out. Pinned here because
        the eventual measurement's line is read off this threshold, and a
        change to `CEILING_MARGIN` or the rounding moves it without touching
        the measurement. Pure Python.
        """
        self.assertEqual(L.proof_ceiling_mb(7373), 9216)
        self.assertIsNone(L.proof_ceiling_mb(7374))
        # An 8 GB memcap breach (the wrapper's own ceiling) records 8192 MB,
        # which is already past the fit line: that outcome stays out too.
        self.assertIsNone(L.proof_ceiling_mb(8192))

    def test_resolver_reads_the_table(self):
        record = self._record()
        for stem, rec in self._pinning_records(record):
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