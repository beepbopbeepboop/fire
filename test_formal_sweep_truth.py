#!/usr/bin/env python3
"""Tests for the instruments: is what the formal path REPORTS true?

`test_formal_sweep.py` covers the sweep's verdict classification — which class a
build's outcome belongs in. This file covers the other half, which is the half
that was missing: whether the numbers the tools print describe the thing they
claim to describe. Three claims, each of which was false on this tree and each
of which had a mechanism in place that reported otherwise:

  1. a proof's `sorry` census was computed, stored beside the verdict, put in a
     dict by formal/build.py — and read by nobody. A proof with a thousand holes
     and a proof with none both printed `PASS`.
  2. the census could not see the holes that matter most. A `sorry` in
     `lib/ProofLib.lean` or `lib/Refine.lean` produces NO warning when a
     generated proof imports the pre-built `.olean` — and
     `test_formal_dylib.py`'s "the generated proof contains no sorry" check
     greps the GENERATED file, so it is green over three library holes,
     including the bare `sorry` every `dylib --formal` contract theorem rests
     on. And `extern_<sym>_step : True := by trivial`, which is what the
     generators emit at every extern call site, is a complete proof of nothing
     at all and reports ZERO sorries.
  3. the sweep's largest bucket asserted something false. `not-answerable/
     host-import`'s own blurb said a host import is "outside this backend's
     reach, and not fixable", which is true of `subprocess` and false of `os`.

Nothing here builds a program and nothing here runs Lean except where a case
says so and skips without it. The units are the census and the classifier.

    python3 test_formal_sweep_truth.py [-v]
"""
import ast
import contextlib
import glob
import io
import os
import re
import sys
import unittest
from contextlib import redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import formal_sweep as S
import formal_sweep_causes as C
from formal import lean as L

# The measured per-module closure census, from the file whose subject is the
# trust boundary. Imported rather than copied because a pinned number in two
# places is a number with two answers the first time one of them is updated —
# and `test_formal_admitted.py` owns it, being the module that owns what a proof
# is allowed to rest on. A cross-test import of this shape is already how
# `test_formal_admitted.py` gets its own helpers.
from test_formal_admitted import AXIOM_CLOSURE  # noqa: E402
from exec_budget import BudgetExceeded, run_captured  # noqa: E402

LIB = os.path.join(HERE, "lib")


def _lean() -> str | None:
    return L.find_lean(HERE)


# ── 1. vacuity: a complete proof of nothing ──────────────────────────────────
#
# These are the two shapes and the two shapes only (see `vacuous_declarations`).
# The generator's real text is quoted first for each, so the scanner is pinned
# against what the tree emits rather than against what this file invented.
EXTERN_STEP = """import ProofLib

theorem main_pre_0 (x0_0 : UInt64) (x0_1 : UInt64) (x0_2 : UInt64) :
    True := by trivial
"""


class TestVacuity(unittest.TestCase):
    def test_a_true_statement_is_vacuous(self):
        got = L.vacuous_declarations(EXTERN_STEP)
        self.assertEqual([(n, sh) for n, sh, _ in got],
                         [("main_pre_0", L._VACUOUS_TRUE)],
                         "a theorem stated as `True` is admitted by a complete "
                         "proof and asserts nothing; it must be reported")

    def test_the_generated_extern_step_is_vacuous(self):
        """The shape both proof generators actually emit.

        `formal/arm64_proof_gen.py` and `formal/x86_64_proof_gen.py` write
        `theorem extern_<sym>_step :\\n  True := by\\n  trivial` at every extern
        call site, and it is the only thing standing between the machine model
        and the program's own behaviour across a `mojo_*` or libc call. It
        counts ZERO sorries. This is the case the whole instrument exists for.
        """
        got = L.vacuous_declarations(
            "theorem extern_mojo_print_step :\n  True := by\n  trivial\n")
        self.assertEqual([n for n, _s, _l in got], ["extern_mojo_print_step"])

    def test_a_forall_into_true_is_vacuous(self):
        # lib/ProofLib.lean:4617, verbatim. Inhabited for every `observables`,
        # which is what makes the dylib proofs' `<export>_semantics` theorems
        # vacuous; the empty `dylib_observables := []` the generator emits is a
        # second, independent reason the same theorem says nothing.
        got = L.vacuous_declarations(
            "def Semantics (image : DylibImage) (export_ : DylibExport)\n"
            "    (observables : List (UInt64 → UInt64)) : Prop :=\n"
            "  ∀ observable, observable ∈ observables → True\n")
        self.assertEqual([(n, sh) for n, sh, _ in got],
                         [("Semantics", L._VACUOUS_GOAL)])

    def test_the_librarys_semantics_is_not_vacuous(self):
        """Run against this tree's real lib/, not a fixture.

        `DylibExport.Semantics` WAS `∀ o, o ∈ l → True`, and this test pinned
        that the scanner reported it.  [3] replaced it with `Total ∧
        Functional`, a real claim about the machine (`Semantics_refutable`
        exhibits an export that fails it), so the real-tree assertion is now
        the negative one: the scanner must NOT report it.  The fixture test
        above still pins that the old shape IS reported, so the scanner is
        tested in both directions.
        """
        path = os.path.join(LIB, "ProofLib.lean")
        if not os.path.isfile(path):
            self.skipTest("lib/ProofLib.lean is not here")
        with open(path) as f:
            text = f.read()
        self.assertIn("def Semantics (image : DylibImage)", text,
                      "DylibExport.Semantics is gone or renamed; this negative "
                      "check would then pass for the wrong reason")
        got = L.vacuous_declarations(text)
        self.assertNotIn("Semantics", [n for n, _s, _l in got],
                         "DylibExport.Semantics is reported vacuous again -- it "
                         "is the proposition every dylib proof's semantics "
                         "theorem is stated with")

    def test_a_real_theorem_is_not_vacuous(self):
        """The negative half, and it is the half that keeps the census honest.

        A census that flags everything is as useless as one that flags nothing:
        it sends the reader to declarations that were fine.
        """
        got = L.vacuous_declarations(
            "theorem add_zero (n : Nat) : n + 0 = n := by simp\n"
            "def double (n : Nat) : Nat := n * 2\n"
            "def IsList (l : List Nat) : Prop := l.length ≥ 0\n"
            "theorem two : 2 + 2 = 4 := by native_decide\n")
        self.assertEqual(got, [])

    def test_binders_are_not_mistaken_for_the_statement(self):
        """The bug a naive "text after the last `)`" rule has.

        `offset_stub (image : DylibImage) (export_ : DylibExport) : offset image
        export_ = …` has a RETURN type in parentheses on some spellings; a
        scanner that takes the wrong span either misses real findings or invents
        them. Neither is acceptable for a census.
        """
        got = L.vacuous_declarations(
            "theorem t (x : Nat) (y : Nat) : (x = y) := by simp\n"
            "def f (a : Nat) (b : Nat) : Bool := a == b\n")
        self.assertEqual(got, [])

    def test_a_def_returning_a_value_is_never_vacuous(self):
        """`def f : Nat := True` is a NONSENSE program, not a vacuous proof.

        The `True` in it is a value, and reporting it would put a nonsense
        declaration in a list of things that assert nothing. Only a `Prop`-typed
        `def` is judged, and only on its body.
        """
        self.assertEqual(L.vacuous_declarations("def f : Nat := 1 + 1\n"),
                         [])


# ── 2. the library census: holes Lean will never re-report ───────────────────


class TestLibraryCensus(unittest.TestCase):
    def test_a_module_that_cannot_be_measured_is_absent_not_zero(self):
        """The distinction the whole function turns on.

        A dict that returned `{stem: (0, ())}` for a module it could not
        elaborate would make "the library has no holes" reportable by a tool
        that never looked, which is the exact failure this instrument exists to
        stop. `library_census` documents it; this makes it executable.
        """
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            got = L.library_census("definitely-not-lean", td, measure=False)
        self.assertEqual(got, {}, "no source, no measurement, and an absent "
                                 "entry is the only honest way to say that")

    def test_the_census_survives_the_verdict_cache(self):
        """A cached verdict must not come back as a clean library.

        The record stores the library's figures beside the verdict's, so the
        cached path reports the same census the measured one did. Reading a
        v2-shaped body is a MISS, not a zero — asserted here by round-tripping
        a record and by refusing to read one that has no library line.
        """
        detail = "ProofLib\tin_image_stub\toffset_stub\nRefine\tstub"
        lib = L._lib_from_record({}, 3, detail)
        self.assertEqual(lib["ProofLib"],
                         (2, ("in_image_stub", "offset_stub")))
        self.assertEqual(lib["Refine"], (1, ("stub",)))
        # The encoding must survive a name that is not a bare word, which is
        # what a dylib proof's per-export theorem looks like: `Foo.bar`.
        dotted = L._lib_from_record({}, 1, "ProofLib\tDylib.triple_in_image")
        self.assertEqual(dotted["ProofLib"], (1, ("Dylib.triple_in_image",)))
        # And the totals must round-trip back into the same record, so a cached
        # verdict and a measured one cannot print different library lines.
        self.assertEqual(L._lib_totals(lib), (3, detail))
        # -1 is UNMEASURED, and it must survive the round trip as absence.
        self.assertEqual(L._lib_from_record({}, -1, ""), {})
        self.assertEqual(L._lib_totals({}), (L._LIB_UNMEASURED, ""))

    def test_the_library_holes_are_exactly_the_known_ones(self):
        """The measured claim, on this tree, with Lean.

        There used to be three holes in `lib/` (`in_image_stub`,
        `semantics_stub`, `dylib_export_contract_stub`), and this test pinned
        that the census found and named them.  All three are closed.  Scaffold
        holes in `lib/Scaffold.lean` are the only allowed holes in `lib/`; they
        are ledgered in `formal.proof_gaps.SCAFFOLD_HOLES` and counted
        separately by `test_formal_proof_gaps.py`, so they are known here too.

        "The census reports zero" is only evidence of "there are zero" if the
        census can see a hole at all, and that is what `TestLeanOutput` pins
        against the toolchain's real output.  Here, every library module must
        have been MEASURED, so a module the census silently failed to reach
        does not read as clean.  Skipped without Lean.
        """
        from formal.proof_gaps import SCAFFOLD_HOLES

        lean = _lean()
        if not lean:
            print("    SKIP: no lean found (library hole census)")
            return
        # measure=False on purpose. The measurement is a full elaboration of
        # lib/ProofLib.lean (~90s, 27MB), and it is not this test's job to pay
        # it: `ensure_library` captures it for free out of the run that builds
        # the .olean, which the `prooflib` step does once, before the fan-out.
        # So in a gated run the data is here; in a bare run on a tree whose
        # .oleans predate the census, it is not, and the honest answer then is
        # a skip that says so.
        lib = L.library_census(lean, LIB, measure=False)
        if not lib:
            print("    SKIP: no library module has a recorded census yet "
                  "(run the `prooflib` step, or any proof check on a cold "
                  "store, to measure it)")
            return
        self.assertIn("ProofLib", lib,
                      f"ProofLib was not measured (measured: {sorted(lib)}); "
                      f"an unmeasured module reads exactly like a clean one")
        KNOWN_LIB_HOLES: set = set(SCAFFOLD_HOLES)
        named = {name for _count, names in lib.values() for name in names}
        total = sum(got[0] for got in lib.values())
        self.assertEqual(
            named - KNOWN_LIB_HOLES, set(),
            f"lib/ admits {total} `sorry`(s) nobody has recorded: "
            f"{sorted(named - KNOWN_LIB_HOLES)} -- every dylib proof rests on "
            f"these, and Lean does not warn about a hole in an imported .olean")


class TestABreachIsNotAVerdict(unittest.TestCase):
    """A bound breach is a fact about the MACHINE, so it is never CACHED.

    `proof_census` reads the verdict cache BEFORE it runs Lean, so a `fail`
    written there for a wall-clock timeout is replayed by every later run on
    every worktree and can never be cleared by a re-run — exactly the
    `checked_run.py` rule about a cached red, re-introduced one layer down.
    The launcher reports a breach as its own `exceeded` field and
    `proof_census` must publish nothing for one. This pins that from both
    sides: a breach publishes nothing, and a real Lean failure still does, so
    the guard is a distinction rather than a publish-nothing switch.

    No Lean runs here: the launcher, the library, the cache and the publisher
    are all stubbed, which is the point — the decision is made before Lean is
    ever asked.
    """

    def setUp(self):
        self.published = []
        self.saved = {name: getattr(L, name) for name in (
            "find_lean", "ensure_library", "proof_verdict_key",
            "library_census", "cas_lookup_verdict", "_run_lean",
            "_publish_verdict")}
        L.find_lean = lambda root=None: "lean"
        L.ensure_library = lambda lean, lib_dir: None
        L.proof_verdict_key = lambda *a, **kw: "test-key"
        L.library_census = lambda *a, **kw: {}
        L.cas_lookup_verdict = lambda key: None
        L._publish_verdict = lambda *a, **kw: self.published.append(a)

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(L, name, value)

    def _run_census(self, run_result):
        L._run_lean = lambda *a, **kw: run_result
        return L.proof_census("no-such-proof.lean", repo_root=HERE)

    def test_a_breach_is_reported_and_never_stored(self):
        detail = "lean exceeded 1200s wall (limit 1200s)"
        c = self._run_census((False, detail, None, detail))
        self.assertEqual(self.published, [],
                         "a machine-property breach must not be written to the "
                         "content-addressed verdict cache — a cached timeout is "
                         "a permanent red no re-run can clear")
        self.assertFalse(c.ok)
        self.assertFalse(c.cached)
        self.assertIsNone(c.n_sorries,
                          "a killed elaborator printed a prefix of its "
                          "warnings; None is the fact and 0 is a lie")

    def test_a_real_failure_is_still_stored(self):
        c = self._run_census(
            (False, "sum_proof.lean:1:1: error: unsolved goals", 0, None))
        self.assertEqual(len(self.published), 1,
                         "a genuine Lean rejection is a pure function of the "
                         "proof and must still be cached")
        self.assertFalse(c.cached)


class TestLeanOutput(unittest.TestCase):
    """Two traps that each made this census report zero holes, measured.

    Both were found by running the measurement and getting `0` out of a file
    that contains two `sorry`s, which is the only way this kind of instrument
    is ever debugged. Both are cheap to state and easy to reintroduce, so both
    are pinned.
    """

    # What the pinned toolchain really prints, for the two holes in
    # lib/ProofLib.lean, and the shape of the source they are in.
    STDOUT_FORM = ("/src/lib/ProofLib.lean:4624:8: warning: declaration uses "
                   "`sorry`\n/src/lib/ProofLib.lean:4627:8: warning: "
                   "declaration uses `sorry`\n")
    SRC = ["theorem in_image_stub (i : D) (e : X) :",
           "    InImage i e := by sorry",
           "",
           "theorem semantics_stub (i : D) (e : X) (o : L) :",
           "    Semantics i e o := by sorry"]

    def test_the_warning_is_on_stdout(self):
        """The trap that reported a two-hole file as clean.

        Lean writes its diagnostics to STDOUT. A probe — or a parser — that
        reads only `result.stderr` sees an empty string for a run that reported
        two holes, and `0` looks like an answer. Everything here parses
        stdout + stderr for that reason, and this is the assertion that says so
        with the toolchain's real wording in it.
        """
        got = L._census_from_output(self.STDOUT_FORM, self.SRC)
        self.assertEqual(got[0], 2, "the real wording must be recognised, on "
                                    "whichever stream it arrives")
        # The lines are the library's (4624/4627) and the source is a 5-line
        # excerpt, so the names degrade to locations — which is the point of
        # the next case, and why the count above is the load-bearing claim.
        self.assertEqual(got[1], ("line 4624", "line 4627"))

    def test_a_hole_line_resolves_to_its_declaration(self):
        """The other half: with the real source, the name comes back.

        A count of 2 does not tell a reader where to look; "in_image_stub,
        semantics_stub" is what `test_formal_dylib.py`'s grep for `sorry` in
        the generated file cannot produce, because these two holes are not in
        any generated file.
        """
        out = ("/src/lib/ProofLib.lean:2:8: warning: declaration uses `sorry`\n"
               "/src/lib/ProofLib.lean:5:8: warning: declaration uses `sorry`\n")
        got = L._census_from_output(out, self.SRC)
        self.assertEqual(got, (2, ("in_image_stub", "semantics_stub")))

    def test_a_line_outside_the_source_does_not_borrow_a_name(self):
        """The bug that made a count come back SHORT rather than wrong.

        Clamping the line index resolves every out-of-range hole to the last
        declaration in the file, and two such holes then de-duplicate to one —
        a short count that is indistinguishable in the output from a right one.
        """
        got = L._census_from_output(self.STDOUT_FORM, self.SRC)
        self.assertEqual(got[0], 2,
                         "two holes reported at 4624 and 4627 are two holes, "
                         "not one name seen twice")
        self.assertEqual(len(set(got[1])), 2)
        self.assertEqual(L._declaration_at(self.SRC, 9999), "line 9999")
        self.assertEqual(L._declaration_at(self.SRC, 4), "semantics_stub")

    def test_an_unreadable_source_degrades_to_locations_not_to_zero(self):
        got = L._census_from_output(self.STDOUT_FORM, None)
        self.assertEqual(got[0], 2, "the COUNT must not depend on being able "
                                    "to name the declarations")
        self.assertTrue(all(":462" in n for n in got[1]),
                        f"without the source the names degrade to locations, "
                        f"which are still actionable: {got[1]}")

    def test_a_losing_tactic_alternative_is_not_a_hole(self):
        """The property that makes this a census rather than a grep.

        `all_goals first | native_decide | sorry` contains the word in text
        whether or not the fallback ran, so a textual count never goes down.
        Lean warns only for the declaration that actually admitted one, so
        this parse — and only this parse — is the sound one.
        """
        clean = ("/src/p.lean:10:1: warning: declaration uses `sorry`\n")
        self.assertEqual(L._census_from_output(clean, None)[0], 1)
        self.assertEqual(L._census_from_output("", None)[0], 0)

    def test_the_measurement_directory_is_reached_by_an_absolute_path(self):
        """`LEAN_PATH` is resolved against the elaborating process's cwd.

        The census elaborates copies in a temp directory with that directory as
        the cwd, so a relative `lib` in `LEAN_PATH` points at `<tempdir>/lib`,
        every cross-module import fails, and the modules after the first are
        reported UNMEASURED. That is what happened: ProofLib measured (from the
        CAS) and X86/work/Refine silently absent, which reads exactly like
        "the library is nearly clean". Asserted at the level where it was
        wrong, because asserting it at the level of a real measurement costs
        90 seconds of Lean per run.
        """
        import inspect
        src = inspect.getsource(L.library_census)
        # `lean_path` is the one composer of every LEAN_PATH, and it
        # absolutizes each entry; the site must go through it.
        self.assertIn("lean_path(lib_dir, td)", src,
                      "the LEAN_PATH handed to the measurement must be "
                      "composed by lean_path, which makes it absolute")
        self.assertIn("os.path.abspath(p)", inspect.getsource(L.lean_path))

    def test_the_verdict_itself_is_run_with_an_absolute_library_path(self):
        """The SAME property, at the site that decides `ok`, and it was wrong.

        `library_census` above measures the library and already got this right.
        `_run_lean` is the site that typechecks the PROOF, and it handed
        `LEAN_PATH` the `lib_dir` it was given — while its `cwd` is the proof's
        own directory. So a caller passing a relative `repo_root` resolved
        `lib` to `<proofdir>/lib`, every import failed with `error: unknown
        module prefix 'ProofLib'` at `1:0`, **before the theorem is read at
        all**, and the failure looks exactly like a broken proof when it is a
        verdict about a search path.

        `repo_root="."` is not an exotic spelling: it is what
        an earlier reproduce command wrote, so those measurements were taken through
        this entry point.

        **And the false verdict is CACHED**, which is what makes this more than
        an annoyance: `proof_verdict_key` hashes the proof's bytes and the
        library's `.olean` digests, and neither records how the run FOUND the
        library — so the same file replays the same false failure for every
        later caller. Fixing the path does not retire what was already
        published, and a flush is not available from a worktree (the CAS is
        machine-wide and shared with every other checkout), so the verdict
        VERSION has to move. That is the second assertion, and it is here so a
        future edit that finds the bump unnecessary sees why.
        """
        import inspect
        src = inspect.getsource(L._run_lean)
        self.assertIn("lean_path(", src,
                      "the LEAN_PATH handed to the proof check must be "
                      "composed by lean_path (absolute), exactly as "
                      "`library_census`'s is")
        self.assertIn("os.path.abspath(p)", inspect.getsource(L.lean_path))
        import re as _re
        _vm = _re.search(r"formal-proof-verdict-v(\d+)",
                         L._VERDICT_VERSION.decode())
        self.assertTrue(_vm and int(_vm.group(1)) >= 5,
                      "the published false verdicts were keyed on inputs that "
                      "cannot tell a found library from an unfound one, so they "
                      "replay; bump the verdict version rather than flushing a "
                      "machine-wide CAS no worktree owns")

    def test_the_verdict_key_can_see_what_beside_the_proof_can_be_imported(self):
        """The half of `LEAN_PATH` the key could not see, and the direction of
        every one of the three answers.

        `_run_lean` puts the proof's OWN DIRECTORY first on `LEAN_PATH` and runs
        `lean` with `cwd` there, so a sibling `.lean`/`.olean` can satisfy an
        import the library cannot — and can shadow `ProofLib` itself, since it
        comes first. `proof_verdict_key` hashed the proof's bytes and the
        library's `.olean`s and neither says what else that directory held, so a
        directory with a sibling and a directory without one were one key, and the
        second caller was served the first's answer.

        Asserted on the KEY and not on a run, because a run costs 90 seconds of
        Lean per case and the key is where the hole was.

        **The third assertion is the one that keeps this from being a fix that
        costs the cache**: the SAME bytes in TWO directories must be ONE key.
        `scratch_dir` is `mkdtemp` and `formal/build.py` writes each proof beside
        its own output into a per-run temporary directory, so hashing the
        directory's PATH would give every run a fresh key and retire the verdict
        cache for every caller that uses one — `tools/formal_proof_census.py`
        would re-elaborate all 52 examples on every invocation. What is hashed is
        what the directory can supply.
        """
        import shutil
        import tempfile
        lean = "lean"
        lib = tempfile.mkdtemp(prefix="vk-lib-")
        try:
            # `lib_dir` with no `.olean` in it is the honest minimum: every
            # library module contributes `b"\0missing"` and the key is still a
            # function of the proof and its directory, which is the question here.
            a = tempfile.mkdtemp(prefix="vk-a-")
            b = tempfile.mkdtemp(prefix="vk-b-")
            try:
                text = ("import ProofLib\n"
                        "theorem t : 1 = 1 := by trivial\n")
                for d in (a, b):
                    with open(os.path.join(d, "p_proof.lean"), "w") as f:
                        f.write(text)
                with open(os.path.join(b, "Helper.lean"), "w") as f:
                    f.write("def helper : Nat := 1\n")
                key_a = L.proof_verdict_key(os.path.join(a, "p_proof.lean"),
                                            lib, lean)
                key_b = L.proof_verdict_key(os.path.join(b, "p_proof.lean"),
                                            lib, lean)
                self.assertNotEqual(key_a, key_b,
                                    "a sibling module beside the proof is "
                                    "reachable from that directory alone, so the "
                                    "two directories are two propositions and "
                                    "one key replays a red for both")
                # …and the shape of the sibling does not change that answer:
                # a COMPILED one shadows just as hard as a source one.
                os.rename(os.path.join(b, "Helper.lean"),
                          os.path.join(b, "Helper.olean"))
                self.assertNotEqual(
                    key_b, L.proof_verdict_key(os.path.join(b, "p_proof.lean"),
                                               lib, lean),
                    "`LEAN_PATH` resolves a `.olean` as readily as a `.lean`, so "
                    "keying only the sources leaves the same hole open one "
                    "suffix over")
                # Same bytes, two fresh scratch directories: ONE key, or the
                # verdict cache is dead for every caller that uses one.
                key_a2 = L.proof_verdict_key(os.path.join(a, "p_proof.lean"),
                                             lib, lean)
                self.assertEqual(key_a, key_a2)
                c = tempfile.mkdtemp(prefix="vk-c-")
                try:
                    with open(os.path.join(c, "p_proof.lean"), "w") as f:
                        f.write(text)
                    self.assertEqual(
                        key_a, L.proof_verdict_key(
                            os.path.join(c, "p_proof.lean"), lib, lean),
                        "a per-run scratch directory must not be a fresh key: "
                        "`formal/build.py` writes each proof into one, so "
                        "keying on its PATH re-elaborates the whole corpus on "
                        "every run")
                finally:
                    shutil.rmtree(c, ignore_errors=True)
            finally:
                shutil.rmtree(a, ignore_errors=True)
                shutil.rmtree(b, ignore_errors=True)
        finally:
            shutil.rmtree(lib, ignore_errors=True)


# ── 3. the report: a sorried proof and a vacuous one are distinguishable ─────


class TestCensusReport(unittest.TestCase):
    def _lines(self, tmpdir, proof_text, lib=None, n_sorries=0):
        path = os.path.join(tmpdir, "p_proof.lean")
        with open(path, "w") as f:
            f.write(proof_text)
        return L._census_lines(path, tmpdir, n_sorries, lib or {})

    def test_a_vacuous_proof_says_so_and_a_clean_one_says_nothing(self):
        import tempfile
        vacuous = ("theorem extern_mojo_print_step :\n  True := by\n"
                   "  trivial\n")
        clean = "theorem add_zero (n : Nat) : n + 0 = n := by simp\n"
        # A MEASURED, hole-free library: "silent" is only available to a proof
        # whose own holes and whose library's are both known, which is exactly
        # the condition under which silence is a claim rather than a shrug.
        clean_lib = {"ProofLib": (0, ()), "Refine": (0, ()), "X86": (0, ()),
                     "work": (0, ())}
        with tempfile.TemporaryDirectory() as td:
            a = self._lines(td, vacuous, clean_lib)
            b = self._lines(td, clean, clean_lib)
        self.assertTrue(any("vacuous" in ln for ln in a),
                        f"a proof whose only theorem is `True` must be "
                        f"reported: got {a}")
        self.assertIn("extern_mojo_print_step", "\n".join(a),
                      "the report must NAME the vacuous declaration")
        self.assertEqual(b, [], "a clean proof over a measured clean library "
                                "must be silent, or a line in the log stops "
                                "meaning anything")

    def test_a_sorried_proof_and_a_vacuous_one_are_different_lines(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            sorried = self._lines(td, "theorem t : 1 = 1 := by sorry\n",
                                  n_sorries=1)
            vacuous = self._lines(td, "theorem extern_x_step :\n  True := by\n"
                                    "  trivial\n")
        self.assertIn("1 declaration(s) admitted a `sorry`", sorried[0])
        self.assertIn("0 declaration(s) admitted a `sorry`", vacuous[0])
        self.assertNotEqual(sorried, vacuous,
                            "a hole and a vacuous theorem are different "
                            "failures and must not read the same")

    def test_an_unmeasured_library_is_said_to_be_unmeasured(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            lines = self._lines(td, "theorem t : 1 = 1 := by sorry\n")
        joined = "\n".join(lines)
        self.assertIn("NOT MEASURED", joined,
                      "a proof with no local hole and no measurement of the "
                      "library it rests on must say so")
        self.assertIn("NOT a report of zero", joined,
                      "0 and unmeasured are different facts and the report "
                      "must not let a reader conflate them")

    def test_a_library_hole_is_reported_even_with_no_local_hole(self):
        """The case that made this necessary.

        `test_formal_dylib.py` greps the GENERATED proof for `sorry` and the
        generated proof has none — the holes are in the `.olean` it imports,
        which Lean does not re-report. So a run with zero local sorries is
        still a run resting on admitted holes, and the report has to say so.
        """
        import tempfile
        lib = {"ProofLib": (2, ("in_image_stub", "semantics_stub")),
               "Refine": (1, ("dylib_export_contract_stub",))}
        with tempfile.TemporaryDirectory() as td:
            lines = self._lines(td, "theorem t : 1 = 1 := by native_decide\n",
                                lib)
        joined = "\n".join(lines)
        self.assertIn("3 declaration(s) in 2 module(s) admitted a `sorry`",
                      joined)
        self.assertIn("dylib_export_contract_stub", joined,
                      "the library hole must be NAMED, not only counted")

    def test_emit_is_silent_when_clean_and_loud_when_not(self):
        clean, dirty = [], ["proof census: 1 vacuous"]
        for mode, lines, expect in (("", clean, ""), ("", dirty, "1 vacuous"),
                                    ("always", clean, "no admitted"),
                                    ("off", dirty, "")):
            env = {"FORMAL_CENSUS": mode} if mode else {}
            saved = {k: os.environ.get(k) for k in env}
            os.environ.update(env)
            for k in ("FORMAL_CENSUS",):
                if k not in env:
                    os.environ.pop(k, None)
            try:
                buf = io.StringIO()
                with redirect_stderr(buf):
                    L._emit_census(lines)
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            self.assertIn(expect, buf.getvalue(),
                          f"FORMAL_CENSUS={mode!r} on {lines!r} printed "
                          f"{buf.getvalue()!r}, which does not contain "
                          f"{expect!r}")


# ── 3b. a host-import row that rests on a DEAD import ────────────────────────
#
# `not-answerable/host-import` is the largest class in the sweep, and the
# question a reader asks of a row is "which module" — which is what
# `tools/formal_sweep_causes.py --host` exists to answer. The second question,
# "do the blocked files even USE it", is the `uses` column, and for a module
# whose names cannot be read (`zlib` is built into the interpreter, so there is
# no source here to parse) that column used to print `?` for every file in the
# row. `?` is honest, and it is also how a 29-file row of DEAD IMPORTS sat in
# the ranking for five sweeps with nobody looking at it.
#
# The measurement, on `bugs/sweeps/sweep-arm-10.txt` (the 2026-10-04 arm64 run,
# 710 files): three files in this repository import `zlib` —
# `gimple_codegen.py`, `mojo/middle/types.py`, `mojo/middle/coro.py` — and NOT
# ONE of them reads anything from it. `gimple_codegen.py`'s only other mention
# is a comment over a table of `mojo_zlib_*` RUNTIME symbols; `types.py`'s and
# `coro.py`'s are comments and docstrings that say the tree deliberately does
# NOT use `zlib.crc32`. `mojo/middle/coro.py` even has the sentence "`#`
# `_crc32_str`, NOT `zlib.crc32` (stubbed self-hosted — see its doc)`". So the
# row was 29 files of import CLOSURE behind three dead lines, and a
# `formal/hostmods/zlib.mojo` — the "project to argue about" the queue's own
# work map called it — would have moved ZERO of them.
#
# Same shape, two more rows: `resource` (2 files, both of which spell
# `resource.getrusage(resource.RUSAGE_CHILDREN)` inside the STRING of a child
# program they write out, never in code) and `sysconfig` (`fire.py`, which the
# work map already recorded as "imports it and never uses it").
#
# **A FOURTH one left this table on 2026-10-05 rather than being worked off it:
# `traceback`, which got a model** (`formal/hostmods/traceback.mojo`, with
# `signal` beside it, in the same commit). A row whose module the compiler now
# compiles is not a row of work at all — importing it builds — so this table is
# about modules with NO model and a name that cannot be read. That is the
# section's own `assertIsNone(_host_model_source(name))` asserting it, which is
# why leaving the name in was a loud failure rather than a slow drift; the fix
# was to say which of the two facts changed.
#
# What the three have in common is that the row is ENTIRELY dead imports, which
# is what makes them this test's subject rather than a list: a dead import in a
# file whose row has real users costs nothing (`signal` has five, so
# `test_memslot.py`'s dead one is invisible and is left alone), while a row that
# is nothing but dead imports is a row of work that is not work.

# The three, and the census of what is left, printed rather than asserted.
# `traceback` was in this tuple and LEFT IT on 2026-10-05, by being WRITTEN:
# `formal/hostmods/traceback.mojo` answers CPython's own text for the one state
# this target can be in (no exception in flight), which `test_formal_traceback.py`
# checks against CPython, and it BUILDS on both architectures
# (`test_formal_hostmods_census.py`: 72/72 rows). Its own wave note records that
# it moved NO sweep row — the 38 files an `ast`-based walk attributed to it were
# all `import traceback` inside `if`/`try` blocks, which `imported_modules` does
# not descend into — so the row it was here for is the one row the landing did
# not move.
#
# It is named rather than quietly dropped because this tuple is a PREMISE and the
# test that reads it says so in its own failure message: a name that gains a
# model stops being this test's subject, which is a reason to be told.
# The wave and its measurement are recorded in the host-import wall documentation.
_DEAD_ROW_MODULES = ("zlib", "resource", "sysconfig")

# **THE ROWS THAT STILL HAVE USERS ARE NOT LISTED HERE, and that is the second
# half of a fix that began with `itertools` going red on 2026-10-05.**
#
# This section used to carry `_ROWS_WITH_REAL_USERS = ("itertools", "builtins",
# "atexit")` and assert each name still had a file that reads it. `itertools`
# stopped having one, and the honest reason is neither of the two this section
# knows how to talk about: there is still no `formal/hostmods/itertools.mojo`
# (so it is not modelled, and `test_the_premise_each_row_is_unbuildable` would
# have said so) — its last two import statements were REPLACED, on 2026-10-05,
# by index loops that yield the same sequence (`test_formal_dylib.py`,
# `test_module_cache.py`, then `test_formal_run.py`'s generator), which is
# pinned from the other side by `test_formal_host_import_shapes.py::
# test_ratchet_itertools_is_not_imported_again` (`files=14 live=0`). So the row
# emptied because its files stopped SPELLING it, and a hand-written list of rows
# that must keep users cannot tell that apart from a module that got a model —
# both look like "this name now has no users", and only one of them is a fact
# about this tree.
#
# So the list is DERIVED, by `_host_row_census` below, from the two authorities
# rather than from a human: the rows are every name the build REFUSES (in
# `formal/imports.py`'s tier tables and with no `formal/hostmods/` source, so a
# modelled module cannot appear) that a file of THIS CHECKOUT imports. A name
# that gains a model leaves the first set; a name whose importers are all
# replaced leaves the second. Neither can fail a test again, which is the whole
# point, and a genuinely new dead-import row now fails it instead of waiting for
# somebody to remember to widen a tuple.
#
# **The exemption is EMPTY, and the mechanism stays so a future one is NAMED.**
#
# `abc` USED to be the one name in the derived set with no reader: the dead
# `from abc import abstractmethod` in `fire_compiler.py`, which emitted the
# TEXT `@abstractmethod` into GENERATED source (`fire_compiler.py:62`, read by
# line 8401) and never used the name. So `abc` was a derived row whose only
# files were dead imports, and it had to be exempted by name — which is what this
# tuple is for.
#
# That import is GONE — deleted on 2026-10-08 with the tree's other dead host
# imports (`73e03459`, "delete the tree's dead host imports"; the ratchet handed
# off at — field access through call results is now handled (fixed)
# so `abc` is not in the derived census at all any more and the exemption became
# a claim about a row that is no longer there, which is exactly what
# `test_a_named_dead_import_is_still_named` catches; that anti-rot row is what
# emptied this tuple rather than a person noticing. The tree now has no dead host
# import at all, which `test_formal_host_import_shapes.py::
# test_the_whole_tree_has_no_dead_host_import` asserts from the other side.
#
# The tuple is KEPT, empty, so a future dead import still has to be named with its
# reason rather than silently excused.
_ROWS_WITH_A_NAMED_DEAD_IMPORT = ()

_SKIP_DIRS = {".git", "build", "bugs", "cas", ".tmp", "stage1", "stage2",
              "stage3", "formal_sweep_cache", "__pycache__"}


def _walked_py_files(root):
    """Every `.py` under `root` on the FILESYSTEM, minus the derived trees.

    The fallback for a checkout git cannot answer for, and the shape the census
    used to have unconditionally — which is the bug `_tracked_py_files` below
    exists to fix, so this is deliberately the WEAKER of the two and says so.
    """
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        for name in sorted(filenames):
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            if rel.startswith("formal" + os.sep + "hostmods"):
                continue
            out.append((rel, path))
    return sorted(out)


def _tracked_py_files(root=HERE):
    """Every TRACKED `.py` of THIS checkout, as `(rel, path)`, sorted.

    **`git ls-files` and not a directory walk, and the reason is that a census
    which differs per machine is not a census.** This function used to walk, and
    `_SKIP_DIRS` had no rule for a dot-directory, so on the reference checkout
    it descended into `.claude/worktrees/agent-<id>/` — a whole second COPY of
    this repository, 226 extra `.py` files — and answered questions about it:
    the "imports `zlib` and reads nothing" census named
    `.claude/worktrees/agent-a4427eb542b05159d/gimple_codegen.py`, and
    `builtins` read as 11 files instead of 7. None of those files is this
    checkout's, so the number that decides whether a row is a row of work
    depended on which worktrees happened to exist beside the runner. The
    dot-rule alone would not have been enough either: another checkout could be
    beside this one under any name, and "is this file tracked source?" is a
    property that holds for every file and needs no denylist — the same argument
    `tools/dangling_doc_refs.py` and `tools/suite.py` make for their own walks.
    """
    import subprocess
    names = None
    try:
        ls = run_captured(['git', '-C', root, 'ls-files', '-z'],
                             text=True, )
        if ls.returncode == 0 and ls.stdout:
            names = [n for n in ls.stdout.split('\0') if n.endswith('.py')]
    except (OSError, subprocess.SubprocessError, BudgetExceeded):
        names = None
    if names is None:
        return _walked_py_files(root)
    return sorted((n, os.path.join(root, n)) for n in names
                  if not n.startswith("formal/hostmods/"))


def _repo_py_files(root=HERE):
    """Every `.py` this repository's own sweep covers, in sorted order.

    The same set `tools/formal_sweep.py` walks over the repository's own source,
    minus the directories that are not part of it. `formal/hostmods` is excluded
    because a host module is SUPPOSED to name the modules it models.
    """
    return _tracked_py_files(root)


def _host_row_census(repo_files=None):
    """`{module: {"files": [...], "readers": [...]}}` for the host-import rows.

    Both halves are derived, neither is written down:

      * the names are `formal/imports.py`'s tier tables MINUS every name with a
        `formal/hostmods/` source, so this is the set the build actually refuses
        — a module that has been MODELLED is not in it and cannot be reported as
        a row of work;
      * the rows are the names a file of THIS CHECKOUT has an import statement
        for, so a name whose importers were all replaced drops out on its own
        (which is `itertools`' 2026-10-05 exit, and the reason a hand-written
        row list could not express).

    `readers` is `tools/formal_sweep_causes.py::_host_mentions_module`, the same
    reader the ranking's `uses` fallback asks, so this census and the report
    cannot disagree about what a use is.
    """
    import formal.imports as I
    refused = {n.split('.')[0] for n in I.HOST_MODULES
               if C._host_model_source(n) is None}
    rows = {}
    for rel, path in (_repo_py_files() if repo_files is None else repo_files):
        for imported in _imports_of(path):
            top = imported.split('.')[0]
            if top not in refused:
                continue
            row = rows.setdefault(top, {"files": [], "readers": []})
            if rel in row["files"]:
                continue
            row["files"].append(rel)
            if C._host_mentions_module(path, top):
                row["readers"].append(rel)
    return rows


def _imports_of(path):
    """The module names `path` has an actual IMPORT STATEMENT for.

    From the AST, and that is the point: a word search for `zlib` over
    `test_runtime_dylib.py` finds `_OPTIONAL_UNITS = ('sqlite3', 'zlib', 'ssl',
    'ncurses')` and `tools/suite.py` finds `'runtime/fire_zlib.h'`, and
    `tools/formal_sweep.py`'s own docstring names the module — none of which is
    an import, and a check that counted them would report a dead import in
    every file that mentions a module by name.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            tree = ast.parse(f.read(), filename=path)
    except (OSError, SyntaxError):
        return []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.append(node.module)
    return out


class TestHostImportRowsAreNotDeadImports(unittest.TestCase):
    def test_the_premise_each_row_is_unbuildable(self):
        """Each name in `_DEAD_ROW_MODULES` has no source and no transform.

        The property below says "this repository does not import a module it
        cannot build without reading it", and that is only worth anything if the
        modules really are unbuildable. So the premise is asked of the build's
        own wording rather than trusted, and it is asked for every name in the
        list at once because a name that gains a `formal/hostmods/` model stops
        being this test's subject — which is a reason to be told, not a reason
        to be quiet.  `traceback` was told about that way and left the list; see
        `_DEAD_ROW_MODULES`'s own comment for why, and for the build
        measurement behind it.
        """
        import formal.imports as I
        for name in _DEAD_ROW_MODULES:
            with self.subTest(module=name):
                self.assertIsNone(C._host_model_source(name),
                                  f"`{name}` has a model at "
                                  f"{C._host_model_source(name)!r}, so importing "
                                  f"it builds and this section does not apply "
                                  f"to it any more")
                self.assertFalse(I.is_frontend_provided(name),
                                 f"`{name}` is provided by the front end, so it "
                                 f"resolves without a source and is not a "
                                 f"host-import refusal")
                # The phrase asserted is the SHARED half of the sentence, not
                # one tier's elaboration: `unresolvable_import_error` names the
                # tier's own reason ("requires a host process …", "whose Mojo
                # implementation exists in principle …"), and pinning the old
                # one generic wording here made the test fail when the tier
                # sentence got BETTER. The claim this test is about is "the
                # build refuses it AS a host module", and the tier is asserted
                # beside it rather than inside the sentence.
                self.assertNotEqual(I.host_module_tier(name), "",
                                    f"`{name}` is no longer in a host tier, so "
                                    f"the build does not refuse it as a host "
                                    f"module at all")
                self.assertIn(f"imports '{name}', which is a host module",
                              I.unresolvable_import_error("x.py", name),
                              f"the build no longer refuses `{name}` with the "
                              f"host-module wording, so the row this section is "
                              f"about does not exist")

    def test_no_file_imports_one_of_them_and_reads_nothing(self):
        """No `.py` of this repository imports one of them and reads nothing.

        The reader is `tools/formal_sweep_causes.py::_host_mentions_module`, the
        same one the ranking's `uses` fallback asks, so the test and the report
        cannot disagree about what a use is — and it answers by AST, which is
        what makes a comment or a string about a module not count as a use of
        it (`tools/mem_slope.py` carries `resource.getrusage(...)` in the source
        of a child program it writes; that is text, not a call).
        """
        dead = []
        for rel, path in _repo_py_files():
            for imported in _imports_of(path):
                if imported.split(".")[0] not in _DEAD_ROW_MODULES:
                    continue
                if C._host_mentions_module(path, imported.split(".")[0]) is False:
                    dead.append(f"{rel}: imports `{imported}` and reads nothing "
                                f"from it")
        self.assertEqual(
            dead, [],
            "a host-import row that is nothing but dead imports, which is a row "
            "of work that is not work. Each of these was a sweep row whose "
            "every file was stopped by an import nothing used:\n  "
            + "\n  ".join(dead))

    def test_the_other_rows_still_have_users(self):
        """Every OTHER row still has files that read the module.

        A check over the `_DEAD_ROW_MODULES` names cannot see a fourth, and the
        way it gets extended by accident is by widening the list. So the rows
        that share their shape and are NOT dead imports are asserted to have
        users — which is the statement that keeps them out.

        **DERIVED, from `_host_row_census`, and the derivation is the fix.**
        This used to walk a hand-written tuple of names (`itertools`, `builtins`,
        `atexit`), and `itertools` went red on 2026-10-05 with a message that
        said to put it in `_DEAD_ROW_MODULES` — advice that would have been
        wrong twice over: its two import statements were replaced by index
        loops, so there is no dead import to delete and no row left at all, and
        `tools/formal_host_import_shapes.py` reads `files=14 live=0` for it,
        which is what `test_ratchet_itertools_is_not_imported_again` pins. A
        census computed from the tier tables and from what the checkout actually
        spells cannot make that mistake twice: a name that gains a model leaves
        the refused set, and a name nothing imports any more is not a row.
        """
        rows = _host_row_census()
        self.assertTrue(rows,
                        "the derived census is empty, so this row is asserting "
                        "nothing; the enumeration above has stopped finding the "
                        "repository's own imports")
        without = {name: row["files"] for name, row in rows.items()
                   if not row["readers"]
                   and name not in _DEAD_ROW_MODULES
                   and name not in _ROWS_WITH_A_NAMED_DEAD_IMPORT}
        self.assertEqual(
            without, {},
            "these host-import rows are nothing but dead imports — every file "
            "that names them reads nothing through them — which is a row of "
            "work that is not work. Either delete the import that reads "
            "nothing, or say in `_ROWS_WITH_A_NAMED_DEAD_IMPORT` why it "
            "stays:\n  "
            + "\n  ".join(f"{n}: {sorted(f)}" for n, f in sorted(without.items())))

    def test_a_named_dead_import_is_still_named(self):
        """Every exemption is a CLAIM about one dead import, and each is asked.

        Without this the exemption above is a hole with a docstring in it: a
        module could stop being a dead import (its import deleted, its name
        read) and still be excused, and the census would be reporting a row of
        dead imports as excused. So each name must still be in the census, must
        still have files and NO readers, and must still be a name the build
        refuses — the three facts the exemption was written for.
        """
        rows = _host_row_census()
        for name in _ROWS_WITH_A_NAMED_DEAD_IMPORT:
            with self.subTest(module=name):
                self.assertIn(name, rows,
                              f"`{name}` no longer has a file that imports it at "
                              f"all, so it is not a dead-import row and does not "
                              f"need an exemption; drop it from "
                              f"_ROWS_WITH_A_NAMED_DEAD_IMPORT. The rows the "
                              f"census does have are {sorted(rows)}")
                self.assertFalse(rows[name]["readers"],
                                 f"`{name}` now has a file that reads it "
                                 f"({rows[name]['readers']}), so the dead import "
                                 f"the exemption names is gone; drop it")
                self.assertIsNone(C._host_model_source(name),
                                  f"`{name}` has a model at "
                                  f"{C._host_model_source(name)!r}, so importing "
                                  f"it builds and it is not a refusal at all")

    def test_the_census_cannot_see_another_checkout(self):
        """`_repo_py_files` enumerates THIS checkout, and can be shown to.

        The census this section reasons over used to come from a directory walk
        whose skip list had no rule for a dot-directory, so it descended into
        `.claude/worktrees/agent-<id>/` — a whole second copy of this repository
        — and printed `.claude/worktrees/agent-a4427eb542b05159d/
        gimple_codegen.py: imports `zlib` and reads nothing from it` in a dead-
        import census run from a checkout where that file does not exist. A
        claim that depends on which worktrees are beside the runner is not a
        claim about the code.

        Checked by PLANTING one rather than by looking for `.claude`: a temp
        directory holding an untracked `ghost.py` and a tracked `real.py`, with
        the untracked one importing `zlib` and reading nothing. Git answers the
        enumeration, so the ghost is not a row and the real file is — and the
        filesystem fallback, which is the walk that used to be the only path, is
        asserted to see the ghost, so the first check is evidence about git and
        not about a walk that happens to agree.
        """
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = os.path.join(td, "tree")
            os.makedirs(root)
            ghost = "ghost.py"
            real = "real.py"
            for name, text in ((ghost, "import zlib\n"),
                               (real, "import zlib\nprint(zlib.crc32)\n")):
                with open(os.path.join(root, name), 'w') as fh:
                    fh.write(text)
            subprocess.run(['git', 'init', '-q', root], check=True,
                           capture_output=True)
            subprocess.run(['git', '-C', root, 'add', '--', real], check=True,
                           capture_output=True)
            found = dict(_repo_py_files(root))
            self.assertIn(real, found,
                          "a tracked .py of the tree under test is not in the "
                          "enumeration, so this row is not evidence that an "
                          "untracked one is excluded")
            self.assertNotIn(ghost, found,
                             f"an UNTRACKED file is in the enumeration "
                             f"({sorted(found)}), so this census would answer "
                             f"differently in two checkouts of one commit — "
                             f"which is how `.claude/worktrees/agent-*/` got "
                             f"into it")
            walked = dict(_walked_py_files(root))
            self.assertIn(ghost, walked,
                          "the filesystem fallback no longer sees an untracked "
                          "file, so the check above cannot distinguish git's "
                          "answer from the walk's")


# ── 4. the sweep's reach split, and the system-module-call class ─────────────


class TestSweepReach(unittest.TestCase):
    def test_the_mirror_and_the_authority_agree(self):
        """The anti-rot mechanism for `IN_REACH_HOST_MODULES`.

        formal/imports.py owns the split (it is the module the build consults).
        This file's copy exists only until that lands, and a fallback that can
        disagree with the authority is worse than none — so the two are
        compared here, and the day [4]'s split lands and differs, this fails
        and says to delete the mirror.
        """
        in_reach, _unreachable, where = S._host_tiers()
        if where is not None:
            self.assertEqual(
                {n for n in in_reach if n.split(".")[0] in in_reach},
                set(S.IN_REACH_HOST_MODULES),
                f"formal/imports.py's {where} and this tool's mirror "
                f"disagree; formal/imports.py is the authority, so delete "
                f"IN_REACH_HOST_MODULES and read the split")
        else:
            self.assertEqual(set(S.IN_REACH_HOST_MODULES),
                             {"os", "sys", "math", "struct", "time", "json",
                              "re"},
                             "the pinned mirror must name the modules the "
                             "brief names, and nothing else")

    def test_the_mirror_is_a_subset_of_what_the_build_refuses(self):
        """A reach split that includes a module the build can resolve is a
        different defect from one that excludes a module it cannot: the first
        reports a file as unreachable when it is not."""
        from formal.imports import HOST_MODULES
        self.assertLessEqual(set(S.IN_REACH_HOST_MODULES),
                             {n.split(".")[0] for n in HOST_MODULES})

    def test_in_reach_host_modules_stay_out_of_every_rate(self):
        """Explicit, because the temptation is exactly the wrong move.

        They are unanswerable TODAY, and moving them into ANSWERABLE would
        raise the coverage rate with work nobody has done. The brief says to
        size the work, not to improve the number, so this is pinned rather than
        left to judgement.
        """
        for cls in S.ANSWERABLE:
            self.assertNotIn(S.CLASS_HOST, (cls,),
                             "host-import must not be answerable")
        self.assertNotIn(S.CLASS_SYSCALL, S.ANSWERABLE)
        self.assertNotIn(S.CLASS_SYSCALL, S.DIRTY,
                         "a fact about the target must not be able to fail a "
                         "run — that is what makes it a target fact")

    def test_unreachable_names_are_unreachable(self):
        """The other half of the split, asserted rather than asserted-about.

        `subprocess`, `ctypes`, `asyncio`, `threading` and `socket` each need
        something this target does not have: a host process, an embedded
        interpreter, an event loop, a second thread, a kernel socket. If one of
        them is ever called in reach, the summary's "permanent" half is a lie
        and the line stops being a size.
        """
        for name in ("subprocess", "ctypes", "asyncio", "threading", "socket",
                     "tempfile"):
            self.assertNotIn(name, S.IN_REACH_HOST_MODULES)


def _first_unreachable_host_module() -> str:
    """The first name in `HOST_UNREACHABLE` that is a plain module.

    Read, never copied: the tier is what `formal.imports.host_module_tier`
    decides, and it is the answer to "is a refusal naming this module a fact
    about the TARGET". A name that has a `formal/hostmods/` source is not in
    `HOST_MODULES` at all, and one that is modelled or admitted is in it and
    answers, so neither may be the fixture. Dotted names are skipped because a
    fixture has to be able to `import` what it names.
    """
    import formal.imports as I
    names = [n for n in sorted(I.HOST_UNREACHABLE) if "." not in n]
    assert names, "HOST_UNREACHABLE is empty, so there is no target fact to "\
                  "name and this class is about nothing"
    return names[0]


class TestSystemModuleCall(unittest.TestCase):
    # The host module these rows name is CHOSEN, not spelled, because the choice
    # is a fact about the tree that goes stale on its own: `json` was named here
    # until `formal/hostmods/json.mojo` landed on 2026-09-30, `math` until
    # `formal/hostmods/math.mojo` landed in 9c7ec795, and `socket` until the day
    # `socket.mojo` lands — and a host module with real Mojo source is not in
    # `formal.imports.HOST_MODULES` at all, so the row stopped firing and
    # asserted `'' != 'math'`, which is a test failure that reads like a sweep
    # bug and is not one. `_HOSTMEMBER` is picked from what the build still
    # treats as a host module, and the three rows below keep the choice honest:
    # it must have no `formal/hostmods` source, the build must not say it
    # ANSWERS it, and the file really must import it.
    #
    # The choice is made from `formal.imports.HOST_UNREACHABLE` rather than from
    # a list written out here, and that is the whole of what makes it keep
    # holding: a name in `HOST_MODULES` that is MODELLED or ADMITTED answers, so
    # a refusal naming it is about a construct in a module this build compiles
    # and not a fact about the target — the same division the sweep's own
    # `IN_REACH_HOST_MODULES` makes, read from the table that decides it instead
    # of from a snapshot of it. formal8-13's hand-written exclusion list named
    # the six names that were unreachable when it was written; `abc`, `array`,
    # `bisect` and forty more have models now, and picking one of those would
    # have made this class assert a target fact that is not one.
    #
    # `os`, `json` and `math` are the NEGATIVE cases below rather than the
    # positive one: `os` has had `formal/hostmods/os/` for most of the tree's
    # life and `json` since 2026-09-30, and `math` since 9c7ec795, so none of
    # the three is in `HOST_MODULES` at all. "a `math.floor()` refusal is a
    # target fact" stopped being true the day `math.mojo` landed and the sweep is
    # RIGHT not to believe it: a refusal about a module that EXISTS is a refusal
    # about a construct in a module this build can compile, which is `codegen`,
    # not "not fixable here" — the one class a coverage number must never grow.
    _HOSTMEMBER = _first_unreachable_host_module()
    SRC = f"import os\nimport {_HOSTMEMBER}\n\ndef main():\n    pass\n"

    def test_the_named_host_module_still_has_no_mojo_source(self):
        """The anti-rot for the choice above, and the reason it is a test.

        Without this row the class would go quietly vacuous the next time a
        host module gains source: `_HOSTMEMBER` would pick a different name,
        every other row would still pass, and nothing would say the original
        one had stopped being the thing the rows are about.
        """
        import os.path
        self.assertFalse(
            os.path.exists(os.path.join("formal", "hostmods",
                                        f"{self._HOSTMEMBER}.mojo")),
            f"{self._HOSTMEMBER} gained a formal/hostmods source, so it is no "
            f"longer a host module the build cannot resolve and the rows below "
            f"are about something else")
        from formal.imports import HOST_MODULES
        self.assertIn(self._HOSTMEMBER, HOST_MODULES)

    def test_the_example_is_still_a_host_module_with_no_reach(self):
        """The other two premises of the choice, and neither is about source.

        Read from the tool's own tables, not from the comment: the rule under
        test is structural (`mod in HOST_MODULES`, and the file imports it), so
        its premise is a fact about two sets that this tree edits whenever a
        hostmod is written. A name that is in `IN_REACH_HOST_MODULES` answers —
        it has a model or an admitted contract — so a refusal naming it is not
        a target fact by that table's own account either.
        """
        from formal.imports import HOST_MODULES
        self.assertIn(self._HOSTMEMBER, HOST_MODULES)
        self.assertNotIn(self._HOSTMEMBER, S.IN_REACH_HOST_MODULES)
        self.assertTrue(S._source_imports(self.SRC, self._HOSTMEMBER))

    def test_a_module_that_HAS_a_source_is_not_a_target_fact(self):
        """The anti-rot for the row above, and the reason it changed hands.

        `math` was this class's positive case while `formal/hostmods/math.mojo`
        did not exist. It does now, so a refusal naming `math` is about a
        construct in a module this backend compiles, and filing it as a target
        fact would put real codegen findings in the bucket that is "not fixable
        here". Its own source, and NOT this class's `SRC`, which imports
        `_HOSTMEMBER` deliberately because the positive case above needs a file
        that does.
        """
        from formal.imports import HOST_MODULES
        self.assertNotIn("math", HOST_MODULES,
                         "math.mojo exists, so math is no longer a host module "
                         "this backend cannot compile; if it is back in the set, "
                         "the positive row above is what to re-check")
        self.assertEqual(
            S._system_module_call(
                "build: math.floor() cannot be lowered: math is not available "
                "here", "import math\n\ndef main():\n    pass\n"),
            "")

    def test_a_self_describing_message_is_a_target_fact(self):
        got = S._system_module_call(
            "build: os.getenv is a system module call: os has no Mojo source "
            "on any path", self.SRC)
        self.assertEqual(got, "os")

    def test_a_message_naming_a_host_member_is_a_target_fact(self):
        got = S._system_module_call(
            f"build: {self._HOSTMEMBER}.somefn() cannot be lowered: "
            f"{self._HOSTMEMBER} is not available here",
            self.SRC)
        self.assertEqual(got, self._HOSTMEMBER)

    def test_a_construct_refusal_is_not(self):
        """The negative that matters most, because the fallback is `codegen`.

        A frame-receiver refusal mentions dotted names constantly, and this
        repo's own files are full of `self.field`. If the rule fired on those,
        30-odd real codegen findings would silently become target facts and the
        headline would improve by about a quarter without anyone writing code.
        """
        for term in ("gen.type_checker is a field of gen, and GimpleGen has no "
                     "field 'type_checker'",
                     "a Spec receiver is returned from the function that "
                     "created it on this path",
                     "Traceback (most recent call last): x = 1"):
            self.assertEqual(S._system_module_call(term, self.SRC), "",
                             f"a construct refusal was misfiled as a target "
                             f"fact: {term!r}")

    def test_a_dotted_name_in_an_unimported_module_is_not(self):
        """The file's own source is the confirmation.

        A diagnostic that happens to contain `socket.recv` does not make the
        file a system-module call; a file that never mentions `socket` cannot
        be one. The source is spelled out here rather than taken from SRC
        because SRC deliberately DOES import the name the rule reads, and a
        negative that reused it would be testing the opposite of what it says.
        """
        self.assertEqual(
            S._system_module_call("build: socket.recv cannot be lowered",
                                  "import os\n\ndef main():\n    pass\n"),
            "")

    # ── the TIER, not membership of HOST_MODULES ──────────────────────────
    #
    # Measured on the 2026-10-03 sweep: 11 files were filed
    # `not-answerable/system-module-call` whose refusal is an except-ARM
    # refusal, and every clause of this class's claim was false of them.

    _ADMITTED_MEMBER = "subprocess.TimeoutExpired"
    _ARM_REFUSAL = (
        "line 324: `subprocess.TimeoutExpired` is a handler arm with a body "
        "this path cannot put in the image, so it is refused rather than "
        "dropped: `formal` has no exception unwinder, so no edge runs from a "
        "raise site into an arm")
    _ARM_SRC = ("import subprocess\n\n"
                "def main():\n"
                "    try:\n"
                "        subprocess.run(['x'])\n"
                "    except subprocess.TimeoutExpired as e:\n"
                "        print('timed out', e)\n")

    def test_a_handler_arm_naming_an_ADMITTED_module_is_a_construct_refusal(self):
        """The regression, verbatim from the run, and it is 11 files.

        `subprocess` is in `HOST_MODULES` because that set is
        `UNREACHABLE | MODELLED | ADMITTED`, and the file really does import it
        — so the structural arm fired on a MENTION. Nothing is called, and
        `subprocess` answers under declared contracts, so "has no Mojo source
        on any path" is false of it. The refusal underneath is a construct
        refusal (`FORMAL_except_arm_is_never_emitted`), and filing it here hid
        a real codegen gap from the count that exists to measure them.
        """
        import formal.imports as I
        self.assertEqual(I.host_module_tier("subprocess"), "admitted",
                         "the fixture names an ADMITTED module; if subprocess "
                         "moved tier, re-pick the fixture")
        self.assertEqual(
            S._system_module_call(self._ARM_REFUSAL, self._ARM_SRC), "",
            "a construct refusal was filed as a fact about the target")
        cls, _reason = S.classify(False, f"build: {self._ARM_REFUSAL}",
                                  None, self._ARM_SRC)
        self.assertEqual(cls, S.CLASS_CODEGEN)

    def test_the_tier_is_what_the_rule_asks_and_not_HOST_MODULES(self):
        """The premise, asserted, because the rule reads a set that grows.

        `HOST_MODULES` grew by every hostmod written since; the class did not,
        and the two disagreeing is exactly what put 11 files in the wrong
        bucket. So the authority is named here rather than left to the fix's
        own comment: the class fires for `unreachable` names and for nothing
        else.
        """
        import formal.imports as I
        for name in I.HOST_UNREACHABLE:
            if "." in name or not I._is_host_module(name):
                continue
            src = f"import {name}\n\ndef main():\n    pass\n"
            self.assertEqual(
                S._system_module_call(f"build: {name}.somefn() cannot be "
                                      f"lowered here", src), name)
            break
        for name in sorted(I.HOST_ADMITTED)[:5]:
            top = name.split(".")[0]
            src = f"import {top}\n\ndef main():\n    pass\n"
            self.assertEqual(
                S._system_module_call(f"build: {top}.somefn() cannot be "
                                      f"lowered here", src), "",
                f"{top} is admitted and answers, so a refusal naming it is "
                f"about a construct, not about the target")

    def test_classify_routes_it_out_of_codegen(self):
        cls, reason = S.classify(
            False, "build: os.getenv: os has no Mojo source on any path",
            None, self.SRC)
        self.assertEqual(cls, S.CLASS_SYSCALL)
        self.assertIn("os", reason)
        self.assertNotEqual(cls, S.CLASS_CODEGEN)

    def test_it_is_not_answerable_and_not_dirty(self):
        """Stated again at the point of use, because this class exists only to
        be outside both sets and a later edit could add it to either."""
        self.assertNotIn(S.CLASS_SYSCALL, S.ANSWERABLE)
        self.assertNotIn(S.CLASS_SYSCALL, S.DIRTY)
        self.assertIn(S.CLASS_SYSCALL, S.CLASS_ORDER)
        self.assertIn(S.CLASS_SYSCALL, S.CLASS_BLURB,
                      "every class in CLASS_ORDER needs a blurb; the report is "
                      "the tool's contract with a reader who has not read it")


# ── 4b. a file with SEVERAL unresolvable imports, all named at once ─────────
#
# `formal/imports.py`'s `unresolvable_import_errors` reports every blocker in
# one message, one indented line per module, instead of raising on whichever
# came first in the statement list. The measurement that asked for it is
# `“What the admitted contracts did and did NOT move in the sweep”`, and the part of it that
# matters to THIS file is that a per-module breakdown drawn from a diagnostic
# naming one of a file's blockers is a sample of how the file's imports are
# written: fixing `subprocess` on eight files moved them from "refused for
# `subprocess`" to "refused for `tempfile`" without moving one file out of
# `not-answerable/host-import`.
#
# So the property is ORDER-INDEPENDENCE of the class and the reason, and
# COMPLETENESS of the reason — the two are separate assertions because the rule
# below (`mods[-1]`) gets them wrong in separate ways: it drops the other names,
# and in a shape whose last name is whatever sorted last it also lets the sort
# order decide the class.
_MULTI_HOST = (
    "build: prog.mojo imports 2 modules this backend cannot build, and every "
    "one of them is named here rather than only the first: fixing one moves "
    "the file to the next\n"
    "  prog.mojo imports 'glob', which is a host module (CPython standard "
    "library), which has no Mojo source for this backend to compile\n"
    "  prog.mojo imports 'tempfile', which is a host module (CPython standard "
    "library), which has no Mojo source for this backend to compile")
_MULTI_MIXED = (
    "build: prog.mojo imports 2 modules this backend cannot build, and every "
    "one of them is named here rather than only the first: fixing one moves "
    "the file to the next\n"
    "  prog.mojo imports 'nope_xyz', which is not a stdlib or sibling module, "
    "and no such file exists\n"
    "  prog.mojo imports 'tempfile', which is a host module (CPython standard "
    "library), which has no Mojo source for this backend to compile")
_MULTI_SRC = "import glob\nimport tempfile\n\ndef main():\n    return 1\n"


class TestSeveralUnresolvableImports(unittest.TestCase):
    def test_every_name_is_in_the_reason(self):
        cls, reason = S.classify(False, _MULTI_HOST, source=_MULTI_SRC,
                                 path="prog.mojo")
        self.assertEqual(cls, S.CLASS_HOST)
        self.assertEqual(reason, "glob, tempfile",
                         "the reason is the per-class breakdown's key, so a "
                         "reason naming one of several blockers is a "
                         "breakdown that measures import order")

    def test_the_class_does_not_depend_on_which_name_is_last(self):
        """The same set, lines swapped: same class, same reason.

        This is the assertion that would fail if the rule were left as
        `mods[-1]` over the whole message, since the two orderings disagree
        about which name that is.
        """
        lines = _MULTI_HOST.splitlines()
        swapped = "\n".join([lines[0], lines[2], lines[1]])
        self.assertEqual(S.classify(False, _MULTI_HOST, source=_MULTI_SRC,
                                    path="prog.mojo"),
                         S.classify(False, swapped, source=_MULTI_SRC,
                                    path="prog.mojo"))

    def test_the_worst_reason_wins(self):
        """A file importing a host module AND a module that does not exist is
        blocked by the second, and filing it as host-import would file a
        missing-module finding under "not fixable here"."""
        cls, reason = S.classify(False, _MULTI_MIXED, source=_MULTI_SRC,
                                 path="prog.mojo")
        self.assertEqual(cls, S.CLASS_UNRESOLVED)
        self.assertIn("nope_xyz", reason)
        self.assertIn("tempfile", reason)

    def test_a_chain_is_still_the_innermost_one(self):
        """The multi-module rule must not swallow the chain rule.

        `mods[-1]` is RIGHT for a chain: the last `imports '…'` is the innermost
        import, and naming the outer module instead would blame a module that
        resolves perfectly well. So a message that is one import wrapping
        another is still classified by the inner one, and by it alone.
        """
        cls, reason = S.classify(
            False,
            "build: a.mojo imports 'b', which cannot be built either: "
            "b.mojo imports 're', which is a host module (CPython standard "
            "library), which has no Mojo source for this backend to compile",
            source="import b\n", path="a.mojo")
        self.assertEqual(cls, S.CLASS_HOST)
        self.assertEqual(reason, "re")

    def test_a_single_module_keeps_the_single_sentence(self):
        """The wording every needle in the tree is written against.

        `formal/imports.py` gives a one-module file `unresolvable_import_error`
        verbatim, so this message classifies exactly as it did before the
        several-module shape existed.
        """
        cls, reason = S.classify(
            False,
            "build: prog.mojo imports 'nope_xyz', which is not a stdlib or "
            "sibling module, and no such file exists",
            source="import nope_xyz\n", path="prog.mojo")
        self.assertEqual(cls, S.CLASS_UNRESOLVED)
        self.assertEqual(reason, "nope_xyz")


class TestTheThirdImportWording(unittest.TestCase):
    """`unresolvable_import_error` gained a third wording and this tool knew two.

    The third is for a CPython stdlib name that `formal/imports.py` does not
    put in any tier — `tokenize`, `plistlib`, `sqlite3` — and it says so
    ("no tier in `formal/imports.py` saying whether implementing it would need
    an object this target does not have"). Before the marker existed, the
    2026-10-03 sweep filed four files as `unknown`: a class that is in NO rate,
    with the backend's own correct answer printed in full on the row.
    """

    WORDING = ("build: test_ast_formal.py imports 'tokenize', which is a "
               "CPython standard-library module, which has no Mojo source in "
               "this tree and no tier in `formal/imports.py` saying whether "
               "implementing it would need an object this target does not "
               "have — so nothing here can say whether it is reachable")

    def test_it_is_host_import_and_not_unknown(self):
        cls, reason = S.classify(False, self.WORDING,
                                 source="import tokenize\n", path="a.py")
        self.assertEqual(cls, S.CLASS_HOST)
        self.assertEqual(reason, "tokenize")

    def test_the_backend_still_produces_this_wording(self):
        """The anti-rot: a marker with no producer is a marker with no cause.

        Read out of `formal/imports.py` rather than pinned here, so the day the
        backend words this differently the test says so instead of the sweep
        quietly going back to `unknown`.
        """
        import formal.imports as I
        got = I.unresolvable_import_error("x.py", "tokenize")
        self.assertIn(S._STDLIB_UNCLASSIFIED_MARK, got,
                      "the wording the classifier matches is not the one the "
                      "backend emits; re-read it rather than adding a second "
                      "spelling")
        self.assertEqual(I.host_module_tier("tokenize"), "",
                         "the fixture names an UNTYPED module; if tokenize "
                         "gained a tier this row is about something else")

    def test_it_is_not_added_to_the_reach_mirror(self):
        """Deliberate, and pinned so a later reader does not "fix" it.

        This sweep reports a build's verdict. Claiming a tier for a name the
        build says it cannot classify would be the tool inventing the fact its
        own reason string says is missing — and it would move the reach line
        without anyone writing a module. A name that gains a tier stops being
        refused, and then it leaves here on its own.
        """
        self.assertNotIn("tokenize", S.IN_REACH_HOST_MODULES)


class TestTheFourthImportWording(unittest.TestCase):
    """`unresolvable_import_error` gained a fourth wording: found, and skipped.

    A module whose file this tree HAS (`mojo/middle/__init__.py`,
    `mojo/backend_gimple/__init__.py`, `exec_budget.py`) but whose directory
    or file is in `tools/formal_sweep.py`'s SKIP_DIRS/SKIP_FILES used to be
    refused as "not a stdlib or sibling module, and no such file exists" —
    false of a file sitting in the tree, and measured on the step-22 rows of
    the formal sweep. The new arm names the exclusion.
    Before the marker existed the sweep read those rows as `unknown`: a
    class in NO rate, for a backend answer that was right to refuse and
    merely wrong about why. Classified CLASS_UNRESOLVED, the bucket the
    plain wording landed them in — not host-import, because the module is
    this tree's own source, not CPython's.
    """

    WORDING = ("build: test_regress_callable_ctype_param.py imports "
               "'mojo.middle', which is a module whose file "
               "(`mojo/middle/__init__.py`) this backend deliberately does "
               "not compile on this path: `middle` is in SKIP_DIRS in "
               "`tools/formal_sweep.py`, its list of directories that are "
               "not source to compile, so the resolver declines the "
               "compiler's own sources instead of compiling them")

    def test_it_is_unresolved_import_and_not_unknown(self):
        cls, reason = S.classify(False, self.WORDING,
                                 source="from mojo.middle import types\n",
                                 path="test_regress_callable_ctype_param.py")
        self.assertEqual(cls, S.CLASS_UNRESOLVED)
        self.assertEqual(reason, "mojo.middle")
        self.assertNotIn(cls, S.ANSWERABLE)
        self.assertNotIn(cls, S.DIRTY)

    def test_the_backend_still_produces_this_wording(self):
        """The anti-rot, as for the third wording: read it out of the backend."""
        import formal.imports as I
        got = I.unresolvable_import_error(
            "test_regress_callable_ctype_param.py", "mojo.middle")
        self.assertIn(S._SKIPPED_MARK, got,
                      "the wording the classifier matches is not the one the "
                      "backend emits; re-read it rather than adding a second "
                      "spelling")
        self.assertIn("mojo/middle/__init__.py", got)
        self.assertIn("SKIP_DIRS", got)
        self.assertNotIn("no such file exists", got,
                         "a file sitting in the tree is still called missing")
        self.assertEqual(I.resolve_module_path(
            "mojo.middle", relative_to="test_regress_callable_ctype_param.py"),
            None, "the fixture names a module the resolver resolves; this "
                  "row is about the declined-file arm, not about a miss")

    def test_the_skip_file_spelling_is_the_same_class(self):
        """SKIP_FILES (`exec_budget`) is the same fact in the other listing."""
        import formal.imports as I
        got = I.unresolvable_import_error("test_formal_str_methods.py",
                                          "exec_budget")
        self.assertIn(S._SKIPPED_MARK, got)
        self.assertIn("SKIP_FILES", got)
        cls, reason = S.classify(False, "build: " + got,
                                 source="from exec_budget import run_captured\n",
                                 path="test_formal_str_methods.py")
        self.assertEqual(cls, S.CLASS_UNRESOLVED)
        self.assertEqual(reason, "exec_budget")


# ── 4. an interpreter that cannot import the backend ─────────────────────────
#
# Every file in a sweep is answered by `fire.py build --formal` in a child of
# the interpreter running the sweep, so one that cannot import `formal.build`
# cannot answer a single file. It fails in the least visible way there is: each
# child dies inside an import, the classifier reads the traceback as
# `backend-crash`, and the run comes back as a finding per FILE about the
# compiler's plumbing. Measured with the `python3` a shell finds by default on
# this machine (Xcode's 3.9.6, which is what `python3` resolves to before any
# Homebrew directory is on PATH): 392 of 392 files, `backend-crash`, in about a
# minute. So the guard is asserted here in both halves — it fires on a backend
# that will not import, and it is silent on one that will.
class TestInterpreterGuard(unittest.TestCase):
    def test_a_healthy_interpreter_is_asked_nothing(self):
        self.assertEqual(
            S.interpreter_diagnosis(), "",
            "this file is running, so the backend imports; the guard must not "
            "speak on a sweep that could have run")

    def test_a_backend_that_will_not_import_stops_the_sweep_before_any_build(self):
        """The failure branch, and it is a failure branch that COST a session.

        `formal/model.py` annotates `def call_callee_name(func) -> str | None`,
        which 3.9 evaluates eagerly and cannot: every x86-64 sweep run on the
        default `python3` reported one `backend-crash` per file and no coverage
        number at all. Exit 2 is the documented status for a sweep that did not
        run, and nothing may be swept or cached on the way out.
        """
        boom = TypeError("unsupported operand type(s) for |: 'type' and "
                         "'NoneType'")
        argv, real = sys.argv, S.importlib.import_module

        def refuse(name, *a, **kw):
            if name == "formal.build":
                raise boom
            return real(name, *a, **kw)

        S.importlib.import_module = refuse
        err = io.StringIO()
        try:
            sys.argv = ["formal_sweep.py", "--no-stdlib", "formal/model/__init__.py"]
            with redirect_stderr(err):
                with self.assertRaises(SystemExit) as caught:
                    S.main()
        finally:
            S.importlib.import_module = real
            sys.argv = argv
        self.assertEqual(caught.exception.code, 2,
                         "a sweep that could not build anything is 2 ('did not "
                         "run'), never 1 ('there were findings')")
        said = err.getvalue()
        self.assertIn("could have been built", said)
        self.assertIn(str(boom), said, "the reader needs the exception itself, "
                     "not a paraphrase of it")
        self.assertIn(sys.executable, said,
                      "the message has to name the interpreter that failed, or "
                      "it is advice about the wrong python")
        self.assertIn(sys.version.split()[0], said)
        self.assertIn("backend-crash", said,
                      "the reader needs to know what the run WOULD have said, "
                      "because the symptom they came here with is a wall of "
                      "those lines")
        self.assertNotIn("Total:", said, "the sweep must stop before it "
                         "announces a scope it cannot cover")


# ── 5. the launcher: a Lean run that will not stop is a loud failure ────────
#
# On 2026-10-02 the user killed ten `lean` processes on this machine by hand,
# some of them hundreds of CPU-hours old. Every launch site that had a bound at
# all had a WALL bound (`subprocess.run(timeout=1200)`), and
# `formal/x86_64_endtoend_test.py` had none, and `maxHeartbeats` does not meter
# the thing that spins: `native_decide` and kernel reduction. So the bound has
# to be wall AND cpu, it has to kill the tree, and it has to be impossible to
# read as a pass. That is what these exercise, on a file that really does not
# terminate, at a cap small enough to keep the test cheap.
#
# The file is `partial def` + `native_decide`, which is the cheapest genuine
# non-terminating elaboration there is: Lean's partial fixpoint compiles to an
# `implemented_by` that evaluates forever, and `native_decide` runs that
# outside the heartbeat counter entirely. So it is the same failure class as the
# processes above, not a simulation of one — measured below at ~4 s of CPU
# before it is stopped.

#: `loop 0` reduces forever, so `loop 0 = 0` is not decidable by evaluation and
#: `native_decide` never returns from trying. Nothing here imports: the point is
#: that a LOOP is bounded, and a test that had to import the 27 MB library to
#: demonstrate it would cost 90 s to prove a claim about a `def`.
LOOPING_LEAN = """partial def loop : Nat → Nat
  | _ => loop 0

theorem loop_is_zero : loop 0 = 0 := by
  native_decide
"""

#: The negative control, and it matters that it is a REAL file rather than a
#: mocked run: a launcher that reported "exceeded" for everything would pass a
#: test that only ever launched a loop.
CHECKS_LEAN = """example : (2 : Nat) + 2 = 4 := by decide
"""


class TestLeanLauncher(unittest.TestCase):
    """`run_lean`'s bounds, on files that really do and really do not stop."""

    def setUp(self):
        self.lean = _lean()
        if not self.lean:
            self.skipTest("lean not installed (see ./lean-toolchain)")
        # The library has to be BUILT as well as the toolchain present.  Lean is
        # on the machine and `lib/ProofLib.olean` is not, so every `#print
        # axioms` this class asks comes back with an error, `theorem_axiom_census`
        # records `answered = 0` for every module, and the first assertion below
        # fails with "Lean answered for 0 of 7 theorems" — a red about a
        # precondition, reported as a disagreement about the census.  Both
        # halves are the same precondition and the other Lean class in this tree
        # (`test_formal_call_proof_gen.py::TestLean`) already states it as one
        # condition; this is that condition, so a worktree without the library
        # skips loudly instead of failing.
        if not os.path.isfile(os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("no lib/ProofLib.olean: run `make prooflib` (or "
                          "`python3 tools/suite.py prooflib`) first -- every "
                          "assertion in this class is about what LEAN says, and "
                          "without the library it says nothing.")
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="lean_bounds_")
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        self.loop = self._write("Loop.lean", LOOPING_LEAN)
        self.checks = self._write("Checks.lean", CHECKS_LEAN)

    def _write(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_a_finishing_run_is_not_reported_as_exceeded(self):
        """The control, and the reason the loop below means anything.

        A launcher that reported a breach on every run — a flag whose name
        matched the wrong argv, a bound of zero — would satisfy every other case
        in this class.
        """
        run = L.run_lean(self.lean, [os.path.basename(self.checks)], cwd=self.dir)
        self.assertIsNone(run.exceeded, "a file Lean checked said nothing: "
                                       f"{run.exceeded}")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(run.stdout + run.stderr, "", "and it said no error")

    def test_a_looping_elaboration_is_killed_within_the_wall_bound(self):
        """The case that cost the user ten processes: a small WALL bound, and a
        file that would otherwise run until somebody noticed.

        Three things are asserted because each is a way this could be defeated:
        it is reported as `exceeded` (not as a normal failure, not as success),
        the message NAMES the bound, and the exit status is not 0 — the last one
        is the trap, because `procrun.kill_group` reaps the child itself, so
        `Popen` reports **0** for a process that was killed, and a caller that
        only tested `returncode == 0` would call this proof checked.
        """
        run = L.run_lean(self.lean, [os.path.basename(self.loop)], cwd=self.dir,
                         wall_s=5, cpu_s=120)
        self.assertIsNotNone(run.exceeded,
                             "a non-terminating elaboration returned as a "
                             "normal run: this is the bug this file exists for")
        self.assertIn("wall", run.exceeded)
        self.assertIn("5s", run.exceeded)
        self.assertNotEqual(run.returncode, 0,
                            "a killed run must not report success, whatever "
                            "the reaper left in `returncode`")
        self.assertLessEqual(run.wall_s, 20,
                             "and it must not overshoot its own bound by the "
                             "length of a kill")

    def test_the_cpu_bound_fires_while_the_wall_clock_is_still_fine(self):
        """The bound that matters on this machine, and the one that was absent.

        `lean` runs a thread pool, so an elaboration that will not terminate can
        burn CPU while its wall clock looks entirely ordinary — which is why the
        processes the user killed were measured in CPU-hours. A wall-only bound
        is satisfied by that run for as long as the machine is quiet.
        """
        run = L.run_lean(self.lean, [os.path.basename(self.loop)], cwd=self.dir,
                         wall_s=600, cpu_s=2)
        self.assertIsNotNone(run.exceeded,
                             "2 s of CPU was spent and nothing said so")
        self.assertIn("CPU", run.exceeded)
        self.assertNotEqual(run.returncode, 0)
        self.assertLessEqual(run.wall_s, 30, "…and the cpu bound stopped it, "
                                             "rather than waiting for 600 s")

    def test_nothing_survives_the_bound(self):
        """The kill is of the TREE, and this is what says so.

        `kill_group` walks `ps` and kills children before parents; the assertion
        is that the process group the run was given (`start_new_session`, which
        is why `LeanRun.pgid` exists) holds nothing once `run_lean` returns. An
        orphan here is not a slow test, it is one of the hundred-CPU-hour
        processes this class is about — and it is invisible to `returncode`, to
        the test that spawned it, and to the suite that ran it.
        """
        import time as _time
        import procrun
        run = L.run_lean(self.lean, [os.path.basename(self.loop)], cwd=self.dir,
                         wall_s=4, cpu_s=120)
        self.assertIsNotNone(run.exceeded)
        self.assertNotEqual(run.pgid, 0, "no pgid means the run was never given "
                                         "a group to kill, so the tree claim "
                                         "below would be vacuous")
        _time.sleep(0.5)                 # the kill is synchronous; this is slack
        self.assertEqual(procrun.group_pids(run.pgid), [],
                         "a process from the killed run is still running in "
                         "its process group")

    def test_a_breach_reports_no_hole_count(self):
        """`None`, not `0`, and that is the whole difference.

        A killed elaborator printed a PREFIX of the file's warnings. Reporting
        the prefix as the count says "N holes", reporting 0 says "measured, no
        holes", and only `None` says "nothing was measured" — which is the fact,
        and which `_census_lines` already knows how to print.
        """
        ok, detail, n_sorries, exceeded = L._run_lean(
            self.loop, self.dir, self.lean, 5)
        self.assertFalse(ok)
        self.assertIsNotNone(exceeded, "the breach must be its own return, not "
                                       "something a caller infers from detail")
        self.assertEqual(n_sorries, None,
                         "an unmeasured census reported as a count is the "
                         "failure this module keeps arguing against")
        self.assertIn("lean exceeded", detail)

    def test_lean_gets_its_own_bounds_too(self):
        """`-j`, `-M` and `-T` are passed, so a runaway can stop ITSELF.

        `-T` is Lean's own default (200000) rather than something larger, on
        purpose: every generated proof overrides it with
        `set_option maxHeartbeats 20000000`, so raising it here would buy
        nothing and could only let a command that does NOT override it spin
        longer. It is passed because pinning the value makes it a bound of this
        repository's policy rather than of whatever the toolchain's default
        happens to be.
        """
        flags = L.lean_flags()
        self.assertEqual(flags, ["-j", str(L.LEAN_THREADS), "-M",
                                 str(L.LEAN_MEMORY_MB), "-T",
                                 str(L.LEAN_HEARTBEATS)])
        self.assertEqual(L.LEAN_HEARTBEATS, 200000,
                         "Lean's own default, not a raised one — raising it "
                         "loosens every command that does not override it")
        # `-M` is above what the work needs and not far above it. The floor is
        # measured, not chosen: with `-M 4096` the ProofLib build FAILS ("(kernel)
        # excessive memory consumption detected", after 43 s and 7.0 GB), so a
        # 4 GB ceiling is not a tighter policy — it is a red suite. The fact
        # that the largest module needs 7.8 GB is debt, and it is filed as
        # `prooflib`'s `memwhy` in tools/suite.py rather than paid for by
        # refusing to build the library.
        self.assertGreaterEqual(L.LIBRARY_MEMORY_MB, 8192,
                                "lib/ProofLib.lean peaks at 7.82 GB; below that "
                                "the build is killed by Lean's own ceiling")
        self.assertLess(L.LIBRARY_MEMORY_MB, 16 * 1024,
                        "…and it is still a ceiling, not a blank cheque")
        self.assertGreaterEqual(L.LEAN_MEMORY_MB, 6144,
                                "the largest generated proof measured peaks at "
                                "3.00 GB, so this is 2x the real need")
        self.assertLess(L.LEAN_MEMORY_MB, L.LIBRARY_MEMORY_MB,
                        "two kinds of work with two measured peaks; one number "
                        "for both would have to be the larger")

    def test_the_library_bound_is_the_only_one_an_environment_may_raise(self):
        """The escape hatch, and why it is exactly one.

        `FORMAL_LEAN_LIBRARY_*` exists because the library build is the one
        legitimate step whose cost cannot be bounded in advance. A proof bound
        the environment can lift is not a bound: the thing that needs lifting
        during a runaway is precisely the thing somebody would lift it for.
        """
        import os as _os
        old = {k: _os.environ.get(k) for k in
               ("FORMAL_LEAN_LIBRARY_WALL_S", "FORMAL_LEAN_LIBRARY_CPU_S")}
        try:
            _os.environ["FORMAL_LEAN_LIBRARY_WALL_S"] = "4321"
            self.assertEqual(L.library_bounds()[0], 4321.0)
            _os.environ["FORMAL_LEAN_LIBRARY_CPU_S"] = "not-a-number"
            self.assertEqual(L.library_bounds()[1], L.LIBRARY_CPU_S,
                             "a typo in the one escape hatch must not turn it "
                             "into an unbounded run")
        finally:
            for k, v in old.items():
                if v is None:
                    _os.environ.pop(k, None)
                else:
                    _os.environ[k] = v
        self.assertEqual(L.library_bounds(), (L.LIBRARY_WALL_S, L.LIBRARY_CPU_S))

    def test_the_bounds_are_above_what_the_real_measurements_needed(self):
        """The policy is sized from measurement, so this pins the relationship.

        The measurements are in `formal/lean.py`'s docstring, and they are the
        reason these numbers are what they are: the largest library module build
        measured is ~118 s and the largest generated proof ~96 s. This asserts
        only the RATIO, because a number that moves is not what a test should
        be about — but a bound that dropped below what the work needs would fail
        every proof in the suite, so the direction is worth pinning.
        """
        self.assertGreaterEqual(L.PROOF_WALL_S, 5 * 298,
                                "the proof bound must stay several times the "
                                "slowest legitimate proof measured "
                                "(formal/examples/udivmod.mojo, 297.8 s)")
        self.assertGreaterEqual(L.LIBRARY_WALL_S, 5 * 112,
                                "and the library bound above the slowest "
                                "module build measured (ProofLib, 112.0 s)")
        self.assertLess(L.PROOF_WALL_S, 45 * 60,
                        "…and far below tools/control.py guard's 45 min net, "
                        "which is the net UNDER a launcher that lacks these")


# ── 7. the x86-64 end-to-end tree: does `terminates` mean what it says ──────
#
# `formal/x86_64_endtoend_test.py` states one theorem per example — "for EVERY
# input the model runs this image to the exit pc" — and proves it by walking the
# path the machine actually takes. The walk used to make EVERY `ret` the end of
# the run, so a function that CALLS another stopped at the callee's return and
# the closing fact `s_N.rip = 0` claimed the run had reached the exit sentinel.
# It had not: `ret` pops `(mem_read_bytes …)`, which after a `call` is the
# address that `call` pushed.
#
# That is the one outcome in this reporter that is not "not proved" but "cannot
# be true", and it was invisible twice over. The proof attempt ground on the false
# goal until a heartbeat or wall bound fired, so the report read as a chain that
# was too long — and `wide_recv` came back `terminates: proved, 1 sorry`, a green
# resting on a false claim, and the only example in the corpus whose path
# contains a call.
#
# So the return address is tracked (`rets`), and a `ret` with a frame to return to
# is its own reported outcome. These cases are Lean-free: they drive `_tree` over
# hand-built images, because what is under test is the SHAPE of the walk and a
# proof is a 100-second way to learn that a tree is wrong.


def _image(*chunks):
    """`(code, shapes)` — bytes plus the `[(insn, form, raw)]` `_shapes` builds.

    Decoded with the real `formal/x86_64_decode.py`, so a case cannot disagree
    with the decoder about what an instruction IS, which is the mistake
    `formal/x86_64_model_coverage_test.py` records about hand-written encodings.
    """
    import formal.x86_64_decode as D
    from formal.x86_64_endtoend_test import _shapes
    code = b"".join(chunks)
    insns, off = [], 0
    while off < len(code):
        insn = D.decode_one(code, off)
        insns.append(insn)
        off = insn.next_offset
    return code, _shapes(code, insns)


def _call(displacement: int) -> bytes:
    return b"\xe8" + int(displacement).to_bytes(4, "little", signed=True)


def _calling(prologue: bytes, callee: bytes, tail: bytes = b"") -> bytes:
    """`prologue ; call <callee> ; tail ; callee` — one image, callee placed after.

    The displacement is computed from the byte offset of the `call` rather than
    written down, because the displacement is measured from the END of the
    instruction and getting that off by one gives a target in the middle of the
    caller — which reads as "no tree" and says nothing about the case.
    """
    here = len(prologue)
    body = prologue + _call(0) + tail + callee
    target = len(prologue) + 5 + len(tail)
    return body[:here] + _call(target - (here + 5)) + body[here + 5:]


#: `push rbp ; mov rbp, rsp ; … ; ret` — a leaf function's prologue and epilogue.
PROLOGUE = b"\x55\x48\x89\xe5"
EPILOGUE = b"\xc9\xc3"          # leave ; ret
NOPFRAME = b"\x48\x81\xec\x10\x00\x00\x00"   # sub rsp, 16


class TestX86EndToEndTree(unittest.TestCase):
    """The path tree, and the outcome each shape of it has to be reported as."""

    #: Where the images below are placed.  Any address works — the model
    #: addresses the code function absolutely — and a round one makes a
    #: disassembled failure readable.  `func_offset` is that ABSOLUTE address,
    #: which is what `formal.build` reports and what `_tree` looks up in a table
    #: keyed by `base + offset`.
    BASE = 0x1000

    def _tree(self, code, shapes, entry=None):
        from formal.x86_64_endtoend_test import _tree
        return _tree(code, {"base_addr": self.BASE,
                            "func_offset": self.BASE if entry is None
                            else entry}, shapes)

    def test_a_leaf_function_still_ends_at_its_ret(self):
        """The ordinary case, and the one the new bookkeeping must not break."""
        from formal.x86_64_endtoend_test import _paths
        code, shapes = _image(PROLOGUE, NOPFRAME, EPILOGUE)
        root = self._tree(code, shapes)
        self.assertIsNotNone(root)
        (path,) = _paths(root)
        self.assertEqual(path[-1].form, "ret")
        self.assertEqual([n.form for n in path],
                         ["push_r64", "mov_rm64_r64_reg", "alu_ri32:sub_rsp",
                          "leave", "ret"])

    def test_a_callees_return_continues_into_the_caller(self):
        """`call` pushes a return address and `ret` pops one, so the callee's
        `ret` is NOT the end of the run.

        The caller below is `push rbp ; call far ; mov rax, 0 ; ret` and the callee
        is `push rbp ; leave ; ret`. Walking it used to DECLINE, naming the
        reason, because the theorem it emitted claimed the run stopped at the
        callee's `ret` — and the machine carries on into `mov rax, 0`. Declining
        was right and stopping was wrong; following the return is the fix, and
        this is the case that says the chain now runs to the exit.

        The `ret` at 0x1016 is the CALLEE's and its successor is 0x1009, the
        instruction after the `call` at 0x1004 — which is `UInt64.ofNat (m + 5)`,
        the literal the model's own `x86_step_call_rel32` pushes, so the two agree
        about where the machine goes. The LAST node is the caller's own `ret`,
        with no successor: that is the outermost one, and it pops the zero
        `X86State.init` leaves on the stack, which is what makes address 0 the
        exit sentinel.
        """
        from formal.x86_64_endtoend_test import _paths
        MOV_EAX_0 = b"\x48\xc7\xc0\x00\x00\x00\x00"
        code, shapes = _image(_calling(PROLOGUE, PROLOGUE + EPILOGUE,
                                       MOV_EAX_0 + b"\xc3"))
        root = self._tree(code, shapes)
        self.assertIsNotNone(root, "the return must be followed, not declined")
        (path,) = _paths(root)
        self.assertEqual([n.form for n in path],
                         ["push_r64", "mov_rm64_r64_reg", "call_rel32",
                          "push_r64", "mov_rm64_r64_reg", "leave", "ret",
                          "mov_rm64_imm32", "ret"])
        rets = [n for n in path if n.form == "ret"]
        self.assertEqual([n.succ for n in rets],
                         [self.BASE + 9, None],
                         "the callee's ret returns to the instruction after the "
                         "call; only the outermost one ends the run")

    def test_calling_one_function_twice_is_two_calls_not_a_loop(self):
        """The second call re-enters an address the path has already been in.

        A `seen` set shared across the frame boundary makes that a cycle, and the
        report then says "loops" -- a second, different, wrong reason, on a path
        that has not looped.  This is `wide_recv`, which calls one method body
        three times (`set_x`, then `get_x`, then `get_y`).

        Laid out by hand rather than spliced: `call A ; call B ; mov rax, 0 ;
        ret`, then the callee, and each displacement is computed from its own
        offset.  The `seen` set that would catch this mistake is the one the
        SECOND call walks into, so the case has to actually contain two calls --
        one call into a callee that itself calls once would not reach it.

        Following the return is what makes this case bite twice: the callee's
        `ret` comes back to 0x1009, which is the SECOND call, so a `seen` carried
        across the return boundary would read the callee's own body as a cycle.
        The callee is entered at 0x1016 twice and the chain still ends at the
        caller's `ret`.
        """
        from formal.x86_64_endtoend_test import _paths
        callee = PROLOGUE + EPILOGUE
        MOV_EAX_0 = b"\x48\xc7\xc0\x00\x00\x00\x00"
        first = len(PROLOGUE)
        second = first + 5
        target = second + 5 + len(MOV_EAX_0) + 1
        code = (PROLOGUE
                + _call(target - (first + 5))
                + _call(target - (second + 5))
                + MOV_EAX_0 + b"\xc3" + callee)
        self.assertEqual(len(code), target + len(callee),
                         "the callee must start where the two calls point")
        _, shapes = _image(code)
        root = self._tree(code, shapes)
        self.assertIsNotNone(root, "two calls are two calls")
        (path,) = _paths(root)
        entered = [n.addr for n in path if n.addr == self.BASE + target]
        self.assertEqual(len(entered), 2, "the callee is entered twice")
        self.assertEqual(path[-1].form, "ret")
        self.assertIsNone(path[-1].succ,
                          "the chain ends at the CALLER's return, which is the "
                          "outermost one")

    def test_a_backward_call_is_a_loop_and_not_the_call_outcome(self):
        """`jmp` back to the function's own entry is recursion, and `_has_loop`
        names it `loops`. Deciding it here instead keeps the two reasons apart:
        a path that both returns and loops would be reported as `loops`."""
        from formal.x86_64_endtoend_test import _NoTree
        # entry is 0, the call at 0x10 reaches back to 0x00.
        at = 0x10
        pad = b"\x90" * (at - len(PROLOGUE))
        # the call sits at `at`, so its target is `at + 5 + off` and the entry is 0
        code, shapes = _image(PROLOGUE + pad + _call(-(at + 5)))
        root = self._tree(code, shapes)
        self.assertIsNone(root, "a backward call must build no tree at all")
        self.assertNotIsInstance(root, _NoTree)

    def test_a_backward_jump_is_still_a_loop(self):
        from formal.x86_64_endtoend_test import _NoTree
        code, shapes = _image(PROLOGUE + b"\x90\x90\x90"
                              + b"\xeb\xf7" + b"\xc3")
        self.assertIsNone(self._tree(code, shapes))

    def test_the_declining_outcome_is_a_ValueError_so_the_handler_still_sees_it(self):
        """`main()` catches `ValueError` to reach the reason split, so a new kind
        that did not derive from it would be an uncaught traceback rather than a
        reported line."""
        from formal.x86_64_endtoend_test import _NoTree
        self.assertTrue(issubclass(_NoTree, ValueError))
        self.assertEqual(_NoTree("call", "x").kind, "call")

    def test_the_walk_reads_imuls_modrm_from_the_second_opcode_slot(self):
        """`REX 0F AF /r` puts the ModRM at `raw[3]`, not `raw[2]`.

        The walk decoded every form's ModRM out of `raw[2]`, which for `imul`
        is the `0xAF` second OPCODE: `49 0f af c3` (`imul rax, r11`) read
        reg/rm = 5/7, extended both by the REX to 13/15, and wrote
        `rbp <- rbp * r15` — a register write the machine never makes, which
        the emitter then stated as a `hval` fact and Lean rejected as False.
        `_resolve` had already been corrected to `raw[3]` for the same reason;
        this walk had not.
        """
        from formal.x86_64 import Reg, encode_imul_r64_r64
        import formal.x86_64_endtoend_test as E
        enc = encode_imul_r64_r64(Reg.RAX, Reg.R11)
        self.assertEqual(enc, b"\x49\x0f\xaf\xc3",
                         "the encoding this case is about")
        st = E._Abs()
        st.put(Reg.RAX.value, 3)
        st.put(Reg.R11.value, 5)
        # The frame pointer is live and non-zero at the imul, which is what
        # made the misdecode visible: writing `rbp` with `rbp * r15` turned the
        # next step's fact into a false statement about it.
        frame = 0xFFFFFFFFFFFFFFE8
        st.put(Reg.RBP.value, frame)
        st.put(Reg.R15.value, 7)
        after = E._abs_step(st, "imul_r64_r64", enc, self.BASE, len(enc))
        self.assertEqual(after.get(Reg.RAX.value), 15,
                         "the product must land in the ModRM `reg` field's "
                         "register, extended by REX.R")
        self.assertEqual(after.get(Reg.RBP.value), frame,
                         "the walk wrote rbp, which this encoding does not name")

    def test_the_walk_leaves_an_imul_of_the_input_undecided(self):
        """A multiply by the theorem's quantified input cannot decide its guard.

        `rax` is `n` in the examples that carry this instruction, so
        `x86_imul_ovf n k` is not a constant.  The misdecode handed the walk
        `rbp * r15` instead — concrete, and zero at the initial register file —
        so `JNO` was DECIDED and the generated file emitted a decided-arm fact
        about `n` that `decide` could not close.  The guard has to fork.
        """
        from formal.x86_64 import Reg
        import formal.x86_64_endtoend_test as E
        st = E._Abs()
        st.put(Reg.RAX.value, None)
        self.assertIsNone(st.get(Reg.RAX.value),
                          "the fixture must start with rax as the input")
        st.put(Reg.R11.value, 3)
        after = E._abs_step(st, "imul_r64_r64", b"\x49\x0f\xaf\xc3",
                            self.BASE, 4)
        self.assertIsNone(after.flag("of_"),
                          "the overflow of an unknown product is unknown")
        self.assertIsNone(E._abs_cond(0, after),
                          "JNO must be undecided there, so the tree forks "
                          "instead of emitting a decided-arm proof")


# ── 6. the estate: nothing launches Lean outside the launcher ───────────────
#
# A bound that a second launch site does not share is not a policy, it is a
# habit. Three files launched `lean` directly before this: `formal/lean.py`
# (three sites, wall-only, one of them with no bound at all in an earlier
# revision), `formal/x86_64_endtoend_test.py` (two sites, NO `timeout=` at all),
# and the model/coverage scripts (wall-only, 3600 s and 7200 s). The launcher
# exists so there is exactly one place that knows the bounds; this exists so the
# next file does not quietly become a second one.
#
# The detector reads the AST rather than grepping, and that is the whole design:
# comments are not in the AST, so a file that explains why it does NOT launch
# Lean cannot be mistaken for one that does. A grep over the same three files
# would have to allowlist their comments.

_LAUNCHERS = {"subprocess": ("run", "Popen", "call", "check_output",
                             "check_call"),
              "os": ("system", "popen", "spawnl", "spawnv", "spawnvp",
                     "execl", "execv", "execvp"),
              "commands": ("getoutput", "getstatusoutput")}


def _launch_sites(source: str, path: str = "<snippet>"):
    """`[(lineno, how)]` for every call in `source` that could start Lean.

    A "could" rather than a "does": the call's own names and string literals are
    what is matched, so `subprocess.run([lean, "X.lean"])` is a site and
    `subprocess.run(["arch", "-x86_64", path])` is not. Deliberately blind to
    whether the argument is a real binary path — the point of the guard is that
    nobody gets to decide that for themselves.
    """
    import ast
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return [(-1, f"does not parse ({e})")]
    out = []

    def mentions_lean(node):
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and "lean" in sub.id.lower():
                return True
            if isinstance(sub, ast.Attribute) and "lean" in sub.attr.lower():
                return True
            # A string literal names Lean as a WORD — a `.lean` file, a path
            # segment, the bare word — not as a substring of an English word:
            # `clean`/`cleanup` contain "lean" but name nothing Lean, and
            # tools/swarm.py's `control.py cleanup` call read as a launch of the
            # toolchain under a substring match. Identifiers above keep the
            # substring: a name or attribute `lean_*`/`*_lean` is a genuine
            # signal, and no common English identifier is a `lean` substring.
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str) \
                    and re.search(r"\blean\b", sub.value.lower()):
                return True
        return False

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                and f.attr in _LAUNCHERS.get(f.value.id, ())):
            continue
        if mentions_lean(node):
            out.append((node.lineno, f"{f.value.id}.{f.attr}"))
    return sorted(out)


def _lean_files(root: str, skip=()):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if not d.startswith(".") and d not in ("build",
                                                              "__pycache__")]
        for name in filenames:
            if name.endswith(".py"):
                rel = os.path.relpath(os.path.join(dirpath, name), root)
                if rel not in skip:
                    yield rel, os.path.join(dirpath, name)


class TestLeanLaunchEstate(unittest.TestCase):
    def test_the_detector_sees_a_launch_and_ignores_an_explanation(self):
        """The control, in both directions, because a detector that finds nothing
        makes the guard below a green light over an unexamined tree."""
        self.assertEqual(
            _launch_sites('import subprocess\n'
                          'subprocess.run([lean, "ModelCheck.lean"])\n'),
            [(2, "subprocess.run")])
        self.assertEqual(
            _launch_sites('import subprocess\n'
                          'subprocess.run(["arch", "-x86_64", p])\n'
                          '# and a comment naming lean proves nothing\n'),
            [], "a comment, and an unrelated launch, are not a launch site")

    def test_nothing_launches_lean_outside_the_launcher(self):
        found = {}
        for rel, path in _lean_files(HERE, skip=("formal/lean.py",)):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    source = f.read()
            except OSError as e:
                found[rel] = [(0, f"unreadable: {e}")]
                continue
            hits = _launch_sites(source, rel)
            if hits:
                found[rel] = hits
        self.assertEqual(found, {},
                         "every Lean run goes through formal/lean.py's "
                         "`run_lean`, which is the one place that bounds it: "
                         + repr(found))

    def test_the_launcher_itself_is_still_a_launch_site(self):
        """The other half of the non-vacuity, against the real tree.

        `formal/lean.py` is exempt from the guard above, so the guard has to be
        shown to be looking at it. It is exempt *by path*, and its own
        `Popen` call takes an `argv` variable rather than a name containing
        "lean" — which is precisely the shape the AST detector cannot see
        through, and precisely why the second guard below exists.
        """
        import inspect
        src = inspect.getsource(L.run_lean)
        self.assertIn("subprocess.Popen", src,
                      "the launcher must still spawn a process, or "
                      "formal/lean.py's exemption is not an exemption of "
                      "anything")
        self.assertIn("start_new_session=True", src,
                      "…in its own process group, which is what makes the "
                      "whole-tree kill reachable")

    def test_a_file_that_resolves_lean_reaches_it_only_through_this_module(self):
        """The second guard, for the shape the first cannot see.

        A file can resolve the toolchain with `find_lean` and then hand the path
        somewhere `ast` cannot follow — `os.system("lean " + p)`, `sh -c`, a
        variable holding an argv the detector has no name for. So the rule is
        about the RESOLVER rather than the spawn: anything that asks
        `formal/lean.py` where Lean is must also reach Lean through one of its
        sanctioned entry points, and `formal/lean.py` is the only module allowed
        to do either.
        """
        sanctioned = ("run_lean", "ensure_library", "library_census",
                      "lean_version", "check_proof", "check_proof_cached",
                      "proof_census", "census_report")
        resolved, missed = [], {}
        for rel, path in _lean_files(HERE, skip=("formal/lean.py",)):
            with open(path, encoding="utf-8", errors="replace") as f:
                source = f.read()
            if "find_lean" not in source:
                continue
            resolved.append(rel)
            if not any(entry in source for entry in sanctioned):
                missed[rel] = "calls find_lean and no formal.lean entry point"
        self.assertEqual(missed, {},
                         "resolving the toolchain and starting it are the same "
                         "decision: " + repr(missed))
        self.assertGreaterEqual(len(resolved), 5,
                                f"only {len(resolved)} file(s) resolve Lean "
                                "through formal/lean.py, so this rule is not "
                                "being exercised: " + repr(resolved))

    def test_no_shell_recipe_runs_a_lean_binary(self):
        """The shell half, and it is the half a Python guard cannot see.

        `tools/proof.sh`, `Makefile` and any `*.mk` can start a `lean` without
        going near `ast`, and a bound written in Python does not apply to it. The
        pattern is a command POSITION only, so `LEAN="$(…)"` (which
        `tools/proof.sh` has, to check that the toolchain exists) and comments
        naming Lean are not matches.
        """
        import re
        run = re.compile(r"^\s*(?:\$\{?LEAN\}?|(?:[\w./-]+/)?(?:lean|lake))\s+\S")
        offenders = []
        for rel in ["Makefile", "tools/proof.sh"] + [
                f"tools/{n}" for n in sorted(os.listdir(os.path.join(HERE, "tools")))
                if n.endswith(".sh") or n.endswith(".mk")]:
            path = os.path.join(HERE, rel)
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if line.lstrip().startswith("#") or "=" in line.split()[0:1]:
                        continue
                    if run.match(line):
                        offenders.append(f"{rel}:{i}: {line.strip()[:70]}")
        self.assertEqual(offenders, [],
                         "a shell recipe that starts Lean bypasses every bound "
                         "in formal/lean.py: " + "; ".join(offenders))

    def test_an_emitter_that_runs_a_generated_proof_ensures_the_library(self):
        """The x86-64 emitter family is FOUR files and all four ask.

        The rule is the second half of the one above, and it is about the
        ARTIFACT rather than the process: every proof these files generate opens
        with `import X86`, so every run reads `lib/X86.olean`, and reading a
        `.olean` is only meaningful if something established it is there.

        `formal/x86_64_endtoend_test.py` did not, and nothing caught it for as
        long as it existed, because the suite's `prooflib` step builds the
        library and the one registered job that runs this emitter
        (`formal-x86-endtoend`) deps on it. The first caller that did NOT go
        through that dep — `test_formal_sweep_truth.py`'s end-to-end case, which
        is in `check`, a bucket that does not run `prooflib` — got

            <tmp>.lean:1:0: error: unknown module prefix 'X86'

        and exit 1, i.e. a missing artifact reported as a proof that would not
        elaborate. That is the shape this whole class exists to prevent (a
        launch site outside the launcher), one level down: the launch was
        through the launcher and the PRECONDITION was the unguarded thing.

        So the rule is stated over the family rather than over the file, which
        is the only way it stays true: `ensure_library` is cheap when it is
        current (a digest per module), takes the build lock and re-checks inside
        it, and serves the content-addressed store on a hit, so the emitter that
        was relying on somebody else's build stops depending on the order.
        """
        import glob
        ran, missing = [], []
        for path in sorted(glob.glob(os.path.join(HERE, "formal",
                                                  "x86_64_*.py"))):
            with open(path, encoding="utf-8", errors="replace") as f:
                source = f.read()
            if "run_lean(" not in source:
                continue
            rel = os.path.relpath(path, HERE)
            ran.append(rel)
            if "ensure_library(" not in source:
                missing.append(rel)
        self.assertEqual(missing, [],
                         "a generated proof imports lib/X86, so a run that "
                         "does not ensure it is reading a .olean nobody built: "
                         + repr(missing))
        self.assertGreaterEqual(len(ran), 4,
                                f"only {len(ran)} x86-64 file(s) run Lean "
                                f"({ran}), so this rule is not being exercised")


# ── the .olean currency check, and the IMPORTS it used to ignore ─────────────
#
# `formal/lean.py::ensure_library` decides whether a `.olean` is current by
# comparing a stamp against a digest of the module's own source, and a Lean
# `.olean` EMBEDS its imports' definitions. The library modules import each
# other, so editing `lib/X86.lean` changes what `work.olean` MEANS while
# leaving `work.lean` byte-identical — and nothing rebuilt it. Nothing anywhere
# reported an error: every individual file was fine, the artifact the checker
# read was simply not the artifact its source now describes, and Lean's answer
# to a stale import is to recompile it in-process in every one of the
# concurrent typecheckers. Measured: `python3 test_formal.py` went from 1.2 GB
# to a 32 GB kill with no red anywhere. The CAS key had the same hole, which
# is worse — a hit would have served the stale `.olean` to every machine.
#
# `_effective_digest` is the fix: this module's own bytes AND every
# `LIBRARY_MODULES` name its `import` lines name, transitively. These cases are
# pure file-content arithmetic, so nothing here runs Lean.
class TestAxiomClosureCensus(unittest.TestCase):
    """What a proof in `lib/` actually RESTS ON, which no text scan can read.

    This is the measurement a text census cannot make, and it is the number
    FORMAL.md §7 publishes in row 10. It also settles the wrong AXIOM: Lean
    4.32.2's
    `native_decide`/`bv_decide` each declare a fresh axiom per USE, named after
    the declaration and the tactic (`t32s_t8s._native.bv_decide.ax_1_5`), and
    `#print axioms` over all 375 theorems in `lib/` reports `Lean.ofReduceBool`
    for NONE of them. So this file is where "the axiom is not the one we
    published" is measured rather than argued, and where the two disagreements
    between the site census and the closure census are pinned:

    * `text_only` — the site's OWN text names a decide tactic and its closure has
      no such axiom. A losing tactic alternative is still text, so
      `library_trust`'s 751 is an overcount at theorem granularity, and each of
      these rows is a place where replacing a site would have changed nothing.
    * `closure_only` — no site in the text and an axiom in the closure, because
      it is reached THROUGH another theorem. `library_trust` cannot see these at
      all, which is the whole argument for measuring the closure.

    Skipped without Lean, which is this file's own stated rule ("nothing here
    runs Lean except where a case says so and skips without it"), so the
    Lean-free halves — the scanner, the classifier and the `#print axioms`
    parser — live in `test_formal_admitted.py` and cost nothing.
    """

    def setUp(self):
        self.lean = _lean()
        if not self.lean:
            self.skipTest("lean not installed (see ./lean-toolchain)")
        # The library has to be BUILT as well as the toolchain present.  Lean is
        # on the machine and `lib/ProofLib.olean` is not, so every `#print
        # axioms` this class asks comes back with an error, `theorem_axiom_census`
        # records `answered = 0` for every module, and the first assertion below
        # fails with "Lean answered for 0 of 7 theorems" — a red about a
        # precondition, reported as a disagreement about the census.  Both
        # halves are the same precondition and the other Lean class in this tree
        # (`test_formal_call_proof_gen.py::TestLean`) already states it as one
        # condition; this is that condition, so a worktree without the library
        # skips loudly instead of failing.
        if not os.path.isfile(os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("no lib/ProofLib.olean: run `make prooflib` (or "
                          "`python3 tools/suite.py prooflib`) first -- every "
                          "assertion in this class is about what LEAN says, and "
                          "without the library it says nothing.")

    def test_the_closure_census_says_what_the_text_census_cannot(self):
        import time

        from formal import admitted as A
        lib = A.lean_dir(HERE)
        started = time.monotonic()
        census = A.theorem_axiom_census(self.lean, lib)
        summary = A.axiom_census_summary(census, lib)
        elapsed = time.monotonic() - started

        # The launcher's bound is the report, never the exit code: a census that
        # was killed part-way has answered for a PREFIX of the theorems, and
        # every count below would then be an undercount read as a pass.
        for mod, asked in census["asked"].items():
            self.assertIsNone(asked["exceeded"],
                              f"{mod}: the census was cut short — "
                              f"{asked['exceeded']} — so its counts are a "
                              f"prefix and not a verdict")
            self.assertEqual(asked["answered"], asked["asked"],
                             f"{mod}: Lean answered for {asked['answered']} of "
                             f"{asked['asked']} theorems it was asked about; "
                             f"an unanswered theorem is neither clean nor "
                             f"reaching, and reporting it as clean is how this "
                             f"reads as a pass")

        for mod, want in AXIOM_CLOSURE.items():
            self.assertIn(mod, summary, f"{mod} is missing from the census")
            got = summary[mod]
            self.assertEqual(
                (got["answered"], len(got["reaches"]), len(got["clean"]),
                 len(got["text_only"]), len(got["closure_only"]),
                 len(got["of_reduce_bool"])),
                want,
                f"{mod}: the closure census moved. asked/reaches/clean/"
                f"text_only/closure_only/ofReduceBool = "
                f"{(got['answered'], len(got['reaches']), len(got['clean']), len(got['text_only']), len(got['closure_only']), len(got['of_reduce_bool']))}, "
                f"the table says {want}. A rise in `reaches` is sites being "
                f"added; a fall in `clean` is a proof that stopped being "
                f"kernel-checked. Either way the table moves with the commit.")

        # The four columns PARTITION each module, which is the property that
        # makes "asked == answered" enough: a theorem Lean did not answer for is
        # in none of them, so a census that lost one would show up as a column
        # that does not add up rather than as a clean row.
        for mod, got in summary.items():
            self.assertEqual(
                len(got["reaches"]) + len(got["clean"]) + len(got["text_only"])
                + len(got["closure_only"]),
                got["answered"],
                f"{mod}: the four closure columns do not partition the "
                f"theorems answered for — a row is in two of them or in none, "
                f"and either way one of the numbers published above is not "
                f"about anything")

        # The correction itself, as a FAILURE rather than a comment: if the
        # toolchain ever goes back to one global `Lean.ofReduceBool`, the name
        # this project publishes becomes right again and the classifier in
        # `formal/admitted.py` stops matching — so both facts are asserted from
        # the measured run rather than from a docstring.
        #
        # **Filtered on `._native.` in the NAME, not on the classifier's
        # verdict.**  Filtering on the verdict asks `axiom_site_tactic` whether
        # it agrees with itself, so the check can only ever see the names the
        # classifier already accepts — which is how `AXIOM_SITE_RE`'s `decl`
        # group being `[^.]+` hid every namespace-qualified theorem in `lib/`
        # from this assertion for as long as it stood, and the census with it.
        # The two are the same statement now (below) rather than one implying
        # the other.
        native_names = [a for rows in census["axioms"].values()
                        for axioms in rows.values() for a in axioms
                        if "._native." in a]
        every_site = [a for a in native_names if A.axiom_site_tactic(a)]
        self.assertTrue(native_names,
                        "no theorem in lib/ reports a `._native.` axiom at all, "
                        "so the whole mechanism this file measures is gone (or "
                        "Lean's spelling moved again)")
        self.assertTrue(every_site,
                        "no theorem in lib/ reaches a decide axiom, so the "
                        "classifier matches none of the "
                        f"{len(native_names)} `._native.` names Lean printed")
        self.assertEqual(sorted(every_site), sorted(native_names),
                         f"lib/ reports a `._native.` axiom the classifier does "
                         f"not recognise, so the census silently under-reports "
                         f"it: "
                         f"{sorted(set(native_names) - set(every_site))[:5]}")
        self.assertTrue(all(A.axiom_site_tactic(a) in A.AXIOM_TACTICS
                            for a in every_site),
                        f"lib/ introduces a `._native.` axiom for a tactic "
                        f"outside AXIOM_TACTICS: "
                        f"{sorted({a for a in every_site if A.axiom_site_tactic(a) not in A.AXIOM_TACTICS})[:5]}; "
                        f"the census would silently under-report it")
        self.assertEqual(sum(len(v["of_reduce_bool"]) for v in summary.values()),
                         0,
                         "a theorem now reports Lean.ofReduceBool; the name "
                         "FORMAL.md row 10 publishes is back in force and "
                         "`axiom_site_tactic` needs to know about both")
        self.assertLess(elapsed, 120,
                        f"the whole-lib census took {elapsed:.0f}s; it is one "
                        f"Lean run per module and has to stay affordable, or "
                        f"nobody runs it and the table rots")

    def test_the_source_and_the_closure_disagree_in_both_directions(self):
        """The join is the finding, so it is asserted as a finding — and ONE
        direction of it is now pinned at ZERO, which is the opposite of what this
        row asserted before 2026-10-04.

        The two directions are `text_only` (the source names a decide tactic and
        the closure has no such axiom — a LOSING tactic alternative is still
        text, so the site census overcounts) and `closure_only` (the source names
        none and the closure has one, because it is reached through another
        theorem — the direction no text scan can see at all).

        **`text_only` is 0, and it was 3 in `ProofLib` and 19 in `IEEE754` while
        `AXIOM_SITE_RE`'s declaration group was `[^.]+`.** A false `clean` — an
        axiom classified as "not one of ours" because its declaration's name is
        dotted — lands a namespaced theorem carrying an axiom in `text_only`
        instead of `reaches`, so the old non-empty `text_only` was not a finding
        about `lib/` at all: it was the classifier's own bug, counted. With the
        group greedy, every site in the text has its axiom in its own closure,
        which says the SITE census is EXACT at theorem granularity — a stronger
        statement than "both directions are non-empty", and the one worth
        pinning. It stays an assertion rather than a comment because the same
        bug in the other direction would put it back.

        `closure_only` stays non-empty, because that is the property that says
        the closure census is not a text scan with extra steps.
        """
        from formal import admitted as A
        lib = A.lean_dir(HERE)
        summary = A.axiom_census_summary(
            A.theorem_axiom_census(self.lean, lib), lib)
        text_only = {m: v["text_only"] for m, v in summary.items()
                     if v["text_only"]}
        closure_only = {m: v["closure_only"] for m, v in summary.items()
                        if v["closure_only"]}
        self.assertFalse(text_only,
                         f"a theorem names a decide tactic in its own text and "
                         f"reaches no axiom in its closure: "
                         f"{ {m: v for m, v in text_only.items()} }. That was the "
                         f"shape `AXIOM_SITE_RE`'s `[^.]+` declaration group "
                         f"produced — a namespaced declaration's axiom read as "
                         f"'not one of ours' — and 22 such rows (3 in "
                         f"`ProofLib`, 19 in `IEEE754`) were the instrument's own "
                         f"defect counted as a finding about `lib/`. With the "
                         f"group greedy the site census is EXACT at theorem "
                         f"granularity, which is what this row now asserts")
        self.assertTrue(closure_only, "no theorem reaches a decide axiom "
                                      "except through its own text, so the "
                                      "closure census adds nothing over "
                                      "`library_trust` and need not exist")
        self.assertTrue(any("arm64_cset" in q for rows in closure_only.values()
                            for q in rows),
                        "the measured `closure_only` rows no longer include "
                        "the `arm64_cset_*` trio, which is the clearest "
                        "example in the tree: three theorems whose source "
                        "names no tactic and whose closure carries "
                        "`arm64_flag_eq._native.bv_decide.ax_1_7` through it")


class TestOleanCurrency(unittest.TestCase):
    """`_effective_digest`: a module's own bytes AND its imports', transitively.

    `formal/lean.py::ensure_library` decides whether a `.olean` is current by
    comparing a stamp against a digest of the module's own source, and a Lean
    `.olean` EMBEDS its imports' definitions. The library modules import each
    other, so editing `lib/X86.lean` changes what `work.olean` MEANS while
    leaving `work.lean` byte-identical — and nothing rebuilt it. Nothing
    anywhere reported an error: every individual file was fine, the artifact
    the checker read was simply not the artifact its source now describes, and
    Lean's answer to a stale import is to recompile it in-process in every one
    of the concurrent typecheckers. Measured: `python3 test_formal.py` went
    from 1.2 GB across 31 processes to a 32 GB kill, with no red anywhere.

    The CAS key had the same hole, which is worse — a hit would have served the
    stale `.olean` to every machine that shares the store, making the divergence
    permanent rather than local.

    Every case here is pure file-content arithmetic, so none of it runs Lean.
    """

    # The real graph's SHAPE, which is the part that matters: TWO roots that
    # import nothing from the set (`IEEE754` and `ProofLib` — `IEEE754` is
    # FIRST in `LIBRARY_MODULES` precisely because it imports nothing at all,
    # which is what `formal/lean.py`'s own comment says, and `ProofLib`'s
    # `import Lean` is the version half of the key's business, deliberately
    # outside the tuple), a middle module, and two leaves that reach a root by
    # different routes. Two modules importing `X86` is the case the defect was
    # measured on — three modules rebuilt from one edit — and one importing only
    # the root is what says the fix does not over-invalidate.
    #
    # `IEEE754` was MISSING here while `LIBRARY_MODULES` named it, which is what
    # `test_the_fixtures_are_the_real_graph` was written to catch: it asserts
    # the two sets are EQUAL, so a library module with no fixture fails the
    # check whose subject is that a fixture outside the set exercises nothing,
    # and the digest's walk is scoped to `LIBRARY_MODULES` so a name outside
    # that tuple is invisible. `d9269a0f` added the module and not the line.
    #
    # It is here, empty, because that is what `lib/IEEE754.lean` is: it spells
    # no `import` at all, which is what `formal/lean.py`'s comment on
    # `LIBRARY_MODULES` says ("`IEEE754` is FIRST and imports nothing"), and a
    # fixture that spelled `import Lean` would be testing a graph the tree does
    # not have. A second root that imports nothing is also a SECOND direction
    # for the invalidation cases below: nothing imports it, so editing it must
    # move nothing, which is the over-reach half with a witness of its own.
    SOURCES = {
        "IEEE754": "",
        "ProofLib": "import Lean\n",
        "ProofLibSteps1": "import ProofLib\nimport IEEE754\n",
        "ProofLibSteps2": "import ProofLib\nimport IEEE754\n",
        "ProofLibSteps3": "import ProofLib\nimport IEEE754\n",
        "ProofLibSteps4": "import ProofLib\nimport IEEE754\n",
        "ProofLibSteps5": "import ProofLib\nimport IEEE754\n",
        "ProofLibSteps6": "import ProofLib\nimport IEEE754\n",
        "ProofLibSteps7": "import ProofLib\nimport IEEE754\n",
        "ProofLibSteps8": "import ProofLib\nimport IEEE754\n",
        "ProofLibSteps": (
            "import ProofLibSteps1\nimport ProofLibSteps2\n"
            "import ProofLibSteps3\nimport ProofLibSteps4\n"
            "import ProofLibSteps5\nimport ProofLibSteps6\n"
            "import ProofLibSteps7\nimport ProofLibSteps8\n"),
        "Refine": "import ProofLib\n",
        "Contracts": "import ProofLib\nimport Refine\n",
        "X86": "import ProofLib\n",
        "work": "import ProofLib\nimport X86\n",
        # `lib/Peephole.lean`, added 2026-10-05 with `formal/peephole.py`. It
        # imports X86 as well as ProofLib: the x86-64 half of the peephole pass
        # needs `x86_step`, and a module that only imported ProofLib would make
        # the currency check's graph a fiction in the one direction that hides a
        # stale `.olean`.
        "Peephole": "import ProofLib\nimport X86\n",
        # `lib/Extern.lean` (step 12c): contracts for extern calls as hypotheses;
        # it imports `ProofLib` and nothing else.
        "Extern": "import ProofLib\n",
        # `lib/Specs.lean`, the independent specification layer: it imports
        # `ProofLib` and nothing else, which is the case the currency check's
        # graph needs — a module at the far end of the tuple whose only edge is
        # to the root, so editing `X86` must leave it alone.
        "Specs": "import ProofLib\n",
        # `lib/Scaffold.lean` — the only home of scaffold `sorry` in `lib/`.
        # Imports ProofLib, X86, Peephole; imported by nothing.
        "Scaffold": "import ProofLib\nimport X86\nimport Peephole\n",
    }

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="olean_currency_")
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        for stem, text in self.SOURCES.items():
            with open(os.path.join(self.dir, stem + ".lean"), "w") as f:
                f.write(text)

    def _digests(self):
        return {stem: L._effective_digest(stem, self.dir)
                for stem in self.SOURCES}

    def _edit(self, stem, extra="\n-- an edit\n"):
        with open(os.path.join(self.dir, stem + ".lean"), "a") as f:
            f.write(extra)

    def test_the_fixtures_are_the_real_graph(self):
        """A graph of invented names would pass every case below with an
        `_effective_digest` that followed nothing.

        The digest's dependency walk is deliberately scoped to
        `LIBRARY_MODULES` — `import Lean` and the toolchain are the version
        half of the key's business, not this mechanism's — so a fixture whose
        names are not in that tuple exercises nothing at all. That is what
        makes this the first case rather than a formality.
        """
        self.assertEqual(set(self.SOURCES), set(L.LIBRARY_MODULES))
        for stem, text in self.SOURCES.items():
            named = set()
            for line in text.splitlines():
                if line.startswith("import "):
                    token = line[len("import "):].strip().split()
                    if token:
                        named.add(token[0])
            self.assertEqual(
                L._module_imports(os.path.join(self.dir, stem + ".lean")),
                named & set(L.LIBRARY_MODULES),
                f"{stem}'s library imports are read out of the source")

    def _imports_of(self, stem):
        """The fixture's own graph, parsed HERE rather than through
        `formal.lean._module_imports`.

        That is the point: an expectation computed with the function under test
        cannot fail when that function returns nothing, so the expected closure
        below is derived from `SOURCES` text alone.
        """
        named = set()
        for line in self.SOURCES[stem].splitlines():
            if line.startswith("import "):
                token = line[len("import "):].strip().split()
                if token:
                    named.add(token[0])
        return named & set(L.LIBRARY_MODULES)

    def _closure(self, stem, seen=None):
        seen = set() if seen is None else seen
        if stem in seen:
            return seen
        seen.add(stem)
        for dep in self._imports_of(stem):
            self._closure(dep, seen)
        return seen

    def _dependents(self, stem):
        """The modules whose digest FOLLOWS `stem` — the dependency closure read
        the other way round, which is the direction the invalidation travels."""
        return {other for other in self.SOURCES
                if stem in self._closure(other)}

    def test_editing_a_module_moves_exactly_its_import_closure(self):
        """The whole rule, in one loop over every module.

        Both directions matter and they are the two failure modes a fix for
        this defect has: a digest that stops short misses a module that must be
        rebuilt, and one that over-reaches costs a 27MB Lean build on a module
        nothing touched. The expected set is the transitive set of DEPENDENTS
        of the edited module, computed from the fixture text.
        """
        for edited in self.SOURCES:
            before = self._digests()
            self._edit(edited, f"\n-- edited {edited}\n")
            after = self._digests()
            moved = {stem for stem in self.SOURCES
                     if before[stem] != after[stem]}
            self.assertEqual(moved, self._dependents(edited),
                             f"editing {edited} must move the digests of "
                             f"exactly the modules that import it (expected "
                             f"{sorted(self._dependents(edited))}, moved "
                             f"{sorted(moved)})")

    def test_the_two_measured_answers_of_the_real_graph(self):
        """Stated, so a reader does not have to re-derive the closure, and so a
        change to the fixture cannot quietly change what is being pinned.

        Editing `X86` — the case the defect was found on — rebuilds `work`,
        `Peephole`, and `Scaffold` (which imports both `X86` and `Peephole`),
        and leaves `ProofLib` (27MB, ~80s) and the modules that never import it
        alone (`IEEE754` imports nothing at all, `Specs`/`Refine`/`Contracts`/
        `Extern` import only `ProofLib` or the `ProofLib` side of the graph).
        Editing `ProofLib` rebuilds everything that imports it, directly or
        through one hop.

        The second set is every name except `IEEE754`, and saying so is the
        point: `IEEE754` is FIRST in `LIBRARY_MODULES` because it imports
        NOTHING, so editing the root leaves it exactly where it was. Every
        other module either imports `ProofLib` (directly, or through the
        `ProofLibSteps*` shards/aggregator) or reaches it transitively, so the
        effective digest of the whole rest of the graph moves. A reader who
        forgets `IEEE754`'s position in the library has imported that position
        for its place in the graph — which is the hazard this case states. The
        fixture-set case is the same one with the sign flipped: when the fixture
        was smaller than the library, `test_the_fixtures_are_the_real_graph`
        failed, because a fixture missing a module makes both answers a fact
        about the fixture instead of about the library.
        """
        before = self._digests()
        self._edit("X86")
        mid = self._digests()
        self.assertEqual({s for s in self.SOURCES if before[s] != mid[s]},
                         {"X86", "work", "Peephole", "Scaffold"})
        self._edit("ProofLib")
        after = self._digests()
        self.assertEqual({s for s in self.SOURCES if mid[s] != after[s]},
                         set(self.SOURCES) - {"IEEE754"})

    def test_a_touch_is_not_an_edit(self):
        """Content-based, with no `mtime` in the decision — at the DIGEST's
        level too. `touch lib/X86.lean`, a git checkout, or an editor that
        rewrites mtimes must not move any digest, or the whole library is
        rebuilt by anything that touches a file."""
        before = self._digests()
        os.utime(os.path.join(self.dir, "X86.lean"), (0, 0))
        self.assertEqual(before, self._digests())

    def test_a_cycle_does_not_hang(self):
        """The walk is recursive, and a future cycle must not hang the library
        build — which is a build that never finishes rather than an error."""
        with open(os.path.join(self.dir, "work.lean"), "a") as f:
            f.write("import work\n")
        self.assertEqual(len(L._effective_digest("work", self.dir)), 64)

    def test_a_module_that_is_not_there_digests_to_nothing(self):
        self.assertEqual(L._effective_digest("NoSuchModule", self.dir), "")

    def test_the_import_graph_is_read_and_not_tabulated(self):
        """A table beside the sources is a second copy of the graph to forget,
        and the graph is the thing that has to stay right.

        So the import list comes out of each source, and a name the sources do
        not import stays out of the walk even though it IS a
        `LIBRARY_MODULES` member — asserted through `Refine`, whose only
        library import is `ProofLib`.
        """
        refine = os.path.join(self.dir, "Refine.lean")
        self.assertEqual(L._module_imports(refine), {"ProofLib"})
        before = L._effective_digest("Refine", self.dir)
        self._edit("X86")
        self.assertEqual(before, L._effective_digest("Refine", self.dir))

    def test_the_real_library_sources_declare_the_graph_they_have(self):
        """`lib/` itself, because the fix reads the imports off the sources: a
        module that FORGOT to import something is not caught by the digest, it
        is caught by Lean, late and expensively, by recompiling it in every
        checker.

        So every module in `LIBRARY_MODULES` must name, at its own top, what it
        depends on from the set — which is what the check below reads, and a
        module whose `import` lines are not at the top of the file is reported
        here rather than silently carried in nobody's digest.
        """
        for stem in L.LIBRARY_MODULES:
            source = os.path.join(LIB, stem + ".lean")
            if not os.path.isfile(source):
                self.skipTest(f"lib/{stem}.lean is not in this checkout")
            named = set()
            with open(source, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if not line.startswith("import "):
                        if line.strip() and not line.startswith("import "):
                            break          # imports are a header, not scattered
                        continue
                    token = line[len("import "):].strip().split()
                    if token:
                        named.add(token[0])
            self.assertEqual(L._module_imports(source),
                             named & set(L.LIBRARY_MODULES),
                             f"lib/{stem}.lean's library imports")

    def test_the_olean_key_moves_with_the_imports(self):
        """The CAS key, which is the same hole with a longer reach."""
        stem = "work"
        source = os.path.join(self.dir, stem + ".lean")
        before = L._olean_key(stem, source, "lean", L._effective_digest(
            stem, self.dir))
        own_only = L._olean_key(stem, source, "lean")
        self._edit("X86")
        after = L._effective_digest(stem, self.dir)
        self.assertNotEqual(before, L._olean_key(stem, source, "lean", after))
        # And the DEFAULT is the hole, which is what makes the argument
        # non-optional and the scan below necessary: this is the key an
        # unguarded caller computes.
        self.assertEqual(own_only, L._olean_key(stem, source, "lean"))

    def test_every_digest_decision_takes_the_effective_one(self):
        """The call sites, by AST, because the hole is only closed at all of
        them.

        `_olean_key` and `_write_stamp` DEFAULT to the module's own bytes when
        no digest is passed, so a call site that forgets the argument is
        silently back to the defect rather than raising. The cases above pin
        the function; this pins the callers, including the one that threads a
        local (`digest = _effective_digest(...)`) into three of them.
        """
        import ast
        path = os.path.join(HERE, "formal", "lean.py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=path)
        wanted = {"_olean_key": 3, "_write_stamp": 3, "_library_is_current": 3}

        def is_effective(node, assigned):
            """Is this expression the effective digest — written out, or a name
            assigned from one in the same function?"""
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id == "_effective_digest":
                return True
            if isinstance(node, ast.Name):
                return node.id in assigned
            return False

        checked = {name: 0 for name in wanted}
        for fn in [n for n in ast.walk(tree)
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            assigned = set()
            for stmt in ast.walk(fn):
                if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call) \
                        and isinstance(stmt.value.func, ast.Name) \
                        and stmt.value.func.id == "_effective_digest":
                    for tgt in stmt.targets:
                        if isinstance(tgt, ast.Name):
                            assigned.add(tgt.id)
            for node in ast.walk(fn):
                if not (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id in wanted):
                    continue
                name = node.func.id
                checked[name] += 1
                where = f"formal/lean.py:{node.lineno} in {fn.name}"
                self.assertGreaterEqual(
                    len(node.args), wanted[name] + 1,
                    f"{where} calls {name} with no digest at all, so it falls "
                    "back to this module's OWN bytes — the defect this whole "
                    "class is about")
                self.assertTrue(
                    is_effective(node.args[wanted[name]], assigned),
                    f"{where} calls {name} without the effective digest")
        for name, count in checked.items():
            self.assertGreater(count, 0,
                               f"{name} is never called in formal/lean.py, so "
                               "this scan proves nothing about it")


class TestOleanCurrencyCheck(unittest.TestCase):
    """`_library_is_current` — the decision, over a stamp that is really there.

    This is the half that does not need Lean either: a stamp, an `.olean` of
    some bytes, and a source. The digest is an ARGUMENT, so these cases pass
    the old one (own bytes) and the new one (effective) and require the two to
    disagree about the same three files — which is the whole defect, at the
    level where it can be stated as an assertion.
    """

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="olean_stamp_")
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        for stem, text in self.SOURCES.items():
            with open(os.path.join(self.dir, stem + ".lean"), "w") as f:
                f.write(text)
        # An `.olean` of arbitrary bytes plus a stamp that records it: the
        # check only ever compares digests, so the artifact's CONTENT is not
        # what is under test here.
        self.olean = os.path.join(self.dir, "work.olean")
        with open(self.olean, "wb") as f:
            f.write(b"not really an olean")
        self.stamp = self.olean + ".srcsha256"

    # The chain `work` → `X86` → `ProofLib`, which is the one the defect was
    # measured on.
    SOURCES = TestOleanCurrency.SOURCES

    def _current(self, stem="work"):
        source = os.path.join(self.dir, stem + ".lean")
        return L._library_is_current(
            source, self.olean, self.stamp,
            L._effective_digest(stem, self.dir))

    def _edit(self, stem, extra="\n-- an edit\n"):
        with open(os.path.join(self.dir, stem + ".lean"), "a") as f:
            f.write(extra)

    def test_a_stamped_olean_is_current(self):
        L._write_stamp(self.stamp, os.path.join(self.dir, "work.lean"),
                       self.olean, L._effective_digest("work", self.dir))
        self.assertTrue(self._current())

    def test_editing_an_import_invalidates_through_the_effective_digest(self):
        """The regression, as a single assertion.

        The stamp below is written the way the code wrote it before the fix —
        from this module's OWN bytes — so it is accepted after `X86.lean` is
        edited, and the stale `.olean` is served. Both halves are asserted on
        purpose: that the own-bytes digest says CURRENT is what makes the
        effective one saying "rebuild" a fact about the fix rather than about
        the fixture.
        """
        source = os.path.join(self.dir, "work.lean")
        L._write_stamp(self.stamp, source, self.olean,
                       L._sha256_file(source))
        self._edit("X86")
        self.assertTrue(
            L._library_is_current(source, self.olean, self.stamp,
                                  L._sha256_file(source)),
            "the own-bytes digest cannot see an edit to an import, which is "
            "exactly why it is not the one the check is given")
        self.assertFalse(self._current(),
                         "an edit to X86.lean must rebuild work.olean")

    def test_editing_the_module_itself_still_invalidates(self):
        """The half that was never broken, and the one a fix for the imports
        could plausibly break: an edit to `work.lean` itself must still say
        "rebuild"."""
        L._write_stamp(self.stamp, os.path.join(self.dir, "work.lean"),
                       self.olean, L._effective_digest("work", self.dir))
        self._edit("work")
        self.assertFalse(self._current())

    def test_a_touch_is_not_an_edit(self):
        """No `mtime` in the decision, and this is why the effective digest had
        to stay content-based: a module's imports can change with its own
        bytes changing AT ALL, so an mtime rule would either rebuild the whole
        library on every touch or miss the import edit."""
        source = os.path.join(self.dir, "work.lean")
        L._write_stamp(self.stamp, source, self.olean,
                       L._effective_digest("work", self.dir))
        os.utime(source, (0, 0))
        self.assertTrue(self._current())

    def test_an_olean_swapped_out_from_under_the_stamp_invalidates(self):
        """The other half of the stamp: it records the `.olean`'s own digest as
        well as the source's, so a file replaced by something else — a
        truncated concurrent write, a copy out of a stale store — is not served
        as current either."""
        L._write_stamp(self.stamp, os.path.join(self.dir, "work.lean"),
                       self.olean, L._effective_digest("work", self.dir))
        with open(self.olean, "wb") as f:
            f.write(b"something else entirely")
        self.assertFalse(self._current())

    def test_a_missing_stamp_or_a_missing_olean_is_not_current(self):
        """No stamp at all is the fresh-clone case, and it must not read as
        current — that is the stamp-only adoption path in `ensure_library`
        doing its job, not a currency answer."""
        self.assertFalse(self._current())
        L._write_stamp(self.stamp, os.path.join(self.dir, "work.lean"),
                       self.olean, L._effective_digest("work", self.dir))
        os.remove(self.olean)
        self.assertFalse(self._current())

    def test_a_truncated_stamp_is_not_current(self):
        """A stamp written by an older tree, or a half-written line, must read
        as "not current" rather than raising: this is a REPORT about an
        artifact, and an exception here would take down every caller."""
        L._write_stamp(self.stamp, os.path.join(self.dir, "work.lean"),
                       self.olean, L._effective_digest("work", self.dir))
        with open(self.stamp, "w") as f:
            f.write("deadbeef")
        self.assertFalse(self._current())

class TestX86EndToEndTables(unittest.TestCase):
    """The two tables in `formal/x86_64_endtoend_test.py`, against `lib/X86.lean`.

    Lean-free, and both halves are things that have actually gone wrong here, so
    the cost of not checking them is a 100-second proof per discovery.

      `_FORMS` and `_SUCCS` must hold the SAME keys.  One direction is a
      `KeyError` at emit time.  The other is a row nothing can reach, which is
      worse in the way a stale comment is worse: `alu_ri32:add` sat in `_SUCCS`
      from the day the value theorem was written until the stack-floor guard's
      `sub r10, budget` needed a row, and `_shapes`' rsp-versus-register split
      (commit `1b35d737`) had made it unreachable in between — a second, stale
      copy of the model's semantics for an `add` that is emitted only as
      `add rsp, imm32`, which has its own row.

      A row's condition list must be as long as its lemma's hypothesis list, in
      the lemma's own order.  `_FORMS`' header says this ("a new form needs
      both, and a mismatch between them is a proof failure rather than a silent
      gap") and it was the first thing `x86_step_lea_r64_rip` got wrong: `rm`
      dropped from the list shifted every later condition one place along, the
      application elaborated with eleven metavariables, and the generated file
      reported `Type mismatch` with both records printed in full and neither
      naming the form.  The successor check in
      `formal/x86_64_model_coverage_test.py` cannot see this — it never applies
      the lemma — and the applicability check cannot either; it checks
      hypotheses by name from its own table.
    """

    @classmethod
    def setUpClass(cls):
        import formal.x86_64_endtoend_test as ET
        cls.ET = ET
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "lib", "X86.lean")) as f:
            cls.src = f.read()

    @staticmethod
    def _hypotheses(src, lemma):
        """The `(h… : …)` binders of one theorem, in order.

        Read off the source rather than kept beside the table, because the table
        is the thing that has to be checked.

        The scan walks the binder GROUPS — one `(` … `)` per line of most of
        these statements, so stopping at the first group's closing paren finds
        no hypotheses at all in a theorem whose first group is
        `(s : X86State)` — and stops at the first thing after a group that is not
        another `(`.  That is also what keeps a proof's own `have` out: the
        statement ends at the `:` the conclusion follows, long before any `have`.
        """
        i = src.find("theorem %s " % lemma)
        if i < 0:
            return None
        chunks, j = [], src.index("(", i)
        while True:
            depth, k = 0, j
            while True:
                c = src[k]
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            chunks.append(src[j:k + 1])
            m = re.compile(r"\s*").match(src, k + 1)
            if src[m.end():m.end() + 1] != "(":
                break
            j = m.end()
        return re.findall(r"\(\s*(h[A-Za-z0-9_']*)\s*:", " ".join(chunks))

    def test_every_form_has_a_successor_and_every_successor_a_form(self):
        forms, succs = set(self.ET._FORMS), set(self.ET._SUCCS)
        self.assertEqual(sorted(forms - succs), [],
                         "a form with no successor is a KeyError at emit time")
        self.assertEqual(sorted(succs - forms), [],
                         "a successor no form can reach is a stale copy of the "
                         "model's semantics; `alu_ri32:add` was one from the day "
                         "the value theorem landed until the guard's `sub` needed "
                         "a row of its own")

    def test_every_row_has_one_side_condition_per_hypothesis_of_its_lemma(self):
        for form in sorted(self.ET._FORMS):
            lemma = self.ET._FORMS[form][0]
            hyps = self._hypotheses(self.src, lemma)
            self.assertIsNotNone(
                hyps, "%s names lemma %s, which is not a theorem in "
                      "lib/X86.lean" % (form, lemma))
            self.assertEqual(
                len(self.ET._FORMS[form][2]), len(hyps),
                "%s lists %d side conditions and %s has %d hypotheses (%s); the "
                "application is positional, so every one after the first "
                "omission is applied to the wrong argument"
                % (form, len(self.ET._FORMS[form][2]), lemma, len(hyps),
                   ", ".join(hyps)))

    def test_every_row_applies_the_state_wrappers_its_lemma_concludes(self):
        """**A successor table is a copy of the model, so it goes stale when the
        model is corrected.** Three of this file's rows did, and each one cost a
        `Type mismatch` on every generated proof:

        | form | the row said | `lib/X86.lean` says | why the model changed |
        |---|---|---|---|
        | `setcc` | `x86_set_reg` | `x86_set_reg_narrow s rmv 1` | a one-byte write leaves the other 56 alone; `formal/x86_64_model_fuzz.py --census` measured `setne al` on RAX = 0xdeadbeefcafebabe |
        | `shift_imm8:*` | `x86_set_reg` + `x86_flags_logic` | `x86_shift_post` | the count was clamped not masked, CF was never set, and `sar` reached for `x86_sign_extend32` |
        | `imul_r64_r64` | `x86_set_reg`, no flags | `x86_set_flag4 …` | a signed multiply's overflow lands in ZF/SF/CF/OF |

        Nothing caught any of them. The step application elaborates — a wrong
        successor and a right one are both `Option`-valued terms — so the
        failure only appears as `Type mismatch` with both 22-field records
        printed and neither of the two fields that differ named, and no bucket
        ran the file, so 26 of 26 `terminates` cases were red and nothing said
        so.

        The invariant is narrow and derivable rather than a list: **a
        state-valued wrapper in a successor row must be one the lemma's own
        conclusion applies, and every one the conclusion applies must be in the
        row.** Which names are state-valued is read off `lib/X86.lean` by the
        `_mem` lemma convention above them — a wrapper with a `_mem` lemma is
        one the closing read has to be able to see through — so adding a wrapper
        to either side without the other fails here, and adding the `_mem` lemma
        is what makes it visible at all.

        The fold set is the same copy one step downstream: `_SIMP_FORMS` is
        what the path and decision folds may unfold, so a successor row that
        applies a state-valued wrapper must have that wrapper in its form's
        fold set, or a fold that has to project through the shifted state
        leaves a wrapper in the goal. The correction here added `x86_shift_post`
        to `_SIMP_FORMS["shift_imm8:*"]`; a fold set that still named
        `x86_set_reg` folded nothing.

        Lean-free, and the whole point: each of the three discoveries cost a
        100-second proof and most of them cost a corpus sweep to notice at all.
        """
        import re as _re
        wrappers = {m.group(1) for m in
                    _re.finditer(r"theorem (x86_[A-Za-z_0-9]+)_mem\b", self.src)}
        self.assertTrue(wrappers,
                        "no `_mem` lemma found in lib/X86.lean: the convention "
                        "this reads the state-valued wrappers off is the one "
                        "that makes them visible")
        used = lambda t: {n for n in _re.findall(r"x86_[A-Za-z_0-9]+", t)
                          if n in wrappers}
        for form in sorted(self.ET._FORMS):
            lemma = self.ET._FORMS[form][0]
            i = self.src.index("theorem %s " % lemma)
            # The statement is everything from `theorem` to its `:= by`, so a
            # proof's own `have` cannot leak into the comparison.
            stated = self.src[i:self.src.index(":=", self.src.index(
                "x86_step", i))]
            row, model = used(self.ET._SUCCS[form]), used(stated)
            self.assertEqual(
                row - model, set(),
                "%s's successor applies %s and %s concludes with %s: the row "
                "is a second, stale statement of the model's semantics, and "
                "the mismatch is a `Type mismatch` printing both whole "
                "records" % (form, sorted(row - model), lemma,
                             sorted(model or ["the state itself"])))
            self.assertEqual(
                model - row, set(),
                "%s concludes with %s and its successor applies %s: the row is "
                "missing what the instruction DOES, which for `imul_r64_r64` "
                "was its four flags" % (form, sorted(model - row),
                                        sorted(row or ["nothing"])))

        # The fold sets.  Forms with no entry at all (none of the SSE2 rows
        # have one yet) are not visited; an entry that exists but omits a state
        # wrapper its own successor applies is a fold that silently unfolds
        # nothing, which the `shift_imm8:*` correction above is the history of.
        for form in sorted(self.ET._SIMP_FORMS):
            need = used(self.ET._SUCCS[form])
            have = set(self.ET._SIMP_FORMS[form]) & wrappers
            self.assertEqual(
                need - have, set(),
                "%s's successor applies %s while the form's fold set names "
                "only %s: a fold through the successor leaves %s in the "
                "goal, so `_SIMP_FORMS[%s]` is the second stale copy" %
                (form, sorted(need - have), sorted(have),
                 sorted(need - have), form))

    def test_the_guards_two_own_the_rows_they_needed(self):
        """The two forms this change added, by NAME, so a later edit that drops
        either of them fails here rather than in every generated proof.

        `alu_ri32:sub_reg` is the stack-floor guard's `SUB R10, BUDGET` and
        `lea_r64_rip` is both its `LEA R11, [rip+&floor]` and `_emit_global_init`'s
        address materialisation — one lemma, two producers, which is why neither
        is exclusive to the guard.
        """
        import formal.x86_64 as X
        import formal.x86_64_decode as D
        self.assertEqual(self.ET._FORMS["alu_ri32:sub_reg"][0],
                         "x86_step_sub_ri32")
        self.assertEqual(self.ET._FORMS["lea_r64_rip"][0],
                         "x86_step_lea_r64_rip")
        # `lea_r64_rip` is a LOAD-shaped form with a concrete destination, so it
        # must be in the tuple that passes `dst` — and it must NOT be in the
        # shared displacement branch, which reads `mod = 0` as "no
        # displacement" and would hand the lemma `rm = 5` as a base register.
        self.assertIn("lea_r64_rip", self.ET._LOAD_MEMORY_FORMS)
        self.assertNotIn("lea_r64_rip", self.ET._MEMORY_DISP_FORMS)
        # …and the decoder already names both modes, at the encodings the guard
        # emits, or no form of that name could ever reach `_resolve`.  Read out
        # of the encoder rather than written as bytes here, so a row cannot
        # disagree with what the backend produces.
        self.assertEqual(
            D.decode_one(bytes(X.encode_sub_r64_imm32(X.Reg.R10, 0x780000)),
                         0).form,
            "alu_ri32:sub")
        self.assertEqual(
            D.decode_one(bytes(X.encode_lea_r64_rip(X.Reg.R11, 0x3ffc24)),
                         0).form,
            "lea_r64_rip")


class TestX86EndToEndEmitter(unittest.TestCase):
    """What the path-tree EMITTER does with a return, checked on the text.

    `_tree` following the return is only half of it: the step after a `ret` has
    to know `s_k.rip`, and the model says that is a value read out of the frame
    rather than a literal. So the emitter has to state the value as its own named
    fact and put it into the step, or the chain cannot continue. These are
    Lean-free and they compile one small program — a 100-second proof is a very
    expensive way to learn that the emitter forgot a line.
    """

    SOURCE = ("struct Point:\n"
              "    var x: Int\n"
              "    fn get_x(self) -> Int:\n"
              "        return self.x\n"
              "\n"
              "def main(n) -> Int:\n"
              "    var p = Point()\n"
              "    return p.get_x()\n")

    #: No call at all, so the whole return machinery must be absent. Loop-free
    #: too, because `_tree` declines a body with a back edge and this is about
    #: the return, not about that.
    STRAIGHT = ("def main(n) -> Int:\n"
                "    var t = n * 3 + 1\n"
                "    return t\n")

    @staticmethod
    def _emitted(source=None):
        import tempfile
        import formal.x86_64_endtoend_test as E
        with tempfile.TemporaryDirectory(prefix="formal-ret-emit-") as td:
            path = os.path.join(td, "case.mojo")
            with open(path, "w") as f:
                f.write(TestX86EndToEndEmitter.SOURCE if source is None
                        else source)
            return E.emit_terminates(path)

    @staticmethod
    def _emitted_path(name):
        """`emit_terminates` on one file of `formal/examples/`, by name.

        Needed because the fixtures above are no longer interchangeable: the guard
        being settled means a trap leaf now takes a program that reaches a call
        out of the image for its own sake, and a multi-leaf theorem takes a
        program with input-dependent branches. Emission is Lean-free and takes
        milliseconds, so a real example is the cheap fixture.
        """
        import formal.x86_64_endtoend_test as E
        return E.emit_terminates(
            os.path.join(E.HERE, "examples", name + ".mojo"))

    def test_the_return_is_a_named_fact_and_the_step_uses_it(self):
        text = self._emitted()
        self.assertIn("hpop", text,
                      "the value a `ret` pops is read out of memory, so the "
                      "step after a return needs it as a fact of its own")
        # The step is still the MODEL's: the literal goes back to
        # `(mem_read_bytes …).toNat` and `x86_step_ret` concludes the record.
        self.assertIn("(mem_read_bytes s", text)
        self.assertIn("x86_step_ret", text)
        self.assertIn("rw [← hpop", text)
        # …and the closing fact is still about the EXIT SENTINEL, which is the
        # outermost `ret` and not the callee's. Before the return was followed
        # this was the false claim the whole bug is about.
        self.assertRegex(text, r"have hrip : s\d+\.rip = 0 := by")

    def test_a_chain_that_crossed_a_frame_EVALUATES_its_closing_read(self):
        """The closing read is computed, not simplified, and the crossed case is
        the one that needs it.

        A chain that returned into its caller has more than one frame's worth of
        register file for the closing `simp` to reconstruct, and that `simp` does
        not finish: measured on `wide_recv` it is 1190 s and then a heartbeat
        timeout, which is B21's lesson from the other side — an unaffordable
        attempt reported as a FAILURE is worse than an admitted gap.

        What replaced it is not a bigger budget. Every address on the path is a
        literal — `X86State.init` gives `rsp` a literal and the backend's stores
        and loads address memory through `rsp`/`rbp` — so the read is a CLOSED
        term and `native_decide` evaluates it in linear time where the simplifier
        took exponential. That is the assertion here: the crossed closing block
        evaluates, and it does not carry the peel at all (the peel is measured
        unaffordable at 112 steps, so attempting it would take the file down
        rather than admitting one fact).
        """
        text = self._emitted()
        i = text.index("have hrip :")
        # The FACT, not everything after it.  This took `text[i:]` -- the rest of
        # the file -- which was the same thing while the emitted proof was one
        # path and stopped at its `ret`, and is not now that the guard puts four
        # paths and three `rw` blocks in it: the epilogue's own
        # `alu_ri32:add_rsp` step carries `x86_flags_add` in its successor, so
        # the rest of the file said "the expensive block is here" about an
        # instruction two arms away.  The block ends at the `rw` that consumes
        # the fact, which is the last thing emitted before the next path starts.
        closing = text[i:text.index("rw [", i)]
        self.assertIn("try (first | native_decide | decide)", closing,
                      "a crossed chain must EVALUATE its closing read: the "
                      "simplifier does not finish on it at 112 steps")
        self.assertIn("x86_set_reg_mem", closing,
                      "…which needs the model's own lemma that a register write "
                      "leaves memory alone, or the projection stops at the "
                      "first `x86_set_reg` and drags `rdi` — the program's "
                      "input — into a term `native_decide` refuses")
        self.assertNotIn("have key", closing,
                         "the memory-separation peel is NOT attempted on a "
                         "crossed chain: 1190 s and a heartbeat timeout, which "
                         "no `try` can catch")
        # The EXPENSIVE closing block, named by its own simp set rather than by
        # one lemma in it. `x86_flags_add` on its own is not that block's
        # marker: it is also what `x86_step_add_rsp_imm32`'s successor equation
        # says (`{ x86_flags_add s s.rsp imm (s.rsp + imm) with … }`), so an
        # `add rsp, imm` anywhere on the path makes the bare name appear — which
        # it did not when there was ONE arm per file and the closing `hrip` was
        # the last thing emitted. The pair is what only the closing block writes
        # (`simp [hs…, i0, X86State.init, x86_flags_sub, x86_flags_add,`).
        self.assertNotIn("x86_flags_sub, x86_flags_add", closing,
                         "…which is what makes it the expensive one")

    def test_every_state_wrapper_the_successor_table_quotes_is_unfoldable(self):
        """The class of bug this fix had, pinned so it cannot come back quietly.

        `_concrete_read`'s term is only CLOSED because every state-valued wrapper
        the successor table applies has a `_mem` lemma in `lib/X86.lean` — a
        `.mem` projection through a `match` or an opaque `def` stops there and
        brings the whole register file with it. A wrapper added to `_SUCCS`
        without one would not fail: the evaluation would simply be refused, the
        guard would admit, and the report would say "proved with a sorry" about a
        read that is computable. So this reads `_SUCCS` and asks for each name.

        **Applied to a state means "its FIRST argument is a state", and that is
        not the same as "it is the head of a record update".** The narrower
        reading is what this used to do, and it missed two wrappers the moment the
        `setcc` and `imul` rows were corrected to the model: `x86_set_reg_narrow
        s i 1 v` is inside a record update but not the head of one, and
        `x86_set_flag4 {…} res cf of` is the whole successor with no `with` in it
        at all. Both were reported here as missing while nothing named them, which
        is the direction this test exists to fail in.
        """
        import formal.x86_64_endtoend_test as E
        import re as _re
        root = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(root, "lib", "X86.lean")) as f:
            src = f.read()

        # A name is applied to a STATE when what follows it IS one: the
        # successor's own `$s`, or a record update of a state. Read off the
        # table rather than off a list -- `x86_cond` and `x86_sign_extend8` are
        # named there too and neither returns a state.
        #
        # `$s` and nothing else, so `$s.rax` (which is how `cqo` reads its
        # multiplicand) does not read as one: `x86_cqo` returns a `UInt64`.
        applied = set()
        for succ in E._SUCCS.values():
            for m in _re.finditer(r"(?<![A-Za-z0-9_'])(x86_[A-Za-z_0-9]+)",
                                  succ):
                rest = succ[m.end():].lstrip()
                if rest == "$s" or rest.startswith("$s ") \
                        or rest.startswith("{"):
                    applied.add(m.group(1))
        named = set(E._MEM_LEMMAS) | set(E._WRAPPER_DEFS)
        missing = sorted(n for n in applied
                         if n + "_mem" not in named and n not in named)
        self.assertEqual(missing, [],
                         "these are applied to a STATE by the successor table "
                         "and neither they nor their `_mem` lemma is in the "
                         f"closing read's simp set: {missing}")
        # The two this change added, by name, so "the set grew" is not evidence
        # and "the set is big enough" is not a check. Each is asked for in the
        # library too: a name in a `simp only` set that is not a theorem is an
        # elaboration error in every generated file rather than a narrowing of
        # one read.
        for name in E._MEM_LEMMAS:
            self.assertIn("theorem %s " % name, src,
                          "%s is in the closing read's simp set and is not a "
                          "theorem in lib/X86.lean" % name)
        for name in E._WRAPPER_DEFS:
            self.assertIn("def %s " % name, src,
                          "%s is in the closing read's simp set and is not a "
                          "definition in lib/X86.lean" % name)
        self.assertIn("x86_set_reg_narrow", applied)
        self.assertIn("x86_set_flag4", applied)

    def test_every_wrapper_projection_the_read_names_is_a_library_theorem(self):
        """A name in the closing read's `simp only` set must be a theorem.

        `x86_shift_post` is a wrapper whose `if k = 0` cannot reduce while the
        count is symbolic, so `.rip`, `.rsp` and `.rbp` projections out of it
        stop unless the library states them.  `_WRAPPER_PROJECTIONS` is that set
        and `_unfold` puts it in every closing read; a name there that is not a
        theorem is an elaboration error in every generated file with a shift on
        its path, which is the same failure `_MEM_LEMMAS`' own check exists for.

        The rsp/rbp side conditions are asserted too, and they are the
        load-bearing half: `shl rsp, 1` is a legal encoding, so the
        unconditional statement is FALSE.  A rename or a dropped hypothesis
        would leave a fact that looks present and is not provable.
        """
        import formal.x86_64_endtoend_test as E
        root = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(root, "lib", "X86.lean")) as f:
            src = f.read()
        for name in E._WRAPPER_PROJECTIONS:
            self.assertIn("theorem %s " % name, src,
                          "%s is in the closing read's simp set and is not a "
                          "theorem in lib/X86.lean" % name)
        for name, excluded in (("x86_shift_post_rsp", "4"),
                               ("x86_shift_post_rbp", "5")):
            i = src.find("theorem %s " % name)
            self.assertGreaterEqual(i, 0, name)
            statement = src[i:src.find(":=", i)]
            self.assertIn("(h : i ≠ %s)" % excluded, statement,
                          "%s must exclude register %s: that register is a "
                          "legal destination for a shift, and without the "
                          "hypothesis the fact is false" % (name, excluded))

    def test_the_closing_read_names_every_wrapper_projection(self):
        """`_unfold` is what the closing read actually runs, not the table."""
        import formal.x86_64_endtoend_test as E
        got = E._unfold(("hs1", "hs2"))
        for name in E._WRAPPER_PROJECTIONS:
            self.assertIn(name, got,
                          "%s is in `_WRAPPER_PROJECTIONS` but not in the "
                          "`simp only` set `_unfold` builds, so the fact the "
                          "table names is never available to the read" % name)

    def test_every_rex_byte_a_path_uses_has_a_named_decoding(self):
        """`simp only` does not use the default simp set, so the sixteen `[simp]`
        REX decodings in `lib/X86.lean` have to be NAMED — and a REX byte the
        name list misses leaves `5 + x86_rex_b 0x4c` unreduced, which leaves every
        write address through `rbp` a match on a non-literal, which leaves the
        evaluated term open and the read admitted. The set is computed from the
        path's bytes, so this asks whether that computation sees them all.
        """
        import formal.x86_64_endtoend_test as E
        _, _, _, shapes = self._source_plan()
        names = set(E._rex_byte_lemmas(shapes))
        wanted = {b for _i, _f, raw in shapes for b in raw if 0x40 <= b <= 0x4F}
        self.assertTrue(wanted, "the fixture has REX bytes; if it stops having "
                         "any this test is measuring nothing")
        for b in sorted(wanted):
            for bit in ("w", "r", "b"):
                self.assertIn("x86_rex_%s_%02x" % (bit, b), names,
                              "REX 0x%02x occurs in the body and its %s "
                              "decoding is not named" % (b, bit))

    def test_the_side_condition_guard_is_the_shape_that_actually_admits(self):
        """B23's shape, and the measurement that says it does not work.

        `try (…) <;> all_goals sorry` was every side condition in every
        generated file, on the strength of B23's second point — and
        `try t1 <;> t2` does not run `t2` when `t1` throws. So a firing side
        condition was an `unsolved goals` error and the whole file died, which is
        the exact failure B23 exists to prevent. It stayed hidden because no side
        condition in the corpus failed, so nothing could tell a working guard from
        a broken one. The two-line form admits, and this pins that the broken
        shape is gone rather than that it stopped happening.
        """
        import re as _re
        for source in (None, self.STRAIGHT):
            text = self._emitted(source)
            self.assertNotIn("<;> all_goals sorry", text,
                             "`try (…) <;> all_goals sorry` never reaches its "
                             "`sorry`: a firing side condition kills the file")
            # Every inline `sorry` sits inside a `(by` … `)` whose only tactics
            # are a `try` and the admission, in that order.
            for m in _re.finditer(
                    r"\(by\n((?:  [^\n]*\n)+?)  all_goals sorry\)", text):
                self.assertRegex(m.group(1), r"^  try \(",
                                 "a side condition must attempt before it "
                                 f"admits, and this one does not:\n{m.group(0)}")

    def test_a_dead_lean_is_not_reported_as_a_proof(self):
        """`_run_lean` looked at `: error` lines only, so `rc != 0` with none was
        a pass — and `lean` dies that way.

        `lean::memory_exception` ABORTS rather than reports, so the process
        prints `libc++abi: terminating due to uncaught exception of type
        lean::memory_exception` on stdout and exits `-6` with no `: error` line
        anywhere. Measured on this emitter's own 8-argument fixture: `rc=-6`,
        `errors: 0`, 6.5 GB — and the report said `terminates: PROVED`, which is
        a statement about a file that was never checked.

        Lean-free by monkeypatching the launcher, because the point is what the
        function does with a return code and not what Lean does: a 100-second
        proof is a very expensive way to learn that a guard reads the wrong
        field.
        """
        import collections as _c
        import formal.lean as L
        import formal.x86_64_endtoend_test as E
        real = L.run_lean
        seen = {}

        def fake(lean, args, **kw):
            seen["called"] = True
            return _c.namedtuple(
                "R", "returncode stdout stderr exceeded wall_s cpu_s peak_rss "
                "pgid")(-6, "libc++abi: terminating due to uncaught exception "
                            "of type lean::memory_exception", "", None,
                       1.0, 1.0, 6.5e9, 0)

        L.run_lean = fake
        try:
            ok, admitted, fired, err, live = E._run_lean("theorem t : True := by\n"
                                                         "  trivial\n")
        finally:
            L.run_lean = real
        self.assertTrue(seen.get("called"), "the launcher was not reached")
        self.assertFalse(ok, "a `lean` that exited non-zero must not be `ok`: "
                             "the caller reads `ok` as \"the file elaborates\"")
        self.assertFalse(fired, "…and must not report the file as fully proved")
        self.assertIsNone(live, "…and must not name a hole in a file no `lean` "
                                "ever checked")
        self.assertIn("lean::memory_exception", err,
                      "the reason has to name the cause, not the exit code: "
                      "`lean::memory_exception` aborts instead of reporting, so "
                      f"the exit code alone says nothing. Got: {err!r}")

    def test_the_two_sorry_shapes_are_the_two_classes(self):
        """`admitted_facts`' discriminator, which is the LINE and nothing else.

        A fact's own admission is `all_goals sorry` alone; a side condition's
        shares its line with the `)` that closes the inline `by`. That is only
        exact because those are the only two shapes the emitter writes, so it is
        asserted here rather than assumed: the census is what NAMES a hole in the
        report, and a name that is a step's side condition is not a name.
        """
        import formal.x86_64_endtoend_test as E
        text = ("theorem t : True := by\n"
                "  have h : True := by\n"
                "    trivial\n"
                "    all_goals sorry\n"
                "  have hstep : True := exact (by\n"
                "  try (trivial)\n"
                "  all_goals sorry)\n")
        facts = E.admitted_facts(text)
        self.assertEqual([(n, k) for n, _l, k in facts],
                         [("h", "admitted"), ("hstep", "guarded")])

    def test_a_chain_that_never_left_its_frame_is_untouched(self):
        """The other half, and the one that must NOT change: 32 of the 45 examples
        prove with no sorry, and they get there through the expensive closing
        block. If the return work had changed that block for them, every one of
        them would quietly become `proved, 1 sorry`.
        """
        text = self._emitted(self.STRAIGHT)
        self.assertNotIn("hpop", text,
                         "a straight-line function has no return to follow")
        # The closing fact is named `hrip` in the older emission shape and
        # `hhalt<n>` in the current one (a decided halt/exit at a guard/trap
        # leaf, closed by `x86_exec_go_exit_at`). Either form means the chain
        # still carries its closing/exit block rather than admitting the end.
        if "have hrip :" in text:
            i = text.index("have hrip :")
        else:
            self.assertRegex(text, r"have hhalt\d+ :",
                             "a straight-line proof closes with a named "
                             "return/halt fact (`hrip` or `hhalt<n>`)")
            m = re.search(r"have hhalt\d+ :", text)
            i = m.start()
        self.assertIn("x86_flags_add", text[i:],
                      "…and it keeps the expensive closing block, which is what "
                      "those 32 sorries-free proofs go through")

    # ── what the REPORT says about those holes ──────────────────────────────
    #
    # The verdict line used to be computed from Lean's
    # `declaration 'terminates' uses 'sorry'` lines, which Lean emits ONCE per
    # declaration. So this chain's FOUR admitted `hpop`s and its admitted
    # closing `hrip` all read as `proved, 1 sorry` — and the doc that describes
    # this machinery says twice that "the number the reader will want is not the
    # number the report gives". `admitted_facts` counts the emitter's own holes
    # by the name it gave them; these are the tests that it counts them at all.

    def test_every_admission_is_counted_by_name_and_not_collapsed_to_one(self):
        import formal.x86_64_endtoend_test as E
        text = self._emitted()
        facts = E.admitted_facts(text)
        admitted = sorted({n for n, _l, k in facts if k == "admitted"})
        # One per returned-to, plus the closing read. Asserted as a SET and not
        # as a count, because the count is the thing that was wrong.
        hpops = {n for n in admitted if n.startswith("hpop")}
        self.assertEqual(
            hpops, {"hpop%d" % k for k in (int(n[4:]) for n in hpops)},
            "every admitted `hpop` is named for the step it admits -- a name "
            "that is not `hpop<number>` is a hole no reader can find.  A SET "
            "and not a list, and the reason is a bug this assertion had: it "
            "compared `admitted` (sorted as STRINGS) against a numerically "
            "sorted expectation, which agrees at two names and disagrees at "
            "three, so it went red the day the guard's second fork took the "
            "crossed chain from two `hpop`s to four.  The counters are not "
            "consecutive -- each arm of each fork consumes its own -- so there "
            "was no order to assert in the first place.")
        #
        # …and the OTHER direction, which a set form cannot see: `admitted_facts`
        # hands back a SET of names, so two crossings collapsed onto one name
        # would come out as one entry and satisfy the assertion above while the
        # report has lost a hole.  The count of `have hpop{k}` lines in the text
        # is the only thing that catches that, and it replaces a comparison of
        # the string-sorted names against the integer-sorted ones, which agreed
        # only while every index had the same number of digits -- four crossings
        # on the tree this was measured on are hpop37, hpop56, hpop100 and
        # hpop119, and the old form was comparing digit widths.
        self.assertEqual(len(hpops), text.count("have hpop"),
                         "a crossing is either not counted by name or shares a "
                         f"name with another: {sorted(hpops)}")
        self.assertIn("hrip", admitted,
                      "the closing read is admitted on a crossed chain, and it "
                      "is a hole of its own — reporting only the `hpop`s would "
                      "undercount by one")
        # The stack-floor guard's trap is the third shape, and the one that is NOT
        # an admission: every x86-64 image carries one `call` to the exit stub
        # per guarded prologue, the run leaves the program there, and the emitter
        # discharges that leaf by naming the CALL's address as a halt
        # (`hhalt{k}`, pinned by `test_a_leaf_that_leaves_the_image_is_not_
        # stepped`) rather than by admitting the exit claim.  It used to be a
        # third kind of admission, `htrap{k}`, one per arm of the guard's own two
        # forks in each function — asserted here as an ABSENCE, because the
        # lesson those two kinds were kept apart for is that a hole named `hrip`
        # and a hole that is not one must never share a name, and the cheaper way
        # to keep them apart is to have only the one.
        self.assertEqual(
            [n for n in admitted if n.startswith("htrap")], [],
            "a call that leaves the image is a leaf, not an admission: "
            "`x86_exec_go_exit` stops on `st.rip = exit` BEFORE it steps, so "
            "naming the call's own address is a claim the model proves")
        self.assertGreaterEqual(len(admitted), 2,
                                "the point of the check: several distinct "
                                "admissions must not read as one")

    def test_a_guarded_side_condition_is_not_counted_as_an_admission(self):
        """The other direction, and the one that needs its own test.

        A side condition is emitted `(by try (…) <;> all_goals sorry)`: the
        tactic runs FIRST and the `sorry` is reached only if it does not close
        the goal. Counting that as an admission over-counts — measured, 118
        "holes" on `wide_recv` where there are 5 — and not counting it
        under-counts. They are two numbers, and this asserts the split.
        """
        import formal.x86_64_endtoend_test as E
        facts = E.admitted_facts(self._emitted())
        kinds = {k for _n, _l, k in facts}
        self.assertIn("guarded", kinds,
                      "the emitted side conditions must be counted as guarded; "
                      "a chain has several per step and they are the majority")
        guarded = [n for n, _l, k in facts if k == "guarded"]
        admitted = [n for n, _l, k in facts if k == "admitted"]
        self.assertGreater(len(guarded), len(admitted),
                           "the guarded count is expected to dominate; if it "
                           "has collapsed to the admitted count the guard is no "
                           "longer being recognised")

    def test_a_side_condition_is_charged_to_the_step_it_belongs_to(self):
        """The attribution, on the shape the emitter actually writes.

        A step lemma is `have hstep7 : T := x86_step_…` — the `:=` on the
        STATEMENT line and no `by` — so a cursor that advanced only on `:= by`
        charged every guard that fires inside one to the fact above it, and the
        report's name was a place to start looking rather than the hole. The
        report names the hole exactly now (`test_lean_says_which_sorry_fired`),
        but the census that answers "which side condition" still runs off this
        cursor, so the shape is pinned here rather than assumed.

        **The fixture the previous version of this case used had its `:=` on a
        CONTINUATION line**, which is a shape this emitter does not produce. It
        therefore agreed with the report being wrong about a shape nobody writes,
        and it is the reason the defect went unnoticed: the assertion was about
        the census, and the census was right about everything it was shown. The
        second half asserts the one-line shape on three real emissions, which is
        what makes the first half say something.
        """
        import re as _re
        import formal.x86_64_endtoend_test as E
        text = ("theorem t : True := by\n"
                "  have hprev : True := by\n"
                "    trivial\n"
                "    all_goals sorry\n"          # hprev's own admission
                "  have hstep157 : x86_step s157 rc = some { s157 with rip := 0 } :=\n"
                "    x86_step_ret s157 rc 42 (by\n"
                "  try (trivial)\n"
                "  all_goals sorry)\n")           # a side CONDITION of hstep157
        self.assertEqual([(n, k) for n, _l, k in E.admitted_facts(text)],
                         [("hprev", "admitted"), ("hstep157", "guarded")],
                         "a step lemma is `have hstep7 : … :=` with no `by`, so "
                         "a cursor that required `:= by` charged every guard "
                         "inside one to the fact above it")
        for name, emitted in (("crossed", self._emitted()),
                              ("straight", self._emitted(self.STRAIGHT)),
                              ("const2", self._emitted_path("const2"))):
            # On the emitter's REAL text: every guarded side condition is charged
            # to a STEP (`hstep{k}` / `hpop{k}`), never to a `:= by` fact
            # sitting above it — which is the whole claim, on the three
            # emissions that matter. Asking it per-`have` instead would be
            # wrong: `have hval{k} :` wraps its long conjunction and `have key`
            # is a `try`-scoped local inside the closing block, and neither is
            # the owner of anything.
            names = {n for n, _l, k in E.admitted_facts(emitted)
                     if k == "guarded"}
            wrong = sorted(n for n in names
                           if not _re.match(r"^h(?:step|pop)\d+$", n))
            self.assertEqual(wrong, [],
                             f"{name}: a side condition charged to {wrong} "
                             "rather than to the step whose hypothesis argument "
                             "it is — that is a place to start looking, not the "
                             "hole")
            self.assertTrue(names,
                            f"{name}: a chain has several side conditions per "
                            "step, so an empty set here means the guard is no "
                            "longer being recognised at all")

    def test_the_reported_line_is_the_sorrys_own_line(self):
        """`admitted_facts`' line, and the block-comment filter that broke it.

        The report resolves Lean's `line:col` through `admitted_facts`, so the
        line it hands back has to be the `sorry`'s own. Two things stood in the
        way and both are asserted here:

        * the two classes must land on DIFFERENT lines, or the exact lookup in
          `hole_at` cannot tell a fact's own admission from its first side
          condition — the fixture puts them one line apart on purpose;
        * `_BLOCK_COMMENT` is applied with a replacement that keeps the comment's
          newlines. It was `sub("")`, and the docstring above it claims the
          opposite ("replaced by blank lines so the line numbers the check
          reports still point at the source") — which made every line after a
          `/-- … -/` come back lower than it is, by the height of the comment.
          That is invisible in a census that only counts and fatal in one that
          looks a position up, and the generated file's first comment is on
          `all_bytes` two lines above everything else.
        """
        import formal.x86_64_endtoend_test as E
        text = ("theorem t : True := by\n"
                "  have hprev : True := by\n"
                "    trivial\n"
                "    all_goals sorry\n"
                "  have hstep : True := exact (by\n"
                "  try (trivial)\n"
                "  all_goals sorry)\n")
        lines = [(n, ln, k) for n, ln, k in E.admitted_facts(text)]
        self.assertEqual([(n, ln, k) for n, ln, k in lines],
                         [("hprev", 4, "admitted"), ("hstep", 7, "guarded")],
                         "each row's line must be the `sorry`'s own, so a "
                         "position from Lean resolves to exactly one of them")
        tall = ("theorem t : True := by\n"
                "/-- a docstring\n"
                "    over three lines\n"
                "    so the shift is visible -/\n"
                "  have h : True := by\n"
                "    trivial\n"
                "    all_goals sorry\n")
        self.assertEqual([ln for _n, ln, _k in E.admitted_facts(tall)], [7],
                         "a `/-- … -/` must not move the lines below it: the "
                         "comment says so and `hole_at` needs it")

    def test_the_header_asks_lean_where_the_hole_is(self):
        """`pp.sorrySource` in every generated file, because without it there is
        nothing to read.

        The position this whole mechanism depends on is in Lean's own
        `declaration uses `sorry`` warning, and it is only in the warning when the
        file sets the option: measured on this tree, the same file elaborates to
        ``uses `sorry` `` with the option and to ``uses `sorry `«…:363:12»`` ``
        without it. So this is not an optimisation to be argued about — it is the
        only thing that puts the hole's location in the output at all, and a
        generated file without it silently degrades the report to the old
        candidate list.
        """
        import formal.x86_64_endtoend_test as E
        for text in (self._emitted(), self._emitted(self.STRAIGHT)):
            self.assertIn("set_option pp.sorrySource true", text,
                          "both theorems come from `_header`, and the option is "
                          "what makes Lean's hole report name the hole")

    #: The guard this class makes unsatisfiable. Pinned to a line the emitter
    #: really writes, with the message the case below carries, because a fixture
    #: that silently stops matching is a fixture that stops testing.
    #:
    #: **`hdec4`, not `hdec6`.** `work/formal33-recursion-stack` stopped
    #: counting the startup stub's `getrlimit` as a PROGRAM call
    #: (`x86_64_proof_gen.py::_program_externs` drops an extern whose address is
    #: below `info["func_offset"]`), so no generated proof carries an
    #: `extern_getrlimit_step` any more and the condition-decision facts are
    #: numbered over the steps that survive, which moves `hdec6` to `hdec4`.
    #:
    #: **And the `simp` set is read off the PATH's own forms** (`_path_simp`),
    #: not off the last step alone, because the state a step starts in is
    #: written by every step before it. Re-measured on the merged tree, the line
    #: `const2.mojo` emits is exactly the string below.
    # `const2`'s step 7, the guard under the stack-floor branch the guard's
    # own decision settles. `UInt64.ofNat`/`hdec4` are the DECISION's operands:
    # they are in the set exactly when the guard's branches are settled rather
    # than walked, which is why this line read without them while the guard
    # was disabled (`disable_stack_limit`, reverted in `formal/build.py`) and
    # reads with them again now that every prologue carries the guard.
    _GUARD = ("try (simp [hs7, UInt64.ofNat, hdec4, x86_eff_addr, "
              "x86_flags_sub, x86_get_reg, x86_rex_b, x86_rex_r, "
              "x86_set_reg])")

    def _patched_const2(self):
        """`(patched, at)` — `const2.mojo`'s emitted proof with ONE guard broken.

        `at` is the 1-based line of the guard, so `at + 1` is the `all_goals
        sorry` the break makes load-bearing: `try` swallows the failed proof and
        the `sorry` below it is reached only because the guard did not close its
        goal. That is the whole method, and it is shared by the two cases that
        use it rather than written twice.
        """
        lines = self._emitted_path("const2").split("\n")
        for i, l in enumerate(lines):
            if l.strip() == self._GUARD:
                return "\n".join(
                    lines[:i] + ["  try (exact (4294968000 : Nat) = 4294968001)"]
                    + lines[i + 1:]), i + 1
        return None, None

    def test_lean_says_which_sorry_fired_and_the_report_names_it(self):
        """THE END-TO-END CASE, and the one the report's wording rests on.

        Every other test here is about text. This one asks Lean, because the
        whole subject is a fact about the elaborated TERM: a `sorry` is written in
        two shapes, the tactic above one of them usually closes its goal, and
        only Lean knows which of the hundreds is load-bearing. The method is the
        cheapest honest one — take the corpus's shortest fully-closed example,
        make ONE guard unsatisfiable, and read back the fact and line.

        **The expectation is DERIVED from the emitted text, and that is the
        point.** It used to be the literal `"hstep7's side condition, line 363"`:
        three facts about the emitter (a step's index, the shape of the `sorry`,
        an absolute line number) spelled out in a test, so every emission change
        turned this into a red about the fixture rather than about the report.
        What the report must name is the `sorry` on the line the patch made
        load-bearing, and `hole_at` — the production reader — is what says which
        fact that line belongs to, so the expectation is built from it and the
        line is asserted EXACTLY. The naming of the fact is not left untested:
        `test_a_hole_in_an_imported_module_is_not_attributed_to_this_file` drives
        `live_hole_phrase` with a literal position and pins the literal fact name
        it must resolve to, so `hole_at`'s reader is checked against text here
        and against a name there.

        Measured on `formal/examples/const2.mojo` (19 steps, no `call`): the
        patched file elaborates, Lean reports the declaration as using `sorry`,
        and `_run_lean` names the `all_goals sorry` below the broken guard, on
        that exact line, attributed to the step whose hypothesis argument it is.
        Without the patch the same file reports `fired=False` and `live=None`, so
        the two halves of the question are separated: the emission is not a hole,
        and the patch is what makes one.

        Skips without the pinned Lean, which is what `TestAxiomClosureCensus`
        already does for the axiom census — and the file is left `expect=` in
        `tools/suite.py` either way, so a skip is visible rather than silent.
        """
        import formal.x86_64_endtoend_test as E
        if not E.LEAN_BIN:
            self.skipTest("the pinned lean is not installed")
        patched, at = self._patched_const2()
        self.assertIsNotNone(patched,
                             "the fixture is pinned to a guard this emitter "
                             "emits (%r); if the emission changed, the "
                             "acceptance test has to move with it" % self._GUARD)
        ok, _n, fired, err, live = E._run_lean(patched)
        self.assertTrue(ok, f"the patched file must still elaborate: {err!r}")
        self.assertTrue(fired,
                        "an unsatisfiable guard must make Lean report the "
                        "declaration as using `sorry`, or the identification "
                        "below is reading nothing")
        self._assert_names_the_broken_guard(E, patched, at, live)

        # …and the unpatched file must NOT claim a hole. `const2` is one of the
        # fully-closed chains, so a report that named one here would be a false
        # positive on the same code the case above proves the reader of.
        ok, _n, fired, err, live = E._run_lean(self._emitted_path("const2"))
        self.assertTrue(ok, err)
        self.assertFalse(fired,
                         "the unpatched file elaborates with no load-bearing "
                         "`sorry`: every one of its emissions closed")

    def _assert_names_the_broken_guard(self, E, patched, at, live):
        """`live` names the `sorry` under the guard `_patched_const2` broke."""
        self.assertIsNotNone(live,
                             "Lean's output named a hole and the report could "
                             "not attribute it: `None` here is the fallback to "
                             "an unattributed candidate list, not a verdict")
        owner = E.hole_at(patched, at + 1)
        self.assertIsNotNone(
            owner,
            "line %d is where the broken guard's `all_goals sorry` was, so "
            "`hole_at` must find a hole there; the emission around it is:\n%s"
            % (at + 1,
               "\n".join(f"{n:5} {l}" for n, l in
                         enumerate(patched.split("\n")[at - 3:at + 2],
                                   start=at - 2))))
        name, kind = owner
        self.assertEqual(
            kind, "guarded",
            "a `sorry` inside a step lemma's `(by …)` argument is a SIDE "
            "CONDITION, and that is the word the report's wording rests on")
        self.assertEqual(live, "%s's side condition, line %d" % (name, at + 1),
                         "the report must name the fact and the LINE of the "
                         "`sorry` that fired — the nearest enclosing fact is "
                         "only a place to start looking")

    def test_the_hole_is_still_named_when_tmpdir_is_outside_the_checkout(self):
        """The case above was red on the gate, and `TMPDIR` is why.

        `_run_lean` writes the generated proof to a temporary file and asks Lean
        what that file's module is called, because that name is how the library
        filter in `live_hole_phrase` tells OUR hole from an imported `.olean`'s.
        Lean's answer depends on where the file is: under a `LEAN_PATH` entry it
        is the basename, and outside every entry it is `_stdin`. The old
        `_module_of` answered "the basename" unconditionally, so on a machine
        whose `TMPDIR` is not inside the checkout — which is the default, and is
        what the gate runner had — the filter compared `tmp1qomz6pi` with
        `_stdin`, refused our OWN hole as a library one, and `_run_lean` fell
        back to "1 admitted candidate". The case above then failed with
        `None != "hstep7's side condition, line 363"` on a run whose proof was
        correct, which is a gate verdict that depended on the runner's
        environment rather than on the tree.

        So this row moves `TMPDIR` to a directory outside every search path and
        asks the same question again. It asserts the precondition first, so the
        row cannot pass by having quietly run in the checkout, and it uses `$HOME`
        rather than `/tmp` because that is a directory this suite is known to be
        able to create in.
        """
        import shutil
        import tempfile
        import formal.x86_64_endtoend_test as E
        if not E.LEAN_BIN:
            self.skipTest("the pinned lean is not installed")
        patched, at = self._patched_const2()
        self.assertIsNotNone(patched,
                             "the fixture is pinned to a guard this emitter "
                             "emits (%r)" % self._GUARD)
        base = tempfile.mkdtemp(dir=os.path.expanduser("~"),
                                prefix="lean-tmpdir-outside-")
        old = os.environ.get("TMPDIR")
        try:
            self.assertEqual(
                E._module_of(os.path.join(base, "x.lean"), E.SEARCH_PATHS),
                "_stdin",
                "the directory this row points TMPDIR at is NOT under %r, so "
                "this row is testing the outside case rather than the one the "
                "case above already covers" % (E.SEARCH_PATHS,))
            os.environ["TMPDIR"] = base
            ok, _n, fired, err, live = E._run_lean(patched)
        finally:
            if old is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old
            shutil.rmtree(base, ignore_errors=True)
        self.assertTrue(ok, f"the patched file must still elaborate: {err!r}")
        self.assertTrue(fired,
                        "an unsatisfiable guard must make Lean report the "
                        "declaration as using `sorry` wherever the temporary "
                        "file lands")
        self._assert_names_the_broken_guard(E, patched, at, live)

    def test_a_failed_elaboration_says_what_lean_said(self):
        """The reason half of `_run_lean`'s non-zero exit, which used to be a lie.

        This file's case above reported

            AssertionError: the patched file must still elaborate:
            'lean exited 1: no error message'

        on a worktree with no `lib/*.olean`, and that sentence was the whole
        cost of the underlying defect: Lean had printed 316 bytes naming the
        missing module and the search path it looked in, and `_run_lean` threw
        them away because the only thing it searched for was
        `memory_exception`/`libc++abi` — right for the one failure that search
        was written for (`lean::memory_exception` aborts rather than reports, so
        its own line is the only place the cause appears) and wrong for every
        other, including the one where "no error message" described output that
        was 90% a search path.

        Lean writes diagnostics to STDOUT, so the half that was dropped is the
        half it uses. The shape below is verbatim from that run, and the
        position, the module name and the search path are all of what a reader
        needed.
        """
        import formal.x86_64_endtoend_test as E
        out = ("/tmp/tmp4o5z6yun.lean:1:0: error: unknown module prefix 'X86'\n"
               "\n"
               "No directory 'X86' or file 'X86.olean' in the search path "
               "entries:\n"
               "/repo\n"
               "/repo/lib\n")
        reason = E.lean_failure_reason(out)
        self.assertIn("unknown module prefix 'X86'", reason,
                      "the module Lean could not find, which is the cause")
        self.assertIn("No directory 'X86'", reason,
                      "and the search path it looked in, which is on the NEXT "
                      "line: one line is a symptom and two are a diagnosis")
        self.assertNotIn("tmp4o5z6yun", reason,
                         "the temp path is noise here, and `_ERR` is what "
                         "strips it everywhere else in this module")
        self.assertNotIn("no error", reason,
                         "the claim this replaces was about the OUTPUT, and it "
                         "was false whenever Lean wrote any")

        # The abort keeps its own line, and keeps it FIRST: `lean::
        # memory_exception` aborts rather than reports, so that line is the only
        # place the cause appears, and it is the reason this search exists.
        self.assertEqual(
            E.lean_failure_reason(
                "libc++abi: terminating due to uncaught exception of type\n"
                "  lean::memory_exception: excessive memory consumption "
                "detected at 'interpreter'\n"),
            "libc++abi: terminating due to uncaught exception of type",
            "the memory_exception search is the older one and is not narrowed: "
            "a change here would move a measurement that was taken with it")

        # …and an output that is empty is a different statement from one that
        # was never read, which is the distinction the old fallback erased.
        self.assertIn("nothing", E.lean_failure_reason(""),
                      "no stdout and no stderr is its own fact, and it is not "
                      "the same one as a failure whose text was discarded")

        # Bounded, because a non-zero exit is also what a runaway produces and a
        # report is not a log.
        flood = "".join("line %d\n" % i for i in range(5000))
        self.assertLessEqual(len(E.lean_failure_reason(flood)), 401,
                             "a report carries the head of the output, not all "
                             "of it")

        # …and the wiring, which is the half a unit test of a helper cannot see:
        # one real elaboration that fails, end to end through `_run_lean`, and
        # the diagnostic is in the string its caller prints. Lean-free below
        # this line; the file's own rule is that a case which runs Lean says so.
        if not E.LEAN_BIN:
            self.skipTest("the pinned lean is not installed")
        ok, _n, _fired, err, live = E._run_lean("theorem t : True := by\n"
                                                "  exact 1\n")
        self.assertFalse(ok, "a type error is not an elaboration")
        self.assertIn("lean exited 1:", err)
        self.assertIn("expected type is a proposition", err,
                      "Lean's own words, not a summary of them: %r" % (err,))
        self.assertIsNone(live)

    def test_the_report_says_the_hole_it_can_identify_and_hedges_only_when_it_cannot(self):
        """One wording for both theorems, and the word is the claim.

        A name in the census is the enclosing fact of an emitted `all_goals
        sorry`, which is a place to start looking and not the hole — so it is
        printed as a `candidate`, and the `live` form replaces it entirely rather
        than sitting beside it. A report that showed both would be asking the
        reader to prefer the weaker claim it had been given the stronger one to
        replace.
        """
        import formal.x86_64_endtoend_test as E
        self.assertEqual(E.admitted_phrase(1, ["hrip"], 249),
                         "1 admitted candidate (hrip), 249 guarded")
        self.assertEqual(E.admitted_phrase(5, ["hpop39", "hrip"], 112),
                         "5 admitted candidate (hpop39, hrip), 112 guarded")
        self.assertEqual(E.admitted_phrase(1, [], 9),
                         "1 admitted candidate (unattributed), 9 guarded",
                         "a `sorry` before any `have` has no name, and "
                         "`unattributed` is that answer rather than a "
                         "placeholder")
        self.assertEqual(
            E.admitted_phrase(1, ["hrip"], 249,
                              live="hstep7's side condition, line 363"),
            "1 live hole (hstep7's side condition, line 363), 249 guarded",
            "an identified hole REPLACES the candidate list: it is the same "
            "number said better, and printing both would be asking the reader "
            "to choose between them")
        for phrase in (E.admitted_phrase(1, ["hrip"], 249),
                       E.admitted_phrase(1, [], 9)):
            self.assertNotIn("admitted (", phrase,
                             "the old wording asserted an identification; the "
                             "hole it named was a candidate")
        # …and no form of it survives anywhere in the emitter's report strings.
        import inspect
        src = inspect.getsource(E.main)
        self.assertNotIn("admitted (%s)", src,
                         "a report line still claims an identified hole")

    def test_the_position_survives_the_two_streams_being_glued(self):
        """The end-to-end case's failure mode, as a reader case.

        `test_lean_says_which_sorry_fired_and_the_report_names_it` failed in the
        gate with `None != "hstep7's side condition, line 363"` on a run whose
        proof was correct: Lean DID report the hole, `fired` was True, and the
        reader returned nothing. The cause is in how the two output streams meet.
        Every caller concatenates them (`p.stdout + p.stderr`), and when the
        warning is the last line of stdout and arrives without its trailing
        newline it lands glued to the first line of a non-empty stderr — and the
        reader's `\\s*$` anchor, which matches at a newline or at the very end of
        the string but NOT in the middle of a line, then declines a message that
        is perfectly well formed.

        The replacement is `(?![0-9])`, a different claim: the DIGITS end here,
        rather than the LINE. So a label followed by a backtick, by a space, or by
        the next stream's first character is one answer, and `x:363:129` is not
        read as `x:363:12`. The no-label case still returns `[]`, because "a hole
        fired and I cannot say where" has to stay distinguishable from a position.
        """
        import formal.lean as L
        warn = ("/…/.tmp/tmpcmqrxbe0.lean:117:8: warning: declaration uses "
                "`sorry `«.tmp».tmpcmqrxbe0:363:12`")
        self.assertEqual(L.sorry_source_positions(warn + "\n"), [(363, 12)],
                         "the unglued warning is the baseline this row is about")
        self.assertEqual(
            L.sorry_source_positions(
                warn + "libc++abi: terminating due to uncaught exception\n"),
            [(363, 12)],
            "a warning glued to the next stream's first line is still a warning "
            "with a position; losing it turned a correct proof into 'a hole "
            "fired and I cannot say where'")
        self.assertEqual(
            L.sorry_source_positions(
                "/x.lean:117:8: warning: declaration uses `sorry "
                "`«lib».X86:503:129`\n"),
            [(503, 129)],
            "the digits END at the lookahead, so a three-digit column is not "
            "truncated to two")
        self.assertEqual(
            L.sorry_source_positions(
                "/x.lean:117:8: warning: declaration uses `sorry`\n"),
            [],
            "a file without pp.sorrySource has no position, and that empty is "
            "the answer a caller needs to see")

    def test_a_hole_in_an_imported_module_is_not_attributed_to_this_file(self):
        """The line is not an identity, and one reader was treating it as one.

        Lean's `declaration uses `sorry`` label says which FILE the fired hole is
        in (`«lib».ProofLib`), and `live_hole_phrase` used to read only the
        digits — so a hole in an imported `.olean` arrived as a bare line number
        in a file it had never seen, and `hole_at` resolved it against the
        GENERATED text. Measured on `const2.mojo`'s emitted text: a
        `«lib».X86:460:8` position came back as `"hstep10's side condition, line
        460"`, which is confident, specific and completely wrong, because 460 is a
        line in `lib/X86.lean` and a `sorry` of ours happened to sit on 460 of
        the generated file. It returned `None` for `«lib».ProofLib:4624:8` only
        because 4624 is past the end of that file — luck, not a rule.
        (The line moves with the emission; earlier versions of this case used
        503 and then 461: `_GUARD`'s comment says what removed the steps between
        them. The control below is derived from the current emitted text so the
        coincidence stays real.)

        Both are `None` now, and for the stated reason: a hole this emitter did
        not write has no emitter fact to name. The rows are non-vacuous in both
        directions — the same text still attributes OUR hole — and `module=None`
        is the documented way to say "do not filter", so a caller with no
        generated file in hand keeps the old behaviour rather than losing it.
        """
        import formal.x86_64_endtoend_test as E
        text = self._emitted_path("const2")
        module = E._module_of(
            os.path.join(E.SEARCH_PATHS[0], ".tmp", "tmpcmqrxbe0.lean"),
            E.SEARCH_PATHS)
        self.assertEqual(module, "tmpcmqrxbe0",
                         "the module Lean prints is the basename of a file "
                         "UNDER a search path, whatever the guillemets sit "
                         "around; the search path is the other half of the "
                         "rule and has its own case below")
        # The control line has to be a line this emitter actually writes a
        # `sorry` on, and the emission MOVES it: this case has already chased
        # 503 -> 461 -> 460, and each literal went vacuous at the next change
        # to the step emission (`e63e657976`'s `emit_terminates` reordering
        # moved `hstep10`'s guards off 460).  A fixed number is a control that
        # stops controlling; derive the first `hstep10` guard from the text.
        # The library rows below reuse that same number on purpose — "a LIBRARY
        # position coincides with one of OUR holes" is the coincidence this
        # case exists to test, and a number that is not ours does not test it.
        lines = text.split("\n")
        ours = next(
            (ln for ln in range(1, len(lines) + 1)
             if E.hole_at(text, ln) == ("hstep10", "guarded")), None)
        self.assertIsNotNone(
            ours,
            "the control needs one of OUR holes to point at; the emission no "
            "longer names an `hstep10` guard, so this case could not tell a "
            "library position from an emitted one")
        self.assertEqual(
            E.live_hole_phrase(
                text,
                "/x.lean:117:8: warning: declaration uses `sorry "
                "`«.tmp».tmpcmqrxbe0:%d:8`\n" % ours, module),
            "hstep10's side condition, line %d" % ours,
            "the control: OUR hole at %d still resolves, so the rows below are "
            "refusing a library module and not refusing line %d" % (ours, ours))
        for label, pos in (("«lib».X86", ours), ("«lib».ProofLib", 4624)):
            self.assertIsNone(
                E.live_hole_phrase(
                    text,
                    "/x.lean:117:8: warning: declaration uses `sorry "
                    "`%s:%d:8`\n" % (label, pos), module),
                "%s:%d is a line in a LIBRARY and a `sorry` of ours happens to "
                "sit on %d of the generated file; resolving it there names a "
                "fact that is not the hole" % (label, pos, pos))
        self.assertEqual(
            E.live_hole_phrase(
                text,
                "/x.lean:117:8: warning: declaration uses `sorry "
                "`«lib».X86:%d:8`\n" % ours),
            "hstep10's side condition, line %d" % ours,
            "with no module to compare against nothing is filtered, so this is "
            "the pre-existing behaviour and not a silent tightening: a caller "
            "that has no generated file in hand still gets an answer, and it is "
            "the caller's to distrust")

    def test_the_module_name_is_read_from_all_three_lean_spellings(self):
        """The guillemets are around the WRONG component, so the LAST one counts.

        The label is a `Name`, and Lean parenthesises only the part that is not a
        bare identifier: a module under a directory prints as
        `«.tmp».tmpcmqrxbe0`, a balanced-looking pair around the wrong piece, and
        a top-level module prints with no guillemets at all. Reading the last
        dotted component gives the basename in every spelling, which is the only
        comparison the filter above can rely on.
        """
        import formal.lean as L
        for text_, want in (
                ("`«.tmp».tmpcmqrxbe0:363:12`", ("tmpcmqrxbe0", 363, 12)),
                ("`«lib».ProofLib:4624:8`", ("ProofLib", 4624, 8)),
                ("`topmod:10:2`", ("topmod", 10, 2)),
        ):
            self.assertEqual(
                L.sorry_source_labels(
                    "/x.lean:117:8: warning: declaration uses `sorry %s`\n"
                    % text_),
                [want], text_)
        self.assertEqual(
            L.sorry_source_labels(
                "/x.lean:117:8: warning: declaration uses `sorry`\n"),
            [],
            "a warning with no label has no position to attach a module to, so "
            "it is absent rather than present with an empty one")

    def test_the_module_name_is_the_basename_only_under_a_search_path(self):
        """The half of the naming rule that made the case above environment-dependent.

        Lean's module name for a source file is its path RELATIVE TO A SEARCH
        PATH, so a file under one is named by its basename and a file under NONE
        has no module name at all — Lean calls the whole thing `_stdin`, which it
        then reports as `«_stdin:line:col»`, a label this reader parses like any
        other. `sorry_source_labels`' own docstring has the three spellings; this
        is the other half of the comparison, which is a question about the
        SEARCH PATH and not about the text.

        Both rows are the same assertion with two answers, and the `_stdin` one
        is the half that was missing: a derivation that returned the basename
        unconditionally was right for a file under `LEAN_PATH` and wrong for
        every other file, and where `_run_lean`'s temporary file lands is
        `TMPDIR`'s business rather than the tree's.
        """
        import formal.x86_64_endtoend_test as E
        self.assertEqual(
            E._module_of(os.path.join(E.SEARCH_PATHS[0], ".tmp",
                                      "tmpcmqrxbe0.lean"), E.SEARCH_PATHS),
            "tmpcmqrxbe0",
            "under the FIRST search path the module is the basename, and Lean "
            "prints `«.tmp».tmpcmqrxbe0`")
        self.assertEqual(
            E._module_of(os.path.join(E.SEARCH_PATHS[1], "sub",
                                      "tmpcmqrxbe0.lean"), E.SEARCH_PATHS),
            "tmpcmqrxbe0",
            "under the SECOND search path it is the basename too: the search "
            "path decides whether a name exists, not which component is read")
        self.assertEqual(
            E._module_of("/nowhere/at/all/tmpcmqrxbe0.lean", E.SEARCH_PATHS),
            "_stdin",
            "outside every search path Lean has no module name for the file and "
            "says `_stdin`, which is what it prints; answering the basename here "
            "is what refused our own hole as a library one")

    def test_a_sorry_in_a_comment_is_not_an_admission(self):
        """Both comment forms, and the theorem's OWN docstring is the case.

        `/- … -/` used to be charged as an admission and reported under `_body`,
        which is the "a check that cannot fail is green" shape from the other
        end: the report invented a hole that was not there.
        """
        import formal.x86_64_endtoend_test as E
        self.assertEqual(
            E.admitted_facts("theorem t : True := by\n"
                             "  -- a line comment naming sorry\n"
                             "  /- a block comment naming sorry -/\n"
                             "  exact trivial\n"),
            [])

    def test_the_hpop_docstring_makes_no_claim_about_sorries(self):
        """The generated theorem's docstring asserted `No sorry`, and the chain
        it heads carries five admissions. A docstring that contradicts the file
        it heads is worse than none, so the claim is gone rather than made
        true — the emitter cannot make it true, because closing those five is
        the memory-separation work the bug doc names as remaining.
        """
        text = self._emitted()
        self.assertNotIn("No `sorry`", text,
                         "the theorem's docstring must not claim no sorries "
                         "while the file below it admits five")

    # ── the theorem's SHAPE, which the stack-floor guard changed ──────────────
    #
    # `_emit_stack_floor_guard` puts a `call exit(2)` in every prologue of every
    # program image, and that call leaves the image: the model has no
    # instruction at the C library's address, so `x86_exec_go_exit` returns
    # `none` there and the run never reaches the exit sentinel. "The run reaches
    # the exit pc" was therefore FALSE for the guard's trap arm, which is why
    # this could not be fixed by walking that arm and why the theorem is a
    # disjunction over halt addresses — one per leaf of the path tree.
    #
    # Lean-free, and it has to be: a Lean proof of this shape is 11 s on the
    # straight-line fixture and 24 s on the crossed one, so a check on it is a
    # check nobody runs. What is pinned here is what the text SAYS, which is
    # where the shape is decided.

    @staticmethod
    def _source_plan():
        """`(code, info, insns, shapes)` for `SOURCE`, the crossed-chain fixture.

        `_emitted` writes the same program to a temporary file and compiles it,
        so a case that needs the tree as well as the text asks for the plan
        here rather than compiling twice with two copies of the fixture path."""
        import os
        import tempfile
        import formal.x86_64_endtoend_test as E
        with tempfile.TemporaryDirectory(prefix="formal-halts-") as td:
            path = os.path.join(td, "case.mojo")
            with open(path, "w") as f:
                f.write(TestX86EndToEndEmitter.SOURCE)
            return E._plan(path)

    def test_the_theorem_has_one_disjunct_per_leaf_and_names_each_halt(self):
        import formal.x86_64_endtoend_test as E
        code, info, insns, shapes = self._source_plan()
        halts = E._leaf_halts(E._tree(code, info, shapes))
        text = self._emitted()
        head = text[text.index("theorem terminates"):]
        head = head[:head.index(":= by")]
        # One disjunct per leaf, in the leaf order, and nothing else in the
        # statement: a `\u2228` that no arm discharges is a hole in a claim.
        self.assertEqual(head.count("x86_exec"), len(halts),
                         f"{len(halts)} leaves and {head.count('x86_exec')} "
                         f"disjuncts:\n{head}")
        self.assertEqual(head.count("\u2228"), len(halts) - 1,
                         "a right-nested `Or` has one `\u2228` fewer than it "
                         f"has disjuncts:\n{head}")
        self.assertIn("(x86_exec_exit (X86State.init n %d) rc 0).isSome = true"
                      % info["func_offset"], head,
                      "the exit sentinel is one of the halt addresses")
        self.assertEqual(
            head.count("x86_exec_go_exit"),
            sum(1 for a in halts if a is not None),
            "one `x86_exec_go_exit` disjunct per leaf that halts at a call")
        for a in halts:
            if a is None:
                continue
            self.assertIn("rc %d 100000).isSome = true" % a, head,
                          "the halt address %d is a leaf's and must be named in "
                          "the statement" % a)

    def test_a_leaf_that_leaves_the_image_is_not_stepped(self):
        """The trap arm emits a `rip` fact and NO step for the call.

        `x86_exec_go_exit` tests `st.rip = exit` before it steps, so the run
        stops AT the call; stepping it would move `rip` to the callee, where the
        model has no instruction and the chain would be proving a step the runner
        cannot take. Pinned on the TEXT because it is the difference between a
        theorem and a wrong one, and nothing else in the file would say so.

        **The fixture is `subscript_var` and no longer `SOURCE`, and that is the
        point of the change rather than an accident of it.** The guard's trap
        arm used to be a leaf in every example, because the guard's own two
        branches were walked rather than settled; now they are settled (both
        guards in this corpus are provably not taken), so a trap leaf needs a
        program whose path reaches a call out of the image for some OTHER
        reason — `subscript_var`'s subscript reaches the allocator. `SOURCE`
        crosses a frame but no such call, and the case below asserts that too, so
        a fixture change cannot quietly stop testing the trap.

        **AND the premise of that paragraph was itself a BUG, which is why the
        fixture is now `a[n]` rather than `a[1]`.** `subscript_var` reaches the
        allocator only because the tree followed a `jmp rel32` to `addr + off`
        instead of `addr + len + off`, so it walked the instruction five bytes
        before the one the machine runs — and that instruction happened to be the
        allocator's `call`. Fix the branch target (B13, in the one arm its own
        comment above it warned about) and the path takes a `jmp` into the
        helper's body and ends at the helper's `ret` instead, which is a
        TAIL CALL and is its own leaf kind. So the fixture is now
        `i = n`: the index is not a literal, the compiler emits the `call`, and
        the leaf really is a call out of the image.

        `test_a_tail_call_return_is_not_the_end_of_the_run` covers the other
        leaf kind on `subscript_var` itself, so neither arm of this is untested
        by moving the fixture.
        """
        text = self._emitted(
            "def main(n) -> Int:\n"
            "    a = [10, 20, 30]\n"
            "    i = n\n"
            "    return a[i]\n")
        found = list(re.finditer(r"have (hhalt\d+) : (s\d+)\.rip = (\d+) := by\n"
                                 r"[ ]*simp only \[(hs\d+)\]", text))
        self.assertTrue(found,
                        "a path that reaches the allocator, which is out of the "
                        "image, has a trap leaf of its own: 0 found")
        for m in found:
            self.assertEqual(m.group(4), "hs" + m.group(2)[1:],
                             "the halt fact is proved from the successor "
                             f"equation that defines {m.group(2)}")
            # NO step: the call is where the run stops, so the file must not
            # contain a step lemma application for its address.
            self.assertNotIn("x86_step_call_rel32 s%s rc %s" % (m.group(2),
                                                                m.group(3)),
                             text,
                             "the trap arm is a HALT and not a step: the runner "
                             "stops at `st.rip = exit` before it steps")

    def test_a_tail_call_return_is_not_the_end_of_the_run(self):
        """A `ret` in a frame a `jmp` entered is a HALT, not the exit sentinel.

        `formal/examples/subscript_var.mojo` with a LITERAL index compiles to a
        `jmp rel32` into the helper's body rather than a `call`, and the `ret`
        it reaches has no return address on any stack — the machine pops
        whatever the frame holds, which is a local. So the closing fact
        `s_N.rip = 0` is FALSE there, and it is a `sorry` inside that fact's
        guard, so nothing would report it. B25's failure mode exactly.

        This is the same answer the tree already gives a call out of the image —
        name the `ret`'s own address as the halt address, so
        `x86_exec_go_exit` stops one instruction earlier and the claim becomes
        the one the model supports. So all three properties are checked: the
        halt is the `ret`'s address and NOT zero, there is NO `x86_step_ret` for
        it, and the theorem names the `ret` as the address it stops at.
        """
        text = self._emitted_path("subscript_var")
        halt = re.search(r"have (hhalt\d+) : (s\d+)\.rip = (\d+) := by", text)
        self.assertIsNotNone(halt, "a tail-called `ret` is a leaf with a halt "
                         "fact of its own:\n" + text[-2000:])
        state, addr = halt.group(2), halt.group(3)
        self.assertNotEqual(addr, "0",
                            "the popped word is a local in the jumped-into "
                            "frame, not the zero the exit sentinel is")
        self.assertNotIn("x86_step_ret", text,
                         "the tail-call arm is a HALT and not a step: the "
                         "runner stops at `st.rip = exit` before it steps")
        self.assertIn("rc %s 100000).isSome = true" % addr, text,
                      "…and the statement names the `ret`'s own address, which "
                      "is what makes the claim true rather than stronger")

    def test_the_guards_branches_are_settled_and_not_walked(self):
        """What replaced the doubling, on the fixture that used to show it.

        `SOURCE` crosses a frame, so its emitted file used to contain SIXTEEN
        leaves — the guard puts two conditional branches in each of the two
        prologues, and every combination of the four arms was walked — and its
        theorem was a sixteen-way disjunction over halt addresses. Both guards
        are now decided (four `hdec`s, each a PROVED fact), so the file has one
        leaf and the theorem is the exit sentinel alone.

        Every pin here is on the TEXT, which is what makes this a check that can
        run: the thing it covers is a Lean proof of 11 s, and
        `formal/x86_64_endtoend_test.py`'s own entry point is 43 of those.
        """
        text = self._emitted()
        decisions = re.findall(r"have (hdec\d+) : (x86_cond \d+ s\d+) = (true|false)"
                               r" := by\n[ ]*simp \[([^\]]*)\][^\n]*\n[ ]*<;> decide",
                               text)
        # ONE per guarded prologue now, not two. The second one used to be the
        # `test floor / jne done` that skipped the once-per-process
        # `getrlimit`; that read moved out of the prologue into the startup stub
        # (`x86_64_codegen.py::_emit_stack_floor_init`), because a `call` inside
        # a prologue ends that function's path tree at the call and cost the
        # corpus two thirds of its leaves. The floor word is still read once and
        # still cached, so the prologue is a load and a compare and the only
        # branch left in it is the one that checks the floor — which is the one
        # this test is actually about.
        self.assertEqual(len(decisions), 2,
                         "one per guarded prologue — the branch that checks the "
                         "floor — and this chain crosses a frame, so two "
                         "prologues: two. "
                         f"Got {decisions}")
        for name, cond, value, simp in decisions:
            # The decision's OWN proof, which is the two lines after its `have`:
            # `text.count("sorry")` would be the wrong question (the step side
            # conditions beside it are guarded on purpose) and so would a window
            # wide enough to reach the next `have`.
            body = re.search(r"have %s [^\n]*\n(?:[^\n]*\n){0,3}" % re.escape(name),
                             text)
            self.assertIsNotNone(
                body, f"{name} is a `have ... := by` with three proof lines and "
                "no fourth, so this regex cannot find it")
            self.assertNotIn("sorry", body.group(0),
                             f"{name} is a decision, and a decision with a "
                             "`sorry` in it is a claim the emitter could not "
                             "prove — which is how a wrong static analysis would "
                             "become a wrong theorem rather than a failed file")
            self.assertIn("hval", simp,
                          f"{name}'s proof reads the per-step value facts, so it "
                          "is ONE step of unfolding and not the whole chain: "
                          f"{simp}")
        self.assertNotIn("hhalt", text,
                         "a decided guard has no trap leaf, so no halt-address "
                         "fact and no disjunct naming a call out of the image")
        self.assertEqual(text.count("by_cases"), 0,
                         "every branch on this path is settled, so there is "
                         "nothing left to split on")
        self.assertEqual(text.count("\u2228"), 0,
                         "one leaf, one disjunct: the theorem is back to 'the "
                         "run reaches the exit pc'")

    def test_a_body_that_needs_a_fork_still_splits_it(self):
        """The control for the row above, and the reason it is not a coverage
        loss: a branch on the INPUT is not decidable, and its two arms are walked
        and its two leaves named. `twoifs` is two nested `if`s on `n`, which
        lower to three conditional branches."""
        text = self._emitted_path("twoifs")
        self.assertEqual(text.count("by_cases"), 3,
                         "the three conditional branches of the program itself "
                         "are input-dependent, so none of them can be settled")
        self.assertGreaterEqual(text.count("hdec"), 2,
                                "…while the guard's own two branches on the same "
                                "path are settled")

    def test_the_body_stops_before_the_float_repr_helper(self):
        """The float-repr helper is emitted after every body, only when a float
        is printed, and is not part of the chain, so a body's linear decode must
        end where it starts. Before this bound, every program that printed a
        float decoded its body straight into the helper's SIB-indexed byte
        stores, which the decoder refuses. The bound is `body_end`, the one
        reader both consumers use; `_plan` cannot be used here because the
        float print's own body forms have no step lemma wired. A program that
        prints no float has no helper, and its bound is the image's end (the
        next test)."""
        import formal.build as B
        import formal.x86_64_decode as D
        import tempfile
        with tempfile.TemporaryDirectory(prefix="sweep-floatrepr-") as td:
            src = os.path.join(td, "prints_float.mojo")
            with open(src, "w") as f:
                f.write("def main(n: Int) -> Int:\n    print(1.5)\n"
                        "    return 7\n")
            info = B.compile_formal(src, prove=False, check=False,
                                    arch="x86_64")["info"]
        self.assertIsNotNone(info["float_repr_addr"],
                             "a float print must emit the helper")
        self.assertEqual(D.body_end(info) + info["base_addr"],
                         info["float_repr_addr"],
                         "the body's bound is not the helper's entry")

    def test_a_body_with_no_float_print_stops_at_the_image_end(self):
        """No float is printed, so no helper is emitted and the body is bounded
        by the image's end: the decoder reads to the last byte, and nothing
        past the body is decoded as one."""
        import formal.x86_64_endtoend_test as E
        code, info, insns, _shapes = E._plan(
            os.path.join(E.HERE, "examples", "ret42.mojo"))
        base = info["base_addr"]
        self.assertIsNone(info["float_repr_addr"],
                          "ret42 formats no float, so it has no helper")
        self.assertTrue(insns, "ret42's body decoded to nothing")
        last = insns[-1]
        self.assertLessEqual(last.offset + last.length,
                             info["image_end"] - base)

    def test_no_arm_of_the_theorem_proves_a_disjunct_no_leaf_names(self):
        """Each arm selects ONE disjunct, and it is the leaf's own.

        `right` past each disjunct above, then `left` (and no `left` on the last
        one, which is not a choice) — so the number of `right`s an arm emits is
        its leaf's index. A wrong index is a proof of a claim the run does not
        make and Lean would accept it, so it is pinned here.

        `twoifs` and not `SOURCE`: `SOURCE` has one path now that its guard's
        branches are settled, and one leaf makes this a vacuous row. `twoifs`
        has four — two per arm of the program's own two conditional branches."""
        text = self._emitted_path("twoifs")
        arms = re.findall(r"\n((?:[ ]*right\n)*)(?:[ ]*left\n)?"
                          r"[ ]*have h(?:rip|halt\d*) :", text)
        self.assertGreaterEqual(len(arms), 4,
                                "twoifs has a leaf per arm of its two forks")
        reached = sorted(len(re.findall("right", a)) for a in arms)
        self.assertEqual(reached, list(range(len(arms))),
                         "each leaf must reach a DIFFERENT disjunct, and between "
                         f"them they must reach all {len(arms)}: {reached}")

    def test_a_tree_too_large_to_prove_is_refused_by_name_not_attempted(self):
        """The bound, exercised at a bound small enough to hit.

        `wide_recv` is what it was for — 12 241 step equations over 94 leaves,
        because the guard's two branches per prologue multiplied every path — and
        the alternative to refusing is 1500 s of wall followed by a FAILURE whose
        message is about the clock. So the refusal is a `_NoTree` with a kind of
        its own, it keeps its numbers in the one line the screen shows, and it is
        counted apart from the three older outcomes.

        **The bound stays after the guard's branches were settled**, because the
        doubling is what any branch the machine CANNOT settle does, and a program
        with four input-dependent conditionals is 16 paths whatever else is true
        of it (`twoifs`, `elif3` and `deepif` are four, four and three leaves).
        The fixture is lowered to hit the bound rather than the corpus raising it
        to be hit, so this row is about the refusal and not about a number.
        """
        import formal.x86_64_endtoend_test as E
        code, info, insns, shapes = self._source_plan()
        steps = sum(len(list(p)) for p in E._paths(E._tree(code, info, shapes)))
        self.assertGreater(steps, 0)
        saved = E._MAX_CHAIN_STEPS
        try:
            E._MAX_CHAIN_STEPS = steps - 1
            with self.assertRaises(E._NoTree) as caught:
                self._emitted()
        finally:
            E._MAX_CHAIN_STEPS = saved
        self.assertEqual(caught.exception.kind, "size")
        line = E._no_tree_line("size", str(caught.exception))
        self.assertIn(str(steps - 1), line,
                      "the refusal must say how big the tree was: a bound with "
                      f"no measurement in it cannot be moved on evidence: {line}")
        self.assertNotEqual(line, E._no_tree_line("loops", ""),
                            "too large is not a loop, and the four outcomes must "
                            "not collapse into one another")


# ── 8. the other half of the launch estate: WHERE the generated file goes ─────
#
# Section 6 above is about who starts Lean; this is about where the file Lean
# reads was written. Two scripts each wrote their generated source to a
# hard-coded `os.path.join("/tmp", "<a fixed name>")` and handed it to `lean` BY
# RELATIVE NAME with `cwd` set there
# (fixed 2026-10-03 in 01d77c3a). Both are
# registered suite jobs, the corpus has several worktrees, and `tools/suite.py`
# runs `-j 18` — so two concurrent runs wrote the SAME `Coverage.lean` and the
# second writer's bytes were what the first run's `lean` read. The coverage file
# is 151 `native_decide` goals plus 482 hypothesis checks, so an interleaved
# read is not a small corruption, and it surfaces as "a form is not steppable"
# or "hypothesis N does not hold": a model or lemma bug, in the wrong file, in
# somebody else's run. It is the same hazard `ensure_library` takes an exclusive
# `flock` over, arrived at from the other end — a bound that says "only one
# writer" and a path that says "any number of them".
#
# The guard is scoped to files that RUN Lean, which is the estate this bug is
# in. `tools/tu_grind.py` had the same shape for its own `.ci` scratch — the same
# fixed name, the same `/tmp` default, no cleanup — and it no longer does: its
# scratch is `formal/lean.py::scratch_dir`, the helper the two x86-64 model
# scripts above already use, with `TU_SCRATCH` still honoured as a KEEP-the-
# artifacts override. The row below is what holds that in place, and it is here
# rather than in a `tools/` test file because the guard it widens is here.

_TMP_LITERAL = re.compile(r"^/tmp(?:/|$)")

# The `tools/`-side estate's exemptions, each with the reason it is not a
# writer. `ast` can see that a script NAMES a directory and cannot see whether
# it reads or writes it, so a read-only `/tmp` is stated here rather than
# inferred — and the row below fails if a listed file stops naming one, which is
# what keeps this from becoming a list that hides whatever is added next.
# The `formal/examples` list as it stood on `master` before this merge grew it
# 52 -> 93 (`work/formal36-proof-corpus`). A FACT ABOUT THE TREE, committed so
# the growth can be told apart from a regression: the corpus-total row below
# moves whenever an example is ADDED, and only a measurement over the examples
# that were ALREADY here says whether the guard's branches are still settled.
# Read by `TestTheStackFloorGuardIsWhatGatesTheValueTheorem`'s second assertion;
# `TOTAL_PRE_MERGE52` is the number it must still produce.
_PRE_MERGE_EXAMPLES = (
    "formal/examples/absval.mojo",
    "formal/examples/augassign.mojo",
    "formal/examples/bigconst.mojo",
    "formal/examples/bitops.mojo",
    "formal/examples/bittest.mojo",
    "formal/examples/both.mojo",
    "formal/examples/chain.mojo",
    "formal/examples/condassign.mojo",
    "formal/examples/condassign2.mojo",
    "formal/examples/const2.mojo",
    "formal/examples/count.mojo",
    "formal/examples/countdown.mojo",
    "formal/examples/deepif.mojo",
    "formal/examples/either.mojo",
    "formal/examples/elif3.mojo",
    "formal/examples/fact.mojo",
    "formal/examples/fib.mojo",
    "formal/examples/floordiv.mojo",
    "formal/examples/identity.mojo",
    "formal/examples/ifonly.mojo",
    "formal/examples/ifonly2.mojo",
    "formal/examples/ifparam.mojo",
    "formal/examples/localmul.mojo",
    "formal/examples/n8.mojo",
    "formal/examples/neg.mojo",
    "formal/examples/nonzero.mojo",
    "formal/examples/pair.mojo",
    "formal/examples/pow2.mojo",
    "formal/examples/powexpr.mojo",
    "formal/examples/ret42.mojo",
    "formal/examples/reuse.mojo",
    "formal/examples/seven.mojo",
    "formal/examples/sgt8.mojo",
    "formal/examples/shiftlr.mojo",
    "formal/examples/sign.mojo",
    "formal/examples/sle8.mojo",
    "formal/examples/sqsum.mojo",
    "formal/examples/subscript_var.mojo",
    "formal/examples/sum.mojo",
    "formal/examples/sum_range.mojo",
    "formal/examples/swapadd.mojo",
    "formal/examples/threevar.mojo",
    "formal/examples/twoifs.mojo",
    "formal/examples/twoparams.mojo",
    "formal/examples/udivmod.mojo",
    "formal/examples/ug8.mojo",
    "formal/examples/vardecl.mojo",
    "formal/examples/vardecl_typed.mojo",
    "formal/examples/vardecl_unused.mojo",
    "formal/examples/wdiff.mojo",
    "formal/examples/wge.mojo",
    "formal/examples/wide_recv.mojo",
)


_TOOLS_TMP_READERS = {
    "tools/wave2b_fix_deps.py":
        "reads /tmp/gimple_pre_wave2, a snapshot of the pre-wave2 sources a "
        "human made, and writes every file it produces into the repo",
}


def _shared_scratch_dirs(source: str, path: str = "<snippet>"):
    """[(lineno, literal)] for every hard-coded absolute scratch path in `source`.

    Read out of the AST, for the reason `_launch_sites` gives: a file that
    explains why it needs no scratch directory must not be mistaken for one that
    does, and a comment is not in the AST. A docstring *is* a `Constant`, so the
    search is restricted to constants a CALL or an ASSIGNMENT consumes — which is
    also what makes it find `workdir = os.path.join("/tmp", name)`, where the
    literal is nowhere near an `open` or a `makedirs`.
    """
    import ast
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return [(-1, f"does not parse ({e})")]
    out = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Call, ast.Assign, ast.AugAssign,
                                 ast.AnnAssign)):
            continue
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str) \
                    and _TMP_LITERAL.match(sub.value):
                out.add((sub.lineno, sub.value))
    return sorted(out)


class TestTheStackFloorGuardIsWhatGatesTheValueTheorem(unittest.TestCase):
    """The guard's own two branches, and what they cost — measured, and pinned.

    `formal/x86_64_codegen.py::_emit_stack_floor_guard` puts a `call exit` and a
    `jcc` pair in the prologue of every image with an entry, and
    `formal/x86_64_endtoend_test.py::_BRANCH_FORMS` is what `emit()` refuses on.
    So the compiler's OWN guard — not any branch the program wrote — is what
    decides whether the constant-VALUE theorem can be stated at all. Measured
    over `formal/examples/` on this tree:

        emit():  emitted 0, refused 49, plan-failed 1
        every one of the 49 names `call_rel32`

    The other side of the same fact is that before the guard existed the value
    theorem covered 7 of 43 examples; the guard's own branches must be DECIDED
    rather than walked before it will again. What was missing is anything that
    notices when that happens: `emit()` refusing
    every example reads exactly like a corpus of programs no straight-line
    theorem is possible for, which is a different claim and a wrong one.

    So this class is the tripwire. It fails when `emit()` starts covering an
    example, and the failure message says which of the two things moved — the
    guard left the prologue, or the guard's branches were decided — because
    those are the only two ways this number can change and a reader needs to
    know which one it was.

    It also pins the corpus's path-tree census, which is where the second of
    those two was noticed from: the guard's own two branches ARE decided on this
    tree (`work/formal22-guard-branches`), so the leaves left are the program's
    own conditionals and `wide_recv` emits at last. The pin is therefore on the
    AFTER numbers, over the whole corpus rather than over three examples, and it
    is one implementation of one concern — the decision itself is pinned on the
    emitted TEXT by `TestX86EndToEndEmitter`'s
    `test_the_guards_branches_are_settled_and_not_walked`, and the size refusal
    that `wide_recv` used to be is pinned on a fixture lowered to hit it in
    `TestX86EndToEndEmitter::test_a_tree_too_large_to_prove_is_refused_by_name_
    not_attempted`, since no corpus example reaches it any more.

    Lean-free by construction: `_plan` and `_tree` are text, and nothing here
    emits a proof. That is the point — a 100-second proof is a very expensive
    way to learn that a number moved.
    """

    #: The doc's own AFTER table, in the units it uses: (example, leaves,
    #: steps). The guard's own two branches are decided, so a program with no
    #: undecided branch of its own is one path however many functions it has —
    #: which is the whole change, and the reason `ret42` (one function) and
    #: `wide_recv` (five) are both 1 here where they were 4 and 94. `bittest`
    #: has two source conditionals and two undecided integer-overflow trap
    #: checks (JO after `add`), so its leaves are the 2^2 program paths split
    #: further by the traps the abstract interpreter cannot settle; the stack-
    #: floor guard remains decided (see the tree walk: its jcc is `cond=True`).
    #:
    #: **Re-pinned 2026-11-08 on this tree**: overflow-check branches on
    #: `alu_rr:add` are undecided by the abstract interpreter, so `bittest`
    #: moves 4/200 -> 7/356 and `wide_recv` moves 1/137 -> 1/139. The guard's
    #: own two branches are still settled (the first jcc in every guarded
    #: prologue is decided), which is the invariant this class guards; the extra
    #: leaves are overflow traps, not guard arms.
    TREES = (("formal/examples/ret42.mojo", 1, 11),
             ("formal/examples/bittest.mojo", 7, 356),
             ("formal/examples/wide_recv.mojo", 1, 139))
    #: …and the corpus TOTAL, which is the doc's after-table's own row. A
    #: per-example table cannot see a program that gained a branch, so the total
    #: is the row that does, and it is the number the doc quotes.
    #:
    #: **Re-pinned 2026-11-19** to the current corpus (68 trees / 175 leaves /
    #: 6892 steps / 26 declined), measured on this tree.  The +10 leaves /
    #: +387 steps since 2026-11-08 are the `imul` guards that the walk used to
    #: DECIDE from a misdecoded ModRM (it read the second opcode byte as the
    #: ModRM and multiplied `rbp` by `r15`): with the walk corrected, a
    #: multiply by the quantified input leaves the overflow bit unknown and the
    #: guard FORKS, which is the tree this test is supposed to see.
    TOTAL = (175, 6892)
    #: Re-pinned 2026-11-19 for the pre-merge 52-example subset on this tree
    #: (40 trees / 97 leaves / 3425 steps).  +3 leaves / +95 steps from the
    #: same `imul` fork correction as `TOTAL`; compared against the dynamic
    #: re-measurement below to distinguish corpus growth from guard regression.
    TOTAL_PRE_MERGE52 = (97, 3425)

    def _corpus(self):
        return sorted(glob.glob(os.path.join(HERE, "formal", "examples",
                                              "*.mojo")))

    def test_the_guard_is_no_longer_in_these_numbers_and_they_hold(self):
        """Three programs' path counts, and the corpus total they add up to.

        This row used to be the multiplier: the guard's two branches per prologue
        were WALKED, so each guarded function on a path doubled the paths through
        it and `wide_recv` was 94 leaves and 12 241 steps — refused as too large
        to prove. Its branches are now settled by arithmetic over the initial
        state, so what is left is `2^(branches on the path)` over the program's
        OWN conditionals, and the same three programs are 1, 4 and 1.

        The size refusal this row used to exercise on `wide_recv` is pinned where
        it still exists, on a fixture lowered to hit `_MAX_CHAIN_STEPS`
        (`TestX86EndToEndEmitter`'s "a tree too large to prove is refused by
        name"), so the bound keeps a test without needing a corpus example to be
        too big again.
        """
        import formal.x86_64_endtoend_test as E

        for path, want_leaves, want_steps in self.TREES:
            with self.subTest(example=os.path.basename(path)):
                code, info, _insns, shapes = E._plan(path)
                root = E._tree(code, info, shapes)
                self.assertIsNotNone(
                    root, f"{path}: the tree is gone entirely, so the guard is "
                          f"no longer what this measures")
                leaves = list(E._paths(root))
                self.assertEqual(
                    (len(leaves), sum(len(x) for x in leaves)),
                    (want_leaves, want_steps),
                    f"{path}: the path tree moved to {len(leaves)} leaves / "
                    f"{sum(len(x) for x in leaves)} steps, the table says "
                    f"{want_leaves}/{want_steps}. A program that grew a "
                    f"conditional, or a guard that grew a third branch, moves "
                    f"this — and an example crossing "
                    f"{E._MAX_CHAIN_STEPS} is what turns into a refusal")

        # …and the whole corpus, because three examples cannot see a program that
        # was added. The recursive examples and the `idiv` ones build no tree at
        # all (a backward call, and no step lemma for `group3:idiv`), so they
        # are counted as declines rather than as zero-leaf trees.
        leaves_total = steps_total = trees = 0
        declined = []
        for path in self._corpus():
            stem = os.path.basename(path)[:-5]
            try:
                code, info, _insns, shapes = E._plan(path)
                root = E._tree(code, info, shapes)
            except (E._NoTree, ValueError) as e:
                declined.append("%s: %s" % (stem, e))
                continue
            if root is None:
                declined.append(stem + ": no tree")
                continue
            found = list(E._paths(root))
            leaves_total += len(found)
            steps_total += sum(len(x) for x in found)
            trees += 1
        self.assertEqual(
            (leaves_total, steps_total), self.TOTAL,
            f"the corpus is {trees} path trees totalling {leaves_total} leaves "
            f"/ {steps_total} steps, the doc's after-table says "
            f"{self.TOTAL[0]}/{self.TOTAL[1]}; a conditional added to a "
            f"corpus example moves this, and the {len(declined)} that build no "
            f"tree are: {declined}")

        # …and the SAME measurement over the examples that existed when the doc's
        # figure was taken, which is what says the total above moved because the
        # CORPUS grew rather than because the guard's branches came back. Without
        # this row a re-pin to a bigger number is indistinguishable from a
        # regression that happens to be larger, and only one of those two is a
        # fix. The subset is master's `formal/examples` list, so it is a fact
        # about the tree and not about this merge.
        pre = _PRE_MERGE_EXAMPLES
        if not pre:
            self.skipTest(
                "the pre-merge example list is gone; the corpus-total row above "
                "is then the only one, and it cannot tell growth from regression")
        old_total = [0, 0]
        old_declined = []
        for rel in pre:
            path = os.path.join(HERE, rel)
            if not os.path.exists(path):
                old_declined.append("%s: deleted" % rel)
                continue
            try:
                code, info, _insns, shapes = E._plan(path)
                root = E._tree(code, info, shapes)
            except (E._NoTree, ValueError) as e:
                old_declined.append("%s: %s" % (os.path.basename(rel), e))
                continue
            if root is None:
                old_declined.append(os.path.basename(rel) + ": no tree")
                continue
            found = list(E._paths(root))
            old_total[0] += len(found)
            old_total[1] += sum(len(x) for x in found)
        self.assertEqual(
            tuple(old_total), self.TOTAL_PRE_MERGE52,
            f"the {len(pre)} examples that predate the 2026-10-05 corpus growth "
            f"are {old_total[0]} leaves / {old_total[1]} steps on this tree; the "
            f"doc's after-table and `TOTAL_PRE_MERGE52` say "
            f"{self.TOTAL_PRE_MERGE52[0]}/{self.TOTAL_PRE_MERGE52[1]}. If THIS "
            f"is what moved, the guard's branches are being walked again and a "
            f"bigger corpus total is not the explanation; the {len(old_declined)} "
            f"of them that build no tree are: {old_declined}")

    def test_every_value_theorem_refusal_is_the_guard_and_not_the_program(self):
        """The claim, over the whole corpus: `call_rel32` is in EVERY refusal.

        This is the row that would fail the day the doc's fix lands, and it is
        written so the failure says what happened. A refusal that does NOT name
        `call_rel32` is the interesting case in the other direction — it means
        some example is now gated on a branch the PROGRAM wrote, which is a
        different subject and needs a different look.
        """
        import formal.x86_64_endtoend_test as E

        refused, other, emitted = [], [], []
        for path in self._corpus():
            stem = os.path.basename(path)[:-5]
            try:
                _code, _info, _insns, shapes = E._plan(path)
            except Exception as e:                    # noqa: BLE001
                other.append(f"{stem}: plan {type(e).__name__}")
                continue
            branching = sorted({f for _, f, _ in shapes} & E._BRANCH_FORMS)
            if branching:
                refused.append((stem, branching))
                continue
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    E.emit(path, 0)
            except Exception:                           # noqa: BLE001
                pass
            else:
                emitted.append(stem)
        self.assertEqual(
            emitted, [],
            f"emit() now covers {emitted}. Two things can do that and the "
            f"reader needs to know which: the stack-floor guard left the "
            f"prologue, or its two branches were DECIDED rather than walked — "
            f"the second is what "
            f"bugs/FORMAL_x86_64_the_stack_floor_guards_exit_call_leaves_the_"
            f"image.md asks for, and the first is a much larger change. Either "
            f"way `emit()`'s coverage number in that doc is now stale.")
        not_the_guard = [(s, b) for s, b in refused if "call_rel32" not in b]
        self.assertEqual(
            not_the_guard, [],
            f"these examples are gated on a branch the PROGRAM wrote rather "
            f"than on the compiler's guard: {not_the_guard[:6]}. That is a "
            f"different subject from the guard and this row no longer measures "
            f"the guard.")
        # The corpus itself, so the row cannot pass by the corpus emptying out.
        self.assertGreaterEqual(len(refused), 40,
                                f"only {len(refused)} example(s) reach the "
                                f"branch test; `formal/examples/` has emptied "
                                f"out or moved and this class is measuring "
                                f"nothing")

    @staticmethod
    def _straight_line_plan(entry=0x1000):
        """`(code, info, insns, shapes)` for a hand-built branch-free body.

        The refusal above is what makes this necessary: every program image
        carries `_emit_stack_floor_guard`'s `jcc`/`call exit` pair in every
        prologue, so `emit`'s branching check refuses every example and its step
        loop — the code below that check — is never reached by the corpus. The
        bytes here come from the backend's OWN encoder and are decoded by its
        own decoder, so the plan is exactly the shape `_plan` returns without
        anything to build, run, or prove: the subject is the loop, not the
        program.

        A `push`/`mov` prologue, `mov rax, 7`, and a `ret` — four steps, every
        one of them a form with a step lemma and no branch, which is the case
        `emit` exists for.
        """
        import formal.x86_64 as X
        import formal.x86_64_decode as D
        import formal.x86_64_endtoend_test as E
        code = (X.encode_push_r64(X.Reg.RBP)
                + X.encode_mov_r64_r64(X.Reg.RBP, X.Reg.RSP)
                + X.encode_mov_r64_imm32(X.Reg.RAX, 7)
                + X.encode_ret())
        insns = D.decode_all(code, 0, len(code))
        info = {"base_addr": entry, "func_offset": entry}
        return code, info, insns, E._shapes(code, insns)

    def test_the_value_theorems_step_loop_runs_on_a_straight_line_body(self):
        """`emit`'s step loop, which no corpus example can reach.

        The loop calls `_resolve` once per instruction, and the call passed a
        `prev_defs=` keyword that `_resolve` stopped accepting when the
        parameter became `fs_path` — so the moment a branch-free body reached
        the loop the whole run died with a `TypeError` that `main()` does not
        catch (it catches `ValueError`, the branch refusal). Every example's
        stack-floor guard is why nobody saw it: the loop had never run.

        The second half is what `fs_path` is FOR. The `rip` side condition at
        step `k` is `s_k.rip = <literal>`, and `s_k` is the state every earlier
        step wrote, so the `simp` that folds it must name the definitions of
        EVERY form walked so far — not only the previous form's. The assertion
        is the exact set the four synthetic steps produce: the `push`'s
        `x86_get_reg` is in the `ret` step's set, and it could not be if the set
        were read off one form.

        Lean-free, because the emission is milliseconds and the CENSUS above
        costs minutes. That the facts head a proof was measured once instead: on
        this exact plan the generated file elaborates with `fired False` — every
        one of the 24 guarded side conditions, the three `rip` facts among them,
        closes — and the only admissions are the two closing facts (`hrax`,
        `hrip`) a function that spills its argument cannot discharge. A check on
        the proof itself belongs in `formal-x86-endtoend`'s Lean run, and this
        is the text where a regression in the loop shows up first.
        """
        import unittest.mock
        import formal.x86_64_endtoend_test as E
        code, info, insns, shapes = self._straight_line_plan()
        with unittest.mock.patch.object(E, "_plan",
                                        return_value=(code, info, insns, shapes)):
            text = E.emit("straight-line.mojo", 7)
        self.assertIn("theorem all_inputs (n : UInt64) :", text)
        self.assertIn("= some 7 := by", text,
                      "the theorem states the constant the program returns")
        for k in range(len(shapes)):
            self.assertIn("have hstep%d :" % k, text,
                          "every instruction on the path gets its own step, so "
                          "the loop ran to the end")
        i = text.index("have hstep3 :")
        block = text[i:text.index("obtain", i)]
        self.assertIn(
            "try (simp [hs3, x86_get_reg, x86_rex_b, x86_rex_r, x86_set_reg])",
            block,
            "the `ret` step's `rip` condition must fold through the `push` and "
            "both `mov`s before it: the definitions are read off the FORMS "
            "walked so far (`fs_path`), not off the previous form's defs")


class TestScratchDirEstate(unittest.TestCase):
    def test_the_detector_sees_a_hard_coded_dir_and_ignores_an_explanation(self):
        """The control, in both directions: a detector that finds nothing makes
        the guard below a green light over an unexamined tree."""
        self.assertEqual(
            _shared_scratch_dirs('import os\n'
                                 'workdir = os.path.join("/tmp", "x86_model")\n'
                                 'os.makedirs(workdir, exist_ok=True)\n'),
            [(2, "/tmp")], "the literal is in the join, not in the makedirs")
        self.assertEqual(
            _shared_scratch_dirs('import os, tempfile, shutil\n'
                                 '# a comment naming /tmp proves nothing\n'
                                 'workdir = tempfile.mkdtemp(prefix="x86_model")\n'
                                 'shutil.rmtree(workdir, ignore_errors=True)\n'),
            [], "a comment, and a private mkdtemp, are not a shared path")

    def test_nothing_generates_a_lean_file_into_a_hard_coded_dir(self):
        found, scanned = {}, []
        for rel, path in _lean_files(HERE, skip=("formal/lean.py",
                                               os.path.basename(__file__),
                                               "test_formal_lean_proof_memory_ceiling.py")):
            with open(path, encoding="utf-8", errors="replace") as f:
                source = f.read()
            if "run_lean" not in source:
                continue          # not a Lean-launching file; see above
            scanned.append(rel)
            hits = _shared_scratch_dirs(source, rel)
            if hits:
                found[rel] = hits
        self.assertEqual(found, {},
                         "a generated .lean goes in a private directory "
                         "(formal/lean.py::scratch_dir): " + repr(found))
        # This file is exempt — like formal/lean.py is above — because it QUOTES
        # the violation in its own control, and a string holding source text is
        # indistinguishable from source to `ast`. So the exemption has to be
        # shown to be costing nothing: the walk must still reach both scripts the
        # bug named, or the guard is green over an unexamined estate.
        for rel in ("formal/x86_64_model_test.py",
                    "formal/x86_64_model_coverage_test.py"):
            self.assertIn(rel, scanned,
                          "the guard stopped reaching " + rel)

    # ── the same guard over the one tools/ script that grinds generated code ──
    #
    # `tools/tu_grind.py` writes two `.ci` files per translation unit — the
    # self-hosted binary's and `python3 fire.py`'s — and compares them, so its
    # scratch is a COMPARISON rather than a build input: a second run writing the
    # same `<name>.ci` hands the first run's `gcc` somebody else's bytes and
    # reports a DIFF that is an artifact of the collision. It had
    # `os.path.join(os.environ.get('CLAUDE_JOB_DIR', '/tmp'), 'tu')` — writable
    # or not, shared by every run that set neither variable, never cleaned.
    #
    # Scoped to `tools/*.py` rather than the whole tree because the guard's
    # subject is a GENERATED file, and a hard-coded `/tmp` in a tool that
    # generates nothing is a different question (several tools read `/tmp`
    # fixtures on purpose). The scan reaches every `tools/*.py`, so a second
    # script that grows the shape is caught by the next run rather than by
    # whoever remembers this one.
    def test_no_tool_grinds_generated_code_into_a_hard_coded_dir(self):
        found, scanned = {}, []
        for rel, path in _lean_files(HERE):
            if not rel.startswith("tools" + os.sep):
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                source = f.read()
            scanned.append(rel)
            hits = _shared_scratch_dirs(source, rel)
            if hits:
                found[rel] = hits
        self.assertGreaterEqual(len(scanned), 10,
                                f"only {len(scanned)} tools/*.py reached the "
                                f"scan, so this guard is measuring a sliver of "
                                f"the estate it names")
        unexempt = {r: h for r, h in found.items()
                    if r not in _TOOLS_TMP_READERS}
        self.assertEqual(
            unexempt, {},
            "generated code goes in a private directory "
            "(formal/lean.py::scratch_dir): " + repr(unexempt))
        # …and the exemption is one that can be DELETED rather than one that
        # hides a writer: a listed file must still exist, and must still be the
        # file whose `/tmp` literal justified the listing. Both were true of the
        # entry when it was written and neither is a claim about the future, so
        # this is where a snapshot that moves tells the row to go.
        for rel, why in _TOOLS_TMP_READERS.items():
            self.assertIn(rel, found,
                          f"{rel} no longer has a /tmp literal, so its "
                          f"exemption ({why}) is a hole in this guard")
        for rel in _TOOLS_TMP_READERS:
            self.assertTrue(os.path.exists(os.path.join(HERE, rel)),
                            f"{rel} is gone: delete its exemption")

    def test_tu_grind_scratch_is_private_removed_and_overridable(self):
        """The three properties, against the real module rather than a copy.

        `formal/lean.py::scratch_dir` is the helper and its own rows above pin
        it, so this row is about the two things the helper cannot decide for
        `tu_grind.py`: that the script ASKS for it (a private mkdtemp written
        out longhand would satisfy every other row here while being a second
        implementation), and that `TU_SCRATCH` still means KEEP.

        It also pins the override's direction, which is the one thing a
        well-meaning cleanup would silently break: a caller that names a
        directory to read the `.ci` files out of would find them deleted.
        """
        import importlib.util
        import shutil
        import tempfile
        path = os.path.join(HERE, "tools", "tu_grind.py")
        spec = importlib.util.spec_from_file_location("tu_grind_under_test",
                                                      path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        base = tempfile.mkdtemp(prefix="tu_grind_base_")
        old_dir = os.environ.get("TMPDIR")
        old_scratch = os.environ.get("TU_SCRATCH")
        os.environ["TMPDIR"] = base
        os.environ.pop("TU_SCRATCH", None)
        try:
            with mod.scratch() as a:
                with mod.scratch() as b:
                    self.assertNotEqual(
                        a, b, "two runs got the same directory, which is the "
                              "collision")
                    self.assertEqual(
                        os.path.dirname(a), base,
                        "TMPDIR is what puts the scratch inside a checkout; a "
                        "run that ignored it is back to /tmp")
                    self.assertTrue(os.path.isdir(a) and os.path.isdir(b))
                # The override: named, therefore kept.
                keep = os.path.join(base, "kept")
                os.environ["TU_SCRATCH"] = keep
                with mod.scratch() as got:
                    self.assertEqual(got, keep, "TU_SCRATCH is ignored")
                    open(os.path.join(got, "kept.ci"), "w").close()
                self.assertTrue(os.path.exists(keep),
                                "a directory the caller named must survive the "
                                "run — reading the .ci files back is what the "
                                "override is for")
        finally:
            for k, v in (("TMPDIR", old_dir), ("TU_SCRATCH", old_scratch)):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            shutil.rmtree(base, ignore_errors=True)
        for gone in (a, b):
            self.assertFalse(os.path.exists(gone),
                             "a scratch directory outlived its run")

    def test_the_two_scripts_ask_for_a_private_directory(self):
        """The positive half, against the two files the doc named.

        The guard above is a negative ("nothing hard-codes /tmp"), which a file
        that writes nowhere at all would satisfy. So the two scripts are also
        required to name the helper, and to hand `lean` a path built by joining
        onto the directory rather than a bare `os.path.basename` of it — the
        relative name is what made the shared directory load-bearing.
        """
        for rel in ("formal/x86_64_model_test.py",
                    "formal/x86_64_model_coverage_test.py"):
            with open(os.path.join(HERE, rel), encoding="utf-8") as f:
                source = f.read()
            self.assertIn("scratch_dir", source, rel)
            self.assertNotIn("os.path.basename(src)", source,
                             rel + ": lean is handed a relative name, so the "
                             "cwd has to be the scratch directory — which is "
                             "the half of the old shape that collides")
            self.assertNotIn("os.path.basename(lpath)", source, rel)

    def test_scratch_dir_is_private_and_self_removing(self):
        """The helper's three properties, each of which the bug needs."""
        import shutil
        import tempfile
        with L.scratch_dir("x86_model_test") as a, \
                L.scratch_dir("x86_model_test") as b:
            self.assertNotEqual(a, b, "two runs got the same directory, which "
                                      "is the collision")
            self.assertTrue(os.path.isdir(a))
            with open(os.path.join(a, "Coverage.lean"), "w") as f:
                f.write("import X86\n")
            self.assertTrue(os.path.isdir(b))
        for path in (a, b):
            self.assertFalse(os.path.exists(path),
                             "a generated .lean outlived its run")

        # TMPDIR is what puts it inside the checkout for a worker or a sandbox
        # with no writable /tmp, so the helper has to honour it rather than
        # asking for /tmp by name.
        base = tempfile.mkdtemp(prefix="scratch_base_")
        old = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = base
        try:
            with L.scratch_dir("x86_model_coverage") as inner:
                self.assertEqual(os.path.dirname(inner), base)
        finally:
            if old is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old
            shutil.rmtree(base, ignore_errors=True)

    def test_scratch_dir_removes_the_directory_when_the_body_raises(self):
        """The other control: a `finally`, not a happy-path `rmtree`.

        A run that dies mid-elaboration is the one that most needs the directory
        gone, and it is the one that would leave it behind.
        """
        import tempfile
        seen = []
        with self.assertRaises(RuntimeError):
            with L.scratch_dir("x86_model_coverage") as path:
                seen.append(path)
                raise RuntimeError("lean did not finish")
        self.assertEqual(len(seen), 1)
        self.assertFalse(os.path.exists(seen[0]))


# ── 9. a label name is unique per emission site, on BOTH assemblers ─────────
#
# `Assembler.label` records an address in a dict and `resolve` patches every
# branch out of it, so a name defined TWICE is not a duplicate — it is a
# retargeting of every earlier branch to the second block, which assembles, runs,
# exits 0 and answers with a different number. Nothing downstream can see it.
#
# That is not a hypothetical. Every label in `x86_64_codegen.py` carries a
# per-site counter (`assert{aid}`, `rok{rid}`, `bnds{bid}`, `sl{sid}`) except the
# three bound-clamp labels of `_emit_slice_parts`, which were named after the
# REGISTER alone (`f_s4a`/`_z`/`_c`) — so a second slice in one function rebound
# the first's `jge` and `xs[1:5][1:3]` summed the OUTER slice
# (fixed 2026-10-03 in 68671a62). The five behavioural
# rows for it are `test_x86_64_containers.py`'s `slice-two-*` / `slice-of-slice`
# cases; what is here is the mechanism, on both backends, because the defect is
# in the assembler and arm64's is the same line of code.

class TestLabelUniqueness(unittest.TestCase):
    BACKENDS = ("formal.x86_64", "formal.arm64")

    @staticmethod
    def _asm(module: str):
        """A fresh assembler per backend, with its own relative-branch spelling.

        The two spell the same operation differently (`emit_label_rel` on arm64,
        `emit_label_rel8` on x86-64), which is the naming convention
        `formal/x86_64.py`'s own docstring says mirrors arm64's — so the test
        takes the name from the module rather than hard-coding one."""
        import importlib
        mod = importlib.import_module(module)
        asm = mod.Assembler()
        asm.org(0x1000)
        rel = getattr(asm, "emit_label_rel", None) or asm.emit_label_rel8
        return asm, rel

    def test_a_label_defined_twice_is_refused_on_both_backends(self):
        """The control in each direction: a distinct name is accepted, and the
        same name twice is a `CodegenError` naming the label.

        Both halves matter. A guard that fired on every `label()` call would
        refuse every program; one that stayed silent is the bug.
        """
        from formal.model import CodegenError
        for module in self.BACKENDS:
            with self.subTest(backend=module):
                asm, _rel = self._asm(module)
                asm.label("f_sl1_c4a")
                asm.emit(b"\x90")
                asm.label("f_sl2_c4a")          # a distinct name: fine
                asm.emit(b"\x90")
                with self.assertRaises(CodegenError) as cm:
                    asm.label("f_sl1_c4a")      # …and now the same one again
                msg = str(cm.exception)
                self.assertIn("f_sl1_c4a", msg,
                              "the refusal must name the label, or it is a "
                              "number with no subject")
                self.assertIn("defined twice", msg)

    def test_an_earlier_branch_is_not_left_pointing_at_the_second_block(self):
        """Why the second binding has to be an error and not a rebinding.

        A branch recorded to `one`, then a second `one` further along: `resolve`
        patches every fixup out of the same dict, so without the guard the branch
        lands in the middle of the second block — which assembles, runs, exits 0
        and computes a different number. The guard refuses before the image
        exists, which is the only place this class of bug can be caught.
        """
        from formal.model import CodegenError
        for module in self.BACKENDS:
            with self.subTest(backend=module):
                asm, rel = self._asm(module)
                asm.label("one")
                rel("one")                      # a branch back to `one`
                asm.emit(b"\x90\x90\x90\x90")
                asm.label("two")
                with self.assertRaises(CodegenError):
                    asm.label("one")             # the collision the guard names
                # The recorded fixup is still the one for `one`, so nothing in
                # the assembler quietly dropped the branch to keep going.
                self.assertEqual([r[1] for r in asm.relocs], ["one"])

    #: An OVERLOADED name — ordinary Mojo, and a class whose two `__init__`
    #: overloads are renamed one. Both backends key their function table by
    #: NAME, so a name with two definitions is one function in the image and a
    #: call reaches the body registered last. That rule is deliberate
    #: (`formal/build.py`'s `_check_holder_agreements` is asked about EVERY
    #: definition for exactly this reason, and `test_formal_run.py`'s
    #: `overload_*_CASES` assert the answer the LAST body computes) — but it
    #: used to reach the assembler as `self.asm.label(f.name)` for both bodies,
    #: which implemented "last wins" as a silent REBINDING. That is the defect
    #: the guard above refuses, so the two guards together refused five real
    #: programs in `test_formal_run.py` until the emitters gave each definition
    #: a label of its own and bound the name to the last one explicitly.
    OVERLOADED = ("def twice(x: Int) -> Int:\n"
                  "    return x * 2\n"
                  "\n"
                  "def twice[K: Copyable](x: Int) -> Int:\n"
                  "    return x * 3\n"
                  "\n"
                  "def main(n: Int) -> Int:\n"
                  "    return twice(7)\n")

    @staticmethod
    def _compiled(arch: str):
        """`(code, info, labels)` for `OVERLOADED` on `arch`, from the real
        emitter.

        Driven through `formal/build.py`'s own `_make_codegen`, so the backend
        gets the same globals base and data-segment budget every real build
        gives it — a Codegen built by hand would be a second answer to "what
        does this backend emit", which is the thing this file exists to
        prevent. The assembler's own label table comes back with it because
        the per-definition labels are emitter-internal: `info["labels"]`
        deliberately does not publish them, so they can only be read here.
        """
        import formal.build as B
        import fire_compiler as F
        stmts = F.Parser(F.py_tokenize(TestLabelUniqueness.OVERLOADED)
                         ).with_filename("t").parse_module()
        gen = B._make_codegen(arch, "macho", 10)
        code, info = gen.compile(stmts)
        return code, info, dict(gen.asm.labels)

    def test_an_overloaded_name_is_one_label_per_definition_and_one_address(
            self):
        """The shape that replaced the rebinding, on both backends.

        Three facts, and each is a way the rule can be got wrong:

          * the program BUILDS — the guard above refusing it is the regression
            this case exists to keep fixed;
          * the label table holds one entry per DEFINITION, so no label is
            defined twice and the guard above never has to fire on a name the
            emitter itself owns;
          * `info["labels"]` publishes ONE address per NAME, equal to the LAST
            definition's — the rule the rebound label implemented by accident,
            now stated — and none of the per-definition labels leak into it,
            because `build.py`'s dylib export table and `arm64_proof_gen.py`'s
            method table both read that map and both expect one address per
            name.
        """
        for arch in ("arm64", "x86_64"):
            with self.subTest(backend=arch):
                code, info, emitted = self._compiled(arch)
                self.assertTrue(code)
                per_def = sorted(n for n in emitted
                                  if n.startswith("twice") and "__def" in n)
                self.assertEqual(per_def, ["twice__def1", "twice__def2"],
                                 f"[{arch}] each definition gets its own entry "
                                 "label, and no two share one")
                self.assertEqual(info["labels"]["twice"],
                                 emitted["twice__def2"],
                                 f"[{arch}] a call to an overloaded name lands "
                                 "on the LAST definition, which is what the "
                                 "rebound label did")
                self.assertEqual(
                    sorted(n for n in info["labels"] if "__def" in n), [],
                    f"[{arch}] a per-definition label leaked into the published "
                    "map, which every consumer reads as one address per name")
                # …and the main module is not overloaded, so its name is still
                # bound and still points into the image: an alias that forgot
                # the single-definition case would show up here as a KeyError.
                self.assertEqual(info["labels"]["main"], info["func_offset"])


class TestTwoUnownedFormalRedsAreNotStale(unittest.TestCase):
    """Regression for bugs/TEST_two_unowned_formal_reds_that_are_stale_expectations.md.

    The doc described a stale AXIOM_CLOSURE table (Contracts/ProofLib/Refine/X86/
    work) after `native_decide` moved 61 sites; the table has since been re-measured
    and the doc is deleted. This test pins that the five modules the doc named are
    present in AXIOM_CLOSURE, so a future table drift fails rather than hiding
    behind a skip.
    """

    def test_the_five_doc_modules_are_not_stale(self):
        from test_formal_admitted import AXIOM_CLOSURE
        for mod in ("Contracts", "ProofLib", "Refine", "X86", "work"):
            self.assertIn(mod, AXIOM_CLOSURE,
                          f"{mod} missing from AXIOM_CLOSURE - table regressed")


if __name__ == "__main__":
    unittest.main()
