#!/usr/bin/env python3
"""`tools/formal_host_import_shapes.py` is a measurement, so its READERS are
pinned — one case each, and each case a filter that is what separates.

    python3 test_formal_host_import_shapes.py [-v]

`tools/formal_sweep_causes.py --host` ranks the host-import rows by files
blocked and adds a `uses:` column. That column cannot answer the question the
queue actually asks, for two reasons this tool exists to close, and both are
pinned here:

  * for a module with no `.py` source in this interpreter's stdlib it can only
    print a LOWER BOUND (`itertools`, `builtins`, `resource`, `pwd`), and the
    count it cannot get is answerable from the other end — the swept file's own
    AST says what it spells;
  * "the file names it" is not "a `.mojo` module can answer it". A value on this
    path is one 64-bit word, so the SHAPE of each use decides whether a module
    could answer it at all, and the tool's column is that shape.

WHAT IS PINNED, AND WHY IT IS THE READERS AND NOT THE NUMBERS
---------------------------------------------------------------
A number here moves with the tree: the whole point of the `live` column is that
it re-reads the files NOW, so a wave's effect shows up without a re-sweep and a
snapshot of it would be red within a week and mean nothing when it went green.
So the readers are pinned on synthetic sources where each case is a filter that
is what separates two shapes, and the only things pinned against the real corpus
are properties that must hold for the instrument to be an instrument at all
(§`TestAgainstTheRealCorpus`) plus three `live=0` ratchets whose going red is
the signal anyone wants.

The instrument is a parse and a walk. No build, no Lean, no sweep.
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import formal_host_import_shapes as S     # noqa: E402
import tools.formal_host_import_wall as _wall  # noqa: E402

# Every shape the tool can print. A shape that is not in this set is a bug in
# the tool or in this table, and the corpus test below fails on either — the
# point being that a new shape cannot appear in a report without somebody
# having decided what it MEANS, since the whole reading of the table is which
# shapes stand between a row and a module.
SHAPES = {"WORD", "FIELD", "SUBSCRIPT", "CONCAT", "FSTRING", "BARE",
          "DECORATOR", "MODULE", "STAR", "DEAD"}


def write(directory, name, source):
    path = os.path.join(directory, name)
    with open(path, "w") as f:
        f.write(source)
    return path


class TestTheShapes(unittest.TestCase):
    """One source per shape, each one a case a parent lookup would get wrong."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="hostmods_shapes_")

    def shapes(self, source, module="zlib"):
        path = write(self.dir, "probe.py", source)
        return S.uses_in(path, module)

    def test_a_call_is_a_word(self):
        got = self.shapes("import zlib\n\nzlib.crc32(1)\n")
        self.assertEqual(got, {"zlib.crc32": {"WORD"}})

    def test_a_field_through_a_call_is_both(self):
        """`f(x).attr` is a WORD AND a FIELD, and reporting only one of the two
        says the wrong thing: the call is the shape a module could publish and
        the field is what stands in its way, so a row reported as `WORD` alone
        reads as work."""
        got = self.shapes("import zlib\n\nzlib.crc32(1).name\n")
        self.assertEqual(got, {"zlib.crc32": {"WORD", "FIELD"}})

    def test_a_bare_name_is_not_a_word(self):
        """`os.sep` and `os.getenv("HOME")` look alike to a reader who looks
        one parent out, and they are different problems: one is refused as a
        read of a module-level name, the other lowers. So a name nothing CALLS
        is `BARE`, and it is `BARE` whether it is an operand, an argument or a
        statement of its own."""
        for src, why in (
                ("import zlib\n\nx = zlib.ZLIB_VERSION == 1\n",
                 "as an operand"),
                ("import zlib\n\nzlib.crc32(zlib.ZLIB_VERSION)\n",
                 "as an argument"),
                ("import zlib\n\nzlib.ZLIB_VERSION\n",
                 "as a statement of its own")):
            with self.subTest(why):
                got = self.shapes(src)
                self.assertEqual(got["zlib.ZLIB_VERSION"], {"BARE"})

    def test_a_subscript_and_a_concatenation_are_theirs_own(self):
        """Both need something a word is not — a container and a buffer — and
        both are refusals of their own rather than the field refusal, so
        collapsing them into one shape would hide which refusal a reader is
        looking at."""
        self.assertEqual(
            self.shapes("import zlib\n\nzlib.crc32(1)[0]\n")["zlib.crc32"],
            {"WORD", "SUBSCRIPT"})
        self.assertEqual(
            self.shapes("import zlib\n\nzlib.crc32(1) + 'x'\n")["zlib.crc32"],
            {"WORD", "CONCAT"})
        self.assertEqual(
            self.shapes("import zlib\n\nf'{zlib.crc32(1)}'\n")["zlib.crc32"],
            {"WORD", "FSTRING"})

    def test_a_dead_import_is_dead_and_not_zero(self):
        """A dead import blocks a file for the same reason an absent module
        does, and it is invisible in every count that only asks "does the file
        mention the module". `tools/apply_extraction.py`'s `import copy` was
        one, and deleting it closed the `copy` row's only `alone` file."""
        self.assertEqual(self.shapes("import zlib\n\ndef f() -> int:\n"
                                     "    return 1\n"),
                         {"zlib": {"DEAD"}})

    def test_a_comment_and_a_string_are_prose_not_uses(self):
        got = self.shapes("# zlib.crc32(1)\n"
                          "TEXT = 'import zlib; zlib.crc32(1)'\n"
                          "import zlib\n\ndef f() -> int:\n    return 1\n")
        self.assertEqual(got, {"zlib": {"DEAD"}})


class TestTheThreeBindings(unittest.TestCase):
    """CPython has three ways to bind a module's name and reading only one of
    them is how a row looks busy when it is not."""

    def setUp(self):
        # unittest-native cleanup, as in test_formal_host_import_wall.py's
        # TempTree: one directory per case used to leak into the shared temp.
        self._tmp = tempfile.TemporaryDirectory(prefix="hostmods_bind_",
                                                ignore_cleanup_errors=True)
        self.dir = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def shapes(self, source, module="zlib"):
        return S.uses_in(write(self.dir, "probe.py", source), module)

    def test_a_from_import_is_read_through_the_BOUND_NAME(self):
        """`from zlib import crc32` never spells `zlib` at all, so a reader that
        only looks for `zlib.something` reports the name as unused."""
        got = self.shapes("from zlib import crc32\n\ncrc32(1)\n")
        self.assertEqual(got, {"zlib.crc32": {"WORD"}})

    def test_a_from_import_bound_and_never_read_is_dead(self):
        self.assertEqual(self.shapes("from zlib import crc32\n\n"
                                     "def f() -> int:\n    return 1\n"),
                         {"zlib.crc32": {"DEAD"}})

    def test_an_alias_is_followed(self):
        got = self.shapes("import zlib as _z\n\n_z.crc32(1)\n")
        self.assertEqual(got, {"zlib.crc32": {"WORD"}})

    def test_a_dotted_import_binds_the_TOP_name(self):
        """`import a.b` binds `a`, not `a.b`. Reading it the other way made
        every `import importlib.util` in the corpus read as a DEAD import —
        which is the one answer this tool must never give about a live file,
        and it took a reader that had been written to catch exactly that class
        of mistake."""
        got = self.shapes("import zlib.util\n\nzlib.util.crc32(1)\n",
                          module="zlib.util")
        self.assertEqual(got, {"zlib.util.crc32": {"FIELD", "WORD"}})
        # And a row keyed on the TOP name is a row this file is in, because
        # `import a.b` imports `a`. A row that quietly omits a file reads as a
        # row that shrank.
        top = self.shapes("import zlib.util\n\nzlib.util.crc32(1)\n",
                          module="zlib")
        self.assertEqual(top, {"zlib.util.crc32": {"FIELD", "WORD"}})

    def test_a_dotted_imports_name_is_spelled_relative_to_the_MODULE(self):
        """`importlib.util.spec_from_file_location` is a name out of
        `importlib.util`, so the row keyed on `importlib.util` reports that
        name — not one with `util` on the end of it, which is what appending
        the attribute to the module's own spelling gives."""
        got = self.shapes("import importlib.util\n\n"
                          "importlib.util.find_spec('x')\n",
                          module="importlib.util")
        # `FIELD` as well, and it is right: `importlib.util.find_spec` reads a
        # module-level name (`util`) out of a module, and on this path a
        # module-level name is not a word. The real corpus agrees —
        # `test_arm64_encoders.py` and `tools/formal_sweep_causes.py` both read
        # as `FIELD,WORD` for exactly this reason.
        self.assertEqual(got, {"importlib.util.find_spec": {"FIELD", "WORD"}})

    def test_the_module_object_as_a_value_is_its_own_shape(self):
        """`dir(builtins)` is not a name out of `builtins`, and calling it a
        dead import would be as wrong as calling it a word: two whole rows
        (`builtins`, `importlib.util`) want the MODULE, and the refusal is its
        own — "a module is not a value this path can place: there is no
        register, frame slot or `__DATA` word for it"."""
        self.assertEqual(self.shapes("import builtins\n\ndir(builtins)\n",
                                     module="builtins"),
                         {"builtins": {"MODULE"}})

    def test_reaching_through_a_module_is_NOT_using_it_as_a_value(self):
        """`zlib.crc32` does not also read `zlib` as a value. Counting the Name
        that is an Attribute's base would put a `MODULE` on every row in the
        table, which is the same class of bug as the one above: a shape that
        looks plausible and is not there."""
        self.assertEqual(self.shapes("import zlib\n\nzlib.crc32(1)\n"),
                         {"zlib.crc32": {"WORD"}})

    def test_a_star_import_is_reported_and_NOT_resolved(self):
        """Any name in the file could have come from `M`, so guessing which is
        worse than saying so — and saying so is the shape a reader can act on."""
        got = self.shapes("from zlib import *\n\ncrc32(1)\n")
        self.assertEqual(got, {"zlib.*": {"STAR"}})

    def test_a_decorator_is_its_own_shape(self):
        """A decorator on a function OR a class is DROPPED, silently, by both
        backends, so a name used here would make the program build and enforce
        nothing. It is recorded next to the other shapes rather than instead of
        them: `version.py`'s `@functools.lru_cache(maxsize=1)` is both a
        decorator and a call."""
        got = self.shapes("import zlib\n\n@zlib.cache(maxsize=1)\n"
                          "def f() -> int:\n    return 1\n")
        self.assertEqual(got["zlib.cache"], {"WORD", "DECORATOR"})
        cls = self.shapes("import zlib\n\n@zlib.marker\n"
                          "class C:\n    pass\n")
        self.assertEqual(cls["zlib.marker"], {"BARE", "DECORATOR"})


class TestTheLogReader(unittest.TestCase):
    """The terminal module is the LAST one in the chain, and a line whose
    terminal module cannot be found is DROPPED AND COUNTED rather than guessed
    at: a row keyed on the wrong module is worse than a missing row, because it
    names a module the file does not import."""

    LINE = ("NOT-ANSWERABLE/HOST-IMPORT: {path}  (build: {path} imports "
            "'{first}', which cannot be built either: dep.py imports '{second}',"
            " which is a host module (CPython standard library), which has no "
            "Mojo source for this backend to compile)\n")

    def read(self, lines):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.writelines(lines)
            path = f.name
        try:
            return S.parse_log(path)
        finally:
            os.unlink(path)

    def test_a_chain_is_peeled_to_its_INNERMOST_host_module(self):
        rows, missed = self.read([
            self.LINE.format(path="tools/suite.py", first="cas", second="zlib")])
        self.assertEqual(rows, [("tools/suite.py", "zlib")])
        self.assertEqual(missed, 0)

    def test_the_no_tier_wording_is_matched_too(self):
        """`tokenize` is in NEITHER tier, so its refusal is the OTHER sentence,
        and a pattern matching only "is a host module" loses the whole
        unclassified class of row."""
        rows, missed = self.read([
            "NOT-ANSWERABLE/HOST-IMPORT: test_ast_formal.py  (  test_ast_"
            "formal.py imports 'tokenize', which is a CPython standard-library "
            "module, which has no Mojo source in this tree and no tier in "
            "`formal/imports.py` saying whether implementing it would need an "
            "object this target does not have)\n"])
        self.assertEqual(rows, [("test_ast_formal.py", "tokenize")])
        self.assertEqual(missed, 0)

    def test_a_line_with_no_terminal_module_is_counted_not_guessed(self):
        rows, missed = self.read([
            "NOT-ANSWERABLE/HOST-IMPORT: x.py  (build: x.py imports 'cas', "
            "which cannot be built either)\n",
            "CODEGEN: y.py  (build: y.py: f: refused)\n"])
        self.assertEqual(rows, [])
        self.assertEqual(missed, 1)


class TestAgainstTheRealCorpus(unittest.TestCase):
    """Properties that must hold for the instrument to be an instrument, on the
    real sweep log — no snapshot of any number, because every number here moves
    with the tree and that is the instrument working."""

    # Walked ONCE for the class rather than per test: `rows_for` parses 220
    # files and six tests re-deriving the same table is a test file that takes
    # 34 s to say nothing six times over. One walk, and a test that changes the
    # log would have to say so in this cache rather than by accident.
    _walked = None

    def setUp(self):
        if TestAgainstTheRealCorpus._walked is None:
            sweep = S.default_sweep()
            if not sweep or not os.path.isfile(sweep):
                self.skipTest("no sweep log in this checkout")
            TestAgainstTheRealCorpus._walked = (sweep,) + S.rows_for(sweep)
        self.sweep, self.rows, self.missed, self.total = \
            TestAgainstTheRealCorpus._walked

    def test_every_host_import_line_is_attributed_to_a_row(self):
        """The tool accounts for every line the log printed, or its table is a
        ranking of a subset with nothing saying which subset."""
        counted = sum(r["files"] for r in self.rows)
        self.assertEqual(counted, self.total,
                         f"{self.total - counted} host-import line(s) in "
                         f"{os.path.basename(self.sweep)} are in no row")

    def test_no_line_is_dropped_for_lack_of_a_terminal_module(self):
        self.assertEqual(self.missed, 0,
                         "a line whose terminal module could not be read is "
                         "dropped from the table, and the count is printed but "
                         "nothing fails on it")

    def test_every_shape_is_one_this_file_documents(self):
        """A shape that is not in `SHAPES` has no meaning attached, and the
        whole reading of the table is which shapes stand between a row and a
        module — so an unlabelled one is a silent gap in the vocabulary."""
        for r in self.rows:
            unknown = set(r["needs"]) - SHAPES
            self.assertFalse(unknown,
                             f"{r['name']} reports shape(s) {sorted(unknown)} "
                             f"that this test and the tool's docstring do not "
                             f"define")

    def test_a_row_that_wants_the_MODULE_reads_as_such(self):
        """`builtins` is blocked because the files want the module ITSELF
        rather than a name out of it, and a column that only counts names
        calls it something it is not: `dir(builtins)` passes the MODULE as a
        value, which reads as `MODULE` and is the refusal `os.sep`'s message
        spells — "a module is not a value this path can place: there is no
        register, frame slot or `__DATA` word for it".

        Split from the `importlib.util` case below (2026-12-12): the two
        shared one body and one skip, so the sweep in this tree having no
        `builtins` row skipped BOTH assertions and the stale three-name pin
        on the loader row underneath never ran. Each row now skips on its
        own, so a row leaving the corpus takes only its own case with it.
        """
        builtins = next((r for r in self.rows if r["name"] == "builtins"), None)
        if builtins is None:
            self.skipTest("the builtins row has left the corpus")
        self.assertEqual({s for v in builtins["names"].values() for s in v},
                         {"MODULE"},
                         f"`builtins` is blocked on something that is not the "
                         f"module itself any more: {builtins['names']}")

    def test_the_importlib_util_row_names_the_by_path_loaders(self):
        """`importlib.util` is the `builtins` capability reached one step in:
        `importlib.util.spec_from_file_location(path)` and
        `module_from_spec(spec)` load a module BY PATH, a `FIELD` read of a
        module-level name rather than a `DEAD` one. An earlier version of
        this pin asserted `DEAD` and was wrong, because the reader it was
        checking had `import a.b` binding `a.b` — a false `DEAD` about a
        live file, which is the one answer this tool must never give.

        The names are the two the sweep's blocked files spell NOW, measured
        (`--files importlib.util` on sweep-arm-15-step22: six live files,
        each spelling both loaders). This pin once also named `find_spec`:
        the files that spell it (`test_formal_imports.py`,
        `test_formal_link_accounting.py`) are not in this sweep's
        blocked-on-`importlib.util` set, so it does not answer for this row,
        and the three-name expectation is what 894fc6d23 already removed
        from the duplicate pin in `TestTheDocRatchet` — the copy here was
        left behind and masked by the `builtins` skip split out above. The
        row is pinned to the NAMES: a name joining or leaving the blocked
        files updates this pin to the measured corpus, the same rule the
        duplicate below states.
        """
        loader = next((r for r in self.rows if r["name"] == "importlib.util"),
                      None)
        if loader is None:
            self.skipTest("the importlib.util row has left the corpus")
        self.assertTrue(loader["live"] > 0,
                        "importlib.util has left the corpus; delete this case")
        self.assertEqual(sorted(loader["names"]),
                         ["importlib.util.module_from_spec",
                          "importlib.util.spec_from_file_location"],
                         "the importlib.util row is blocked on the names that "
                         "ask the embedded CPython to place a module by path "
                         "or from a spec, which is why the row is tiered "
                         "`unreachable` and not `modelled`")

    def test_the_whole_tree_has_no_dead_host_import(self):
        """`--dead` is the set the ranking CANNOT see, so its ratchet is the
        count, and the count is now ZERO — the one file it used to name was
        fixed rather than explained.

        A dead host import blocks its file for exactly the reason an absent
        module does, and whether the sweep got as far as naming the module is
        irrelevant: a file that stops on `collections` before it reaches
        `itertools` is invisible in the `itertools` row and just as blocked.
        Four `collections` files and four more outside the wall came out of this
        walk (`bugs/FORMAL_a_call_result_field_access_has_no_representation.md (deleted)`
        §3); this is what stops a fifth.

        `fire_compiler.py`'s dead `from abc import abstractmethod` was the last
        one, and it is GONE. It was dead as an IMPORT and not as a subject: this
        file emits the string `@abstractmethod` into GENERATED source, so a
        reader of `fire_compiler.py` would reasonably conclude the AST node
        classes are declared abstract, while the name `abstractmethod` was
        never used. Deleting the line makes the file say what it means, and
        this ratchet now fails if any dead host import comes back.

        The next one was `test_formal_cross_module.py`'s `import subprocess`,
        left behind when its run sites moved to `exec_budget.run_captured`
        (2026-12-11): every `subprocess.run` became `run_captured`, the import
        stayed, and this ratchet caught it at the next gate. That is the job
        working — a conversion that leaves the import it was the only reader of
        is exactly the dead import a reader would trust.

        The same conversion did it again in `test_async_fn_as_value.py`
        (93673ef94, landed 2026-12-11 in 4ff3ac8807): its one
        `subprocess.run([exe], ..., timeout=RUN_TIMEOUT_S)` became
        `run_captured([exe])`, the import stayed, and this ratchet went red
        at the next gate — the very next occurrence of the
        `test_formal_cross_module.py` shape above, one file over. Deleting
        the line is the fix; the sibling `test_async_runtime_scaffold.py`,
        converted in the same commit, keeps its import because its compile
        sites still run through `subprocess`.

        And the whole run-budget conversion did it thirty-four files at once
        (de8af5510, "gate run-budget: last 194 timeout literals converted",
        filed at the 48d0d3e7 gate): its run sites moved to
        `exec_budget.run_captured` or the named budget locals, and the 34
        files whose converted site was the LAST reader of `subprocess` kept
        the import as dead weight. Every one was deleted (none had a
        compile site still running through `subprocess` the way
        `test_async_runtime_scaffold.py` does), which is the same fix the
        two files above took, thirty-four times over.

        The next was `test_gir_part8_vararg_slot_empty_pack.py` (landed
        2026-12-13 in b58785057/8cb45b5f2, filed at the b11f1eed69 gate):
        born with `import subprocess` while its only run site already went
        through `exec_budget.run_captured` -- the same shape as the two
        files above. Deleting the line is the fix.
        """
        found = dict(S.dead_host_imports(HERE))
        self.assertEqual(
            found, {},
            "the tree's dead host imports changed:\n    "
            + "\n    ".join(f"{p}: {n}" for p, n in sorted(found.items()))
            + "\nA dead host import blocks its file for exactly the reason an "
              "absent module does, so each one is a file off the wall for "
              "nothing. Delete the import, or say here why it stays.")

    # ── the three ratchets, whose going RED is the point ────────────────────
    #
    # Each is a row whose files the sweep blocked and this tree no longer
    # imports, so `live` is 0 and a module written for it would be written for
    # nothing. If one of these goes red, the dependency CAME BACK: either
    # deliberately, in which case the reason belongs in the case, or by accident,
    # which is the failure this pins.

    def test_ratchet_itertools_is_not_imported_again(self):
        """`itertools` was 14 sweep files and 19 files of closure for TWO import
        statements, both replaced on 2026-10-05 by index loops that yield the
        same sequence (`test_formal_dylib.py`, `test_module_cache.py`). The
        module cannot answer the row either way — a generator of tuples is not
        one 64-bit word — so a re-import would put 14 files back on the wall
        for nothing."""
        self.assert_row_is_dead("itertools",
                                "two index loops replaced the import")

    def test_ratchet_datetime_is_not_imported_again(self):
        """Two report timestamps moved to `time.time()` on 2026-10-05, which is
        a module this tree HAS; `datetime` is a six-field record and could
        never have answered `.isoformat()`."""
        self.assert_row_is_dead("datetime",
                                "the report timestamps moved to `time.time()`")

    def test_ratchet_copy_is_not_imported_for_nothing(self):
        """`tools/apply_extraction.py` imported `copy` and read nothing through
        it, and that dead import was the row's only `alone` file. The OTHER nine
        files in the row are `copy.copy`/`copy.deepcopy` on values, which is a
        type clone, so this ratchets the DEAD half rather than the row."""
        row = next((r for r in self.rows if r["name"] == "copy"), None)
        if row is None:
            self.skipTest("the copy row has left the corpus entirely")
        dead = [k for k, v in row["names"].items() if v == ["DEAD"]]
        self.assertFalse(
            dead,
            f"the copy row has a dead import again ({dead}); `copy.copy` is a "
            f"type clone and `copy.deepcopy` is its other half, so a file that "
            f"imports it and reads nothing through it is a row about nothing "
            f"— which is how `tools/apply_extraction.py` closed its half")

    def assert_row_is_dead(self, name, why):
        row = next((r for r in self.rows if r["name"] == name), None)
        if row is None:
            self.skipTest(f"{name} has left the corpus entirely")
        self.assertEqual(
            (row["files"], row["live"]), (row["files"], 0),
            f"{name}: {row['live']} of the {row['files']} files the sweep "
            f"blocked it in still spell it, but {why}. Either the "
            f"substitution was undone — put it back and say why — or the row "
            f"needs a module after all, which is a bigger claim than this "
            f"ratchet can make on its own")


class TestTheDocRatchet(unittest.TestCase):
    """Regression pins for TEST_formal_host_import_shapes_is_red_and_in_no_bucket.

    Both rows were red before 2026-10-08. This class pins the correct state
    so a later regression lands here rather than surfacing only as a red ratchet."""
    
    def setUp(self):
        self.dir = os.path.dirname(os.path.abspath(__file__))
    
    def test_no_dead_import_in_formal_doc_index(self):
        """Row 1: dead host import in tools/formal_doc_index.py should be absent.

        Before 2026-10-08 the file carried an unused `import subprocess` that
        the dead‑import ratchet counted as blocking the file — exactly as if the
        module were absent. It was removed in commit 73e03459a."""
        found = S.dead_host_imports(self.dir)
        doc_index = {p: n for p, n in found if p == "tools/formal_doc_index.py"}
        self.assertEqual(doc_index, {},
                         "a dead host import blocks its file for exactly the reason "
                         "an absent module does; this is an unused `import subprocess`")

    def test_no_dead_subprocess_import_in_interp_string_write(self):
        """Regression: `test_interp_string_write.py` carried an unused
        `import subprocess` left behind when its run sites moved to
        `exec_budget.run_captured` (landed in the 224cbe1c37 integration).
        The dead-import ratchet counts it as blocking the file. Removed in
        this fix."""
        found = S.dead_host_imports(self.dir)
        hits = {p: n for p, n in found
                if p == "test_interp_string_write.py"}
        self.assertEqual(hits, {},
                         "test_interp_string_write.py has a dead host import: "
                         + repr(hits))

    def test_no_dead_subprocess_import_in_gimple_check(self):
        """Regression: `tools/gimple_check.py` carried an unused `import
        subprocess` left behind when its subprocess.run calls moved to
        `perpart.run` (26b798639). The dead-import ratchet counts it as
        blocking the file. Removed in this fix."""
        found = S.dead_host_imports(self.dir)
        hits = {p: n for p, n in found
                if p == "tools/gimple_check.py"}
        self.assertEqual(hits, {},
                         "tools/gimple_check.py has a dead host import: "
                         + repr(hits))

    def test_importlib_util_row_names_match_the_swept_corpus(self):
        """Row 2: importlib.util row names pinned to the swept corpus.

        The names come from the files this sweep blocks on importlib.util and
        from the uses those files still spell in the tree as it is now. In the
        current sweep corpus that is `module_from_spec` and
        `spec_from_file_location`; `find_spec` is not spelled by any live file in
        this row, so pinning it here would ratchet a stale name rather than the
        corpus."""
        sweep = S.default_sweep()
        if not sweep or not os.path.isfile(sweep):
            self.skipTest("no sweep log in this checkout")
        rows = S.rows_for(sweep)[0]  # S.rows_for returns (rows_list, missed, total)
        row = next((r for r in rows if r["name"] == "importlib.util"), None)
        if row is None:
            self.skipTest("the importlib.util row has left the corpus")
        self.assertTrue(row["live"] > 0,
                        "importlib.util has left the corpus; delete this case")
        self.assertEqual(sorted(row["names"]),
                         ["importlib.util.module_from_spec",
                          "importlib.util.spec_from_file_location"],
                         "the importlib.util row is pinned to the names the swept "
                         "corpus spells now; if another name joins or leaves the "
                         "row, update this pin to the measured corpus")


class TestTheWallsColumns(unittest.TestCase):
    """`reach` / `alone` here are `tools/formal_host_import_wall.py`'s, computed
    over the WALL's own corpus. They were once computed over the sweep's blocked
    files for each module — the same column name answering a different question
    (measured before this was pinned: `copy` 7 vs the wall's 297, `builtins` 3
    vs 35). Pinned against the real sweep, because the disagreement only exists
    at corpus scale."""

    def setUp(self):
        sweep = S.default_sweep()
        if not sweep or not os.path.isfile(sweep):
            self.skipTest("no sweep log in this checkout")
        self.rows, _, _ = S.rows_for(sweep, min_files=1)
        self.assertTrue(self.rows, "no host-import rows")

    def test_reach_and_alone_are_the_wall_tools(self):
        wall = _wall.default_rank()
        for r in self.rows:
            info = wall.get(r["name"], {"reach": [], "alone": []})
            self.assertEqual(r["reach"], len(info["reach"]),
                             f"{r['name']}: shapes reach != wall reach")
            self.assertEqual(r["alone"], len(info["alone"]),
                             f"{r['name']}: shapes alone != wall alone")

    def test_reach_is_over_the_corpus_not_the_sweep_files(self):
        # A closure reaches files the sweep never blocked on, so for some row
        # `reach` must exceed `files`. If every row is bounded by its sweep
        # files, the columns were computed over the subset again.
        self.assertTrue(any(r["reach"] > r["files"] for r in self.rows),
                        "every row's reach is bounded by its sweep files")


if __name__ == "__main__":
    unittest.main()