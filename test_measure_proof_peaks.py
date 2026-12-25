#!/usr/bin/env python3
"""Schema and dry-run tests for tools/measure_proof_peaks.py.

Runs no Lean. The dry run is the only thing here that starts a process, and it
starts only the harness itself; the in-process checks patch `Popen` so that a
`lean` spawn would fail the test.

    python3 test_measure_proof_peaks.py TestMeasureProofPeaksSchema
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, ROOT)

import measure_proof_peaks as M  # noqa: E402
from exec_budget import run_captured  # noqa: E402

HARNESS = os.path.join(ROOT, "tools", "measure_proof_peaks.py")


def _fixture_record(stem="wide_expr"):
    return {
        "stem": stem,
        "returncode": 0,
        "peak_rss_mb": 4321,
        "wall_s": 12.5,
        "lean_version": "Lean (version 4.32.2)",
        "mem_limit_mb": 8192,
        "ran_at": "2026-11-23T00:00:00+00:00",
        "text_sha256": "0" * 64,
        "error": None,
    }


class TestMeasureProofPeaksSchema(unittest.TestCase):

    def test_stems_are_the_three_memory_ceiling_proofs_and_the_bridge_proof(self):
        self.assertEqual(M.X86_STEMS, ("wide_expr", "wide_recv", "list_literal_index"))
        self.assertEqual(M.STEMS, M.X86_STEMS + ("bigbody_proof",))

    def test_dry_run_subprocess_exits_zero_with_m8192_per_stem(self):
        p = run_captured([sys.executable, HARNESS, "--dry-run"],
                            text=True,  cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stderr)
        for stem in M.STEMS:
            lines = [l for l in p.stdout.splitlines() if l.startswith(stem + ":")]
            self.assertEqual(len(lines), 1, "one argv line per stem, got %r" % p.stdout)
            line = lines[0]
            self.assertIn("-M 8192", line)
            self.assertIn("memslot.py", line)
            self.assertIn("--gb 8", line)

    def test_dry_run_builds_argv_and_spawns_nothing(self):
        def refuse(*_a, **_k):
            raise AssertionError("dry run must not start a process")
        buf = io.StringIO()
        with mock.patch.object(subprocess, "Popen", side_effect=refuse), \
                mock.patch.object(subprocess, "run", side_effect=refuse), \
                contextlib.redirect_stdout(buf):
            rc = M.main(["--dry-run"])
        self.assertEqual(rc, 0)
        for stem in M.STEMS:
            argv = M.job_argv(stem, "lean", "p.lean")
            self.assertIn("-M", argv)
            self.assertEqual(argv[argv.index("-M") + 1], "8192")
            self.assertEqual(argv[-1], "p.lean")
            self.assertIn("--", argv)
            self.assertEqual(argv.index("--") + 1, argv.index("lean"))
        self.assertIn("-M 8192", buf.getvalue())

    def test_wrapper_wall_limit_outlives_the_longest_proof(self):
        """The memslot/memcap wrapper must not die at memcap's 20 min default.

        The memory-ceiling proofs are the ones that cost more than the corpus's
        1500 s proof bound (measured 1587 s and 2231 s). memcap's wall limit
        always applies and defaults to 20 minutes, and a killed run still
        prints `peak observed before the kill`, so without an explicit
        `--minutes` the harness records a TRUNCATED peak as if it were real.
        The wrapper's limit must be longer than the slowest measured proof and
        shorter than this driver's own `MEASURE_WALL_S` timeout, so an
        over-long run is reported by memcap with its peak instead of being
        SIGKILLed by the driver with no figure.
        """
        argv = M.job_argv("wide_expr", "lean", "p.lean")
        self.assertIn("--minutes", argv,
                      "the memslot wrapper must lift memcap's 20 min default: %r"
                      % (argv,))
        minutes = float(argv[argv.index("--minutes") + 1])
        self.assertGreater(minutes * 60.0, 2231.0,
                           "wrapper limit %.1f min must exceed the slowest "
                           "measured proof (2231 s)" % minutes)
        self.assertLess(minutes * 60.0, M.MEASURE_WALL_S,
                        "wrapper limit must sit inside the driver timeout, so "
                        "memcap reports the peak rather than the driver "
                        "SIGKILLing it")

    def test_wall_minutes_override_sets_both_driver_and_wrapper_budgets(self):
        """A post-heartbeat proof can outlive the 150-minute default.

        `wide_recv` on 2026-12-20 ran to the inner memcap limit (149
        minutes) with no heartbeat or memory refusal and was not recorded;
        the operator can raise the driver budget without using an outer
        `memslot` wrapper, and the wrapper's limit stays one minute inside
        it so an over-long run is still reported with its peak.
        """
        p = run_captured([sys.executable, HARNESS, "--dry-run",
                          "--wall-minutes", "720", "wide_recv"],
                         text=True, cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--minutes 719", p.stdout)
        self.assertIn("wall budget 43200 s", p.stdout)
        self.assertNotIn("--minutes 149", p.stdout)

    def test_wall_minutes_must_exceed_the_one_minute_wrapper_offset(self):
        for bad in ("1", "0", "-5"):
            p = run_captured([sys.executable, HARNESS, "--dry-run",
                              "--wall-minutes", bad, "wide_recv"],
                             text=True, cwd=ROOT)
            self.assertEqual(p.returncode, 2, p.stdout)
            self.assertIn("--wall-minutes", p.stderr)
            self.assertIn("greater than 1", p.stderr)

    def test_wrapper_timeout_is_refused_not_recorded(self):
        """A wall-limit kill is not a measurement, and must not be recorded.

        memcap prints `peak observed before the kill` on a TIMEOUT as well as
        on a memory breach, and `procrun.memcap_verdict` reads that line as a
        peak. Recording it would replace an unmeasured stem with a number that
        is simply how far elaboration got.
        """
        timeout_output = (
            "memcap: measure-wide_expr -- ceiling 8.0 GB across the process "
            "tree, time limit 20.0 min\n"
            "\nmemcap: TIMEOUT  ran 20.0 min > 20.0 min time limit -- killing "
            "measure-wide_expr\n"
            "memcap: peak observed before the kill: 5.6 GB\n"
            "memcap: this is a TIME failure, not a verdict on the thing under "
            "test -- the process was killed at its wall-clock limit before it "
            "finished.\n")
        with self.assertRaises(RuntimeError) as cm:
            M.measured_peak_mb("wide_expr", timeout_output, 124, 1200.0)
        self.assertIn("5.6 GB", str(cm.exception))
        self.assertIn("peak before the kill", str(cm.exception))

    def test_a_run_with_no_peak_line_records_nothing(self):
        """The other half of "records NOTHING": a run the wrapper never
        accounted for.

        The doc's acceptance names two refusals -- "A run ended on the wall
        limit, or one with no peak line, records NOTHING." The wall-limit half
        is `test_wrapper_timeout_is_refused_not_recorded`; this pins the other
        half, the `peak_gb is None` branch of `measured_peak_mb`. It is the
        path the driver's OWN `MEASURE_WALL_S` timeout takes (a memslot queue
        wait that outlives it, say): the driver SIGKILLs the whole tree, so
        memcap -- which printed its banner before starting the child -- dies
        before it can print an outcome or a peak line. `memcap_verdict` then
        reads no peak, and the harness must refuse rather than record a figure
        it did not measure; dropping this refusal would silently replace an
        unmeasured stem with a number (or crash on `None * 1024`), the exact
        failure the refusal exists to prevent. Bug:
        FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1-part1.
        """
        banner_only = (
            "memcap: measure-bigbody_proof -- ceiling 8.0 GB across the "
            "process tree, time limit 149.0 min\n")
        with self.assertRaises(RuntimeError) as cm:
            M.measured_peak_mb("bigbody_proof", banner_only, None, 9000.0)
        self.assertIn("no peak line", str(cm.exception))

    def test_ceiling_breach_records_the_peak_reached(self):
        """A memory BREACH is the measurement itself: the peak as reached."""
        breach_output = (
            "\nmemcap: BREACH  8.1 GB > 8.0 GB ceiling (101%), 1 procs -- "
            "killing measure-wide_expr\n"
            "memcap: peak observed before the kill: 8.1 GB\n")
        self.assertEqual(M.measured_peak_mb("wide_expr", breach_output, 125,
                                           60.0), 8294)

    def test_normal_exit_reads_memcaps_done_line(self):
        output = ("memcap: measure-wide_recv -- ceiling 8.0 GB across the "
                  "process tree, time limit 149.0 min\n"
                  "memcap: done, peak 6.2 GB across up to 3 procs (ceiling "
                  "8.0 GB), child exit 0\n")
        self.assertEqual(M.measured_peak_mb("wide_recv", output, 0, 300.0),
                         6349)

    def test_rejection_summary_names_the_error(self):
        output = ("some preamble\n"
                  "/tmp/x.lean:42:7: error: maximum heartbeats exceeded\n"
                  "warning: declaration uses 'sorry'\n")
        self.assertEqual(M.rejection_summary(output),
                         "/tmp/x.lean:42:7: error: maximum heartbeats exceeded")
        self.assertEqual(M.rejection_summary("two lines\nlast line\n"),
                         "last line")
        self.assertEqual(M.rejection_summary(""), "")

    def test_a_refused_run_record_names_its_lean_error(self):
        """The `error` field: a refusal's record names what Lean said.

        Bug: FORMAL_x86_endtoend_list_literal_index_free_variables-part1-part1
        -- the record carried `returncode: 1` and nothing else, so the verdict
        rule a post-fix measurement decides by (exit 0, or a NAMED error other
        than the free-variables one the fix removes) could not be read off the
        record at all; the reason lived only in the console output of a run
        that takes half an hour to an hour and a half.
        """
        output = ("/tmp/x.lean:2879:5: error: Expected type must not contain "
                  "free variables\n")
        rec = M.build_record("list_literal_index", 1, 5018, 4718.16,
                             "Lean (version 4.32.2)", "theorem t : 1 = 1\n",
                             output)
        self.assertEqual(
            rec["error"],
            "/tmp/x.lean:2879:5: error: Expected type must not contain free "
            "variables")
        self.assertEqual(rec["returncode"], 1)
        self.assertEqual(rec["peak_rss_mb"], 5018)

    def test_a_successful_run_records_a_null_error(self):
        rec = M.build_record("wide_expr", 0, 4321, 12.5,
                             "Lean (version 4.32.2)", "theorem t : 1 = 1\n",
                             "memcap: done, peak 4.2 GB\n")
        self.assertIsNone(rec["error"])

    def test_a_refusal_that_printed_nothing_records_an_empty_error(self):
        """Schema accepts what the run produced; the verdict test is what
        refuses an unnamed refusal: a `returncode: 1` with `error: ""` says
        the run was cut down before it said anything, and cannot be told
        apart from a named refusal."""
        rec = M.build_record("wide_expr", -6, 100, 10.0, "Lean", "text\n", "")
        self.assertEqual(rec["error"], "")
        M.validate_record("wide_expr", rec)

    def test_fixture_record_validates(self):
        tmp_base = os.environ.get("TMPDIR") or os.path.join(ROOT, ".tmp")
        os.makedirs(tmp_base, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp_base) as d:
            path = os.path.join(d, "peaks.json")
            with open(path, "w") as f:
                json.dump({"wide_expr": _fixture_record()}, f)
            with open(path) as f:
                data = json.load(f)
        self.assertEqual(set(data), {"wide_expr"})
        rec = data["wide_expr"]
        self.assertEqual(set(rec), set(M.RECORD_FIELDS))
        self.assertIsInstance(rec["peak_rss_mb"], int)
        self.assertGreaterEqual(rec["peak_rss_mb"], 0)
        self.assertEqual(rec["mem_limit_mb"], 8192)
        M.validate_record("wide_expr", rec)

    def test_schema_rejects_bad_records(self):
        bad = {
            "missing field": {k: v for k, v in _fixture_record().items() if k != "ran_at"},
            "unparseable ran_at": dict(_fixture_record(), ran_at="yesterday"),
            "non-string ran_at": dict(_fixture_record(), ran_at=1764000000),
            "missing fingerprint": {k: v for k, v in _fixture_record().items()
                                    if k != "text_sha256"},
            "missing error": {k: v for k, v in _fixture_record().items()
                              if k != "error"},
            "negative peak": dict(_fixture_record(), peak_rss_mb=-1),
            "float peak": dict(_fixture_record(), peak_rss_mb=1.5),
            "wrong ceiling": dict(_fixture_record(), mem_limit_mb=6144),
            "wrong stem": dict(_fixture_record(), stem="wide_recv"),
            "malformed fingerprint": dict(_fixture_record(), text_sha256="nope"),
            "error of the wrong type": dict(_fixture_record(), error=42),
        }
        for label, rec in bad.items():
            with self.subTest(label), self.assertRaises(ValueError):
                M.validate_record("wide_expr", rec)

    def test_fingerprint_is_the_sha256_of_the_measured_text(self):
        """The record's fingerprint is the text's sha256, and changes with it.

        Bug: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1 -- a record
        used to carry only `ran_at`, the time it was WRITTEN, while the proof
        text is generated when the run STARTS; a run that straddled a text
        change recorded a stale peak that passed the freshness check. The
        fingerprint ties the peak to the exact text measured.
        """
        import hashlib
        text = "theorem t : 1 = 1 := by rfl\n"
        self.assertEqual(M.text_sha256(text),
                         hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertNotEqual(M.text_sha256(text), M.text_sha256(text + " "))
        rec = dict(_fixture_record(), text_sha256=M.text_sha256(text))
        M.validate_record("wide_expr", rec)

    def test_killed_or_refused_stem_keeps_its_returncode(self):
        # A ceiling kill or a Lean refusal is a real record, not a dropped one:
        # validate_record must accept a null/negative returncode and a peak as reached.
        for rc in (None, -6, 1, -9):
            with self.subTest(rc=rc):
                M.validate_record("wide_expr", dict(_fixture_record(), returncode=rc))

    def test_a_peak_measured_on_stale_text_is_refused(self):
        """The emitter can change under a long run; that record is not written.

        Bug: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1-part1.
        `measure()` generates the proof text when the run STARTS and builds the
        record when it ENDS, up to 150 minutes later. A run that straddles an
        emitter change measures text no proof will be launched with again --
        the `wide_expr` record written 2026-12-10T11:57Z did exactly that and
        carried a fingerprint the freshness test rejects. The freshness test
        catches it at commit time, but the one expensive run is already spent;
        this guard refuses it before the record exists, like `measured_peak_mb`
        refuses a truncated peak. Unchanged text must still be accepted.
        """
        text = "theorem t : 1 = 1 := by rfl\n"
        M.assert_text_is_still_emitted("wide_expr", text, text)
        with self.assertRaises(RuntimeError) as cm:
            M.assert_text_is_still_emitted("wide_expr", text, text + " \n")
        self.assertIn("emitter changed", str(cm.exception))
        self.assertIn("refusing to record", str(cm.exception))


class TestRegistrationVerdict(unittest.TestCase):
    """The `registration:` line a measurement prints for `PROOF_MEMORY_MB`.

    Bug: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3. The record is
    measured, but the table stays an explicit, tested decision; the harness is
    the one place that can say what the decision IS, so a measured stem cannot
    be committed and then silently checked at the corpus `LEAN_MEMORY_MB`.
    """

    def _line(self, stem, peak):
        rec = _fixture_record(stem)
        rec["peak_rss_mb"] = peak
        return M.registration_line(stem, rec)

    def test_a_fitting_peak_names_the_exact_table_entry(self):
        # bigbody's decision line AT the policy's own boundary: the fit
        # line (the largest registering peak) names its exact entry, and
        # one MB past it stays out of the table. The boundary is DERIVED
        # here, not hardcoded -- a CEILING_MAX_MB/CEILING_MARGIN move
        # retires any spelled pair (the old 6554/6555 pair went stale
        # when the max was raised for bug
        # FORMAL_bigbody_proof_peak_over_per_proof_ceiling); the exact
        # boundary values are pinned once, in
        # test_formal_lean_proof_memory_ceiling's
        # test_bigbody_registration_boundary.
        from formal import lean as L
        fit = 0
        while L.proof_ceiling_mb(fit + 1) is not None:
            fit += 1
        fits = self._line("bigbody_proof", fit)
        self.assertIn('PROOF_MEMORY_MB["bigbody_proof"] = %d'
                      % L.proof_ceiling_mb(fit), fits)
        over = self._line("bigbody_proof", fit + 1)
        self.assertIn("stays out of PROOF_MEMORY_MB", over)
        self.assertIn("needs more than CEILING_MAX_MB", over)

    def test_an_unregistered_stem_is_called_out(self):
        # A stem the table does not carry must be named as such. Use a
        # synthetic stem, not `bigbody_proof`: this test must stay green after
        # the record lands and the entry is registered.
        self.assertIn("formal/lean.py currently has None",
                      self._line("some_unmeasured_proof", 6554))

    def test_an_already_registered_stem_is_not_warned_about(self):
        # wide_recv is recorded at its derived 6144 MB floor entry; a peak
        # whose ceiling is that same 6144 must not warn about a mismatch.
        line = self._line("wide_recv", 4321)
        self.assertIn('PROOF_MEMORY_MB["wide_recv"] = 6144', line)
        self.assertNotIn("currently has", line)

    def test_a_peak_under_the_corpus_default_is_floored(self):
        self.assertIn('PROOF_MEMORY_MB["small_proof"] = 6144',
                      self._line("small_proof", 1))

    def _refused_line(self, stem, peak, error="maximum heartbeats exceeded"):
        rec = dict(_fixture_record(stem), returncode=1,
                   peak_rss_mb=peak, error=error)
        return M.registration_line(stem, rec)

    def test_a_refused_record_backs_no_entry_whatever_its_peak(self):
        """Regression: the measurement line must not out-vote the entry rule.

        `formal.lean.entry_ceiling_mb` is the ONE reading of a record for
        an entry decision, and it returns `None` for a refused run whatever
        its peak: a refused peak is how far Lean got before it died, not
        what the proof costs. This line used to read
        `proof_ceiling_mb(peak)` itself, so a refused `wide_expr` record
        that died at 5000 MB printed `PROOF_MEMORY_MB["wide_expr"] = 6656
        ... register the record` -- the exact entry the part-2 decision
        (2026-12-11) removed `list_literal_index`'s 6656 for, and one the
        strict per-stem policy test forbids. The next fresh `wide_expr`
        run may be refused, so this is the line the operator would be
        reading at that moment.

        Fails before the fix: the entry is named. Pure Python; no Lean.
        """
        from formal import lean as L
        with mock.patch.dict(L.PROOF_MEMORY_MB, {}, clear=True):
            line = self._refused_line("wide_expr", 5000)
        self.assertIn("stays out of PROOF_MEMORY_MB", line)
        self.assertNotIn('PROOF_MEMORY_MB["wide_expr"] =', line)
        # The refusal is named with the reason, so the next step is the
        # parent gap cost reduction rather than an entry.
        self.assertIn("returncode 1", line)
        self.assertIn("maximum heartbeats exceeded", line)

    def test_a_refused_record_leaves_an_existing_entry_unchanged(self):
        """A refused record neither backs nor silently rewrites an entry.

        An entry already in the table (the historical grandfathered 8192
        `wide_recv` entry was the worked case) predates the refused-record
        rule.  The line must say the entry is not re-derived from this peak,
        not claim this record supports 8192, and not imply the table has no
        entry.
        """
        from formal import lean as L
        with mock.patch.dict(L.PROOF_MEMORY_MB, {"wide_recv": 8192},
                             clear=True):
            line = self._refused_line("wide_recv", 6349)
        self.assertIn("stays out of PROOF_MEMORY_MB", line)
        self.assertIn('PROOF_MEMORY_MB["wide_recv"] = 8192', line)
        self.assertIn("unchanged", line)
        self.assertNotIn("currently has", line)


class TestTheRunOwnsItsReservation(unittest.TestCase):
    """The harness books what its run actually does, and only once.

    Bug: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1-part1.
    The one remaining step for `bigbody_proof` is a heavy measurement, and both
    halves of its launch were wrong: the docs wrapped the harness in
    `memslot --gb 8`, which (a) caps the whole tree with memcap's DEFAULT
    20-minute wall limit — shorter than every measured stem — and (b) is 1 GB
    short of the cold `lib/*.olean` build the run performs in this same process
    before the proof starts (measured cold peak 9.0 GB under the suite's
    `prooflib` job). The harness now books its own run and says how it must be
    launched, so a bare invocation is the correct one.
    """

    def test_a_cold_bridge_run_books_the_library_builds_class(self):
        self.assertEqual(M.reservation_gb("bigbody_proof", False), 8)
        self.assertEqual(M.reservation_gb("bigbody_proof", True),
                         M.LIBRARY_BUILD_GB)
        # The class the suite gives the same build, and it has to cover the
        # measured cold peak (`prooflib`: 9.0 GB across 5 procs).
        self.assertGreaterEqual(M.LIBRARY_BUILD_GB, 9.0)
        # An x86 stem's prerequisite is not this library; its booking is the
        # proof's own ceiling either way.
        self.assertEqual(M.reservation_gb("wide_expr", True), 8)

    def test_library_needs_build_is_the_read_only_half_of_the_build_decision(self):
        """`library_needs_build` answers the question `ensure_library` acts on.

        Same two checks (`_library_is_current`, then the pre-stamp acceptance),
        so the booking above cannot drift from the build that will really run.
        """
        from formal import lean as L
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "FakeMod.lean")
            olean = os.path.join(d, "FakeMod.olean")
            stamp = olean + ".srcsha256"
            with open(src, "w") as f:
                f.write("theorem fake : 1 = 1 := by rfl\n")
            with mock.patch.object(L, "LIBRARY_MODULES", ("FakeMod",)):
                # No .olean at all: the build would run.
                self.assertEqual(L.library_needs_build(d), ["FakeMod"])
                # A pre-stamp .olean newer than its source (a fresh clone, or a
                # Makefile build): accepted, so nothing is built.
                with open(olean, "wb") as f:
                    f.write(b"olean bytes")
                future = time.time() + 60
                os.utime(olean, (future, future))
                self.assertEqual(L.library_needs_build(d), [])
                # A stamped .olean whose stamp names exactly these bytes: current.
                digest = L._effective_digest("FakeMod", d)
                with open(stamp, "w") as f:
                    f.write("%s %s\n" % (digest, L._digest(olean).hex()))
                self.assertEqual(L.library_needs_build(d), [])
                # A stamp from other source bytes: the build would run again.
                with open(stamp, "w") as f:
                    f.write("%s %s\n" % ("0" * 64, L._digest(olean).hex()))
                self.assertEqual(L.library_needs_build(d), ["FakeMod"])

    def _measure_with_fake_slot(self, gb, covered=False, environ=None,
                                wall_minutes=None):
        """Run `measure()` with the ledger and the process faked out."""
        seen = {}

        class FakeSlot:
            covered_here = covered

            def __init__(self, reserve_gb, label):
                seen["gb"] = reserve_gb
                seen["label"] = label
                self.covered = FakeSlot.covered_here

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                seen["exited"] = True
                return False

            def note_job(self, pid):
                seen["note_job"] = pid

        class FakeProc:
            pid = 4242

            def wait(self, timeout=None):
                seen["wait_timeout"] = timeout
                return 0

        def fake_popen(argv, **kw):
            seen["argv"] = argv
            seen["env"] = kw["env"]
            kw["stdout"].write(b"memcap: done, peak 4.2 GB across up to 1 procs "
                               b"(ceiling 8.0 GB), child exit 0\n")
            return FakeProc()

        with mock.patch.object(M.memslot, "Slot", FakeSlot), \
                mock.patch.object(M.subprocess, "Popen", side_effect=fake_popen), \
                mock.patch.object(M.L, "lean_version", return_value="Lean (fake)"), \
                mock.patch.object(M.L, "scratch_dir",
                                  lambda name: tempfile.TemporaryDirectory()), \
                mock.patch.object(M, "_generate",
                                  lambda stem: (lambda lean: None,
                                                lambda proof_dir: proof_dir,
                                                "theorem t : 1 = 1 := by rfl\n")), \
                mock.patch.dict(os.environ, environ or {}, clear=False):
            kw = {} if wall_minutes is None else {"wall_minutes": wall_minutes}
            rec = M.measure("bigbody_proof", "lean", gb, **kw)
        return rec, seen

    def test_the_proof_child_inherits_the_booking_instead_of_taking_a_second(self):
        rec, seen = self._measure_with_fake_slot(M.LIBRARY_BUILD_GB)
        self.assertEqual(rec["peak_rss_mb"], 4301)
        self.assertEqual(rec["returncode"], 0)
        self.assertEqual(seen["gb"], M.LIBRARY_BUILD_GB, "the run books the build")
        self.assertEqual(seen["env"].get("MEMSLOT_HELD"),
                         "%g" % M.LIBRARY_BUILD_GB,
                         "the lean child must see the booking, not take another")
        self.assertEqual(seen["note_job"], 4242,
                         "the booking must outlive a killed driver, keyed on "
                         "the child's pid")
        self.assertGreater(seen["wait_timeout"], 2231.0,
                           "the driver's own timeout must outlast the slowest "
                           "measured proof")
        self.assertEqual(seen["wait_timeout"], M.MEASURE_WALL_S)
        argv = seen["argv"]
        self.assertEqual(argv[argv.index("--minutes") + 1],
                         "%g" % M.MEASURE_MINUTES)
        self.assertTrue(seen.get("exited"), "the booking is released")

    def test_wall_minutes_override_reaches_measure_child_and_driver_timeout(self):
        rec, seen = self._measure_with_fake_slot(8, wall_minutes=720)
        self.assertEqual(rec["returncode"], 0)
        argv = seen["argv"]
        self.assertEqual(argv[argv.index("--minutes") + 1], "719")
        self.assertEqual(seen["wait_timeout"], 43200.0)

    def test_an_ancestors_booking_is_not_clobbered(self):
        rec, seen = self._measure_with_fake_slot(8, covered=True,
                                                 environ={"MEMSLOT_HELD": "12"})
        self.assertEqual(seen["env"].get("MEMSLOT_HELD"), "12",
                         "a covered run passes the ancestor's number down")

    def test_the_dry_run_names_the_launch_contract(self):
        p = run_captured([sys.executable, HARNESS, "--dry-run",
                          "bigbody_proof"], text=True, cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("run this harness directly", p.stdout)
        self.assertIn("wall budget %g s" % M.MEASURE_WALL_S, p.stdout)
        self.assertIn("memcap's default limit there is 20 min", p.stdout)


if __name__ == "__main__":
    unittest.main()
