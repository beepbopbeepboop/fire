#!/usr/bin/env python3
"""The `status docs cite hoststatus` rule, pinned on sources AND on the corpus.

    python3 test_formal_hoststatus_citations.py [-v]

## Why this file exists

`test_formal_hostmods_census.py`'s fourth property requires every
`formal/hostmods` module whose docstring states a host status ("0 on success",
"-1 on failure") to cite `hoststatus.mojo`, the module that states the one
failure convention on this path (FORMAL.md phase 7: no exceptions, a failure
is a return value).  The property fired for real on 2026-12-09 on `heap.mojo`
and `strings.mojo` — both predate `hoststatus` and were never migrated — and
that is also why this file exists: the only way to evaluate the property was
to build all 16 host modules on BOTH backends (17.5 s, 32 builds), so the rule
had no cheap instrument and its own behaviour was pinned by nothing.  A rule
nobody runs and nobody pins can rot in either direction: a broken regex makes
it green forever, and a file that stops citing is caught only by a run nobody
starts.

So it is asserted on two subjects:

  1. the rule itself, on SYNTHETIC sources.  A docstring with the wording and
     no citation is a violation; either spelling of the citation clears it;
     the convention module is exempt; a PREDICATE (`1`/`0`, "0 (null) on
     allocation failure") is not a status and is not flagged; and the stale
     `os/_syscalls.mojo` exemption is gone, verified both ways.
  2. the real corpus, including the two files the filing named.  This is the
     regression: with the fix reverted, `heap.mojo` and `strings.mojo` FAIL
     here; with it, the corpus check is empty.

The implementation is IMPORTED from the census rather than copied, so there is
one rule and not two — the same reason the census imports `run_fire` from
`test_formal_dylib`.  No build, no Lean, no image: the whole file is
import-and-compare, which is what makes it cheap enough to run while editing a
host module.

The filing this red was recorded under (deleted with the fix this file pins)
named `python3 test_formal_hostmods_census.py`; this file is the fast half of
that check, and the census remains the half that also builds.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_formal_hostmods_census import (  # noqa: E402
    STATUS_WORDING,
    hostmod_sources,
    status_citation_violations,
)


class TestTheRule(unittest.TestCase):
    """`status_citation_violations` on sources where each case separates."""

    def test_absent_wording_is_not_a_violation(self):
        self.assertEqual(
            status_citation_violations(
                [("x.mojo", '"""Return a pointer; 0 (null) on allocation failure."""')]),
            [])

    def test_predicate_wording_is_not_a_status(self):
        # `json.valid`/the path tests answer 1/0 and are not statuses; the
        # phrase is what separates them from "0 on success".
        self.assertEqual(
            status_citation_violations(
                [("x.mojo", '"""1 if it would succeed, 0 if it would raise."""')]),
            [])

    def test_success_wording_without_a_citation_is_a_violation(self):
        self.assertEqual(
            status_citation_violations([("x.mojo", '"""Returns 0 on success."""')]),
            ["x.mojo"])

    def test_failure_wording_without_a_citation_is_a_violation(self):
        self.assertEqual(
            status_citation_violations([("x.mojo", '"""Returns -1 on failure."""')]),
            ["x.mojo"])

    def test_the_module_level_citation_clears_it(self):
        self.assertEqual(
            status_citation_violations(
                [("x.mojo", '"""Thing.\n\nStatus convention: hoststatus.mojo.\n\n'
                            'Returns 0 on success.\n"""')]),
            [])

    def test_the_per_docstring_citation_clears_it(self):
        self.assertEqual(
            status_citation_violations(
                [("x.mojo", '"""Returns 0 on success, -1 on failure (hoststatus.mojo)."""')]),
            [])

    def test_the_convention_module_is_exempt(self):
        # hoststatus.mojo's own docstring IS the rule; it must not have to
        # cite itself.
        self.assertEqual(
            status_citation_violations(
                [("hoststatus.mojo",
                  '"""A function that can fail returns: 0 on success, -1 on failure."""')]),
            [])

    def test_syscalls_has_no_exemption_any_more(self):
        # The old exemption said `os/_syscalls.mojo` was "not migrated".  Its
        # header states the convention now, so the exemption is a hole rather
        # than an exception, and the rule is the same for it as for anything
        # else: the wording obliges the citation.
        self.assertEqual(
            status_citation_violations(
                [("os/_syscalls.mojo", '"""`chdir(p)`: 0 on success, -1 on failure."""')]),
            ["os/_syscalls.mojo"])
        self.assertEqual(
            status_citation_violations(
                [("os/_syscalls.mojo",
                  '"""The C library, and nothing else. Status convention: hoststatus.mojo.\n\n'
                  '`chdir(p)`: 0 on success, -1 on failure."""')]),
            [])

    def test_only_the_offending_files_are_returned(self):
        self.assertEqual(
            status_citation_violations([
                ("a.mojo", '"""Returns 0 on success."""'),
                ("b.mojo", '"""Returns 0 on success (hoststatus.mojo)."""'),
                ("c.mojo", '"""No status here."""'),
            ]),
            ["a.mojo"])


class TestTheCorpus(unittest.TestCase):
    """The real `formal/hostmods` tree, which is what the census reads."""

    def test_every_hostmod_cites_the_convention_when_it_states_a_status(self):
        self.assertEqual(status_citation_violations(hostmod_sources()), [])

    def test_the_two_files_the_filing_named_cite_it(self):
        # A reword that removes the status sentence altogether would make the
        # rule above vacuous for these files; they return statuses, so the
        # filing's subject is pinned directly as well.
        by_name = dict(hostmod_sources())
        for rel in ("heap.mojo", "strings.mojo"):
            with self.subTest(module=rel):
                self.assertIn(rel, by_name)
                self.assertIn("hoststatus", by_name[rel])

    def test_the_rule_is_not_vacuous(self):
        # If nothing in the tree stated the wording, the rule would pass
        # without ever asserting anything.  `os`'s migrated docstrings are
        # what it is checking today.
        stated = [rel for rel, text in hostmod_sources() if STATUS_WORDING.search(text)]
        self.assertTrue(stated, "no hostmod states '0 on success'/'-1 on failure' "
                                "any more; the citation rule no longer has a subject")


if __name__ == "__main__":
    unittest.main(verbosity=2)
